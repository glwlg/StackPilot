"""Discover and selectively delete storage attached to a Compose project."""

from __future__ import annotations

from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import posixpath
import re
import shutil
import stat
from typing import Any

from docker import errors as docker_errors
from fastapi import HTTPException

from app.services import docker_target, remote_docker_files


def _fingerprint(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _within(path: str, parent: str) -> bool:
    return path == parent or path.startswith(parent.rstrip("/") + "/")


def _host_path(path: str) -> str:
    if not path.startswith("/") or "\0" in path:
        raise ValueError("挂载路径不是有效的宿主机绝对路径")
    return posixpath.normpath(path)


def _resolve_host_path(root: Path, host_path: str) -> tuple[Path, str, os.stat_result, bool]:
    """Resolve host symlinks inside the configured host root, including absolute links."""
    pending = _host_path(host_path).strip("/").split("/")
    resolved: list[str] = []
    links = 0
    final_symlink = False
    while pending:
        part = pending.pop(0)
        if not part:
            continue
        candidate = root.joinpath(*resolved, part)
        metadata = candidate.lstat()
        if stat.S_ISLNK(metadata.st_mode):
            links += 1
            if links > 40:
                raise ValueError("挂载路径包含过多符号链接")
            if not pending:
                final_symlink = True
            target = os.readlink(candidate)
            base = "/" if target.startswith("/") else "/" + "/".join(resolved)
            expanded = posixpath.normpath(posixpath.join(base, target))
            pending = expanded.strip("/").split("/") + pending
            resolved = []
            continue
        resolved.append(part)
    local_path = root.joinpath(*resolved)
    return local_path, "/" + "/".join(resolved), local_path.lstat(), final_symlink


def _mount_points() -> list[str]:
    points: list[str] = []
    with open("/proc/self/mountinfo", encoding="utf-8") as stream:
        for line in stream:
            fields = line.split()
            if len(fields) < 5:
                raise ValueError("无法读取系统挂载信息")
            path = re.sub(r"\\([0-7]{3})", lambda match: chr(int(match.group(1), 8)), fields[4])
            points.append(os.path.realpath(path))
    return points


def _mount_record(container: Any, mount: dict[str, Any]) -> dict[str, str]:
    return {
        "container": str(container.name),
        "destination": str(mount.get("Destination") or ""),
    }


def _path_info(root: Path, path: str, protected: list[str], mount_points: list[str]) -> dict[str, Any]:
    result: dict[str, Any] = {
        "path": path,
        "kind": "unknown",
        "removable": False,
        "reason": "",
        "fingerprint": "",
        "_resolved": "",
    }
    try:
        normalized = _host_path(path)
        if normalized == "/" or normalized in {
            "/bin", "/boot", "/data", "/etc", "/home", "/lib", "/lib64", "/media",
            "/mnt", "/opt", "/root", "/run", "/sbin", "/srv", "/tmp", "/usr", "/var",
        }:
            result["reason"] = "系统或存储根目录不可删除"
            return result
        if any(_within(normalized, item) or _within(item, normalized) for item in protected):
            result["reason"] = "系统或 Docker 存储路径不可删除"
            return result
        local, resolved, metadata, final_symlink = _resolve_host_path(root, normalized)
        result["_resolved"] = resolved
        if any(_within(resolved, item) or _within(item, resolved) for item in protected):
            result["reason"] = "系统或 Docker 存储路径不可删除"
        elif final_symlink:
            result["reason"] = "挂载路径是符号链接，不能直接删除"
        elif not stat.S_ISDIR(metadata.st_mode) and not stat.S_ISREG(metadata.st_mode):
            result["reason"] = "只能删除普通文件或目录"
        elif any(_within(point, str(local)) for point in mount_points):
            result["reason"] = "路径本身或其内部包含系统挂载点"
        else:
            result["kind"] = "directory" if stat.S_ISDIR(metadata.st_mode) else "file"
            result["removable"] = True
            result["fingerprint"] = _fingerprint(
                [normalized, resolved, metadata.st_dev, metadata.st_ino, stat.S_IFMT(metadata.st_mode)]
            )
    except FileNotFoundError:
        result["reason"] = "路径不存在或未挂载到 StackPilot"
    except PermissionError:
        result["reason"] = "无权访问此路径"
    except (OSError, ValueError) as exc:
        result["reason"] = f"无法检查路径：{exc}"
    return result


def compose_storage_preview(client: Any, project: str, host_root: str) -> dict[str, Any]:
    """Inspect live mounts without treating a failed Docker inspection as an empty list."""
    project = project.strip()
    if not project:
        raise HTTPException(status_code=400, detail="缺少 Compose 项目名称")
    if docker_target.remote_target() is not None:
        return _remote_storage_preview(client, project)
    try:
        root = Path(host_root or "/").resolve(strict=True)
        if not root.is_dir():
            raise ValueError("宿主机根目录不可用")
        mount_points = _mount_points()
        containers = client.containers.list(all=True)
        project_volumes = client.volumes.list(filters={"label": f"com.docker.compose.project={project}"})
        docker_root = _host_path(str(client.info()["DockerRootDir"]))
        protected = ["/proc", "/sys", "/dev", "/run", "/var/run", "/etc", "/usr", "/boot", "/var/lib/docker", docker_root]
        try:
            _, resolved_docker_root, _, _ = _resolve_host_path(root, docker_root)
            protected.append(resolved_docker_root)
        except FileNotFoundError:
            pass

        volume_mounts: dict[str, list[dict[str, str]]] = defaultdict(list)
        bind_mounts: dict[str, list[dict[str, str]]] = defaultdict(list)
        outside_volumes: dict[str, set[str]] = defaultdict(set)
        outside_binds: list[tuple[str, str]] = []
        unverified_bind_users: set[str] = set()
        project_container_count = 0
        for container in containers:
            attrs = container.attrs
            if not isinstance(attrs, dict) or not isinstance(attrs.get("Mounts"), list):
                raise ValueError(f"无法检查容器 {container.name} 的挂载信息")
            labels = attrs.get("Config", {}).get("Labels") or {}
            belongs = labels.get("com.docker.compose.project") == project
            if belongs:
                project_container_count += 1
            for mount in attrs["Mounts"]:
                mount_type = mount.get("Type")
                if mount_type == "volume" and mount.get("Name"):
                    name = str(mount["Name"])
                    if belongs:
                        volume_mounts[name].append(_mount_record(container, mount))
                    else:
                        outside_volumes[name].add(str(container.name))
                elif mount_type == "bind" and mount.get("Source"):
                    if belongs:
                        path = _host_path(str(mount["Source"]))
                        bind_mounts[path].append(_mount_record(container, mount))
                    else:
                        try:
                            path = _host_path(str(mount["Source"]))
                            _, resolved, _, _ = _resolve_host_path(root, path)
                            outside_binds.append((resolved, str(container.name)))
                        except (OSError, ValueError):
                            unverified_bind_users.add(str(container.name))

        volumes_by_name = {str(volume.name): volume for volume in project_volumes}
        for name in volume_mounts:
            if name not in volumes_by_name:
                volumes_by_name[name] = client.volumes.get(name)
        volumes: list[dict[str, Any]] = []
        for name, volume in sorted(volumes_by_name.items()):
            attrs = volume.attrs
            if not isinstance(attrs, dict):
                raise ValueError(f"无法检查数据卷 {name}")
            shared = sorted(outside_volumes.get(name, set()))
            options = attrs.get("Options") or {}
            volumes.append({
                "name": name,
                "mounts": volume_mounts.get(name, []),
                "shared_by": shared,
                "removable": not shared,
                "reason": "其他容器正在使用此数据卷" if shared else "",
                "bind_device": str(options.get("device") or "") if "bind" in str(options.get("o") or "").split(",") else "",
                "fingerprint": _fingerprint([name, attrs.get("Driver"), attrs.get("CreatedAt"), attrs.get("Labels"), options]),
            })

        binds: list[dict[str, Any]] = []
        for path, mounts in sorted(bind_mounts.items()):
            item = _path_info(root, path, protected, mount_points)
            resolved = item["_resolved"] or path
            shared = sorted({name for source, name in outside_binds if _within(source, resolved)})
            covered_by = sorted({name for source, name in outside_binds if source != resolved and _within(resolved, source)})
            if shared:
                item["removable"] = False
                item["reason"] = "其他容器使用此路径或其子路径"
            elif covered_by:
                item["removable"] = False
                item["reason"] = "其他容器使用此路径的上级目录"
            elif unverified_bind_users:
                item["removable"] = False
                item["reason"] = "部分其他容器的挂载路径无法检查，无法确认是否共享"
            item.update({"mounts": mounts, "shared_by": shared, "covered_by": covered_by})
            binds.append(item)
        return {"project": project, "container_count": project_container_count, "volumes": volumes, "binds": binds}
    except HTTPException:
        raise
    except (docker_errors.DockerException, OSError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=409, detail=f"无法检查项目存储：{exc}") from exc


def _remote_storage_preview(client: Any, project: str) -> dict[str, Any]:
    target = docker_target.remote_target()
    assert target is not None
    try:
        volume_mounts: dict[str, list[dict[str, str]]] = defaultdict(list)
        bind_mounts: dict[str, list[dict[str, str]]] = defaultdict(list)
        outside_volumes: dict[str, set[str]] = defaultdict(set)
        outside_binds: dict[str, set[str]] = defaultdict(set)
        containers = client.containers.list(all=True)
        count = 0
        for container in containers:
            attrs = container.attrs
            if not isinstance(attrs, dict) or not isinstance(attrs.get("Mounts"), list):
                raise ValueError(f"无法检查容器 {container.name} 的挂载信息")
            belongs = ((attrs.get("Config") or {}).get("Labels") or {}).get("com.docker.compose.project") == project
            count += int(belongs)
            for mount in attrs["Mounts"]:
                if mount.get("Type") == "volume" and mount.get("Name"):
                    name = str(mount["Name"])
                    if belongs:
                        volume_mounts[name].append(_mount_record(container, mount))
                    else:
                        outside_volumes[name].add(str(container.name))
                elif mount.get("Type") == "bind" and mount.get("Source"):
                    path = _host_path(str(mount["Source"]))
                    if belongs:
                        bind_mounts[path].append(_mount_record(container, mount))
                    else:
                        outside_binds[path].add(str(container.name))
        for volume in client.volumes.list():
            options = (volume.attrs or {}).get("Options") or {}
            if "bind" in str(options.get("o") or "").split(","):
                device = str(options.get("device") or "")
                if not device:
                    raise ValueError(f"无法检查数据卷 {volume.name} 的绑定目录")
                outside_binds[_host_path(device)].add(f"数据卷 {volume.name}")
        by_name = {str(volume.name): volume for volume in client.volumes.list(filters={"label": f"com.docker.compose.project={project}"})}
        for name in volume_mounts:
            if name not in by_name:
                by_name[name] = client.volumes.get(name)
        volumes = []
        for name, volume in sorted(by_name.items()):
            attrs = volume.attrs
            if not isinstance(attrs, dict):
                raise ValueError(f"无法检查数据卷 {name}")
            shared = sorted(outside_volumes.get(name, set()))
            options = attrs.get("Options") or {}
            volumes.append({
                "name": name, "mounts": volume_mounts.get(name, []), "shared_by": shared,
                "removable": not shared, "reason": "其他容器正在使用此数据卷" if shared else "",
                "bind_device": str(options.get("device") or "") if "bind" in str(options.get("o") or "").split(",") else "",
                "fingerprint": _fingerprint([name, attrs.get("Driver"), attrs.get("CreatedAt"), attrs.get("Labels"), options, target.server_id]),
            })
        paths = sorted(set(bind_mounts) | set(outside_binds))
        inspected = {}
        if paths:
            inspected = {item["path"]: item for item in remote_docker_files.storage_paths({
                "action": "inspect", "paths": paths, "docker_root": _host_path(str(client.info()["DockerRootDir"])),
            })}
        unverified = {name for path, names in outside_binds.items() if not inspected[path]["_resolved"] for name in names}
        binds = []
        for path, mounts in sorted(bind_mounts.items()):
            item = inspected[path]
            resolved = item["_resolved"] or path
            shared = sorted({name for source, names in outside_binds.items()
                             if inspected[source]["_resolved"] and _within(inspected[source]["_resolved"], resolved)
                             for name in names})
            covered = sorted({name for source, names in outside_binds.items()
                              if inspected[source]["_resolved"] and inspected[source]["_resolved"] != resolved
                              and _within(resolved, inspected[source]["_resolved"]) for name in names})
            if shared:
                item.update(removable=False, reason="其他容器使用此路径或其子路径")
            elif covered:
                item.update(removable=False, reason="其他容器使用此路径的上级目录")
            elif unverified:
                item.update(removable=False, reason="部分其他容器的挂载路径无法检查，无法确认是否共享")
            item.update(mounts=mounts, shared_by=shared, covered_by=covered)
            binds.append(item)
        return {"project": project, "container_count": count, "volumes": volumes, "binds": binds}
    except (docker_errors.DockerException, OSError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=409, detail=f"无法检查目标项目存储：{exc}") from exc


def validate_storage_selection(preview: dict[str, Any], volumes: list[dict[str, str]], binds: list[dict[str, str]]) -> dict[str, Any]:
    selected: dict[str, list[dict[str, Any]]] = {"volumes": [], "binds": []}
    for kind, requests, key in (("volumes", volumes, "name"), ("binds", binds, "path")):
        available = {item[key]: item for item in preview[kind]}
        seen: set[str] = set()
        for requested in requests:
            name = requested[key]
            item = available.get(name)
            if name in seen or not item or item["fingerprint"] != requested["fingerprint"] or not item["removable"]:
                raise HTTPException(status_code=409, detail=f"所选存储已变化或不可删除：{name}。请重新打开删除窗口。")
            seen.add(name)
            selected[kind].append(item)
    selected_paths = {item["path"] for item in selected["binds"]}
    for item in selected["binds"]:
        for other in preview["binds"]:
            overlaps = _within(other["path"], item["path"]) or (
                bool(other["_resolved"]) and _within(other["_resolved"], item["_resolved"])
            )
            if other["path"] not in selected_paths and overlaps:
                raise HTTPException(
                    status_code=409,
                    detail=f"所选目录 {item['path']} 包含未选择的挂载 {other['path']}，请先选择或保留整个目录。",
                )
    return selected


def validate_preserved_manifests(binds: list[dict[str, Any]], config_files: list[dict[str, Any]], host_root: str) -> None:
    if not binds:
        return
    try:
        root = Path(host_root or "/").resolve(strict=True)
    except OSError as exc:
        raise HTTPException(status_code=409, detail="无法访问宿主机根目录") from exc
    for record in config_files:
        path = str(record.get("host_path") or "")
        if not path:
            continue
        try:
            _, resolved, _, _ = _resolve_host_path(root, path)
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=409, detail=f"无法确认部署清单是否会被删除：{path}") from exc
        for item in binds:
            if _within(resolved, item["_resolved"]):
                raise HTTPException(
                    status_code=409,
                    detail=f"挂载路径 {item['path']} 包含部署清单 {path}。如需删除该路径，请同时勾选删除部署清单。",
                )


