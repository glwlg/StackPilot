from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from difflib import SequenceMatcher
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import threading
import time
from typing import Any

import docker
import paramiko
from docker import errors as docker_errors
from fastapi import HTTPException, status

from app.core.config import settings
from app.models import utcnow
from app.services import compose_storage_service, docker_target, remote_docker_files

APIError = docker_errors.APIError
DockerException = docker_errors.DockerException
NotFound = docker_errors.NotFound
logger = logging.getLogger(__name__)

_local_docker_lock = threading.Lock()
_local_docker_client: docker.DockerClient | None = None
_local_docker_factory: Any = None
_local_docker_ping_at: float = 0.0
_LOCAL_DOCKER_PING_TTL = 5.0

_COMPOSE_FILE_NAMES = ("compose.yml", "compose.yaml", "docker-compose.yml", "docker-compose.yaml")
_COMPOSE_KNOWN_ROOTS = (
    "/var/lib/casaos/apps",
    "/DATA/x-box/data/deployment_staging",
    "/opt",
    "/srv",
    str(Path.home() / "workspace"),
)


def _compose_known_roots() -> tuple[str, ...]:
    configured = [item.strip() for item in settings.compose_scan_roots.split(",") if item.strip()]
    return tuple(configured) if configured else _COMPOSE_KNOWN_ROOTS

@dataclass(frozen=True)
class DockerClientBundle:
    client: docker.DockerClient


@dataclass
class DockerExecSession:
    client: docker.DockerClient
    exec_id: str
    socket: Any
    container_id: str
    container_name: str
    shell: str = "sh"
    closed: bool = False
    raw_socket: Any = None

    def read_output(self, size: int = 4096) -> bytes | None:
        if self.closed:
            return b""
        try:
            reader = getattr(self.socket, "recv", None) or getattr(self.socket, "read", None)
            if reader is None:
                raise DockerException("Docker exec socket does not support reads")
            chunk = reader(size)
        except (socket.timeout, TimeoutError):
            return None
        except OSError:
            self.closed = True
            return b""
        if chunk == b"":
            self.closed = True
        return chunk

    def write_input(self, data: str) -> None:
        if self.closed or not data:
            return
        payload = data.encode("utf-8")
        try:
            writer = getattr(self.socket, "sendall", None) or getattr(self.socket, "send", None) or getattr(self.socket, "write", None)
            if writer is None:
                raise DockerException("Docker exec socket does not support writes")
            writer(payload)
        except (socket.timeout, TimeoutError):
            return
        except OSError:
            self.closed = True

    def resize(self, cols: int, rows: int) -> None:
        width = max(20, min(int(cols), 240))
        height = max(6, min(int(rows), 80))
        self.client.api.exec_resize(self.exec_id, width=width, height=height)

    def exit_code(self) -> int | None:
        try:
            payload = self.client.api.exec_inspect(self.exec_id)
            value = payload.get("ExitCode")
            return int(value) if value is not None else None
        except (APIError, DockerException, TypeError, ValueError):
            return None

    def close(self) -> None:
        self.closed = True
        seen: set[int] = set()
        for handle in (self.socket, self.raw_socket, getattr(self.raw_socket, "_response", None)):
            if handle is None or id(handle) in seen:
                continue
            seen.add(id(handle))
            closer = getattr(handle, "close", None)
            if closer is not None:
                try:
                    closer()
                except Exception:
                    pass


def _unwrap_exec_socket(exec_socket: Any) -> Any:
    if isinstance(exec_socket, socket.SocketIO):
        underlying = getattr(exec_socket, "_sock", None)
        if underlying is not None:
            return underlying
    if (
        getattr(exec_socket, "sendall", None) is None
        and getattr(exec_socket, "send", None) is None
        and getattr(exec_socket, "_sock", None) is not None
    ):
        return exec_socket._sock
    return exec_socket


def close_local_docker_client() -> None:
    global _local_docker_client, _local_docker_factory, _local_docker_ping_at
    with _local_docker_lock:
        client = _local_docker_client
        _local_docker_client = None
        _local_docker_factory = None
        _local_docker_ping_at = 0.0
    if client is not None:
        try:
            client.close()
        except Exception:
            pass


def _get_local_docker_client() -> docker.DockerClient:
    global _local_docker_client, _local_docker_factory, _local_docker_ping_at
    factory = docker.from_env
    now = time.monotonic()
    stale_client = None
    with _local_docker_lock:
        if _local_docker_client is not None and _local_docker_factory is factory:
            if now - _local_docker_ping_at < _LOCAL_DOCKER_PING_TTL:
                return _local_docker_client
            try:
                _local_docker_client.ping()
                _local_docker_ping_at = time.monotonic()
                return _local_docker_client
            except (DockerException, OSError):
                stale_client = _local_docker_client
                _local_docker_client = None
                _local_docker_factory = None
                _local_docker_ping_at = 0.0
        elif _local_docker_client is not None:
            stale_client = _local_docker_client
            _local_docker_client = None
            _local_docker_factory = None
            _local_docker_ping_at = 0.0
    if stale_client is not None:
        try:
            stale_client.close()
        except Exception:
            pass

    client = factory(timeout=settings.docker_timeout)
    try:
        client.ping()
    except Exception:
        try:
            client.close()
        except Exception:
            pass
        raise
    with _local_docker_lock:
        if docker.from_env is factory:
            if _local_docker_client is not None and _local_docker_factory is factory:
                try:
                    client.close()
                except Exception:
                    pass
                return _local_docker_client
            _local_docker_client = client
            _local_docker_factory = factory
            _local_docker_ping_at = time.monotonic()
    return client


def get_docker_client() -> docker.DockerClient:
    try:
        target = docker_target.remote_target()
        if target is not None:
            return target.docker_client()
        return _get_local_docker_client()
    except HTTPException:
        raise
    except (DockerException, paramiko.SSHException, OSError) as exc:
        if docker_target.remote_target() is not None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="无法连接目标服务器的 Docker Engine，请检查 SSH 连接和 Docker 权限。",
            ) from exc
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Docker 未连接：StackPilot 无法访问 Docker Engine。请确认 Docker Desktop 或 Docker daemon 已启动，当前运行用户有 Docker 访问权限，并在恢复连接后重试。",
        ) from exc


def _docker_operation_error(action_label: str, exc: BaseException) -> HTTPException:
    reasons = {
        "启动容器": "Docker 拒绝了该操作",
        "停止容器": "Docker 拒绝了该操作",
        "重启容器": "Docker 拒绝了该操作",
        "删除容器": "Docker 拒绝了该操作",
        "拉取镜像": "Docker 无法完成镜像下载",
        "删除镜像": "Docker 拒绝了该操作",
        "删除数据卷": "Docker 拒绝了该操作",
        "删除网络": "Docker 拒绝了该操作",
        "重建前拉取镜像": "Docker 无法完成镜像下载",
        "重建容器": "Docker 未能完成容器替换",
        "执行容器命令": "Docker 拒绝了该操作",
    }
    next_steps = {
        "启动容器": "请确认镜像、端口和依赖资源可用后重试。",
        "停止容器": "请刷新容器状态，确认容器仍存在后重试。",
        "重启容器": "请确认容器仍存在，且镜像、端口和依赖资源可用后重试。",
        "删除容器": "请确认容器已停止，或确认需要强制删除后重试。",
        "拉取镜像": "请确认镜像名称、网络连接和仓库权限后重试。",
        "删除镜像": "请确认镜像没有被容器使用后重试。",
        "删除数据卷": "请确认数据卷没有被容器挂载后重试。",
        "删除网络": "请确认网络没有连接容器后重试。",
        "重建前拉取镜像": "请确认镜像名称、网络连接和仓库权限后重试。",
        "重建容器": "请检查原容器状态、端口占用和镜像配置后重试。",
        "执行容器命令": "请确认容器仍在运行，命令和用户权限正确后重试。",
    }
    logger.warning("Docker operation %s failed: %s", action_label, exc)
    reason = reasons.get(action_label, "Docker 未能完成该操作")
    next_step = next_steps.get(action_label, "请刷新目标状态后重试。")
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"{action_label}失败：{reason}。{next_step}")


def _safe_attrs(obj: Any) -> dict[str, Any]:
    try:
        return obj.attrs or {}
    except APIError:
        return {}


def _labels(attrs: dict[str, Any]) -> dict[str, str]:
    return attrs.get("Config", {}).get("Labels") or attrs.get("Labels") or {}


def _ports(attrs: dict[str, Any]) -> list[dict[str, Any]]:
    ports = attrs.get("NetworkSettings", {}).get("Ports") or {}
    result: list[dict[str, Any]] = []
    for container_port, bindings in ports.items():
        if not bindings:
            result.append({"container": container_port, "host_ip": None, "host_port": None})
            continue
        for binding in bindings:
            result.append(
                {
                    "container": container_port,
                    "host_ip": binding.get("HostIp"),
                    "host_port": int(binding["HostPort"]) if binding.get("HostPort") else None,
                }
            )
    return result


def _mounts(attrs: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "type": item.get("Type"),
            "name": item.get("Name"),
            "source": item.get("Source"),
            "destination": item.get("Destination"),
            "mode": item.get("Mode"),
        }
        for item in attrs.get("Mounts", [])
    ]


