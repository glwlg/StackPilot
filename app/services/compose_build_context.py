"""Fingerprint bounded local Compose build contexts before execution."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import posixpath
import stat
from typing import Any

from fastapi import HTTPException

from app.core.config import settings
from app.services import compose_storage_service, docker_target, remote_docker_files

MAX_BUILD_FILES = 20000
MAX_BUILD_BYTES = 512 * 1024 * 1024


def _read_regular(path: Path, digest: Any, total: int) -> int:
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode):
        raise HTTPException(status_code=409, detail=f'构建目录包含不支持的文件：{path.name}')
    if total + before.st_size > MAX_BUILD_BYTES:
        raise HTTPException(status_code=409, detail='构建目录超过 512 MiB，请缩小构建目录')
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        opened = os.fstat(descriptor)
        if (opened.st_dev, opened.st_ino, opened.st_size, opened.st_mtime_ns) != (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns):
            raise HTTPException(status_code=409, detail='构建目录内容已变化，请重新检查')
        with os.fdopen(descriptor, 'rb', closefd=False) as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(chunk)
        after = os.fstat(descriptor)
        if (after.st_size, after.st_mtime_ns) != (opened.st_size, opened.st_mtime_ns):
            raise HTTPException(status_code=409, detail='构建目录内容已变化，请重新检查')
    finally:
        os.close(descriptor)
    return total + before.st_size


def fingerprint(context: str) -> str:
    if not context.startswith('/') or posixpath.normpath(context) != context or context == '/':
        raise HTTPException(status_code=409, detail='只支持明确的宿主机本地构建目录')
    if any(context == path or context.startswith(path + '/') for path in ('/proc', '/sys', '/dev', '/run')):
        raise HTTPException(status_code=409, detail='系统目录不能作为构建目录')
    if docker_target.remote_target() is not None:
        return remote_docker_files.build_fingerprint(context, MAX_BUILD_FILES, MAX_BUILD_BYTES)
    try:
        root = Path(settings.host_root_dir or '/').resolve(strict=True)
        directory, resolved, _, is_link = compose_storage_service._resolve_host_path(root, context)
        if is_link or not directory.is_dir():
            raise HTTPException(status_code=409, detail='构建目录必须是可访问的普通目录')
        digest = hashlib.sha256()
        digest.update(resolved.encode())
        total = 0
        count = 0
        def raise_walk_error(error: OSError) -> None:
            raise error

        for current, directories, files in os.walk(directory, topdown=True, followlinks=False, onerror=raise_walk_error):
            directories.sort()
            files.sort()
            for name in [*directories, *files]:
                path = Path(current) / name
                metadata = path.lstat()
                relative = path.relative_to(directory).as_posix()
                digest.update(f'{relative}\0{metadata.st_mode}\0{metadata.st_size}\0'.encode())
                if stat.S_ISLNK(metadata.st_mode):
                    raise HTTPException(status_code=409, detail=f'构建目录包含符号链接：{relative}')
                if stat.S_ISDIR(metadata.st_mode):
                    continue
                count += 1
                if count > MAX_BUILD_FILES:
                    raise HTTPException(status_code=409, detail='构建目录文件超过 20000 个，请缩小构建目录')
                total = _read_regular(path, digest, total)
        return digest.hexdigest()
    except HTTPException:
        raise
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=f'无法检查构建目录：{exc}') from exc


def build_sources(model: dict[str, Any], directory: str) -> tuple[list[dict[str, str]], dict[str, str]]:
    builds = []
    fingerprints: dict[str, str] = {}
    for name, service in (model.get('services') or {}).items():
        build = service.get('build')
        if not build:
            continue
        if not isinstance(build, dict) or any(build.get(key) for key in ('additional_contexts', 'secrets', 'ssh')):
            raise HTTPException(status_code=409, detail=f'服务 {name} 的构建配置包含暂不支持的附加上下文、密钥或 SSH')
        raw_context = str(build.get('context') or '')
        context = posixpath.normpath(raw_context if raw_context.startswith('/') else posixpath.join(directory, raw_context))
        if not raw_context or '://' in raw_context or raw_context.startswith(('git@', 'github.com/')):
            raise HTTPException(status_code=409, detail=f'服务 {name} 需要本地构建目录')
        if context not in fingerprints:
            fingerprints[context] = fingerprint(context)
        dockerfile = str(build.get('dockerfile') or 'Dockerfile')
        dockerfile_path = 'inline' if build.get('dockerfile_inline') is not None else posixpath.normpath(
            dockerfile if dockerfile.startswith('/') else posixpath.join(context, dockerfile)
        )
        builds.append({'service': str(name), 'context': context, 'dockerfile': dockerfile_path})
    return builds, fingerprints
