import asyncio
import hmac
import hashlib
import secrets

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from pydantic import BaseModel, field_validator
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.core.database import get_session
from app.core.deps import get_current_user, require_admin
from app.models import AppCatalogSource, AppInstance, AppTemplateRecord, ComposeTemplateRecord, OpsTask, Server
from app.services.runner_service import RunnerService, is_local_server
from app.services.target_service import TargetScope, capabilities_for_servers, capability_status, resolve_target_scope
from app.services.app_market import (
    get_template,
    inspect_instance,
    install_recommendation,
    list_templates,
    public_template,
    queue_app_install,
    run_app_install_task,
    serialize_template_record,
    serialize_compose_template_record,
    uninstall_instance,
    update_instance,
)
from app.services.backup_service import app_backup_scope, create_app_backup
from app.services.app_backup_lock import app_backup_lock
from app.services import app_backup_resources, app_catalog_sources, app_container_association, app_instance_config, app_instance_storage, app_mounts, app_systemd, compose_environment, compose_storage_service, compose_template, docker_target, managed_compose
from app.services.docker_service import get_docker_client, hide_compose_project_from_catalog, list_compose_projects, port_is_allocated
from app.services.host_ports import tcp_port_is_listening
from app.services.task_service import create_task, set_task_state, step
from app.services.zoraxy_service import normalize_http_url
from app.api.backups import serialize_backup
from app.api.marketplace_schemas import (
    AppAdvancedChanges,
    AppBackupRequest,
    AppConfigurationRequest,
    AppEnvironmentField,
    AppMountMapping,
    AppPortMapping,
    AppRestartPolicy,
    AppRuntimeOptions,
    AppSourceRequest,
    AppSourceSaveRequest,
    AppTemplateMount,
    AppTemplateRequest,
    AppTemplateUpdateRequest,
    AssociateComposeRequest,
    AssociateContainerRequest,
    AssociateServiceRequest,
    BackupResourceSelection,
    BindSelection,
    ComposeContextChangeRequest,
    ComposeContextRequest,
    ComposeContextSaveRequest,
    ComposeEnvironmentChangeRequest,
    ComposeInstallPreviewRequest,
    ComposeInstallRequest,
    ComposeInstanceActionRequest,
    ComposeInstanceUninstallRequest,
    ComposeRevisionRequest,
    ComposeTakeoverRequest,
    ComposeTemplateInstallRequest,
    ComposeTemplatePreviewRequest,
    ComposeTemplateRequest,
    ComposeTemplateUpdateRequest,
    InstallAppRequest,
    SystemServiceActionRequest,
    UninstallAppRequest,
    UpdateAppRequest,
    VolumeSelection,
)

router = APIRouter(prefix="/marketplace", tags=["marketplace"], dependencies=[Depends(get_current_user), Depends(docker_target.request_scope_dependency)])

MARKETPLACE_OPERATION_TYPES = ("app_install", "app_update", "app_uninstall", "app_service_action")
APP_INSTALL_TARGET_UNAVAILABLE = "当前目标不支持应用安装，请切换具备 Docker 能力的服务器或重新探测能力。"


async def _compose_install_target(session: AsyncSession, target_scope: TargetScope):
    resolution = await resolve_target_scope(session, target_scope, allow_multi=False)
    target = resolution.servers[0]
    capabilities = await capabilities_for_servers(session, [target.id])
    if capability_status(capabilities.get(target.id, {}), "docker") != "available":
        raise HTTPException(status_code=409, detail=APP_INSTALL_TARGET_UNAVAILABLE)
    if not is_local_server(target):
        await docker_target.bind_target(session, target)
    return target


def _managed_compose_instance(instance: AppInstance | None) -> AppInstance:
    if instance is None:
        raise HTTPException(status_code=404, detail="应用实例不存在")
    config = instance.config or {}
    if config.get("runtime") != "compose" or config.get("management") != "managed":
        raise HTTPException(status_code=409, detail="此实例不是 StackPilot 管理的 Compose 应用")
    return instance


async def _local_managed_compose_instance(session: AsyncSession, instance_id: int) -> AppInstance:
    instance = _managed_compose_instance(await session.get(AppInstance, instance_id))
    server = await session.get(Server, instance.server_id)
    if server is None:
        raise HTTPException(status_code=409, detail=APP_INSTALL_TARGET_UNAVAILABLE)
    if not is_local_server(server):
        await docker_target.bind_target(session, server)
    return instance


@router.post("/compose/preview", dependencies=[Depends(require_admin)])
async def preview_compose_install(payload: ComposeInstallPreviewRequest, session: AsyncSession = Depends(get_session)):
    await _compose_install_target(session, payload.target_scope)
    project = f"stackpilot-compose-{secrets.token_hex(10)}"
    result = await run_in_threadpool(managed_compose.preview, project, payload.context.model_dump())
    await run_in_threadpool(managed_compose.check_install_ports, result)
    return result


@router.post("/compose/install", dependencies=[Depends(require_admin)])
async def install_compose_app(payload: ComposeInstallRequest, session: AsyncSession = Depends(get_session)):
    target = await _compose_install_target(session, payload.target_scope)
    if not payload.name.strip():
        raise HTTPException(status_code=400, detail="实例名称不能为空")
    if not managed_compose.PROJECT_PATTERN.fullmatch(payload.project):
        raise HTTPException(status_code=400, detail="安装项目标识无效，请重新预览")
    result = await run_in_threadpool(managed_compose.preview, payload.project, payload.context.model_dump())
    await run_in_threadpool(managed_compose.check_install_ports, result)
    if not hmac.compare_digest(result["revision"], payload.revision):
        raise HTTPException(status_code=409, detail="Compose 配置已变化，请重新预览")
    if not hmac.compare_digest(result["runtime_revision"], payload.runtime_revision):
        raise HTTPException(status_code=409, detail="Compose 运行资源已变化，请重新预览")
    if await session.scalar(select(AppInstance).where(AppInstance.server_id == target.id, AppInstance.compose_project == payload.project)):
        raise HTTPException(status_code=409, detail="Compose 项目标识已被使用，请重新预览")
    client = await run_in_threadpool(get_docker_client)
    if await run_in_threadpool(client.containers.list, all=True, filters={"label": f"com.docker.compose.project={payload.project}"}):
        raise HTTPException(status_code=409, detail="Compose 项目标识已被使用，请重新预览")
    if await run_in_threadpool(client.networks.list, filters={"label": f"com.docker.compose.project={payload.project}"}):
        raise HTTPException(status_code=409, detail="Compose 项目标识已被现有网络使用，请重新预览")
    if await run_in_threadpool(client.volumes.list, filters={"label": f"com.docker.compose.project={payload.project}"}):
        raise HTTPException(status_code=409, detail="Compose 项目标识已被现有数据卷使用，请重新预览")
    instance = AppInstance(
        server_id=target.id, app_key="compose-project", name=payload.name.strip(), version="",
        compose_project=payload.project, install_path=result["context"]["working_dir"],
        status="installing", container_name=None, host_port=None, url=None,
        config={"runtime": "compose", "management": "managed", "compose_context": result["context"], "compose_revision": result["revision"], "compose_services": result["services"], "compose_volumes": result["volumes"], "compose_networks": result["networks"]},
    )
    session.add(instance)
    await session.flush()
    await session.refresh(instance)
    await session.commit()
    try:
        await run_in_threadpool(managed_compose.action, instance, "up", payload.revision, payload.runtime_revision)
        instance.status = "running"
        error = ""
    except HTTPException as exc:
        instance.status = "failed"
        error = str(exc.detail)
    except Exception:
        instance.status = "failed"
        error = "Compose 执行环境发生错误，请检查项目资源后重试"
    session.add(instance)
    await session.flush()
    return {"instance_id": instance.id, "status": instance.status, "error": error}


