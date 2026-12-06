from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import shutil
import time
import re
import secrets
from pathlib import Path
from typing import Any

import docker
import httpx
from docker.errors import APIError, DockerException, NotFound
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.core.database import SessionLocal
from app.models import AppCatalogSource, AppInstance, AppTemplateRecord, ComposeTemplateRecord, OpsTask, Server
from app.services import app_advanced_config, app_instance_config, app_instance_storage, app_mounts, compose_storage_service, docker_target, remote_docker_files
from app.services.docker_service import (
    get_docker_client,
    hide_compose_project_from_catalog,
    list_compose_projects,
    next_available_port,
    port_is_allocated,
    summarize_container,
)
from app.services.task_service import create_task, set_task_state, step
from app.services.host_ports import tcp_port_is_listening


BUILTIN_APP_SOURCE_PATH = Path(__file__).resolve().parents[1] / "catalog" / "builtin_app_templates.json"
LEGACY_BUILTIN_APP_KEYS = {"uptime-kuma", "glances"}
GENERATE_LARAVEL_APP_KEY = "$STACKPILOT_GENERATE_LARAVEL_APP_KEY"
IMAGE_TAG_PATTERN = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,79}$")
REQUIRED_TEMPLATE_FIELDS = {
    "key",
    "name",
    "category",
    "description",
    "image",
    "version",
    "default_port",
    "container_port",
    "risk_level",
    "capabilities",
    "volumes",
    "install_enabled",
}


def load_app_template_source(path: Path = BUILTIN_APP_SOURCE_PATH) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as file:
        payload = json.load(file)
    if not isinstance(payload, dict):
        raise RuntimeError(f"应用源清单必须是 JSON 对象：{path}")
    if payload.get("schema_version") != 1:
        raise RuntimeError(f"应用源清单版本不受支持：{path}")
    source = payload.get("source")
    if not isinstance(source, dict):
        raise RuntimeError(f"应用源缺少 source 元数据：{path}")
    for field in ("key", "name", "type"):
        if not isinstance(source.get(field), str) or not source[field].strip():
            raise RuntimeError(f"应用源 source.{field} 无效：{path}")
    templates = payload.get("templates")
    if not isinstance(templates, list):
        raise RuntimeError(f"应用源 templates 必须是数组：{path}")
    normalized_templates = [_normalize_source_template(template, path, index) for index, template in enumerate(templates)]
    _validate_template_source_set(normalized_templates, path)
    return {"schema_version": 1, "source": dict(source), "templates": normalized_templates}


def _normalize_source_template(template: Any, path: Path, index: int) -> dict[str, Any]:
    if not isinstance(template, dict):
        raise RuntimeError(f"应用源模板必须是对象：{path}#{index}")
    missing = REQUIRED_TEMPLATE_FIELDS - set(template)
    if missing:
        fields = ", ".join(sorted(missing))
        raise RuntimeError(f"应用源模板缺少字段 {fields}：{path}#{index}")
    normalized = dict(template)
    for field in ("key", "name", "category", "description", "image", "version", "risk_level"):
        value = normalized[field]
        if not isinstance(value, str) or not value.strip():
            raise RuntimeError(f"应用源模板字段 {field} 无效：{path}#{index}")
        normalized[field] = value.strip()
    for field in ("default_port", "container_port"):
        if not isinstance(normalized[field], int):
            raise RuntimeError(f"应用源模板字段 {field} 必须是整数：{path}#{index}")
    if not 1024 <= normalized["default_port"] <= 65535:
        raise RuntimeError(f"应用源模板默认端口超出范围：{path}#{index}")
    if not 1 <= normalized["container_port"] <= 65535:
        raise RuntimeError(f"应用源模板容器端口超出范围：{path}#{index}")
    if normalized["risk_level"] not in {"low", "medium", "high"}:
        raise RuntimeError(f"应用源模板风险等级无效：{path}#{index}")
    capabilities = normalized["capabilities"]
    if not isinstance(capabilities, list) or not capabilities:
        raise RuntimeError(f"应用源模板能力标签不能为空：{path}#{index}")
    if not all(isinstance(item, str) and item.strip() for item in capabilities):
        raise RuntimeError(f"应用源模板能力标签无效：{path}#{index}")
    normalized["capabilities"] = [item.strip() for item in capabilities]
    volumes = normalized["volumes"]
    if not isinstance(volumes, list):
        raise RuntimeError(f"应用源模板数据目录必须是数组：{path}#{index}")
    if not all(isinstance(item, str) and item.strip() for item in volumes):
        raise RuntimeError(f"应用源模板数据目录无效：{path}#{index}")
    normalized["volumes"] = [item.strip() for item in volumes]
    options = normalized.get("runtime_options") or {}
    if not isinstance(options, dict):
        raise RuntimeError(f"应用源模板运行选项无效：{path}#{index}")
    mounts = normalized.get("mounts", [])
    if not isinstance(mounts, list):
        raise RuntimeError(f"应用源模板挂载项无效：{path}#{index}")
    try:
        options, mounts = app_mounts.migrate_legacy_options(options, mounts)
        normalized["mounts"] = app_mounts.validate_mounts(mounts, occupied=normalized["volumes"])
    except HTTPException as exc:
        raise RuntimeError(f"应用源模板挂载项无效：{exc.detail}：{path}#{index}") from exc
    normalized["runtime_options"] = options
    if not isinstance(normalized["install_enabled"], bool):
        raise RuntimeError(f"应用源模板 install_enabled 必须显式布尔值：{path}#{index}")
    environment = normalized.get("environment") or {}
    if not isinstance(environment, dict):
        raise RuntimeError(f"应用源模板 environment 必须是对象：{path}#{index}")
    normalized["environment"] = {str(key).strip(): str(value) for key, value in environment.items() if str(key).strip()}
    environment_fields = normalized.get("environment_fields") or []
    if not isinstance(environment_fields, list):
        raise RuntimeError(f"应用源模板 environment_fields 必须是数组：{path}#{index}")
    for field in environment_fields:
        if not isinstance(field, dict) or not all(isinstance(field.get(key), str) and field[key].strip() for key in ("key", "label")):
            raise RuntimeError(f"应用源模板环境变量字段无效：{path}#{index}")
    normalized["environment_fields"] = environment_fields
    return normalized


