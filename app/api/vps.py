from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.database import get_session
from app.core.deps import get_current_user, require_admin
from app.models import OpsTask, Server, ServerNetworkProfile
from app.services.capability_service import ensure_default_capabilities, probe_server_capabilities
from app.services.credential_service import (
    collect_server_host_key_fingerprint,
    get_server_credential,
    read_server_private_key,
    save_server_private_key,
)
from app.services.runner_service import is_local_server
from app.services.vps_service import (
    apply_probe_result,
    bootstrap_vps_server,
    build_install_plan,
    build_inventory_diff,
    detect_server_state,
    prepare_vps_operation,
    read_sing_box_inventory,
    inventory_managed_servers,
    resolve_vps_subscription_url,
    scrub_server_secrets,
    serialize_server,
    sync_sing_box_inventory,
    VpsBootstrapError,
    VpsSubscriptionUrlError,
)

router = APIRouter(prefix="/vps", tags=["vps"], dependencies=[Depends(get_current_user)])


class VpsServerRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    host: str = Field(..., min_length=1, max_length=255)
    port: int = Field(default=22, ge=1, le=65535)
    auth_type: str = Field(default="ssh-key", max_length=40)
    ssh_user: str = Field(default="root", min_length=1, max_length=80)
    private_key: str | None = Field(default=None, min_length=16, max_length=20000)
    host_key_fingerprint: str | None = Field(default=None, max_length=160)
    trust_host_key: bool = False
    provider: str | None = Field(default=None, max_length=80)
    region: str | None = Field(default=None, max_length=120)
    environment: str = Field(default="prod", max_length=40)
    status: str = Field(default="unchecked", max_length=40)
    ssh_status: str = Field(default="unchecked", max_length=40)
    sing_box_status: str = Field(default="unknown", max_length=40)
    sing_box_version: str | None = Field(default=None, max_length=80)
    nginx_status: str = Field(default="unknown", max_length=40)
    nginx_version: str | None = Field(default=None, max_length=80)
    certificate_days: int | None = Field(default=None)
    load_15m: str | None = Field(default=None, max_length=40)
    memory_percent: int | None = Field(default=None, ge=0, le=100)
    disk_percent: int | None = Field(default=None, ge=0, le=100)
    subscription_total: int = Field(default=0, ge=0)
    subscription_healthy: int = Field(default=0, ge=0)
    subscription_status: str = Field(default="unchecked", max_length=40)
    public_endpoint: str | None = Field(default=None, max_length=500)
    subscription_url: str | None = Field(default=None, max_length=1000)
    subscription_domain: str | None = Field(default=None, max_length=255)
    subscription_scheme: str | None = Field(default=None, max_length=20)
    expected_node_host: str | None = Field(default=None, max_length=255)
    sni: str | None = Field(default=None, max_length=255)
    rathole_endpoint: str | None = Field(default=None, max_length=255)
    tunnel_mode: str | None = Field(default=None, max_length=80)
    notes: str | None = Field(default=None, max_length=2000)
    os: str | None = Field(default=None, max_length=120)
    arch: str | None = Field(default=None, max_length=80)
    tags: list[str] = Field(default_factory=list)


class VpsServerUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    host: str | None = Field(default=None, min_length=1, max_length=255)
    port: int | None = Field(default=None, ge=1, le=65535)
    auth_type: str | None = Field(default=None, max_length=40)
    ssh_user: str | None = Field(default=None, min_length=1, max_length=80)
    private_key: str | None = Field(default=None, min_length=16, max_length=20000)
    host_key_fingerprint: str | None = Field(default=None, max_length=160)
    trust_host_key: bool | None = None
    provider: str | None = Field(default=None, max_length=80)
    region: str | None = Field(default=None, max_length=120)
    environment: str | None = Field(default=None, max_length=40)
    status: str | None = Field(default=None, max_length=40)
    ssh_status: str | None = Field(default=None, max_length=40)
    sing_box_status: str | None = Field(default=None, max_length=40)
    sing_box_version: str | None = Field(default=None, max_length=80)
    nginx_status: str | None = Field(default=None, max_length=40)
    nginx_version: str | None = Field(default=None, max_length=80)
    certificate_days: int | None = Field(default=None)
    load_15m: str | None = Field(default=None, max_length=40)
    memory_percent: int | None = Field(default=None, ge=0, le=100)
    disk_percent: int | None = Field(default=None, ge=0, le=100)
    subscription_total: int | None = Field(default=None, ge=0)
    subscription_healthy: int | None = Field(default=None, ge=0)
    subscription_status: str | None = Field(default=None, max_length=40)
    public_endpoint: str | None = Field(default=None, max_length=500)
    subscription_url: str | None = Field(default=None, max_length=1000)
    subscription_domain: str | None = Field(default=None, max_length=255)
    subscription_scheme: str | None = Field(default=None, max_length=20)
    expected_node_host: str | None = Field(default=None, max_length=255)
    sni: str | None = Field(default=None, max_length=255)
    rathole_endpoint: str | None = Field(default=None, max_length=255)
    tunnel_mode: str | None = Field(default=None, max_length=80)
    notes: str | None = Field(default=None, max_length=2000)
    os: str | None = Field(default=None, max_length=120)
    arch: str | None = Field(default=None, max_length=80)
    tags: list[str] | None = Field(default=None)


class VpsInstallPlanRequest(BaseModel):
    server_id: int
    config: dict[str, Any] = Field(default_factory=dict)


class VpsOperationRequest(BaseModel):
    operation_type: str = Field(..., min_length=1, max_length=80)
    confirm: bool = False
    config: dict[str, Any] = Field(default_factory=dict)


class VpsInventorySyncRequest(BaseModel):
    names: list[str] = Field(default_factory=list)
    path: str | None = Field(default=None, max_length=1000)


class VpsBootstrapRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    host: str = Field(..., min_length=1, max_length=255)
    port: int = Field(default=22, ge=1, le=65535)
    ssh_user: str = Field(default="root", min_length=1, max_length=80)
    password: str = Field(..., min_length=1, max_length=4096)
    provider: str | None = Field(default=None, max_length=80)
    region: str | None = Field(default=None, max_length=120)
    environment: str = Field(default="prod", max_length=40)
    tags: list[str] = Field(default_factory=list)
    config: dict[str, Any] = Field(default_factory=dict)
    run_install: bool = False
    confirm_install: bool = False


@router.get("/servers")
async def servers(session: AsyncSession = Depends(get_session)):
    rows = (await session.execute(select(Server).order_by(desc(Server.updated_at), desc(Server.id)))).scalars().all()
    rows = inventory_managed_servers(rows)
    for row in rows:
        scrub_server_secrets(row)
        session.add(row)
    return [serialize_server(row) for row in rows]


@router.get("/servers/{server_id}/subscription-url", dependencies=[Depends(require_admin)])
async def server_subscription_url(server_id: int, session: AsyncSession = Depends(get_session)):
    server = await _get_server(session, server_id)
    try:
        return await run_in_threadpool(resolve_vps_subscription_url, await _server_execution_snapshot(session, server))
    except VpsSubscriptionUrlError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post("/bootstrap", dependencies=[Depends(require_admin)])
async def bootstrap_vps(payload: VpsBootstrapRequest, session: AsyncSession = Depends(get_session)):
    try:
        return await bootstrap_vps_server(session, payload.model_dump())
    except VpsBootstrapError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail()) from exc


@router.post("/servers", dependencies=[Depends(require_admin)])
async def create_server(payload: VpsServerRequest, session: AsyncSession = Depends(get_session)):
    raw = payload.model_dump()
    private_key = raw.pop("private_key", None)
    host_key_fingerprint = raw.pop("host_key_fingerprint", None)
    trust_host_key = bool(raw.pop("trust_host_key", False))
    data = _clean_server_payload(raw)
    data["tags"] = _clean_tags(data["tags"])
    server = Server(**data)
    scrub_server_secrets(server)
    session.add(server)
    await session.flush()
    if private_key:
        host_key_fingerprint = host_key_fingerprint or await run_in_threadpool(collect_server_host_key_fingerprint, server)
        await save_server_private_key(
            session,
            server,
            username=server.ssh_user,
            private_key=private_key,
            host_key_fingerprint=host_key_fingerprint,
            trust_host_key=trust_host_key,
        )
    await ensure_default_capabilities(session, server)
    await _sync_network_profile(session, server)
    await session.refresh(server)
    return serialize_server(server)


