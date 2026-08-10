from __future__ import annotations

import asyncio
import base64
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
from app.models import AppInstance, AppTemplateRecord, OpsTask
from app.services.docker_service import (
    get_docker_client,
    hide_compose_project_from_catalog,
    next_available_port,
    port_is_allocated,
    recreate_container_with_image,
    summarize_container,
)
from app.services.task_service import create_task, set_task_state, step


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
    return {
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
        "custom": True,
        "install_enabled": row.status == "enabled",
    }


async def list_templates(session: AsyncSession) -> list[dict[str, Any]]:
    rows = (await session.execute(select(AppTemplateRecord).order_by(AppTemplateRecord.name))).scalars().all()
    return [*APP_TEMPLATES, *[serialize_template_record(row) for row in rows]]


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
            return template
    record = await session.scalar(select(AppTemplateRecord).where(AppTemplateRecord.key == app_key))
    if record is not None:
        return serialize_template_record(record)
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="应用模板不存在")


def _project_name(app_key: str) -> str:
    return f"stackpilot-app-{app_key}"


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


def _remove_managed_app_container(client: docker.DockerClient, *, app_key: str, container_name: str) -> str | None:
    try:
        container = client.containers.get(container_name)
    except NotFound:
        return None
    labels = _container_labels(container)
    if labels.get("stackpilot.managed") != "true" or labels.get("stackpilot.app_key") != app_key:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"容器 {container_name} 已存在，且不属于当前应用")
    container.remove(force=True)
    return container_name


def _cleanup_failed_install_artifacts(client: docker.DockerClient | None, *, app_key: str, project: str, container_name: str, install_dir: Path) -> list[dict[str, Any]]:
    cleanup_steps: list[dict[str, Any]] = []
    if client is not None:
        try:
            removed_container = _remove_managed_app_container(client, app_key=app_key, container_name=container_name)
            if removed_container:
                cleanup_steps.append(step("清理未完成容器", "done", removed_container))
        except (DockerException, APIError, HTTPException) as exc:
            cleanup_steps.append(step("清理未完成容器", "failed", str(getattr(exc, "detail", exc))))
        try:
            network = client.networks.get(f"{project}_network")
            labels = getattr(network, "attrs", {}).get("Labels") or {}
            if labels.get("stackpilot.managed") == "true" and labels.get("stackpilot.app_key") == app_key:
                network.remove()
                cleanup_steps.append(step("清理未完成网络", "done", network.name))
        except NotFound:
            pass
        except (DockerException, APIError) as exc:
            cleanup_steps.append(step("清理未完成网络", "failed", str(exc)))
    if install_dir.exists():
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
) -> dict[str, Any]:
    template = await get_template(session, app_key)
    if not template_install_enabled(template):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="该应用当前不可安装")
    _install_environment(template, environment)
    if host_port < 1024 or host_port > 65535:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="端口必须在 1024 到 65535 之间")
    project = _project_name(app_key)
    existing = await session.scalar(select(AppInstance).where(AppInstance.compose_project == project))
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="该应用已在 StackPilot 中登记")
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
    }
    session.add(task)
    await session.flush()
    await session.refresh(task)
    return {"task": task}


