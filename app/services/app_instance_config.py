"""Inspect and update StackPilot-managed Docker application instances."""

from __future__ import annotations

import copy
import hashlib
import hmac
import json
import re
import secrets
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from docker.errors import DockerException, NotFound
from fastapi import HTTPException

from app.core.config import settings
from app.models import AppInstance
from app.services import app_advanced_config
from app.services.docker_service import get_docker_client
from app.services.host_ports import tcp_port_is_listening

SOCKET = "/var/run/docker.sock"
HOST_MNT = "/mnt"
ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
PUBLIC_ENVIRONMENT = {"GLANCES_OPT", "TZ", "PUID", "PGID", "USER_UID", "USER_GID"}


def public_environment_value(key: str, value: str) -> bool:
    if key == "GLANCES_OPT":
        return value.strip() in {"-w", "--webserver"}
    return key in PUBLIC_ENVIRONMENT


def _managed_container(instance: AppInstance) -> tuple[Any, Any]:
    config = instance.config or {}
    if config.get("runtime", "docker") != "docker" or config.get("management", "managed") != "managed":
        raise HTTPException(status_code=409, detail="此实例不支持从应用市场修改容器配置")
    if not instance.container_name:
        raise HTTPException(status_code=409, detail="应用实例未关联容器")
    client = get_docker_client()
    try:
        container = client.containers.get(instance.container_name)
        container.reload()
    except NotFound as exc:
        raise HTTPException(status_code=404, detail="应用容器不存在") from exc
    labels = (container.attrs.get("Config") or {}).get("Labels") or {}
    if labels.get("stackpilot.managed") != "true" or labels.get("stackpilot.app_key") != instance.app_key:
        raise HTTPException(status_code=409, detail="容器不属于当前 StackPilot 应用实例")
    if labels.get("com.docker.compose.project") != instance.compose_project:
        raise HTTPException(status_code=409, detail="容器与应用实例的资源标识不一致")
    return client, container


