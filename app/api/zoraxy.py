from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.core.deps import get_current_user, require_admin
from app.services import docker_target, zoraxy_service

router = APIRouter(
    prefix="/zoraxy",
    tags=["zoraxy"],
    dependencies=[Depends(get_current_user), Depends(docker_target.request_scope_dependency)],
)


class ZoraxyConnectionRequest(BaseModel):
    name: str = Field(default="Zoraxy", min_length=1, max_length=120)
    base_url: str = Field(..., min_length=1, max_length=500)
    username: str = Field(..., min_length=1, max_length=120)
    password: str | None = Field(default=None, max_length=500)
    verify_tls: bool = True
    public_scheme: Literal["http", "https"] = "https"
    test_connection: bool = False


class ZoraxyConnectionTestRequest(BaseModel):
    base_url: str | None = Field(default=None, max_length=500)
    username: str | None = Field(default=None, max_length=120)
    password: str | None = Field(default=None, max_length=500)
    verify_tls: bool | None = None


class ZoraxyRuleCreateRequest(BaseModel):
    domain: str = Field(..., min_length=1, max_length=255)
    upstream: str = Field(..., min_length=1, max_length=255)
    require_tls: bool = False
    skip_cert_validation: bool = False
    bypass_global_tls: bool = False
    websocket_enabled: bool = True
    skip_ws_origin_check: bool = True
    tags: list[str] = Field(default_factory=list, max_length=50)
    app_instance_id: int | None = None


class ZoraxyRuleUpdateRequest(BaseModel):
    new_domain: str | None = Field(default=None, min_length=1, max_length=255)
    upstream: str | None = Field(default=None, min_length=1, max_length=255)
    enabled: bool | None = None
    require_tls: bool | None = None
    skip_cert_validation: bool | None = None
    bypass_global_tls: bool | None = None
    websocket_enabled: bool | None = None
    skip_ws_origin_check: bool | None = None
    tags: list[str] | None = Field(default=None, max_length=50)
    app_instance_id: int | None = None


class ZoraxyRuleToggleRequest(BaseModel):
    enabled: bool


class ZoraxySyncRequest(BaseModel):
    apply_mappings: bool = False
    overwrite: bool = False
    server_id: int | None = None


@router.get("/connection")
async def get_connection(session: AsyncSession = Depends(get_session)):
    record = await zoraxy_service.get_zoraxy_connection(session)
    return zoraxy_service.serialize_connection(record)


@router.put("/connection", dependencies=[Depends(require_admin)])
async def save_connection(
    payload: ZoraxyConnectionRequest,
    session: AsyncSession = Depends(get_session),
):
    record = await zoraxy_service.upsert_zoraxy_connection(
        session,
        name=payload.name,
        base_url=payload.base_url,
        username=payload.username,
        password=payload.password,
        verify_tls=payload.verify_tls,
        public_scheme=payload.public_scheme,
        test_connection=payload.test_connection,
    )
    return zoraxy_service.serialize_connection(record)


@router.post("/connection/test", dependencies=[Depends(require_admin)])
async def test_connection(
    payload: ZoraxyConnectionTestRequest | None = None,
    session: AsyncSession = Depends(get_session),
):
    data = payload or ZoraxyConnectionTestRequest()
    return await zoraxy_service.test_zoraxy_connection(
        session,
        base_url=data.base_url,
        username=data.username,
        password=data.password,
        verify_tls=data.verify_tls,
    )


@router.delete("/connection", dependencies=[Depends(require_admin)])
async def remove_connection(session: AsyncSession = Depends(get_session)):
    await zoraxy_service.delete_zoraxy_connection(session)
    return {"deleted": True}


@router.get("/rules")
async def list_rules(session: AsyncSession = Depends(get_session)):
    return await zoraxy_service.list_zoraxy_rules(session)


@router.post("/rules", status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_admin)])
async def create_rule(
    payload: ZoraxyRuleCreateRequest,
    session: AsyncSession = Depends(get_session),
):
    return await zoraxy_service.create_zoraxy_rule(
        session,
        domain=payload.domain,
        upstream=payload.upstream,
        require_tls=payload.require_tls,
        skip_cert_validation=payload.skip_cert_validation,
        bypass_global_tls=payload.bypass_global_tls,
        websocket_enabled=payload.websocket_enabled,
        skip_ws_origin_check=payload.skip_ws_origin_check,
        tags=payload.tags,
        app_instance_id=payload.app_instance_id,
    )


@router.put("/rules/{domain}", dependencies=[Depends(require_admin)])
async def update_rule(
    domain: str,
    payload: ZoraxyRuleUpdateRequest,
    session: AsyncSession = Depends(get_session),
):
    return await zoraxy_service.update_zoraxy_rule(
        session,
        domain,
        new_domain=payload.new_domain,
        upstream=payload.upstream,
        enabled=payload.enabled,
        require_tls=payload.require_tls,
        skip_cert_validation=payload.skip_cert_validation,
        bypass_global_tls=payload.bypass_global_tls,
        websocket_enabled=payload.websocket_enabled,
        skip_ws_origin_check=payload.skip_ws_origin_check,
        tags=payload.tags,
        app_instance_id=payload.app_instance_id,
    )


@router.post("/rules/{domain}/toggle", dependencies=[Depends(require_admin)])
async def toggle_rule(
    domain: str,
    payload: ZoraxyRuleToggleRequest,
    session: AsyncSession = Depends(get_session),
):
    return await zoraxy_service.toggle_zoraxy_rule(
        session,
        domain,
        enabled=payload.enabled,
    )


@router.delete("/rules/{domain}", dependencies=[Depends(require_admin)])
async def delete_rule(
    domain: str,
    session: AsyncSession = Depends(get_session),
):
    return await zoraxy_service.delete_zoraxy_rule(session, domain)


@router.post("/sync", dependencies=[Depends(require_admin)])
async def sync_rules(
    payload: ZoraxySyncRequest | None = None,
    session: AsyncSession = Depends(get_session),
):
    data = payload or ZoraxySyncRequest()
    return await zoraxy_service.sync_app_domains(
        session,
        server_id=data.server_id,
        apply_mappings=data.apply_mappings,
        overwrite=data.overwrite,
    )