def _validate_template_source_set(templates: list[dict[str, Any]], path: Path) -> None:
    keys = [template["key"] for template in templates]
    if len(keys) != len(set(keys)):
        raise RuntimeError(f"应用源模板 key 重复：{path}")
    default_ports = [template["default_port"] for template in templates]
    if len(default_ports) != len(set(default_ports)):
        raise RuntimeError(f"应用源模板默认端口重复：{path}")


def template_install_enabled(template: dict[str, Any]) -> bool:
    return template.get("install_enabled") is True


BUILTIN_APP_SOURCE = load_app_template_source(BUILTIN_APP_SOURCE_PATH)
APP_TEMPLATES: list[dict[str, Any]] = BUILTIN_APP_SOURCE["templates"]
COMMON_APP_TEMPLATES: list[dict[str, Any]] = [template for template in APP_TEMPLATES if template["key"] not in LEGACY_BUILTIN_APP_KEYS]


def serialize_template_record(row: AppTemplateRecord) -> dict[str, Any]:
    return _with_template_revision({
        "key": row.key,
        "name": row.name,
        "category": row.category,
        "description": row.description,
        "image": row.image,
        "version": row.version,
        "default_port": row.default_port,
        "container_port": row.container_port,
        "risk_level": row.risk_level,
        "capabilities": row.capabilities,
        "volumes": row.volumes,
        "mounts": row.mounts,
        "environment_fields": row.environment_fields,
        "runtime_options": row.runtime_options,
        "custom": True,
        "install_enabled": row.status == "enabled",
        "runtime": "docker",
        "source": {"key": "custom", "name": "自定义模板", "kind": "custom", "maintainer": "", "version": ""},
    })


def serialize_compose_template_record(row: ComposeTemplateRecord) -> dict[str, Any]:
    return _with_template_revision({
        "key": row.key,
        "name": row.name,
        "category": row.category,
        "description": row.description,
        "version": row.version,
        "risk_level": row.risk_level,
        "capabilities": row.capabilities,
        "environment_fields": row.environment_fields,
        "compose_content": row.compose_content,
        "image": "",
        "default_port": 0,
        "container_port": 0,
        "volumes": [],
        "custom": True,
        "install_enabled": row.status == "enabled",
        "runtime": "compose",
        "source": {"key": "custom", "name": "自定义模板", "kind": "custom", "maintainer": "", "version": ""},
    })


def public_template(template: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in template.items() if key != "compose_content"}


def _builtin_template(template: dict[str, Any]) -> dict[str, Any]:
    return _with_template_revision({
        **template, "runtime": "docker",
        "source": {"key": "builtin", "name": BUILTIN_APP_SOURCE["source"]["name"], "kind": "builtin", "maintainer": "StackPilot", "version": ""},
    })


def source_template(template: dict[str, Any], source: AppCatalogSource) -> dict[str, Any]:
    return _with_template_revision({
        **template, "runtime": template.get("runtime", "docker"),
        "source": {"key": source.key, "name": source.name, "kind": "external", "maintainer": source.maintainer, "version": source.version},
    })


async def list_templates(session: AsyncSession) -> list[dict[str, Any]]:
    rows = (await session.execute(select(AppTemplateRecord).order_by(AppTemplateRecord.name))).scalars().all()
    compose_rows = (await session.execute(select(ComposeTemplateRecord).order_by(ComposeTemplateRecord.name))).scalars().all()
    sources = (await session.execute(select(AppCatalogSource).order_by(AppCatalogSource.name))).scalars().all()
    return [
        *[_builtin_template(template) for template in APP_TEMPLATES],
        *[serialize_template_record(row) for row in rows],
        *[public_template(serialize_compose_template_record(row)) for row in compose_rows],
        *[public_template(source_template(template, source)) for source in sources for template in source.templates],
    ]


def get_template(session_or_app_key: AsyncSession | str, app_key: str | None = None):
    if app_key is None:
        key = str(session_or_app_key)
        for template in APP_TEMPLATES:
            if template["key"] == key:
                return template
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="应用模板不存在")
    return _get_template(session_or_app_key, app_key)


async def _get_template(session: AsyncSession, app_key: str) -> dict[str, Any]:
    for template in APP_TEMPLATES:
        if template["key"] == app_key:
            return _builtin_template(template)
    record = await session.scalar(select(AppTemplateRecord).where(AppTemplateRecord.key == app_key))
    if record is not None:
        return serialize_template_record(record)
    compose_record = await session.scalar(select(ComposeTemplateRecord).where(ComposeTemplateRecord.key == app_key))
    if compose_record is not None:
        return serialize_compose_template_record(compose_record)
    sources = (await session.execute(select(AppCatalogSource))).scalars().all()
    for source in sources:
        for template in source.templates:
            if template["key"] == app_key:
                return source_template(template, source)
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="应用模板不存在")


