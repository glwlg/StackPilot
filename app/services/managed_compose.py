"""Compose applications with an explicit, immutable execution context."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import posixpath
import re
import socket
import stat
import subprocess
import secrets
import tempfile
from datetime import datetime
from typing import Any

from docker.errors import DockerException
from fastapi import HTTPException

from app.core.config import settings
from app.models import AppInstance
from app.services import compose_build_context, compose_storage_service, docker_target, remote_docker_files
from app.services.docker_service import get_docker_client

PROJECT_PATTERN = re.compile(r'^stackpilot-compose-[0-9a-f]{20}$')
COMPOSE_PROJECT_PATTERN = re.compile(r'^[a-z0-9][a-z0-9_-]{0,119}$')
PROFILE_PATTERN = re.compile(r'^[a-zA-Z0-9][a-zA-Z0-9_.-]*$')


def _host_path(path: str, directory: str) -> str:
    if not path or '\0' in path:
        raise HTTPException(status_code=400, detail='Compose 路径无效')
    return posixpath.normpath(path if path.startswith('/') else posixpath.join(directory, path))


def _read_host_file(path: str) -> bytes:
    if docker_target.remote_target() is not None:
        return remote_docker_files.read(path)
    try:
        root = Path(settings.host_root_dir or '/').resolve(strict=True)
        local, _, _, _ = compose_storage_service._resolve_host_path(root, path)
        if not local.is_file():
            raise ValueError('不是普通文件')
        if local.stat().st_size > 4 * 1024 * 1024:
            raise ValueError('文件超过 4 MB')
        return local.read_bytes()
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=f'无法读取文件 {path}：{exc}') from exc


def normalize_context(value: dict[str, Any]) -> dict[str, Any]:
    directory = str(value.get('working_dir') or '')
    if not directory.startswith('/') or '\0' in directory:
        raise HTTPException(status_code=400, detail='工作目录必须是宿主机绝对路径')
    directory = posixpath.normpath(directory)
    if docker_target.remote_target() is not None:
        remote_docker_files.check_directory(directory)
    else:
        try:
            root = Path(settings.host_root_dir or '/').resolve(strict=True)
            local, _, _, _ = compose_storage_service._resolve_host_path(root, directory)
            if not local.is_dir():
                raise ValueError('不是目录')
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=409, detail=f'工作目录不可访问：{directory}') from exc
    files = value.get('files') or []
    env_files = value.get('env_files') or []
    profiles = value.get('profiles') or []
    registry_dir = str(value.get('registry_config_dir') or '')
    if not isinstance(files, list) or not files or len(files) > 20 or not isinstance(env_files, list) or len(env_files) > 20:
        raise HTTPException(status_code=400, detail='请指定 1 至 20 个 Compose 文件和不超过 20 个环境文件')
    if not isinstance(profiles, list) or len(profiles) > 20:
        raise HTTPException(status_code=400, detail='profiles 数量无效')
    files = [_host_path(str(path), directory) for path in files]
    env_files = [_host_path(str(path), directory) for path in env_files]
    profiles = [str(profile) for profile in profiles]
    if len(set(files)) != len(files) or len(set(env_files)) != len(env_files) or len(set(profiles)) != len(profiles):
        raise HTTPException(status_code=400, detail='配置文件、环境文件和 profiles 不能重复')
    if any(not PROFILE_PATTERN.fullmatch(profile) for profile in profiles):
        raise HTTPException(status_code=400, detail='profile 名称无效')
    for path in [*files, *env_files]:
        _read_host_file(path)
    result = {'working_dir': directory, 'files': files, 'env_files': env_files, 'profiles': profiles}
    if registry_dir:
        if not registry_dir.startswith('/') or posixpath.normpath(registry_dir) != registry_dir or '\0' in registry_dir:
            raise HTTPException(status_code=400, detail='Docker 凭据目录必须是宿主机绝对路径')
        config_path = posixpath.join(registry_dir, 'config.json')
        try:
            registry = json.loads(_read_host_file(config_path))
        except (ValueError, UnicodeDecodeError) as exc:
            raise HTTPException(status_code=409, detail='Docker 凭据配置不是有效的 JSON') from exc
        if not isinstance(registry, dict):
            raise HTTPException(status_code=409, detail='Docker 凭据配置无效')
        if registry.get('credsStore') or registry.get('credHelpers'):
            raise HTTPException(status_code=409, detail='暂不支持凭据助手，请选择包含直接认证信息的 Docker 配置')
        result['registry_config_dir'] = registry_dir
    return result


def _command(project: str, context: dict[str, Any], args: list[str]) -> list[str]:
    if not COMPOSE_PROJECT_PATTERN.fullmatch(project):
        raise HTTPException(status_code=400, detail='Compose 项目标识无效')
    command = ['compose', '--project-directory', context['working_dir'], '-p', project]
    for path in context['files']:
        command.extend(['-f', path])
    for path in context['env_files']:
        command.extend(['--env-file', path])
    for profile in context['profiles']:
        command.extend(['--profile', profile])
    return [*command, *args]


def _command_timeout(args: list[str]) -> int:
    if 'pull' in args or '--pull' in args:
        return max(600, settings.docker_timeout * 30)
    return max(120, settings.docker_timeout * 20)


def _run(project: str, context: dict[str, Any], args: list[str]) -> str:
    command = _command(project, context, args)
    timeout = _command_timeout(args)
    if docker_target.remote_target() is not None:
        return remote_docker_files.run_compose(command, context, timeout)
    containerized = Path('/.dockerenv').exists()
    if containerized and not settings.host_root_dir:
        raise HTTPException(status_code=409, detail='未挂载宿主机根目录，无法运行 Compose')
    temporary_root = Path(settings.host_root_dir) / 'tmp' if containerized else Path(tempfile.gettempdir())
    try:
        with tempfile.TemporaryDirectory(prefix='stackpilot-compose-', dir=temporary_root) as temporary:
            local_config = Path(temporary)
            command_config = '/tmp/' + local_config.name if containerized else str(local_config)
            registry_dir = context.get('registry_config_dir')
            if registry_dir:
                credentials = _read_host_file(posixpath.join(registry_dir, 'config.json'))
                with os.fdopen(os.open(local_config / 'config.json', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as file:
                    file.write(credentials)
            environment = {
                'PATH': '/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin',
                'HOME': command_config, 'DOCKER_CONFIG': command_config,
                'COMPOSE_DISABLE_ENV_FILE': '1', 'COMPOSE_ANSI': 'never',
            }
            return _execute(command, context, environment, containerized, timeout=timeout)
    except HTTPException:
        raise
    except OSError as exc:
        raise HTTPException(status_code=409, detail=f'无法准备 Compose 执行环境：{exc}') from exc


def _execute(
    command: list[str],
    context: dict[str, Any],
    environment: dict[str, str],
    containerized: bool,
    timeout: int | None = None,
) -> str:
    timeout = timeout or max(120, settings.docker_timeout * 20)
    if not containerized:
        try:
            result = subprocess.run(['docker', *command], cwd=context['working_dir'], env=environment, capture_output=True, text=True, timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise HTTPException(status_code=409, detail=f'Compose 执行失败：{type(exc).__name__}') from exc
        if result.returncode:
            raise HTTPException(status_code=409, detail=f'Compose 执行失败（退出码 {result.returncode}），请检查配置文件、环境文件和目标资源')
        return result.stdout
    client = get_docker_client()
    helper = None
    try:
        current = client.containers.get(socket.gethostname())
        image = str((current.attrs.get('Config') or {}).get('Image') or '')
        if not image:
            raise HTTPException(status_code=409, detail='无法确定 Compose 执行环境')
        helper = client.containers.create(
            image, command=command, entrypoint=['chroot', '/hostroot', '/usr/bin/docker'],
            volumes={'/': {'bind': '/hostroot', 'mode': 'rw'}}, network_mode='host',
            environment=environment, labels={'stackpilot.compose-helper': 'true'},
        )
        helper.start()
        result = helper.wait(timeout=timeout)
        code = int(result.get('StatusCode', -1))
        if code:
            raise HTTPException(status_code=409, detail=f'Compose 执行失败（退出码 {code}），请检查配置文件、环境文件和目标资源')
        return helper.logs(stdout=True, stderr=False).decode('utf-8', errors='strict')
    except DockerException as exc:
        raise HTTPException(status_code=409, detail=f'无法运行 Compose 执行环境：{type(exc).__name__}') from exc
    finally:
        if helper is not None:
            helper.remove(force=True)


def preview(project: str, raw_context: dict[str, Any]) -> dict[str, Any]:
    context = normalize_context(raw_context)
    raw = _run(project, context, ['config', '--format', 'json'])
    try:
        model = json.loads(raw)
        services = model['services']
        if not isinstance(services, dict) or not services:
            raise ValueError('没有可用服务')
    except (TypeError, KeyError, ValueError) as exc:
        raise HTTPException(status_code=409, detail='Compose 配置中没有可用服务') from exc
    builds, build_hashes = compose_build_context.build_sources(model, context['working_dir'])
    files_to_hash = list(dict.fromkeys([*context['files'], *context['env_files']]))
    if context.get('registry_config_dir'):
        files_to_hash.append(posixpath.join(context['registry_config_dir'], 'config.json'))
    for build in builds:
        if build['dockerfile'] != 'inline':
            files_to_hash.append(build['dockerfile'])
    for category in ('configs', 'secrets'):
        for item in (model.get(category) or {}).values():
            if isinstance(item, dict) and isinstance(item.get('file'), str):
                files_to_hash.append(_host_path(item['file'], context['working_dir']))
    file_hashes = {path: hashlib.sha256(_read_host_file(path)).hexdigest() for path in dict.fromkeys(files_to_hash)}
    revision_payload = {'context': context, 'project': project, 'files': file_hashes, 'model': model}
    target = docker_target.remote_target()
    if target is not None:
        revision_payload['server_id'] = target.server_id
    if build_hashes:
        revision_payload['build_contexts'] = build_hashes
    payload = json.dumps(revision_payload, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
    revision = hmac.new(settings.secret_key.encode(), payload, hashlib.sha256).hexdigest()
    summary = []
    for name, service in services.items():
        mounts = service.get('volumes') or []
        summary.append({
            'name': name,
            'image': service.get('image') or '',
            'container_name': service.get('container_name') or '',
            'network_mode': service.get('network_mode') or '',
            'pid': service.get('pid') or '',
            'privileged': bool(service.get('privileged')),
            'cap_add': service.get('cap_add') or [],
            'ports': [{'published': port.get('published'), 'target': port.get('target'), 'protocol': port.get('protocol'), 'host_ip': port.get('host_ip')} for port in service.get('ports') or [] if isinstance(port, dict)],
            'mounts': [{'type': mount.get('type'), 'source': mount.get('source'), 'target': mount.get('target')} for mount in mounts if isinstance(mount, dict)],
        })
    storage = [
        {'key': name, 'name': value.get('name') or name, 'external': bool(value.get('external'))}
        for name, value in (model.get('volumes') or {}).items() if isinstance(value, dict)
    ]
    networks = [
        {'key': name, 'name': value.get('name') or name, 'external': bool(value.get('external'))}
        for name, value in (model.get('networks') or {}).items() if isinstance(value, dict)
    ]
    hash_output = _run(project, context, ['config', '--hash', '*'])
    service_hashes = {}
    for line in hash_output.splitlines():
        parts = line.split()
        if len(parts) != 2 or not re.fullmatch(r'[a-f0-9]{64}', parts[1]):
            raise HTTPException(status_code=409, detail='无法确认 Compose 服务配置标识')
        service_hashes[parts[0]] = parts[1]
    client = get_docker_client()
    filters = {'label': f'com.docker.compose.project={project}'}
    containers = client.containers.list(all=True, filters=filters)
    runtime = []
    for container in containers:
        attrs = container.attrs or {}
        labels = (attrs.get('Config') or {}).get('Labels') or {}
        service = str(labels.get('com.docker.compose.service') or '')
        runtime.append({
            'id': str(container.id), 'name': str(container.name), 'service': service,
            'status': str((attrs.get('State') or {}).get('Status') or ''),
            'config_hash': str(labels.get('com.docker.compose.config-hash') or ''),
            'config_files': str(labels.get('com.docker.compose.project.config_files') or ''),
            'working_dir': str(labels.get('com.docker.compose.project.working_dir') or ''),
        })
    runtime.sort(key=lambda item: item['id'])
    live_networks = sorted((str(item.id), str(item.name)) for item in client.networks.list(filters=filters))
    live_volumes = sorted((str(item.name), str((item.attrs or {}).get('CreatedAt') or '')) for item in client.volumes.list(filters=filters))
    runtime_data = [runtime, live_networks, live_volumes]
    if target is not None:
        runtime_data.append(target.server_id)
    runtime_payload = json.dumps(runtime_data, sort_keys=True, ensure_ascii=False).encode()
    runtime_revision = hmac.new(settings.secret_key.encode(), runtime_payload, hashlib.sha256).hexdigest()
    containers_public = []
    for item in runtime:
        source_dir = item['working_dir']
        source_files = [
            _host_path(path.strip(), source_dir)
            for path in item['config_files'].split(',')
            if path.strip() and source_dir
        ]
        if not source_dir or not source_files:
            source_match = 'unknown'
        else:
            source_match = (
                'match' if posixpath.normpath(source_dir) == context['working_dir'] and source_files == context['files']
                else 'different'
            )
        containers_public.append({
            'id': item['id'], 'name': item['name'], 'service': item['service'], 'status': item['status'],
            'drift': not item['config_hash'] or service_hashes.get(item['service']) != item['config_hash'],
            'source_match': source_match, 'source_working_dir': source_dir, 'source_files': source_files,
        })
    return {
        'project': project, 'context': context, 'revision': revision, 'runtime_revision': runtime_revision,
        'services': summary, 'volumes': storage, 'networks': networks, 'containers': containers_public, 'builds': builds,
    }


def check_install_ports(result: dict[str, Any]) -> None:
    """Reject occupied published ports before creating any project resources."""
    from app.services.host_ports import tcp_port_is_listening, udp_port_is_bound

    seen: set[tuple[str, int]] = set()
    for service in result.get('services') or []:
        for binding in service.get('ports') or []:
            published = str(binding.get('published') or '')
            if not published or published == '0':
                continue
            protocol = str(binding.get('protocol') or 'tcp').lower()
            if protocol not in {'tcp', 'udp'}:
                raise HTTPException(status_code=409, detail=f'暂不支持检查 {protocol} 端口')
            parts = published.split('-')
            if len(parts) > 2 or any(not part.isdigit() for part in parts):
                raise HTTPException(status_code=409, detail='无法检查 Compose 端口范围')
            start, end = int(parts[0]), int(parts[-1])
            if start < 1 or end > 65535 or end < start or end - start > 500:
                raise HTTPException(status_code=409, detail='Compose 端口范围无效或超过 501 个端口')
            for port in range(start, end + 1):
                key = (protocol, port)
                if key in seen:
                    raise HTTPException(status_code=409, detail=f'Compose 配置重复使用 {port}/{protocol} 端口')
                seen.add(key)
                occupied = tcp_port_is_listening(port) if protocol == 'tcp' else udp_port_is_bound(port)
                if occupied:
                    raise HTTPException(status_code=409, detail=f'目标服务器端口 {port}/{protocol} 已被占用')


def takeover_preview(instance: AppInstance, raw_context: dict[str, Any]) -> dict[str, Any]:
    config = instance.config or {}
    if config.get('runtime') != 'compose' or config.get('management') != 'associated':
        raise HTTPException(status_code=409, detail='只有仅关联的 Compose 项目可以接管')
    return preview(instance.compose_project, raw_context)


def action(instance: AppInstance, action_name: str, expected_revision: str, expected_runtime_revision: str) -> dict[str, Any]:
    config = instance.config or {}
    if config.get('runtime') != 'compose' or config.get('management') != 'managed':
        raise HTTPException(status_code=409, detail='此实例不是 StackPilot 管理的 Compose 应用')
    context = config.get('compose_context') or {}
    result = preview(instance.compose_project, context)
    if not hmac.compare_digest(result['revision'], expected_revision) or not hmac.compare_digest(result['revision'], str(config.get('compose_revision') or '')):
        raise HTTPException(status_code=409, detail='Compose 配置已变化，请先检查并确认当前配置')
    if not hmac.compare_digest(result['runtime_revision'], expected_runtime_revision):
        raise HTTPException(status_code=409, detail='Compose 运行资源已变化，请重新检查')
    pull_cmd = ['pull', '--ignore-buildable'] if result['builds'] else ['pull']
    up_cmd = ['up', '-d', '--build'] if result['builds'] else ['up', '-d']
    steps_by_action = {
        'up': [up_cmd],
        'pull': [pull_cmd],
        'pull_up': [pull_cmd, up_cmd],
        'stop': [['stop']],
        'restart': [['restart']],
        'down': [['down', '--remove-orphans']],
    }
    if action_name not in steps_by_action:
        raise HTTPException(status_code=400, detail='不支持的 Compose 操作')
    for command in steps_by_action[action_name]:
        _run(instance.compose_project, result['context'], command)
    return {'project': instance.compose_project, 'action': action_name}


def storage_scope(instance: AppInstance) -> dict[str, Any]:
    config = instance.config or {}
    if config.get('runtime') != 'compose' or config.get('management') != 'managed':
        raise HTTPException(status_code=409, detail='此实例不是 StackPilot 管理的 Compose 应用')
    client = get_docker_client()
    result = compose_storage_service.compose_storage_preview(client, instance.compose_project, settings.host_root_dir)
    external = {item['name'] for item in config.get('compose_volumes', []) if item.get('external')}
    for item in result['volumes']:
        labels = (client.volumes.get(item['name']).attrs or {}).get('Labels') or {}
        if item['name'] in external:
            item.update(removable=False, reason='外部数据卷，不能从应用中删除')
        elif labels.get('com.docker.compose.project') != instance.compose_project or not labels.get('com.docker.compose.volume'):
            item.update(removable=False, reason='数据卷归属无法确认')
    context = config.get('compose_context') or {}
    owned_directory = False
    if result['binds'] and config.get('template_revision') and docker_target.remote_target() is not None:
        owned_directory = remote_docker_files.is_private_project(instance.compose_project, str(context.get('working_dir') or ''))
    protected_files = [str(path) for path in (context.get('files') or []) + (context.get('env_files') or [])]
    if context.get('registry_config_dir'):
        protected_files.append(posixpath.join(str(context['registry_config_dir']), 'config.json'))
    protected_unverified = False
    if owned_directory:
        for path in list(protected_files):
            try:
                protected_files.append(str(remote_docker_files.file_info(path, check_editable=False)['canonical']))
            except (HTTPException, KeyError, TypeError):
                protected_unverified = True
    for item in result['binds']:
        directory = str(context.get('working_dir') or '')
        owned = owned_directory and item['path'] != directory and compose_storage_service._within(item['path'], directory)
        contains_config = any(compose_storage_service._within(path, item['path']) for path in protected_files)
        if not owned:
            item.update(removable=False, reason=item['reason'] or '挂载目录归属无法确认')
        elif protected_unverified:
            item.update(removable=False, reason='无法确认部署配置或认证文件的位置')
        elif contains_config:
            item.update(removable=False, reason='挂载目录包含部署配置或认证文件')
    return result


def public_storage_scope(instance: AppInstance) -> dict[str, Any]:
    scope = storage_scope(instance)
    for item in scope['binds']:
        item.pop('_resolved', None)
    return scope


def source_files(instance: AppInstance) -> list[dict[str, Any]]:
    context = (instance.config or {}).get('compose_context') or {}
    paths = context.get('files') or []
    if not isinstance(paths, list) or not paths:
        raise HTTPException(status_code=409, detail='Compose 配置来源无效')
    if docker_target.remote_target() is not None:
        result = []
        for index, host_path in enumerate(paths):
            info = remote_docker_files.file_info(host_path)
            result.append({
                'project': instance.compose_project, 'name': posixpath.basename(host_path),
                'host_path': host_path, 'container_path': host_path, 'path': host_path,
                'source': 'managed', 'primary': index == 0, 'mounted': False, 'exists': True,
                'readable': info['readable'], 'writable': info['editable'], 'editable': info['editable'],
                'save_allowed': settings.compose_host_write_enabled, 'readonly_reason': info['reason'],
                'status': 'editable' if info['editable'] else 'readable',
                'status_label': '可保存' if info['editable'] else '只读', 'size': info['size'],
                'modified_at': datetime.fromtimestamp(info['mtime']).isoformat(),
            })
        return result
    root = Path(settings.host_root_dir or '/').resolve(strict=True)
    result = []
    for index, host_path in enumerate(paths):
        try:
            local, _, metadata, is_link = compose_storage_service._resolve_host_path(root, host_path)
            readable = stat.S_ISREG(metadata.st_mode) and os.access(local, os.R_OK)
            extended = bool(os.listxattr(local))
            editable = (
                readable and not is_link and metadata.st_nlink == 1 and not extended
                and settings.compose_host_write_enabled and os.access(local, os.W_OK)
                and os.access(local.parent, os.W_OK | os.X_OK)
            )
            reason = '' if editable else '未开放宿主机写入或文件不可写'
            if is_link or metadata.st_nlink != 1:
                reason = '符号链接或多重硬链接文件不能在此保存'
            elif extended:
                reason = '文件包含扩展属性，不能在此保存'
            result.append({
                'project': instance.compose_project, 'name': Path(host_path).name, 'host_path': host_path,
                'container_path': str(local), 'path': str(local), 'source': 'managed', 'primary': index == 0,
                'mounted': True, 'exists': True, 'readable': readable, 'writable': os.access(local, os.W_OK),
                'editable': editable, 'save_allowed': settings.compose_host_write_enabled,
                'readonly_reason': reason, 'status': 'editable' if editable else 'readable',
                'status_label': '可保存' if editable else '只读', 'size': metadata.st_size,
                'modified_at': datetime.fromtimestamp(metadata.st_mtime).isoformat(),
            })
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=409, detail=f'无法访问 Compose 文件 {host_path}：{exc}') from exc
    return result


def source_config(instance: AppInstance, requested: str | None = None) -> dict[str, Any]:
    files = source_files(instance)
    selected = next((item for item in files if requested in (item['host_path'], item['container_path'])), None) if requested else files[0]
    if selected is None:
        raise HTTPException(status_code=404, detail='该文件不属于应用的 Compose 配置')
    if not selected['readable']:
        raise HTTPException(status_code=409, detail='Compose 文件不可读取')
    raw = _read_host_file(selected['host_path'])
    try:
        content = raw.decode('utf-8')
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=409, detail='Compose 文件不是 UTF-8 编码') from exc
    return {
        'project': instance.compose_project, 'path': selected['path'], 'host_path': selected['host_path'],
        'container_path': selected['container_path'], 'editable': selected['editable'], 'file': selected,
        'files': files, 'content': content, 'content_sha256': hashlib.sha256(raw).hexdigest(),
        'managed_instance_id': instance.id,
    }


def save_source_file(instance: AppInstance, requested: str, baseline: str, content: str) -> dict[str, Any]:
    current = source_config(instance, requested)
    if not current['editable']:
        raise HTTPException(status_code=409, detail='当前 Compose 文件不能保存')
    if not hmac.compare_digest(current['content_sha256'], baseline):
        raise HTTPException(status_code=409, detail='Compose 配置已发生变化，请重新加载')
    if not content.strip() or any(line[:len(line) - len(line.lstrip())].find('\\t') >= 0 for line in content.splitlines()):
        raise HTTPException(status_code=400, detail='配置内容不能为空，缩进不能使用 Tab')
    if docker_target.remote_target() is not None:
        saved = remote_docker_files.atomic_replace(current['host_path'], baseline, content, instance.compose_project, 'yml')
        from app.services import docker_service
        return {
            'path': current['path'], 'host_path': current['host_path'], 'container_path': current['container_path'],
            'backup_path': saved['backup_path'], 'baseline_sha256': baseline, 'content_sha256': saved['content_sha256'],
            'diff_summary': docker_service.compose_config_diff_summary(current['content'], content),
            'validation': {'status': 'passed', 'summary': '基础检查通过，请在应用实例中检查完整配置'},
        }
    path = Path(current['container_path'])
    original = path.read_bytes()
    metadata = path.stat()
    backup_dir = Path(settings.backup_dir) / 'compose'
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    backup = backup_dir / f'{instance.compose_project}-{stamp}-{secrets.token_hex(4)}.yml'
    temporary = path.with_name(f'.{path.name}.stackpilot-{secrets.token_hex(8)}')
    try:
        with os.fdopen(os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as file:
            file.write(original)
        with temporary.open('xb') as file:
            os.fchmod(file.fileno(), stat.S_IMODE(metadata.st_mode))
            os.fchown(file.fileno(), metadata.st_uid, metadata.st_gid)
            file.write(content.encode('utf-8'))
            file.flush()
            os.fsync(file.fileno())
        again = source_config(instance, requested)
        if not again['editable'] or not hmac.compare_digest(again['content_sha256'], baseline):
            raise HTTPException(status_code=409, detail='Compose 配置已发生变化，请重新加载')
        if (path.stat().st_dev, path.stat().st_ino) != (metadata.st_dev, metadata.st_ino):
            raise HTTPException(status_code=409, detail='Compose 文件身份已发生变化，请重新加载')
        os.replace(temporary, path)
    except OSError as exc:
        raise HTTPException(status_code=409, detail=f'无法保存 Compose 文件：{exc}') from exc
    finally:
        temporary.unlink(missing_ok=True)
    from app.services import docker_service
    return {
        'path': current['path'], 'host_path': current['host_path'], 'container_path': current['container_path'],
        'backup_path': str(backup), 'baseline_sha256': baseline, 'content_sha256': hashlib.sha256(content.encode('utf-8')).hexdigest(),
        'diff_summary': docker_service.compose_config_diff_summary(current['content'], content),
        'validation': {'status': 'passed', 'summary': '基础检查通过，请在应用实例中检查完整配置'},
    }
