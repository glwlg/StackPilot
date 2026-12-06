from __future__ import annotations

from contextlib import closing
import logging
import shutil
import sqlite3
import asyncio
import json
import zipfile
import zlib
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
from fastapi import HTTPException, status
from starlette.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import SessionLocal
from app.models import AppInstance, Backup, BackupSchedule, Server, utcnow
from app.services.runner_service import is_local_server
from app.services import app_instance_storage, docker_target
from app.services.app_backup_lock import app_backup_lock
from app.services.app_instance_config import public_environment_value
from app.services.docker_service import get_docker_client

logger = logging.getLogger(__name__)


def _public_backup_metadata(metadata: dict) -> dict:
    result = dict(metadata)
    config = dict(result.get("config") or {})
    environment = config.get("environment")
    if isinstance(environment, dict):
        config["environment"] = {
            key: value if public_environment_value(key, str(value)) else None
            for key, value in environment.items()
        }
    result["config"] = config
    return result


def app_backup_scope(instance: AppInstance) -> dict:
    config = instance.config or {}
    if config.get("management", "managed") != "managed":
        raise HTTPException(status_code=409, detail="仅关联实例不能从应用市场备份")
    objects = ["实例元数据"]
    unavailable = []
    compose = str(config.get("compose_file") or "")
    if compose:
        if Path(compose).is_file():
            objects.append(f"Compose 文件 {compose}")
        else:
            unavailable.append(f"Compose 文件 {compose} 不可读取，将不会包含在备份中")
    volume = str(config.get("volume") or "")
    path = _volume_data_path(volume) if volume else None
    if volume:
        if path is None or not path.is_dir():
            unavailable.append(f"数据卷 {volume} 的目录不可读取，无法创建备份")
        else:
            objects.append(f"数据卷 {volume}")
    return {"objects": objects, "unavailable": unavailable, "can_create": not volume or bool(path and path.is_dir()), "contains_volume": bool(volume)}


def _backup_sqlite_file(source_path: Path, target_path: Path) -> int:
    with closing(sqlite3.connect(source_path, timeout=30.0)) as source, closing(sqlite3.connect(target_path)) as target:
        source.backup(target)
    return target_path.stat().st_size


def _restore_sqlite_file(backup_path: Path, sqlite_path: Path) -> int:
    sqlite_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(backup_path)) as source, closing(sqlite3.connect(sqlite_path, timeout=30.0)) as target:
        source.backup(target)
    return backup_path.stat().st_size


async def create_sqlite_backup(session: AsyncSession) -> Backup:
    sqlite_path = settings.sqlite_path
    if sqlite_path is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="当前数据库不是 SQLite")
    if not sqlite_path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="SQLite 数据文件不存在")

    backup_dir = Path(settings.backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = utcnow().strftime("%Y%m%d-%H%M%S")
    target = backup_dir / f"stackpilot-{stamp}.db"
    size = await run_in_threadpool(_backup_sqlite_file, sqlite_path, target)
    backup = Backup(
        target_type="sqlite",
        target_id="stackpilot",
        name=f"StackPilot SQLite {stamp}",
        path=str(target),
        size=size,
        status="available",
    )
    session.add(backup)
    await session.flush()
    await session.refresh(backup)
    return backup


async def restore_sqlite_backup(session: AsyncSession, backup: Backup) -> Backup:
    if backup.target_type != "sqlite":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="只能恢复 SQLite 备份")
    sqlite_path = settings.sqlite_path
    if sqlite_path is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="当前数据库不是 SQLite")
    backup_path = Path(backup.path)
    if not backup_path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="备份文件不存在")
    size = await run_in_threadpool(_restore_sqlite_file, backup_path, sqlite_path)
    stamp = utcnow().strftime("%Y%m%d-%H%M%S")
    restore_record = Backup(
        target_type="sqlite-restore",
        target_id=str(backup.id),
        name=f"恢复 SQLite 备份 {stamp}",
        path=str(backup_path),
        size=size,
        status="success",
    )
    session.add(restore_record)
    await session.flush()
    await session.refresh(restore_record)
    return restore_record