@router.patch("/servers/{server_id}", dependencies=[Depends(require_admin)])
async def update_server(server_id: int, payload: VpsServerUpdateRequest, session: AsyncSession = Depends(get_session)):
    server = await _get_server(session, server_id)
    raw = payload.model_dump(exclude_unset=True)
    private_key = raw.pop("private_key", None)
    host_key_fingerprint = raw.pop("host_key_fingerprint", None)
    trust_host_key = bool(raw.pop("trust_host_key", False))
    data = _clean_server_payload(raw, partial=True)
    if "tags" in data and data["tags"] is not None:
        data["tags"] = _clean_tags(data["tags"])
    for key, value in data.items():
        setattr(server, key, value)
    scrub_server_secrets(server)
    session.add(server)
    await session.flush()
    if private_key:
        host_key_fingerprint = host_key_fingerprint or await run_in_threadpool(collect_server_host_key_fingerprint, server)
        await save_server_private_key(
            session,
            server,
            username=server.ssh_user,
            private_key=private_key,
            host_key_fingerprint=host_key_fingerprint,
            trust_host_key=trust_host_key,
        )
    await ensure_default_capabilities(session, server)
    await _sync_network_profile(session, server)
    await session.refresh(server)
    return serialize_server(server)


@router.delete("/servers/{server_id}", dependencies=[Depends(require_admin)])
async def delete_server(server_id: int, session: AsyncSession = Depends(get_session)):
    server = await _get_server(session, server_id)
    await session.delete(server)
    await session.flush()
    return {"id": server_id, "deleted": True}


@router.post("/servers/{server_id}/check")
async def check_server(server_id: int, session: AsyncSession = Depends(get_session)):
    server = await _get_server(session, server_id)
    result = await run_in_threadpool(detect_server_state, await _server_execution_snapshot(session, server))
    apply_probe_result(server, result)
    session.add(server)
    await session.flush()
    if result.get("status") == "available":
        await probe_server_capabilities(session, server)
    else:
        await ensure_default_capabilities(session, server)
    await _sync_network_profile(session, server)
    await session.refresh(server)
    return {"server": serialize_server(server), "check": result}


@router.get("/inventory/diff")
async def inventory_diff(path: str | None = Query(default=None, max_length=1000), session: AsyncSession = Depends(get_session)):
    try:
        inventory = await run_in_threadpool(read_sing_box_inventory, path)
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    rows = inventory_managed_servers((await session.execute(select(Server).order_by(Server.name))).scalars().all())
    return build_inventory_diff(rows, inventory)


@router.post("/inventory/sync", dependencies=[Depends(require_admin)])
async def inventory_sync(payload: VpsInventorySyncRequest, session: AsyncSession = Depends(get_session)):
    try:
        return await sync_sing_box_inventory(session, names=payload.names or None, path=payload.path)
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.get("/servers/{server_id}/operations")
async def server_operations(server_id: int, session: AsyncSession = Depends(get_session)):
    await _get_server(session, server_id)
    rows = (
        await session.execute(
            select(OpsTask)
            .where(OpsTask.source == "vps", OpsTask.server_id == server_id)
            .order_by(desc(OpsTask.created_at), desc(OpsTask.id))
            .limit(20)
        )
    ).scalars().all()
    return [serialize_operation(row) for row in rows]