async def run_app_install_task(task_id: int, payload: dict[str, Any]) -> None:
    async with SessionLocal() as session:
        task = await session.get(OpsTask, task_id)
        if task is None:
            return
        try:
            await install_app(
                session,
                app_key=str(payload.get("app_key") or ""),
                server_id=int(payload.get("server_id") or 0),
                name=str(payload.get("name") or ""),
                host_port=int(payload.get("host_port") or 0),
                data_path=str(payload.get("data_path") or ""),
                data_volume_name=str(payload.get("data_volume_name") or ""),
                environment=payload.get("environment") if isinstance(payload.get("environment"), dict) else {},
                task=task,
            )
        except HTTPException as exc:
            if task.status not in {"failed", "success"}:
                await set_task_state(session, task, status="failed", steps=task.steps, result={"error": str(exc.detail)})
        except Exception as exc:
            await set_task_state(session, task, status="failed", steps=task.steps, result={"error": str(exc)})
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
    environment: dict[str, str] | None = None,
    task: OpsTask | None = None,
) -> dict[str, Any]:
    template = await get_template(session, app_key)
    if server_id <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="请选择目标服务器")
    if not template_install_enabled(template):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="该应用当前不可安装")
    resolved_environment = _install_environment(template, environment)
    if host_port < 1024 or host_port > 65535:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="端口必须在 1024 到 65535 之间")
    project = _project_name(app_key)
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
    existing = await session.scalar(select(AppInstance).where(AppInstance.compose_project == project))
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="该应用已在 StackPilot 中登记")
    preflight_client = await run_in_threadpool(get_docker_client)
    removed_orphan = await run_in_threadpool(_remove_managed_app_container, preflight_client, app_key=app_key, container_name=container_name)
    if await run_in_threadpool(port_is_allocated, host_port):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"端口 {host_port} 已被 Docker 容器占用")
    volume_mounts = _volume_mounts(template, project, data_path, data_volume_name)
    dependency_result = check_app_dependencies(template, host_port, project, volume_mounts)
    if dependency_result["status"] != "ok":
        failed = "；".join(item["detail"] for item in dependency_result["checks"] if item["status"] != "ok")
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"安装依赖检查未通过：{failed}")
    install_dir = Path(settings.managed_apps_dir) / project
    compose_path = _write_compose_file(install_dir, template, project, host_port, volume_mounts, resolved_environment)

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
    if removed_orphan:
        steps.append(step("清理未登记旧容器", "done", removed_orphan))
    client: docker.DockerClient | None = None
    try:
        client = await run_in_threadpool(get_docker_client)
        labels = {
            "stackpilot.managed": "true",
            "stackpilot.app_key": app_key,
            "com.docker.compose.project": project,
            "com.docker.compose.service": "app",
        }
        network_name = f"{project}_network"
        try:
            network = await run_in_threadpool(client.networks.get, network_name)
        except NotFound:
            network = await run_in_threadpool(client.networks.create, network_name, driver="bridge", labels=labels)
        steps.append(step("创建独立网络", "done", network.name))

        docker_volumes = []
        for mount in volume_mounts:
            try:
                volume = await run_in_threadpool(client.volumes.get, mount["name"])
            except NotFound:
                volume = await run_in_threadpool(client.volumes.create, name=mount["name"], labels=labels)
            docker_volumes.append(volume)
        steps.append(step("创建独立数据卷", "done", "、".join(volume.name for volume in docker_volumes) or "无需数据卷"))

        await run_in_threadpool(client.images.pull, template["image"])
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
            ports={f"{template['container_port']}/tcp": host_port},
            volumes=volumes,
            environment=environment or None,
            network=network.name,
            restart_policy={"Name": "unless-stopped"},
        )
        steps.append(step("启动容器", "done", container.name))

        access_url = f"http://{settings.public_host}:{host_port}"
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
                "compose_file": str(compose_path),
                "network": network.name,
                "volume": docker_volumes[0].name if docker_volumes else "",
                "volumes": [volume.name for volume in docker_volumes],
                "data_path": volume_mounts[0]["path"] if volume_mounts else "",
                "environment": {key: value for key, value in environment.items() if key not in {str(field["key"]) for field in template.get("environment_fields") or []}},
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
    except HTTPException:
        await set_task_state(session, task, status="failed", steps=steps, result={"error": "安装被拒绝"})
        raise
    except (DockerException, APIError, httpx.HTTPError) as exc:
        log_tail = await run_in_threadpool(_container_log_tail, client, container_name)
        failure_detail = _install_failure_detail(exc, log_tail)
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


async def update_instance(session: AsyncSession, instance: AppInstance, *, version: str | None = None) -> dict[str, Any]:
    config = dict(instance.config or {})
    current_image = str(config.get("image") or "")
    if not current_image:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="应用实例缺少镜像信息")
    target_version = version.strip() if version else ""
    image = _image_with_version(current_image, target_version) if target_version else current_image
    task = await create_task(
        session,
        title=f"更新 {instance.name}" + (f" 至 {target_version}" if target_version else ""),
        task_type="app_update",
        source="marketplace",
        risk_level="medium",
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
        client = await run_in_threadpool(get_docker_client)
        await run_in_threadpool(client.images.pull, image)
        steps.append(step("拉取应用镜像", "done", image))
        if not instance.container_name:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="应用实例缺少容器信息")
        container = await run_in_threadpool(client.containers.get, instance.container_name)
        container = await run_in_threadpool(recreate_container_with_image, container, image, pull=False)
        steps.append(step("重建应用容器", "done", container.name))
        health_detail = "未配置访问入口"
        if instance.url:
            health_detail = await _wait_for_http(instance.url)
        steps.append(step("执行健康检查", "done", health_detail))
        instance.status = "running"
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
    except HTTPException:
        await set_task_state(session, task, status="failed", steps=steps, result={"error": "更新被拒绝"})
        raise
    except (DockerException, APIError, httpx.HTTPError) as exc:
        steps.append(step("更新失败", "failed", str(exc)))
        await set_task_state(session, task, status="failed", steps=steps, result={"error": str(exc)})
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"更新失败：{exc}") from exc


