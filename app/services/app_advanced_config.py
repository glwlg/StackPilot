"""Explicit edits to Docker parameters while preserving unrelated container settings."""
from __future__ import annotations

import copy
import ipaddress
import posixpath
import re
from pathlib import Path
from typing import Any

from docker.errors import NotFound
from fastapi import HTTPException

from app.core.config import settings
from app.models import AppInstance
from app.services import compose_storage_service
from app.services.host_ports import tcp_port_is_listening, udp_port_is_bound

PORT_KEY = re.compile(r'^([1-9][0-9]{0,4})/(tcp|udp)$')
VOLUME_NAME = re.compile(r'^[a-zA-Z0-9][a-zA-Z0-9_.-]*$')


def ports(attrs: dict[str, Any], instance: AppInstance) -> list[dict[str, Any]]:
    result = []
    for container_port, bindings in ((attrs.get('HostConfig') or {}).get('PortBindings') or {}).items():
        match = PORT_KEY.fullmatch(str(container_port))
        for binding in bindings or []:
            raw_port = str(binding.get('HostPort') or '')
            fixed = bool(match and raw_port.isdigit() and 1 <= int(raw_port) <= 65535)
            host_port = int(raw_port) if fixed else None
            result.append({
                'container_port': int(match.group(1)) if match else None,
                'protocol': match.group(2) if match else str(container_port).partition('/')[2],
                'host_ip': str(binding.get('HostIp') or ''),
                'host_port': host_port,
                'primary': host_port is not None and host_port == instance.host_port,
                'editable': fixed,
            })
    return result


def describe(attrs: dict[str, Any], instance: AppInstance) -> dict[str, Any]:
    config = attrs.get('Config') or {}
    host = attrs.get('HostConfig') or {}
    restart = host.get('RestartPolicy') or {}
    return {
        'command_set': bool(config.get('Cmd')),
        'restart_policy': str(restart.get('Name') or 'no'),
        'restart_maximum_retry_count': int(restart.get('MaximumRetryCount') or 0),
        'memory_bytes': int(host.get('Memory') or 0),
        'nano_cpus': int(host.get('NanoCpus') or 0),
        'cpu_editable': not bool(host.get('CpuPeriod') or host.get('CpuQuota')),
        'ports': ports(attrs, instance),
    }


def mount_editability(attrs: dict[str, Any], destination: str) -> tuple[bool, str]:
    if destination in ((attrs.get('Config') or {}).get('Volumes') or {}):
        return False, '镜像声明的数据卷不能直接移除'
    if _mount_references(attrs.get('HostConfig') or {}, destination) != 1:
        return False, '无法唯一确认挂载配置'
    return True, ''


def _port_key(item: dict[str, Any]) -> tuple[int, str, str, int]:
    try:
        container_port, host_port = int(item['container_port']), int(item['host_port'])
        protocol = str(item['protocol'])
        address = str(item.get('host_ip') or '')
        if not 1 <= container_port <= 65535 or not 1 <= host_port <= 65535 or protocol not in {'tcp', 'udp'}:
            raise ValueError
        if address:
            ipaddress.ip_address(address)
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail='端口映射无效') from exc
    return container_port, protocol, address, host_port


def _mount_destination(value: Any) -> str:
    destination = str(value or '')
    if not destination.startswith('/') or '\0' in destination or posixpath.normpath(destination) != destination or destination == '/':
        raise HTTPException(status_code=400, detail='容器挂载目标必须是规范的绝对路径')
    return destination


def _mount_references(host: dict[str, Any], destination: str) -> int:
    references = sum(1 for item in host.get('Mounts') or [] if item.get('Target') == destination)
    for item in host.get('Binds') or []:
        parts = str(item).split(':')
        if len(parts) >= 2 and parts[1] == destination:
            references += 1
    return references