def _revision(instance: AppInstance, attrs: dict[str, Any]) -> str:
    payload = {
        "id": attrs.get("Id"),
        "config": attrs.get("Config"),
        "host_config": attrs.get("HostConfig"),
        "mounts": sorted(
            attrs.get("Mounts") or [],
            key=lambda mount: json.dumps(mount, sort_keys=True, separators=(",", ":"), ensure_ascii=False),
        ),
        "networks": attrs.get("NetworkSettings", {}).get("Networks"),
        "state": (attrs.get("State") or {}).get("Status"),
        "instance_name": instance.name,
        "host_port": instance.host_port,
        "bridge_network": (instance.config or {}).get("bridge_network"),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return hmac.new(settings.secret_key.encode(), encoded, hashlib.sha256).hexdigest()


def _environment(attrs: dict[str, Any]) -> dict[str, str]:
    result: dict[str, str] = {}
    for item in (attrs.get("Config") or {}).get("Env") or []:
        key, sep, value = str(item).partition("=")
        if sep:
            result[key] = value
    return result


def _validate_environment(attrs: dict[str, Any], changes: dict[str, Any]) -> None:
    edited = set(changes.get("environment_updates") or {}) | set(changes.get("environment_remove") or [])
    counts: dict[str, int] = {}
    for entry in (attrs.get("Config") or {}).get("Env") or []:
        key, sep, _ = str(entry).partition("=")
        if sep and key in edited:
            counts[key] = counts.get(key, 0) + 1
    duplicate = next((key for key, count in counts.items() if count > 1), None)
    if duplicate:
        raise HTTPException(status_code=409, detail=f"环境变量 {duplicate} 存在多个值，无法安全修改")


def _socket_mount(attrs: dict[str, Any]) -> bool:
    return any(mount.get("Destination") == SOCKET and mount.get("Source") == SOCKET for mount in attrs.get("Mounts") or [])


def _host_mnt_mount(attrs: dict[str, Any]) -> bool:
    return any(mount.get("Destination") == HOST_MNT and mount.get("Source") == HOST_MNT for mount in attrs.get("Mounts") or [])


def _network_mode(attrs: dict[str, Any]) -> str:
    mode = str((attrs.get("HostConfig") or {}).get("NetworkMode") or "")
    if mode == "host":
        return "host"
    if mode == "none" or mode.startswith(("container:", "service:")):
        return mode
    return "bridge"


def _network_endpoints(attrs: dict[str, Any], instance: AppInstance) -> dict[str, Any]:
    endpoints: dict[str, Any] = {}
    for network, endpoint in ((attrs.get("NetworkSettings") or {}).get("Networks") or {}).items():
        if network in {"host", "none"}:
            continue
        if any(endpoint.get(key) for key in ("IPAMConfig", "Links", "DriverOpts", "GwPriority")):
            raise HTTPException(status_code=409, detail=f"网络 {network} 包含无法安全保留的配置，请先在容器管理中检查")
        aliases = [
            alias for alias in endpoint.get("Aliases") or []
            if alias not in {str(attrs.get("Id") or ""), str(attrs.get("Id") or "")[:12], instance.container_name}
        ]
        endpoints[network] = {"Aliases": aliases} if aliases else {}
    return endpoints


def _bridge_network_snapshot(attrs: dict[str, Any], instance: AppInstance) -> dict[str, Any]:
    host = attrs.get("HostConfig") or {}
    bindings = copy.deepcopy(host.get("PortBindings") or {})
    if len(bindings) != 1 or host.get("PublishAllPorts"):
        raise HTTPException(status_code=409, detail="网络切换仅支持一个固定的 TCP 端口映射")
    port, values = next(iter(bindings.items()))
    if not re.fullmatch(r"[1-9][0-9]{0,4}/tcp", str(port)) or not isinstance(values, list) or len(values) != 1:
        raise HTTPException(status_code=409, detail="网络切换仅支持一个固定的 TCP 端口映射")
    if not isinstance(values[0], dict) or str(values[0].get("HostPort") or "") != str(instance.host_port):
        raise HTTPException(status_code=409, detail="无法确认当前访问端口映射")
    service_port = int(str(port).split("/")[0])
    if not 1024 <= service_port <= 65535:
        raise HTTPException(status_code=409, detail="应用监听端口不在可管理范围内")
    endpoints = _network_endpoints(attrs, instance)
    mode = str(host.get("NetworkMode") or "")
    if not endpoints or mode in {"", "default"}:
        raise HTTPException(status_code=409, detail="无法确认当前容器网络，请先检查容器网络配置")
    return {"mode": mode, "bindings": bindings, "endpoints": endpoints}


def _bridge_service_port(snapshot: Any) -> tuple[str, int]:
    if not isinstance(snapshot, dict):
        raise HTTPException(status_code=409, detail="缺少原桥接网络配置，无法从宿主网络切换")
    bindings = snapshot.get("bindings")
    endpoints = snapshot.get("endpoints")
    mode = snapshot.get("mode")
    if not isinstance(bindings, dict) or len(bindings) != 1 or not isinstance(endpoints, dict) or not endpoints or not isinstance(mode, str) or not mode:
        raise HTTPException(status_code=409, detail="原桥接网络配置无效，无法切换")
    port, values = next(iter(bindings.items()))
    if not re.fullmatch(r"[1-9][0-9]{0,4}/tcp", str(port)) or not isinstance(values, list) or len(values) != 1 or not isinstance(values[0], dict):
        raise HTTPException(status_code=409, detail="原桥接端口配置无效，无法切换")
    bridge_port = str(values[0].get("HostPort") or "")
    if not bridge_port.isdigit() or not 1024 <= int(bridge_port) <= 65535:
        raise HTTPException(status_code=409, detail="原桥接端口配置无效，无法切换")
    service_port = int(str(port).split("/")[0])
    if not 1024 <= service_port <= 65535:
        raise HTTPException(status_code=409, detail="应用监听端口不在可管理范围内")
    return str(port), service_port


def configuration(instance: AppInstance) -> dict[str, Any]:
    _, container = _managed_container(instance)
    attrs = container.attrs
    env = _environment(attrs)
    mode = _network_mode(attrs)
    snapshot = (instance.config or {}).get("bridge_network") if mode == "host" else None
    service_port = None
    bridge_port = None
    if mode == "host" and snapshot:
        port, service_port = _bridge_service_port(snapshot)
        bridge_port = int(snapshot["bindings"][port][0]["HostPort"])
    elif mode == "bridge":
        try:
            snapshot = _bridge_network_snapshot(attrs, instance)
            _, service_port = _bridge_service_port(snapshot)
            bridge_port = instance.host_port
        except HTTPException:
            snapshot = None
    return {
        "revision": _revision(instance, attrs),
        "name": instance.name,
        "image": (attrs.get("Config") or {}).get("Image"),
        "host_port": instance.host_port,
        "host_pid": (attrs.get("HostConfig") or {}).get("PidMode") == "host",
        "pid_mode": str((attrs.get("HostConfig") or {}).get("PidMode") or "private"),
        "pid_editable": str((attrs.get("HostConfig") or {}).get("PidMode") or "") in {"", "private", "host"},
        "docker_socket": _socket_mount(attrs),
        "host_mnt": _host_mnt_mount(attrs),
        "network_mode": mode,
        "network_editable": bool(snapshot),
        "service_port": service_port,
        "bridge_port": bridge_port,
        "environment": [
            {"key": key, "value": value if public_environment_value(key, value) else None, "sensitive": not public_environment_value(key, value)}
            for key, value in sorted(env.items())
        ],
        "mounts": [
            {
                "type": mount.get("Type"),
                "source": mount.get("Name") if mount.get("Type") == "volume" else mount.get("Source"),
                "destination": mount.get("Destination"),
                "read_only": not mount.get("RW", False),
                "editable": app_advanced_config.mount_editability(attrs, str(mount.get("Destination") or ""))[0],
                "edit_reason": app_advanced_config.mount_editability(attrs, str(mount.get("Destination") or ""))[1],
            }
            for mount in attrs.get("Mounts") or []
        ],
        "running": container.status == "running",
        "advanced": app_advanced_config.describe(attrs, instance),
    }


def _plan(instance: AppInstance, container: Any, changes: dict[str, Any]) -> dict[str, Any]:
    attrs = container.attrs
    revision = _revision(instance, attrs)
    if not hmac.compare_digest(str(changes["revision"]), revision):
        raise HTTPException(status_code=409, detail="容器配置已发生变化，请重新读取后再提交")

    name = str(changes["name"]).strip()
    if not name:
        raise HTTPException(status_code=400, detail="实例名称不能为空")
    updates = changes.get("environment_updates") or {}
    removals = changes.get("environment_remove") or []
    if len(updates) > 100 or len(removals) > 100:
        raise HTTPException(status_code=400, detail="环境变量数量超过限制")
    if set(updates) & set(removals):
        raise HTTPException(status_code=400, detail="不能同时修改和删除同一个环境变量")
    for key in [*updates, *removals]:
        if not ENV_NAME.fullmatch(key):
            raise HTTPException(status_code=400, detail=f"环境变量名称无效：{key}")
    for value in updates.values():
        if len(value) > 10000 or "\0" in value:
            raise HTTPException(status_code=400, detail="环境变量值无效")
    _validate_environment(attrs, changes)

    env = _environment(attrs)
    changes_list: list[dict[str, Any]] = []
    if name != instance.name:
        changes_list.append({"label": "实例名称", "before": instance.name, "after": name})
    host_port = changes.get("host_port")
    current_mode = _network_mode(attrs)
    target_mode = changes.get("network_mode") or current_mode
    switching_network = target_mode != current_mode
    if switching_network:
        if current_mode not in {"bridge", "host"} or target_mode not in {"bridge", "host"}:
            raise HTTPException(status_code=409, detail="当前网络模式不能通过此页面修改")
        snapshot = _bridge_network_snapshot(attrs, instance) if current_mode == "bridge" else (instance.config or {}).get("bridge_network")
        _, service_port = _bridge_service_port(snapshot)
        if target_mode == "host" and host_port != service_port:
            raise HTTPException(status_code=409, detail=f"宿主网络使用应用实际监听端口 {service_port}")
        if target_mode == "bridge" and host_port is None:
            raise HTTPException(status_code=400, detail="请填写桥接网络访问端口")
        if container.status == "running" and host_port == instance.host_port:
            raise HTTPException(status_code=409, detail="切换后的端口与当前端口相同，请先停止容器，再切换网络")
        networks = "、".join(snapshot["endpoints"])
        changes_list.append({
            "label": "网络模式",
            "before": f"桥接网络（{networks}）" if current_mode == "bridge" else "宿主网络",
            "after": "宿主网络" if target_mode == "host" else f"桥接网络（{networks}）",
        })
    if host_port != instance.host_port:
        if host_port is None or instance.host_port is None:
            raise HTTPException(status_code=409, detail="当前实例没有可编辑的访问端口")
        if current_mode == "host" and not switching_network:
            raise HTTPException(status_code=409, detail="宿主网络访问端口由应用自身的监听端口决定")
        if not switching_network:
            _port_binding(attrs, instance.host_port)
        changes_list.append({"label": "访问端口", "before": instance.host_port, "after": host_port})
    old_pid = (attrs.get("HostConfig") or {}).get("PidMode") == "host"
    if bool(changes["host_pid"]) != old_pid:
        pid_mode = str((attrs.get("HostConfig") or {}).get("PidMode") or "")
        if pid_mode not in {"", "private", "host"}:
            raise HTTPException(status_code=409, detail="当前 PID 模式不能通过此页面修改")
        changes_list.append({
            "label": "PID 命名空间",
            "before": "共享宿主机（--pid=host）" if old_pid else "容器独立",
            "after": "共享宿主机（--pid=host）" if changes["host_pid"] else "容器独立",
        })
    old_socket = _socket_mount(attrs)
    if changes.get("docker_socket") is not None and bool(changes["docker_socket"]) != old_socket:
        _validate_socket_change(attrs)
        changes_list.append({"label": "Docker socket", "before": "开启" if old_socket else "关闭", "after": "开启" if changes["docker_socket"] else "关闭"})
    old_mnt = _host_mnt_mount(attrs)
    new_mnt = changes.get("host_mnt")
    if new_mnt is not None and bool(new_mnt) != old_mnt:
        _validate_bind_change(attrs, HOST_MNT)
        changes_list.append({"label": "宿主 /mnt", "before": "开启" if old_mnt else "关闭", "after": "开启" if new_mnt else "关闭"})
    for key, value in updates.items():
        if env.get(key) != value:
            changes_list.append({"label": f"环境变量 {key}", "before": "已设置" if key in env else "未设置", "after": "已修改"})
    for key in removals:
        if key in env:
            changes_list.append({"label": f"环境变量 {key}", "before": "已设置", "after": "删除"})
    advanced = changes.get("advanced")
    if advanced:
        if (advanced.get("add_ports") or advanced.get("remove_ports")) and (switching_network or host_port != instance.host_port):
            raise HTTPException(status_code=409, detail="请分别修改访问端口或网络模式与其他端口映射")
        changes_list.extend(app_advanced_config.plan(attrs, instance, advanced))
    recreate = any(item["label"] != "实例名称" for item in changes_list)
    if recreate and container.status not in {"running", "exited", "created"}:
        raise HTTPException(status_code=409, detail=f"容器当前状态为 {container.status}，无法安全重建")
    return {"revision": revision, "changes": changes_list, "recreate": recreate, "running": container.status == "running"}


def preview(instance: AppInstance, changes: dict[str, Any]) -> dict[str, Any]:
    client, container = _managed_container(instance)
    plan = _plan(instance, container, changes)
    if plan["recreate"]:
        _recreation_config(container.attrs, changes, instance)
        if changes.get("advanced"):
            app_advanced_config.check_resources(client, container, changes["advanced"])
        if changes.get("host_port") != instance.host_port or (changes.get("network_mode") and changes["network_mode"] != _network_mode(container.attrs)):
            _check_port(client, container, int(changes["host_port"]))
    return plan


def _port_binding(attrs: dict[str, Any], host_port: int) -> tuple[str, int]:
    matches = []
    for container_port, bindings in ((attrs.get("HostConfig") or {}).get("PortBindings") or {}).items():
        for index, binding in enumerate(bindings or []):
            if str(binding.get("HostPort") or "") == str(host_port):
                matches.append((container_port, index))
    if len(matches) != 1:
        raise HTTPException(status_code=409, detail="无法唯一识别实例的端口映射，请到容器管理中检查")
    return matches[0]


def _validate_socket_change(attrs: dict[str, Any]) -> None:
    _validate_bind_change(attrs, SOCKET)


def _validate_bind_change(attrs: dict[str, Any], path: str) -> None:
    for mount in attrs.get("Mounts") or []:
        if mount.get("Destination") == path and (mount.get("Type") != "bind" or mount.get("Source") != path):
            raise HTTPException(status_code=409, detail=f"目标路径 {path} 已被其他挂载占用")
    host = attrs.get("HostConfig") or {}
    for mount in host.get("Mounts") or []:
        if mount.get("Target") == path and (mount.get("Type") != "bind" or mount.get("Source") != path):
            raise HTTPException(status_code=409, detail=f"目标路径 {path} 已被其他挂载占用")


def _recreation_config(attrs: dict[str, Any], changes: dict[str, Any], instance: AppInstance) -> dict[str, Any]:
    config = copy.deepcopy(attrs.get("Config") or {})
    host = copy.deepcopy(attrs.get("HostConfig") or {})
    for container_port, bindings in (host.get("PortBindings") or {}).items():
        if any(str(binding.get("HostPort") or "") in {"", "0"} for binding in bindings or []):
            raise HTTPException(status_code=409, detail=f"端口 {container_port} 使用自动分配，无法保证重建后端口不变")
    _validate_environment(attrs, changes)
    updates = dict(changes.get("environment_updates") or {})
    removals = set(changes.get("environment_remove") or [])
    environment = []
    for entry in config.get("Env") or []:
        key, sep, _ = str(entry).partition("=")
        if sep and key in removals:
            continue
        if sep and key in updates:
            environment.append(f"{key}={updates.pop(key)}")
        else:
            environment.append(entry)
    environment.extend(f"{key}={value}" for key, value in updates.items())
    config["Env"] = environment
    if bool(changes["host_pid"]) != (host.get("PidMode") == "host"):
        host["PidMode"] = "host" if changes["host_pid"] else ""
    current_mode = _network_mode(attrs)
    target_mode = changes.get("network_mode") or current_mode
    if changes.get("host_port") != instance.host_port and current_mode == target_mode:
        container_port, index = _port_binding(attrs, int(instance.host_port))
        host["PortBindings"][container_port][index]["HostPort"] = str(changes["host_port"])

    binds = list(host.get("Binds") or [])
    host_mounts = list(host.get("Mounts") or [])
    if changes.get("docker_socket") is not None and bool(changes["docker_socket"]) != _socket_mount(attrs):
        _validate_socket_change(attrs)
        binds = [item for item in binds if not (len(str(item).split(":")) >= 2 and str(item).split(":")[1] == SOCKET)]
        host_mounts = [item for item in host_mounts if item.get("Target") != SOCKET]
        if changes["docker_socket"]:
            binds.append(f"{SOCKET}:{SOCKET}:ro")
    if changes.get("host_mnt") is not None and bool(changes["host_mnt"]) != _host_mnt_mount(attrs):
        _validate_bind_change(attrs, HOST_MNT)
        binds = [item for item in binds if not (len(str(item).split(":")) >= 2 and str(item).split(":")[1] == HOST_MNT)]
        host_mounts = [item for item in host_mounts if item.get("Target") != HOST_MNT]
        if changes["host_mnt"]:
            binds.append(f"{HOST_MNT}:{HOST_MNT}:ro")

    host["Binds"] = binds or None
    host["Mounts"] = host_mounts or None
    removed = set()
    if changes.get("advanced"):
        removed = app_advanced_config.apply(config, host, attrs, instance, changes["advanced"])
    binds = list(host.get("Binds") or [])
    host_mounts = list(host.get("Mounts") or [])

    # Dockerfile-declared anonymous volumes are not necessarily present in
    # HostConfig.Binds. Reattach their actual volume names during recreation.
    destinations = {str(item).split(":")[1] for item in binds if len(str(item).split(":")) >= 2}
    destinations.update(str(item.get("Target") or "") for item in host_mounts)
    for mount in attrs.get("Mounts") or []:
        destination = str(mount.get("Destination") or "")
        if mount.get("Type") == "volume" and destination and destination not in destinations and destination not in removed:
            volume_name = str(mount.get("Name") or "")
            if not volume_name:
                raise HTTPException(status_code=409, detail=f"无法保留数据卷 {destination}")
            mode = "rw" if mount.get("RW") else "ro"
            binds.append(f"{volume_name}:{destination}:{mode}")
    host["Binds"] = binds or None
    host["Mounts"] = host_mounts or None
    config["HostConfig"] = host

    endpoints = _network_endpoints(attrs, instance)
    if current_mode == "bridge" and target_mode == "host":
        _bridge_network_snapshot(attrs, instance)
        host["NetworkMode"] = "host"
        host["PortBindings"] = None
        endpoints = {}
    elif current_mode == "host" and target_mode == "bridge":
        snapshot = (instance.config or {}).get("bridge_network")
        port, _ = _bridge_service_port(snapshot)
        host["NetworkMode"] = snapshot["mode"]
        host["PortBindings"] = copy.deepcopy(snapshot["bindings"])
        host["PortBindings"][port][0]["HostPort"] = str(changes["host_port"])
        endpoints = copy.deepcopy(snapshot["endpoints"])
    if endpoints:
        config["NetworkingConfig"] = {"EndpointsConfig": endpoints}
    return config


def _check_port(client: Any, container: Any, host_port: int) -> None:
    for other in client.containers.list(all=True):
        if other.id == container.id:
            continue
        for bindings in ((other.attrs.get("HostConfig") or {}).get("PortBindings") or {}).values():
            if any(str(binding.get("HostPort") or "") == str(host_port) for binding in bindings or []):
                raise HTTPException(status_code=409, detail=f"端口 {host_port} 已被其他容器使用")
    if tcp_port_is_listening(host_port):
        raise HTTPException(status_code=409, detail=f"端口 {host_port} 已被宿主机程序监听")


def _replace_container(client: Any, instance: AppInstance, container: Any, config: dict[str, Any], revision: str) -> Any:
    old_name = str(container.name)
    was_running = container.status == "running"
    suffix = secrets.token_hex(5)
    previous_name = f"{old_name}-previous-{suffix}"
    staging_name = f"{old_name}-new-{suffix}"
    staged = None
    try:
        created = client.api.create_container_from_config(config, name=staging_name)
        staged = client.containers.get(created["Id"])
        container.reload()
        if not hmac.compare_digest(_revision(instance, container.attrs), revision):
            staged.remove(force=True)
            raise HTTPException(status_code=409, detail="容器配置或状态已发生变化，请重新读取后再提交")
        if was_running:
            container.stop(timeout=15)
        container.rename(previous_name)
        staged.rename(old_name)
        if was_running:
            staged.start()
        container.remove(force=True)
        staged.reload()
        return staged
    except HTTPException:
        raise
    except DockerException as exc:
        detail = f"请检查原容器 {old_name} 或 {previous_name}，以及待处理容器 {staging_name} 的实际状态"
        raise HTTPException(status_code=409, detail=f"容器重建失败；{detail}：{exc}") from exc


def apply(instance: AppInstance, changes: dict[str, Any]) -> dict[str, Any]:
    client, container = _managed_container(instance)
    plan = _plan(instance, container, changes)
    if not plan["changes"]:
        return {"changed": False, "recreated": False}
    if not plan["recreate"]:
        return {"changed": True, "recreated": False}

    config = _recreation_config(container.attrs, changes, instance)
    if changes.get("advanced"):
        app_advanced_config.check_resources(client, container, changes["advanced"])
    current_mode = _network_mode(container.attrs)
    target_mode = changes.get("network_mode") or current_mode
    bridge_network = _bridge_network_snapshot(container.attrs, instance) if current_mode == "bridge" and target_mode == "host" else None
    if changes.get("host_port") != instance.host_port or target_mode != current_mode:
        _check_port(client, container, int(changes["host_port"]))
    _replace_container(client, instance, container, config, str(changes["revision"]))
    return {"changed": True, "recreated": True, "bridge_network": bridge_network}


def recreate_with_image(instance: AppInstance, image: str, revision: str) -> Any:
    client, container = _managed_container(instance)
    if not hmac.compare_digest(_revision(instance, container.attrs), revision):
        raise HTTPException(status_code=409, detail="容器配置或状态已发生变化，请重新读取后再更新")
    if container.status not in {"running", "exited", "created"}:
        raise HTTPException(status_code=409, detail=f"容器当前状态为 {container.status}，无法安全重建")
    changes = {
        "host_port": instance.host_port,
        "host_pid": (container.attrs.get("HostConfig") or {}).get("PidMode") == "host",
        "docker_socket": _socket_mount(container.attrs),
        "environment_updates": {},
        "environment_remove": [],
    }
    config = _recreation_config(container.attrs, changes, instance)
    config["Image"] = image
    return _replace_container(client, instance, container, config, revision)


def updated_url(url: str | None, host_port: int | None) -> str | None:
    if not url or host_port is None:
        return url
    parsed = urlsplit(url)
    if not parsed.hostname:
        return url
    host = f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname
    return urlunsplit((parsed.scheme, f"{host}:{host_port}", parsed.path, parsed.query, parsed.fragment))