async def _checked_compose_template(session: AsyncSession, payload: ComposeTemplatePreviewRequest) -> dict:
    template = await get_template(session, payload.app_key)
    if template.get("runtime") != "compose" or not template.get("install_enabled"):
        raise HTTPException(status_code=400, detail="该模板不能作为 Compose 应用安装")
    if not hmac.compare_digest(str(template.get("template_revision") or ""), payload.template_revision):
        raise HTTPException(status_code=409, detail="应用模板已变化，请刷新后重新安装")
    return template


def _preview_template_install(project: str, template: dict, payload: ComposeTemplatePreviewRequest) -> dict:
    with compose_template.staged(project, template, payload.environment, payload.profiles) as (context, _, secrets):
        return compose_template.preview(project, context, secrets)


@router.post("/compose/templates/preview", dependencies=[Depends(require_admin)])
async def preview_compose_template_install(payload: ComposeTemplatePreviewRequest, session: AsyncSession = Depends(get_session)):
    await _compose_install_target(session, payload.target_scope)
    template = await _checked_compose_template(session, payload)
    project = f"stackpilot-compose-{secrets.token_hex(10)}"
    return await run_in_threadpool(_preview_template_install, project, template, payload)


@router.post("/compose/templates/install", dependencies=[Depends(require_admin)])
async def install_compose_template(payload: ComposeTemplateInstallRequest, session: AsyncSession = Depends(get_session)):
    target = await _compose_install_target(session, payload.target_scope)
    template = await _checked_compose_template(session, payload)
    if not payload.name.strip():
        raise HTTPException(status_code=400, detail="实例名称不能为空")
    if await session.scalar(select(AppInstance).where(AppInstance.server_id == target.id, AppInstance.compose_project == payload.project)):
        raise HTTPException(status_code=409, detail="Compose 项目标识已被使用，请重新预览")
    with compose_template.staged(payload.project, template, payload.environment, payload.profiles) as (context, keep, secrets_values):
        result = await run_in_threadpool(compose_template.preview, payload.project, context, secrets_values)
        if not hmac.compare_digest(result["revision"], payload.revision):
            raise HTTPException(status_code=409, detail="Compose 配置已变化，请重新预览")
        if not hmac.compare_digest(result["runtime_revision"], payload.runtime_revision):
            raise HTTPException(status_code=409, detail="Compose 运行资源已变化，请重新预览")
        instance = AppInstance(
            server_id=target.id, app_key=payload.app_key, name=payload.name.strip(), version=template["version"],
            compose_project=payload.project, install_path=result["context"]["working_dir"],
            status="installing", container_name=None, host_port=None, url=None,
            config={
                "runtime": "compose", "management": "managed", "compose_context": result["context"],
                "compose_revision": result["revision"], "compose_services": result["services"],
                "compose_volumes": result["volumes"], "compose_networks": result["networks"],
                "template_revision": payload.template_revision,
            },
        )
        session.add(instance)
        await session.flush()
        await session.refresh(instance)
        await session.commit()
        keep["value"] = True
        try:
            await run_in_threadpool(managed_compose.action, instance, "up", payload.revision, payload.runtime_revision)
            instance.status = "running"
            error = ""
        except HTTPException as exc:
            instance.status = "failed"
            error = str(exc.detail)
            for secret in sorted(secrets_values, key=len, reverse=True):
                error = error.replace(secret, "<redacted>")
        except Exception:
            instance.status = "failed"
            error = "Compose 执行环境发生错误，请检查项目资源后重试"
        session.add(instance)
        await session.flush()
        return {"instance_id": instance.id, "status": instance.status, "error": error}


async def _local_associated_compose_instance(session: AsyncSession, instance_id: int) -> AppInstance:
    instance = await session.get(AppInstance, instance_id)
    if instance is None:
        raise HTTPException(status_code=404, detail="应用实例不存在")
    config = instance.config or {}
    if config.get("runtime") != "compose" or config.get("management") != "associated":
        raise HTTPException(status_code=409, detail="只有仅关联的 Compose 项目可以接管")
    server = await session.get(Server, instance.server_id)
    if server is None:
        raise HTTPException(status_code=409, detail=APP_INSTALL_TARGET_UNAVAILABLE)
    if not is_local_server(server):
        await docker_target.bind_target(session, server)
    return instance


@router.post("/instances/{instance_id}/compose/takeover/preview", dependencies=[Depends(require_admin)])
async def preview_compose_takeover(
    instance_id: int, payload: ComposeContextRequest, session: AsyncSession = Depends(get_session),
):
    instance = await _local_associated_compose_instance(session, instance_id)
    return await run_in_threadpool(managed_compose.takeover_preview, instance, payload.model_dump())


@router.post("/instances/{instance_id}/compose/takeover", dependencies=[Depends(require_admin)])
async def take_over_compose(
    instance_id: int, payload: ComposeTakeoverRequest, session: AsyncSession = Depends(get_session),
):
    instance = await _local_associated_compose_instance(session, instance_id)
    result = await run_in_threadpool(managed_compose.takeover_preview, instance, payload.context.model_dump())
    if not hmac.compare_digest(result["revision"], payload.revision):
        raise HTTPException(status_code=409, detail="Compose 配置已变化，请重新预览")
    if not hmac.compare_digest(result["runtime_revision"], payload.runtime_revision):
        raise HTTPException(status_code=409, detail="Compose 运行资源已变化，请重新预览")
    instance.install_path = result["context"]["working_dir"]
    instance.config = {
        **(instance.config or {}), "management": "managed", "compose_context": result["context"],
        "compose_revision": result["revision"], "compose_services": result["services"],
        "compose_volumes": result["volumes"], "compose_networks": result["networks"],
    }
    session.add(instance)
    await session.flush()
    return {"instance_id": instance.id, "management": "managed"}