def _validate_advanced(attrs: dict[str, Any], instance: AppInstance, advanced: dict[str, Any]) -> None:
    host = attrs.get('HostConfig') or {}
    config = attrs.get('Config') or {}
    command = advanced.get('command')
    if command is not None and (len(command) > 100 or any(not isinstance(item, str) or '\0' in item or len(item) > 10000 for item in command)):
        raise HTTPException(status_code=400, detail='启动命令无效')
    restart = advanced.get('restart_policy')
    if restart is not None:
        if restart.get('name') not in {'no', 'always', 'unless-stopped', 'on-failure'}:
            raise HTTPException(status_code=400, detail='重启策略无效')
        retries = restart.get('maximum_retry_count')
        if not isinstance(retries, int) or not 0 <= retries <= 10000 or (restart['name'] != 'on-failure' and retries):
            raise HTTPException(status_code=400, detail='重试次数无效')
    memory = advanced.get('memory_bytes')
    if memory is not None:
        if not isinstance(memory, int) or not 0 <= memory <= 2**63 - 1:
            raise HTTPException(status_code=400, detail='内存限制无效')
        swap = int(host.get('MemorySwap') or 0)
        reservation = int(host.get('MemoryReservation') or 0)
        if (swap > 0 and (not memory or memory > swap)) or (reservation and memory and reservation > memory):
            raise HTTPException(status_code=409, detail='内存限制与现有交换空间或内存预留冲突，请先检查容器配置')
    cpus = advanced.get('nano_cpus')
    if cpus is not None:
        if not isinstance(cpus, int) or not 0 <= cpus <= 2**63 - 1:
            raise HTTPException(status_code=400, detail='CPU 限制无效')
        if host.get('CpuPeriod') or host.get('CpuQuota'):
            raise HTTPException(status_code=409, detail='容器已有 CPU 配额配置，不能直接修改 CPU 数量')

    additions = [_port_key(item) for item in advanced.get('add_ports') or []]
    removals = [_port_key(item) for item in advanced.get('remove_ports') or []]
    if len(set(additions)) != len(additions) or len(set(removals)) != len(removals):
        raise HTTPException(status_code=400, detail='端口映射不能重复')
    if additions or removals:
        mode = str(host.get('NetworkMode') or '')
        if mode in {'host', 'none'} or mode.startswith(('container:', 'service:')) or host.get('PublishAllPorts'):
            raise HTTPException(status_code=409, detail='当前网络配置不支持编辑端口映射')
        existing_rows = [_port_key(item) for item in ports(attrs, instance) if item['editable']]
        if len(set(existing_rows)) != len(existing_rows):
            raise HTTPException(status_code=409, detail='当前端口映射存在重复，无法安全修改')
        existing = set(existing_rows)
        if any(item not in existing for item in removals):
            raise HTTPException(status_code=409, detail='待删除的端口映射已变化')
        if any(item[3] == instance.host_port for item in removals):
            raise HTTPException(status_code=409, detail='访问端口请通过访问端口选项修改')
        remaining = existing.difference(removals)
        if any(item in remaining for item in additions):
            raise HTTPException(status_code=409, detail='端口映射已存在')
        endpoints = [(item[1], item[3]) for item in [*remaining, *additions]]
        if len(set(endpoints)) != len(endpoints):
            raise HTTPException(status_code=409, detail='相同协议的宿主端口不能重复使用')

    added_mounts = advanced.get('add_mounts') or []
    removed_mounts = [_mount_destination(value) for value in advanced.get('remove_mounts') or []]
    destinations = [_mount_destination(item.get('destination')) for item in added_mounts]
    if len(set(destinations)) != len(destinations) or len(set(removed_mounts)) != len(removed_mounts):
        raise HTTPException(status_code=400, detail='挂载目标不能重复')
    current = {str(item.get('Destination') or '') for item in attrs.get('Mounts') or []}
    for destination in removed_mounts:
        if destination not in current or _mount_references(host, destination) != 1:
            raise HTTPException(status_code=409, detail=f'无法唯一确认挂载 {destination}')
        if destination in (config.get('Volumes') or {}):
            raise HTTPException(status_code=409, detail=f'镜像声明了 {destination} 数据卷，不能直接移除该挂载')
    if any(destination in current.difference(removed_mounts) for destination in destinations):
        raise HTTPException(status_code=409, detail='挂载目标已被占用')
    for item in added_mounts:
        kind, source = item.get('type'), str(item.get('source') or '')
        if kind == 'bind':
            if not source.startswith('/') or '\0' in source or posixpath.normpath(source) != source:
                raise HTTPException(status_code=400, detail='宿主挂载路径必须是规范的绝对路径')
        elif kind == 'volume':
            if not VOLUME_NAME.fullmatch(source) or len(source) > 255:
                raise HTTPException(status_code=400, detail='数据卷名称无效')
        else:
            raise HTTPException(status_code=400, detail='挂载类型无效')


def plan(attrs: dict[str, Any], instance: AppInstance, advanced: dict[str, Any]) -> list[dict[str, Any]]:
    _validate_advanced(attrs, instance, advanced)
    current = describe(attrs, instance)
    changes = []
    command = advanced.get('command')
    if command is not None and command != (attrs.get('Config') or {}).get('Cmd'):
        changes.append({'label': '启动命令', 'before': '已设置' if current['command_set'] else '未设置', 'after': '已修改'})
    restart = advanced.get('restart_policy')
    if restart is not None and (restart['name'], restart['maximum_retry_count']) != (current['restart_policy'], current['restart_maximum_retry_count']):
        changes.append({'label': '重启策略', 'before': current['restart_policy'], 'after': restart['name']})
    for key, label in (('memory_bytes', '内存限制（字节）'), ('nano_cpus', 'CPU 限制（纳核）')):
        if advanced.get(key) is not None and advanced[key] != current[key]:
            changes.append({'label': label, 'before': current[key], 'after': advanced[key]})
    for action, label in (('add_ports', '添加端口'), ('remove_ports', '移除端口')):
        for item in advanced.get(action) or []:
            container_port, protocol, address, host_port = _port_key(item)
            text = f'{address or "0.0.0.0"}:{host_port} → {container_port}/{protocol}'
            changes.append({'label': label, 'before': '无' if action == 'add_ports' else text, 'after': text if action == 'add_ports' else '无'})
    for item in advanced.get('add_mounts') or []:
        text = f'{item["source"]} → {item["destination"]}（{"只读" if item.get("read_only") else "读写"}）'
        changes.append({'label': '添加挂载', 'before': '无', 'after': text})
    for destination in advanced.get('remove_mounts') or []:
        changes.append({'label': '移除挂载', 'before': destination, 'after': '无'})
    return changes


