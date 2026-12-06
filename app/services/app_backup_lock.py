"""Prevent concurrent backup and restore writes for the same application."""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
from typing import Iterator

from fastapi import HTTPException

from app.core.config import settings


@contextmanager
def app_backup_lock(instance_id: int) -> Iterator[None]:
    directory = Path(settings.backup_dir) / '.locks'
    directory.mkdir(parents=True, exist_ok=True)
    fd = os.open(directory / f'app-{instance_id}.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise HTTPException(status_code=409, detail='此应用正在备份或恢复，请稍后重试') from exc
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
