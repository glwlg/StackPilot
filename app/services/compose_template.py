"""Materialize reviewed Compose templates into independently managed projects."""
from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import posixpath
import shutil
import socket
from typing import Any, Iterator

from fastapi import HTTPException

from app.core.config import settings
from app.services import compose_environment, compose_storage_service, docker_target, managed_compose, remote_docker_files
from app.services.docker_service import get_docker_client


def _host_base() -> tuple[Path, str]:
    try:
        local = Path(settings.managed_apps_dir).resolve(strict=True)
        if not local.is_dir():
            raise ValueError("应用目录不是目录")
        if not Path("/.dockerenv").exists():
            return local, str(local)
        if not settings.host_root_dir:
            raise ValueError("未挂载宿主机根目录")
        current = get_docker_client().containers.get(socket.gethostname())
        candidates = []
        for mount in (current.attrs or {}).get("Mounts") or []:
            destination = str(mount.get("Destination") or "")
            source = str(mount.get("Source") or "")
            if destination.startswith("/") and source.startswith("/"):
                try:
                    relative = local.relative_to(Path(destination))
                except ValueError:
                    continue
                candidates.append((len(destination), posixpath.join(source, relative.as_posix())))
        if not candidates:
            raise ValueError("无法确定应用目录对应的宿主机路径")
        host = max(candidates, key=lambda item: item[0])[1]
        root = Path(settings.host_root_dir).resolve(strict=True)
        resolved, host_path, _, _ = compose_storage_service._resolve_host_path(root, host)
        if not os.path.samefile(local, resolved):
            raise ValueError("应用目录与宿主机目录不一致")
        return local, host_path
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=f"无法访问 Compose 应用目录：{exc}") from exc


def _environment(template: dict[str, Any], supplied: dict[str, str]) -> tuple[dict[str, str], list[str]]:
    fields = template.get("environment_fields") or []
    allowed = {str(field["key"]): field for field in fields}
    if set(supplied) - set(allowed):
        raise HTTPException(status_code=400, detail="包含模板未声明的环境变量")
    if any(not isinstance(value, str) for value in supplied.values()):
        raise HTTPException(status_code=400, detail="环境变量值必须是字符串")
    missing = [str(field["label"]) for key, field in allowed.items() if field.get("required") and not supplied.get(key, "").strip()]
    if missing:
        raise HTTPException(status_code=400, detail=f"请填写：{'、'.join(missing)}")
    # Reuse the Compose environment editor's validation and escaping rules.
    compose_environment._render("", supplied, [])
    secrets = [supplied[key] for key, field in allowed.items() if field.get("type") == "password" and supplied.get(key)]
    return supplied, secrets


def _contains_secret(value: Any, secrets: list[str]) -> bool:
    if isinstance(value, str):
        return any(secret in value for secret in secrets)
    if isinstance(value, list):
        return any(_contains_secret(item, secrets) for item in value)
    if isinstance(value, dict):
        return any(_contains_secret(key, secrets) or _contains_secret(item, secrets) for key, item in value.items())
    return False


def check_preview_secrets(preview: dict[str, Any], secrets: list[str]) -> None:
    public = {key: preview.get(key) for key in ("services", "volumes", "networks", "builds")}
    if _contains_secret(public, secrets):
        raise HTTPException(
            status_code=400,
            detail="密文变量不能用于镜像、端口、资源名称或挂载路径，请改用普通变量或服务环境变量",
        )


def _write_private(path: Path, content: str) -> None:
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), "w", encoding="utf-8") as stream:
        stream.write(content)


@contextmanager
def staged(
    project: str, template: dict[str, Any], supplied: dict[str, str], profiles: list[str],
) -> Iterator[tuple[dict[str, Any], dict[str, bool], list[str]]]:
    if not managed_compose.PROJECT_PATTERN.fullmatch(project):
        raise HTTPException(status_code=400, detail="安装项目标识无效，请重新预览")
    if template.get("runtime") != "compose" or not template.get("install_enabled"):
        raise HTTPException(status_code=400, detail="该模板不能作为 Compose 应用安装")
    values, secrets = _environment(template, supplied)
    content = template.get("compose_content")
    if not isinstance(content, str) or not content.strip():
        raise HTTPException(status_code=409, detail="Compose 模板内容不可用")
    env_content, _ = compose_environment._render("", values, [])
    if docker_target.remote_target() is not None:
        host_directory = remote_docker_files.create_project(project, content, env_content)
        keep = {"value": False}
        try:
            context = {
                "working_dir": host_directory,
                "files": [posixpath.join(host_directory, "compose.yaml")],
                "env_files": [posixpath.join(host_directory, "stackpilot.env")],
                "profiles": profiles,
            }
            yield context, keep, secrets
        finally:
            if not keep["value"]:
                remote_docker_files.remove_staged_project(host_directory)
        return
    local_base, host_base = _host_base()
    directory = local_base / project
    host_directory = posixpath.join(host_base, project)
    try:
        directory.mkdir(mode=0o700)
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail="项目目录已存在，请重新预览") from exc
    except OSError as exc:
        raise HTTPException(status_code=409, detail=f"无法创建项目目录：{exc}") from exc
    keep = {"value": False}
    try:
        _write_private(directory / "compose.yaml", content)
        _write_private(directory / "stackpilot.env", env_content)
        context = {
            "working_dir": host_directory,
            "files": [posixpath.join(host_directory, "compose.yaml")],
            "env_files": [posixpath.join(host_directory, "stackpilot.env")],
            "profiles": profiles,
        }
        yield context, keep, secrets
    finally:
        if not keep["value"]:
            shutil.rmtree(directory)


def assert_project_unused(project: str) -> None:
    client = get_docker_client()
    filters = {"label": f"com.docker.compose.project={project}"}
    if (client.containers.list(all=True, filters=filters) or client.networks.list(filters=filters)
            or client.volumes.list(filters=filters)):
        raise HTTPException(status_code=409, detail="Compose 项目标识已被使用，请重新预览")


def preview(project: str, context: dict[str, Any], secrets: list[str]) -> dict[str, Any]:
    assert_project_unused(project)
    try:
        result = managed_compose.preview(project, context)
    except HTTPException as exc:
        detail = str(exc.detail)
        for secret in sorted(secrets, key=len, reverse=True):
            detail = detail.replace(secret, "<redacted>")
        raise HTTPException(status_code=exc.status_code, detail=detail) from exc
    check_preview_secrets(result, secrets)
    managed_compose.check_install_ports(result)
    return result
