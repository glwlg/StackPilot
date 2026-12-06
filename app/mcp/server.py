from __future__ import annotations

import hmac
from typing import Any, Literal

from fastapi import HTTPException
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.api.marketplace import (
    _inspect_market_instance,
    _inspect_system_service,
    _service_runner,
    _unavailable_market_instance,
)
from app.api.overview import _overview_runtime_payload, serialize_app
from app.api.tasks import serialize_task
from app.api.vps import _server_execution_snapshot, _sync_network_profile
from app.core.database import SessionLocal
from app.models import AppInstance, OpsTask, Server
from app.services import docker_service, docker_target, managed_compose, zoraxy_service
from app.services.app_market import inspect_instance
from app.services.batch_service import list_ops_batches
from app.services.capability_service import ensure_default_capabilities, probe_server_capabilities
from app.services.runner_service import is_local_server
from app.services.target_service import (
    capabilities_for_servers,
    capability_status,
    resolve_target_context,
    resolve_target_scope,
)
from app.services.vps_service import apply_probe_result, detect_server_state, scrub_server_secrets, serialize_server

DOCKER_TARGET_UNAVAILABLE = "当前目标不支持 Docker 管理，请切换具备 Docker 能力的服务器或重新探测能力。"
_COMPOSE_ACTIONS = {"start", "stop", "restart", "up", "down", "pull", "pull_up"}
_UNMANAGED_COMPOSE_ACTIONS = {"start", "stop", "restart", "up", "down"}
_CONTAINER_ACTIONS = {"start", "stop", "restart"}


def _detail_message(detail: Any) -> str:
    if isinstance(detail, dict):
        message = detail.get("message") or detail.get("error") or detail.get("detail")
        return str(message) if message else str(detail)
    return str(detail)


async def _resolve_target_server(session: AsyncSession, server_id: int | None) -> Server:
    if server_id is not None:
        if server_id <= 0:
            raise ToolError("目标服务器无效")
        server = await session.get(Server, server_id)
        if server is None:
            raise ToolError("目标服务器不存在")
        return server

    local = await session.scalar(
        select(Server).where(Server.auth_type == "local-docker-socket").order_by(Server.id.asc()).limit(1)
    )
    if local is not None:
        return local

    online = await session.scalar(
        select(Server)
        .where((Server.status == "online") | (Server.ssh_status == "available"))
        .order_by(Server.id.asc())
        .limit(1)
    )
    if online is not None:
        return online

    fallback = await session.scalar(select(Server).order_by(Server.id.asc()).limit(1))
    if fallback is None:
        raise ToolError("尚未配置目标服务器")
    return fallback


async def _bind_docker_server(session: AsyncSession, server: Server) -> None:
    capabilities = await capabilities_for_servers(session, [server.id])
    docker_cap = capability_status(capabilities.get(server.id, {}), "docker")
    if docker_cap != "available" and not (is_local_server(server) and docker_cap == "unknown"):
        raise ToolError(DOCKER_TARGET_UNAVAILABLE)
    await docker_target.bind_target(session, server)


def _filter_rules(
    rules: list[dict[str, Any]],
    *,
    search: str = "",
    enabled_only: bool = False,
) -> list[dict[str, Any]]:
    needle = search.strip().lower()
    filtered: list[dict[str, Any]] = []
    for rule in rules:
        if enabled_only and not rule.get("enabled", True):
            continue
        if needle:
            haystack = " ".join(
                [
                    str(rule.get("domain") or ""),
                    " ".join(str(a) for a in (rule.get("aliases") or [])),
                    str(rule.get("upstream") or ""),
                    " ".join(str(t) for t in (rule.get("tags") or [])),
                    str(rule.get("matched_instance_name") or ""),
                ]
            ).lower()
            if needle not in haystack:
                continue
        filtered.append(rule)
    return filtered


