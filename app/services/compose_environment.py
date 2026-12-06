"""Edit explicitly selected Compose env files without exposing stored values."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import stat
from datetime import datetime
from typing import Any

from fastapi import HTTPException

from app.core.config import settings
from app.models import AppInstance
from app.services import compose_storage_service, docker_target, remote_docker_files

NAME = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
ASSIGNMENT = re.compile(r'^(\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*)(.*)$')


def _file(instance: AppInstance, path: str) -> dict[str, Any]:
    config = instance.config or {}
    context = config.get('compose_context') or {}
    if config.get('runtime') != 'compose' or config.get('management') != 'managed':
        raise HTTPException(status_code=409, detail='该实例不支持修改环境文件')
    if path not in (context.get('env_files') or []) or path in (context.get('files') or []):
        raise HTTPException(status_code=404, detail='该文件不属于项目环境文件')
    if docker_target.remote_target() is not None:
        info = remote_docker_files.file_info(path)
        raw = remote_docker_files.read(path)
        try:
            content = raw.decode('utf-8')
        except UnicodeDecodeError as exc:
            raise HTTPException(status_code=409, detail='环境文件不是 UTF-8 编码') from exc
        revision = hmac.new(settings.secret_key.encode(), raw, hashlib.sha256).hexdigest()
        return {'path': path, 'content': content, 'revision': revision, 'editable': info['editable']}
    try:
        root = Path(settings.host_root_dir or '/').resolve(strict=True)
        local, _, metadata, is_link = compose_storage_service._resolve_host_path(root, path)
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > 4 * 1024 * 1024:
            raise HTTPException(status_code=409, detail='环境文件不可读取或超过 4 MB')
        raw = local.read_bytes()
        content = raw.decode('utf-8')
        editable = (
            not is_link and metadata.st_nlink == 1 and not os.listxattr(local)
            and settings.compose_host_write_enabled and os.access(local, os.W_OK)
            and os.access(local.parent, os.W_OK | os.X_OK)
        )
        revision = hmac.new(settings.secret_key.encode(), raw, hashlib.sha256).hexdigest()
        return {'path': path, 'local': local, 'metadata': metadata, 'content': content, 'revision': revision, 'editable': editable}
    except HTTPException:
        raise
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=409, detail=f'无法读取环境文件：{exc}') from exc


def _parse(content: str) -> tuple[list[dict[str, str]], dict[str, dict[str, str]]]:
    lines = []
    variables: dict[str, dict[str, str]] = {}
    for line in content.splitlines(keepends=True):
        body = line.rstrip('\r\n')
        newline = line[len(body):]
        if not body.strip() or body.lstrip().startswith('#'):
            lines.append({'raw': line})
            continue
        match = ASSIGNMENT.match(body)
        if not match or '\t' in match.group(1):
            raise HTTPException(status_code=409, detail='环境文件包含不支持的格式，请使用文件管理器编辑')
        prefix, key, tail = match.groups()
        if key in variables:
            raise HTTPException(status_code=409, detail=f'环境变量 {key} 存在多个定义，无法安全编辑')
        comment = ''
        if tail.startswith(("'", '"')):
            quote = tail[0]
            index = 1
            escaped = {quote, '\\'} if quote == '"' else {quote}
            while index < len(tail):
                if tail[index] == '\\' and index + 1 < len(tail) and tail[index + 1] in escaped:
                    index += 2
                    continue
                if tail[index] == quote:
                    break
                index += 1
            if index >= len(tail):
                raise HTTPException(status_code=409, detail=f'环境变量 {key} 使用多行或无效引号，无法在此编辑')
            remainder = tail[index + 1:]
            if remainder.strip() and not remainder.lstrip().startswith('#'):
                raise HTTPException(status_code=409, detail=f'环境变量 {key} 格式无法安全编辑')
            comment = remainder
        else:
            found = re.search(r'\s+#', tail)
            if found:
                comment = tail[found.start():]
        entry = {'raw': line, 'prefix': prefix, 'key': key, 'comment': comment, 'newline': newline}
        lines.append(entry)
        variables[key] = entry
    return lines, variables


def _render(content: str, updates: dict[str, str], removals: list[str]) -> tuple[str, list[dict[str, str]]]:
    if len(updates) > 100 or len(removals) > 100 or len(set(removals)) != len(removals) or set(updates) & set(removals):
        raise HTTPException(status_code=400, detail='环境变量变更无效')
    for key in [*updates, *removals]:
        if not NAME.fullmatch(key):
            raise HTTPException(status_code=400, detail=f'环境变量名称无效：{key}')
    for value in updates.values():
        if not isinstance(value, str) or len(value) > 10000 or any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise HTTPException(status_code=400, detail='环境变量值包含不支持的字符')
    lines, existing = _parse(content)
    if any(key not in existing for key in removals):
        raise HTTPException(status_code=409, detail='待删除的环境变量已变化，请重新读取')
    newline = '\r\n' if '\r\n' in content else '\n'
    remaining = dict(updates)
    result = []
    changes = []
    for line in lines:
        key = line.get('key')
        if key in removals:
            changes.append({'key': key, 'action': '删除'})
            continue
        if key in remaining:
            encoded = json.dumps(remaining.pop(key), ensure_ascii=False).replace('$', '\\$')
            result.append(line['prefix'] + encoded + line['comment'] + line['newline'])
            changes.append({'key': key, 'action': '修改'})
        else:
            result.append(line['raw'])
    if remaining and result and not result[-1].endswith(('\n', '\r')):
        result.append(newline)
    for key, value in remaining.items():
        encoded = json.dumps(value, ensure_ascii=False).replace('$', '\\$')
        result.append(f'{key}={encoded}{newline}')
        changes.append({'key': key, 'action': '新增'})
    return ''.join(result), changes


def read(instance: AppInstance, path: str) -> dict[str, Any]:
    file = _file(instance, path)
    _, variables = _parse(file['content'])
    return {
        'path': path, 'revision': file['revision'], 'editable': file['editable'],
        'variables': [{'key': key} for key in variables],
    }


def preview(instance: AppInstance, path: str, revision: str, updates: dict[str, str], removals: list[str]) -> dict[str, Any]:
    file = _file(instance, path)
    if not file['editable']:
        raise HTTPException(status_code=409, detail='环境文件不可写，或未开放宿主机写入')
    if not hmac.compare_digest(file['revision'], revision):
        raise HTTPException(status_code=409, detail='环境文件已变化，请重新读取')
    _, changes = _render(file['content'], updates, removals)
    return {'path': path, 'revision': revision, 'changes': changes}


def save(instance: AppInstance, path: str, revision: str, updates: dict[str, str], removals: list[str]) -> dict[str, Any]:
    file = _file(instance, path)
    if not file['editable']:
        raise HTTPException(status_code=409, detail='环境文件不可写，或未开放宿主机写入')
    if not hmac.compare_digest(file['revision'], revision):
        raise HTTPException(status_code=409, detail='环境文件已变化，请重新读取')
    content, changes = _render(file['content'], updates, removals)
    if not changes:
        return {'path': path, 'changed': False}
    if docker_target.remote_target() is not None:
        baseline = hashlib.sha256(file['content'].encode('utf-8')).hexdigest()
        remote_docker_files.atomic_replace(path, baseline, content, instance.compose_project, 'env')
        return {'path': path, 'changed': True, 'changes': changes}
    local: Path = file['local']
    metadata = file['metadata']
    backup_dir = Path(settings.backup_dir) / 'compose-env'
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    backup = backup_dir / f'{instance.compose_project}-{stamp}-{secrets.token_hex(4)}.env'
    temporary = local.with_name(f'.{local.name}.stackpilot-{secrets.token_hex(8)}')
    try:
        with os.fdopen(os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as stream:
            stream.write(file['content'].encode('utf-8'))
        with temporary.open('xb') as stream:
            os.fchmod(stream.fileno(), stat.S_IMODE(metadata.st_mode))
            os.fchown(stream.fileno(), metadata.st_uid, metadata.st_gid)
            stream.write(content.encode('utf-8'))
            stream.flush()
            os.fsync(stream.fileno())
        current = _file(instance, path)
        if not current['editable'] or not hmac.compare_digest(current['revision'], revision):
            raise HTTPException(status_code=409, detail='环境文件已变化，请重新读取')
        actual = local.stat()
        if (actual.st_dev, actual.st_ino) != (metadata.st_dev, metadata.st_ino):
            raise HTTPException(status_code=409, detail='环境文件身份已变化，请重新读取')
        os.replace(temporary, local)
    except OSError as exc:
        raise HTTPException(status_code=409, detail=f'无法保存环境文件：{exc}') from exc
    finally:
        temporary.unlink(missing_ok=True)
    return {'path': path, 'changed': True, 'changes': changes}
