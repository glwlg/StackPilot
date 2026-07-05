import asyncio
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect, status
from starlette.websockets import WebSocketState
from starlette.concurrency import run_in_threadpool

from app.core.deps import get_current_user, require_admin
from app.core.websocket_auth import authenticate_websocket_admin
from app.services import docker_service

router = APIRouter(prefix="/docker", tags=["docker"], dependencies=[Depends(get_current_user)])
websocket_router = APIRouter(prefix="/docker", tags=["docker"])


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


class ComposeActionRequest(BaseModel):
    action: str = Field(..., pattern="^(start|stop|restart|up|down)$")


class ComposeDeleteRequest(BaseModel):
    delete_manifest: bool = False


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
    user = await authenticate_websocket_admin(websocket)
    if user is None:
        return
    await websocket.accept()
    cols = _terminal_dimension(websocket.query_params.get("cols"), 120, 20, 240)
    rows = _terminal_dimension(websocket.query_params.get("rows"), 30, 6, 80)
    workdir = str(websocket.query_params.get("workdir") or "")[:400]
    exec_user = str(websocket.query_params.get("user") or "")[:120]
    session: docker_service.DockerExecSession | None = None
    output_task: asyncio.Task[None] | None = None
    try:
        await websocket.send_json({"type": "status", "status": "connecting"})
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
        output_task = asyncio.create_task(_stream_exec_output(websocket, session))
        await _receive_terminal_input(websocket, session)
    except WebSocketDisconnect:
        pass
    except HTTPException as exc:
        await _send_terminal_error(websocket, _http_detail_message(exc.detail))
    except Exception:
        await _send_terminal_error(websocket, "终端会话已断开，请刷新容器状态后重试。")
    finally:
        if output_task is not None:
            output_task.cancel()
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
async def summary():
    return await run_in_threadpool(docker_service.docker_summary)


@router.get("/containers")
async def containers(include_stats: bool = False):
    return await run_in_threadpool(docker_service.list_containers, all_containers=True, include_stats=include_stats)


@router.get("/containers/{container_id}")
async def container_detail(container_id: str):
    return await run_in_threadpool(docker_service.container_detail, container_id)


@router.get("/containers/{container_id}/logs")
async def container_logs(container_id: str, tail: int = 300):
    logs = await run_in_threadpool(docker_service.container_logs, container_id, tail=tail)
    return {"container_id": container_id, "logs": logs}


@router.post("/containers/{container_id}/actions", dependencies=[Depends(require_admin)])
async def container_action(container_id: str, payload: ContainerActionRequest):
    return await run_in_threadpool(docker_service.container_action, container_id, payload.action)


@router.delete("/containers/{container_id}", dependencies=[Depends(require_admin)])
async def remove_container(container_id: str, payload: RemoveRequest | None = None):
    options = payload or RemoveRequest()
    return await run_in_threadpool(docker_service.remove_container, container_id, options.force)


@router.post("/containers/{container_id}/exec", dependencies=[Depends(require_admin)])
async def container_exec(container_id: str, payload: ContainerExecRequest):
    return await run_in_threadpool(
        docker_service.exec_in_container,
        container_id,
        payload.command,
        payload.workdir,
        payload.user,
    )


@router.get("/images")
async def images():
    return await run_in_threadpool(docker_service.list_images)


@router.get("/images/cleanup-plan")
async def image_cleanup_plan():
    return await run_in_threadpool(docker_service.image_cleanup_plan)


@router.post("/images/pull", dependencies=[Depends(require_admin)])
async def pull_image(payload: PullImageRequest):
    return await run_in_threadpool(docker_service.pull_image, payload.image)


@router.delete("/images", dependencies=[Depends(require_admin)])
async def remove_images(payload: BatchImageDeleteRequest):
    return await run_in_threadpool(docker_service.remove_images, payload.image_ids, payload.force)


@router.delete("/images/{image_id}", dependencies=[Depends(require_admin)])
async def remove_image(image_id: str, payload: RemoveRequest | None = None):
    options = payload or RemoveRequest()
    return await run_in_threadpool(docker_service.remove_image, image_id, options.force)


@router.get("/volumes")
async def volumes():
    return await run_in_threadpool(docker_service.list_volumes)


@router.delete("/volumes", dependencies=[Depends(require_admin)])
async def remove_volumes(payload: BatchVolumeDeleteRequest):
    return await run_in_threadpool(docker_service.remove_volumes, payload.volume_names, payload.force)


@router.delete("/volumes/{volume_name}", dependencies=[Depends(require_admin)])
async def remove_volume(volume_name: str, payload: RemoveRequest | None = None):
    options = payload or RemoveRequest()
    return await run_in_threadpool(docker_service.remove_volume, volume_name, options.force)


@router.get("/networks")
async def networks():
    return await run_in_threadpool(docker_service.list_networks)


@router.delete("/networks", dependencies=[Depends(require_admin)])
async def remove_networks(payload: BatchNetworkDeleteRequest):
    return await run_in_threadpool(docker_service.remove_networks, payload.network_ids)


@router.delete("/networks/{network_id}", dependencies=[Depends(require_admin)])
async def remove_network(network_id: str):
    return await run_in_threadpool(docker_service.remove_network, network_id)


@router.get("/compose-projects")
async def compose_projects():
    return await run_in_threadpool(docker_service.list_compose_projects)


@router.get("/compose-projects/{project_name}/files")
async def compose_project_files(project_name: str):
    return await run_in_threadpool(docker_service.compose_project_files, project_name)


@router.get("/compose-projects/{project_name}/logs")
async def compose_project_logs(
    project_name: str,
    tail: int = Query(default=300, ge=1, le=2000),
    q: str = Query(default="", max_length=500),
    service: str | None = Query(default=None, max_length=160),
    container: str | None = Query(default=None, max_length=160),
    since: datetime | None = None,
    until: datetime | None = None,
):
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
async def compose_project_action(project_name: str, payload: ComposeActionRequest):
    return await run_in_threadpool(docker_service.compose_project_action, project_name, payload.action)


@router.delete("/compose-projects/{project_name}", dependencies=[Depends(require_admin)])
async def remove_compose_project(project_name: str, payload: ComposeDeleteRequest | None = None):
    options = payload or ComposeDeleteRequest()
    return await run_in_threadpool(docker_service.remove_compose_project, project_name, options.delete_manifest)


@router.get("/compose-projects/{project_name}/config")
async def compose_project_config(project_name: str, path: str | None = Query(default=None, max_length=1000)):
    return await run_in_threadpool(docker_service.compose_project_config, project_name, path)


@router.put("/compose-projects/{project_name}/config", dependencies=[Depends(require_admin)])
async def save_compose_project_config(project_name: str, payload: ComposeConfigRequest):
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
async def compose_project_update_plan(project_name: str):
    return await run_in_threadpool(docker_service.compose_project_update_plan, project_name)


@router.post("/compose-projects/{project_name}/update", dependencies=[Depends(require_admin)])
async def compose_project_update(project_name: str):
    return await run_in_threadpool(docker_service.compose_project_update, project_name)