def summarize_container(container: Any, *, include_stats: bool = False) -> dict[str, Any]:
    attrs = _safe_attrs(container)
    labels = _labels(attrs)
    state = attrs.get("State", {})
    stats = {}
    if include_stats and container.status == "running":
        try:
            raw = container.stats(stream=False)
            cpu_delta = raw.get("cpu_stats", {}).get("cpu_usage", {}).get("total_usage", 0) - raw.get(
                "precpu_stats", {}
            ).get("cpu_usage", {}).get("total_usage", 0)
            system_delta = raw.get("cpu_stats", {}).get("system_cpu_usage", 0) - raw.get("precpu_stats", {}).get(
                "system_cpu_usage", 0
            )
            cpu_count = len(raw.get("cpu_stats", {}).get("cpu_usage", {}).get("percpu_usage") or []) or 1
            cpu_percent = round((cpu_delta / system_delta) * cpu_count * 100, 2) if system_delta > 0 else 0
            memory_usage = raw.get("memory_stats", {}).get("usage", 0)
            memory_limit = raw.get("memory_stats", {}).get("limit", 0)
            memory_percent = round((memory_usage / memory_limit) * 100, 2) if memory_limit else 0
            stats = {
                "cpu_percent": cpu_percent,
                "memory_usage": memory_usage,
                "memory_limit": memory_limit,
                "memory_percent": memory_percent,
            }
        except DockerException:
            stats = {"cpu_percent": None, "memory_usage": None, "memory_limit": None, "memory_percent": None}
    else:
        stats = {"cpu_percent": None, "memory_usage": None, "memory_limit": None, "memory_percent": None}

    return {
        "id": container.id,
        "short_id": container.short_id,
        "name": container.name,
        "image": attrs.get("Config", {}).get("Image") or ", ".join(container.image.tags),
        "status": container.status,
        "state": state.get("Status", container.status),
        "health": state.get("Health", {}).get("Status"),
        "created": attrs.get("Created"),
        "ports": _ports(attrs),
        "mounts": _mounts(attrs),
        "labels": labels,
        "compose_project": labels.get("com.docker.compose.project"),
        "compose_service": labels.get("com.docker.compose.service"),
        "stats": stats,
    }


def list_containers(all_containers: bool = True, *, include_stats: bool = False) -> list[dict[str, Any]]:
    client = get_docker_client()
    containers = client.containers.list(all=all_containers)
    if not include_stats or not containers:
        return [summarize_container(container, include_stats=False) for container in containers]
    workers = min(8, len(containers))
    with ThreadPoolExecutor(max_workers=workers) as executor:
        return list(executor.map(lambda container: summarize_container(container, include_stats=True), containers))


def get_container(container_id: str) -> Any:
    client = get_docker_client()
    try:
        return client.containers.get(container_id)
    except NotFound as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="容器不存在") from exc


def container_detail(container_id: str) -> dict[str, Any]:
    return summarize_container(get_container(container_id), include_stats=True)


def container_logs(container_id: str, tail: int = 300, since: datetime | None = None, until: datetime | None = None) -> str:
    container = get_container(container_id)
    kwargs: dict[str, Any] = {"tail": max(1, min(tail, 2000)), "timestamps": True}
    if since is not None:
        kwargs["since"] = since
    if until is not None:
        kwargs["until"] = until
    return container.logs(**kwargs).decode("utf-8", errors="replace")


def compose_project_logs(
    project_name: str,
    tail: int = 300,
    q: str = "",
    service: str | None = None,
    container: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
) -> dict[str, Any]:
    project = project_name.strip()
    if not project:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="缺少 Compose 项目名称")
    selected_service = (service or "").strip()
    selected_container = (container or "").strip()
    tail_value = max(1, min(int(tail), 2000))
    client = get_docker_client()
    project_containers = _compose_project_log_containers(client, project)
    if not project_containers:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到该 Compose 项目的容器")

    filtered_containers = project_containers
    if selected_service:
        filtered_containers = [
            item for item in filtered_containers if item[1].get("compose_service") == selected_service
        ]
    if selected_container:
        filtered_containers = [
            item for item in filtered_containers if _compose_log_container_matches(item[1], selected_container)
        ]

    log_entries: list[dict[str, Any]] = []
    partial_errors: list[dict[str, str]] = []
    needle = q.strip().lower()
    for source_index, (docker_container, summary) in enumerate(filtered_containers):
        kwargs: dict[str, Any] = {"tail": tail_value, "timestamps": True}
        if since is not None:
            kwargs["since"] = since
        if until is not None:
            kwargs["until"] = until
        try:
            raw_logs = docker_container.logs(**kwargs).decode("utf-8", errors="replace")
        except (APIError, DockerException) as exc:
            partial_errors.append(
                {
                    "container_id": str(summary.get("id") or ""),
                    "container_name": str(summary.get("name") or ""),
                    "service": str(summary.get("compose_service") or ""),
                    "message": "容器日志读取失败",
                }
            )
            _ = exc
            continue

        for line_index, line in enumerate(raw_logs.splitlines()):
            timestamp_text, message = _split_docker_log_timestamp(line)
            formatted = _format_compose_log_line(summary, timestamp_text, message)
            if needle and needle not in formatted.lower():
                continue
            log_entries.append(
                {
                    "timestamp": timestamp_text,
                    "source_index": source_index,
                    "line_index": line_index,
                    "line": formatted,
                }
            )

    log_entries.sort(key=lambda item: (item["timestamp"] or "9999", item["source_index"], item["line_index"]))
    return {
        "project": project,
        "logs": "\n".join(item["line"] for item in log_entries),
        "tail": tail_value,
        "q": q.strip(),
        "service": selected_service or None,
        "container": selected_container or None,
        "services": _compose_log_services(project_containers),
        "containers": [_compose_log_container_record(summary) for _, summary in project_containers],
        "sources": [_compose_log_container_record(summary) for _, summary in filtered_containers],
        "partial_errors": partial_errors,
    }


def _compose_project_log_containers(client: docker.DockerClient, project_name: str) -> list[tuple[Any, dict[str, Any]]]:
    containers = []
    for item in client.containers.list(all=True):
        summary = summarize_container(item, include_stats=False)
        if summary.get("compose_project") == project_name:
            containers.append((item, summary))
    return sorted(
        containers,
        key=lambda item: (
            str(item[1].get("compose_service") or ""),
            str(item[1].get("name") or ""),
            str(item[1].get("id") or ""),
        ),
    )


def _compose_log_services(containers: list[tuple[Any, dict[str, Any]]]) -> list[str]:
    return sorted({str(summary.get("compose_service") or "") for _, summary in containers if summary.get("compose_service")})


def _compose_log_container_matches(summary: dict[str, Any], target: str) -> bool:
    candidates = {
        str(summary.get("id") or ""),
        str(summary.get("short_id") or ""),
        str(summary.get("name") or ""),
    }
    return target in candidates


def _compose_log_container_record(summary: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": summary.get("id"),
        "short_id": summary.get("short_id"),
        "name": summary.get("name"),
        "service": summary.get("compose_service"),
        "status": summary.get("status"),
        "health": summary.get("health"),
    }


def _split_docker_log_timestamp(line: str) -> tuple[str, str]:
    match = re.match(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?)\s(.*)$", line)
    if not match:
        return "", line
    return match.group(1), match.group(2)


def _format_compose_log_line(summary: dict[str, Any], timestamp_text: str, message: str) -> str:
    service_name = str(summary.get("compose_service") or "")
    container_name = str(summary.get("name") or summary.get("short_id") or summary.get("id") or "")
    source = service_name if service_name and service_name == container_name else "/".join(part for part in (service_name, container_name) if part)
    prefix = f"{source} | " if source else ""
    if timestamp_text:
        return f"{timestamp_text} {prefix}{message}"
    return f"{prefix}{message}"


def _remove_compose_project_labeled_resources(project_name: str) -> dict[str, int]:
    client = get_docker_client()
    container_removed_count = 0
    network_removed_count = 0
    try:
        containers = client.containers.list(all=True, filters={"label": f"com.docker.compose.project={project_name}"})
    except (APIError, DockerException) as exc:
        raise _docker_operation_error("删除 Compose 项目", exc) from exc
    for container in containers:
        try:
            container.remove(force=True, v=False)
            container_removed_count += 1
        except TypeError:
            container.remove(force=True)
            container_removed_count += 1
        except (APIError, DockerException) as exc:
            raise _docker_operation_error("删除 Compose 项目", exc) from exc
    networks_api = getattr(client, "networks", None)
    if networks_api is not None:
        try:
            networks = networks_api.list(filters={"label": f"com.docker.compose.project={project_name}"})
        except (APIError, DockerException, AttributeError):
            networks = []
        for network in networks:
            try:
                attrs = _safe_attrs(network)
                if attrs.get("Containers"):
                    continue
                network.remove()
                network_removed_count += 1
            except (APIError, DockerException, AttributeError):
                continue
    return {"container_removed_count": container_removed_count, "network_removed_count": network_removed_count}