async def create_app_backup(session: AsyncSession, instance: AppInstance) -> Backup:
    if (instance.config or {}).get("runtime", "docker") == "compose":
        raise HTTPException(status_code=409, detail="Compose 应用请在实例中选择备份范围，定时备份暂不支持")
    with app_backup_lock(instance.id):
        return await _create_app_backup_locked(session, instance)


def _write_app_backup_zip(target: Path, metadata: dict, compose_file: Path, volume_path: Path | None) -> int:
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("metadata.json", json.dumps(_public_backup_metadata(metadata), ensure_ascii=False, indent=2))
        if compose_file.exists() and compose_file.is_file():
            archive.write(compose_file, "compose/compose.yml")
        if volume_path is not None:
            _write_directory_to_zip(archive, volume_path, "volume")
    return target.stat().st_size


async def _create_app_backup_locked(session: AsyncSession, instance: AppInstance) -> Backup:
    if (instance.config or {}).get("management", "managed") != "managed":
        raise HTTPException(status_code=409, detail="仅关联实例不能从应用市场备份")
    backup_dir = Path(settings.backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = utcnow().strftime("%Y%m%d-%H%M%S-%f")
    target = backup_dir / f"app-{instance.app_key}-{instance.id}-{stamp}.zip"
    config = instance.config or {}
    compose_file = Path(str(config.get("compose_file") or ""))
    volume_name = str(config.get("volume") or "")
    volume_path = _volume_data_path(volume_name) if volume_name else None
    if volume_name and (volume_path is None or not volume_path.is_dir()):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="应用数据卷目录不可读取，无法创建应用备份")

    metadata = {
        "instance_id": instance.id,
        "app_key": instance.app_key,
        "name": instance.name,
        "version": instance.version,
        "compose_project": instance.compose_project,
        "container_name": instance.container_name,
        "host_port": instance.host_port,
        "url": instance.url,
        "config": config,
        "created_at": stamp,
    }
    size = await run_in_threadpool(_write_app_backup_zip, target, metadata, compose_file, volume_path)

    backup = Backup(
        target_type="app",
        target_id=str(instance.id),
        name=f"{instance.name} 应用备份 {stamp}",
        path=str(target),
        size=size,
        status="available",
    )
    session.add(backup)
    await session.flush()
    await session.refresh(backup)
    return backup


async def create_backup_schedule(
    session: AsyncSession,
    *,
    name: str,
    target_type: str,
    target_id: str | None,
    interval_minutes: int,
    resource_selection: dict | None = None,
) -> BackupSchedule:
    if target_type not in {"sqlite", "app"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不支持的备份目标")
    if interval_minutes < 5:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="备份间隔不能小于 5 分钟")
    selection = None
    if target_type == "app":
        if not target_id or not target_id.isdigit():
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="请选择应用实例")
        instance = await session.get(AppInstance, int(target_id))
        if instance is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="应用实例不存在")
        await bind_app_backup_target(session, instance)
        if (instance.config or {}).get("management", "managed") != "managed":
            raise HTTPException(status_code=409, detail="仅关联实例不能创建应用备份计划")
        if not resource_selection:
            raise HTTPException(status_code=400, detail="请选择定时备份的数据卷或目录")
        from app.services import app_backup_resources
        scope = await run_in_threadpool(app_backup_resources.resource_scope, instance)
        choices = resource_selection.get("resources") or []
        await run_in_threadpool(app_backup_resources._select, scope, resource_selection.get("container_id") or "", choices)
        selection = {"resources": choices}
    elif resource_selection is not None:
        raise HTTPException(status_code=400, detail="数据库备份不能指定应用存储")
    schedule = BackupSchedule(
        name=name,
        target_type=target_type,
        target_id=target_id,
        resource_selection=selection,
        interval_minutes=interval_minutes,
        next_run_at=utcnow() + timedelta(minutes=interval_minutes),
    )
    session.add(schedule)
    await session.flush()
    await session.refresh(schedule)
    return schedule


