from __future__ import annotations

import shutil
import sqlite3
import asyncio
import json
import zipfile
import zlib
from datetime import datetime, timedelta
from pathlib import Path

import httpx
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import SessionLocal
from app.models import AppInstance, Backup, BackupSchedule
from app.services.docker_service import get_docker_client


async def create_sqlite_backup(session: AsyncSession) -> Backup:
    sqlite_path = settings.sqlite_path
    if sqlite_path is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="当前数据库不是 SQLite")
    if not sqlite_path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="SQLite 数据文件不存在")

    backup_dir = Path(settings.backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.utcnow().strftime("%Y%m%d-%H%M%S")
    target = backup_dir / f"stackpilot-{stamp}.db"
    shutil.copy2(sqlite_path, target)
    backup = Backup(
        target_type="sqlite",
        target_id="stackpilot",
        name=f"StackPilot SQLite {stamp}",
        path=str(target),
        size=target.stat().st_size,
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
    sqlite_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(backup_path) as source:
        with sqlite3.connect(sqlite_path) as target:
            source.backup(target)
    stamp = datetime.utcnow().strftime("%Y%m%d-%H%M%S")
    restore_record = Backup(
        target_type="sqlite-restore",
        target_id=str(backup.id),
        name=f"恢复 SQLite 备份 {stamp}",
        path=str(backup_path),
        size=backup_path.stat().st_size,
        status="success",
    )
    session.add(restore_record)
    await session.flush()
    await session.refresh(restore_record)
    return restore_record


async def create_app_backup(session: AsyncSession, instance: AppInstance) -> Backup:
    backup_dir = Path(settings.backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.utcnow().strftime("%Y%m%d-%H%M%S")
    target = backup_dir / f"app-{instance.app_key}-{instance.id}-{stamp}.zip"
    config = instance.config or {}
    compose_file = Path(str(config.get("compose_file") or ""))
    volume_name = str(config.get("volume") or "")
    volume_path = _volume_data_path(volume_name) if volume_name else None
    if volume_name and (volume_path is None or not volume_path.exists()):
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
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("metadata.json", json.dumps(metadata, ensure_ascii=False, indent=2))
        if compose_file.exists() and compose_file.is_file():
            archive.write(compose_file, "compose/compose.yml")
        if volume_path is not None:
            _write_directory_to_zip(archive, volume_path, "volume")

    backup = Backup(
        target_type="app",
        target_id=str(instance.id),
        name=f"{instance.name} 应用备份 {stamp}",
        path=str(target),
        size=target.stat().st_size,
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
) -> BackupSchedule:
    if target_type not in {"sqlite", "app"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不支持的备份目标")
    if interval_minutes < 5:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="备份间隔不能小于 5 分钟")
    if target_type == "app":
        if not target_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="请选择应用实例")
        instance = await session.get(AppInstance, int(target_id))
        if instance is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="应用实例不存在")
    schedule = BackupSchedule(
        name=name,
        target_type=target_type,
        target_id=target_id,
        interval_minutes=interval_minutes,
        next_run_at=datetime.utcnow() + timedelta(minutes=interval_minutes),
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
        schedule.next_run_at = datetime.utcnow() + timedelta(minutes=interval_minutes)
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
        finally:
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=60)
            except asyncio.TimeoutError:
                pass


async def _run_due_schedules() -> None:
    async with SessionLocal() as session:
        now = datetime.utcnow()
        schedules = (
            await session.execute(
                select(BackupSchedule).where(BackupSchedule.status == "enabled", BackupSchedule.next_run_at <= now)
            )
        ).scalars().all()
        for schedule in schedules:
            try:
                backup = await _run_schedule_backup(session, schedule)
                schedule.last_result = {"backup_id": backup.id, "name": backup.name, "status": backup.status}
                schedule.status = "enabled"
            except Exception as exc:
                schedule.last_result = {"error": str(exc)}
            schedule.last_run_at = now
            schedule.next_run_at = now + timedelta(minutes=schedule.interval_minutes)
            session.add(schedule)
        await session.commit()


async def _run_schedule_backup(session: AsyncSession, schedule: BackupSchedule) -> Backup:
    if schedule.target_type == "sqlite":
        return await create_sqlite_backup(session)
    if schedule.target_type == "app":
        instance = await session.get(AppInstance, int(schedule.target_id or 0))
        if instance is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="应用实例不存在")
        return await create_app_backup(session, instance)
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不支持的备份目标")


async def restore_app_backup(session: AsyncSession, backup: Backup) -> Backup:
    if backup.target_type != "app":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="只能恢复应用备份")
    backup_path = Path(backup.path)
    if not backup_path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="备份文件不存在")
    instance = await session.get(AppInstance, int(backup.target_id or 0))
    if instance is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="应用实例不存在")
    volume_name = str((instance.config or {}).get("volume") or "")
    volume_path = _volume_data_path(volume_name) if volume_name else None
    if not volume_name or volume_path is None or not volume_path.exists():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="应用数据卷目录不可读取，无法恢复应用备份")

    client = get_docker_client()
    container = None
    was_running = False
    if instance.container_name:
        try:
            container = client.containers.get(instance.container_name)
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
    health_result = {}
    if instance.url:
        health_result = await _check_url(instance.url)

    stamp = datetime.utcnow().strftime("%Y%m%d-%H%M%S")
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
        metadata = json.loads(archive.read("metadata.json").decode("utf-8")) if "metadata.json" in archive.namelist() else {}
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
