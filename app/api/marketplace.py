from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import APIRouter, Depends, HTTPException, status
from starlette.concurrency import run_in_threadpool

from app.core.database import get_session
from app.core.deps import get_current_user, require_admin
from app.models import AppInstance, AppTemplateRecord, OpsTask
from app.services.app_market import get_template, inspect_instance, install_app, install_recommendation, list_templates, uninstall_instance, update_instance
from app.services.backup_service import create_app_backup

router = APIRouter(prefix="/marketplace", tags=["marketplace"], dependencies=[Depends(get_current_user)])


class InstallAppRequest(BaseModel):
    app_key: str = Field(..., min_length=1, max_length=80)
    name: str = Field(default="", max_length=160)
    host_port: int = Field(..., ge=1024, le=65535)
    data_path: str = Field(default="", max_length=240)
    data_volume_name: str = Field(default="", max_length=160)


class AppTemplateRequest(BaseModel):
    key: str = Field(..., min_length=2, max_length=80, pattern="^[a-z0-9][a-z0-9-]*$")
    name: str = Field(..., min_length=1, max_length=160)
    category: str = Field(default="自定义", max_length=80)
    description: str = Field(..., min_length=1, max_length=1000)
    image: str = Field(..., min_length=1, max_length=240)
    version: str = Field(default="latest", max_length=80)
    default_port: int = Field(..., ge=1024, le=65535)
    container_port: int = Field(..., ge=1, le=65535)
    risk_level: str = Field(default="medium", pattern="^(low|medium|high)$")
    capabilities: list[str] = Field(default_factory=list)
    volumes: list[str] = Field(default_factory=list)


class UninstallAppRequest(BaseModel):
    delete_data: bool = False


@router.get("/apps")
async def apps(session: AsyncSession = Depends(get_session)):
    return await list_templates(session)


@router.get("/apps/{app_key}")
async def app_detail(app_key: str, session: AsyncSession = Depends(get_session)):
    return await get_template(session, app_key)


@router.get("/apps/{app_key}/recommendation")
async def app_recommendation(app_key: str, session: AsyncSession = Depends(get_session)):
    return await install_recommendation(session, app_key)


@router.post("/apps", dependencies=[Depends(require_admin)])
async def create_template(payload: AppTemplateRequest, session: AsyncSession = Depends(get_session)):
    try:
        await get_template(session, payload.key)
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="应用模板已存在")
    except HTTPException as exc:
        if exc.status_code != status.HTTP_404_NOT_FOUND:
            raise
    record = AppTemplateRecord(**payload.model_dump())
    session.add(record)
    await session.flush()
    await session.refresh(record)
    return {
        "key": record.key,
        "name": record.name,
        "category": record.category,
        "description": record.description,
        "image": record.image,
        "version": record.version,
        "default_port": record.default_port,
        "container_port": record.container_port,
        "risk_level": record.risk_level,
        "capabilities": record.capabilities,
        "volumes": record.volumes,
        "custom": True,
        "install_enabled": record.status == "enabled",
    }


@router.delete("/apps/{app_key}", dependencies=[Depends(require_admin)])
async def delete_template(app_key: str, session: AsyncSession = Depends(get_session)):
    record = await session.scalar(select(AppTemplateRecord).where(AppTemplateRecord.key == app_key))
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="自定义模板不存在")
    await session.delete(record)
    return {"key": app_key, "deleted": True}


@router.post("/install", dependencies=[Depends(require_admin)])
async def install(payload: InstallAppRequest, session: AsyncSession = Depends(get_session)):
    result = await install_app(
        session,
        app_key=payload.app_key,
        name=payload.name,
        host_port=payload.host_port,
        data_path=payload.data_path,
        data_volume_name=payload.data_volume_name,
    )
    return {
        "instance_id": result["instance"].id,
        "url": result["url"],
        "operation": serialize_operation(result["task"]),
    }


@router.get("/instances")
async def instances(session: AsyncSession = Depends(get_session)):
    rows = (await session.execute(select(AppInstance).order_by(desc(AppInstance.created_at)))).scalars().all()
    return [await run_in_threadpool(inspect_instance, row) for row in rows]


@router.get("/instances/{instance_id}")
async def instance_detail(instance_id: int, session: AsyncSession = Depends(get_session)):
    instance = await session.get(AppInstance, instance_id)
    if instance is None:
        from fastapi import HTTPException, status

        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="应用实例不存在")
    return await run_in_threadpool(inspect_instance, instance)


@router.post("/instances/{instance_id}/update", dependencies=[Depends(require_admin)])
async def update_app_instance(instance_id: int, session: AsyncSession = Depends(get_session)):
    instance = await session.get(AppInstance, instance_id)
    if instance is None:
        from fastapi import HTTPException, status

        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="应用实例不存在")
    result = await update_instance(session, instance)
    return {"instance_id": result["instance"].id, "operation": serialize_operation(result["task"])}


@router.post("/instances/{instance_id}/uninstall", dependencies=[Depends(require_admin)])
async def uninstall_app_instance(instance_id: int, payload: UninstallAppRequest, session: AsyncSession = Depends(get_session)):
    instance = await session.get(AppInstance, instance_id)
    if instance is None:
        from fastapi import HTTPException, status

        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="应用实例不存在")
    result = await uninstall_instance(session, instance, delete_data=payload.delete_data)
    return {"operation": serialize_operation(result["task"])}


@router.post("/instances/{instance_id}/backup", dependencies=[Depends(require_admin)])
async def backup_app_instance(instance_id: int, session: AsyncSession = Depends(get_session)):
    instance = await session.get(AppInstance, instance_id)
    if instance is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="应用实例不存在")
    backup = await create_app_backup(session, instance)
    return {
        "id": backup.id,
        "target_type": backup.target_type,
        "target_id": backup.target_id,
        "name": backup.name,
        "path": backup.path,
        "size": backup.size,
        "status": backup.status,
        "record_status": backup.status,
        "status_label": "可恢复",
        "file_exists": True,
        "restorable": True,
        "can_download": True,
        "can_preview": True,
        "next_step": "",
        "created_at": backup.created_at,
    }


def serialize_operation(task: OpsTask) -> dict:
    return {
        "id": task.id,
        "title": task.title,
        "status": task.status,
        "risk_level": task.risk_level,
        "steps": task.steps,
        "result": task.result,
        "created_at": task.created_at,
        "updated_at": task.updated_at,
    }