async def update_backup_schedule(
    session: AsyncSession,
    schedule: BackupSchedule,
    *,
    name: str | None = None,
    interval_minutes: int | None = None,
    status_value: str | None = None,
) -> BackupSchedule:
    if name is not None:
        schedule.name = name
    if interval_minutes is not None:
        if interval_minutes < 5:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="备份间隔不能小于 5 分钟")
        schedule.interval_minutes = interval_minutes
        schedule.next_run_at = utcnow() + timedelta(minutes=interval_minutes)
    if status_value is not None:
        if status_value not in {"enabled", "disabled"}:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="备份计划状态无效")
        schedule.status = status_value
    session.add(schedule)
    await session.flush()
    await session.refresh(schedule)
    return schedule


async def run_backup_scheduler(stop_event: asyncio.Event) -> None:
    while not stop_event.is_set():
        try:
            await _run_due_schedules()
        except Exception:
            logger.exception("backup scheduler failed")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=60)
        except asyncio.TimeoutError:
            pass


async def _run_due_schedules() -> None:
    now = utcnow()
    async with SessionLocal() as session:
        schedule_ids = (
            await session.execute(
                select(BackupSchedule.id).where(BackupSchedule.status == "enabled", BackupSchedule.next_run_at <= now)
            )
        ).scalars().all()
    for schedule_id in schedule_ids:
        async with SessionLocal() as session:
            schedule = await session.get(BackupSchedule, schedule_id)
            if schedule is None or schedule.status != "enabled" or schedule.next_run_at > now:
                continue
            try:
                backup = await _run_schedule_backup(session, schedule)
                schedule.last_result = {"backup_id": backup.id, "name": backup.name, "status": backup.status}
                schedule.status = "enabled"
            except Exception as exc:
                logger.exception("scheduled backup %s failed", schedule_id)
                await session.rollback()
                schedule = await session.get(BackupSchedule, schedule_id)
                if schedule is None:
                    continue
                schedule.last_result = {"error": str(exc)}
            schedule.last_run_at = now
            schedule.next_run_at = now + timedelta(minutes=schedule.interval_minutes)
            session.add(schedule)
            await session.commit()


async def _run_schedule_backup(session: AsyncSession, schedule: BackupSchedule) -> Backup:
    async with docker_target.request_scope():
        return await _run_schedule_backup_target(session, schedule)


async def _run_schedule_backup_target(session: AsyncSession, schedule: BackupSchedule) -> Backup:
    if schedule.target_type == "sqlite":
        return await create_sqlite_backup(session)
    if schedule.target_type == "app":
        instance = await session.get(AppInstance, int(schedule.target_id or 0))
        if instance is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="应用实例不存在")
        if schedule.resource_selection is not None:
            await bind_app_backup_target(session, instance)
            from app.services import app_backup_resources
            scope = await run_in_threadpool(app_backup_resources.resource_scope, instance)
            request = {"container_id": scope["container_id"], "resources": schedule.resource_selection["resources"]}
            return await app_backup_resources.create_resource_backup(session, instance, request)
        await ensure_local_app_backup_target(session, instance)
        return await create_app_backup(session, instance)
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不支持的备份目标")


async def ensure_local_app_backup_target(session: AsyncSession, instance: AppInstance) -> None:
    server = await session.get(Server, instance.server_id)
    if server is None or not is_local_server(server):
        raise HTTPException(status_code=409, detail="远程应用暂不支持备份和恢复")


async def bind_app_backup_target(session: AsyncSession, instance: AppInstance) -> None:
    server = await session.get(Server, instance.server_id)
    if server is None:
        raise HTTPException(status_code=404, detail="应用所在的目标服务器不存在")
    if not is_local_server(server):
        await docker_target.bind_target(session, server)


