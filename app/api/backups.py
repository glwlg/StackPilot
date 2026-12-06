from functools import lru_cache
from pathlib import Path
from typing import Literal
import json
import zipfile

from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool

from app.core.database import get_session
from app.core.deps import get_current_user, require_admin
from app.models import AppInstance, Backup, BackupSchedule
from app.services import app_backup_resources, docker_target
from app.services.backup_service import (
    backup_preview,
    bind_app_backup_target,
    create_backup_schedule,
    create_sqlite_backup,
    restore_app_backup,
    restore_sqlite_backup,
    ensure_local_app_backup_target,
    update_backup_schedule,
    validate_app_restore_target,
)

router = APIRouter(prefix="/backups", tags=["backups"], dependencies=[Depends(get_current_user), Depends(docker_target.request_scope_dependency)])


class ScheduleResource(BaseModel):
    kind: Literal["volume", "bind"]
    identifier: str = Field(..., min_length=1, max_length=4096)
    fingerprint: str = Field(..., min_length=64, max_length=64)


class ScheduleResourceSelection(BaseModel):
    container_id: str = Field(..., min_length=1, max_length=128)
    resources: list[ScheduleResource] = Field(..., min_length=1, max_length=100)


class BackupScheduleRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=160)
    target_type: str = Field(..., pattern="^(sqlite|app)$")
    target_id: str | None = Field(default=None, max_length=120)
    interval_minutes: int = Field(..., ge=5, le=10080)
    resource_selection: ScheduleResourceSelection | None = None


class BackupScheduleUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    interval_minutes: int | None = Field(default=None, ge=5, le=10080)
    status: str | None = Field(default=None, pattern="^(enabled|disabled)$")


class BackupRestoreRequest(BaseModel):
    revision: str = Field(..., min_length=64, max_length=64)


@router.get("")
async def backups(session: AsyncSession = Depends(get_session)):
    rows = (await session.execute(select(Backup).order_by(desc(Backup.created_at)))).scalars().all()
    return await run_in_threadpool(lambda: [serialize_backup(row) for row in rows])


@router.get("/schedules")
async def backup_schedules(session: AsyncSession = Depends(get_session)):
    rows = (await session.execute(select(BackupSchedule).order_by(desc(BackupSchedule.created_at)))).scalars().all()
    return [
        {
            "id": row.id,
            "name": row.name,
            "target_type": row.target_type,
            "target_id": row.target_id,
            "resource_selection": row.resource_selection,
            "interval_minutes": row.interval_minutes,
            "status": row.status,
            "last_run_at": row.last_run_at,
            "next_run_at": row.next_run_at,
            "last_result": row.last_result,
            "created_at": row.created_at,
        }
        for row in rows
    ]


@router.post("/schedules", dependencies=[Depends(require_admin)])
async def create_schedule(payload: BackupScheduleRequest, session: AsyncSession = Depends(get_session)):
    schedule = await create_backup_schedule(
        session,
        name=payload.name,
        target_type=payload.target_type,
        target_id=payload.target_id,
        interval_minutes=payload.interval_minutes,
        resource_selection=payload.resource_selection.model_dump() if payload.resource_selection else None,
    )
    return {
        "id": schedule.id,
        "name": schedule.name,
        "target_type": schedule.target_type,
        "target_id": schedule.target_id,
        "resource_selection": schedule.resource_selection,
        "interval_minutes": schedule.interval_minutes,
        "status": schedule.status,
        "last_run_at": schedule.last_run_at,
        "next_run_at": schedule.next_run_at,
        "last_result": schedule.last_result,
        "created_at": schedule.created_at,
    }


@router.delete("/schedules/{schedule_id}", dependencies=[Depends(require_admin)])
async def delete_schedule(schedule_id: int, session: AsyncSession = Depends(get_session)):
    schedule = await session.get(BackupSchedule, schedule_id)
    if schedule is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="备份计划不存在")
    await session.delete(schedule)
    return {"id": schedule_id, "deleted": True}


@router.patch("/schedules/{schedule_id}", dependencies=[Depends(require_admin)])
async def update_schedule(schedule_id: int, payload: BackupScheduleUpdateRequest, session: AsyncSession = Depends(get_session)):
    schedule = await session.get(BackupSchedule, schedule_id)
    if schedule is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="备份计划不存在")
    updated = await update_backup_schedule(
        session,
        schedule,
        name=payload.name,
        interval_minutes=payload.interval_minutes,
        status_value=payload.status,
    )
    return {
        "id": updated.id,
        "name": updated.name,
        "target_type": updated.target_type,
        "target_id": updated.target_id,
        "resource_selection": updated.resource_selection,
        "interval_minutes": updated.interval_minutes,
        "status": updated.status,
        "last_run_at": updated.last_run_at,
        "next_run_at": updated.next_run_at,
        "last_result": updated.last_result,
        "created_at": updated.created_at,
    }


@router.post("/sqlite", dependencies=[Depends(require_admin)])
async def create_backup(session: AsyncSession = Depends(get_session)):
    backup = await create_sqlite_backup(session)
    return serialize_backup(backup)


