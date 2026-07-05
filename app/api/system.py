import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from starlette.concurrency import run_in_threadpool
from starlette.websockets import WebSocketState

from app.core.websocket_auth import authenticate_websocket_admin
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
    session: system_terminal_service.SystemTerminalSession | None = None
    output_task: asyncio.Task[None] | None = None
    try:
        await websocket.send_json({"type": "status", "status": "connecting"})
        session = await run_in_threadpool(
            system_terminal_service.open_system_terminal_session,
            cols=cols,
            rows=rows,
            workdir=workdir,
        )
        await websocket.send_json(
            {
                "type": "status",
                "status": "connected",
                "shell": session.shell,
                "cwd": session.cwd,
                "user": session.user,
                "pid": session.pid,
            }
        )
        output_task = asyncio.create_task(_stream_system_output(websocket, session))
        await _receive_system_terminal_input(websocket, session)
    except WebSocketDisconnect:
        pass
    except HTTPException as exc:
        await _send_terminal_error(websocket, _http_detail_message(exc.detail))
    except Exception:
        await _send_terminal_error(websocket, "系统终端会话已断开，请刷新后重试。")
    finally:
        if output_task is not None:
            output_task.cancel()
        if session is not None:
            await run_in_threadpool(session.close)
        if websocket.application_state == WebSocketState.CONNECTED:
            await websocket.close()


async def _receive_system_terminal_input(
    websocket: WebSocket,
    session: system_terminal_service.SystemTerminalSession,
) -> None:
    while True:
        payload = await websocket.receive_json()
        message_type = str(payload.get("type") or "")
        if message_type == "input":
            data = str(payload.get("data") or "")
            if len(data) <= 8192:
                await run_in_threadpool(session.write_input, data)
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
