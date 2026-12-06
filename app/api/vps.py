from __future__ import annotations

import hmac
from types import SimpleNamespace
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, desc, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.database import SessionLocal, get_session
from app.core.deps import get_current_user, require_admin
from app.models import AppInstance, OpsTask, Server, ServerCapability, ServerCredential, ServerNetworkProfile
from app.services.capability_service import ensure_default_capabilities, probe_server_capabilities
from app.services.credential_service import (
    collect_server_host_key_fingerprint,
    confirm_server_host_key,
    get_server_credential,
    read_server_private_key,
    save_server_private_key,
    serialize_credential_status,
)
from app.services.runner_service import is_local_server
from app.services.vps_service import (
    apply_probe_result,
    bootstrap_vps_server,
    build_install_plan,
    detect_server_state,
    prepare_vps_operation,
    redact_text,
    inventory_managed_servers,
    resolve_vps_subscription_url,
    run_sing_box_plus_install,
    validate_king_config,
    scrub_sensitive_payload,
    scrub_server_secrets,
    serialize_server,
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


class VpsBootstrapHostKeyRequest(BaseModel):
    fingerprint: str = Field(..., min_length=1, max_length=160)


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


async def _bootstrap_task(session: AsyncSession, operation_id: int) -> OpsTask:
    task = await session.get(OpsTask, operation_id)
    if task is None or task.source != "vps" or task.task_type != "vps_bootstrap":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="接入任务不存在")
    return task


async def _bootstrap_context(session: AsyncSession, task: OpsTask):
    server = await _get_server(session, task.server_id)
    result = task.result or {}
    if (
        server.host != result.get("host")
        or server.port != result.get("port")
        or server.ssh_user != result.get("ssh_user")
    ):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="服务器连接信息已更改，请重新发起接入")
    credential = await get_server_credential(session, server.id)
    assert credential is not None
    expected_key = str(result.get("ssh_key_fingerprint") or "")
    if not expected_key or not hmac.compare_digest(credential.fingerprint or "", expected_key):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="SSH 凭据已更改，请重新发起接入")
    return server, credential


def _bootstrap_progress(task: OpsTask, server: Server, credential) -> dict[str, Any]:
    result = task.result or {}
    return {
        "status": task.status,
        "created": bool(result.get("created")),
        "server": serialize_server(server),
        "operation": serialize_operation(task),
        "steps": task.steps,
        "key": {"fingerprint": result.get("key_fingerprint") or "", "public_key_path": ""},
        "credential_status": serialize_credential_status(credential),
        "host_key_probe": result.get("host_key_probe"),
        "install": result.get("install"),
    }


@router.get("/bootstrap/{operation_id}", dependencies=[Depends(require_admin)])
async def bootstrap_progress(operation_id: int, session: AsyncSession = Depends(get_session)):
    task = await _bootstrap_task(session, operation_id)
    server, credential = await _bootstrap_context(session, task)
    return _bootstrap_progress(task, server, credential)


@router.post("/bootstrap/{operation_id}/confirm-host-key", dependencies=[Depends(require_admin)])
async def confirm_bootstrap_host_key(
    operation_id: int,
    payload: VpsBootstrapHostKeyRequest,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
):
    task = await _bootstrap_task(session, operation_id)
    server, credential = await _bootstrap_context(session, task)
    task_result = dict(task.result or {})
    probe = task_result.get("host_key_probe") or {}
    expected = str(probe.get("fingerprint") or "")
    if not expected or not hmac.compare_digest(payload.fingerprint.strip(), expected):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="主机指纹与接入时不一致，请重新发起接入")
    if task.status != "waiting_confirmation":
        return _bootstrap_progress(task, server, credential)

    credential = await confirm_server_host_key(
        session,
        server.id,
        fingerprint=expected,
        previous_fingerprint=str(probe.get("previous_fingerprint") or "") if probe.get("changed") else None,
    )
    run_install = bool(task_result.get("run_install"))
    authorized = bool(task_result.get("confirm_install"))
    next_status = "running" if run_install and authorized else "waiting_confirmation" if run_install else "success"
    steps = [dict(step) for step in task.steps]
    for step in steps:
        if step.get("label") == "确认主机指纹":
            step.update(status="done", detail="服务器主机指纹已确认")
        elif step.get("label") == "安装脚本" and next_status == "running":
            step.update(status="running", detail="正在安装 Sing-Box-Plus")
        elif step.get("label") == "安装脚本" and run_install and not authorized:
            step.update(status="pending", detail="请先确认安装风险")
    task_result["credential_status"] = serialize_credential_status(credential)
    task_result["summary"] = (
        "主机指纹已确认，正在安装 Sing-Box-Plus" if next_status == "running"
        else "主机指纹已确认，安装等待风险确认" if run_install
        else "免密 SSH 已配置，主机指纹已确认"
    )
    task_result["next_step"] = (
        "等待安装和验证完成。" if next_status == "running"
        else "确认安装风险后再执行安装。" if run_install
        else "可在服务器资产中查看连接状态。"
    )
    confirmations = [] if next_status != "waiting_confirmation" else [
        {
            "title": "安装 Sing-Box-Plus",
            "message": f"目标服务器：{server.name}；确认后会写入远端服务配置并启动服务。",
            "status": "waiting_confirmation",
            "action": {"operation_type": "bootstrap_install", "server_id": server.id},
        }
    ]
    claimed = await session.execute(
        update(OpsTask)
        .where(OpsTask.id == task.id, OpsTask.status == "waiting_confirmation")
        .values(
            status=next_status,
            steps=scrub_sensitive_payload(steps),
            confirmations=confirmations,
            result=scrub_sensitive_payload(task_result),
        )
        .execution_options(synchronize_session=False)
    )
    if claimed.rowcount != 1:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="接入任务状态已更新，请刷新查看")
    await session.commit()
    await session.refresh(task)
    if next_status == "running":
        background_tasks.add_task(_run_bootstrap_install, task.id)
    return _bootstrap_progress(task, server, credential)