def _bind_users(client: Any, root: Path, path: str) -> list[str]:
    users: set[str] = set()
    for container in client.containers.list(all=True):
        attrs = container.attrs
        if not isinstance(attrs, dict) or not isinstance(attrs.get("Mounts"), list):
            raise ValueError(f"无法检查容器 {container.name} 的挂载信息")
        for mount in attrs["Mounts"]:
            if mount.get("Type") != "bind" or not mount.get("Source"):
                continue
            source = _host_path(str(mount["Source"]))
            try:
                _, source, _, _ = _resolve_host_path(root, source)
            except FileNotFoundError:
                pass
            if _within(source, path) or _within(path, source):
                users.add(str(container.name))
    return sorted(users)


def _remove_bind(root: Path, item: dict[str, Any]) -> None:
    local, resolved, metadata, final_symlink = _resolve_host_path(root, item["path"])
    actual = _fingerprint([item["path"], resolved, metadata.st_dev, metadata.st_ino, stat.S_IFMT(metadata.st_mode)])
    if final_symlink or actual != item["fingerprint"]:
        raise ValueError("路径已发生变化")
    parts = resolved.strip("/").split("/")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parent_fd = os.open(root, flags)
    try:
        for part in parts[:-1]:
            next_fd = os.open(part, flags, dir_fd=parent_fd)
            os.close(parent_fd)
            parent_fd = next_fd
        current = os.stat(parts[-1], dir_fd=parent_fd, follow_symlinks=False)
        if (current.st_dev, current.st_ino, stat.S_IFMT(current.st_mode)) != (
            metadata.st_dev, metadata.st_ino, stat.S_IFMT(metadata.st_mode)
        ):
            raise ValueError("路径已发生变化")
        if any(_within(point, str(local)) for point in _mount_points()):
            raise ValueError("路径本身或其内部包含系统挂载点")
        if stat.S_ISDIR(current.st_mode):
            shutil.rmtree(parts[-1], dir_fd=parent_fd)
        else:
            os.unlink(parts[-1], dir_fd=parent_fd)
    finally:
        os.close(parent_fd)