@router.get("/{backup_id}/download")
async def download_backup(backup_id: int, session: AsyncSession = Depends(get_session)):
    backup = await session.get(Backup, backup_id)
    if backup is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="备份不存在")
    path = Path(backup.path)
    if not path.exists() or not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="备份文件不存在")
    return FileResponse(path, filename=path.name)


@router.get("/{backup_id}/preview")
async def preview_backup(backup_id: int, session: AsyncSession = Depends(get_session)):
    backup = await session.get(Backup, backup_id)
    if backup is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="备份不存在")
    if backup.target_type == "app":
        instance = await session.get(AppInstance, int(backup.target_id or 0))
        if instance is None:
            raise HTTPException(status_code=404, detail="备份对应的应用实例不存在")
        if await run_in_threadpool(app_backup_resources.is_resource_backup, backup):
            await bind_app_backup_target(session, instance)
            return await run_in_threadpool(app_backup_resources.public_restore_preview, backup, instance)
        await ensure_local_app_backup_target(session, instance)
        await run_in_threadpool(validate_app_restore_target, backup, instance)
    return await run_in_threadpool(backup_preview, backup)


@router.post("/{backup_id}/restore", dependencies=[Depends(require_admin)])
async def restore_backup(backup_id: int, payload: BackupRestoreRequest | None = None, session: AsyncSession = Depends(get_session)):
    backup = await session.get(Backup, backup_id)
    if backup is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="备份不存在")
    if backup.target_type == "sqlite":
        record = await restore_sqlite_backup(session, backup)
    elif backup.target_type == "app":
        if await run_in_threadpool(app_backup_resources.is_resource_backup, backup):
            if payload is None:
                raise HTTPException(status_code=409, detail="请先预览恢复目标")
            instance = await session.get(AppInstance, int(backup.target_id or 0))
            if instance is None:
                raise HTTPException(status_code=404, detail="备份对应的应用实例不存在")
            await bind_app_backup_target(session, instance)
            record = await app_backup_resources.restore_resource_backup(session, backup, instance, payload.revision)
        else:
            record = await restore_app_backup(session, backup)
    else:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="该备份不能恢复")
    return serialize_backup(record)


@router.delete("/{backup_id}", dependencies=[Depends(require_admin)])
async def delete_missing_backup_record(backup_id: int, session: AsyncSession = Depends(get_session)):
    backup = await session.get(Backup, backup_id)
    if backup is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="备份不存在")
    if backup_file_exists(backup.path):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="备份文件仍存在，不能按缺失记录清理")
    await session.delete(backup)
    return {"id": backup_id, "deleted": True}


def serialize_backup(row: Backup) -> dict:
    file_exists = backup_file_exists(row.path)
    supports_restore = row.target_type in {"sqlite", "app"}
    can_restore = file_exists and supports_restore and row.status == "available"
    status_value = row.status
    status_label = backup_status_label(row.status)
    next_step = ""
    if not file_exists:
        status_value = "missing"
        status_label = "文件缺失/不可恢复"
        next_step = missing_backup_next_step(row)
    elif not supports_restore:
        next_step = "该记录用于恢复审计，不支持恢复预览。"
    elif row.target_type == "app":
        has_volume = app_backup_has_volume(row.path)
        if has_volume is not True:
            can_restore = False
            status_label = "仅配置备份" if has_volume is False else "备份文件不可读取"
            next_step = "备份中没有可恢复的数据卷。" if has_volume is False else "请检查备份文件或重新创建备份。"
    return {
        "id": row.id,
        "target_type": row.target_type,
        "target_id": row.target_id,
        "name": row.name,
        "path": row.path,
        "size": row.size,
        "status": status_value,
        "record_status": row.status,
        "status_label": status_label,
        "file_exists": file_exists,
        "restorable": can_restore,
        "can_download": file_exists,
        "can_preview": can_restore,
        "next_step": next_step,
        "created_at": row.created_at,
    }


def backup_file_exists(path: str) -> bool:
    try:
        return Path(path).is_file()
    except OSError:
        return False


@lru_cache(maxsize=512)
def _cached_app_backup_has_volume(path: str, _mtime_ns: int, _size: int) -> bool | None:
    try:
        with zipfile.ZipFile(path) as archive:
            info = archive.getinfo("metadata.json")
            if info.file_size > 1024 * 1024:
                return False
            metadata = json.loads(archive.read(info))
            if metadata.get("backup_format") == 2:
                resources = metadata.get("resources")
                return isinstance(resources, list) and bool(resources)
            return bool((metadata.get("config") or {}).get("volume"))
    except (OSError, KeyError, ValueError, TypeError, AttributeError, zipfile.BadZipFile):
        return None


def app_backup_has_volume(path: str) -> bool | None:
    try:
        stat_result = Path(path).stat()
    except OSError:
        return None
    return _cached_app_backup_has_volume(path, stat_result.st_mtime_ns, stat_result.st_size)


def backup_status_label(status_value: str) -> str:
    return {
        "available": "可恢复",
        "success": "已完成",
        "warning": "需复查",
        "failed": "失败",
    }.get(status_value, status_value)


def missing_backup_next_step(row: Backup) -> str:
    target = "应用实例" if row.target_type == "app" else "数据库"
    return f"清理这条缺失记录，或为该{target}重新创建备份。"