@router.post("/servers/{server_id}/operations", dependencies=[Depends(require_admin)])
async def create_server_operation(server_id: int, payload: VpsOperationRequest, session: AsyncSession = Depends(get_session)):
    server = await _get_server(session, server_id)
    operation_type = payload.operation_type.strip()
    if payload.config and operation_type in {"install", "reconfigure", "update-sni"}:
        _apply_install_config(server, payload.config)
        scrub_server_secrets(server)
        session.add(server)
        await session.flush()
        await session.refresh(server)
    try:
        prepared = await run_in_threadpool(
            prepare_vps_operation,
            await _server_execution_snapshot(session, server),
            operation_type,
            confirm=payload.confirm,
            config=payload.config,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    probe_result = (prepared.get("result") or {}).get("probe_result")
    if isinstance(probe_result, dict):
        apply_probe_result(server, probe_result)
        session.add(server)
        await session.flush()
        if probe_result.get("status") == "available":
            await probe_server_capabilities(session, server)
        else:
            await ensure_default_capabilities(session, server)
    task = OpsTask(
        server_id=server.id,
        source="vps",
        title=prepared["title"],
        task_type=prepared["task_type"],
        status=prepared["status"],
        risk_level=prepared["risk_level"],
        plan=prepared["plan"],
        steps=prepared["steps"],
        confirmations=prepared["confirmations"],
        result=prepared["result"],
    )
    session.add(task)
    await session.flush()
    await session.refresh(task)
    await session.refresh(server)
    return {"operation": serialize_operation(task), "server": serialize_server(server)}


@router.post("/install-plan", dependencies=[Depends(require_admin)])
async def install_plan(payload: VpsInstallPlanRequest, session: AsyncSession = Depends(get_session)):
    server = await _get_server(session, payload.server_id)
    config = _apply_install_config(server, payload.config)
    scrub_server_secrets(server)
    plan = build_install_plan(server, config)
    session.add(server)
    await session.flush()
    await session.refresh(server)
    plan["server"] = serialize_server(server)
    return plan


async def _get_server(session: AsyncSession, server_id: int) -> Server:
    server = await session.get(Server, server_id)
    if server is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="VPS 不存在")
    return server


def _clean_tags(tags: list[str]) -> list[str]:
    cleaned: list[str] = []
    for tag in tags:
        value = str(tag).strip()
        if value and value not in cleaned:
            cleaned.append(value[:40])
    return cleaned


def _clean_server_payload(data: dict[str, Any], *, partial: bool = False) -> dict[str, Any]:
    data = dict(data)
    data.pop("subscription_url", None)
    auth_type = data.get("auth_type")
    if auth_type is not None and auth_type not in {"ssh-key", "local-docker-socket"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="当前仅支持免密 SSH 或本机连接")
    if "subscription_scheme" in data:
        scheme = data.get("subscription_scheme")
        if scheme in ("", None):
            data["subscription_scheme"] = None
        elif str(scheme).lower() in {"http", "https"}:
            data["subscription_scheme"] = str(scheme).lower()
        else:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="订阅协议只能是 http 或 https")
    return data


def _clean_install_config(config: dict[str, Any]) -> dict[str, Any]:
    allowed = {
        "node_name",
        "region_label",
        "sni",
        "protocols",
        "warp_enabled",
        "web_entry",
        "subscription_domain",
        "subscription_scheme",
        "expected_node_host",
        "blocked_domains",
        "template",
    }
    cleaned = {key: value for key, value in config.items() if key in allowed}
    protocols = cleaned.get("protocols")
    if isinstance(protocols, list):
        cleaned["protocols"] = [str(item)[:40] for item in protocols if str(item).strip()]
    elif protocols is not None:
        cleaned["protocols"] = [str(protocols)[:40]]
    blocked_domains = cleaned.get("blocked_domains")
    if isinstance(blocked_domains, list):
        cleaned["blocked_domains"] = [str(item)[:255] for item in blocked_domains if str(item).strip()]
    elif blocked_domains:
        cleaned["blocked_domains"] = [str(blocked_domains)[:255]]
    return cleaned


def _apply_install_config(server: Server, raw_config: dict[str, Any]) -> dict[str, Any]:
    config = _clean_install_config(raw_config)
    existing_detected = (server.install_config or {}).get("detected")
    if existing_detected and "detected" not in config:
        config["detected"] = existing_detected
    server.install_config = config
    if config.get("subscription_domain"):
        server.subscription_domain = str(config["subscription_domain"])
    if config.get("subscription_scheme"):
        server.subscription_scheme = str(config["subscription_scheme"])
    if config.get("expected_node_host"):
        server.expected_node_host = str(config["expected_node_host"])
    if config.get("sni"):
        server.sni = str(config["sni"])
    return config


