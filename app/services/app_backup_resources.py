"""Explicit, identity-checked file backups for managed Docker application storage."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import posixpath
import secrets
import shutil
import stat
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.models import AppInstance, Backup, utcnow
from app.services import app_instance_storage, compose_storage_service, docker_target, managed_compose, remote_backup_files
from app.services.app_backup_lock import app_backup_lock
from app.services.app_instance_config import _managed_container
from app.services.backup_service import _file_crc32, _volume_data_path, _write_directory_to_zip, _check_url
from app.services.docker_service import get_docker_client


def _path_for(item: dict[str, Any]) -> Path:
    if item['kind'] == 'volume':
        path = _volume_data_path(item['name'])
        if path is None or path.parent.is_symlink() or path.is_symlink() or not path.is_dir():
            raise HTTPException(status_code=409, detail=f"数据卷 {item['name']} 不可读取")
        return path
    root = Path(settings.host_root_dir or '/').resolve(strict=True)
    try:
        path, resolved, _, is_link = compose_storage_service._resolve_host_path(root, item['path'])
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=f"无法访问目录 {item['path']}：{exc}") from exc
    if is_link or resolved != item.get('_resolved') or not path.is_dir():
        raise HTTPException(status_code=409, detail=f"目录 {item['path']} 已变化或不可读取")
    return path


def _runtime_containers(instance: AppInstance, client: Any | None = None) -> list[Any]:
    config = instance.config or {}
    if config.get('runtime', 'docker') == 'docker':
        return [_managed_container(instance)[1]]
    if config.get('runtime') != 'compose' or config.get('management') != 'managed':
        raise HTTPException(status_code=409, detail='此实例不支持备份或恢复')
    client = client or get_docker_client()
    containers = client.containers.list(all=True, filters={'label': f'com.docker.compose.project={instance.compose_project}'})
    if not containers:
        raise HTTPException(status_code=409, detail='Compose 项目没有容器，无法确认备份范围')
    for container in containers:
        labels = ((container.attrs or {}).get('Config') or {}).get('Labels') or {}
        if labels.get('com.docker.compose.project') != instance.compose_project:
            raise HTTPException(status_code=409, detail='Compose 容器归属无法确认')
    return sorted(containers, key=lambda container: str(container.id))


def _runtime_snapshot(containers: list[Any]) -> list[dict[str, str]]:
    return sorted([
        {'id': str(container.id), 'name': str(getattr(container, 'name', '') or ''),
         'status': str(container.status)}
        for container in containers
    ], key=lambda item: item['id'])


def resource_scope(instance: AppInstance) -> dict[str, Any]:
    client = get_docker_client()
    target = docker_target.remote_target()
    if target is not None and instance.server_id != target.server_id:
        raise HTTPException(status_code=409, detail='备份目标与应用所在服务器不一致')
    if (instance.config or {}).get('runtime', 'docker') == 'compose':
        storage = managed_compose.storage_scope(instance)
        runtime = _runtime_snapshot(_runtime_containers(instance, client))
        identity = hmac.new(settings.secret_key.encode(), json.dumps(runtime, sort_keys=True).encode(), hashlib.sha256).hexdigest()
    else:
        storage = app_instance_storage.preview(instance, client)
        identity = storage['container_id']
    if not identity:
        raise HTTPException(status_code=409, detail='应用容器不存在，无法确认备份范围')
    resources = []
    for volume in storage['volumes']:
        item = {**volume, 'kind': 'volume', 'selectable': volume['removable'], 'reason': volume['reason']}
        attrs = client.volumes.get(volume['name']).attrs or {}
        if attrs.get('Driver') != 'local' or attrs.get('Options'):
            item.update(selectable=False, reason='仅支持普通本地数据卷')
        if item['selectable'] and target is None:
            try:
                _path_for(item)
            except HTTPException as exc:
                item.update(selectable=False, reason=str(exc.detail))
        resources.append(item)
    for bind in storage['binds']:
        item = {**bind, 'kind': 'bind', '_storage_kind': bind.get('kind'), 'selectable': bind['removable'], 'reason': bind['reason']}
        if item['selectable'] and target is None:
            try:
                _path_for(item)
            except HTTPException as exc:
                item.update(selectable=False, reason=str(exc.detail))
        resources.append(item)
    if target is not None:
        candidates = []
        for item in resources:
            if not item['selectable']:
                continue
            if item['kind'] == 'volume':
                name = item['name']
                attrs = client.volumes.get(name).attrs or {}
                docker_root = str(client.info().get('DockerRootDir') or '')
                mountpoint = str(attrs.get('Mountpoint') or '')
                expected = posixpath.join(docker_root, 'volumes', name, '_data')
                if (not docker_root.startswith('/') or posixpath.normpath(docker_root) != docker_root
                        or '/' in name or name in {'', '.', '..'} or mountpoint != expected):
                    item.update(selectable=False, reason='数据卷目录归属无法确认')
                    continue
                path = mountpoint
            else:
                path = item['path']
                if item.get('_resolved') != path or item.get('_storage_kind') != 'directory':
                    item.update(selectable=False, reason='仅支持可核验的普通目录')
                    continue
            candidates.append((item, path))
        if candidates:
            inspected = remote_backup_files.inspect([path for _, path in candidates])
            if len(inspected) != len(candidates):
                raise HTTPException(status_code=409, detail='目标数据目录检查结果不完整')
            for (item, path), info in zip(candidates, inspected):
                if not info.get('identity'):
                    item.update(selectable=False, reason=f"无法访问目标数据目录：{info.get('error') or '检查失败'}")
                    continue
                item['_remote_root'] = path
                item['_remote_identity'] = info['identity']
                item['fingerprint'] = compose_storage_service._fingerprint(
                    [item['fingerprint'], path, info['identity'], target.server_id]
                )
    return {'container_id': identity, 'resources': resources}


def public_scope(instance: AppInstance) -> dict[str, Any]:
    scope = resource_scope(instance)
    for item in scope['resources']:
        item.pop('_resolved', None)
        item.pop('_remote_root', None)
        item.pop('_remote_identity', None)
        item.pop('_storage_kind', None)
    return scope


def _select(scope: dict[str, Any], container_id: str, requested: list[dict[str, str]]) -> list[dict[str, Any]]:
    if not requested:
        raise HTTPException(status_code=400, detail='请选择至少一个数据卷或目录')
    if not container_id or container_id != scope['container_id']:
        raise HTTPException(status_code=409, detail='应用容器已变化，请重新选择备份范围')
    available = {(item['kind'], item.get('name') or item.get('path')): item for item in scope['resources']}
    selected = []
    seen = set()
    for choice in requested:
        key = (choice['kind'], choice['identifier'])
        item = available.get(key)
        if key in seen or item is None or not item['selectable'] or item['fingerprint'] != choice['fingerprint']:
            raise HTTPException(status_code=409, detail=f"存储 {key[1]} 已变化或不可备份，请重新选择")
        selected.append(item)
        seen.add(key)
    # A parent bind includes nested mounts; do not silently include unselected storage.
    for item in selected:
        if item['kind'] != 'bind':
            continue
        for other in scope['resources']:
            if other is item or other['kind'] != 'bind':
                continue
            first = item.get('_resolved') or item['path']
            second = other.get('_resolved') or other['path']
            if compose_storage_service._within(second, first) or compose_storage_service._within(first, second):
                raise HTTPException(status_code=409, detail=f"目录 {item['path']} 与挂载 {other['path']} 重叠，无法安全备份")
    return selected


def _metadata(instance: AppInstance, selected: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        'backup_format': 2,
        'instance_id': instance.id,
        'server_id': instance.server_id,
        'app_key': instance.app_key,
        'compose_project': instance.compose_project,
        'name': instance.name,
        'version': instance.version,
        'resources': [
            {
                'kind': item['kind'],
                'identifier': item.get('name') or item.get('path'),
                'fingerprint': item['fingerprint'],
                'mounts': item['mounts'],
                'prefix': f'resources/{index}',
            }
            for index, item in enumerate(selected)
        ],
    }


def _write_backup(instance: AppInstance, request: dict[str, Any], target: Path) -> None:
    with app_backup_lock(instance.id):
        _write_backup_locked(instance, request, target)


def _write_backup_locked(instance: AppInstance, request: dict[str, Any], target: Path) -> None:
    scope = resource_scope(instance)
    selected = _select(scope, request['container_id'], request['resources'])
    metadata = _metadata(instance, selected)
    temporary = target.with_name(target.name + '.' + secrets.token_hex(5) + '.partial')
    try:
        if docker_target.remote_target() is not None:
            remote_backup_files.export(_remote_sources(selected), metadata, temporary)
            with zipfile.ZipFile(temporary) as archive:
                if archive.testzip() is not None:
                    raise HTTPException(status_code=409, detail='目标备份文件校验失败')
        else:
            paths = [_path_for(item) for item in selected]
            for path in paths:
                if target.resolve().is_relative_to(path.resolve()):
                    raise HTTPException(status_code=409, detail='备份目录位于所选数据目录内，无法创建备份')
            with zipfile.ZipFile(temporary, 'x', compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
                archive.writestr('metadata.json', json.dumps(metadata, ensure_ascii=False, indent=2))
                for path, item in zip(paths, metadata['resources']):
                    _write_directory_to_zip(archive, path, item['prefix'])
        _select(resource_scope(instance), request['container_id'], request['resources'])
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def _remote_sources(selected: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{'path': item['_remote_root'], 'identity': item['_remote_identity']} for item in selected]


async def create_resource_backup(session: AsyncSession, instance: AppInstance, request: dict[str, Any]) -> Backup:
    backup_dir = Path(settings.backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = utcnow().strftime('%Y%m%d-%H%M%S-%f')
    target = backup_dir / f'app-{instance.app_key}-{instance.id}-{stamp}.zip'
    await run_in_threadpool(_write_backup, instance, request, target)
    backup = Backup(target_type='app', target_id=str(instance.id), name=f'{instance.name} 应用备份 {stamp}', path=str(target), size=target.stat().st_size, status='available')
    session.add(backup)
    await session.flush()
    await session.refresh(backup)
    return backup


def _read_metadata(path: Path) -> dict[str, Any]:
    try:
        with zipfile.ZipFile(path) as archive:
            info = archive.getinfo('metadata.json')
            if info.file_size > 1024 * 1024:
                raise ValueError('备份元数据过大')
            metadata = json.loads(archive.read(info))
    except (OSError, ValueError, TypeError, KeyError, zipfile.BadZipFile) as exc:
        raise HTTPException(status_code=409, detail=f'无法读取备份元数据：{exc}') from exc
    if not isinstance(metadata, dict):
        raise HTTPException(status_code=409, detail='备份元数据无效')
    return metadata


def is_resource_backup(backup: Backup) -> bool:
    return _read_metadata(Path(backup.path)).get('backup_format') == 2


def _validated_resources(backup: Backup, instance: AppInstance) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    metadata = _read_metadata(Path(backup.path))
    if (metadata.get('backup_format') != 2 or str(metadata.get('instance_id')) != str(instance.id)
            or metadata.get('app_key') != instance.app_key or metadata.get('compose_project') != instance.compose_project):
        raise HTTPException(status_code=409, detail='备份与当前应用实例不匹配')
    target = docker_target.remote_target()
    if target is not None and metadata.get('server_id') != target.server_id:
        raise HTTPException(status_code=409, detail='备份与当前目标服务器不匹配')
    records = metadata.get('resources')
    if not isinstance(records, list) or not records or len(records) > 100:
        raise HTTPException(status_code=409, detail='备份存储清单无效')
    choices = []
    for index, record in enumerate(records):
        if not isinstance(record, dict) or record.get('prefix') != f'resources/{index}' or record.get('kind') not in {'volume', 'bind'}:
            raise HTTPException(status_code=409, detail='备份存储清单无效')
        if not isinstance(record.get('identifier'), str) or not isinstance(record.get('fingerprint'), str):
            raise HTTPException(status_code=409, detail='备份存储清单无效')
        choices.append({key: record[key] for key in ('kind', 'identifier', 'fingerprint')})
    scope = resource_scope(instance)
    selected = _select(scope, scope['container_id'], choices)
    for record, item in zip(records, selected):
        mounts = record.get('mounts')
        if not isinstance(mounts, list) or any(
            not isinstance(entry, dict) or not isinstance(entry.get('container'), str) or not isinstance(entry.get('destination'), str)
            for entry in mounts
        ):
            raise HTTPException(status_code=409, detail='备份挂载清单无效')
        previous = sorted((entry['container'], entry['destination']) for entry in mounts)
        current = sorted((entry.get('container'), entry.get('destination')) for entry in item['mounts'])
        if previous != current:
            raise HTTPException(status_code=409, detail=f"存储 {record['identifier']} 的挂载位置已变化，无法恢复")
    return metadata, selected


def _safe_destination(root: Path, relative: str) -> Path:
    path = PurePosixPath(relative)
    if not relative or '\\' in relative or path.is_absolute() or any(part in {'', '.', '..'} for part in path.parts):
        raise HTTPException(status_code=409, detail=f'备份路径无效：{relative}')
    destination = root
    for index, part in enumerate(path.parts):
        destination = destination / part
        if destination.is_symlink():
            raise HTTPException(status_code=409, detail=f'恢复路径包含符号链接：{destination}')
        if destination.exists() and (destination.is_dir() if index == len(path.parts) - 1 else not destination.is_dir()):
            raise HTTPException(status_code=409, detail=f'恢复路径与现有文件或目录冲突：{destination}')
        if index == len(path.parts) - 1 and destination.exists() and destination.stat().st_nlink > 1:
            raise HTTPException(status_code=409, detail=f'恢复目标包含多重硬链接：{destination}')
        if index == len(path.parts) - 1 and destination.exists() and not destination.is_file():
            raise HTTPException(status_code=409, detail=f'恢复目标不是普通文件：{destination}')
    if not destination.resolve().is_relative_to(root.resolve()):
        raise HTTPException(status_code=409, detail=f'恢复路径超出目标目录：{relative}')
    return destination


def _write_restored_file(root: Path, relative: str, archive: zipfile.ZipFile, entry: zipfile.ZipInfo) -> None:
    _safe_destination(root, relative)
    parts = PurePosixPath(relative).parts
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in parts[:-1]:
            try:
                os.mkdir(part, dir_fd=directory)
            except FileExistsError:
                pass
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(parts[-1], os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o666, dir_fd=directory)
        with os.fdopen(fd, 'wb') as target:
            metadata = os.fstat(target.fileno())
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
                raise HTTPException(status_code=409, detail=f'恢复目标不是独立普通文件：{relative}')
            os.ftruncate(target.fileno(), 0)
            with archive.open(entry) as source:
                shutil.copyfileobj(source, target)
    finally:
        os.close(directory)


def restore_preview(backup: Backup, instance: AppInstance, baseline_runtime: list[dict[str, str]] | None = None) -> dict[str, Any]:
    archive_path = Path(backup.path)
    try:
        before_stat = archive_path.stat()
    except OSError as exc:
        raise HTTPException(status_code=409, detail=f'无法读取备份文件：{exc}') from exc
    metadata, selected = _validated_resources(backup, instance)
    runtime = _runtime_snapshot(_runtime_containers(instance))
    for container in runtime:
        if container['status'] not in {'running', 'exited', 'created'}:
            raise HTTPException(status_code=409, detail=f"容器 {container['name'] or container['id']} 状态为 {container['status']}，无法安全恢复")
    if baseline_runtime is not None:
        expected_after_stop = [
            {**item, 'status': 'exited' if item['status'] == 'running' else item['status']}
            for item in baseline_runtime
        ]
        if runtime != expected_after_stop:
            raise HTTPException(status_code=409, detail='应用容器或状态已变化，请重新预览')
        revision_runtime = baseline_runtime
    else:
        revision_runtime = runtime
    changes = []
    current_signatures = []
    remote_rows = None
    backup_count = current_count = 0
    try:
        with zipfile.ZipFile(archive_path) as archive:
            all_files = archive.infolist()
            backed_groups = []
            for record in metadata['resources']:
                prefix = record['prefix'] + '/'
                backed: dict[str, zipfile.ZipInfo] = {}
                for entry in all_files:
                    if not entry.filename.startswith(prefix) or entry.is_dir():
                        continue
                    relative = entry.filename[len(prefix):]
                    parts = relative.split('/')
                    if not relative or '\\' in relative or relative.startswith('/') or any(part in {'', '.', '..'} for part in parts):
                        raise HTTPException(status_code=409, detail=f'备份路径无效：{relative}')
                    if relative in backed:
                        raise HTTPException(status_code=409, detail=f'备份包含重复路径：{relative}')
                    backed[relative] = entry
                backed_groups.append(backed)
            if docker_target.remote_target() is not None:
                remote_rows = remote_backup_files.scan(_remote_sources(selected), [list(group) for group in backed_groups])
                if len(remote_rows) != len(selected):
                    raise HTTPException(status_code=409, detail='目标数据检查结果不完整')
            for index, (record, item, backed) in enumerate(zip(metadata['resources'], selected, backed_groups)):
                current = {}
                if remote_rows is not None:
                    current = {row[0]: tuple(row[1:]) for row in remote_rows[index]}
                else:
                    root = _path_for(item)
                    for relative in backed:
                        _safe_destination(root, relative)
                    for path in root.rglob('*'):
                        if path.is_symlink() or not path.is_file():
                            continue
                        relative = path.relative_to(root).as_posix()
                        info = path.stat()
                        current[relative] = (info.st_size, _file_crc32(path), info.st_mtime_ns)
                backup_count += len(backed)
                current_count += len(current)
                current_signatures.append([record['kind'], record['identifier'], sorted((name, *values) for name, values in current.items())])
                for relative, info in backed.items():
                    value = current.get(relative)
                    change = '新增' if value is None else '覆盖' if value[:2] != (info.file_size, info.CRC) else ''
                    if change:
                        changes.append({'resource': record['identifier'], 'path': relative, 'change': change})
                for relative in current.keys() - backed.keys():
                    changes.append({'resource': record['identifier'], 'path': relative, 'change': '保留'})
    except (OSError, zipfile.BadZipFile) as exc:
        raise HTTPException(status_code=409, detail=f'无法预览备份：{exc}') from exc
    stat = archive_path.stat()
    revision_payload = [revision_runtime, metadata, stat.st_size, stat.st_mtime_ns, current_signatures]
    archive_sha256 = ''
    if remote_rows is not None:
        digest = hashlib.sha256()
        with archive_path.open('rb') as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(chunk)
        archive_sha256 = digest.hexdigest()
        revision_payload.append(archive_sha256)
    after_stat = archive_path.stat()
    if (before_stat.st_dev, before_stat.st_ino, before_stat.st_size, before_stat.st_mtime_ns) != (
        after_stat.st_dev, after_stat.st_ino, after_stat.st_size, after_stat.st_mtime_ns
    ):
        raise HTTPException(status_code=409, detail='备份文件已变化，请重新预览')
    revision = hmac.new(settings.secret_key.encode(), json.dumps(revision_payload, sort_keys=True, ensure_ascii=False).encode(), hashlib.sha256).hexdigest()
    result = {
        'target_type': 'app', 'revision': revision, 'resources': metadata['resources'],
        'backup_file_count': backup_count, 'current_file_count': current_count,
        'changes': changes[:500], 'changes_truncated': len(changes) > 500,
        'running': any(item['status'] == 'running' for item in revision_runtime),
        'containers': revision_runtime,
    }
    if remote_rows is not None:
        result['_remote_signature'] = hashlib.sha256(
            json.dumps(remote_rows, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
        result['_archive_sha256'] = archive_sha256
    return result


def public_restore_preview(backup: Backup, instance: AppInstance) -> dict[str, Any]:
    result = restore_preview(backup, instance)
    result.pop('_remote_signature', None)
    result.pop('_archive_sha256', None)
    return result


def _restore_files(backup: Backup, instance: AppInstance, revision: str) -> bool:
    with app_backup_lock(instance.id):
        return _restore_files_locked(backup, instance, revision)


def _restore_files_locked(backup: Backup, instance: AppInstance, revision: str) -> bool:
    before = restore_preview(backup, instance)
    if not hmac.compare_digest(before['revision'], revision):
        raise HTTPException(status_code=409, detail='恢复目标已变化，请重新预览')
    containers = _runtime_containers(instance)
    if _runtime_snapshot(containers) != before['containers']:
        raise HTTPException(status_code=409, detail='应用容器或状态已变化，请重新预览')
    stopped = []
    completed = []
    failure = ''
    restart_errors = []
    writes_started = False
    try:
        for container in containers:
            if container.status == 'running':
                try:
                    container.stop(timeout=15)
                except Exception as stop_exc:
                    try:
                        container.reload()
                    except Exception as inspect_exc:
                        raise HTTPException(
                            status_code=409,
                            detail=f"停止容器 {getattr(container, 'name', container.id)} 后无法确认状态，请检查容器",
                        ) from inspect_exc
                    if container.status != 'running':
                        stopped.append(container)
                    raise stop_exc
                else:
                    stopped.append(container)
        after = restore_preview(backup, instance, before['containers'])
        if not hmac.compare_digest(after['revision'], revision):
            raise HTTPException(status_code=409, detail='停止应用后发现数据已变化，请先停止应用，再重新预览')
        metadata, selected = _validated_resources(backup, instance)
        if docker_target.remote_target() is not None:
            writes_started = True
            remote_backup_files.restore(_remote_sources(selected), after['_remote_signature'], after['_archive_sha256'], Path(backup.path))
            completed.extend(record['identifier'] for record in metadata['resources'])
        else:
            with zipfile.ZipFile(backup.path) as archive:
                for record, item in zip(metadata['resources'], selected):
                    root = _path_for(item)
                    prefix = record['prefix'] + '/'
                    for entry in archive.infolist():
                        if not entry.filename.startswith(prefix) or entry.is_dir():
                            continue
                        writes_started = True
                        _write_restored_file(root, entry.filename[len(prefix):], archive, entry)
                    completed.append(record['identifier'])
    except Exception as exc:
        detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
        finished = '、'.join(completed) or '无'
        failure = (
            f'恢复未完成，已完成的存储：{finished}；当前存储可能已部分覆盖：{detail}'
            if writes_started else f'恢复未写入文件：{detail}'
        )
    finally:
        for container in stopped:
            try:
                container.start()
            except Exception as exc:
                restart_errors.append(f"{getattr(container, 'name', container.id)}：{exc}")
    if failure or restart_errors:
        detail = failure
        if restart_errors:
            detail += f"；容器未能重新启动：{'、'.join(restart_errors)}"
        raise HTTPException(status_code=409, detail=detail.strip('；'))
    return bool(stopped)


async def restore_resource_backup(session: AsyncSession, backup: Backup, instance: AppInstance, revision: str) -> Backup:
    was_running = await run_in_threadpool(_restore_files, backup, instance, revision)
    health = await _check_url(instance.url) if instance.url and was_running else {}
    stamp = utcnow().strftime('%Y%m%d-%H%M%S')
    record = Backup(target_type='app-restore', target_id=str(instance.id), name=f'恢复 {instance.name} 应用备份 {stamp}', path=backup.path, size=Path(backup.path).stat().st_size, status='success' if health.get('status', 'ok') == 'ok' else 'warning')
    session.add(record)
    await session.flush()
    await session.refresh(record)
    return record