def template_revision(template: dict[str, Any]) -> str:
    content = json.dumps({key: value for key, value in template.items() if key != "template_revision"}, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    return hmac.new(settings.secret_key.encode(), content, hashlib.sha256).hexdigest()


def _with_template_revision(template: dict[str, Any]) -> dict[str, Any]:
    return {**template, "template_revision": template_revision(template)}


def _project_name(app_key: str, instance_id: str = "") -> str:
    suffix = f"-{instance_id}" if instance_id else ""
    return f"stackpilot-app-{app_key}{suffix}"


def _write_compose_file(
    install_dir: Path,
    template: dict[str, Any],
    project: str,
    host_port: int,
    volume_mounts: list[dict[str, str]],
    environment: dict[str, str],
) -> Path:
    install_dir.mkdir(parents=True, exist_ok=True)
    compose_path = install_dir / "compose.yml"
    volume_lines = "\n".join(f"      - {item['name']}:{item['path']}" for item in volume_mounts) or "      []"
    volume_defs = "\n".join(f"  {item['name']}:\n    name: {item['name']}" for item in volume_mounts)
    environment_lines = ""
    if environment:
        env_body = "\n".join(f"      {key}: {json.dumps(value, ensure_ascii=False)}" for key, value in environment.items())
        environment_lines = f"    environment:\n{env_body}\n"
    content = f"""services:
  app:
    image: {template["image"]}
    container_name: {project}-app
    restart: unless-stopped
{environment_lines}\
    ports:
      - "{host_port}:{template["container_port"]}"
    volumes:
{volume_lines}
    networks:
      - app

networks:
  app:
    name: {project}_network

volumes:
{volume_defs}
"""
    compose_path.write_text(content, encoding="utf-8")
    return compose_path


def _container_name(project: str) -> str:
    return f"{project}-app"


def _template_environment(template: dict[str, Any]) -> dict[str, str]:
    environment = template.get("environment") or {}
    if not isinstance(environment, dict):
        return {}
    resolved: dict[str, str] = {}
    for raw_key, raw_value in environment.items():
        key = str(raw_key).strip()
        if not key:
            continue
        value = str(raw_value)
        if value == GENERATE_LARAVEL_APP_KEY:
            value = f"base64:{base64.b64encode(secrets.token_bytes(32)).decode('ascii')}"
        resolved[key] = value
    return resolved


def _install_environment(template: dict[str, Any], supplied: dict[str, str] | None) -> dict[str, str]:
    fields = template.get("environment_fields") or []
    supplied = supplied or {}
    allowed = {str(field["key"]) for field in fields}
    if unexpected := set(supplied) - allowed:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"不支持的环境变量：{', '.join(sorted(unexpected))}")
    missing = [str(field["label"]) for field in fields if field.get("required") and not str(supplied.get(str(field["key"])) or "").strip()]
    if missing:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"请填写：{'、'.join(missing)}")
    return {**_template_environment(template), **{key: str(value).strip() for key, value in supplied.items()}}


def _validate_runtime_options(options: dict[str, Any]) -> dict[str, bool]:
    allowed = {"host_pid", "docker_socket", "host_mnt", "host_network"}
    if unexpected := set(options) - allowed:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"不支持的运行选项：{', '.join(sorted(unexpected))}")
    if any(not isinstance(value, bool) for value in options.values()):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="运行选项必须为布尔值")
    return {name: options.get(name, False) for name in sorted(allowed)}


def _container_log_tail(client: docker.DockerClient | None, container_name: str, *, lines: int = 80) -> str:
    if client is None:
        return ""
    try:
        container = client.containers.get(container_name)
        output = container.logs(tail=lines, stdout=True, stderr=True)
        if isinstance(output, bytes):
            text = output.decode("utf-8", errors="replace")
        else:
            text = str(output)
    except (DockerException, APIError, NotFound):
        return ""
    return "\n".join(text.strip().splitlines()[-lines:])


def _last_log_line(log_tail: str) -> str:
    for line in reversed(log_tail.splitlines()):
        cleaned = re.sub(r"\s+", " ", line).strip()
        if cleaned:
            return cleaned[:240]
    return ""


def _install_failure_detail(exc: Exception, log_tail: str) -> str:
    if "An application key is missing" in log_tail:
        return "容器初始化失败：缺少 APP_KEY"
    message = str(exc).strip() or "安装未完成"
    last_line = _last_log_line(log_tail)
    if last_line:
        return f"{message}；容器日志：{last_line}"
    return message


def _redact_install_values(text: str, values: dict[str, Any]) -> str:
    sensitive = {
        str(value).strip() for value in values.values()
        if value is not None and str(value).strip()
    }
    for value in sorted(sensitive, key=len, reverse=True):
        text = text.replace(value, "<redacted>")
    return text


def _remove_managed_app_container(client: docker.DockerClient, *, app_key: str, project: str, container_name: str) -> str | None:
    try:
        container = client.containers.get(container_name)
    except NotFound:
        return None
    labels = _container_labels(container)
    if (labels.get("stackpilot.managed") != "true" or labels.get("stackpilot.app_key") != app_key
            or labels.get("com.docker.compose.project") != project):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"容器 {container_name} 已存在，且不属于当前应用")
    container.remove(force=True)
    return container_name


def _cleanup_failed_install_artifacts(client: docker.DockerClient | None, *, app_key: str, project: str, container_name: str, install_dir: Path) -> list[dict[str, Any]]:
    cleanup_steps: list[dict[str, Any]] = []
    if client is not None:
        try:
            removed_container = _remove_managed_app_container(client, app_key=app_key, project=project, container_name=container_name)
            if removed_container:
                cleanup_steps.append(step("清理未完成容器", "done", removed_container))
        except (DockerException, APIError, HTTPException) as exc:
            cleanup_steps.append(step("清理未完成容器", "failed", str(getattr(exc, "detail", exc))))
        try:
            network = client.networks.get(f"{project}_network")
            labels = getattr(network, "attrs", {}).get("Labels") or {}
            if (labels.get("stackpilot.managed") == "true" and labels.get("stackpilot.app_key") == app_key
                    and labels.get("com.docker.compose.project") == project):
                network.remove()
                cleanup_steps.append(step("清理未完成网络", "done", network.name))
        except NotFound:
            pass
        except (DockerException, APIError) as exc:
            cleanup_steps.append(step("清理未完成网络", "failed", str(exc)))
    if docker_target.remote_target() is not None:
        try:
            remote_docker_files.remove_empty_project(project, str(install_dir))
            cleanup_steps.append(step("清理安装目录", "done", str(install_dir)))
        except HTTPException as exc:
            cleanup_steps.append(step("清理安装目录", "failed", str(exc.detail)))
    elif install_dir.exists():
        try:
            shutil.rmtree(install_dir)
            cleanup_steps.append(step("清理安装目录", "done", str(install_dir)))
        except OSError as exc:
            cleanup_steps.append(step("清理安装目录", "failed", str(exc)))
    return cleanup_steps