@router.get("/instances/{instance_id}/compose", dependencies=[Depends(require_admin)])
async def preview_compose_instance(instance_id: int, session: AsyncSession = Depends(get_session)):
    instance = await _local_managed_compose_instance(session, instance_id)
    result = await run_in_threadpool(managed_compose.preview, instance.compose_project, (instance.config or {}).get("compose_context") or {})
    result["drift"] = not hmac.compare_digest(result["revision"], str((instance.config or {}).get("compose_revision") or ""))
    result["previous_services"] = (instance.config or {}).get("compose_services") or []
    result["previous_volumes"] = (instance.config or {}).get("compose_volumes") or []
    result["previous_networks"] = (instance.config or {}).get("compose_networks") or []
    return result


@router.put("/instances/{instance_id}/compose/configuration", dependencies=[Depends(require_admin)])
async def accept_compose_configuration(instance_id: int, payload: ComposeRevisionRequest, session: AsyncSession = Depends(get_session)):
    instance = await _local_managed_compose_instance(session, instance_id)
    result = await run_in_threadpool(managed_compose.preview, instance.compose_project, (instance.config or {}).get("compose_context") or {})
    if not hmac.compare_digest(result["revision"], payload.revision):
        raise HTTPException(status_code=409, detail="Compose 配置已再次变化，请重新检查")
    instance.config = {**instance.config, "compose_revision": result["revision"], "compose_services": result["services"], "compose_volumes": result["volumes"], "compose_networks": result["networks"]}
    session.add(instance)
    await session.flush()
    return {"instance_id": instance.id, "revision": result["revision"]}


async def _checked_compose_revision(instance: AppInstance, base_revision: str, runtime_revision: str) -> dict:
    current = await run_in_threadpool(managed_compose.preview, instance.compose_project, (instance.config or {}).get("compose_context") or {})
    if not hmac.compare_digest(current["revision"], str((instance.config or {}).get("compose_revision") or "")):
        raise HTTPException(status_code=409, detail="当前 Compose 配置已变化，请先确认当前配置")
    if not hmac.compare_digest(current["revision"], base_revision):
        raise HTTPException(status_code=409, detail="当前 Compose 配置已变化，请重新检查")
    if not hmac.compare_digest(current["runtime_revision"], runtime_revision):
        raise HTTPException(status_code=409, detail="Compose 运行资源已变化，请重新检查")
    return current


async def _preview_compose_context_change(instance: AppInstance, payload: ComposeContextChangeRequest) -> dict:
    await _checked_compose_revision(instance, payload.base_revision, payload.runtime_revision)
    proposed = await run_in_threadpool(managed_compose.preview, instance.compose_project, payload.context.model_dump())
    if not hmac.compare_digest(proposed["runtime_revision"], payload.runtime_revision):
        raise HTTPException(status_code=409, detail="Compose 运行资源已变化，请重新检查")
    return proposed


@router.post("/instances/{instance_id}/compose/context/preview", dependencies=[Depends(require_admin)])
async def preview_compose_context_change(instance_id: int, payload: ComposeContextChangeRequest, session: AsyncSession = Depends(get_session)):
    instance = await _local_managed_compose_instance(session, instance_id)
    return await _preview_compose_context_change(instance, payload)


@router.put("/instances/{instance_id}/compose/context", dependencies=[Depends(require_admin)])
async def save_compose_context_change(instance_id: int, payload: ComposeContextSaveRequest, session: AsyncSession = Depends(get_session)):
    instance = await _local_managed_compose_instance(session, instance_id)
    result = await _preview_compose_context_change(instance, payload)
    if not hmac.compare_digest(result["revision"], payload.revision):
        raise HTTPException(status_code=409, detail="新的 Compose 配置已变化，请重新预览")
    instance.install_path = result["context"]["working_dir"]
    instance.config = {
        **(instance.config or {}), "compose_context": result["context"], "compose_revision": result["revision"],
        "compose_services": result["services"], "compose_volumes": result["volumes"], "compose_networks": result["networks"],
    }
    session.add(instance)
    await session.flush()
    return {"instance_id": instance.id, "revision": result["revision"]}


@router.get("/instances/{instance_id}/compose/environment", dependencies=[Depends(require_admin)])
async def compose_environment_file(
    instance_id: int, path: str = Query(..., min_length=1, max_length=4096), session: AsyncSession = Depends(get_session),
):
    instance = await _local_managed_compose_instance(session, instance_id)
    return await run_in_threadpool(compose_environment.read, instance, path)


async def _preview_compose_environment_change(instance: AppInstance, payload: ComposeEnvironmentChangeRequest) -> dict:
    await _checked_compose_revision(instance, payload.base_revision, payload.runtime_revision)
    return await run_in_threadpool(
        compose_environment.preview, instance, payload.path, payload.revision, payload.variable_updates, payload.variable_remove,
    )


@router.post("/instances/{instance_id}/compose/environment/preview", dependencies=[Depends(require_admin)])
async def preview_compose_environment_change(instance_id: int, payload: ComposeEnvironmentChangeRequest, session: AsyncSession = Depends(get_session)):
    instance = await _local_managed_compose_instance(session, instance_id)
    return await _preview_compose_environment_change(instance, payload)


@router.put("/instances/{instance_id}/compose/environment", dependencies=[Depends(require_admin)])
async def save_compose_environment_change(instance_id: int, payload: ComposeEnvironmentChangeRequest, session: AsyncSession = Depends(get_session)):
    instance = await _local_managed_compose_instance(session, instance_id)
    await _preview_compose_environment_change(instance, payload)
    return await run_in_threadpool(
        compose_environment.save, instance, payload.path, payload.revision, payload.variable_updates, payload.variable_remove,
    )


@router.post("/instances/{instance_id}/compose/actions", dependencies=[Depends(require_admin)])
async def compose_instance_action(instance_id: int, payload: ComposeInstanceActionRequest, session: AsyncSession = Depends(get_session)):
    instance = await _local_managed_compose_instance(session, instance_id)
    result = await run_in_threadpool(managed_compose.action, instance, payload.action, payload.revision, payload.runtime_revision)
    if payload.action != "pull":
        instance.status = "exited" if payload.action == "stop" else "running"
        session.add(instance)
        await session.flush()
    return {"instance_id": instance_id, **result}


