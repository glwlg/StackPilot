import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from starlette.concurrency import run_in_threadpool
from starlette.websockets import WebSocketState

from app.core.websocket_auth import authenticate_websocket_admin
from app.core.database import SessionLocal
from app.services.credential_service import get_server_credential, read_server_private_key
from app.services.runner_service import is_local_server
from app.services.target_service import resolve_target_scope
from app.services import system_terminal_service

websocket_router = APIRouter(prefix="/system", tags=["system"])


@websocket_router.websocket("/terminal")
async def system_terminal(websocket: WebSocket):
    user = await authenticate_websocket_admin(websocket)
    if user is None:
        return
    await websocket.accept()
    cols = system_terminal_service.terminal_dimension(websocket.query_params.get("cols"), 120, 20, 240)
    rows = system_terminal_service.terminal_dimension(websocket.query_params.get("rows"), 30, 6, 80)
    workdir = str(websocket.query_params.get("workdir") or "")[:800]
    target_scope = str(websocket.query_params.get("target_scope") or "").strip()
    server_id_text = str(websocket.query_params.get("server_id") or "").strip()
    server_id = int(server_id_text) if server_id_text.isdigit() else None
    session: system_terminal_service.SystemTerminalSession | None = None
    input_task: asyncio.Task[None] | None = None
    output_task: asyncio.Task[None] | None = None
    try:
        await websocket.send_json({"type": "status", "status": "connecting"})
        if not target_scope and server_id is None:
            raise HTTPException(status_code=400, detail="请选择单台目标服务器")
        async with SessionLocal() as db:
            resolution = await resolve_target_scope(db, target_scope or None, server_id=server_id, allow_multi=False)
            target = resolution.servers[0]
            credential = None
            private_key = None
            if not is_local_server(target):
                credential = await get_server_credential(db, target.id)
                private_key = await read_server_private_key(db, target.id)
        session = await run_in_threadpool(
            system_terminal_service.open_target_terminal_session,
            target,
            credential=credential,
            private_key=private_key,
            cols=cols,
            rows=rows,
            workdir=workdir,
        )
        await websocket.send_json(
            {
                "type": "status",
                "status": "connected",
                "target": {"id": target.id, "name": target.name, "host": target.host},
                "shell": session.shell,
                "cwd": session.cwd,
                "user": session.user,
                "pid": session.pid,
            }
        )
        input_task = asyncio.create_task(_receive_system_terminal_input(websocket, session))
        output_task = asyncio.create_task(_stream_system_output(websocket, session))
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
        await _send_terminal_error(websocket, "系统终端会话已断开，请刷新后重试。")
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


async def _receive_system_terminal_input(
    websocket: WebSocket,
    session: system_terminal_service.SystemTerminalSession,
) -> None:
    input_guard = system_terminal_service.TerminalInputGuard()
    while True:
        payload = await websocket.receive_json()
        message_type = str(payload.get("type") or "")
        if message_type == "input":
            data = str(payload.get("data") or "")
            if len(data) <= 8192:
                for decision in input_guard.feed(data):
                    if decision.blocked_command:
                        await websocket.send_json(
                            {
                                "type": "risk_confirmation_required",
                                "message": "高风险命令需要通过批量任务确认后执行。",
                                "command": decision.blocked_command,
                            }
                        )
                        continue
                    if decision.write_data:
                        await run_in_threadpool(session.write_input, decision.write_data)
        elif message_type == "resize":
            cols = system_terminal_service.terminal_dimension(_payload_text(payload.get("cols")), 120, 20, 240)
            rows = system_terminal_service.terminal_dimension(_payload_text(payload.get("rows")), 30, 6, 80)
            await run_in_threadpool(session.resize, cols, rows)
        elif message_type == "close":
            return


async def _stream_system_output(
    websocket: WebSocket,
    session: system_terminal_service.SystemTerminalSession,
) -> None:
    while True:
        chunk = await run_in_threadpool(session.read_output, 4096, 0.1)
        if chunk is None:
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