async def restore_app_backup(session: AsyncSession, backup: Backup) -> Backup:
    with app_backup_lock(int(backup.target_id or 0)):
        return await _restore_app_backup_locked(session, backup)


def _replace_app_volume_from_backup(container: Any, backup_path: Path, volume_path: Path) -> bool:
    was_running = False
    if container is not None:
        try:
            container.reload()
            was_running = container.status == "running"
            if was_running:
                container.stop(timeout=15)
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"停止应用容器失败：{exc}") from exc

    try:
        _extract_zip_prefix(backup_path, "volume", volume_path)
    finally:
        if container is not None and was_running:
            container.start()
    return was_running


async def _restore_app_backup_locked(session: AsyncSession, backup: Backup) -> Backup:
    if backup.target_type != "app":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="只能恢复应用备份")
    backup_path = Path(backup.path)
    if not backup_path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="备份文件不存在")
    instance = await session.get(AppInstance, int(backup.target_id or 0))
    if instance is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="应用实例不存在")
    await ensure_local_app_backup_target(session, instance)
    volume_name = str((instance.config or {}).get("volume") or "")
    volume_path = _volume_data_path(volume_name) if volume_name else None
    if not volume_name or volume_path is None or not volume_path.exists():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="应用数据卷目录不可读取，无法恢复应用备份")

    container = await run_in_threadpool(validate_app_restore_target, backup, instance)
    was_running = await run_in_threadpool(_replace_app_volume_from_backup, container, backup_path, volume_path)
    health_result = {}
    if instance.url and was_running:
        health_result = await _check_url(instance.url)

    stamp = utcnow().strftime("%Y%m%d-%H%M%S")
    restore_record = Backup(
        target_type="app-restore",
        target_id=str(instance.id),
        name=f"恢复 {instance.name} 应用备份 {stamp}",
        path=str(backup_path),
        size=backup_path.stat().st_size,
        status="success" if health_result.get("status", "ok") == "ok" else "warning",
    )
    session.add(restore_record)
    await session.flush()
    await session.refresh(restore_record)
    return restore_record


def validate_app_restore_target(backup: Backup, instance: AppInstance) -> object | None:
    try:
        with zipfile.ZipFile(backup.path) as archive:
            info = archive.getinfo("metadata.json")
            if info.file_size > 1024 * 1024:
                raise ValueError("备份元数据过大")
            metadata = json.loads(archive.read(info))
    except (OSError, KeyError, ValueError, TypeError, zipfile.BadZipFile) as exc:
        raise HTTPException(status_code=409, detail=f"无法读取备份元数据：{exc}") from exc
    if not isinstance(metadata, dict) or not isinstance(metadata.get("config"), dict):
        raise HTTPException(status_code=409, detail="备份元数据无效")
    if (
        str(metadata.get("instance_id")) != str(instance.id)
        or metadata.get("app_key") != instance.app_key
        or metadata.get("compose_project") != instance.compose_project
    ):
        raise HTTPException(status_code=409, detail="备份与当前应用实例不匹配")
    volume_name = str((instance.config or {}).get("volume") or "")
    if not volume_name or metadata["config"].get("volume") != volume_name:
        raise HTTPException(status_code=409, detail="备份的数据卷与当前应用数据卷不一致，无法恢复")
    client = get_docker_client()
    storage = app_instance_storage.preview(instance, client)
    volume = next((item for item in storage["volumes"] if item["name"] == volume_name), None)
    if volume is None or not volume["removable"]:
        reason = volume["reason"] if volume else "数据卷归属无法确认"
        raise HTTPException(status_code=409, detail=f"无法安全恢复数据卷 {volume_name}：{reason}")
    container = app_instance_storage.owned_container(instance, client)
    if (str(container.id) if container else "") != storage["container_id"]:
        raise HTTPException(status_code=409, detail="应用容器已发生变化，请重新预览恢复")
    return container