def _delete_compose_manifest_files(config_files: list[dict[str, Any]]) -> dict[str, list[str]]:
    deleted: list[str] = []
    errors: list[str] = []
    seen: set[str] = set()
    if not config_files:
        errors.append("未找到部署清单")
    for item in config_files:
        container_path = str(item.get("container_path") or "")
        if not container_path:
            errors.append(f"{item.get('host_path') or '部署清单'}: 路径未挂载")
            continue
        if container_path in seen:
            continue
        seen.add(container_path)
        path = Path(container_path)
        if path.name not in _COMPOSE_FILE_NAMES:
            errors.append(f"{path}: 不是 Compose 部署清单")
            continue
        try:
            if not path.exists() or not path.is_file():
                errors.append(f"{path}: 文件不存在")
                continue
            path.unlink()
            deleted.append(str(path))
        except OSError:
            errors.append(f"{path}: 删除失败")
    return {"deleted": deleted, "errors": errors}


def container_action(container_id: str, action: str) -> dict[str, Any]:
    container = get_container(container_id)
    action_label = {"start": "启动容器", "stop": "停止容器", "restart": "重启容器"}.get(action, "执行容器操作")
    try:
        if action == "start":
            container.start()
        elif action == "stop":
            container.stop(timeout=15)
        elif action == "restart":
            container.restart(timeout=15)
        else:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不支持的容器操作")
        container.reload()
        return summarize_container(container)
    except (APIError, DockerException) as exc:
        raise _docker_operation_error(action_label, exc) from exc


def remove_container(container_id: str, force: bool = False) -> dict[str, Any]:
    container = get_container(container_id)
    name = container.name
    try:
        container.remove(force=force)
        return {"id": container_id, "name": name, "removed": True}
    except (APIError, DockerException) as exc:
        raise _docker_operation_error("删除容器", exc) from exc


def _summarize_image(image: Any) -> dict[str, Any]:
    attrs = _safe_attrs(image)
    return {
        "id": image.id,
        "short_id": image.short_id,
        "tags": image.tags,
        "created": attrs.get("Created"),
        "size": attrs.get("Size", 0),
    }


def list_images() -> list[dict[str, Any]]:
    client = get_docker_client()
    return [_summarize_image(image) for image in client.images.list()]


def image_detail(image_id: str) -> dict[str, Any]:
    client = get_docker_client()
    try:
        return _summarize_image(client.images.get(image_id))
    except NotFound as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="镜像不存在") from exc


def image_cleanup_plan() -> dict[str, Any]:
    client = get_docker_client()
    containers = client.containers.list(all=True)
    used_image_ids = {container.image.id for container in containers}
    candidates = []
    total_reclaimable = 0
    for image in client.images.list():
        attrs = _safe_attrs(image)
        size = int(attrs.get("Size") or 0)
        tags = image.tags
        reasons = []
        if image.id not in used_image_ids:
            reasons.append("未被容器使用")
        if not tags:
            reasons.append("悬空镜像")
        if size >= 1024 * 1024 * 1024:
            reasons.append("体积较大")
        if reasons:
            total_reclaimable += size if image.id not in used_image_ids else 0
            candidates.append(
                {
                    "id": image.id,
                    "short_id": image.short_id,
                    "tags": tags,
                    "size": size,
                    "reclaimable": image.id not in used_image_ids,
                    "reasons": reasons,
                }
            )
    candidates.sort(key=lambda item: item["size"], reverse=True)
    return {"candidates": candidates, "total_reclaimable": total_reclaimable}


def pull_image(image: str, registry_config_dir: str = "") -> dict[str, Any]:
    client = get_docker_client()
    try:
        pulled = remote_docker_files.pull_image(client, image, registry_config_dir)
        attrs = _safe_attrs(pulled)
        return {
            "id": pulled.id,
            "short_id": pulled.short_id,
            "tags": pulled.tags,
            "created": attrs.get("Created"),
            "size": attrs.get("Size", 0),
        }
    except (APIError, DockerException) as exc:
        raise _docker_operation_error("拉取镜像", exc) from exc


def remove_image(image_id: str, force: bool = False) -> dict[str, Any]:
    client = get_docker_client()
    try:
        client.images.remove(image=image_id, force=force)
        return {"id": image_id, "removed": True}
    except (APIError, DockerException) as exc:
        raise _docker_operation_error("删除镜像", exc) from exc


def remove_images(image_ids: list[str], force: bool = False) -> dict[str, Any]:
    seen: set[str] = set()
    targets: list[str] = []
    for raw_id in image_ids:
        image_id = str(raw_id or "").strip()
        if image_id and image_id not in seen:
            seen.add(image_id)
            targets.append(image_id)
    if not targets:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="缺少要删除的镜像")

    removed: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for image_id in targets:
        try:
            removed.append(remove_image(image_id, force=force))
        except HTTPException as exc:
            errors.append({"id": image_id, "message": str(exc.detail)})

    return {
        "requested_count": len(targets),
        "removed_count": len(removed),
        "failed_count": len(errors),
        "removed": removed,
        "errors": errors,
    }


def list_volumes() -> list[dict[str, Any]]:
    client = get_docker_client()
    volume_sizes = _volume_sizes()
    volume_usage: dict[str, list[dict[str, str]]] = defaultdict(list)
    for container in client.containers.list(all=True):
        attrs = _safe_attrs(container)
        for mount in _mounts(attrs):
            if mount.get("type") == "volume" and mount.get("name"):
                volume_usage[str(mount["name"])].append(
                    {
                        "id": container.id,
                        "name": container.name,
                        "status": container.status,
                        "destination": str(mount.get("destination") or ""),
                    }
                )
    volumes = []
    for volume in client.volumes.list():
        attrs = _safe_attrs(volume)
        containers = volume_usage.get(volume.name, [])
        volumes.append(
            {
                "name": volume.name,
                "driver": attrs.get("Driver"),
                "mountpoint": attrs.get("Mountpoint"),
                "labels": attrs.get("Labels") or {},
                "created": attrs.get("CreatedAt"),
                "size": volume_sizes.get(volume.name),
                "containers": containers,
                "in_use": bool(containers),
            }
        )
    return volumes


def volume_detail(volume_name: str) -> dict[str, Any]:
    for volume in list_volumes():
        if volume["name"] == volume_name:
            return volume
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="数据卷不存在")


def remove_volume(volume_name: str, force: bool = False) -> dict[str, Any]:
    client = get_docker_client()
    try:
        volume = client.volumes.get(volume_name)
        volume.remove(force=force)
        return {"name": volume_name, "removed": True}
    except NotFound as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="数据卷不存在") from exc
    except (APIError, DockerException) as exc:
        raise _docker_operation_error("删除数据卷", exc) from exc


def remove_volumes(volume_names: list[str], force: bool = False) -> dict[str, Any]:
    seen: set[str] = set()
    targets: list[str] = []
    for raw_name in volume_names:
        volume_name = str(raw_name or "").strip()
        if volume_name and volume_name not in seen:
            seen.add(volume_name)
            targets.append(volume_name)
    if not targets:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="缺少要删除的数据卷")

    removed: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for volume_name in targets:
        try:
            removed.append(remove_volume(volume_name, force=force))
        except HTTPException as exc:
            errors.append({"name": volume_name, "message": str(exc.detail)})

    return {
        "requested_count": len(targets),
        "removed_count": len(removed),
        "failed_count": len(errors),
        "removed": removed,
        "errors": errors,
    }


def list_networks() -> list[dict[str, Any]]:
    client = get_docker_client()
    networks = []
    for network in client.networks.list():
        attrs = _network_detail_attrs(network)
        containers = attrs.get("Containers") or {}
        container_rows = [
            {
                "id": container_id,
                "name": str(payload.get("Name") or "") if isinstance(payload, dict) else "",
                "ipv4_address": str(payload.get("IPv4Address") or "") if isinstance(payload, dict) else "",
            }
            for container_id, payload in containers.items()
        ]
        networks.append(
            {
                "id": network.id,
                "short_id": network.short_id,
                "name": network.name,
                "driver": attrs.get("Driver"),
                "scope": attrs.get("Scope"),
                "containers": len(containers),
                "container_rows": container_rows,
                "internal": attrs.get("Internal", False),
                "attachable": attrs.get("Attachable", False),
                "labels": attrs.get("Labels") or {},
                "removable": network.name not in {"bridge", "host", "none"} and len(containers) == 0,
            }
        )
    return networks


def _network_detail_attrs(network: Any) -> dict[str, Any]:
    try:
        network.reload()
    except (APIError, DockerException, AttributeError):
        pass
    return _safe_attrs(network)


def network_detail(network_id: str) -> dict[str, Any]:
    for network in list_networks():
        if network["id"] == network_id or network["short_id"] == network_id or network["name"] == network_id:
            return network
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="网络不存在")


def remove_network(network_id: str) -> dict[str, Any]:
    client = get_docker_client()
    try:
        network = client.networks.get(network_id)
    except NotFound as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="网络不存在") from exc
    attrs = _network_detail_attrs(network)
    containers = attrs.get("Containers") or {}
    if network.name in {"bridge", "host", "none"}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Docker 默认网络不能删除")
    if containers:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="网络仍有容器连接")
    try:
        name = network.name
        network.remove()
        return {"id": network_id, "name": name, "removed": True}
    except (APIError, DockerException) as exc:
        raise _docker_operation_error("删除网络", exc) from exc


