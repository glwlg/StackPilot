import asyncio
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect, status
from starlette.websockets import WebSocketState
from starlette.concurrency import run_in_threadpool

from app.core.deps import get_current_user, require_admin
from app.core.database import SessionLocal, get_session
from app.core.websocket_auth import authenticate_websocket_admin
from app.models import AppInstance
from app.services.target_service import capabilities_for_servers, capability_status, resolve_target_scope
from app.services import docker_service, docker_target, managed_compose
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

router = APIRouter(prefix="/docker", tags=["docker"], dependencies=[Depends(get_current_user), Depends(docker_target.request_scope_dependency)])
websocket_router = APIRouter(prefix="/docker", tags=["docker"])
DOCKER_TARGET_UNAVAILABLE = "当前目标不支持 Docker 管理，请切换具备 Docker 能力的服务器或重新探测能力。"


class ContainerActionRequest(BaseModel):
    action: str = Field(..., pattern="^(start|stop|restart)$")


class RemoveRequest(BaseModel):
    force: bool = False


class BatchNetworkDeleteRequest(BaseModel):
    network_ids: list[str] = Field(..., min_length=1, max_length=200)


class BatchImageDeleteRequest(BaseModel):
    image_ids: list[str] = Field(..., min_length=1, max_length=200)
    force: bool = False


class BatchVolumeDeleteRequest(BaseModel):
    volume_names: list[str] = Field(..., min_length=1, max_length=200)
    force: bool = False


class PullImageRequest(BaseModel):
    image: str = Field(..., min_length=1, max_length=240)
    registry_config_dir: str = Field(default="", max_length=4096)


class ComposeActionRequest(BaseModel):
    action: str = Field(..., pattern="^(start|stop|restart|up|down)$")
    config_path: str | None = Field(default=None, min_length=1, max_length=1000)


class ComposeUpdateRequest(BaseModel):
    config_path: str | None = Field(default=None, min_length=1, max_length=1000)


class ComposeVolumeSelection(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    fingerprint: str = Field(..., min_length=64, max_length=64)


class ComposeBindSelection(BaseModel):
    path: str = Field(..., min_length=1, max_length=4096)
    fingerprint: str = Field(..., min_length=64, max_length=64)


class ComposeDeleteRequest(BaseModel):
    delete_manifest: bool = False
    volumes: list[ComposeVolumeSelection] = Field(default_factory=list, max_length=200)
    binds: list[ComposeBindSelection] = Field(default_factory=list, max_length=200)


class ContainerExecRequest(BaseModel):
    command: str = Field(..., min_length=1, max_length=4000)
    workdir: str = Field(default="", max_length=400)
    user: str = Field(default="", max_length=120)


class ComposeConfigRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=200000)
    config_path: str | None = Field(default=None, min_length=1, max_length=1000)
    baseline_sha256: str | None = Field(default=None, min_length=64, max_length=64)


def _terminal_dimension(value: str | None, default: int, minimum: int, maximum: int) -> int:
    try:
        return max(minimum, min(int(value or default), maximum))
    except ValueError:
        return default


@websocket_router.websocket("/containers/{container_id}/terminal")
async def container_terminal(websocket: WebSocket, container_id: str):
    async with docker_target.request_scope():
        await _container_terminal(websocket, container_id)