def check_mount_resources(client: Any, mounts: list[dict[str, Any]]) -> None:
    for item in mounts:
        source = str(item['source'])
        if item['type'] == 'volume':
            try:
                client.volumes.get(source)
            except NotFound as exc:
                raise HTTPException(status_code=409, detail=f'数据卷 {source} 不存在') from exc
        else:
            from app.services import docker_target, remote_docker_files
            if docker_target.remote_target() is not None:
                remote_docker_files.check_path(source)
            else:
                try:
                    root = Path(settings.host_root_dir or '/').resolve(strict=True)
                    compose_storage_service._resolve_host_path(root, source)
                except (OSError, ValueError) as exc:
                    raise HTTPException(status_code=409, detail=f'无法访问宿主路径 {source}') from exc


def check_resources(client: Any, container: Any, advanced: dict[str, Any]) -> None:
    check_mount_resources(client, advanced.get('add_mounts') or [])
    additions = [_port_key(item) for item in advanced.get('add_ports') or []]
    if not additions:
        return
    own = {(item['protocol'], item['host_port']) for item in ports(container.attrs, AppInstance(host_port=None)) if item['editable']}
    others = client.containers.list(all=True)
    for _, protocol, _, port in additions:
        if (protocol, port) in own and container.status == 'running':
            raise HTTPException(status_code=409, detail=f'端口 {port}/{protocol} 正由当前容器使用，请先停止容器')
        for other in others:
            if other.id == container.id:
                continue
            for key, bindings in ((other.attrs.get('HostConfig') or {}).get('PortBindings') or {}).items():
                if str(key).endswith('/' + protocol) and any(str(binding.get('HostPort') or '') == str(port) for binding in bindings or []):
                    raise HTTPException(status_code=409, detail=f'端口 {port}/{protocol} 已被其他容器使用')
        listening = tcp_port_is_listening(port) if protocol == 'tcp' else udp_port_is_bound(port)
        if listening:
            raise HTTPException(status_code=409, detail=f'端口 {port}/{protocol} 已被宿主机程序使用')


def apply(config: dict[str, Any], host: dict[str, Any], attrs: dict[str, Any], instance: AppInstance, advanced: dict[str, Any]) -> set[str]:
    _validate_advanced(attrs, instance, advanced)
    if advanced.get('command') is not None:
        config['Cmd'] = list(advanced['command'])
    if advanced.get('restart_policy') is not None:
        policy = advanced['restart_policy']
        host['RestartPolicy'] = {'Name': policy['name'], 'MaximumRetryCount': policy['maximum_retry_count']}
    if advanced.get('memory_bytes') is not None:
        host['Memory'] = advanced['memory_bytes']
    if advanced.get('nano_cpus') is not None:
        host['NanoCpus'] = advanced['nano_cpus']
    bindings = copy.deepcopy(host.get('PortBindings') or {})
    for item in advanced.get('remove_ports') or []:
        container_port, protocol, address, host_port = _port_key(item)
        key = f'{container_port}/{protocol}'
        bindings[key] = [
            binding for binding in bindings[key]
            if (str(binding.get('HostIp') or ''), str(binding.get('HostPort') or '')) != (address, str(host_port))
        ]
        if not bindings[key]:
            del bindings[key]
    for item in advanced.get('add_ports') or []:
        container_port, protocol, address, host_port = _port_key(item)
        key = f'{container_port}/{protocol}'
        bindings.setdefault(key, []).append({'HostIp': address, 'HostPort': str(host_port)})
        config['ExposedPorts'] = {**(config.get('ExposedPorts') or {}), key: {}}
    if advanced.get('add_ports') or advanced.get('remove_ports'):
        host['PortBindings'] = bindings or None
    removed = set(advanced.get('remove_mounts') or [])
    host['Binds'] = [item for item in host.get('Binds') or [] if not (len(str(item).split(':')) >= 2 and str(item).split(':')[1] in removed)] or None
    host['Mounts'] = [item for item in host.get('Mounts') or [] if item.get('Target') not in removed]
    for item in advanced.get('add_mounts') or []:
        host['Mounts'].append({'Type': item['type'], 'Source': item['source'], 'Target': item['destination'], 'ReadOnly': bool(item.get('read_only'))})
    host['Mounts'] = host['Mounts'] or None
    return removed