def remove_networks(network_ids: list[str]) -> dict[str, Any]:
    seen: set[str] = set()
    targets: list[str] = []
    for raw_id in network_ids:
        network_id = str(raw_id or "").strip()
        if network_id and network_id not in seen:
            seen.add(network_id)
            targets.append(network_id)
    if not targets:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="缺少要删除的网络")

    removed: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for network_id in targets:
        try:
            removed.append(remove_network(network_id))
        except HTTPException as exc:
            errors.append({"id": network_id, "message": str(exc.detail)})

    return {
        "requested_count": len(targets),
        "removed_count": len(removed),
        "failed_count": len(errors),
        "removed": removed,
        "errors": errors,
    }


def _stackpilot_docker_project(item: dict[str, Any]) -> bool:
    labels = item.get("labels") or {}
    project = str(item.get("compose_project") or "")
    return bool(
        project.startswith("stackpilot-app-")
        and labels.get("stackpilot.managed") == "true"
        and labels.get("stackpilot.app_key")
        and labels.get("stackpilot.runtime", "docker") == "docker"
        and not labels.get("com.docker.compose.project.config_files")
    )


def is_stackpilot_docker_project(project_name: str) -> bool:
    return any(
        item.get("compose_project") == project_name and _stackpilot_docker_project(item)
        for item in list_containers(all_containers=True)
    )


def list_compose_projects(excluded_projects: set[str] | None = None) -> list[dict[str, Any]]:
    projects: dict[str, dict[str, Any]] = defaultdict(lambda: {"name": "", "services": set(), "containers": []})
    containers = list_containers(all_containers=True)
    excluded = set(excluded_projects or ())
    excluded.update(str(item["compose_project"]) for item in containers if _stackpilot_docker_project(item))
    for item in containers:
        project = item.get("compose_project")
        if not project or project in excluded:
            continue
        projects[project]["name"] = project
        if item.get("compose_service"):
            projects[project]["services"].add(item["compose_service"])
        projects[project]["containers"].append(item)

    if docker_target.remote_target() is not None:
        result = []
        for project in projects.values():
            records: list[dict[str, Any]] = []
            seen: set[str] = set()
            for container in project["containers"]:
                labels = container.get("labels") or {}
                working_dir = str(labels.get("com.docker.compose.project.working_dir") or "")
                for path in str(labels.get("com.docker.compose.project.config_files") or "").split(","):
                    path = path.strip()
                    if not path:
                        continue
                    path = os.path.normpath(path if path.startswith("/") else os.path.join(working_dir, path))
                    if not path.startswith("/") or path in seen:
                        continue
                    seen.add(path)
                    try:
                        info = remote_docker_files.file_info(path, check_editable=False)
                        readable, size = info["readable"], info["size"]
                    except HTTPException:
                        readable, size = False, 0
                    records.append({
                        "project": project["name"], "name": os.path.basename(path), "host_path": path,
                        "container_path": path, "path": path, "source": "docker_label", "primary": not records,
                        "mounted": False, "exists": readable, "readable": readable, "writable": False,
                        "editable": False, "save_allowed": False, "readonly_reason": "远程配置文件暂不支持在此保存",
                        "status": "readable" if readable else "unavailable",
                        "status_label": "只读" if readable else "不可读取", "size": size, "modified_at": None,
                    })
            result.append({
                "name": project["name"], "services": sorted(project["services"]),
                "container_count": len(project["containers"]),
                "running_count": sum(1 for item in project["containers"] if item["status"] == "running"),
                "config_available": any(item["readable"] for item in records), "config_editable": False,
                "config_file_count": len(records), "config_files": records, "containers": project["containers"],
            })
        return sorted(result, key=lambda item: item["name"])

    for project_name, hint in _known_compose_project_hints().items():
        if project_name in excluded:
            continue
        projects[project_name]["name"] = project_name
        projects[project_name]["services"].update(hint["services"])

    result = []
    for project in projects.values():
        statuses = [container["status"] for container in project["containers"]]
        config_files = _compose_config_files(project["name"], project["containers"])
        project["services"].update(_compose_services_from_config_files(config_files))
        readable_files = [item for item in config_files if item["readable"]]
        editable_files = [item for item in config_files if item["editable"]]
        _remember_compose_project(project["name"], config_files, project["services"])
        result.append(
            {
                "name": project["name"],
                "services": sorted(project["services"]),
                "container_count": len(project["containers"]),
                "running_count": sum(1 for status_value in statuses if status_value == "running"),
                "config_available": bool(readable_files),
                "config_editable": bool(editable_files),
                "config_file_count": len(config_files),
                "config_files": config_files,
                "containers": project["containers"],
            }
        )
    return sorted(result, key=lambda item: item["name"])


def compose_project_files(project_name: str) -> list[dict[str, Any]]:
    return _compose_config_files(project_name)


def compose_project_config(project_name: str, config_path: str | None = None) -> dict[str, Any]:
    file_record = _resolve_compose_config_file(project_name, config_path)
    if not file_record["readable"] or not file_record.get("container_path"):
        detail = file_record.get("readonly_reason") or "Compose 配置文件不可读取。"
        if file_record.get("host_path"):
            detail = f"{detail} 宿主机路径：{file_record['host_path']}"
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail)
    path = Path(str(file_record["container_path"]))
    content = _read_compose_config_text(path)
    return {
        "project": project_name,
        "path": str(file_record["path"]),
        "host_path": str(file_record["host_path"]),
        "container_path": str(file_record["container_path"]),
        "editable": bool(file_record["editable"]),
        "file": file_record,
        "files": _compose_config_files(project_name),
        "content": content,
        "content_sha256": _compose_config_sha256(content),
    }


def save_compose_project_config(project_name: str, content: str, baseline_sha256: str | None = None, config_path: str | None = None) -> dict[str, Any]:
    file_record = _resolve_compose_config_file(project_name, config_path)
    if not file_record["editable"] or not file_record.get("container_path"):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="该 Compose 配置文件当前不能保存")
    path = Path(str(file_record["container_path"]))
    current_bytes = path.read_bytes()
    current_content = current_bytes.decode("utf-8")
    if baseline_sha256 and _compose_config_bytes_sha256(current_bytes) != baseline_sha256:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Compose 配置已发生变化，请重新加载配置后再保存。",
        )
    backup_dir = Path(settings.backup_dir) / "compose"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = utcnow().strftime("%Y%m%d-%H%M%S")
    backup_path = backup_dir / f"{project_name}-{_compose_file_backup_name(file_record)}-{stamp}.yml"
    content_bytes = content.encode("utf-8")
    backup_path.write_bytes(current_bytes)
    try:
        path.write_bytes(content_bytes)
    except OSError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Compose 配置写入失败，请确认宿主机路径挂载为可写。") from exc
    return {
        "project": project_name,
        "path": str(file_record["path"]),
        "host_path": str(file_record["host_path"]),
        "container_path": str(path),
        "backup_path": str(backup_path),
        "content": content,
        "baseline_sha256": baseline_sha256,
        "content_sha256": _compose_config_bytes_sha256(content_bytes),
    }


def compose_config_change_plan(project_name: str, content: str, config_path: str | None = None) -> dict[str, Any]:
    config = compose_project_config(project_name, config_path)
    if not config["editable"]:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="该 Compose 配置文件当前不能保存")
    original = str(config["content"])
    diff_summary = compose_config_diff_summary(original, content)
    if not diff_summary["changed"]:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="配置未变更，无需保存")
    validation = validate_compose_config_content(content)
    if validation["status"] != "passed":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Compose 配置校验未通过：{validation['summary']}")
    return {
        "project": project_name,
        "path": str(config["path"]),
        "host_path": str(config["host_path"]),
        "container_path": str(config["container_path"]),
        "baseline_sha256": _compose_config_sha256(original),
        "content_sha256": _compose_config_sha256(content),
        "diff_summary": diff_summary,
        "validation": validation,
        "backup_notice": "审批通过后会先创建原配置备份，再写入新配置。",
    }


def compose_config_diff_summary(original: str, content: str) -> dict[str, Any]:
    normalized_original = _normalize_compose_for_noop_diff(original)
    normalized_content = _normalize_compose_for_noop_diff(content)
    changed = normalized_original != normalized_content
    if not changed:
        return {
            "changed": False,
            "raw_changed": original != content,
            "normalized_only": original != content,
            "added_lines": 0,
            "removed_lines": 0,
            "hunk_count": 0,
            "summary": "配置未变更",
            "hunks": [],
        }
    original_lines = _normalize_newlines(original).splitlines()
    new_lines = _normalize_newlines(content).splitlines()
    matcher = SequenceMatcher(None, original_lines, new_lines, autojunk=False)
    added = 0
    removed = 0
    hunks: list[dict[str, Any]] = []
    for tag, old_start, old_end, new_start, new_end in matcher.get_opcodes():
        if tag == "equal":
            continue
        old_count = old_end - old_start
        new_count = new_end - new_start
        removed += old_count
        added += new_count
        hunks.append(
            {
                "type": tag,
                "old_start": old_start + 1,
                "old_lines": old_count,
                "new_start": new_start + 1,
                "new_lines": new_count,
            }
        )
    summary = f"新增 {added} 行，删除 {removed} 行，变更区块 {len(hunks)} 个"
    return {
        "changed": changed,
        "raw_changed": original != content,
        "normalized_only": False,
        "added_lines": added,
        "removed_lines": removed,
        "hunk_count": len(hunks),
        "summary": summary,
        "hunks": hunks[:8],
    }