def _install_plan(dependency_summary: str = "等待安装检查") -> list[dict[str, Any]]:
    return [
        step("检查端口、依赖和应用登记", "done" if dependency_summary != "等待安装检查" else "pending", dependency_summary),
        step("创建独立网络和数据卷"),
        step("拉取镜像并启动容器"),
        step("执行健康检查"),
    ]


async def queue_app_install(
    session: AsyncSession,
    *,
    server_id: int,
    app_key: str,
    name: str,
    host_port: int,
    data_path: str = "",
    data_volume_name: str = "",
    environment: dict[str, str] | None = None,
    runtime_options: dict[str, Any] | None = None,
    mounts: list[dict[str, Any]] | None = None,
    expected_template_revision: str | None = None,
) -> dict[str, Any]:
    template = await get_template(session, app_key)
    if template.get("runtime", "docker") != "docker":
        raise HTTPException(status_code=400, detail="请使用 Compose 安装流程")
    if expected_template_revision and not hmac.compare_digest(expected_template_revision, template_revision(template)):
        raise HTTPException(status_code=409, detail="应用模板已变化，请刷新后重新安装")
    if not template_install_enabled(template):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="该应用当前不可安装")
    _install_environment(template, environment)
    options = _validate_runtime_options(runtime_options or {})
    _install_mounts(template, options, mounts)
    if host_port < 1024 or host_port > 65535:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="端口必须在 1024 到 65535 之间")
    if options["host_network"] and host_port != template["container_port"]:
        raise HTTPException(status_code=400, detail=f"宿主网络使用应用监听端口 {template['container_port']}")
    project = _project_name(app_key, secrets.token_hex(5))
    task = await create_task(
        session,
        title=f"安装 {template['name']}",
        task_type="app_install",
        source="marketplace",
        risk_level=template["risk_level"],
        server_id=server_id,
        status="queued",
        plan=_install_plan(),
    )
    task.result = {
        "app_key": app_key,
        "server_id": server_id,
        "name": name,
        "host_port": host_port,
        "data_path": data_path,
        "data_volume_name": data_volume_name,
        "project": project,
        "template_revision": template_revision(template),
    }
    session.add(task)
    await session.flush()
    await session.refresh(task)
    return {"task": task}


async def run_app_install_task(task_id: int, payload: dict[str, Any]) -> None:
    async with docker_target.request_scope():
        await _run_app_install_task(task_id, payload)


async def _run_app_install_task(task_id: int, payload: dict[str, Any]) -> None:
    async with SessionLocal() as session:
        task = await session.get(OpsTask, task_id)
        if task is None:
            return
        supplied_environment = payload.get("environment") if isinstance(payload.get("environment"), dict) else {}
        try:
            server = await session.get(Server, int(payload.get("server_id") or 0))
            if server is None:
                raise HTTPException(status_code=404, detail="目标服务器不存在")
            await docker_target.bind_target(session, server)
            await install_app(
                session,
                app_key=str(payload.get("app_key") or ""),
                server_id=int(payload.get("server_id") or 0),
                name=str(payload.get("name") or ""),
                host_port=int(payload.get("host_port") or 0),
                data_path=str(payload.get("data_path") or ""),
                data_volume_name=str(payload.get("data_volume_name") or ""),
                registry_config_dir=str(payload.get("registry_config_dir") or ""),
                environment=supplied_environment,
                runtime_options=payload.get("runtime_options") if isinstance(payload.get("runtime_options"), dict) else {},
                mounts=payload.get("mounts") if isinstance(payload.get("mounts"), list) else None,
                project=str((task.result or {}).get("project") or ""),
                expected_template_revision=str((task.result or {}).get("template_revision") or ""),
                task=task,
            )
        except HTTPException as exc:
            if task.status not in {"failed", "success"}:
                await set_task_state(session, task, status="failed", steps=task.steps, result={
                    "error": _redact_install_values(str(exc.detail), supplied_environment),
                })
        except Exception as exc:
            await set_task_state(session, task, status="failed", steps=task.steps, result={
                "error": _redact_install_values(str(exc), supplied_environment),
            })
        await session.commit()


