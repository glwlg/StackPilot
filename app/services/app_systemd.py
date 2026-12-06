"""Explicitly associated systemd services on local or pinned SSH targets."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import shlex
import socket
import subprocess
import time
from typing import Any

from docker.errors import DockerException
from fastapi import HTTPException
import paramiko

from app.core.config import settings
from app.models import AppInstance
from app.services.docker_service import get_docker_client
from app.services.runner_service import BaseRunner, LocalRunner, SshRunner, open_pinned_ssh_client

UNIT_PATTERN = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.@:-]{0,151}\.service$')
PROPERTIES = ('Id', 'Description', 'LoadState', 'ActiveState', 'SubState', 'UnitFileState',
              'FragmentPath', 'DropInPaths', 'ActiveEnterTimestampMonotonic', 'ExecMainStartTimestampMonotonic')


def validate_unit(unit: str) -> str:
    value = str(unit).strip()
    if not UNIT_PATTERN.fullmatch(value):
        raise HTTPException(status_code=400, detail='系统服务名称无效')
    return value


def _execute(runner: BaseRunner, args: list[str], *, timeout: int = 30) -> str:
    if not args or args[0] not in {'systemctl', 'journalctl'}:
        raise ValueError('unsupported executable')
    code: int
    stdout: str
    stderr: str
    if isinstance(runner, LocalRunner) and not Path('/.dockerenv').exists():
        try:
            result = subprocess.run(args, env={**os.environ, 'LC_ALL': 'C'}, text=True, capture_output=True, timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise HTTPException(status_code=409, detail=f'系统服务访问失败：{type(exc).__name__}') from exc
        code, stdout, stderr = result.returncode, result.stdout, result.stderr
    elif isinstance(runner, LocalRunner):
        if not settings.host_root_dir:
            raise HTTPException(status_code=409, detail='未挂载宿主机根目录，无法访问系统服务')
        client = get_docker_client()
        helper = None
        try:
            current = client.containers.get(socket.gethostname())
            image = str((current.attrs.get('Config') or {}).get('Image') or '')
            if not image:
                raise HTTPException(status_code=409, detail='无法确定系统服务执行环境')
            helper = client.containers.create(
                image, entrypoint=['chroot', '/hostroot', '/usr/bin/' + args[0]], command=args[1:],
                volumes={'/': {'bind': '/hostroot', 'mode': 'rw'}}, network_mode='host',
                environment={'LC_ALL': 'C'}, labels={'stackpilot.systemd-helper': 'true'},
            )
            helper.start()
            code = int(helper.wait(timeout=timeout).get('StatusCode', -1))
            stdout = helper.logs(stdout=True, stderr=False).decode('utf-8', errors='replace')
            stderr = helper.logs(stdout=False, stderr=True).decode('utf-8', errors='replace')
        except (DockerException, OSError) as exc:
            raise HTTPException(status_code=409, detail=f'系统服务执行环境不可用：{type(exc).__name__}') from exc
        finally:
            if helper is not None:
                helper.remove(force=True)
    elif isinstance(runner, SshRunner):
        client = None
        try:
            client = open_pinned_ssh_client(runner.server, runner.credential, runner.private_key, timeout=min(timeout, 12))
            command = 'LC_ALL=C ' + shlex.join(args)
            stdin, remote_stdout, remote_stderr = client.exec_command(command, timeout=timeout)
            stdin.close()
            channel = remote_stdout.channel
            deadline = time.monotonic() + timeout
            output, errors = bytearray(), bytearray()
            while not channel.exit_status_ready() or channel.recv_ready() or channel.recv_stderr_ready():
                if time.monotonic() >= deadline:
                    channel.close()
                    raise TimeoutError('systemd command timed out')
                received = False
                if channel.recv_ready():
                    output.extend(channel.recv(65536))
                    received = True
                if channel.recv_stderr_ready():
                    errors.extend(channel.recv_stderr(65536))
                    received = True
                if len(output) + len(errors) > 4 * 1024 * 1024:
                    channel.close()
                    raise HTTPException(status_code=409, detail='系统服务返回内容过大')
                if not received:
                    time.sleep(0.05)
            stdout = output.decode('utf-8', errors='replace')
            stderr = errors.decode('utf-8', errors='replace')
            code = channel.recv_exit_status()
        except (HTTPException, paramiko.SSHException, OSError, TimeoutError, ValueError) as exc:
            detail = str(exc.detail) if isinstance(exc, HTTPException) else type(exc).__name__
            raise HTTPException(status_code=409, detail=f'系统服务连接失败：{detail}') from exc
        finally:
            if client is not None:
                client.close()
    else:
        raise HTTPException(status_code=409, detail='目标不支持系统服务')
    if code:
        detail = ' '.join(stderr.strip().split())[:600]
        raise HTTPException(status_code=409, detail=f'系统服务操作失败（退出码 {code}）' + (f'：{detail}' if detail else ''))
    if len(stdout.encode('utf-8')) > 4 * 1024 * 1024:
        raise HTTPException(status_code=409, detail='系统服务返回内容过大')
    return stdout


def discover(runner: BaseRunner) -> list[dict[str, str]]:
    units = _execute(runner, ['systemctl', 'list-units', '--type=service', '--all', '--no-legend', '--no-pager', '--plain', '--full'])
    files = _execute(runner, ['systemctl', 'list-unit-files', '--type=service', '--no-legend', '--no-pager', '--plain', '--full'])
    result: dict[str, dict[str, str]] = {}
    for line in files.splitlines():
        parts = line.split()
        if len(parts) < 2 or not UNIT_PATTERN.fullmatch(parts[0]):
            continue
        result[parts[0]] = {'unit': parts[0], 'description': '', 'active': 'unknown', 'sub': '', 'unit_file_state': parts[1]}
    for line in units.splitlines():
        parts = line.split(None, 4)
        if len(parts) < 4 or not UNIT_PATTERN.fullmatch(parts[0]):
            continue
        item = result.setdefault(parts[0], {'unit': parts[0], 'unit_file_state': '', 'description': '', 'active': '', 'sub': ''})
        item.update(active=parts[2], sub=parts[3], description=parts[4] if len(parts) > 4 else '')
    return sorted(result.values(), key=lambda item: item['unit'])


def service_info(runner: BaseRunner, unit: str) -> dict[str, Any]:
    unit = validate_unit(unit)
    output = _execute(runner, ['systemctl', 'show', '--no-pager', '--property=' + ','.join(PROPERTIES), '--', unit])
    properties = {}
    for line in output.splitlines():
        key, separator, value = line.partition('=')
        if separator and key in PROPERTIES:
            properties[key] = value
    if properties.get('Id') != unit or properties.get('LoadState') == 'not-found' or not properties.get('LoadState'):
        raise HTTPException(status_code=404, detail='系统服务不存在或无法读取')
    encoded = json.dumps(properties, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
    revision = hmac.new(settings.secret_key.encode(), encoded, hashlib.sha256).hexdigest()
    return {
        'unit': unit, 'description': properties.get('Description', ''), 'load': properties['LoadState'],
        'active': properties.get('ActiveState', ''), 'sub': properties.get('SubState', ''),
        'unit_file_state': properties.get('UnitFileState', ''), 'fragment_path': properties.get('FragmentPath', ''),
        'dropin_paths': properties.get('DropInPaths', ''), 'revision': revision,
    }


def instance_info(runner: BaseRunner, instance: AppInstance) -> dict[str, Any]:
    if (instance.config or {}).get('runtime') != 'systemd':
        raise HTTPException(status_code=409, detail='该实例不是系统服务')
    return service_info(runner, str((instance.config or {}).get('service_unit') or ''))


def perform(runner: BaseRunner, instance: AppInstance, action: str, revision: str) -> dict[str, Any]:
    if (instance.config or {}).get('management') != 'managed':
        raise HTTPException(status_code=409, detail='仅关联的服务不能操作')
    if action not in {'start', 'stop', 'restart'}:
        raise HTTPException(status_code=400, detail='不支持的系统服务操作')
    current = instance_info(runner, instance)
    if not hmac.compare_digest(current['revision'], revision):
        raise HTTPException(status_code=409, detail='服务状态已变化，请重新检查')
    _execute(runner, ['systemctl', action, '--', current['unit']], timeout=45)
    return instance_info(runner, instance)


def logs(runner: BaseRunner, instance: AppInstance) -> str:
    unit = validate_unit(str((instance.config or {}).get('service_unit') or ''))
    return _execute(runner, ['journalctl', '--no-pager', '--output=short-iso', '-n', '100', '-u', unit])