def delete_selected_storage(
    client: Any,
    host_root: str,
    selected: dict[str, Any],
    deleted_manifest_paths: list[str] | None = None,
) -> dict[str, Any]:
    result: dict[str, Any] = {"volumes_deleted": [], "binds_deleted": [], "errors": []}
    target = docker_target.remote_target()
    for item in selected["volumes"]:
        name = item["name"]
        try:
            volume = client.volumes.get(name)
            attrs = volume.attrs
            parts = [name, attrs.get("Driver"), attrs.get("CreatedAt"), attrs.get("Labels"), attrs.get("Options") or {}]
            if target is not None:
                parts.append(target.server_id)
            current = _fingerprint(parts)
            if current != item["fingerprint"]:
                raise ValueError("数据卷已发生变化")
            volume.remove(force=False)
            result["volumes_deleted"].append(name)
        except (docker_errors.DockerException, ValueError, OSError) as exc:
            result["errors"].append({"type": "数据卷", "name": name, "message": str(exc)})
    if target is not None:
        removed_paths: set[str] = set()
        failed_paths: set[str] = set()
        for item in sorted(selected["binds"], key=lambda value: value["_resolved"].count("/"), reverse=True):
            try:
                if any(_within(failed, item["_resolved"]) for failed in failed_paths):
                    raise ValueError("包含未能删除的挂载路径")
                if item["_resolved"] not in removed_paths:
                    containers = client.containers.list(all=True)
                    sources = {}
                    for container in containers:
                        attrs = container.attrs
                        if not isinstance(attrs, dict) or not isinstance(attrs.get("Mounts"), list):
                            raise ValueError(f"无法检查容器 {container.name} 的挂载信息")
                        for mount in attrs["Mounts"]:
                            if mount.get("Type") == "bind" and mount.get("Source"):
                                sources.setdefault(_host_path(str(mount["Source"])), set()).add(str(container.name))
                    for volume in client.volumes.list():
                        options = (volume.attrs or {}).get("Options") or {}
                        if "bind" in str(options.get("o") or "").split(","):
                            device = str(options.get("device") or "")
                            if not device:
                                raise ValueError(f"无法检查数据卷 {volume.name} 的绑定目录")
                            sources.setdefault(_host_path(device), set()).add(f"数据卷 {volume.name}")
                    docker_root = _host_path(str(client.info()["DockerRootDir"]))
                    inspected = remote_docker_files.storage_paths({"action": "inspect", "paths": sorted(sources), "docker_root": docker_root})
                    if any(not row["_resolved"] for row in inspected):
                        raise ValueError("部分容器的挂载路径无法检查，无法确认是否共享")
                    users = sorted({name for row in inspected
                                    if _within(row["_resolved"], item["_resolved"]) or _within(item["_resolved"], row["_resolved"])
                                    for name in sources[row["path"]]})
                    if users:
                        raise ValueError(f"其他容器正在使用此路径：{', '.join(users)}")
                    remote_docker_files.storage_paths({"action": "remove", "item": item, "docker_root": docker_root})
                    removed_paths.add(item["_resolved"])
                result["binds_deleted"].append(item["path"])
            except (HTTPException, docker_errors.DockerException, OSError, ValueError, KeyError, TypeError) as exc:
                failed_paths.add(item["_resolved"])
                result["errors"].append({"type": "挂载路径", "name": item["path"], "message": str(getattr(exc, "detail", exc))})
        return result
    try:
        root = Path(host_root or "/").resolve(strict=True)
    except OSError as exc:
        result["errors"].extend(
            {"type": "挂载路径", "name": item["path"], "message": f"无法访问宿主机根目录：{exc}"}
            for item in selected["binds"]
        )
        return result
    removed_paths: set[str] = set()
    failed_paths: set[str] = set()
    deleted_manifests = {os.path.realpath(path) for path in deleted_manifest_paths or []}
    for item in sorted(selected["binds"], key=lambda value: value["_resolved"].count("/"), reverse=True):
        try:
            if any(_within(failed, item["_resolved"]) for failed in failed_paths):
                raise ValueError("包含未能删除的挂载路径")
            if item["_resolved"] not in removed_paths:
                local_path = root / item["_resolved"].lstrip("/")
                if item["kind"] == "file" and os.path.realpath(local_path) in deleted_manifests and not os.path.lexists(local_path):
                    removed_paths.add(item["_resolved"])
                    result["binds_deleted"].append(item["path"])
                    continue
                users = _bind_users(client, root, item["_resolved"])
                if users:
                    raise ValueError(f"其他容器正在使用此路径：{', '.join(users)}")
                _remove_bind(root, item)
                removed_paths.add(item["_resolved"])
            result["binds_deleted"].append(item["path"])
        except (docker_errors.DockerException, OSError, ValueError) as exc:
            failed_paths.add(item["_resolved"])
            result["errors"].append({"type": "挂载路径", "name": item["path"], "message": str(exc)})
    return result