async def _container_terminal(websocket: WebSocket, container_id: str):
    user = await authenticate_websocket_admin(websocket)
    if user is None:
        return
    await websocket.accept()
    cols = _terminal_dimension(websocket.query_params.get("cols"), 120, 20, 240)
    rows = _terminal_dimension(websocket.query_params.get("rows"), 30, 6, 80)
    workdir = str(websocket.query_params.get("workdir") or "")[:400]
    exec_user = str(websocket.query_params.get("user") or "")[:120]
    target_scope = str(websocket.query_params.get("target_scope") or "").strip()
    session: docker_service.DockerExecSession | None = None
    input_task: asyncio.Task[None] | None = None
    output_task: asyncio.Task[None] | None = None
    try:
        await websocket.send_json({"type": "status", "status": "connecting"})
        if not target_scope:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="请选择单台 Docker 目标服务器")
        async with SessionLocal() as db:
            await _ensure_local_docker_target(db, target_scope)
        session = await run_in_threadpool(
            docker_service.open_container_exec_session,
            container_id,
            cols=cols,
            rows=rows,
            workdir=workdir,
            user=exec_user,
        )
        await websocket.send_json(
            {
                "type": "status",
                "status": "connected",
                "container_id": session.container_id,
                "container_name": session.container_name,
                "shell": session.shell,
            }
        )
        input_task = asyncio.create_task(_receive_terminal_input(websocket, session))
        output_task = asyncio.create_task(_stream_exec_output(websocket, session))
        done, pending = await asyncio.wait(
            {input_task, output_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        for task in done:
            exc = task.exception()
            if exc is not None:
                raise exc
    except WebSocketDisconnect:
        pass
    except HTTPException as exc:
        await _send_terminal_error(websocket, _http_detail_message(exc.detail))
    except Exception:
        await _send_terminal_error(websocket, "终端会话已断开，请刷新容器状态后重试。")
    finally:
        pending_tasks = [task for task in (input_task, output_task) if task is not None and not task.done()]
        for task in pending_tasks:
            task.cancel()
        if pending_tasks:
            await asyncio.gather(*pending_tasks, return_exceptions=True)
        if session is not None:
            await run_in_threadpool(session.close)
        if websocket.application_state == WebSocketState.CONNECTED:
            await websocket.close()


async def _receive_terminal_input(websocket: WebSocket, session: docker_service.DockerExecSession) -> None:
    while True:
        payload = await websocket.receive_json()
        message_type = str(payload.get("type") or "")
        if message_type == "input":
            data = str(payload.get("data") or "")
            if len(data) <= 8192:
                await run_in_threadpool(session.write_input, data)
        elif message_type == "resize":
            cols = _terminal_dimension(_payload_text(payload.get("cols")), 120, 20, 240)
            rows = _terminal_dimension(_payload_text(payload.get("rows")), 30, 6, 80)
            await run_in_threadpool(session.resize, cols, rows)
        elif message_type == "close":
            return


async def _stream_exec_output(websocket: WebSocket, session: docker_service.DockerExecSession) -> None:
    while True:
        chunk = await run_in_threadpool(session.read_output)
        if chunk is None:
            await asyncio.sleep(0.02)
            continue
        if chunk == b"":
            exit_code = await run_in_threadpool(session.exit_code)
            await websocket.send_json({"type": "closed", "exit_code": exit_code})
            return
        await websocket.send_json({"type": "output", "data": chunk.decode("utf-8", errors="replace")})


async def _send_terminal_error(websocket: WebSocket, message: str) -> None:
    if websocket.application_state == WebSocketState.CONNECTED:
        await websocket.send_json({"type": "error", "message": message})


def _payload_text(value: Any) -> str | None:
    return str(value) if value is not None else None


def _http_detail_message(detail: Any) -> str:
    if isinstance(detail, dict):
        message = detail.get("message") or detail.get("error") or detail.get("detail")
        return str(message) if message else str(detail)
    return str(detail)


@router.get("/summary")
async def summary(target_scope: str = Query(..., min_length=1, max_length=2000), session: AsyncSession = Depends(get_session)):
    await _ensure_local_docker_target(session, target_scope)
    return await run_in_threadpool(docker_service.docker_summary)


@router.get("/containers")
async def containers(include_stats: bool = False, target_scope: str = Query(..., min_length=1, max_length=2000), session: AsyncSession = Depends(get_session)):
    await _ensure_local_docker_target(session, target_scope)
    return await run_in_threadpool(docker_service.list_containers, all_containers=True, include_stats=include_stats)


@router.get("/containers/{container_id}")
async def container_detail(
    container_id: str,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    await _ensure_local_docker_target(session, target_scope)
    return await run_in_threadpool(docker_service.container_detail, container_id)


@router.get("/containers/{container_id}/logs")
async def container_logs(
    container_id: str,
    tail: int = 300,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    await _ensure_local_docker_target(session, target_scope)
    logs = await run_in_threadpool(docker_service.container_logs, container_id, tail=tail)
    return {"container_id": container_id, "logs": logs}


@router.post("/containers/{container_id}/actions", dependencies=[Depends(require_admin)])
async def container_action(
    container_id: str,
    payload: ContainerActionRequest,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    await _ensure_local_docker_target(session, target_scope)
    return await run_in_threadpool(docker_service.container_action, container_id, payload.action)


@router.delete("/containers/{container_id}", dependencies=[Depends(require_admin)])
async def remove_container(
    container_id: str,
    payload: RemoveRequest | None = None,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    await _ensure_local_docker_target(session, target_scope)
    options = payload or RemoveRequest()
    return await run_in_threadpool(docker_service.remove_container, container_id, options.force)


@router.post("/containers/{container_id}/exec", dependencies=[Depends(require_admin)])
async def container_exec(
    container_id: str,
    payload: ContainerExecRequest,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    await _ensure_local_docker_target(session, target_scope)
    return await run_in_threadpool(
        docker_service.exec_in_container,
        container_id,
        payload.command,
        payload.workdir,
        payload.user,
    )


@router.get("/images")
async def images(target_scope: str = Query(..., min_length=1, max_length=2000), session: AsyncSession = Depends(get_session)):
    await _ensure_local_docker_target(session, target_scope)
    return await run_in_threadpool(docker_service.list_images)


@router.get("/images/cleanup-plan")
async def image_cleanup_plan(target_scope: str = Query(..., min_length=1, max_length=2000), session: AsyncSession = Depends(get_session)):
    await _ensure_local_docker_target(session, target_scope)
    return await run_in_threadpool(docker_service.image_cleanup_plan)


@router.post("/images/pull", dependencies=[Depends(require_admin)])
async def pull_image(
    payload: PullImageRequest,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    await _ensure_local_docker_target(session, target_scope)
    return await run_in_threadpool(docker_service.pull_image, payload.image, payload.registry_config_dir)


@router.delete("/images", dependencies=[Depends(require_admin)])
async def remove_images(
    payload: BatchImageDeleteRequest,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    await _ensure_local_docker_target(session, target_scope)
    return await run_in_threadpool(docker_service.remove_images, payload.image_ids, payload.force)


@router.delete("/images/{image_id}", dependencies=[Depends(require_admin)])
async def remove_image(
    image_id: str,
    payload: RemoveRequest | None = None,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    await _ensure_local_docker_target(session, target_scope)
    options = payload or RemoveRequest()
    return await run_in_threadpool(docker_service.remove_image, image_id, options.force)


@router.get("/volumes")
async def volumes(target_scope: str = Query(..., min_length=1, max_length=2000), session: AsyncSession = Depends(get_session)):
    await _ensure_local_docker_target(session, target_scope)
    return await run_in_threadpool(docker_service.list_volumes)


@router.delete("/volumes", dependencies=[Depends(require_admin)])
async def remove_volumes(
    payload: BatchVolumeDeleteRequest,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    await _ensure_local_docker_target(session, target_scope)
    return await run_in_threadpool(docker_service.remove_volumes, payload.volume_names, payload.force)


@router.delete("/volumes/{volume_name}", dependencies=[Depends(require_admin)])
async def remove_volume(
    volume_name: str,
    payload: RemoveRequest | None = None,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    await _ensure_local_docker_target(session, target_scope)
    options = payload or RemoveRequest()
    return await run_in_threadpool(docker_service.remove_volume, volume_name, options.force)


@router.get("/networks")
async def networks(target_scope: str = Query(..., min_length=1, max_length=2000), session: AsyncSession = Depends(get_session)):
    await _ensure_local_docker_target(session, target_scope)
    return await run_in_threadpool(docker_service.list_networks)


@router.delete("/networks", dependencies=[Depends(require_admin)])
async def remove_networks(
    payload: BatchNetworkDeleteRequest,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    await _ensure_local_docker_target(session, target_scope)
    return await run_in_threadpool(docker_service.remove_networks, payload.network_ids)


@router.delete("/networks/{network_id}", dependencies=[Depends(require_admin)])
async def remove_network(
    network_id: str,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    await _ensure_local_docker_target(session, target_scope)
    return await run_in_threadpool(docker_service.remove_network, network_id)


@router.get("/compose-projects")
async def compose_projects(target_scope: str = Query(..., min_length=1, max_length=2000), session: AsyncSession = Depends(get_session)):
    target = await _ensure_local_docker_target(session, target_scope)
    instances = (await session.execute(select(AppInstance).where(AppInstance.server_id == target.id))).scalars().all()
    excluded = {
        row.compose_project for row in instances
        if (row.config or {}).get("runtime", "docker") == "docker"
    }
    associated = {
        row.compose_project: row.id for row in instances
        if (row.config or {}).get("runtime") == "compose"
    }
    management = {
        row.compose_project: (row.config or {}).get("management")
        for row in instances if (row.config or {}).get("runtime") == "compose"
    }
    projects = await run_in_threadpool(docker_service.list_compose_projects, excluded)
    for project in projects:
        project["associated_instance_id"] = associated.get(project["name"])
        project["app_management"] = management.get(project["name"])
        if project["app_management"] == "managed":
            instance = next(row for row in instances if row.compose_project == project["name"])
            if docker_target.remote_target() is not None:
                project["config_files"] = await run_in_threadpool(managed_compose.source_files, instance)
            else:
                allowed = (instance.config or {}).get("compose_context", {}).get("files", [])
                records = {item["host_path"]: item for item in project["config_files"]}
                project["config_files"] = [records[path] for path in allowed if path in records]
            project["config_file_count"] = len(project["config_files"])
            project["config_available"] = any(item["readable"] for item in project["config_files"])
            project["config_editable"] = any(item["editable"] for item in project["config_files"])
    return projects


async def _ensure_local_docker_target(session: AsyncSession, target_scope: str) -> Any:
    resolution = await resolve_target_scope(session, target_scope, allow_multi=False)
    target = resolution.servers[0]
    capabilities = await capabilities_for_servers(session, [target.id])
    if capability_status(capabilities.get(target.id, {}), "docker") != "available":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=DOCKER_TARGET_UNAVAILABLE)
    await docker_target.bind_target(session, target)
    return target


async def _ensure_compose_project(session: AsyncSession, project_name: str, target_scope: str) -> AppInstance | None:
    target = await _ensure_local_docker_target(session, target_scope)
    row = await session.scalar(select(AppInstance).where(
        AppInstance.server_id == target.id, AppInstance.compose_project == project_name
    ))
    if row is not None and (row.config or {}).get("runtime", "docker") == "docker":
        raise HTTPException(status_code=409, detail="此应用由 Docker 单容器管理，请在应用实例中操作")
    if row is None and await run_in_threadpool(docker_service.is_stackpilot_docker_project, project_name):
        raise HTTPException(status_code=409, detail="此应用由 Docker 单容器管理，请在容器管理中检查")
    return row


def _reject_managed_compose_write(row: AppInstance | None) -> None:
    if row is not None and (row.config or {}).get("runtime") == "compose" and (row.config or {}).get("management") == "managed":
        raise HTTPException(status_code=409, detail="此 Compose 应用由应用实例管理，请在应用实例中操作")


@router.get("/compose-projects/{project_name}/files")
async def compose_project_files(
    project_name: str,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    row = await _ensure_compose_project(session, project_name, target_scope)
    if row is not None and (row.config or {}).get("runtime") == "compose" and (row.config or {}).get("management") == "managed":
        return await run_in_threadpool(managed_compose.source_files, row)
    docker_target.require_local("未接管项目的配置文件访问")
    files = await run_in_threadpool(docker_service.compose_project_files, project_name)
    return files


@router.get("/compose-projects/{project_name}/storage")
async def compose_project_storage(
    project_name: str,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    await _ensure_compose_project(session, project_name, target_scope)
    return await run_in_threadpool(docker_service.compose_project_storage, project_name)


@router.get("/compose-projects/{project_name}/logs")
async def compose_project_logs(
    project_name: str,
    tail: int = Query(default=300, ge=1, le=2000),
    q: str = Query(default="", max_length=500),
    service: str | None = Query(default=None, max_length=160),
    container: str | None = Query(default=None, max_length=160),
    since: datetime | None = None,
    until: datetime | None = None,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    await _ensure_compose_project(session, project_name, target_scope)
    return await run_in_threadpool(
        docker_service.compose_project_logs,
        project_name,
        tail=tail,
        q=q,
        service=service,
        container=container,
        since=since,
        until=until,
    )


@router.post("/compose-projects/{project_name}/actions", dependencies=[Depends(require_admin)])
async def compose_project_action(
    project_name: str,
    payload: ComposeActionRequest,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    row = await _ensure_compose_project(session, project_name, target_scope)
    _reject_managed_compose_write(row)
    docker_target.require_local("未接管项目的 Compose 操作，请先关联并明确接管配置")
    return await run_in_threadpool(docker_service.compose_project_action, project_name, payload.action, payload.config_path)


@router.delete("/compose-projects/{project_name}", dependencies=[Depends(require_admin)])
async def remove_compose_project(
    project_name: str,
    payload: ComposeDeleteRequest | None = None,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    row = await _ensure_compose_project(session, project_name, target_scope)
    _reject_managed_compose_write(row)
    docker_target.require_local("未接管项目的 Compose 删除")
    options = payload or ComposeDeleteRequest()
    return await run_in_threadpool(
        docker_service.remove_compose_project,
        project_name,
        options.delete_manifest,
        [item.model_dump() for item in options.volumes],
        [item.model_dump() for item in options.binds],
    )


@router.get("/compose-projects/{project_name}/config")
async def compose_project_config(
    project_name: str,
    path: str | None = Query(default=None, max_length=1000),
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    row = await _ensure_compose_project(session, project_name, target_scope)
    if row is not None and (row.config or {}).get("runtime") == "compose" and (row.config or {}).get("management") == "managed":
        return await run_in_threadpool(managed_compose.source_config, row, path)
    docker_target.require_local("未接管项目的配置文件访问")
    result = await run_in_threadpool(docker_service.compose_project_config, project_name, path)
    return result


@router.put("/compose-projects/{project_name}/config", dependencies=[Depends(require_admin)])
async def save_compose_project_config(
    project_name: str,
    payload: ComposeConfigRequest,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    row = await _ensure_compose_project(session, project_name, target_scope)
    if row is not None and (row.config or {}).get("runtime") == "compose" and (row.config or {}).get("management") == "managed":
        if not payload.config_path or not payload.baseline_sha256:
            raise HTTPException(status_code=409, detail="请重新读取文件后保存")
        result = await run_in_threadpool(managed_compose.save_source_file, row, payload.config_path, payload.baseline_sha256, payload.content)
        return {"saved": True, "project": project_name, **result}
    docker_target.require_local("未接管项目的 Compose 配置文件保存")
    plan = await run_in_threadpool(
        docker_service.compose_config_change_plan,
        project_name,
        payload.content,
        payload.config_path,
    )
    result = await run_in_threadpool(
        docker_service.save_compose_project_config,
        project_name,
        payload.content,
        payload.baseline_sha256 or str(plan["baseline_sha256"]),
        payload.config_path,
    )
    return {
        "saved": True,
        "project": project_name,
        "path": result["path"],
        "host_path": result["host_path"],
        "container_path": result["container_path"],
        "backup_path": result["backup_path"],
        "baseline_sha256": result["baseline_sha256"],
        "content_sha256": result["content_sha256"],
        "diff_summary": plan["diff_summary"],
        "validation": plan["validation"],
    }


@router.get("/compose-projects/{project_name}/update-plan")
async def compose_project_update_plan(
    project_name: str,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    row = await _ensure_compose_project(session, project_name, target_scope)
    if row is not None and (row.config or {}).get("runtime") == "compose" and (row.config or {}).get("management") == "managed":
        return {
            "project": project_name, "editable": any(item["editable"] for item in await run_in_threadpool(managed_compose.source_files, row)),
            "executable": False, "managed_instance_id": row.id,
            "steps": ["保存配置", "检查完整配置", "从应用实例应用"], "backup_required": True, "services": [],
        }
    docker_target.require_local("未接管项目的 Compose 更新")
    result = await run_in_threadpool(docker_service.compose_project_update_plan, project_name)
    return result


@router.post("/compose-projects/{project_name}/update", dependencies=[Depends(require_admin)])
async def compose_project_update(
    project_name: str,
    payload: ComposeUpdateRequest | None = None,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    row = await _ensure_compose_project(session, project_name, target_scope)
    _reject_managed_compose_write(row)
    docker_target.require_local("未接管项目的 Compose 更新")
    options = payload or ComposeUpdateRequest()
    return await run_in_threadpool(docker_service.compose_project_update, project_name, options.config_path)
