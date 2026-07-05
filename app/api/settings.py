from pathlib import Path
import os

from fastapi import APIRouter, Depends

from app.core.config import settings
from app.core.deps import get_current_user

router = APIRouter(prefix="/settings", tags=["settings"], dependencies=[Depends(get_current_user)])


@router.get("")
async def app_settings():
    paths = {
        "SQLite 文件": str(settings.sqlite_path) if settings.sqlite_path else "",
        "数据目录": settings.data_dir,
        "应用目录": settings.managed_apps_dir,
        "服务器文件根目录": settings.host_root_dir or "/",
        "备份目录": settings.backup_dir,
    }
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
        "paths": [_path_status(label, path) for label, path in paths.items() if path],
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
            test = writable_target / ".stackpilot-write-test"
            test.write_text("ok", encoding="utf-8")
            test.unlink(missing_ok=True)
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
