"""Application template and installation mount definitions."""

from __future__ import annotations

import posixpath
import re
from typing import Any

from fastapi import HTTPException

VOLUME_NAME = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*$")


def validate_mounts(items: Any, *, occupied: list[str] | None = None) -> list[dict[str, Any]]:
    if not isinstance(items, list) or len(items) > 100:
        raise HTTPException(status_code=400, detail="挂载项必须是最多 100 项的数组")
    destinations = set(occupied or [])
    result = []
    for item in items:
        if not isinstance(item, dict) or set(item) - {"type", "source", "destination", "read_only", "description"}:
            raise HTTPException(status_code=400, detail="挂载项包含不支持的字段")
        kind, source, destination = item.get("type"), item.get("source"), item.get("destination")
        readonly, description = item.get("read_only", False), item.get("description", "")
        if (
            not isinstance(source, str) or not source or len(source) > 4096 or "\0" in source or ":" in source
            or not isinstance(destination, str) or not destination or len(destination) > 4096
            or "\0" in destination or ":" in destination or not destination.startswith("/")
            or posixpath.normpath(destination) != destination or destination == "/"
            or not isinstance(readonly, bool) or not isinstance(description, str)
            or len(description) > 240 or "\0" in description
        ):
            raise HTTPException(status_code=400, detail="挂载路径或选项无效")
        if kind == "bind":
            if not source.startswith("/") or posixpath.normpath(source) != source:
                raise HTTPException(status_code=400, detail="宿主挂载路径必须是规范的绝对路径")
        elif kind == "volume":
            if len(source) > 255 or not VOLUME_NAME.fullmatch(source):
                raise HTTPException(status_code=400, detail="数据卷名称无效")
        else:
            raise HTTPException(status_code=400, detail="挂载类型无效")
        if destination in destinations:
            raise HTTPException(status_code=400, detail=f"容器挂载目标 {destination} 重复")
        destinations.add(destination)
        result.append({
            "type": kind, "source": source, "destination": destination,
            "read_only": readonly, "description": description.strip(),
        })
    return result


def migrate_legacy_options(options: dict[str, Any], mounts: list[dict[str, Any]]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Convert persisted legacy mount switches into ordinary mount definitions."""
    options = dict(options)
    mounts = list(mounts)
    for key, path in (("docker_socket", "/var/run/docker.sock"), ("host_mnt", "/mnt")):
        if key in options and not isinstance(options[key], bool):
            raise HTTPException(status_code=400, detail="运行选项必须为布尔值")
        if options.pop(key, False):
            mounts.append({
                "type": "bind", "source": path, "destination": path,
                "read_only": True, "description": "",
            })
    return options, mounts