def create_mcp_server() -> MCPServer:
    mcp = MCPServer(
        name="StackPilot",
        instructions=(
            "StackPilot control plane MCP server for managing Zoraxy reverse-proxy rules, "
            "servers, app instances, Docker containers, Compose projects, and task history."
        ),
    )

    # ------------------------------------------------------------------
    # Zoraxy Reverse-Proxy Tools (7)
    # ------------------------------------------------------------------

    @mcp.tool(description="Get the configured Zoraxy reverse-proxy connection status (credentials redacted).")
    async def zoraxy_get_connection() -> dict[str, Any]:
        async with SessionLocal() as session:
            record = await zoraxy_service.get_zoraxy_connection(session)
            return zoraxy_service.serialize_connection(record)

    @mcp.tool(description="Test connectivity and authentication to the configured Zoraxy instance.")
    async def zoraxy_test_connection() -> dict[str, Any]:
        async with SessionLocal() as session:
            try:
                result = await zoraxy_service.test_zoraxy_connection(session)
                await session.commit()
                return result
            except HTTPException as exc:
                await session.rollback()
                raise ToolError(_detail_message(exc.detail)) from exc

    @mcp.tool(description="List Zoraxy HTTP/HTTPS host reverse-proxy rules and matched StackPilot apps.")
    async def zoraxy_list_proxy_rules(
        search: str = "",
        enabled_only: bool = False,
    ) -> dict[str, Any]:
        async with docker_target.request_scope():
            async with SessionLocal() as session:
                try:
                    result = await zoraxy_service.list_zoraxy_rules(session)
                    await session.commit()
                except HTTPException as exc:
                    await session.commit()
                    raise ToolError(_detail_message(exc.detail)) from exc
                all_rules = list(result.get("rules") or [])
                filtered = _filter_rules(all_rules, search=search, enabled_only=enabled_only)
                return {
                    "rules": filtered,
                    "total": len(all_rules),
                    "count": len(filtered),
                    "global_tls": bool(result.get("global_tls")),
                    "synced_at": result.get("synced_at"),
                }

    @mcp.tool(description="Create a new Zoraxy HTTP/HTTPS host reverse-proxy rule, optionally binding an AppInstance.")
    async def zoraxy_create_proxy_rule(
        domain: str,
        upstream: str,
        require_tls: bool = False,
        skip_cert_validation: bool = False,
        bypass_global_tls: bool = False,
        websocket_enabled: bool = True,
        skip_ws_origin_check: bool = True,
        tags: list[str] | None = None,
        app_instance_id: int | None = None,
    ) -> dict[str, Any]:
        async with docker_target.request_scope():
            async with SessionLocal() as session:
                try:
                    rule = await zoraxy_service.create_zoraxy_rule(
                        session,
                        domain=domain,
                        upstream=upstream,
                        require_tls=require_tls,
                        skip_cert_validation=skip_cert_validation,
                        bypass_global_tls=bypass_global_tls,
                        websocket_enabled=websocket_enabled,
                        skip_ws_origin_check=skip_ws_origin_check,
                        tags=tags or [],
                        app_instance_id=app_instance_id,
                    )
                    await session.commit()
                    return rule
                except HTTPException as exc:
                    await session.rollback()
                    raise ToolError(_detail_message(exc.detail)) from exc

    @mcp.tool(description="Update an existing Zoraxy host reverse-proxy rule (domain, upstream, TLS, WebSocket, enabled).")
    async def zoraxy_update_proxy_rule(
        domain: str,
        new_domain: str | None = None,
        upstream: str | None = None,
        enabled: bool | None = None,
        require_tls: bool | None = None,
        skip_cert_validation: bool | None = None,
        bypass_global_tls: bool | None = None,
        websocket_enabled: bool | None = None,
        skip_ws_origin_check: bool | None = None,
        tags: list[str] | None = None,
        app_instance_id: int | None = None,
    ) -> dict[str, Any]:
        async with docker_target.request_scope():
            async with SessionLocal() as session:
                try:
                    rule = await zoraxy_service.update_zoraxy_rule(
                        session,
                        domain,
                        new_domain=new_domain,
                        upstream=upstream,
                        enabled=enabled,
                        require_tls=require_tls,
                        skip_cert_validation=skip_cert_validation,
                        bypass_global_tls=bypass_global_tls,
                        websocket_enabled=websocket_enabled,
                        skip_ws_origin_check=skip_ws_origin_check,
                        tags=tags,
                        app_instance_id=app_instance_id,
                    )
                    await session.commit()
                    return rule
                except HTTPException as exc:
                    await session.rollback()
                    raise ToolError(_detail_message(exc.detail)) from exc

    @mcp.tool(description="Delete a Zoraxy host reverse-proxy rule by domain.")
    async def zoraxy_delete_proxy_rule(domain: str) -> dict[str, Any]:
        async with SessionLocal() as session:
            try:
                result = await zoraxy_service.delete_zoraxy_rule(session, domain)
                await session.commit()
                return result
            except HTTPException as exc:
                await session.rollback()
                raise ToolError(_detail_message(exc.detail)) from exc

    @mcp.tool(description="Preview or apply domain-to-AppInstance mappings from live Zoraxy proxy rules.")
    async def zoraxy_sync_app_domains(
        apply_mappings: bool = False,
        overwrite: bool = False,
        server_id: int | None = None,
    ) -> dict[str, Any]:
        async with docker_target.request_scope():
            async with SessionLocal() as session:
                try:
                    result = await zoraxy_service.sync_app_domains(
                        session,
                        server_id=server_id,
                        apply_mappings=apply_mappings,
                        overwrite=overwrite,
                    )
                    await session.commit()
                    return result
                except HTTPException as exc:
                    await session.commit()
                    raise ToolError(_detail_message(exc.detail)) from exc

    # ------------------------------------------------------------------
    # Core StackPilot Management Tools (11)
    # ------------------------------------------------------------------

    @mcp.tool(description="Get StackPilot overview metrics, system summary, Docker counts, alerts, and recent apps.")
    async def stackpilot_overview(server_id: int | None = None) -> dict[str, Any]:
        async with docker_target.request_scope():
            async with SessionLocal() as session:
                try:
                    if server_id is not None:
                        if server_id <= 0:
                            raise ToolError("目标服务器无效")
                        target_scope = f"server:{server_id}"
                    else:
                        local = await session.scalar(
                            select(Server)
                            .where(Server.auth_type == "local-docker-socket")
                            .order_by(Server.id.asc())
                            .limit(1)
                        )
                        if local is not None:
                            target_scope = f"server:{local.id}"
                        else:
                            online = (
                                await session.execute(
                                    select(Server)
                                    .where((Server.status == "online") | (Server.ssh_status == "available"))
                                    .order_by(Server.id.asc())
                                )
                            ).scalars().all()
                            if len(online) == 1:
                                target_scope = f"server:{online[0].id}"
                            elif len(online) > 1:
                                target_scope = "all-online"
                            else:
                                fallback = await session.scalar(select(Server).order_by(Server.id.asc()).limit(1))
                                if fallback is None:
                                    raise ToolError("尚未配置目标服务器")
                                target_scope = f"server:{fallback.id}"

                    resolution = await resolve_target_scope(session, target_scope, allow_multi=True)
                    servers = resolution.servers
                    apps = (
                        await session.execute(
                            select(AppInstance)
                            .where(AppInstance.server_id.in_(resolution.server_ids))
                            .order_by(desc(AppInstance.created_at), desc(AppInstance.id))
                            .limit(6)
                        )
                    ).scalars().all()
                    monitoring, docker_info = await _overview_runtime_payload(session, servers)
                    return {
                        "metrics": {
                            "servers": len(servers),
                            "containers": docker_info["containers"],
                            "running_containers": docker_info["containers_running"],
                            "apps": len(apps),
                            "alerts": len(monitoring["alerts"]),
                        },
                        "server": monitoring["system"],
                        "docker": docker_info,
                        "alerts": monitoring["alerts"],
                        "recent_apps": [serialize_app(app) for app in apps],
                        "servers_list": [
                            {
                                "id": srv.id,
                                "name": srv.name,
                                "host": srv.host,
                                "port": srv.port,
                                "auth_type": srv.auth_type,
                                "tags": srv.tags,
                                "os": monitoring["system"]["os"] if srv.host == "localhost" else srv.os,
                                "arch": monitoring["system"]["arch"] if srv.host == "localhost" else srv.arch,
                            }
                            for srv in servers
                        ],
                        "target_context": await resolve_target_context(session, target_scope, resolution=resolution),
                    }
                except HTTPException as exc:
                    raise ToolError(_detail_message(exc.detail)) from exc

    @mcp.tool(description="List all servers managed by StackPilot (secrets and SSH keys redacted).")
    async def stackpilot_list_servers() -> dict[str, Any]:
        async with SessionLocal() as session:
            rows = (
                await session.execute(select(Server).order_by(desc(Server.updated_at), desc(Server.id)))
            ).scalars().all()
            items = []
            for row in rows:
                scrub_server_secrets(row)
                items.append(serialize_server(row))
            return {"servers": items, "count": len(items)}

    @mcp.tool(description="Run connectivity, resource, and capability health check on a StackPilot server.")
    async def stackpilot_check_server(server_id: int) -> dict[str, Any]:
        async with SessionLocal() as session:
            try:
                server = await session.get(Server, server_id)
                if server is None:
                    raise ToolError("VPS 不存在")
                snapshot = await _server_execution_snapshot(session, server)
                result = await run_in_threadpool(detect_server_state, snapshot)
                apply_probe_result(server, result)
                session.add(server)
                await session.flush()
                if result.get("status") == "available":
                    await probe_server_capabilities(session, server)
                else:
                    await ensure_default_capabilities(session, server)
                await _sync_network_profile(session, server)
                await session.commit()
                await session.refresh(server)
                return {"server": serialize_server(server), "check": result}
            except HTTPException as exc:
                await session.rollback()
                raise ToolError(_detail_message(exc.detail)) from exc

    @mcp.tool(description="List StackPilot app instances with redacted config, status, domain access_url, and LAN url.")
    async def stackpilot_list_apps(server_id: int | None = None) -> dict[str, Any]:
        async with docker_target.request_scope():
            async with SessionLocal() as session:
                stmt = select(AppInstance).order_by(desc(AppInstance.created_at), AppInstance.id.asc())
                if server_id is not None:
                    stmt = stmt.where(AppInstance.server_id == server_id)
                rows = (await session.execute(stmt)).scalars().all()
                runners: dict[int, tuple[Any, str]] = {}
                docker_targets: dict[int, tuple[Any, str]] = {}
                compose_cache: dict[int, list[dict[str, Any]]] = {}
                items: list[dict[str, Any]] = []

                for row in rows:
                    runtime = (row.config or {}).get("runtime")
                    if runtime == "systemd":
                        if row.server_id not in runners:
                            try:
                                runners[row.server_id] = (await _service_runner(session, row), "")
                            except HTTPException as exc:
                                runners[row.server_id] = (None, _detail_message(exc.detail))
                        runner, error = runners[row.server_id]
                        items.append(await _inspect_system_service(row, runner, error))
                        continue

                    if row.server_id not in docker_targets:
                        try:
                            server = await session.get(Server, row.server_id)
                            if server is None:
                                raise HTTPException(status_code=404, detail="目标服务器不存在")
                            docker_targets[row.server_id] = (await docker_target.make_target(session, server), "")
                        except HTTPException as exc:
                            docker_targets[row.server_id] = (None, _detail_message(exc.detail))

                    target, error = docker_targets[row.server_id]
                    if target is None:
                        items.append(_unavailable_market_instance(row, error))
                        continue
                    try:
                        with docker_target.use_target(target):
                            if runtime == "compose":
                                projects = compose_cache.get(row.server_id)
                                if projects is None:
                                    projects = await run_in_threadpool(docker_service.list_compose_projects)
                                    compose_cache[row.server_id] = projects
                                items.append(await run_in_threadpool(inspect_instance, row, compose_projects=projects))
                            else:
                                items.append(await run_in_threadpool(inspect_instance, row))
                    except HTTPException as exc:
                        items.append(_unavailable_market_instance(row, _detail_message(exc.detail)))

                return {"apps": items, "count": len(items)}

    @mcp.tool(description="Get detailed status and configuration (redacted) for a single StackPilot app instance.")
    async def stackpilot_get_app(instance_id: int) -> dict[str, Any]:
        async with docker_target.request_scope():
            async with SessionLocal() as session:
                instance = await session.get(AppInstance, instance_id)
                if instance is None:
                    raise ToolError("应用实例不存在")
                try:
                    return await _inspect_market_instance(session, instance)
                except HTTPException as exc:
                    raise ToolError(_detail_message(exc.detail)) from exc

    @mcp.tool(description="Set or clear the domain access_url on a StackPilot AppInstance without overwriting its LAN url.")
    async def stackpilot_set_app_access_url(
        instance_id: int,
        access_url: str | None = None,
    ) -> dict[str, Any]:
        try:
            normalized = zoraxy_service.normalize_http_url(access_url)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

        async with SessionLocal() as session:
            instance = await session.get(AppInstance, instance_id)
            if instance is None:
                raise ToolError("应用实例不存在")
            instance.access_url = normalized
            session.add(instance)
            await session.commit()
            await session.refresh(instance)
            return {
                "id": instance.id,
                "name": instance.name,
                "access_url": instance.access_url,
                "url": instance.url,
            }

    @mcp.tool(description="Perform a Docker Compose lifecycle action (start/stop/restart/up/down/pull/pull_up) on a managed or associated/unregistered Compose project.")
    async def stackpilot_compose_action(
        project_name: str | None = None,
        instance_id: int | None = None,
        action: Literal["start", "stop", "restart", "up", "down", "pull", "pull_up"] = "restart",
        server_id: int | None = None,
    ) -> dict[str, Any]:
        normalized_action = str(action or "").strip().lower()
        if normalized_action not in _COMPOSE_ACTIONS:
            raise ToolError("不支持的 Compose 操作")
        clean_project = project_name.strip() if project_name else ""
        if instance_id is None and not clean_project:
            raise ToolError("请提供 instance_id 或 project_name")

        async with docker_target.request_scope():
            async with SessionLocal() as session:
                try:
                    instance: AppInstance | None = None
                    if instance_id is not None:
                        instance = await session.get(AppInstance, instance_id)
                        if instance is None:
                            raise ToolError("应用实例不存在")
                        if server_id is not None and instance.server_id != server_id:
                            raise ToolError("应用实例不属于指定的服务器")
                    else:
                        if server_id is not None:
                            target_server = await _resolve_target_server(session, server_id)
                            instance = await session.scalar(
                                select(AppInstance).where(
                                    AppInstance.server_id == target_server.id,
                                    AppInstance.compose_project == clean_project,
                                )
                            )
                        else:
                            default_server = await _resolve_target_server(session, None)
                            instance = await session.scalar(
                                select(AppInstance).where(
                                    AppInstance.server_id == default_server.id,
                                    AppInstance.compose_project == clean_project,
                                )
                            )
                            if instance is None:
                                matches = (
                                    await session.execute(
                                        select(AppInstance).where(AppInstance.compose_project == clean_project)
                                    )
                                ).scalars().all()
                                if len(matches) == 1:
                                    instance = matches[0]
                                elif len(matches) > 1:
                                    raise ToolError("存在多个同名 Compose 项目，请指定 server_id")

                    if instance is not None:
                        config = instance.config or {}
                        runtime = config.get("runtime", "docker")
                        if runtime == "docker":
                            raise ToolError("此应用由 Docker 单容器管理，请使用容器操作工具")
                        if runtime == "systemd":
                            raise ToolError("此应用为系统服务，不支持 Compose 操作")

                        server = await session.get(Server, instance.server_id)
                        if server is None:
                            raise ToolError(DOCKER_TARGET_UNAVAILABLE)

                        if runtime == "compose" and config.get("management") == "managed":
                            await _bind_docker_server(session, server)
                            preview = await run_in_threadpool(
                                managed_compose.preview,
                                instance.compose_project,
                                config.get("compose_context") or {},
                            )
                            expected_rev = str(config.get("compose_revision") or "")
                            if not expected_rev or not hmac.compare_digest(preview["revision"], expected_rev):
                                raise ToolError("当前 Compose 配置已变化，请先在应用实例中检查并确认当前配置")
                            mapped_action = "up" if normalized_action == "start" else normalized_action
                            result = await run_in_threadpool(
                                managed_compose.action,
                                instance,
                                mapped_action,
                                preview["revision"],
                                preview["runtime_revision"],
                            )
                            if mapped_action != "pull":
                                instance.status = "exited" if mapped_action in {"stop", "down"} else "running"
                                session.add(instance)
                                await session.commit()
                            return {"mode": "managed", "instance_id": instance.id, **result}

                        effective_project = instance.compose_project
                        target_server = server
                        mode = "associated"
                    else:
                        if await run_in_threadpool(docker_service.is_stackpilot_docker_project, clean_project):
                            raise ToolError("此应用由 Docker 单容器管理，请在容器管理中检查")
                        effective_project = clean_project
                        target_server = await _resolve_target_server(session, server_id)
                        mode = "unregistered"

                    if normalized_action not in _UNMANAGED_COMPOSE_ACTIONS:
                        raise ToolError("未接管项目暂不支持 pull / pull_up 操作")

                    await _bind_docker_server(session, target_server)
                    docker_target.require_local("未接管项目的 Compose 操作，请先关联并明确接管配置")
                    result = await run_in_threadpool(
                        docker_service.compose_project_action,
                        effective_project,
                        normalized_action,
                    )
                    return {
                        "mode": mode,
                        "instance_id": instance.id if instance else None,
                        "server_id": target_server.id,
                        **result,
                    }
                except HTTPException as exc:
                    await session.rollback()
                    raise ToolError(_detail_message(exc.detail)) from exc

    @mcp.tool(description="List Docker containers on a target server (defaults to local control-plane server).")
    async def stackpilot_list_containers(
        server_id: int | None = None,
        include_stats: bool = False,
    ) -> dict[str, Any]:
        async with docker_target.request_scope():
            async with SessionLocal() as session:
                try:
                    server = await _resolve_target_server(session, server_id)
                    await _bind_docker_server(session, server)
                    containers = await run_in_threadpool(
                        docker_service.list_containers,
                        all_containers=True,
                        include_stats=include_stats,
                    )
                    return {
                        "server_id": server.id,
                        "server_name": server.name,
                        "containers": containers,
                        "count": len(containers),
                    }
                except HTTPException as exc:
                    raise ToolError(_detail_message(exc.detail)) from exc

    @mcp.tool(description="Start, stop, or restart a Docker container on a target server.")
    async def stackpilot_container_action(
        container_id: str,
        action: Literal["start", "stop", "restart"],
        server_id: int | None = None,
    ) -> dict[str, Any]:
        normalized_action = str(action or "").strip().lower()
        if normalized_action not in _CONTAINER_ACTIONS:
            raise ToolError("不支持的容器操作，仅支持 start、stop 或 restart")
        clean_id = container_id.strip()
        if not clean_id:
            raise ToolError("容器 ID 或名称不能为空")

        async with docker_target.request_scope():
            async with SessionLocal() as session:
                try:
                    server = await _resolve_target_server(session, server_id)
                    await _bind_docker_server(session, server)
                    result = await run_in_threadpool(
                        docker_service.container_action,
                        clean_id,
                        normalized_action,
                    )
                    return {"server_id": server.id, "container": result}
                except HTTPException as exc:
                    raise ToolError(_detail_message(exc.detail)) from exc

    @mcp.tool(description="Fetch recent logs from a Docker container on a target server.")
    async def stackpilot_container_logs(
        container_id: str,
        tail: int = 100,
        server_id: int | None = None,
    ) -> dict[str, Any]:
        clean_id = container_id.strip()
        if not clean_id:
            raise ToolError("容器 ID 或名称不能为空")
        clamped_tail = max(1, min(int(tail), 2000))

        async with docker_target.request_scope():
            async with SessionLocal() as session:
                try:
                    server = await _resolve_target_server(session, server_id)
                    await _bind_docker_server(session, server)
                    logs = await run_in_threadpool(
                        docker_service.container_logs,
                        clean_id,
                        tail=clamped_tail,
                    )
                    return {
                        "server_id": server.id,
                        "container_id": clean_id,
                        "tail": clamped_tail,
                        "logs": logs,
                    }
                except HTTPException as exc:
                    raise ToolError(_detail_message(exc.detail)) from exc

    @mcp.tool(description="List recent StackPilot operations tasks and batch jobs.")
    async def stackpilot_list_tasks(limit: int = 20) -> dict[str, Any]:
        clamped_limit = max(1, min(int(limit), 200))
        async with SessionLocal() as session:
            task_rows = (
                await session.execute(
                    select(OpsTask).order_by(desc(OpsTask.created_at), desc(OpsTask.id)).limit(clamped_limit)
                )
            ).scalars().all()
            batches = await list_ops_batches(session, limit=clamped_limit)
            return {
                "batches": batches,
                "tasks": [serialize_task(row) for row in task_rows],
            }

    return mcp


mcp_server = create_mcp_server()