def backup_preview(backup: Backup) -> dict:
    backup_path = Path(backup.path)
    if not backup_path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="备份文件不存在")
    if backup.target_type == "sqlite":
        sqlite_path = settings.sqlite_path
        return {
            "target_type": backup.target_type,
            "backup_size": backup_path.stat().st_size,
            "current_size": sqlite_path.stat().st_size if sqlite_path is not None and sqlite_path.exists() else None,
            "changes": [],
        }
    if backup.target_type != "app":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="该备份不支持预览")
    with zipfile.ZipFile(backup_path, "r") as archive:
        metadata = _public_backup_metadata(json.loads(archive.read("metadata.json").decode("utf-8"))) if "metadata.json" in archive.namelist() else {}
        zip_files = {item.filename.removeprefix("volume/"): item for item in archive.infolist() if item.filename.startswith("volume/") and not item.is_dir()}
    volume_name = str((metadata.get("config") or {}).get("volume") or "")
    volume_path = _volume_data_path(volume_name) if volume_name else None
    current_files: dict[str, tuple[int, int]] = {}
    if volume_path is not None and volume_path.exists():
        for item in volume_path.rglob("*"):
            if item.is_file():
                relative = item.relative_to(volume_path).as_posix()
                current_files[relative] = (item.stat().st_size, _file_crc32(item))
    changes = []
    for relative, info in zip_files.items():
        current = current_files.get(relative)
        if current is None:
            changes.append({"path": relative, "change": "新增", "backup_size": info.file_size, "current_size": None})
        elif current[0] != info.file_size or current[1] != info.CRC:
            changes.append({"path": relative, "change": "覆盖", "backup_size": info.file_size, "current_size": current[0]})
    for relative, current in current_files.items():
        if relative not in zip_files:
            changes.append({"path": relative, "change": "保留", "backup_size": None, "current_size": current[0]})
    return {
        "target_type": backup.target_type,
        "metadata": metadata,
        "backup_file_count": len(zip_files),
        "current_file_count": len(current_files),
        "changes": changes[:500],
    }


def _volume_data_path(volume_name: str) -> Path | None:
    if not volume_name or not settings.host_docker_volumes_dir:
        return None
    path = Path(settings.host_docker_volumes_dir) / volume_name / "_data"
    try:
        path.resolve().relative_to(Path(settings.host_docker_volumes_dir).resolve())
    except ValueError:
        return None
    return path


def _write_directory_to_zip(archive: zipfile.ZipFile, root: Path, prefix: str) -> None:
    for item in root.rglob("*"):
        if item.is_symlink() or not item.is_file():
            continue
        archive.write(item, f"{prefix}/{item.relative_to(root).as_posix()}")


def _extract_zip_prefix(backup_path: Path, prefix: str, target_dir: Path) -> None:
    target_root = target_dir.resolve()
    with zipfile.ZipFile(backup_path, "r") as archive:
        for member in archive.infolist():
            name = member.filename
            if not name.startswith(f"{prefix}/") or name.endswith("/"):
                continue
            relative = Path(name[len(prefix) + 1 :])
            destination = (target_dir / relative).resolve()
            if not destination.is_relative_to(target_root):
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="备份文件路径不合法")
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member, "r") as source, destination.open("wb") as target:
                shutil.copyfileobj(source, target)


def _file_crc32(path: Path) -> int:
    checksum = 0
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            checksum = zlib.crc32(chunk, checksum)
    return checksum & 0xFFFFFFFF


async def _check_url(url: str) -> dict[str, str | int]:
    try:
        async with httpx.AsyncClient(timeout=8.0, follow_redirects=True) as client:
            response = await client.get(url)
        return {"status": "ok" if response.status_code < 500 else "failed", "http_status": response.status_code}
    except httpx.HTTPError as exc:
        return {"status": "failed", "detail": str(exc)}