def validate_compose_config_content(content: str) -> dict[str, Any]:
    issues: list[str] = []
    warnings: list[str] = []
    text = content.rstrip()
    lines = content.splitlines()
    if not text.strip():
        issues.append("配置内容不能为空")
    if any(_leading_whitespace(line).find("\t") >= 0 for line in lines):
        issues.append("缩进不能使用 Tab")

    services = _compose_service_names(lines)
    if not any(re.match(r"^\s*services\s*:\s*(?:#.*)?$", line) for line in lines):
        issues.append("缺少 services 配置段")
    elif not services:
        issues.append("services 配置段下未识别到服务")

    if any(line.rstrip() != line for line in lines):
        warnings.append("存在行尾空格")

    summary = "基础结构检查通过" if not issues else "；".join(issues)
    return {
        "status": "passed" if not issues else "failed",
        "summary": summary,
        "issues": issues,
        "warnings": warnings,
        "services": services,
        "service_count": len(services),
    }


def compose_project_update_plan(project_name: str) -> dict[str, Any]:
    config_files = _compose_config_files(project_name)
    readable_file = next((item for item in config_files if item["readable"]), None)
    if readable_file is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到 Compose 配置")
    client = get_docker_client()
    containers = client.containers.list(all=True, filters={"label": f"com.docker.compose.project={project_name}"})
    if not containers:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Compose 项目不存在")
    services = []
    for container in containers:
        attrs = _safe_attrs(container)
        services.append(
            {
                "container": container.name,
                "service": _labels(attrs).get("com.docker.compose.service"),
                "image": attrs.get("Config", {}).get("Image"),
                "status": container.status,
            }
        )
    return {
        "project": project_name,
        "editable": bool(readable_file["editable"]),
        "executable": True,
        "config_path": str(readable_file["path"]),
        "config_files": config_files,
        "backup_required": True,
        "steps": ["读取 Compose 配置", "识别项目服务", "保存配置变更", "发布项目服务"],
        "risk_notice": "发布会启动或更新项目服务，请确认备份、服务影响和回滚窗口后执行。",
        "services": services,
    }


def compose_project_update(project_name: str, config_path: str | None = None) -> dict[str, Any]:
    result = compose_project_action(project_name, "up", config_path)
    return {
        **result,
        "published": True,
    }


def compose_project_impact(project_name: str) -> dict[str, Any]:
    project_name = project_name.strip()
    if not project_name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="缺少 Compose 项目名称")
    containers = _compose_project_container_summaries(project_name)
    if not containers:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Compose 项目不存在")
    services = sorted({str(item.get("compose_service")) for item in containers if item.get("compose_service")})
    config_files = _compose_config_files(project_name, containers)
    config_file = _primary_compose_file(config_files)
    return {
        "project": project_name,
        "services": services,
        "service_count": len(services),
        "container_count": len(containers),
        "running_count": sum(1 for item in containers if item.get("status") == "running"),
        "config_path": _compose_file_display_path(config_file),
        "config_files": config_files,
        "containers": [
            {
                "id": item.get("id"),
                "short_id": item.get("short_id"),
                "name": item.get("name"),
                "status": item.get("status"),
                "service": item.get("compose_service"),
            }
            for item in containers
        ],
    }


def recreate_container_with_image(container: Any, image: str | None = None, *, pull: bool = True) -> Any:
    attrs = _safe_attrs(container)
    config = attrs.get("Config", {})
    host_config = attrs.get("HostConfig", {})
    image_ref = image or config.get("Image")
    if not image_ref:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="容器缺少镜像信息")

    client = get_docker_client()
    if pull:
        try:
            client.images.pull(image_ref)
        except (APIError, DockerException) as exc:
            raise _docker_operation_error("重建前拉取镜像", exc) from exc

    old_name = container.name
    temp_name = f"{old_name}-previous-{utcnow().strftime('%Y%m%d%H%M%S')}"
    was_running = container.status == "running"
    run_kwargs: dict[str, Any] = {
        "detach": True,
        "name": old_name,
        "labels": _labels(attrs),
    }
    if config.get("Env"):
        run_kwargs["environment"] = config["Env"]
    ports = _published_ports(attrs)
    volumes = _volume_bindings(attrs)
    restart_policy = host_config.get("RestartPolicy") or {}
    if ports:
        run_kwargs["ports"] = ports
    if volumes:
        run_kwargs["volumes"] = volumes
    if restart_policy.get("Name"):
        run_kwargs["restart_policy"] = restart_policy
    network_names = list((attrs.get("NetworkSettings", {}).get("Networks") or {}).keys())
    network_mode = str(host_config.get("NetworkMode") or "")
    if network_mode in {"host", "none"}:
        run_kwargs["network_mode"] = network_mode
    elif network_names:
        run_kwargs["network"] = network_names[0]

    new_container = None
    try:
        container.rename(temp_name)
        if was_running:
            container.stop(timeout=15)
        new_container = client.containers.run(image_ref, **run_kwargs)
        for network_name in network_names[1:]:
            client.networks.get(network_name).connect(new_container)
        container.remove(force=True)
        new_container.reload()
        return new_container
    except (APIError, DockerException) as exc:
        try:
            if new_container is not None:
                new_container.remove(force=True)
            if was_running:
                container.start()
            container.rename(old_name)
        except (APIError, DockerException):
            pass
        raise _docker_operation_error("重建容器", exc) from exc


def _published_ports(attrs: dict[str, Any]) -> dict[str, Any]:
    ports = {}
    for container_port, bindings in (attrs.get("HostConfig", {}).get("PortBindings") or {}).items():
        values = []
        for binding in bindings or []:
            host_port = binding.get("HostPort")
            host_ip = binding.get("HostIp") or ""
            if not host_port:
                values.append(None)
            elif host_ip:
                values.append((host_ip, int(host_port)))
            else:
                values.append(int(host_port))
        if len(values) == 1:
            ports[container_port] = values[0]
        elif values:
            ports[container_port] = values
    return ports


def _volume_bindings(attrs: dict[str, Any]) -> dict[str, dict[str, str]]:
    volumes = {}
    for mount in attrs.get("Mounts", []):
        destination = mount.get("Destination")
        mode = mount.get("Mode") or "rw"
        if mount.get("Type") == "volume" and mount.get("Name") and destination:
            volumes[str(mount["Name"])] = {"bind": str(destination), "mode": str(mode)}
        elif mount.get("Type") == "bind" and mount.get("Source") and destination:
            volumes[str(mount["Source"])] = {"bind": str(destination), "mode": str(mode)}
    return volumes


def compose_project_execution_plan(project_name: str, action: str, config_path: str | None = None) -> dict[str, Any]:
    project_name = project_name.strip()
    action = _normalize_compose_project_action(action)
    if not project_name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="缺少 Compose 项目名称")
    file_record = _resolve_compose_config_file(project_name, config_path)
    compose_path = _compose_cli_config_path(file_record)
    command = _compose_project_command(project_name, action, compose_path)
    compose_version = _check_compose_execution_available(compose_path)
    return {
        "project": project_name,
        "action": action,
        "action_label": _compose_project_action_label(action),
        "command": _compose_command_display(command),
        "command_args": command,
        "working_dir": str(compose_path.parent),
        "config_path": str(compose_path),
        "config_host_path": str(file_record.get("host_path") or ""),
        "compose_version": compose_version,
    }


def compose_project_action(project_name: str, action: str, config_path: str | None = None) -> dict[str, Any]:
    plan = compose_project_execution_plan(project_name, action, config_path)
    action = str(plan["action"])
    try:
        result = subprocess.run(
            plan["command_args"],
            check=False,
            capture_output=True,
            text=True,
            timeout=max(60, settings.docker_timeout * 4),
            cwd=str(plan["working_dir"]),
        )
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Compose 执行环境不可用：StackPilot 运行容器未挂载宿主 Docker CLI。请检查 docker-compose.yml 挂载配置后重试。",
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"{_compose_project_action_label(action)} 超时") from exc
    if result.returncode != 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": f"{_compose_project_action_label(action)} 失败：Docker Compose 未完成操作。",
                "exit_code": result.returncode,
                "output": _compose_command_output(result),
            },
        )
    return {
        "project": plan["project"],
        "action": action,
        "exit_code": result.returncode,
        "output": _compose_command_output(result),
        "command": plan["command"],
        "working_dir": plan["working_dir"],
        "config_path": plan["config_path"],
    }


def compose_project_storage(project_name: str) -> dict[str, Any]:
    preview = compose_storage_service.compose_storage_preview(get_docker_client(), project_name, settings.host_root_dir)
    for item in preview["binds"]:
        item.pop("_resolved", None)
    return preview