async def install_app(
    session: AsyncSession,
    *,
    server_id: int,
    app_key: str,
    name: str,
    host_port: int,
    data_path: str = "",
    data_volume_name: str = "",
    registry_config_dir: str = "",
    environment: dict[str, str] | None = None,
    runtime_options: dict[str, Any] | None = None,
    mounts: list[dict[str, Any]] | None = None,
    project: str = "",
    expected_template_revision: str = "",
    task: OpsTask | None = None,
) -> dict[str, Any]:
    template = await get_template(session, app_key)
    if template.get("runtime", "docker") != "docker":
        raise HTTPException(status_code=400, detail="请使用 Compose 安装流程")
    if expected_template_revision and not hmac.compare_digest(expected_template_revision, template_revision(template)):
        raise HTTPException(status_code=409, detail="应用模板已变化，请重新发起安装")
    if server_id <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="请选择目标服务器")
    if not template_install_enabled(template):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="该应用当前不可安装")
    resolved_environment = _install_environment(template, environment)
    runtime_options = _validate_runtime_options(runtime_options or {})
    extra_mounts = _install_mounts(template, runtime_options, mounts)
    if host_port < 1024 or host_port > 65535:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="端口必须在 1024 到 65535 之间")
    if runtime_options["host_network"] and host_port != template["container_port"]:
        raise HTTPException(status_code=400, detail=f"宿主网络使用应用监听端口 {template['container_port']}")
    project = project or _project_name(app_key, secrets.token_hex(5))
    if not re.fullmatch(r"stackpilot-app-[a-z0-9][a-z0-9-]{0,100}", project):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="应用实例标识无效")
    container_name = _container_name(project)
    if task is not None:
        task.title = f"安装 {template['name']}"
        task.task_type = "app_install"
        task.source = "marketplace"
        task.risk_level = template["risk_level"]
        task.status = "running"
        task.plan = _install_plan()
        task.steps = []
        session.add(task)
        await session.flush()
    existing = await session.scalar(select(AppInstance).where(AppInstance.server_id == server_id, AppInstance.compose_project == project))
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="该应用已在 StackPilot 中登记")
    preflight_client = await run_in_threadpool(get_docker_client)
    if registry_config_dir:
        await run_in_threadpool(remote_docker_files.registry_operation, "check", registry_config_dir, template["image"])
    try:
        await run_in_threadpool(preflight_client.containers.get, container_name)
    except NotFound:
        pass
    else:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"容器 {container_name} 已存在，请先检查")
    if await run_in_threadpool(port_is_allocated, host_port):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"端口 {host_port} 已被 Docker 容器占用")
    volume_mounts = _volume_mounts(template, project, data_path, data_volume_name)
    await run_in_threadpool(app_advanced_config.check_mount_resources, preflight_client, extra_mounts)
    for mount in volume_mounts:
        try:
            await run_in_threadpool(preflight_client.volumes.get, mount["name"])
        except NotFound:
            continue
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"数据卷 {mount['name']} 已存在，请使用新的数据卷名称")
    network_name = f"{project}_network"
    try:
        await run_in_threadpool(preflight_client.networks.get, network_name)
    except NotFound:
        pass
    else:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"网络 {network_name} 已存在，请先检查")
    dependency_result = await run_in_threadpool(check_app_dependencies, template, host_port, project, volume_mounts)
    if dependency_result["status"] != "ok":
        failed = "；".join(item["detail"] for item in dependency_result["checks"] if item["status"] != "ok")
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"安装依赖检查未通过：{failed}")
    if docker_target.remote_target() is not None:
        install_dir = Path(await run_in_threadpool(remote_docker_files.create_empty_project, project))
    else:
        install_dir = Path(settings.managed_apps_dir) / project
        try:
            install_dir.mkdir(parents=True, exist_ok=False)
        except FileExistsError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"安装目录 {install_dir} 已存在，请先检查") from exc

    if task is None:
        task = await create_task(
            session,
            title=f"安装 {template['name']}",
            task_type="app_install",
            source="marketplace",
            risk_level=template["risk_level"],
            server_id=server_id,
            status="running",
            plan=_install_plan(dependency_result["summary"]),
        )
        await session.flush()
    else:
        task.plan = _install_plan(dependency_result["summary"])
        session.add(task)
        await session.flush()

    steps = [step("检查端口、依赖和应用登记", "done", dependency_result["summary"])]
    client: docker.DockerClient | None = None
    try:
        client = await run_in_threadpool(get_docker_client)
        labels = {
            "stackpilot.managed": "true",
            "stackpilot.app_key": app_key,
            "stackpilot.runtime": "docker",
            "com.docker.compose.project": project,
            "com.docker.compose.service": "app",
        }
        try:
            await run_in_threadpool(client.networks.get, network_name)
        except NotFound:
            network = await run_in_threadpool(client.networks.create, network_name, driver="bridge", labels=labels)
        else:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"网络 {network_name} 已存在，请先检查")
        steps.append(step("创建独立网络", "done", network.name))

        docker_volumes = []
        for mount in volume_mounts:
            try:
                await run_in_threadpool(client.volumes.get, mount["name"])
            except NotFound:
                volume = await run_in_threadpool(client.volumes.create, name=mount["name"], labels=labels)
                volume_labels = (volume.attrs or {}).get("Labels") or {}
                if volume_labels.get("com.docker.compose.project") != project or volume_labels.get("stackpilot.managed") != "true":
                    raise HTTPException(status_code=409, detail=f"数据卷 {mount['name']} 已被其他资源占用")
            else:
                raise HTTPException(status_code=409, detail=f"数据卷 {mount['name']} 已存在，请使用新的数据卷名称")
            docker_volumes.append(volume)
        steps.append(step("创建独立数据卷", "done", "、".join(volume.name for volume in docker_volumes) or "无需数据卷"))

        await run_in_threadpool(remote_docker_files.pull_image, client, template["image"], registry_config_dir)
        steps.append(step("拉取镜像", "done", template["image"]))

        try:
            old_container = await run_in_threadpool(client.containers.get, container_name)
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"容器 {container_name} 已存在")
        except NotFound:
            pass

        volumes = {volume.name: {"bind": mount["path"], "mode": "rw"} for volume, mount in zip(docker_volumes, volume_mounts)}
        environment = resolved_environment
        container = await run_in_threadpool(
            client.containers.run,
            template["image"],
            detach=True,
            name=container_name,
            labels=labels,
            ports=None if runtime_options["host_network"] else {f"{template['container_port']}/tcp": host_port},
            volumes=volumes,
            mounts=[
                docker.types.Mount(
                    target=mount["destination"], source=mount["source"], type=mount["type"],
                    read_only=mount["read_only"],
                )
                for mount in extra_mounts
            ],
            environment=environment or None,
            network="host" if runtime_options["host_network"] else network.name,
            pid_mode="host" if runtime_options["host_pid"] else None,
            restart_policy={"Name": "unless-stopped"},
        )
        steps.append(step("启动容器", "done", container.name))

        target = docker_target.remote_target()
        public_host = str(target.runner.server.host) if target is not None else settings.public_host
        if ":" in public_host and not public_host.startswith("["):
            public_host = f"[{public_host}]"
        access_url = f"http://{public_host}:{host_port}"
        health_detail = await _wait_for_http(access_url)
        steps.append(step("执行健康检查", "done", health_detail))

        instance = AppInstance(
            server_id=server_id,
            app_key=app_key,
            name=name or template["name"],
            version=template["version"],
            compose_project=project,
            install_path=str(install_dir),
            status="running",
            url=access_url,
            container_name=container.name,
            host_port=host_port,
            config={
                "image": template["image"],
                **({"registry_config_dir": registry_config_dir} if registry_config_dir else {}),
                "runtime": "docker",
                "management": "managed",
                "network": network.name,
                "bridge_network": {
                    "mode": network.name,
                    "bindings": {f"{template['container_port']}/tcp": [{"HostIp": "", "HostPort": str(template["default_port"])}]},
                    "endpoints": {network.name: {}},
                } if runtime_options["host_network"] else None,
                "volume": docker_volumes[0].name if docker_volumes else "",
                "volumes": [volume.name for volume in docker_volumes],
                "data_path": volume_mounts[0]["path"] if volume_mounts else "",
                "environment": {
                    key: value for key, value in environment.items()
                    if app_instance_config.public_environment_value(key, value)
                    and key not in {str(field["key"]) for field in template.get("environment_fields") or []}
                },
                "dependency_check": dependency_result,
            },
        )
        session.add(instance)
        await session.flush()
        await session.refresh(instance)
        await set_task_state(
            session,
            task,
            status="success",
            steps=steps,
            result={
                "instance_id": instance.id,
                "url": access_url,
                "container": await run_in_threadpool(summarize_container, container),
            },
        )
        return {"task": task, "instance": instance, "url": access_url}
    except HTTPException as exc:
        detail = _redact_install_values(str(exc.detail), resolved_environment)
        steps.append(step("安装失败", "failed", detail))
        steps.extend(await run_in_threadpool(
            _cleanup_failed_install_artifacts, client, app_key=app_key, project=project,
            container_name=container_name, install_dir=install_dir,
        ))
        await set_task_state(session, task, status="failed", steps=steps, result={"error": detail})
        raise HTTPException(status_code=exc.status_code, detail=detail) from exc
    except (DockerException, APIError, httpx.HTTPError) as exc:
        log_tail = _redact_install_values(
            await run_in_threadpool(_container_log_tail, client, container_name), resolved_environment,
        )
        safe_error = _redact_install_values(str(exc), resolved_environment)
        failure_detail = _install_failure_detail(Exception(safe_error), log_tail)
        steps.append(step("安装失败", "failed", failure_detail))
        cleanup_steps = await run_in_threadpool(
            _cleanup_failed_install_artifacts,
            client,
            app_key=app_key,
            project=project,
            container_name=container_name,
            install_dir=install_dir,
        )
        steps.extend(cleanup_steps)
        await set_task_state(session, task, status="failed", steps=steps, result={"error": failure_detail, "container_log_tail": log_tail})
        cleanup_detail = "；已清理未完成容器，可重新安装" if any(item["label"] == "清理未完成容器" and item["status"] == "done" for item in cleanup_steps) else ""
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"安装失败：{failure_detail}{cleanup_detail}") from exc


