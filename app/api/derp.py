from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.core.deps import get_current_user, require_admin
from app.models import DerpAlert, DerpAudit, DerpRelay, Server, User
from app.services.derp_keys import RAINYUN_RELAY
from app.services.derp_service import (
    DerpOperationError,
    acknowledge_alert,
    add_device,
    confirm_change,
    dismiss_change,
    open_remote,
    operator_name,
    read_admission_log,
    refresh_relay,
    open_tailscale_source,
    reauthorize_device,
    revoke_device,
    run_reject_test,
    run_relay_test,
    save_tailscale_source,
    serialize_alert,
    serialize_audit,
    serialize_change,
    serialize_device,
    serialize_relay,
    takeover_relay,
    update_device,
    update_relay_region,
    _changes,
    _devices,
)
from app.services.runner_service import is_local_server

router = APIRouter(prefix="/derp", tags=["derp"], dependencies=[Depends(get_current_user)])


class TakeoverRequest(BaseModel):
    server_id: int
    name: str | None = Field(default=None, max_length=120)
    public_host: str | None = Field(default=None, max_length=255)
    derp_port: int | None = Field(default=None, ge=1, le=65535)
    stun_port: int | None = Field(default=None, ge=1, le=65535)
    derp_region_id: int | None = None
    derper_unit: str | None = Field(default=None, max_length=160)
    admission_unit: str | None = Field(default=None, max_length=160)
    whitelist_path: str | None = Field(default=None, max_length=500)


class DeviceRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=160)
    public_key: str = Field(..., min_length=8, max_length=300)
    ipv4: str = ""
    ipv6: str = ""
    confirm: bool = False


class DeviceUpdateRequest(BaseModel):
    name: str | None = Field(default=None, max_length=160)
    public_key: str | None = Field(default=None, max_length=300)
    ipv4: str | None = None
    ipv6: str | None = None
    confirm: bool = False


class RevokeRequest(BaseModel):
    confirm: bool = False
    disconnect_now: bool = False


class ChangeRequest(BaseModel):
    confirm: bool = False
    disconnect_now: bool = False



class RegionRequest(BaseModel):
    derp_region_id: int = Field(..., ge=1, le=65535)


class SourceRequest(BaseModel):
    kind: str = Field(..., pattern="^(none|local|ssh_status|api)$")
    server_id: int | None = None
    tailnet: str | None = Field(default=None, max_length=255)
    api_key: str | None = Field(default=None, max_length=500)


async def _relay(session: AsyncSession, relay_id: int) -> DerpRelay:
    relay = await session.get(DerpRelay, relay_id)
    if relay is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="中继不存在")
    return relay


async def _remote(session: AsyncSession, relay: DerpRelay) -> Any:
    server = await session.get(Server, relay.server_id)
    if server is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="关联的服务器不存在")
    return await open_remote(session, server)


async def _source_remote(session: AsyncSession, relay: DerpRelay) -> Any:
    return await open_tailscale_source(session, dict(relay.tailscale_source or {}))


async def _call(session: AsyncSession, awaitable: Any) -> Any:
    try:
        return await awaitable
    except DerpOperationError as exc:
        await session.commit()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.get("/servers")
async def candidate_servers(session: AsyncSession = Depends(get_session)) -> list[dict[str, Any]]:
    servers = list((await session.scalars(select(Server).order_by(Server.id))).all())
    rows = []
    for server in servers:
        rainyun = bool(RAINYUN_RELAY["host"]) and server.host == RAINYUN_RELAY["host"]
        rows.append(
            {
                "id": server.id,
                "name": server.name,
                "host": server.host,
                "port": server.port,
                "ssh_ready": not is_local_server(server),
                "rainyun": rainyun,
                "preset": {
                    "public_host": RAINYUN_RELAY["public_host"],
                    "derp_port": RAINYUN_RELAY["derp_port"],
                    "stun_port": RAINYUN_RELAY["stun_port"],
                    "derper_unit": RAINYUN_RELAY["derper_unit"],
                    "admission_unit": RAINYUN_RELAY["admission_unit"],
                    "whitelist_path": RAINYUN_RELAY["whitelist_path"],
                    "expected_device_count": RAINYUN_RELAY["expected_device_count"],
                }
                if rainyun
                else None,
            }
        )
    return rows


@router.get("/relays")
async def list_relays(session: AsyncSession = Depends(get_session)) -> list[dict[str, Any]]:
    relays = list((await session.scalars(select(DerpRelay).order_by(DerpRelay.id))).all())
    return [await serialize_relay(session, relay) for relay in relays]