def serialize_operation(task: OpsTask) -> dict[str, Any]:
    return {
        "id": task.id,
        "server_id": task.server_id,
        "title": task.title,
        "task_type": task.task_type,
        "status": task.status,
        "risk_level": task.risk_level,
        "plan": task.plan,
        "steps": task.steps,
        "confirmations": task.confirmations,
        "result": task.result,
        "created_at": task.created_at,
        "updated_at": task.updated_at,
    }


def _server_runtime_snapshot(server: Server) -> SimpleNamespace:
    return SimpleNamespace(
        id=server.id,
        name=server.name,
        host=server.host,
        port=server.port,
        auth_type=server.auth_type,
        ssh_user=server.ssh_user,
        provider=server.provider,
        region=server.region,
        environment=server.environment,
        status=server.status,
        ssh_status=server.ssh_status,
        ssh_latency_ms=server.ssh_latency_ms,
        sing_box_status=server.sing_box_status,
        sing_box_version=server.sing_box_version,
        nginx_status=server.nginx_status,
        nginx_version=server.nginx_version,
        certificate_days=server.certificate_days,
        load_15m=server.load_15m,
        memory_percent=server.memory_percent,
        disk_percent=server.disk_percent,
        subscription_total=server.subscription_total,
        subscription_healthy=server.subscription_healthy,
        subscription_status=server.subscription_status,
        public_endpoint=server.public_endpoint,
        subscription_url=server.subscription_url,
        subscription_domain=server.subscription_domain,
        subscription_scheme=server.subscription_scheme,
        expected_node_host=server.expected_node_host,
        sni=server.sni,
        rathole_endpoint=server.rathole_endpoint,
        tunnel_mode=server.tunnel_mode,
        notes=server.notes,
        install_config=dict(server.install_config or {}),
        os=server.os,
        arch=server.arch,
        tags=list(server.tags or []),
        last_checked_at=server.last_checked_at,
        created_at=server.created_at,
        updated_at=server.updated_at,
    )


async def _server_execution_snapshot(session: AsyncSession, server: Server) -> SimpleNamespace:
    snapshot = _server_runtime_snapshot(server)
    if is_local_server(server):
        return snapshot
    credential = await get_server_credential(session, server.id, required=False)
    if credential is None:
        snapshot.credential_status = "missing"
        snapshot.credential_host_key_status = "unknown"
        return snapshot
    snapshot.credential_status = credential.status
    snapshot.credential_username = credential.username
    snapshot.credential_host_key_fingerprint = credential.host_key_fingerprint
    snapshot.credential_host_key_status = credential.host_key_status
    if credential.status == "available" and credential.host_key_status == "trusted":
        snapshot.execution_private_key = await read_server_private_key(session, server.id)
    return snapshot


async def _sync_network_profile(session: AsyncSession, server: Server) -> ServerNetworkProfile:
    profile = await session.scalar(select(ServerNetworkProfile).where(ServerNetworkProfile.server_id == server.id))
    if profile is None:
        profile = ServerNetworkProfile(server_id=server.id)
    profile.sing_box_status = server.sing_box_status
    profile.sing_box_version = server.sing_box_version
    profile.nginx_status = server.nginx_status
    profile.nginx_version = server.nginx_version
    profile.certificate_days = server.certificate_days
    profile.public_endpoint = server.public_endpoint
    profile.subscription_url = server.subscription_url
    profile.subscription_domain = server.subscription_domain
    profile.subscription_scheme = server.subscription_scheme
    profile.expected_node_host = server.expected_node_host
    profile.sni = server.sni
    profile.rathole_endpoint = server.rathole_endpoint
    profile.tunnel_mode = server.tunnel_mode
    profile.detected_config = dict((server.install_config or {}).get("detected") or {})
    session.add(profile)
    await session.flush()
    return profile