def _image_with_version(image: str, version: str) -> str:
    if not IMAGE_TAG_PATTERN.fullmatch(version):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="镜像版本格式无效")
    repository = image.split("@", 1)[0]
    last_slash = repository.rfind("/")
    last_colon = repository.rfind(":")
    if last_colon > last_slash:
        repository = repository[:last_colon]
    return f"{repository}:{version}"


async def update_instance(
    session: AsyncSession, instance: AppInstance, *, version: str | None = None,
    registry_config_dir: str | None = None,
) -> dict[str, Any]:
    config = dict(instance.config or {})
    current_image = str(config.get("image") or "")
    if not current_image:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="应用实例缺少镜像信息")
    target_version = version.strip() if version else ""
    image = _image_with_version(current_image, target_version) if target_version else current_image
    registry_dir = str(config.get("registry_config_dir") or "") if registry_config_dir is None else registry_config_dir.strip()
    task = await create_task(
        session,
        title=f"更新 {instance.name}" + (f" 至 {target_version}" if target_version else ""),
        task_type="app_update",
        source="marketplace",
        risk_level="medium",
        server_id=instance.server_id,
        status="running",
        plan=[
            step("拉取应用镜像"),
            step("重建应用容器"),
            step("执行健康检查"),
        ],
    )
    await session.flush()
    steps: list[dict[str, Any]] = []
    try:
        original = await run_in_threadpool(app_instance_config.configuration, instance)
        client = await run_in_threadpool(get_docker_client)
        await run_in_threadpool(remote_docker_files.pull_image, client, image, registry_dir)
        steps.append(step("拉取应用镜像", "done", image))
        container = await run_in_threadpool(app_instance_config.recreate_with_image, instance, image, original["revision"])
        steps.append(step("重建应用容器", "done", container.name))
        health_detail = "容器未运行，未执行健康检查" if not original["running"] else "未配置访问入口"
        if original["running"] and instance.url:
            health_detail = await _wait_for_http(instance.url)
        steps.append(step("执行健康检查", "done", health_detail))
        instance.status = "running" if original["running"] else "exited"
        if registry_dir:
            config["registry_config_dir"] = registry_dir
        else:
            config.pop("registry_config_dir", None)
        instance.config = {**config, "image": image}
        if target_version:
            instance.version = target_version
        session.add(instance)
        await session.flush()
        await set_task_state(
            session,
            task,
            status="success",
            steps=steps,
            result={"instance_id": instance.id, "url": instance.url, "container": await run_in_threadpool(summarize_container, container)},
        )
        return {"task": task, "instance": instance}
    except HTTPException as exc:
        await set_task_state(session, task, status="failed", steps=steps, result={"error": str(exc.detail)})
        raise
    except (DockerException, APIError, httpx.HTTPError) as exc:
        steps.append(step("更新失败", "failed", str(exc)))
        await set_task_state(session, task, status="failed", steps=steps, result={"error": str(exc)})
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"更新失败：{exc}") from exc


