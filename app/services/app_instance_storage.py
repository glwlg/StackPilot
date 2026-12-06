"""Storage ownership checks for StackPilot-managed single-container apps."""

from __future__ import annotations

from typing import Any

from docker.errors import NotFound
from fastapi import HTTPException

from app.core.config import settings
from app.models import AppInstance
from app.services import compose_storage_service


def owned_container(instance: AppInstance, client: Any) -> Any | None:
    config = instance.config or {}
    if config.get("runtime", "docker") != "docker" or config.get("management", "managed") != "managed":
        raise HTTPException(status_code=409, detail="仅关联实例不能从应用市场卸载")
    project = instance.compose_project
    if not project or not instance.container_name:
        raise HTTPException(status_code=409, detail="应用实例缺少容器或资源标识")
    matches = []
    for container in client.containers.list(all=True):
        labels = ((container.attrs or {}).get("Config") or {}).get("Labels") or {}
        if labels.get("com.docker.compose.project") != project:
            continue
        if (
            container.name != instance.container_name
            or labels.get("stackpilot.managed") != "true"
            or labels.get("stackpilot.app_key") != instance.app_key
        ):
            raise HTTPException(status_code=409, detail="应用资源标识与其他容器冲突，无法卸载")
        matches.append(container)
    if len(matches) > 1:
        raise HTTPException(status_code=409, detail="应用资源标识对应多个容器，无法卸载")
    try:
        named = client.containers.get(instance.container_name)
    except NotFound:
        named = None
    if named is not None and (not matches or named.id != matches[0].id):
        raise HTTPException(status_code=409, detail="同名容器不属于当前应用实例")
    return matches[0] if matches else None


def preview(instance: AppInstance, client: Any) -> dict[str, Any]:
    container = owned_container(instance, client)
    result = compose_storage_service.compose_storage_preview(client, instance.compose_project, settings.host_root_dir)
    result["container_id"] = str(container.id) if container else ""
    for item in result["volumes"]:
        volume = client.volumes.get(item["name"])
        labels = (volume.attrs or {}).get("Labels") or {}
        if (
            labels.get("stackpilot.managed") != "true"
            or labels.get("stackpilot.app_key") != instance.app_key
            or labels.get("com.docker.compose.project") != instance.compose_project
        ):
            item["removable"] = False
            item["reason"] = "数据卷归属无法确认"
    managed_paths = set(str(path) for path in (instance.config or {}).get("managed_bind_paths", []))
    for item in result["binds"]:
        if item["path"] not in managed_paths:
            item["removable"] = False
            item["reason"] = item["reason"] or "挂载路径归属无法确认"
    return result