def remove_compose_project(
    project_name: str,
    delete_manifest: bool = False,
    volumes: list[dict[str, str]] | None = None,
    binds: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    project_name = _normalize_compose_project_name(project_name)
    if not project_name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="缺少 Compose 项目名称")
    config_files = _compose_config_files_without_not_found(project_name)
    storage_client = None
    selected_storage = {"volumes": [], "binds": []}
    if volumes or binds:
        storage_client = get_docker_client()
        preview = compose_storage_service.compose_storage_preview(storage_client, project_name, settings.host_root_dir)
        selected_storage = compose_storage_service.validate_storage_selection(preview, volumes or [], binds or [])
        if not delete_manifest:
            compose_storage_service.validate_preserved_manifests(
                selected_storage["binds"], config_files, settings.host_root_dir
            )
    primary_file = _primary_compose_file(config_files)
    command: list[str] = []
    output = ""
    container_removed_count = 0
    network_removed_count = 0
    used_compose_cli = False
    if primary_file and primary_file.get("readable") and primary_file.get("container_path"):
        compose_path = _compose_cli_config_path(primary_file)
        _check_compose_execution_available(compose_path)
        command = _compose_project_delete_command(project_name, compose_path)
        try:
            result = subprocess.run(
                command,
                check=False,
                capture_output=True,
                text=True,
                timeout=max(60, settings.docker_timeout * 4),
                cwd=str(compose_path.parent),
            )
        except FileNotFoundError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Compose 执行环境不可用：StackPilot 当前运行环境找不到宿主 Docker CLI。",
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="删除 Compose 项目超时") from exc
        if result.returncode != 0:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "message": "删除 Compose 项目失败：Docker Compose 未完成操作。",
                    "exit_code": result.returncode,
                    "output": _compose_command_output(result),
                },
            )
        output = _compose_command_output(result)
        used_compose_cli = True
    else:
        fallback = _remove_compose_project_labeled_resources(project_name)
        container_removed_count = fallback["container_removed_count"]
        network_removed_count = fallback["network_removed_count"]
    manifest_result = _delete_compose_manifest_files(config_files) if delete_manifest else {"deleted": [], "errors": []}
    storage_result = (
        compose_storage_service.delete_selected_storage(
            storage_client, settings.host_root_dir, selected_storage, manifest_result["deleted"]
        )
        if storage_client is not None
        else {"volumes_deleted": [], "binds_deleted": [], "errors": []}
    )
    _forget_compose_project(project_name, hide=not delete_manifest, config_files=config_files)
    return {
        "project": project_name,
        "removed": True,
        "delete_manifest": delete_manifest,
        "manifest_deleted": bool(manifest_result["deleted"]),
        "manifest_paths": manifest_result["deleted"],
        "manifest_errors": manifest_result["errors"],
        "container_removed_count": container_removed_count,
        "network_removed_count": network_removed_count,
        "used_compose_cli": used_compose_cli,
        "command": _compose_command_display(command) if command else "",
        "output": output,
        "data_removed": bool(storage_result["volumes_deleted"] or storage_result["binds_deleted"]),
        **storage_result,
    }


def hide_compose_project_from_catalog(project_name: str) -> None:
    project_name = _normalize_compose_project_name(project_name)
    if not project_name:
        return
    config_files = _compose_config_files_without_not_found(project_name)
    _forget_compose_project(project_name, hide=True, config_files=config_files)


def _normalize_compose_project_action(action: str) -> str:
    normalized = action.strip().lower()
    aliases = {"start": "up", "stop": "down"}
    normalized = aliases.get(normalized, normalized)
    if normalized not in {"up", "down", "restart"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不支持的 Compose 操作")
    return normalized


def _compose_project_action_label(action: str) -> str:
    return {
        "up": "Compose Up",
        "down": "Compose Down",
        "restart": "重启 Compose 项目",
    }[action]


def _compose_project_command(project_name: str, action: str, compose_path: Path) -> list[str]:
    command = ["docker", "compose", "-p", _compose_cli_project_name(project_name), "-f", str(compose_path)]
    if action == "up":
        return [*command, "up", "-d"]
    return [*command, action]


def _compose_project_delete_command(project_name: str, compose_path: Path) -> list[str]:
    return ["docker", "compose", "-p", _compose_cli_project_name(project_name), "-f", str(compose_path), "down", "--remove-orphans"]


def _compose_cli_project_name(project_name: str) -> str:
    normalized = re.sub(r"[^a-z0-9_-]+", "-", project_name.strip().lower()).strip("-_")
    if not normalized or not re.match(r"^[a-z0-9][a-z0-9_-]*$", normalized):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Compose 项目名称不能用于 Docker Compose CLI")
    return normalized


def _compose_cli_config_path(file_record: dict[str, Any]) -> Path:
    if not file_record.get("readable") or not file_record.get("container_path"):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Compose 配置文件不可读取，无法执行项目操作")
    path = Path(str(file_record["container_path"]))
    if not path.exists() or not path.is_file():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Compose 配置文件不存在，无法执行项目操作")
    if not os.access(path, os.R_OK):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Compose 配置文件不可读取，无法执行项目操作")
    return path


def _check_compose_execution_available(compose_path: Path) -> str:
    if not compose_path.exists() or not compose_path.is_file() or not os.access(compose_path, os.R_OK):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Compose 配置文件不可读取，无法执行项目操作")
    if shutil.which("docker") is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Compose 执行环境不可用：StackPilot 运行容器未挂载宿主 Docker CLI。请检查 docker-compose.yml 挂载配置后重试。",
        )
    try:
        result = subprocess.run(
            ["docker", "compose", "version"],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Compose 执行环境不可用：StackPilot 运行容器未挂载宿主 Docker CLI。请检查 docker-compose.yml 挂载配置后重试。",
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Compose 执行环境不可用：Docker Compose 版本检查超时。请确认运行环境后重试。",
        ) from exc
    if result.returncode != 0:
        output = _compose_command_output(result)
        suffix = f" 输出：{output}" if output else ""
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Compose 执行环境不可用：Docker Compose 插件无法运行。请检查宿主 Compose plugin 只读挂载后重试。{suffix}",
        )
    return _compose_command_output(result) or "docker compose version 可用"


def _compose_command_output(result: subprocess.CompletedProcess[str]) -> str:
    output = "\n".join(part.strip() for part in (result.stdout, result.stderr) if part and part.strip())
    return output[-6000:] if len(output) > 6000 else output


def _compose_command_display(command: list[str]) -> str:
    return " ".join(command)


def exec_in_container(container_id: str, command: str, workdir: str = "", user: str = "") -> dict[str, Any]:
    if not command.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="命令不能为空")
    container = get_container(container_id)
    container.reload()
    if container.status != "running":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="容器当前不是运行状态，不能执行命令")
    try:
        result = container.exec_run(
            ["/bin/sh", "-lc", command],
            workdir=workdir.strip() or None,
            user=user.strip() or None,
            stdout=True,
            stderr=True,
            demux=False,
        )
        output = result.output.decode("utf-8", errors="replace") if isinstance(result.output, bytes) else str(result.output)
        return {
            "container_id": container.id,
            "container_name": container.name,
            "exit_code": int(result.exit_code),
            "output": output,
        }
    except (APIError, DockerException) as exc:
        raise _docker_operation_error("执行容器命令", exc) from exc


def open_container_exec_session(
    container_id: str,
    *,
    cols: int = 120,
    rows: int = 30,
    workdir: str = "",
    user: str = "",
) -> DockerExecSession:
    client = get_docker_client()
    try:
        container = client.containers.get(container_id)
    except NotFound as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="容器不存在") from exc
    container.reload()
    if container.status != "running":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="容器当前不是运行状态，不能打开终端")
    try:
        shell_command = _container_shell_command(client, container.id)
        exec_payload = client.api.exec_create(
            container.id,
            shell_command,
            stdin=True,
            stdout=True,
            stderr=True,
            tty=True,
            workdir=workdir.strip() or None,
            user=user.strip() or None,
        )
        exec_id = str(exec_payload.get("Id") if isinstance(exec_payload, dict) else exec_payload)
        raw_exec_socket = client.api.exec_start(exec_id, tty=True, socket=True)
        exec_socket = _unwrap_exec_socket(raw_exec_socket)
        timeout_setter = getattr(exec_socket, "settimeout", None)
        if timeout_setter is not None:
            timeout_setter(0.2)
        session = DockerExecSession(
            client=client,
            exec_id=exec_id,
            socket=exec_socket,
            container_id=container.id,
            container_name=container.name,
            shell=shell_command[0],
            raw_socket=raw_exec_socket,
        )
        session.resize(cols, rows)
        return session
    except (APIError, DockerException, OSError) as exc:
        raise _docker_operation_error("执行容器命令", exc) from exc


def _container_shell_command(client: docker.DockerClient, container_id: str) -> list[str]:
    for shell in ("zsh", "bash", "sh"):
        if _container_shell_available(client, container_id, shell):
            return [shell]
    return ["sh"]


def _container_shell_available(client: docker.DockerClient, container_id: str, shell: str) -> bool:
    try:
        exec_payload = client.api.exec_create(container_id, [shell, "-lc", "exit 0"], stdout=False, stderr=False)
        exec_id = str(exec_payload.get("Id") if isinstance(exec_payload, dict) else exec_payload)
        client.api.exec_start(exec_id, tty=False, stream=False)
        inspect_payload = client.api.exec_inspect(exec_id)
        return inspect_payload.get("ExitCode") == 0
    except (APIError, DockerException, OSError, TypeError, ValueError):
        return False