async def uninstall_instance(
    session: AsyncSession,
    instance: AppInstance,
    *,
    delete_data: bool = False,
    volumes: list[dict[str, str]] | None = None,
    binds: list[dict[str, str]] | None = None,
    expected_container_id: str | None = None,
) -> dict[str, Any]:
    if delete_data:
        raise HTTPException(status_code=400, detail="请选择需要删除的具体数据卷或挂载路径")
    volumes = volumes or []
    binds = binds or []
    task = await create_task(
        session,
        title=f"卸载 {instance.name}",
        task_type="app_uninstall",
        source="marketplace",
        risk_level="high" if volumes or binds else "medium",
        server_id=instance.server_id,
        status="running",
        plan=[
            step("停止并删除应用容器"),
            step("删除独立网络"),
            step("处理所选存储"),
            step("清理应用项目索引"),
            step("移除应用登记"),
        ],
    )
    await session.flush()
    steps: list[dict[str, Any]] = []
    try:
        client = await run_in_threadpool(get_docker_client)
        config = instance.config or {}
        selected_storage: dict[str, Any] = {"volumes": [], "binds": []}
        if expected_container_id is not None or volumes or binds:
            storage = await run_in_threadpool(app_instance_storage.preview, instance, client)
            if expected_container_id is not None and storage["container_id"] != expected_container_id:
                raise HTTPException(status_code=409, detail="应用容器已发生变化，请重新打开卸载窗口")
            selected_storage = compose_storage_service.validate_storage_selection(storage, volumes, binds)
        container = await run_in_threadpool(app_instance_storage.owned_container, instance, client)
        actual_container_id = str(container.id) if container else ""
        if expected_container_id is not None and actual_container_id != expected_container_id:
            raise HTTPException(status_code=409, detail="应用容器已发生变化，请重新打开卸载窗口")
        if container:
            await run_in_threadpool(container.remove, force=True)
            steps.append(step("停止并删除应用容器", "done", instance.container_name))
        else:
            steps.append(step("停止并删除应用容器", "done", "容器已不存在"))
        errors: list[dict[str, str]] = []
        network_name = str(config.get("network") or "")
        if network_name:
            try:
                network = await run_in_threadpool(client.networks.get, network_name)
                labels = (network.attrs or {}).get("Labels") or {}
                if (
                    labels.get("stackpilot.managed") != "true"
                    or labels.get("stackpilot.app_key") != instance.app_key
                    or labels.get("com.docker.compose.project") != instance.compose_project
                ):
                    errors.append({"type": "网络", "name": network_name, "message": "网络归属无法确认，已保留"})
                else:
                    await run_in_threadpool(network.remove)
                    steps.append(step("删除独立网络", "done", network_name))
            except NotFound:
                steps.append(step("删除独立网络", "done", "网络已不存在"))
            except DockerException as exc:
                errors.append({"type": "网络", "name": network_name, "message": str(exc)})
        storage_result = await run_in_threadpool(
            compose_storage_service.delete_selected_storage, client, settings.host_root_dir, selected_storage
        )
        errors.extend(storage_result["errors"])
        deleted = storage_result["volumes_deleted"] + storage_result["binds_deleted"]
        steps.append(step("处理所选存储", "done" if not storage_result["errors"] else "failed", "、".join(deleted) or "保留全部数据"))
        if docker_target.remote_target() is not None:
            if instance.install_path:
                try:
                    await run_in_threadpool(remote_docker_files.remove_empty_project, instance.compose_project, instance.install_path)
                except HTTPException as exc:
                    errors.append({"type": "安装目录", "name": instance.install_path, "message": str(exc.detail)})
        else:
            install_path = Path(instance.install_path)
            expected_path = Path(settings.managed_apps_dir) / instance.compose_project
            if instance.install_path and install_path.resolve() == expected_path.resolve() and not install_path.is_symlink():
                if install_path.exists():
                    try:
                        await run_in_threadpool(shutil.rmtree, install_path)
                    except OSError as exc:
                        errors.append({"type": "安装目录", "name": instance.install_path, "message": str(exc)})
            elif instance.install_path:
                errors.append({"type": "安装目录", "name": instance.install_path, "message": "目录归属无法确认，已保留"})
            try:
                await run_in_threadpool(hide_compose_project_from_catalog, instance.compose_project)
                steps.append(step("清理应用项目索引", "done", instance.compose_project))
            except (DockerException, HTTPException, OSError) as exc:
                message = str(getattr(exc, "detail", exc))
                errors.append({"type": "项目索引", "name": instance.compose_project, "message": message})
                steps.append(step("清理应用项目索引", "failed", message))
        instance_id = instance.id
        await session.delete(instance)
        await session.flush()
        await set_task_state(
            session,
            task,
            status="failed" if errors else "success",
            steps=[*steps, step("移除应用登记", "done", str(instance_id))],
            result={"instance_id": instance_id, **storage_result, "errors": errors},
        )
        return {"task": task}
    except HTTPException as exc:
        await set_task_state(session, task, status="failed", steps=steps, result={"error": str(exc.detail)})
        raise
    except (DockerException, APIError, OSError) as exc:
        steps.append(step("卸载失败", "failed", str(exc)))
        await set_task_state(session, task, status="failed", steps=steps, result={"error": str(exc)})
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"卸载失败：{exc}") from exc


def _container_labels(container: Any) -> dict[str, str]:
    attrs = getattr(container, "attrs", {}) or {}
    return attrs.get("Config", {}).get("Labels") or attrs.get("Labels") or {}


async def _wait_for_http(url: str) -> str:
    deadline = time.monotonic() + 45
    last_error = ""
    while time.monotonic() < deadline:
        try:
            async with httpx.AsyncClient(timeout=3.0, follow_redirects=True) as client:
                response = await client.get(url)
                if response.status_code < 500:
                    return f"HTTP {response.status_code}"
                last_error = f"HTTP {response.status_code}"
        except httpx.HTTPError as exc:
            last_error = str(exc)
        await asyncio.sleep(2)
    raise httpx.HTTPError(last_error or "健康检查超时")