@router.get("/instances/{instance_id}/compose/storage", dependencies=[Depends(require_admin)])
async def managed_compose_storage(instance_id: int, session: AsyncSession = Depends(get_session)):
    instance = await _local_managed_compose_instance(session, instance_id)
    return await run_in_threadpool(managed_compose.public_storage_scope, instance)


@router.post("/instances/{instance_id}/compose/uninstall", dependencies=[Depends(require_admin)])
async def uninstall_managed_compose(instance_id: int, payload: ComposeInstanceUninstallRequest, session: AsyncSession = Depends(get_session)):
    instance = await _local_managed_compose_instance(session, instance_id)
    with app_backup_lock(instance.id):
        return await _uninstall_managed_compose(session, instance, payload)


async def _uninstall_managed_compose(session: AsyncSession, instance: AppInstance, payload: ComposeInstanceUninstallRequest):
    storage = await run_in_threadpool(managed_compose.storage_scope, instance)
    selected = compose_storage_service.validate_storage_selection(
        storage, [item.model_dump() for item in payload.volumes], [item.model_dump() for item in payload.binds]
    )
    await run_in_threadpool(managed_compose.action, instance, "down", payload.revision, payload.runtime_revision)
    client = await run_in_threadpool(get_docker_client)
    result = await run_in_threadpool(compose_storage_service.delete_selected_storage, client, settings.host_root_dir, selected)
    if docker_target.remote_target() is None:
        try:
            await run_in_threadpool(hide_compose_project_from_catalog, instance.compose_project)
        except (HTTPException, OSError) as exc:
            message = str(exc.detail) if isinstance(exc, HTTPException) else str(exc)
            result["errors"].append({"type": "项目索引", "name": instance.compose_project, "message": message})
    await session.delete(instance)
    await session.flush()
    return {"instance_id": instance.id, "removed": True, **result}


@router.get("/apps")
async def apps(session: AsyncSession = Depends(get_session)):
    return await list_templates(session)


@router.get("/sources")
async def catalog_sources(session: AsyncSession = Depends(get_session)):
    rows = (await session.execute(select(AppCatalogSource).order_by(AppCatalogSource.name))).scalars().all()
    return [
        {"key": row.key, "name": row.name, "maintainer": row.maintainer, "version": row.version,
         "template_count": len(row.templates), "updated_at": row.updated_at}
        for row in rows
    ]


@router.post("/sources/preview", dependencies=[Depends(require_admin)])
async def preview_catalog_source(payload: AppSourceRequest, session: AsyncSession = Depends(get_session)):
    _, result, _ = await app_catalog_sources.inspect(session, payload.manifest)
    return result


@router.post("/sources", dependencies=[Depends(require_admin)])
async def save_catalog_source(payload: AppSourceSaveRequest, session: AsyncSession = Depends(get_session)):
    row = await app_catalog_sources.save(session, payload.manifest, payload.revision)
    return {"key": row.key, "name": row.name, "template_count": len(row.templates), "updated_at": row.updated_at}


@router.delete("/sources/{source_key}", dependencies=[Depends(require_admin)])
async def delete_catalog_source(source_key: str, session: AsyncSession = Depends(get_session)):
    row = await session.scalar(select(AppCatalogSource).where(AppCatalogSource.key == source_key))
    if row is None:
        raise HTTPException(status_code=404, detail="应用源不存在")
    await session.delete(row)
    await session.flush()
    return {"key": source_key, "deleted": True}


@router.get("/apps/{app_key}")
async def app_detail(app_key: str, session: AsyncSession = Depends(get_session)):
    return public_template(await get_template(session, app_key))


@router.get("/apps/{app_key}/recommendation")
async def app_recommendation(
    app_key: str,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    await _compose_install_target(session, target_scope)
    return await install_recommendation(session, app_key)


@router.get("/apps/{app_key}/port-check")
async def app_install_port_check(
    app_key: str,
    host_port: int = Query(..., ge=1024, le=65535),
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    await _compose_install_target(session, target_scope)
    await get_template(session, app_key)
    allocated = await run_in_threadpool(port_is_allocated, host_port)
    listening = await run_in_threadpool(tcp_port_is_listening, host_port)
    return {"port": host_port, "available": not allocated and not listening}


@router.get("/operations")
async def operations(session: AsyncSession = Depends(get_session)):
    rows = (
        await session.execute(
            select(OpsTask)
            .where(OpsTask.source == "marketplace", OpsTask.task_type.in_(MARKETPLACE_OPERATION_TYPES))
            .where(OpsTask.status.in_(("queued", "running")))
            .order_by(desc(OpsTask.created_at), desc(OpsTask.id))
            .limit(20)
        )
    ).scalars().all()
    return [serialize_operation(row) for row in rows]


@router.get("/operations/{operation_id}")
async def operation_detail(operation_id: int, session: AsyncSession = Depends(get_session)):
    task = await session.get(OpsTask, operation_id)
    if task is None or task.source != "marketplace" or task.task_type not in MARKETPLACE_OPERATION_TYPES:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="应用操作不存在")
    return serialize_operation(task)


@router.post("/apps", dependencies=[Depends(require_admin)])
async def create_template(payload: AppTemplateRequest, session: AsyncSession = Depends(get_session)):
    try:
        await get_template(session, payload.key)
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="应用模板已存在")
    except HTTPException as exc:
        if exc.status_code != status.HTTP_404_NOT_FOUND:
            raise
    data = payload.model_dump()
    data["runtime_options"], data["mounts"] = app_mounts.migrate_legacy_options(data["runtime_options"], data["mounts"])
    data["mounts"] = app_mounts.validate_mounts(data["mounts"], occupied=data["volumes"])
    record = AppTemplateRecord(**data)
    session.add(record)
    await session.flush()
    await session.refresh(record)
    return serialize_template_record(record)


@router.post("/apps/compose", dependencies=[Depends(require_admin)])
async def create_compose_template(payload: ComposeTemplateRequest, session: AsyncSession = Depends(get_session)):
    try:
        await get_template(session, payload.key)
        raise HTTPException(status_code=409, detail="应用模板已存在")
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
    record = ComposeTemplateRecord(**payload.model_dump())
    session.add(record)
    await session.flush()
    await session.refresh(record)
    return public_template(serialize_compose_template_record(record))