@router.post("/relays/takeover", dependencies=[Depends(require_admin)])
async def takeover(payload: TakeoverRequest, session: AsyncSession = Depends(get_session), user: User = Depends(require_admin)) -> dict[str, Any]:
    server = await session.get(Server, payload.server_id)
    if server is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="服务器不存在")
    remote = await open_remote(session, server)
    relay = await takeover_relay(session, server, payload.model_dump(), remote, operator=operator_name(user))
    return await serialize_relay(session, relay)


@router.post("/relays/{relay_id}/refresh", dependencies=[Depends(require_admin)])
async def refresh(relay_id: int, session: AsyncSession = Depends(get_session), user: User = Depends(require_admin)) -> dict[str, Any]:
    relay = await _relay(session, relay_id)
    remote = await _remote(session, relay)
    source_remote = await _source_remote(session, relay)
    await refresh_relay(session, relay, remote, operator=operator_name(user), source_remote=source_remote)
    return await serialize_relay(session, relay)


@router.get("/relays/{relay_id}")
async def get_relay(relay_id: int, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    return await serialize_relay(session, await _relay(session, relay_id))



@router.patch("/relays/{relay_id}/region", dependencies=[Depends(require_admin)])
async def update_region(
    relay_id: int,
    payload: RegionRequest,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(require_admin),
) -> dict[str, Any]:
    relay = await _relay(session, relay_id)
    await update_relay_region(session, relay, payload.derp_region_id, operator=operator_name(user))
    return await serialize_relay(session, relay)


@router.get("/relays/{relay_id}/devices")
async def list_devices(relay_id: int, session: AsyncSession = Depends(get_session)) -> list[dict[str, Any]]:
    relay = await _relay(session, relay_id)
    return [serialize_device(row) for row in await _devices(session, relay.id)]


@router.post("/relays/{relay_id}/devices", dependencies=[Depends(require_admin)])
async def create_device(relay_id: int, payload: DeviceRequest, session: AsyncSession = Depends(get_session), user: User = Depends(require_admin)) -> dict[str, Any]:
    relay = await _relay(session, relay_id)
    remote = await _remote(session, relay)
    result = await _call(session, add_device(session, relay, remote, payload.model_dump(), operator=operator_name(user), confirm=payload.confirm))
    result["relay"] = await serialize_relay(session, relay)
    return result


@router.patch("/relays/{relay_id}/devices/{device_id}", dependencies=[Depends(require_admin)])
async def patch_device(relay_id: int, device_id: int, payload: DeviceUpdateRequest, session: AsyncSession = Depends(get_session), user: User = Depends(require_admin)) -> dict[str, Any]:
    relay = await _relay(session, relay_id)
    remote = await _remote(session, relay)
    result = await _call(session, update_device(session, relay, remote, device_id, payload.model_dump(), operator=operator_name(user), confirm=payload.confirm))
    result["relay"] = await serialize_relay(session, relay)
    return result


@router.post("/relays/{relay_id}/devices/{device_id}/revoke", dependencies=[Depends(require_admin)])
async def revoke(relay_id: int, device_id: int, payload: RevokeRequest, session: AsyncSession = Depends(get_session), user: User = Depends(require_admin)) -> dict[str, Any]:
    relay = await _relay(session, relay_id)
    remote = await _remote(session, relay)
    result = await _call(
        session,
        revoke_device(session, relay, remote, device_id, operator=operator_name(user), confirm=payload.confirm, disconnect_now=payload.disconnect_now),
    )
    result["relay"] = await serialize_relay(session, relay)
    return result


class ReauthorizeRequest(BaseModel):
    confirm: bool = False


@router.post("/relays/{relay_id}/devices/{device_id}/reauthorize", dependencies=[Depends(require_admin)])
async def reauthorize(relay_id: int, device_id: int, payload: ReauthorizeRequest, session: AsyncSession = Depends(get_session), user: User = Depends(require_admin)) -> dict[str, Any]:
    relay = await _relay(session, relay_id)
    remote = await _remote(session, relay)
    result = await _call(session, reauthorize_device(session, relay, remote, device_id, operator=operator_name(user), confirm=payload.confirm))
    result["relay"] = await serialize_relay(session, relay)
    return result


@router.get("/relays/{relay_id}/changes")
async def list_changes(relay_id: int, session: AsyncSession = Depends(get_session)) -> list[dict[str, Any]]:
    relay = await _relay(session, relay_id)
    return [serialize_change(row) for row in await _changes(session, relay.id)]


@router.post("/relays/{relay_id}/changes/{change_id}/confirm", dependencies=[Depends(require_admin)])
async def confirm(relay_id: int, change_id: int, payload: ChangeRequest, session: AsyncSession = Depends(get_session), user: User = Depends(require_admin)) -> dict[str, Any]:
    relay = await _relay(session, relay_id)
    remote = await _remote(session, relay)
    result = await _call(
        session,
        confirm_change(session, relay, remote, change_id, operator=operator_name(user), confirm=payload.confirm, disconnect_now=payload.disconnect_now),
    )
    result["relay"] = await serialize_relay(session, relay)
    return result


@router.post("/relays/{relay_id}/changes/{change_id}/dismiss", dependencies=[Depends(require_admin)])
async def dismiss(relay_id: int, change_id: int, session: AsyncSession = Depends(get_session), user: User = Depends(require_admin)) -> dict[str, Any]:
    relay = await _relay(session, relay_id)
    change = await dismiss_change(session, relay, change_id, operator=operator_name(user))
    return serialize_change(change)


@router.put("/relays/{relay_id}/tailscale-source", dependencies=[Depends(require_admin)])
async def update_source(relay_id: int, payload: SourceRequest, session: AsyncSession = Depends(get_session), user: User = Depends(require_admin)) -> dict[str, Any]:
    relay = await _relay(session, relay_id)
    remote = await _remote(session, relay)
    source_remote = await open_tailscale_source(session, payload.model_dump())
    await save_tailscale_source(session, relay, payload.model_dump(), remote, source_remote, operator=operator_name(user))
    return await serialize_relay(session, relay)


@router.post("/relays/{relay_id}/tests/reject-random", dependencies=[Depends(require_admin)])
async def reject_random(relay_id: int, session: AsyncSession = Depends(get_session), user: User = Depends(require_admin)) -> dict[str, Any]:
    relay = await _relay(session, relay_id)
    result = await run_reject_test(session, relay, await _remote(session, relay), operator=operator_name(user))
    return {"result": result, "relay": await serialize_relay(session, relay)}


@router.post("/relays/{relay_id}/tests/relay", dependencies=[Depends(require_admin)])
async def relay_test(relay_id: int, session: AsyncSession = Depends(get_session), user: User = Depends(require_admin)) -> dict[str, Any]:
    relay = await _relay(session, relay_id)
    result = await run_relay_test(session, relay, await _remote(session, relay), await _source_remote(session, relay), operator=operator_name(user))
    return {"result": result, "relay": await serialize_relay(session, relay)}


@router.get("/relays/{relay_id}/audits")
async def audits(relay_id: int, session: AsyncSession = Depends(get_session)) -> list[dict[str, Any]]:
    relay = await _relay(session, relay_id)
    rows = list((await session.scalars(select(DerpAudit).where(DerpAudit.relay_id == relay.id).order_by(DerpAudit.id.desc()))).all())
    return [serialize_audit(row) for row in rows]


@router.get("/relays/{relay_id}/alerts")
async def alerts(relay_id: int, session: AsyncSession = Depends(get_session)) -> list[dict[str, Any]]:
    relay = await _relay(session, relay_id)
    rows = list((await session.scalars(select(DerpAlert).where(DerpAlert.relay_id == relay.id).order_by(DerpAlert.id.desc()))).all())
    return [serialize_alert(row) for row in rows]


@router.post("/relays/{relay_id}/alerts/{alert_id}/acknowledge", dependencies=[Depends(require_admin)])
async def acknowledge(relay_id: int, alert_id: int, session: AsyncSession = Depends(get_session), user: User = Depends(require_admin)) -> dict[str, Any]:
    relay = await _relay(session, relay_id)
    return serialize_alert(await acknowledge_alert(session, relay, alert_id, operator=operator_name(user)))


@router.get("/relays/{relay_id}/admission-log")
async def admission_log(relay_id: int, session: AsyncSession = Depends(get_session)) -> dict[str, str]:
    relay = await _relay(session, relay_id)
    return await read_admission_log(relay, await _remote(session, relay))


@router.get("/relays/{relay_id}/changes/open")
async def open_changes(relay_id: int, session: AsyncSession = Depends(get_session)) -> list[dict[str, Any]]:
    relay = await _relay(session, relay_id)
    return [serialize_change(row) for row in await _changes(session, relay.id) if row.status == "pending"]