def inspect_instance(
    instance: AppInstance,
    *,
    compose_projects: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    container_payload = None
    status_value = instance.status
    associated_project = None
    if (instance.config or {}).get("runtime") == "compose":
        projects = compose_projects if compose_projects is not None else list_compose_projects()
        associated_project = next(
            (project for project in projects if project["name"] == instance.compose_project), None
        )
        if associated_project is None:
            status_value = "failed" if instance.status == "failed" else "missing"
        elif associated_project["running_count"] and associated_project["running_count"] == associated_project["container_count"]:
            status_value = "running"
        elif associated_project["running_count"]:
            status_value = "partial"
        else:
            status_value = "exited"
    elif instance.container_name:
        client = get_docker_client()
        try:
            config = instance.config or {}
            identifier = config.get("container_id") if config.get("management") == "associated" else instance.container_name
            if not identifier:
                raise HTTPException(status_code=409, detail="仅关联实例缺少原容器标识")
            container_payload = summarize_container(client.containers.get(identifier))
            status_value = "running" if container_payload["status"] == "running" else container_payload["status"]
        except NotFound:
            status_value = "missing"
    public_config = dict(instance.config or {})
    if isinstance(public_config.get("environment"), dict):
        public_config["environment"] = {
            key: value if app_instance_config.public_environment_value(key, str(value)) else None
            for key, value in public_config["environment"].items()
        }
    return {
        "id": instance.id,
        "server_id": instance.server_id,
        "app_key": instance.app_key,
        "name": instance.name,
        "version": instance.version,
        "compose_project": instance.compose_project,
        "install_path": instance.install_path,
        "status": status_value,
        "url": instance.url,
        "access_url": instance.access_url,
        "container_name": instance.container_name,
        "host_port": instance.host_port,
        "config": public_config,
        "container": container_payload,
        "compose": associated_project,
        "created_at": instance.created_at,
        "updated_at": instance.updated_at,
    }


async def install_recommendation(session: AsyncSession, app_key: str) -> dict[str, Any]:
    template = await get_template(session, app_key)
    if template.get("runtime", "docker") != "docker":
        raise HTTPException(status_code=400, detail="请使用 Compose 安装流程")
    if not template_install_enabled(template):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="该应用当前不可安装")
    project = _project_name(app_key)
    recommended_port = next_available_port(int(template["default_port"]))
    while tcp_port_is_listening(recommended_port):
        if recommended_port >= 65535:
            raise HTTPException(status_code=409, detail="没有可用端口")
        recommended_port = next_available_port(recommended_port + 1)
    volume_mounts = _volume_mounts(template, project, "", "")
    checks = check_app_dependencies(template, recommended_port, project, volume_mounts)
    for check in checks["checks"]:
        if check["name"] == "数据卷":
            check["detail"] = f"将创建独立数据卷 → {check['detail'].split(' -> ', 1)[-1]}"
    return {
        "app_key": app_key,
        "recommended_port": recommended_port,
        "data_paths": _template_volume_paths(template),
        "primary_data_path": volume_mounts[0]["path"] if volume_mounts else "",
        "volume_name": "",
        "checks": checks,
    }


def check_app_dependencies(template: dict[str, Any], host_port: int, project: str, volume_mounts: list[dict[str, str]]) -> dict[str, Any]:
    checks = []
    docker_available = False
    try:
        client = get_docker_client()
        client.ping()
        docker_available = True
        checks.append({"name": "Docker", "status": "ok", "detail": "Docker 可用"})
    except HTTPException as exc:
        checks.append({"name": "Docker", "status": "failed", "detail": str(exc.detail)})
    port_used = (port_is_allocated(host_port) or tcp_port_is_listening(host_port)) if docker_available else False
    checks.append(
        {
            "name": "端口",
            "status": "failed" if port_used or not docker_available else "ok",
            "detail": f"{host_port} {'已占用' if port_used else '未发现监听'}" if docker_available else "Docker 不可用，无法检查端口",
        }
    )
    checks.append({"name": "镜像", "status": "ok" if template.get("image") else "failed", "detail": str(template.get("image") or "")})
    for mount in volume_mounts:
        checks.append(
            {
                "name": "数据卷",
                "status": "ok" if _valid_volume_name(mount["name"]) else "failed",
                "detail": f"{mount['name']} -> {mount['path']}",
            }
        )
    failed = [item for item in checks if item["status"] != "ok"]
    return {
        "status": "failed" if failed else "ok",
        "summary": f"{len(checks) - len(failed)}/{len(checks)} 项通过",
        "checks": checks,
    }


def _template_volume_paths(template: dict[str, Any]) -> list[str]:
    return [str(item).strip() for item in template.get("volumes", []) if str(item).strip()]


def _install_mounts(
    template: dict[str, Any], options: dict[str, bool], mounts: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    _, converted = app_mounts.migrate_legacy_options(options, mounts or [])
    return app_mounts.validate_mounts(converted, occupied=_template_volume_paths(template))


def _volume_mounts(template: dict[str, Any], project: str, data_path: str, data_volume_name: str) -> list[dict[str, str]]:
    paths = _template_volume_paths(template)
    if len(set(paths)) != len(paths) or any(not path.startswith("/") or "\0" in path or ":" in path for path in paths):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="模板数据目录必须是互不重复的容器绝对路径")
    selected = data_path.strip() or (paths[0] if paths else "")
    if selected and selected not in paths:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="数据目录不在模板范围内")
    mounts = []
    for index, path in enumerate(paths):
        if path == selected:
            name = data_volume_name.strip() or f"{project}_data"
        else:
            suffix = path.strip("/").replace("/", "_").replace("-", "_") or str(index + 1)
            name = f"{project}_{suffix}_data"
        if not _valid_volume_name(name):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="数据卷名称无效")
        if any(item["name"] == name for item in mounts):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="模板数据卷名称重复，请修改数据目录")
        mounts.append({"name": name, "path": path})
    return mounts


def _valid_volume_name(name: str) -> bool:
    return bool(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{1,127}", name))