async def _run_bootstrap_install(operation_id: int) -> None:
    async with SessionLocal() as session:
        task = await _bootstrap_task(session, operation_id)
        if task.status != "running":
            return
        install_result: dict[str, Any]
        server: Server | None = None
        try:
            server, credential = await _bootstrap_context(session, task)
            expected = str(((task.result or {}).get("host_key_probe") or {}).get("fingerprint") or "")
            if credential.host_key_status != "trusted" or not hmac.compare_digest(credential.host_key_fingerprint or "", expected):
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="服务器主机指纹尚未确认或已变更")
            snapshot = await _server_execution_snapshot(session, server)
            install_config = dict((task.result or {}).get("install_config") or {})
            await session.commit()
            install_result = await run_in_threadpool(run_sing_box_plus_install, snapshot, install_config)
        except Exception as exc:
            detail = exc.detail if isinstance(exc, HTTPException) else f"安装执行异常（{type(exc).__name__}）"
            install_result = {
                "status": "failed",
                "steps": [
                    {"label": "安装脚本", "status": "failed", "detail": redact_text(str(detail) or type(exc).__name__)},
                    {"label": "安装验证", "status": "pending", "detail": "安装未完成"},
                ],
            }
        task = await _bootstrap_task(session, operation_id)
        steps = [dict(step) for step in task.steps if step.get("label") not in {"安装脚本", "安装验证"}]
        steps.extend(install_result.get("steps") or [])
        task.status = str(install_result.get("status") or "failed")
        task.steps = scrub_sensitive_payload(steps)
        task_result = dict(task.result or {})
        task_result["install"] = scrub_sensitive_payload(install_result)
        task_result["summary"] = "免密 SSH 已配置，Sing-Box-Plus 已完成安装验证" if task.status == "success" else "安装未完成，请查看任务步骤"
        task_result["next_step"] = "查看 VPS 运行状态和订阅入口。" if task.status == "success" else "检查失败步骤后重新执行安装。"
        task.result = scrub_sensitive_payload(task_result)
        probe_result = install_result.get("probe_result")
        if server is not None and isinstance(probe_result, dict):
            await session.refresh(server)
            apply_probe_result(server, probe_result)
            scrub_server_secrets(server)
            session.add(server)
        session.add(task)
        await session.commit()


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
    if data.get("auth_type") is not None and data["auth_type"] != server.auth_type:
        await _ensure_no_app_instances(session, server_id, "修改连接方式")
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
    await _ensure_no_app_instances(session, server_id, "删除")
    await session.execute(delete(ServerCredential).where(ServerCredential.server_id == server_id))
    await session.execute(delete(ServerCapability).where(ServerCapability.server_id == server_id))
    await session.execute(delete(ServerNetworkProfile).where(ServerNetworkProfile.server_id == server_id))
    await session.delete(server)
    await session.flush()
    return {"id": server_id, "deleted": True}


async def _ensure_no_app_instances(session: AsyncSession, server_id: int, action: str) -> None:
    name = await session.scalar(
        select(AppInstance.name).where(AppInstance.server_id == server_id).order_by(AppInstance.id).limit(1)
    )
    if name is not None:
        raise HTTPException(
            status_code=409,
            detail=f"服务器仍关联应用实例“{name}”，请先处理关联的应用实例，再{action}服务器。",
        )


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
async def inventory_diff():
    return {
        "summary": {"total": 0, "missing_in_stackpilot": 0, "missing_in_inventory": 0, "drift": 0},
        "items": [],
    }


@router.post("/inventory/sync", dependencies=[Depends(require_admin)])
async def inventory_sync():
    return {
        "created": 0,
        "updated": 0,
        "exported": 0,
        "diff": {
            "summary": {"total": 0, "missing_in_stackpilot": 0, "missing_in_inventory": 0, "drift": 0},
            "items": [],
        },
    }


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
    if payload.config and operation_type in {"install", "reconfigure"}:
        try:
            validate_king_config(payload.config)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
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
    try:
        validate_king_config(payload.config)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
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