@router.get("/apps/compose/{app_key}/source", dependencies=[Depends(require_admin)])
async def compose_template_source(app_key: str, session: AsyncSession = Depends(get_session)):
    record = await session.scalar(select(ComposeTemplateRecord).where(ComposeTemplateRecord.key == app_key))
    if record is None:
        raise HTTPException(status_code=404, detail="自定义 Compose 模板不存在")
    return serialize_compose_template_record(record)


@router.put("/apps/compose/{app_key}", dependencies=[Depends(require_admin)])
async def update_compose_template(app_key: str, payload: ComposeTemplateUpdateRequest, session: AsyncSession = Depends(get_session)):
    record = await session.scalar(select(ComposeTemplateRecord).where(ComposeTemplateRecord.key == app_key))
    if record is None:
        raise HTTPException(status_code=404, detail="自定义 Compose 模板不存在")
    if payload.key != app_key:
        raise HTTPException(status_code=400, detail="模板标识不能修改")
    if not hmac.compare_digest(serialize_compose_template_record(record)["template_revision"], payload.revision):
        raise HTTPException(status_code=409, detail="模板已变化，请重新读取")
    for key, value in payload.model_dump(exclude={"revision"}).items():
        setattr(record, key, value)
    session.add(record)
    await session.flush()
    await session.refresh(record)
    return public_template(serialize_compose_template_record(record))


@router.put("/apps/{app_key}", dependencies=[Depends(require_admin)])
async def update_template(app_key: str, payload: AppTemplateUpdateRequest, session: AsyncSession = Depends(get_session)):
    record = await session.scalar(select(AppTemplateRecord).where(AppTemplateRecord.key == app_key))
    if record is None:
        raise HTTPException(status_code=404, detail="自定义模板不存在")
    if payload.key != app_key:
        raise HTTPException(status_code=400, detail="模板标识不能修改")
    current = serialize_template_record(record)
    if not hmac.compare_digest(current["template_revision"], payload.revision):
        raise HTTPException(status_code=409, detail="模板已变化，请重新读取")
    data = payload.model_dump(exclude={"revision"})
    data["runtime_options"], data["mounts"] = app_mounts.migrate_legacy_options(data["runtime_options"], data["mounts"])
    data["mounts"] = app_mounts.validate_mounts(data["mounts"], occupied=data["volumes"])
    for key, value in data.items():
        setattr(record, key, value)
    session.add(record)
    await session.flush()
    await session.refresh(record)
    return serialize_template_record(record)


@router.delete("/apps/{app_key}", dependencies=[Depends(require_admin)])
async def delete_template(app_key: str, session: AsyncSession = Depends(get_session)):
    record = await session.scalar(select(AppTemplateRecord).where(AppTemplateRecord.key == app_key))
    if record is None:
        record = await session.scalar(select(ComposeTemplateRecord).where(ComposeTemplateRecord.key == app_key))
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="自定义模板不存在")
    await session.delete(record)
    return {"key": app_key, "deleted": True}


@router.post("/install", status_code=status.HTTP_202_ACCEPTED, dependencies=[Depends(require_admin)])
async def install(payload: InstallAppRequest, background_tasks: BackgroundTasks, session: AsyncSession = Depends(get_session)):
    target = await _compose_install_target(session, payload.target_scope)
    result = await queue_app_install(
        session,
        server_id=target.id,
        app_key=payload.app_key,
        name=payload.name,
        host_port=payload.host_port,
        data_path=payload.data_path,
        data_volume_name=payload.data_volume_name,
        environment=payload.environment,
        runtime_options=payload.runtime_options.model_dump(),
        mounts=[item.model_dump() for item in payload.mounts] if payload.mounts is not None else None,
        expected_template_revision=payload.template_revision,
    )
    await session.commit()
    task_payload = payload.model_dump()
    task_payload["server_id"] = target.id
    background_tasks.add_task(run_app_install_task, result["task"].id, task_payload)
    return {
        "operation": serialize_operation(result["task"]),
    }


@router.get("/instances")
async def instances(session: AsyncSession = Depends(get_session)):
    rows = (await session.execute(select(AppInstance).order_by(desc(AppInstance.created_at)))).scalars().all()
    runners = {}
    docker_targets = {}
    for row in rows:
        if (row.config or {}).get("runtime") == "systemd":
            if row.server_id not in runners:
                try:
                    runners[row.server_id] = (await _service_runner(session, row), "")
                except HTTPException as exc:
                    runners[row.server_id] = (None, str(exc.detail))
        elif row.server_id not in docker_targets:
            try:
                server = await session.get(Server, row.server_id)
                if server is None:
                    raise HTTPException(status_code=404, detail="目标服务器不存在")
                docker_targets[row.server_id] = (await docker_target.make_target(session, server), "")
            except HTTPException as exc:
                docker_targets[row.server_id] = (None, str(exc.detail))
    limit = asyncio.Semaphore(8)
    docker_locks: dict[int, asyncio.Lock] = {}
    compose_cache: dict[int, list[dict]] = {}

    async def inspect_row(row: AppInstance) -> dict:
        async with limit:
            if (row.config or {}).get("runtime") == "systemd":
                runner, error = runners[row.server_id]
                return await _inspect_system_service(row, runner, error)
            target, error = docker_targets[row.server_id]
            if target is None:
                return _unavailable_market_instance(row, error)
            lock = docker_locks.setdefault(row.server_id, asyncio.Lock())
            try:
                async with lock:
                    with docker_target.use_target(target):
                        if (row.config or {}).get("runtime") == "compose":
                            projects = compose_cache.get(row.server_id)
                            if projects is None:
                                projects = await run_in_threadpool(list_compose_projects)
                                compose_cache[row.server_id] = projects
                            return await run_in_threadpool(inspect_instance, row, compose_projects=projects)
                        return await run_in_threadpool(inspect_instance, row)
            except HTTPException as exc:
                return _unavailable_market_instance(row, str(exc.detail))

    return await asyncio.gather(*(inspect_row(row) for row in rows))


async def _service_runner(session: AsyncSession, instance: AppInstance):
    if (instance.config or {}).get("runtime") != "systemd":
        raise HTTPException(status_code=409, detail="该实例不是系统服务")
    server = await session.get(Server, instance.server_id)
    if server is None:
        raise HTTPException(status_code=404, detail="目标服务器不存在")
    return await RunnerService().runner_for(session, server)


def _service_status(info: dict) -> str:
    return {"active": "running", "inactive": "exited", "failed": "failed"}.get(info.get("active"), "unknown")