async def uninstall_instance(session: AsyncSession, instance: AppInstance, *, delete_data: bool) -> dict[str, Any]:
    task = await create_task(
        session,
        title=f"卸载 {instance.name}",
        task_type="app_uninstall",
        source="marketplace",
        risk_level="high" if delete_data else "medium",
        status="running",
        plan=[
            step("停止并删除应用容器"),
            step("删除独立网络"),
            step("处理应用数据卷"),
            step("清理应用项目索引"),
            step("移除应用登记"),
        ],
    )
    await session.flush()
    steps: list[dict[str, Any]] = []
    try:
        client = await run_in_threadpool(get_docker_client)
        config = instance.config or {}
        if instance.container_name:
            try:
                container = await run_in_threadpool(client.containers.get, instance.container_name)
                labels = _container_labels(container)
                if labels.get("stackpilot.managed") != "true" or labels.get("stackpilot.app_key") != instance.app_key:
                    raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="容器不属于当前 StackPilot 应用实例")
                await run_in_threadpool(container.remove, force=True)
                steps.append(step("停止并删除应用容器", "done", instance.container_name))
            except NotFound:
                steps.append(step("停止并删除应用容器", "done", "容器已不存在"))
        network_name = str(config.get("network") or "")
        if network_name:
            try:
                network = await run_in_threadpool(client.networks.get, network_name)
                await run_in_threadpool(network.remove)
                steps.append(step("删除独立网络", "done", network_name))
            except NotFound:
                steps.append(step("删除独立网络", "done", "网络已不存在"))
        volume_names = [str(item) for item in (config.get("volumes") or []) if str(item)]
        if not volume_names and config.get("volume"):
            volume_names = [str(config.get("volume"))]
        if volume_names and delete_data:
            removed = []
            for volume_name in volume_names:
                try:
                    volume = await run_in_threadpool(client.volumes.get, volume_name)
                    await run_in_threadpool(volume.remove, force=True)
                    removed.append(volume_name)
                except NotFound:
                    removed.append(f"{volume_name} 已不存在")
            steps.append(step("删除应用数据卷", "done", "、".join(removed)))
        elif volume_names:
            steps.append(step("保留应用数据卷", "done", "、".join(volume_names)))
        install_path = Path(instance.install_path)
        if install_path.exists():
            await run_in_threadpool(shutil.rmtree, install_path)
        await run_in_threadpool(hide_compose_project_from_catalog, instance.compose_project)
        steps.append(step("清理应用项目索引", "done", instance.compose_project))
        instance_id = instance.id
        await session.delete(instance)
        await session.flush()
        await set_task_state(
            session,
            task,
            status="success",
            steps=[*steps, step("移除应用登记", "done", str(instance_id))],
            result={"instance_id": instance_id, "deleted_data": delete_data},
        )
        return {"task": task}
    except HTTPException:
        await set_task_state(session, task, status="failed", steps=steps, result={"error": "卸载被拒绝"})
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


def inspect_instance(instance: AppInstance) -> dict[str, Any]:
    container_payload = None
    status_value = instance.status
    if instance.container_name:
        client = get_docker_client()
        try:
            container_payload = summarize_container(client.containers.get(instance.container_name))
            status_value = "running" if container_payload["status"] == "running" else container_payload["status"]
        except NotFound:
            status_value = "missing"
    return {
        "id": instance.id,
        "app_key": instance.app_key,
        "name": instance.name,
        "version": instance.version,
        "compose_project": instance.compose_project,
        "install_path": instance.install_path,
        "status": status_value,
        "url": instance.url,
        "container_name": instance.container_name,
        "host_port": instance.host_port,
        "config": instance.config,
        "container": container_payload,
        "created_at": instance.created_at,
        "updated_at": instance.updated_at,
    }


async def install_recommendation(session: AsyncSession, app_key: str) -> dict[str, Any]:
    template = await get_template(session, app_key)
    if not template_install_enabled(template):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="该应用当前不可安装")
    project = _project_name(app_key)
    recommended_port = next_available_port(int(template["default_port"]))
    volume_mounts = _volume_mounts(template, project, "", "")
    return {
        "app_key": app_key,
        "recommended_port": recommended_port,
        "data_paths": _template_volume_paths(template),
        "primary_data_path": volume_mounts[0]["path"] if volume_mounts else "",
        "volume_name": volume_mounts[0]["name"] if volume_mounts else "",
        "checks": check_app_dependencies(template, recommended_port, project, volume_mounts),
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
    port_used = port_is_allocated(host_port) if docker_available else False
    checks.append(
        {
            "name": "端口",
            "status": "failed" if port_used else "ok",
            "detail": f"{host_port} {'已占用' if port_used else '可用'}",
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
    return [str(item).strip() for item in (template.get("volumes") or ["/data"]) if str(item).strip()]


def _volume_mounts(template: dict[str, Any], project: str, data_path: str, data_volume_name: str) -> list[dict[str, str]]:
    paths = _template_volume_paths(template)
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
        mounts.append({"name": name, "path": path})
    return mounts


def _valid_volume_name(name: str) -> bool:
    return bool(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{1,127}", name))