def docker_summary() -> dict[str, Any]:
    client = get_docker_client()
    info = client.info()
    return {
        "server_version": info.get("ServerVersion"),
        "operating_system": info.get("OperatingSystem"),
        "architecture": info.get("Architecture"),
        "containers": int(info.get("Containers") or 0),
        "containers_running": int(info.get("ContainersRunning") or 0),
        "images": int(info.get("Images") or 0),
        "volumes": len(client.volumes.list()),
        "networks": len(client.networks.list()),
    }


def port_is_allocated(host_port: int) -> bool:
    for container in list_containers(all_containers=True):
        for port in container.get("ports", []):
            if port.get("host_port") == host_port:
                return True
    return False


def next_available_port(start_port: int) -> int:
    allocated_ports = {
        int(port["host_port"])
        for container in list_containers(all_containers=True)
        for port in container.get("ports", [])
        if port.get("host_port") is not None
    }
    port = max(1024, min(start_port, 65535))
    while port <= 65535:
        if port not in allocated_ports:
            return port
        port += 1
    raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="没有可用端口")


def _known_compose_project_hints() -> dict[str, dict[str, Any]]:
    hints: dict[str, dict[str, Any]] = defaultdict(lambda: {"services": set()})
    registry = _load_compose_project_registry()
    for raw_name, record in registry.get("projects", {}).items():
        project_name = _normalize_compose_project_name(str(record.get("name") or raw_name))
        if not project_name or record.get("deleted"):
            continue
        hints[project_name]["services"].update(str(item) for item in record.get("services", []) if str(item).strip())
    for project_name in _scan_compose_config_candidates().keys():
        hints[project_name]["services"].update([])
    return hints


def _compose_config_path(project_name: str) -> Path | None:
    readable_file = next((item for item in _compose_config_files(project_name) if item["readable"]), None)
    if not readable_file or not readable_file.get("container_path"):
        return None
    return Path(str(readable_file["container_path"]))


def _compose_config_files(project_name: str, container_summaries: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    project_name = _normalize_compose_project_name(project_name)
    candidates: list[dict[str, str]] = []
    seen: set[str] = set()

    def add_candidate(host_path: str, source: str) -> None:
        normalized = _normalize_compose_host_path(host_path)
        if not normalized or normalized in seen:
            return
        seen.add(normalized)
        candidates.append({"host_path": normalized, "source": source})

    for candidate in _scan_compose_config_candidates(project_name).get(project_name, []):
        add_candidate(candidate["host_path"], candidate["source"])

    if container_summaries is not None:
        containers = container_summaries
    else:
        try:
            containers = _compose_project_container_summaries(project_name)
        except HTTPException:
            if not candidates:
                raise
            containers = []
    for container in containers:
        labels = container.get("labels") or {}
        working_dir = labels.get("com.docker.compose.project.working_dir") or ""
        for raw_path in str(labels.get("com.docker.compose.project.config_files") or "").split(","):
            raw_path = raw_path.strip()
            if not raw_path:
                continue
            if not Path(raw_path).is_absolute() and working_dir:
                raw_path = str(Path(working_dir) / raw_path)
            add_candidate(raw_path, "docker_label")

    for candidate in _compose_registry_candidates(project_name):
        add_candidate(candidate["host_path"], candidate["source"])

    return [_compose_file_record(project_name, candidate["host_path"], candidate["source"], index == 0) for index, candidate in enumerate(candidates)]


def _compose_config_files_without_not_found(project_name: str) -> list[dict[str, Any]]:
    try:
        return _compose_config_files(project_name)
    except HTTPException as exc:
        if exc.status_code == status.HTTP_404_NOT_FOUND:
            return []
        raise


def _scan_compose_config_candidates(project_name: str | None = None) -> dict[str, list[dict[str, str]]]:
    candidates: dict[str, list[dict[str, str]]] = defaultdict(list)
    seen: set[tuple[str, str]] = set()
    deleted_projects = set() if project_name else _deleted_compose_project_names()

    def add(project: str, host_path: str, source: str) -> None:
        normalized_project = _normalize_compose_project_name(project)
        normalized_path = _normalize_compose_host_path(host_path)
        if not normalized_project or not normalized_path or normalized_project in deleted_projects:
            return
        key = (normalized_project, normalized_path)
        if key in seen:
            return
        seen.add(key)
        candidates[normalized_project].append({"host_path": normalized_path, "source": source})

    roots = [(str(settings.managed_apps_dir), "stackpilot"), *[(root, "known_path") for root in _compose_known_roots()]]
    expected_project = _normalize_compose_project_name(project_name or "")
    for root_host_path, source in roots:
        root_path = _compose_existing_host_path(root_host_path)
        if root_path is None or not root_path.exists() or not root_path.is_dir():
            continue
        if expected_project:
            project_dirs = [(expected_project, root_path / expected_project)]
        else:
            try:
                project_dirs = [(item.name, item) for item in root_path.iterdir() if item.is_dir()]
            except OSError:
                continue
        for discovered_project, project_path in project_dirs:
            if not project_path.exists() or not project_path.is_dir():
                continue
            for filename in _COMPOSE_FILE_NAMES:
                file_path = project_path / filename
                if not file_path.exists() or not file_path.is_file():
                    continue
                if source == "stackpilot":
                    add(discovered_project, str(file_path), source)
                else:
                    add(discovered_project, _join_host_path(root_host_path, discovered_project, filename), source)
    return dict(candidates)


def _compose_registry_candidates(project_name: str) -> list[dict[str, str]]:
    registry = _load_compose_project_registry()
    record = registry.get("projects", {}).get(project_name)
    if not isinstance(record, dict):
        return []
    candidates: list[dict[str, str]] = []
    for item in record.get("config_paths", []):
        if isinstance(item, dict):
            host_path = str(item.get("path") or "")
            source = str(item.get("source") or "registry")
        else:
            host_path = str(item)
            source = "registry"
        normalized = _normalize_compose_host_path(host_path)
        if normalized:
            candidates.append({"host_path": normalized, "source": source})
    return candidates


def _remember_compose_project(project_name: str, config_files: list[dict[str, Any]], services: set[str]) -> None:
    normalized_project = _normalize_compose_project_name(project_name)
    if not normalized_project:
        return
    config_paths: list[dict[str, str]] = []
    seen_paths: set[str] = set()
    for item in config_files:
        host_path = _normalize_compose_host_path(str(item.get("host_path") or ""))
        if not host_path or host_path in seen_paths:
            continue
        seen_paths.add(host_path)
        config_paths.append({"path": host_path, "source": str(item.get("source") or "unknown")})
    service_names = sorted({str(item) for item in services if str(item).strip()})
    if not config_paths and not service_names:
        return
    registry = _load_compose_project_registry()
    projects = registry.setdefault("projects", {})
    existing = projects.get(normalized_project, {}) if isinstance(projects.get(normalized_project), dict) else {}
    existing_paths = existing.get("config_paths", [])
    for item in existing_paths:
        if isinstance(item, dict):
            host_path = _normalize_compose_host_path(str(item.get("path") or ""))
            source = str(item.get("source") or "registry")
        else:
            host_path = _normalize_compose_host_path(str(item))
            source = "registry"
        if host_path and host_path not in seen_paths:
            seen_paths.add(host_path)
            config_paths.append({"path": host_path, "source": source})
    next_record = {
        "name": normalized_project,
        "config_paths": config_paths,
        "services": sorted(set(service_names) | {str(item) for item in existing.get("services", []) if str(item).strip()}),
        "deleted": False,
    }
    comparable_existing = {
        "name": existing.get("name"),
        "config_paths": existing.get("config_paths", []),
        "services": sorted(str(item) for item in existing.get("services", []) if str(item).strip()),
        "deleted": bool(existing.get("deleted")),
    }
    if comparable_existing == next_record:
        return
    next_record["updated_at"] = utcnow().isoformat() + "Z"
    projects[normalized_project] = next_record
    _save_compose_project_registry(registry)


def _forget_compose_project(project_name: str, *, hide: bool, config_files: list[dict[str, Any]]) -> None:
    normalized_project = _normalize_compose_project_name(project_name)
    if not normalized_project:
        return
    registry = _load_compose_project_registry()
    projects = registry.setdefault("projects", {})
    if not hide:
        projects.pop(normalized_project, None)
        _save_compose_project_registry(registry)
        return
    existing = projects.get(normalized_project, {}) if isinstance(projects.get(normalized_project), dict) else {}
    config_paths: list[dict[str, str]] = []
    seen_paths: set[str] = set()
    for item in [*config_files, *existing.get("config_paths", [])]:
        if isinstance(item, dict):
            host_path = _normalize_compose_host_path(str(item.get("host_path") or item.get("path") or ""))
            source = str(item.get("source") or "registry")
        else:
            host_path = _normalize_compose_host_path(str(item))
            source = "registry"
        if host_path and host_path not in seen_paths:
            seen_paths.add(host_path)
            config_paths.append({"path": host_path, "source": source})
    projects[normalized_project] = {
        "name": normalized_project,
        "config_paths": config_paths,
        "services": sorted(str(item) for item in existing.get("services", []) if str(item).strip()),
        "deleted": True,
        "updated_at": utcnow().isoformat() + "Z",
    }
    _save_compose_project_registry(registry)


def _deleted_compose_project_names() -> set[str]:
    registry = _load_compose_project_registry()
    return {
        _normalize_compose_project_name(str(record.get("name") or name))
        for name, record in registry.get("projects", {}).items()
        if isinstance(record, dict) and record.get("deleted")
    }


def _compose_services_from_config_files(config_files: list[dict[str, Any]]) -> list[str]:
    for item in config_files:
        if not item.get("readable") or not item.get("container_path"):
            continue
        try:
            content = _read_compose_config_text(Path(str(item["container_path"])))
        except (OSError, UnicodeDecodeError):
            continue
        services = _compose_service_names(content.splitlines())
        if services:
            return services
    return []


def _primary_compose_file(config_files: list[dict[str, Any]]) -> dict[str, Any] | None:
    readable_file = next((item for item in config_files if item.get("readable") and item.get("container_path")), None)
    primary_file = next((item for item in config_files if item.get("primary")), None)
    return readable_file or primary_file or (config_files[0] if config_files else None)


def _compose_file_display_path(file_record: dict[str, Any] | None) -> str:
    if not file_record:
        return ""
    return str(file_record.get("container_path") or file_record.get("path") or file_record.get("host_path") or "")


def _compose_project_container_summaries(project_name: str) -> list[dict[str, Any]]:
    return [item for item in list_containers(all_containers=True) if item.get("compose_project") == project_name]


def _compose_project_registry_path() -> Path:
    return Path(settings.data_dir) / "compose-projects.json"


def _load_compose_project_registry() -> dict[str, Any]:
    path = _compose_project_registry_path()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"projects": {}}
    projects = payload.get("projects") if isinstance(payload, dict) else None
    return {"projects": projects if isinstance(projects, dict) else {}}