async def _inspect_market_instance(session: AsyncSession, instance: AppInstance) -> dict:
    if (instance.config or {}).get("runtime") != "systemd":
        try:
            server = await session.get(Server, instance.server_id)
            if server is None:
                raise HTTPException(status_code=404, detail="目标服务器不存在")
            target = await docker_target.make_target(session, server)
            with docker_target.use_target(target):
                return await run_in_threadpool(inspect_instance, instance)
        except HTTPException as exc:
            return _unavailable_market_instance(instance, str(exc.detail))
    try:
        runner = await _service_runner(session, instance)
    except HTTPException as exc:
        return await _inspect_system_service(instance, None, str(exc.detail))
    return await _inspect_system_service(instance, runner)


def _unavailable_market_instance(instance: AppInstance, error: str) -> dict:
    config = dict(instance.config or {})
    if isinstance(config.get("environment"), dict):
        config["environment"] = {key: None for key in config["environment"]}
    return {
        "id": instance.id, "server_id": instance.server_id, "app_key": instance.app_key, "name": instance.name,
        "version": instance.version, "compose_project": instance.compose_project, "install_path": instance.install_path,
        "status": "unavailable", "url": instance.url, "access_url": instance.access_url, "container_name": instance.container_name,
        "host_port": instance.host_port, "config": config, "container": None, "compose": None,
        "service": None, "service_error": error, "created_at": instance.created_at, "updated_at": instance.updated_at,
    }


async def _ensure_local_instance(session: AsyncSession, instance: AppInstance, feature: str) -> None:
    server = await session.get(Server, instance.server_id)
    if server is None or not is_local_server(server):
        raise HTTPException(status_code=409, detail=f"远程应用暂不支持{feature}")


async def _bind_instance_docker_target(session: AsyncSession, instance: AppInstance) -> None:
    server = await session.get(Server, instance.server_id)
    if server is None:
        raise HTTPException(status_code=404, detail="目标服务器不存在")
    if not is_local_server(server):
        await docker_target.bind_target(session, server)


async def _inspect_system_service(instance: AppInstance, runner, error: str = "") -> dict:
    service = None
    state = "unavailable"
    if runner is not None:
        try:
            service = await run_in_threadpool(app_systemd.instance_info, runner, instance)
            state = _service_status(service)
        except HTTPException as exc:
            error = str(exc.detail)
    return {
        "id": instance.id, "server_id": instance.server_id, "app_key": instance.app_key, "name": instance.name,
        "version": instance.version, "compose_project": instance.compose_project, "install_path": instance.install_path,
        "status": state, "url": instance.url, "access_url": instance.access_url, "container_name": None, "host_port": None,
        "config": instance.config, "container": None, "compose": None, "service": service, "service_error": error,
        "created_at": instance.created_at, "updated_at": instance.updated_at,
    }


@router.get("/services/discover", dependencies=[Depends(require_admin)])
async def discover_system_services(
    target_scope: str = Query(..., min_length=1, max_length=2000), session: AsyncSession = Depends(get_session),
):
    target = (await resolve_target_scope(session, target_scope, allow_multi=False)).servers[0]
    runner = await RunnerService().runner_for(session, target)
    return await run_in_threadpool(app_systemd.discover, runner)


@router.post("/instances/associate-service", dependencies=[Depends(require_admin)])
async def associate_system_service(payload: AssociateServiceRequest, session: AsyncSession = Depends(get_session)):
    target = (await resolve_target_scope(session, payload.target_scope, allow_multi=False)).servers[0]
    unit = app_systemd.validate_unit(payload.unit)
    project = f"stackpilot-systemd-{target.id}-{hashlib.sha256(unit.encode()).hexdigest()[:32]}"
    if await session.scalar(select(AppInstance).where(AppInstance.server_id == target.id, AppInstance.compose_project == project)):
        raise HTTPException(status_code=409, detail="该系统服务已关联应用实例")
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="实例名称不能为空")
    runner = await RunnerService().runner_for(session, target)
    info = await run_in_threadpool(app_systemd.service_info, runner, unit)
    instance = AppInstance(
        server_id=target.id, app_key="system-service", name=name, version="", compose_project=project,
        install_path="", status=_service_status(info), container_name=None, host_port=None, url=None,
        config={"runtime": "systemd", "management": "associated", "service_unit": unit},
    )
    session.add(instance)
    await session.flush()
    return {"instance_id": instance.id}


async def _system_service_instance(session: AsyncSession, instance_id: int) -> AppInstance:
    instance = await session.get(AppInstance, instance_id)
    if instance is None:
        raise HTTPException(status_code=404, detail="应用实例不存在")
    if (instance.config or {}).get("runtime") != "systemd":
        raise HTTPException(status_code=409, detail="该实例不是系统服务")
    return instance


@router.get("/instances/{instance_id}/service", dependencies=[Depends(require_admin)])
async def system_service_details(instance_id: int, session: AsyncSession = Depends(get_session)):
    instance = await _system_service_instance(session, instance_id)
    runner = await _service_runner(session, instance)
    return await run_in_threadpool(app_systemd.instance_info, runner, instance)


@router.post("/instances/{instance_id}/service/takeover", dependencies=[Depends(require_admin)])
async def take_over_system_service(instance_id: int, payload: ComposeRevisionRequest, session: AsyncSession = Depends(get_session)):
    instance = await _system_service_instance(session, instance_id)
    if (instance.config or {}).get("management") != "associated":
        raise HTTPException(status_code=409, detail="该服务已处于管理状态")
    runner = await _service_runner(session, instance)
    info = await run_in_threadpool(app_systemd.instance_info, runner, instance)
    if not hmac.compare_digest(info["revision"], payload.revision):
        raise HTTPException(status_code=409, detail="服务状态已变化，请重新检查")
    instance.config = {**(instance.config or {}), "management": "managed"}
    session.add(instance)
    await session.flush()
    return {"instance_id": instance.id, "management": "managed"}


@router.post("/instances/{instance_id}/service/actions", dependencies=[Depends(require_admin)])
async def system_service_action(instance_id: int, payload: SystemServiceActionRequest, session: AsyncSession = Depends(get_session)):
    instance = await _system_service_instance(session, instance_id)
    if (instance.config or {}).get("management") != "managed":
        raise HTTPException(status_code=409, detail="仅关联的服务不能操作")
    runner = await _service_runner(session, instance)
    task = await create_task(
        session, title=f"{'启动' if payload.action == 'start' else '停止' if payload.action == 'stop' else '重启'} {instance.name}", task_type="app_service_action", source="marketplace",
        risk_level="medium", server_id=instance.server_id, status="running", plan=[step("执行系统服务操作")],
    )
    await session.commit()
    try:
        info = await run_in_threadpool(app_systemd.perform, runner, instance, payload.action, payload.revision)
    except HTTPException as exc:
        await set_task_state(session, task, status="failed", steps=[step("执行系统服务操作", "failed", str(exc.detail))],
                             result={"instance_id": instance.id, "action": payload.action})
        await session.commit()
        raise
    except Exception as exc:
        message = f"系统服务执行环境发生错误：{type(exc).__name__}"
        await set_task_state(session, task, status="failed", steps=[step("执行系统服务操作", "failed", message)],
                             result={"instance_id": instance.id, "action": payload.action})
        await session.commit()
        raise HTTPException(status_code=409, detail=message) from exc
    instance.status = _service_status(info)
    session.add(instance)
    await set_task_state(session, task, status="success", steps=[step("执行系统服务操作", "done", info["unit"])],
                         result={"instance_id": instance.id, "action": payload.action})
    return {"service": info, "operation": serialize_operation(task)}


