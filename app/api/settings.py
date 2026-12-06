from pathlib import Path
import os
import sys
import tempfile

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.core.database import get_session
from app.core.deps import get_current_user, require_admin
from app.mcp.tokens import (
    create_mcp_token,
    delete_mcp_token,
    list_mcp_tokens,
    reveal_mcp_token,
    rotate_mcp_token,
    serialize_mcp_token,
)
from app.models import User

router = APIRouter(prefix="/settings", tags=["settings"], dependencies=[Depends(get_current_user)])


class McpTokenCreateRequest(BaseModel):
    name: str = Field(default="默认 MCP 令牌", max_length=120)


@router.get("/mcp-tokens")
async def get_mcp_tokens(
    _admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    rows = await list_mcp_tokens(session)
    return {
        "env_token_configured": bool(str(getattr(settings, "mcp_token", "") or "").strip()),
        "endpoints": {
            "streamable_http": "/mcp",
            "sse": "/mcp/sse",
            "stdio_command": f"{sys.executable} -m app.mcp",
        },
        "tokens": [serialize_mcp_token(row) for row in rows],
    }


@router.post("/mcp-tokens", status_code=status.HTTP_201_CREATED)
async def create_mcp_token_endpoint(
    payload: McpTokenCreateRequest,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    record, raw_token = await create_mcp_token(session, name=payload.name, created_by=admin.id)
    return serialize_mcp_token(record, raw_token=raw_token)


@router.get("/mcp-tokens/{token_id}/reveal")
async def reveal_mcp_token_endpoint(
    token_id: int,
    _admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    record, raw_token = await reveal_mcp_token(session, token_id)
    return serialize_mcp_token(record, raw_token=raw_token)


@router.post("/mcp-tokens/{token_id}/rotate")
async def rotate_mcp_token_endpoint(
    token_id: int,
    _admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    record, raw_token = await rotate_mcp_token(session, token_id)
    return serialize_mcp_token(record, raw_token=raw_token)


@router.delete("/mcp-tokens/{token_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_mcp_token_endpoint(
    token_id: int,
    _admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    await delete_mcp_token(session, token_id)
    return None


@router.get("")
async def app_settings():
    paths = {
        "SQLite 文件": str(settings.sqlite_path) if settings.sqlite_path else "",
        "数据目录": settings.data_dir,
        "应用目录": settings.managed_apps_dir,
        "服务器文件根目录": settings.host_root_dir or "/",
        "备份目录": settings.backup_dir,
    }
    path_statuses = await run_in_threadpool(
        lambda: [_path_status(label, path) for label, path in paths.items() if path]
    )
    return {
        "app_name": settings.app_name,
        "environment": settings.environment,
        "database_url": settings.database_url,
        "sqlite_path": str(settings.sqlite_path) if settings.sqlite_path else None,
        "data_dir": settings.data_dir,
        "managed_apps_dir": settings.managed_apps_dir,
        "file_workspace_dir": settings.file_workspace_dir,
        "server_files_root": settings.host_root_dir or "/",
        "backup_dir": settings.backup_dir,
        "public_origin": settings.public_origin,
        "paths": path_statuses,
    }


def _path_status(label: str, raw_path: str) -> dict:
    path = Path(raw_path)
    exists = path.exists()
    is_file = path.is_file()
    is_dir = path.is_dir()
    writable_target = path if is_dir else path.parent
    writable = writable_target.exists() and writable_target.is_dir()
    try:
        if writable:
            writable = os.access(writable_target, os.W_OK)
        if writable and path.resolve() != Path(path.anchor).resolve():
            with tempfile.NamedTemporaryFile(dir=writable_target, prefix=".stackpilot-write-test-", delete=True):
                pass
    except OSError:
        writable = False
    size = 0
    if exists and is_file:
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
    return {
        "label": label,
        "path": str(path),
        "exists": exists,
        "type": "file" if is_file else "directory" if is_dir else "missing",
        "writable": writable,
        "size": size,
        "status": "ok" if exists and writable else "warning",
    }