def _save_compose_project_registry(registry: dict[str, Any]) -> None:
    path = _compose_project_registry_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(path.suffix + ".tmp")
        tmp_path.write_text(json.dumps(registry, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp_path, path)
    except OSError:
        return


def _compose_existing_host_path(host_path: str) -> Path | None:
    direct_path = Path(host_path)
    if direct_path.exists():
        return direct_path
    mapped_path = _map_host_path_to_host_root(host_path)
    if mapped_path is not None and mapped_path.exists():
        return mapped_path
    return mapped_path


def _join_host_path(root_host_path: str, *parts: str) -> str:
    normalized_root = _normalize_compose_host_path(root_host_path)
    if normalized_root.startswith("/"):
        suffix = "/".join(_normalize_compose_host_path(part).strip("/") for part in parts if part)
        return f"{normalized_root.rstrip('/')}/{suffix}" if suffix else normalized_root
    return _normalize_compose_host_path(str(Path(root_host_path).joinpath(*parts)))


def _normalize_compose_project_name(project_name: str) -> str:
    return str(project_name or "").strip()


def _compose_file_record(project_name: str, host_path: str, source: str, primary: bool) -> dict[str, Any]:
    container_path = _compose_container_path_for_host_path(host_path)
    path = container_path or Path(host_path)
    path_exists = False
    exists = False
    readable = False
    writable = False
    size: int | None = None
    modified_at: str | None = None
    if container_path is not None:
        try:
            path_exists = container_path.exists()
            exists = path_exists and container_path.is_file()
            if exists:
                readable = os.access(container_path, os.R_OK)
                writable = os.access(container_path, os.W_OK)
                stat = container_path.stat()
                size = int(stat.st_size)
                modified_at = datetime.fromtimestamp(stat.st_mtime).isoformat()
        except OSError:
            path_exists = False
            exists = False
            readable = False
            writable = False
    path_write_allowed = _is_managed_compose_path(path) or (_is_host_root_compose_path(path) and settings.compose_host_write_enabled)
    editable = readable and writable and path_write_allowed
    readonly_reason = ""
    if readable and not path_write_allowed:
        readonly_reason = "当前路径未开放写入，不能保存。"
    elif readable and not writable:
        readonly_reason = "配置文件只读，不能保存。"
    elif exists:
        readonly_reason = "配置文件存在，但 StackPilot 当前运行用户没有读取权限。"
    elif container_path is not None:
        readonly_reason = "配置文件路径不存在。"
    elif not readable:
        readonly_reason = "配置文件未挂载或不可读取。"
    if editable:
        file_status = "editable"
        status_label = "可保存"
    elif readable:
        file_status = "readable"
        status_label = "只读"
    elif exists:
        file_status = "permission_denied"
        status_label = "无权限"
    elif container_path is not None:
        file_status = "missing"
        status_label = "路径缺失"
    else:
        file_status = "unmounted"
        status_label = "未挂载"
    return {
        "project": project_name,
        "name": Path(host_path).name or "compose.yml",
        "host_path": host_path,
        "container_path": str(container_path) if container_path else "",
        "path": str(path),
        "source": source,
        "primary": primary,
        "mounted": container_path is not None,
        "exists": exists,
        "readable": readable,
        "writable": writable,
        "editable": editable,
        "save_allowed": path_write_allowed,
        "readonly_reason": readonly_reason,
        "status": file_status,
        "status_label": status_label,
        "size": size,
        "modified_at": modified_at,
    }


def _compose_container_path_for_host_path(host_path: str) -> Path | None:
    direct_path = Path(host_path)
    if direct_path.exists() and direct_path.is_file():
        return direct_path
    mapped_path = _map_host_path_to_host_root(host_path)
    if mapped_path is not None and mapped_path.exists() and mapped_path.is_file():
        return mapped_path
    return mapped_path


def _map_host_path_to_host_root(host_path: str) -> Path | None:
    if not settings.host_root_dir:
        return None
    normalized = _normalize_compose_host_path(host_path)
    raw_path = Path(host_path)
    if not raw_path.is_absolute() and not normalized.startswith("/"):
        return None
    relative = normalized.lstrip("/")
    return Path(settings.host_root_dir) / relative


def _resolve_compose_config_file(project_name: str, requested_path: str | None = None) -> dict[str, Any]:
    files = _compose_config_files(project_name)
    if not files:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到 Compose 配置文件")
    if requested_path:
        requested = _normalize_compose_host_path(requested_path)
        for item in files:
            candidates = {
                _normalize_compose_host_path(str(item.get("host_path") or "")),
                _normalize_compose_host_path(str(item.get("container_path") or "")),
                _normalize_compose_host_path(str(item.get("path") or "")),
            }
            if requested in candidates:
                return item
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="该配置文件不属于当前 Compose 项目")
    readable_file = next((item for item in files if item["readable"]), None)
    return readable_file or files[0]


def _normalize_compose_host_path(path: str) -> str:
    value = str(path or "").strip()
    if not value:
        return ""
    return value.replace("\\", "/").rstrip("/")


def _compose_file_backup_name(file_record: dict[str, Any]) -> str:
    name = str(file_record.get("name") or "compose")
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", name).strip("-") or "compose"


def _is_managed_compose_path(path: Path) -> bool:
    try:
        return path.resolve().is_relative_to(Path(settings.managed_apps_dir).resolve())
    except OSError:
        return False


def _is_host_root_compose_path(path: Path) -> bool:
    if not settings.host_root_dir:
        return False
    try:
        return path.resolve().is_relative_to(Path(settings.host_root_dir).resolve())
    except OSError:
        return False


def _compose_config_sha256(content: str) -> str:
    return _compose_config_bytes_sha256(content.encode("utf-8"))


def _compose_config_bytes_sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _read_compose_config_text(path: Path) -> str:
    return path.read_bytes().decode("utf-8")


def _normalize_newlines(content: str) -> str:
    return content.replace("\r\n", "\n").replace("\r", "\n")


def _normalize_compose_for_noop_diff(content: str) -> str:
    lines = [line.rstrip(" \t") for line in _normalize_newlines(content).split("\n")]
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines)


def _leading_whitespace(line: str) -> str:
    return line[: len(line) - len(line.lstrip(" \t"))]


def _compose_service_names(lines: list[str]) -> list[str]:
    services_indent: int | None = None
    service_indent: int | None = None
    services: list[str] = []
    in_services = False
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if re.match(r"^\s*services\s*:\s*(?:#.*)?$", line):
            services_indent = indent
            service_indent = None
            in_services = True
            continue
        if not in_services or services_indent is None:
            continue
        if indent <= services_indent:
            break
        if stripped.startswith("-"):
            continue
        match = re.match(r"^([A-Za-z0-9_.-]+)\s*:\s*(?:#.*)?$", stripped)
        if not match:
            continue
        if service_indent is None:
            service_indent = indent
        if indent == service_indent:
            services.append(match.group(1))
    return services


def _volume_sizes() -> dict[str, int]:
    if docker_target.remote_target() is not None:
        return {}
    root = Path(settings.host_docker_volumes_dir) if settings.host_docker_volumes_dir else None
    if root is None or not root.exists():
        return {}
    sizes: dict[str, int] = {}
    for volume_dir in root.iterdir():
        data_dir = volume_dir / "_data"
        if not data_dir.exists() or not data_dir.is_dir():
            continue
        total = 0
        for item in data_dir.rglob("*"):
            if item.is_file():
                try:
                    total += item.stat().st_size
                except OSError:
                    continue
        sizes[volume_dir.name] = total
    return sizes