@router.get("/instances/{instance_id}/service/logs", dependencies=[Depends(require_admin)])
async def system_service_logs(instance_id: int, session: AsyncSession = Depends(get_session)):
    instance = await _system_service_instance(session, instance_id)
    runner = await _service_runner(session, instance)
    return {"logs": await run_in_threadpool(app_systemd.logs, runner, instance)}


@router.delete("/instances/{instance_id}/service", dependencies=[Depends(require_admin)])
async def unregister_system_service(instance_id: int, session: AsyncSession = Depends(get_session)):
    instance = await _system_service_instance(session, instance_id)
    await session.delete(instance)
    await session.flush()
    return {"instance_id": instance_id, "removed": True}


@router.post("/instances/associate-compose", dependencies=[Depends(require_admin)])
async def associate_compose(payload: AssociateComposeRequest, session: AsyncSession = Depends(get_session)):
    target = await _compose_install_target(session, payload.target_scope)
    existing = await session.scalar(select(AppInstance).where(AppInstance.server_id == target.id, AppInstance.compose_project == payload.project))
    if existing is not None:
        raise HTTPException(status_code=409, detail="该项目已关联应用实例")
    projects = await run_in_threadpool(list_compose_projects)
    if not any(project["name"] == payload.project for project in projects):
        raise HTTPException(status_code=404, detail="未找到 Compose 项目，请刷新后重试")
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="实例名称不能为空")
    instance = AppInstance(
        server_id=target.id, app_key="compose-project", name=name, version="",
        compose_project=payload.project, install_path="", status="unknown", container_name=None,
        host_port=None, url=None, config={"runtime": "compose", "management": "associated"},
    )
    session.add(instance)
    await session.flush()
    return {"instance_id": instance.id}


@router.post("/instances/associate-container", dependencies=[Depends(require_admin)])
async def associate_container(payload: AssociateContainerRequest, session: AsyncSession = Depends(get_session)):
    target = await _compose_install_target(session, payload.target_scope)
    _, container = await run_in_threadpool(app_container_association.external_container, payload.container_id)
    identifier = str(container.id)
    project = f"stackpilot-associated-{identifier}"
    if await session.scalar(select(AppInstance).where(AppInstance.server_id == target.id, AppInstance.compose_project == project)):
        raise HTTPException(status_code=409, detail="该容器已关联应用实例")
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="实例名称不能为空")
    image = str((container.attrs.get("Config") or {}).get("Image") or "")
    instance = AppInstance(
        server_id=target.id, app_key="associated-container", name=name, version="",
        compose_project=project, install_path="", status=str(container.status), container_name=str(container.name),
        host_port=None, url=None,
        config={"runtime": "docker", "management": "associated", "origin": "external-container", "container_id": identifier, "image": image},
    )
    session.add(instance)
    await session.flush()
    return {"instance_id": instance.id}


async def _local_associated_container(session: AsyncSession, instance_id: int) -> AppInstance:
    instance = await session.get(AppInstance, instance_id)
    if instance is None:
        raise HTTPException(status_code=404, detail="应用实例不存在")
    if (instance.config or {}).get("runtime") != "docker" or (instance.config or {}).get("management") != "associated":
        raise HTTPException(status_code=409, detail="只有仅关联的 Docker 容器可以接管")
    server = await session.get(Server, instance.server_id)
    if server is None:
        raise HTTPException(status_code=409, detail=APP_INSTALL_TARGET_UNAVAILABLE)
    if not is_local_server(server):
        await docker_target.bind_target(session, server)
    return instance


@router.get("/instances/{instance_id}/container/takeover", dependencies=[Depends(require_admin)])
async def preview_container_takeover(instance_id: int, session: AsyncSession = Depends(get_session)):
    instance = await _local_associated_container(session, instance_id)
    return await run_in_threadpool(app_container_association.preview, instance)


@router.post("/instances/{instance_id}/container/takeover", dependencies=[Depends(require_admin)])
async def take_over_container(instance_id: int, payload: ComposeRevisionRequest, session: AsyncSession = Depends(get_session)):
    instance = await _local_associated_container(session, instance_id)
    result = await run_in_threadpool(app_container_association.take_over, instance, payload.revision)
    instance.status = result["status"]
    instance.config = {**(instance.config or {}), "management": "managed", "image": result["image"], "container_id": result["container_id"]}
    session.add(instance)
    await session.flush()
    return {"instance_id": instance.id, "management": "managed"}


@router.delete("/instances/{instance_id}/association", dependencies=[Depends(require_admin)])
async def remove_association(instance_id: int, session: AsyncSession = Depends(get_session)):
    instance = await session.get(AppInstance, instance_id)
    if instance is None:
        raise HTTPException(status_code=404, detail="应用实例不存在")
    config = instance.config or {}
    if config.get("management") != "associated" or config.get("runtime") not in {"compose", "docker"}:
        raise HTTPException(status_code=409, detail="该实例不是仅关联的应用")
    await session.delete(instance)
    await session.flush()
    return {"instance_id": instance_id, "removed": True}


@router.get("/instances/{instance_id}")
async def instance_detail(instance_id: int, session: AsyncSession = Depends(get_session)):
    instance = await session.get(AppInstance, instance_id)
    if instance is None:
        from fastapi import HTTPException, status

        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="应用实例不存在")
    return await _inspect_market_instance(session, instance)


class AppAccessUrlUpdateRequest(BaseModel):
    access_url: str | None = None
    lan_url: str | None = None

    @field_validator("access_url", "lan_url", mode="before")
    @classmethod
    def validate_optional_http_url(cls, value: object) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("访问地址必须是字符串")
        return normalize_http_url(value)


