"""Read-only association and explicit takeover of standalone Docker containers."""
from __future__ import annotations

import hmac
from typing import Any

from docker.errors import NotFound
from fastapi import HTTPException

from app.models import AppInstance
from app.services import app_instance_config
from app.services.docker_service import get_docker_client, summarize_container


def external_container(identifier: str) -> tuple[Any, Any]:
    client = get_docker_client()
    try:
        container = client.containers.get(identifier)
        container.reload()
    except NotFound as exc:
        raise HTTPException(status_code=404, detail='容器不存在，请刷新后重试') from exc
    labels = ((container.attrs or {}).get('Config') or {}).get('Labels') or {}
    if labels.get('stackpilot.managed') == 'true':
        raise HTTPException(status_code=409, detail='该容器已由 StackPilot 管理')
    if any(str(key).startswith('com.docker.compose.') for key in labels):
        raise HTTPException(status_code=409, detail='此容器属于 Compose 项目，请关联对应项目')
    return client, container


def _prepare(instance: AppInstance) -> tuple[Any, Any, dict[str, Any], str]:
    state = instance.config or {}
    if state.get('runtime') != 'docker' or state.get('management') != 'associated':
        raise HTTPException(status_code=409, detail='只有仅关联的 Docker 容器可以接管')
    identifier = str(state.get('container_id') or '')
    if not identifier:
        raise HTTPException(status_code=409, detail='缺少原容器标识')
    client, container = external_container(identifier)
    if str(container.id) != identifier or str(container.name) != instance.container_name:
        raise HTTPException(status_code=409, detail='原容器身份或名称已变化，请重新关联')
    if container.status not in {'running', 'exited', 'created'}:
        raise HTTPException(status_code=409, detail=f'容器当前状态为 {container.status}，无法安全接管')
    attrs = container.attrs
    revision = app_instance_config._revision(instance, attrs)
    unchanged = {
        'host_port': instance.host_port,
        'host_pid': (attrs.get('HostConfig') or {}).get('PidMode') == 'host',
        'docker_socket': app_instance_config._socket_mount(attrs),
        'host_mnt': app_instance_config._host_mnt_mount(attrs),
        'environment_updates': {}, 'environment_remove': [],
    }
    recreation = app_instance_config._recreation_config(attrs, unchanged, instance)
    recreation['Labels'] = {
        **(recreation.get('Labels') or {}),
        'stackpilot.managed': 'true', 'stackpilot.app_key': instance.app_key,
        'stackpilot.runtime': 'docker', 'com.docker.compose.project': instance.compose_project,
        'com.docker.compose.service': 'app',
    }
    return client, container, recreation, revision


def preview(instance: AppInstance) -> dict[str, Any]:
    _, container, _, revision = _prepare(instance)
    summary = summarize_container(container)
    return {
        'revision': revision, 'container_id': summary['id'], 'name': summary['name'],
        'image': summary['image'], 'status': summary['status'], 'ports': summary['ports'],
        'mounts': summary['mounts'],
    }


def take_over(instance: AppInstance, expected_revision: str) -> dict[str, Any]:
    client, container, recreation, revision = _prepare(instance)
    if not hmac.compare_digest(revision, expected_revision):
        raise HTTPException(status_code=409, detail='容器配置或状态已变化，请重新预览')
    image = str((container.attrs.get('Config') or {}).get('Image') or '')
    if not image:
        raise HTTPException(status_code=409, detail='无法确认容器镜像')
    updated = app_instance_config._replace_container(client, instance, container, recreation, revision)
    return {'container_id': str(updated.id), 'image': image, 'status': str(updated.status)}
