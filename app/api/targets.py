from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.database import get_session
from app.core.deps import get_current_user, require_admin
from app.models import Server, ServerCredential
from app.services.capability_service import probe_server_capabilities, serialize_capability_rows
from app.services.credential_service import (
    collect_server_host_key_fingerprint,
    confirm_server_host_key,
    get_server_credential,
    save_server_private_key,
    server_public_key,
    serialize_credential_status,
)
from app.services.target_service import resolve_target_context
from app.services.vps_service import serialize_server

router = APIRouter(prefix="/targets", tags=["targets"], dependencies=[Depends(get_current_user)])


class CredentialRequest(BaseModel):
    username: str = Field(default="root", min_length=1, max_length=80)
    private_key: str = Field(..., min_length=16, max_length=20000)
    passphrase_secret_ref: str | None = Field(default=None, max_length=240)
    host_key_fingerprint: str | None = Field(default=None, max_length=160)
    trust_host_key: bool = False


class HostKeyConfirmRequest(BaseModel):
    fingerprint: str = Field(..., min_length=1, max_length=160)
    previous_fingerprint: str | None = Field(default=None, max_length=160)


@router.get("/servers")
async def target_servers(session: AsyncSession = Depends(get_session)):
    rows = (await session.execute(select(Server).order_by(desc(Server.updated_at), desc(Server.id)))).scalars().all()
    return [serialize_server(row) for row in rows]


@router.get("/scope")
async def target_scope_context(
    target_scope: str = Query(..., min_length=1, max_length=2000),
    required_capability: str | None = Query(default=None, max_length=80),
    session: AsyncSession = Depends(get_session),
):
    return await resolve_target_context(session, target_scope, required_capability=required_capability)


@router.post("/servers/{server_id}/credential", dependencies=[Depends(require_admin)])
async def save_credential(server_id: int, payload: CredentialRequest, session: AsyncSession = Depends(get_session)):
    server = await session.get(Server, server_id)
    if server is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标服务器不存在")
    host_key_fingerprint = payload.host_key_fingerprint or await run_in_threadpool(collect_server_host_key_fingerprint, server)
    credential = await save_server_private_key(
        session,
        server,
        username=payload.username,
        private_key=payload.private_key,
        passphrase_secret_ref=payload.passphrase_secret_ref,
        host_key_fingerprint=host_key_fingerprint,
        trust_host_key=payload.trust_host_key,
    )
    return serialize_credential_status(credential)


@router.get("/servers/{server_id}/credential/status")
async def credential_status(server_id: int, session: AsyncSession = Depends(get_session)):
    record = await session.scalar(select(ServerCredential).where(ServerCredential.server_id == server_id))
    return serialize_credential_status(record)


@router.get("/servers/{server_id}/credential/public-key", dependencies=[Depends(require_admin)])
async def credential_public_key(server_id: int, session: AsyncSession = Depends(get_session)):
    if await session.get(Server, server_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标服务器不存在")
    record = await get_server_credential(session, server_id)
    assert record is not None
    return server_public_key(record)


@router.post("/servers/{server_id}/credential/host-key/probe", dependencies=[Depends(require_admin)])
async def probe_credential_host_key(server_id: int, session: AsyncSession = Depends(get_session)):
    server = await session.get(Server, server_id)
    if server is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标服务器不存在")
    credential = await get_server_credential(session, server_id)
    fingerprint = await run_in_threadpool(collect_server_host_key_fingerprint, server)
    previous = credential.host_key_fingerprint or ""
    return {"fingerprint": fingerprint, "previous_fingerprint": previous, "changed": bool(previous and previous != fingerprint)}


@router.post("/servers/{server_id}/credential/host-key/confirm", dependencies=[Depends(require_admin)])
async def confirm_credential_host_key(server_id: int, payload: HostKeyConfirmRequest, session: AsyncSession = Depends(get_session)):
    credential = await confirm_server_host_key(
        session, server_id, fingerprint=payload.fingerprint, previous_fingerprint=payload.previous_fingerprint,
    )
    return serialize_credential_status(credential)


@router.post("/servers/{server_id}/capabilities/probe", dependencies=[Depends(require_admin)])
async def probe_capabilities(server_id: int, session: AsyncSession = Depends(get_session)):
    server = await session.get(Server, server_id)
    if server is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标服务器不存在")
    rows = await probe_server_capabilities(session, server)
    return {"server": serialize_server(server), "capabilities": serialize_capability_rows(rows)}