@router.patch("/instances/{instance_id}/access-url", dependencies=[Depends(require_admin)])
async def update_instance_access_url(
    instance_id: int,
    payload: AppAccessUrlUpdateRequest,
    session: AsyncSession = Depends(get_session),
):
    instance = await session.get(AppInstance, instance_id)
    if instance is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="应用实例不存在")
    if "access_url" in payload.model_fields_set:
        instance.access_url = payload.access_url
    if "lan_url" in payload.model_fields_set:
        instance.url = payload.lan_url
    session.add(instance)
    await session.flush()
    await session.refresh(instance)
    return {
        "id": instance.id,
        "access_url": instance.access_url,
        "url": instance.url,
    }


@router.get("/instances/{instance_id}/configuration", dependencies=[Depends(require_admin)])
async def app_instance_configuration(instance_id: int, session: AsyncSession = Depends(get_session)):
    instance = await session.get(AppInstance, instance_id)
    if instance is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="应用实例不存在")
    await _bind_instance_docker_target(session, instance)
    return await run_in_threadpool(app_instance_config.configuration, instance)


@router.post("/instances/{instance_id}/configuration/preview", dependencies=[Depends(require_admin)])
async def preview_app_instance_configuration(
    instance_id: int, payload: AppConfigurationRequest, session: AsyncSession = Depends(get_session)
):
    instance = await session.get(AppInstance, instance_id)
    if instance is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="应用实例不存在")
    await _bind_instance_docker_target(session, instance)
    return await run_in_threadpool(app_instance_config.preview, instance, payload.model_dump())


@router.put("/instances/{instance_id}/configuration", dependencies=[Depends(require_admin)])
async def apply_app_instance_configuration(
    instance_id: int, payload: AppConfigurationRequest, session: AsyncSession = Depends(get_session)
):
    instance = await session.get(AppInstance, instance_id)
    if instance is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="应用实例不存在")
    await _bind_instance_docker_target(session, instance)
    result = await run_in_threadpool(app_instance_config.apply, instance, payload.model_dump())
    bridge_network = result.pop("bridge_network", None)
    if result["changed"]:
        instance.name = payload.name.strip()
        instance.host_port = payload.host_port
        instance.url = app_instance_config.updated_url(instance.url, payload.host_port)
        config = dict(instance.config or {})
        if bridge_network is not None:
            config["bridge_network"] = bridge_network
        saved_environment = dict(config.get("environment") or {})
        for key in [*payload.environment_updates, *payload.environment_remove]:
            saved_environment.pop(key, None)
        config["environment"] = saved_environment
        instance.config = config
        session.add(instance)
        await session.flush()
    return {"instance_id": instance.id, **result}


@router.post("/instances/{instance_id}/update", dependencies=[Depends(require_admin)])
async def update_app_instance(instance_id: int, payload: UpdateAppRequest | None = None, session: AsyncSession = Depends(get_session)):
    instance = await session.get(AppInstance, instance_id)
    if instance is None:
        from fastapi import HTTPException, status

        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="应用实例不存在")
    await _bind_instance_docker_target(session, instance)
    result = await update_instance(
        session, instance, version=payload.version if payload else None,
        registry_config_dir=payload.registry_config_dir if payload else None,
    )
    return {"instance_id": result["instance"].id, "operation": serialize_operation(result["task"])}


@router.post("/instances/{instance_id}/uninstall", dependencies=[Depends(require_admin)])
async def uninstall_app_instance(instance_id: int, payload: UninstallAppRequest, session: AsyncSession = Depends(get_session)):
    instance = await session.get(AppInstance, instance_id)
    if instance is None:
        from fastapi import HTTPException, status

        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="应用实例不存在")
    await _bind_instance_docker_target(session, instance)
    with app_backup_lock(instance.id):
        result = await uninstall_instance(
            session, instance, delete_data=payload.delete_data,
            volumes=[item.model_dump() for item in payload.volumes],
            binds=[item.model_dump() for item in payload.binds],
            expected_container_id=payload.container_id,
        )
    return {"operation": serialize_operation(result["task"])}


@router.get("/instances/{instance_id}/storage", dependencies=[Depends(require_admin)])
async def app_instance_storage_preview(instance_id: int, session: AsyncSession = Depends(get_session)):
    instance = await session.get(AppInstance, instance_id)
    if instance is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="应用实例不存在")
    await _bind_instance_docker_target(session, instance)
    client = await run_in_threadpool(get_docker_client)
    result = await run_in_threadpool(app_instance_storage.preview, instance, client)
    for item in result["binds"]:
        item.pop("_resolved", None)
    return result


@router.get("/instances/{instance_id}/backup/preview", dependencies=[Depends(require_admin)])
async def preview_app_backup(instance_id: int, session: AsyncSession = Depends(get_session)):
    instance = await session.get(AppInstance, instance_id)
    if instance is None:
        raise HTTPException(status_code=404, detail="应用实例不存在")
    await _ensure_local_instance(session, instance, "备份")
    return await run_in_threadpool(app_backup_scope, instance)


@router.get("/instances/{instance_id}/backup/resources", dependencies=[Depends(require_admin)])
async def app_backup_resources_scope(instance_id: int, session: AsyncSession = Depends(get_session)):
    instance = await session.get(AppInstance, instance_id)
    if instance is None:
        raise HTTPException(status_code=404, detail="应用实例不存在")
    await _bind_instance_docker_target(session, instance)
    return await run_in_threadpool(app_backup_resources.public_scope, instance)


@router.post("/instances/{instance_id}/backup", dependencies=[Depends(require_admin)])
async def backup_app_instance(instance_id: int, payload: AppBackupRequest | None = None, session: AsyncSession = Depends(get_session)):
    instance = await session.get(AppInstance, instance_id)
    if instance is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="应用实例不存在")
    if payload:
        await _bind_instance_docker_target(session, instance)
    else:
        await _ensure_local_instance(session, instance, "备份")
    if (instance.config or {}).get("management", "managed") != "managed":
        raise HTTPException(status_code=409, detail="仅关联实例不能从应用市场备份")
    backup = await app_backup_resources.create_resource_backup(session, instance, payload.model_dump()) if payload else await create_app_backup(session, instance)
    return serialize_backup(backup)


def serialize_operation(task: OpsTask) -> dict:
    return {
        "id": task.id,
        "server_id": task.server_id,
        "source": task.source,
        "title": task.title,
        "task_type": task.task_type,
        "status": task.status,
        "risk_level": task.risk_level,
        "plan": task.plan,
        "steps": task.steps,
        "confirmations": task.confirmations,
        "result": task.result,
        "created_at": task.created_at,
        "updated_at": task.updated_at,
    }
