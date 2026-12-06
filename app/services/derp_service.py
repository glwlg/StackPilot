"""DERP relay admission managed through an existing SSH server.

Sing-box is intentionally not consulted. A relay can be adopted from the
current whitelist only; an empty document is never written over it.
"""
from __future__ import annotations

import logging
from copy import deepcopy
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import quote

import httpx
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.database import SessionLocal
from app.models import DerpAlert, DerpAudit, DerpChange, DerpDevice, DerpRelay, OpsTask, Server, User, utcnow
from app.services.capability_service import upsert_capability
from app.services.credential_service import decrypt_secret, encrypt_secret, get_server_credential, read_server_private_key
from app.services.derp_keys import (
    DISCONNECT_WARNING,
    RAINYUN_RELAY,
    TAILNET_ISOLATION,
    NOT_CONNECTED,
    UNVERIFIABLE,
    ADMISSION_KEY_RE,
    DerpConfigError,
    TailscaleNode,
    WhitelistDevice,
    build_deploy_plan,
    clean_ip,
    compare_inventory,
    evaluate_security,
    fingerprint_public_key,
    interpret_admission,
    interpret_netcheck,
    normalize_public_key,
    observed_listen_addresses,
    admission_document_keys,
    parse_service_config,
    parse_tailscale_api_devices,
    parse_tailscale_status,
    parse_whitelist,
    port_indicator,
    raw_sha256,
    redact_admission_log,
    render_whitelist,
    short_fingerprint,
    validate_unit_name,
    validate_whitelist_path,
)
from app.services.derp_remote import LocalTailscale, SshDerpRemote, probe_ports
from app.services.runner_service import is_local_server
from app.services.task_service import create_task, set_task_state, step

logger = logging.getLogger(__name__)


class DerpOperationError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def operator_name(user: User | None) -> str:
    if user is None:
        return "系统"
    return user.display_name or user.email or "系统"


def build_takeover_spec(server: Server, payload: dict[str, Any]) -> dict[str, Any]:
    rainyun = bool(RAINYUN_RELAY["host"]) and server.host == RAINYUN_RELAY["host"]
    try:
        derp_port = int(payload.get("derp_port") or (RAINYUN_RELAY["derp_port"] if rainyun else 0))
        stun_port = int(payload.get("stun_port") or (RAINYUN_RELAY["stun_port"] if rainyun else 0))
        derper_unit = validate_unit_name(str(payload.get("derper_unit") or RAINYUN_RELAY["derper_unit"]))
        admission_unit = validate_unit_name(str(payload.get("admission_unit") or RAINYUN_RELAY["admission_unit"]))
        whitelist_path = validate_whitelist_path(str(payload.get("whitelist_path") or RAINYUN_RELAY["whitelist_path"]))
    except (DerpConfigError, TypeError, ValueError) as exc:
        message = exc.message if isinstance(exc, DerpConfigError) else "端口或服务名称无效"
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=message) from exc
    if not 1 <= derp_port <= 65535 or not 1 <= stun_port <= 65535:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="需要填写 DERP 端口和 STUN 端口")
    if derper_unit == admission_unit or "admission" in derper_unit:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="DERP 服务和准入服务必须分开")
    region = payload.get("derp_region_id")
    return {
        "name": str(payload.get("name") or (RAINYUN_RELAY["name"] if rainyun else f"{server.name} DERP")).strip()[:120],
        "public_host": str(payload.get("public_host") or (RAINYUN_RELAY["public_host"] if rainyun else server.host)).strip(),
        "derp_port": derp_port,
        "stun_port": stun_port,
        "derp_region_id": int(region) if region not in (None, "") else None,
        "derper_unit": derper_unit,
        "admission_unit": admission_unit,
        "whitelist_path": whitelist_path,
        "expected_device_count": RAINYUN_RELAY["expected_device_count"] if rainyun else None,
    }


async def open_remote(session: AsyncSession, server: Server) -> SshDerpRemote:
    if is_local_server(server):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="需要关联已有的 SSH 服务器")
    credential = await get_server_credential(session, server.id)
    assert credential is not None
    private_key = await read_server_private_key(session, server.id)
    return SshDerpRemote(server, credential, private_key)


async def open_tailscale_source(session: AsyncSession, source: dict[str, Any]) -> Any:
    kind = str(source.get("kind") or "none")
    if kind == "local":
        return LocalTailscale()
    if kind != "ssh_status" or not source.get("server_id"):
        return None
    server = await session.get(Server, int(source["server_id"]))
    if server is None or is_local_server(server):
        return None
    return await open_remote(session, server)


async def _devices(session: AsyncSession, relay_id: int) -> list[DerpDevice]:
    rows = list((await session.scalars(select(DerpDevice).where(DerpDevice.relay_id == relay_id).order_by(DerpDevice.id))).all())
    changed = False
    for row in rows:
        canonical = normalize_public_key(row.public_key)
        fingerprint = fingerprint_public_key(canonical)
        if row.public_key != canonical or row.fingerprint != fingerprint:
            row.public_key = canonical
            row.fingerprint = fingerprint
            session.add(row)
            changed = True
    if changed:
        await session.flush()
    return rows


async def _changes(session: AsyncSession, relay_id: int) -> list[DerpChange]:
    return list((await session.scalars(select(DerpChange).where(DerpChange.relay_id == relay_id).order_by(DerpChange.id.desc()))).all())


def _whitelist_device(row: DerpDevice) -> WhitelistDevice:
    public_key = normalize_public_key(row.public_key)
    return WhitelistDevice(
        name=row.name,
        public_key=public_key,
        fingerprint=fingerprint_public_key(public_key),
        ipv4=row.ipv4,
        ipv6=row.ipv6,
        tailscale_node_id=row.tailscale_node_id,
        extra=dict(row.extra or {}),
    )


def _normalized_device(device: WhitelistDevice) -> WhitelistDevice:
    public_key = normalize_public_key(device.public_key)
    return WhitelistDevice(
        name=device.name,
        public_key=public_key,
        fingerprint=fingerprint_public_key(public_key),
        ipv4=clean_ip(device.ipv4, 4),
        ipv6=clean_ip(device.ipv6, 6),
        tailscale_node_id=device.tailscale_node_id,
        extra=dict(device.extra),
    )


def _same_public_key(left: str, right: str) -> bool:
    if not left or not right:
        return False
    try:
        return normalize_public_key(left) == normalize_public_key(right)
    except DerpConfigError:
        return False


def _authorized(rows: list[DerpDevice]) -> list[WhitelistDevice]:
    return [_whitelist_device(row) for row in rows if row.authorization == "authorized"]


def _file_tracks_metadata(fmt: str) -> bool:
    return fmt == "list-devices" or fmt == "object-map" or fmt.startswith("object-devices:")


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.isoformat(timespec="seconds")


def serialize_device(row: DerpDevice) -> dict[str, Any]:
    return {
        "id": row.id,
        "relay_id": row.relay_id,
        "name": row.name,
        "public_key": row.public_key,
        "fingerprint": row.fingerprint,
        "ipv4": row.ipv4,
        "ipv6": row.ipv6,
        "authorization": row.authorization,
        "origin": row.origin,
        "tailscale_node_id": row.tailscale_node_id,
        "updated_at": _iso(row.updated_at),
    }


def serialize_change(row: DerpChange) -> dict[str, Any]:
    return {
        "id": row.id,
        "relay_id": row.relay_id,
        "kind": row.kind,
        "status": row.status,
        "title": row.title,
        "before": row.before_state or {},
        "after": row.after_state or {},
        "disconnect_allowed": row.kind == "device_removed",
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def serialize_audit(row: DerpAudit) -> dict[str, Any]:
    return {
        "id": row.id,
        "relay_id": row.relay_id,
        "operator": row.operator,
        "action": row.action,
        "before": row.before_state or {},
        "after": row.after_state or {},
        "execution_result": row.execution_result or {},
        "verification_result": row.verification_result or {},
        "task_id": row.task_id,
        "created_at": _iso(row.created_at),
    }


def serialize_alert(row: DerpAlert) -> dict[str, Any]:
    return {
        "id": row.id,
        "relay_id": row.relay_id,
        "level": row.level,
        "kind": row.kind,
        "title": row.title,
        "message": row.message,
        "status": row.status,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def serialize_task(task: OpsTask | None) -> dict[str, Any] | None:
    if task is None:
        return None
    return {
        "id": task.id,
        "status": task.status,
        "title": task.title,
        "task_type": task.task_type,
        "risk_level": task.risk_level,
        "plan": task.plan,
        "steps": task.steps,
        "result": task.result,
    }


async def serialize_relay(session: AsyncSession, relay: DerpRelay) -> dict[str, Any]:
    server = await session.get(Server, relay.server_id)
    devices = await _devices(session, relay.id)
    changes = await _changes(session, relay.id)
    open_alerts = list(
        (
            await session.scalars(
                select(DerpAlert).where(DerpAlert.relay_id == relay.id, DerpAlert.status == "open")
            )
        ).all()
    )
    probe = dict(relay.probe or {})
    source = dict(relay.tailscale_source or {})
    authorized = [row for row in devices if row.authorization == "authorized"]
    return {
        "id": relay.id,
        "server_id": relay.server_id,
        "server_name": server.name if server else "",
        "server_host": server.host if server else "",
        "server_port": server.port if server else None,
        "name": relay.name,
        "public_host": relay.public_host,
        "derp_port": relay.derp_port,
        "stun_port": relay.stun_port,
        "derp_region_id": relay.derp_region_id,
        "derper_unit": relay.derper_unit,
        "admission_unit": relay.admission_unit,
        "whitelist_path": relay.whitelist_path,
        "device_count": len(authorized),
        "revoked_count": len(devices) - len(authorized),
        "expected_device_count": relay.expected_device_count,
        "baseline_device_count": relay.baseline_device_count,
        "pending_change_count": sum(row.status == "pending" for row in changes),
        "open_alert_count": len(open_alerts),
        "last_checked_at": _iso(relay.last_checked_at),
        "compare_status": relay.compare_status,
        "compare_detail": relay.compare_detail,
        "deploy_status": relay.deploy_status,
        "ports": probe.get("ports") or {"status": "unknown", "derp_tcp": None, "stun_udp": None, "detail": "还没有检查端口"},
        "services": probe.get("services") or {},
        "identity": probe.get("identity") or {"status": "unverified", "detail": "还没有完成身份校验"},
        "relay": probe.get("relay") or {"status": "untested", "detail": "还没有做过授权设备的中继测试"},
        "security": probe.get("security") or {"checks": []},
        "reject_test": probe.get("reject_test"),
        "relay_test": probe.get("relay_test"),
        "tailscale_source": {
            "kind": source.get("kind") or "none",
            "server_id": source.get("server_id"),
            "tailnet": source.get("tailnet") or "",
            "api_key_configured": bool(relay.tailscale_api_key_encrypted),
            "status": relay.compare_status,
        },
        "acl_policy": relay.acl_policy or deepcopy(TAILNET_ISOLATION),
        "verify_client_url": relay.verify_client_url,
        "fail_open": relay.fail_open,
    }


async def _set_alert(session: AsyncSession, relay_id: int, *, dedupe_key: str, level: str, kind: str, title: str, message: str) -> None:
    row = await session.scalar(select(DerpAlert).where(DerpAlert.relay_id == relay_id, DerpAlert.dedupe_key == dedupe_key))
    if row is None:
        row = DerpAlert(relay_id=relay_id, dedupe_key=dedupe_key, level=level, kind=kind, title=title, message=message, status="open")
    else:
        row.level = level
        row.kind = kind
        row.title = title
        row.message = message
        if row.status == "resolved":
            row.status = "open"
    session.add(row)


async def _clear_alert(session: AsyncSession, relay_id: int, dedupe_key: str) -> None:
    row = await session.scalar(select(DerpAlert).where(DerpAlert.relay_id == relay_id, DerpAlert.dedupe_key == dedupe_key))
    if row is not None and row.status != "resolved":
        row.status = "resolved"
        session.add(row)


async def _audit(
    session: AsyncSession,
    relay: DerpRelay,
    *,
    operator: str,
    action: str,
    before: dict[str, Any],
    after: dict[str, Any],
    execution: dict[str, Any],
    verification: dict[str, Any],
    task_id: int | None = None,
) -> None:
    session.add(
        DerpAudit(
            relay_id=relay.id,
            operator=operator,
            action=action,
            before_state=before,
            after_state=after,
            execution_result=execution,
            verification_result=verification,
            task_id=task_id,
        )
    )
    await session.flush()


def _spec(relay: DerpRelay) -> dict[str, Any]:
    return {"derper_unit": relay.derper_unit, "admission_unit": relay.admission_unit, "whitelist_path": relay.whitelist_path}


def _service_map(snapshot: dict[str, Any]) -> dict[str, Any]:
    services = {}
    for unit, payload in (snapshot.get("services") or {}).items():
        services[unit] = {"active": payload.get("active") or "unknown", "sub": payload.get("sub") or "", "error": payload.get("error") or ""}
    return services


def _active(services: dict[str, Any], unit: str) -> bool | None:
    state = (services.get(unit) or {}).get("active")
    if state == "active":
        return True
    if state in {None, "", "unknown"}:
        return None
    return False


async def _record_service_alerts(session: AsyncSession, relay: DerpRelay, services: dict[str, Any]) -> None:
    for unit in (relay.derper_unit, relay.admission_unit):
        state = _active(services, unit)
        if state is True:
            await _clear_alert(session, relay.id, f"service:{unit}")
        else:
            detail = "无法确认是否在运行" if state is None else "已停止"
            await _set_alert(
                session,
                relay.id,
                dedupe_key=f"service:{unit}",
                level="critical" if state is False else "warning",
                kind="service_stopped",
                title=f"{unit} {detail}",
                message=f"{unit} {detail}，不能视为服务正常",
            )


def _prefer_name(existing: str, remote: str, digest: str) -> str:
    if existing and remote == short_fingerprint(digest):
        return existing
    return remote or existing


async def _merge_observed(session: AsyncSession, relay: DerpRelay, parsed_devices: list[WhitelistDevice]) -> list[str]:
    rows = await _devices(session, relay.id)
    by_key = {row.public_key: row for row in rows}
    fresh: list[str] = []
    seen: set[str] = set()
    for device in parsed_devices:
        seen.add(device.public_key)
        row = by_key.get(device.public_key)
        if row is None:
            fresh.append(device.public_key)
            session.add(
                DerpDevice(
                    relay_id=relay.id,
                    name=device.name,
                    public_key=device.public_key,
                    fingerprint=device.fingerprint,
                    ipv4=device.ipv4,
                    ipv6=device.ipv6,
                    authorization="authorized",
                    origin="remote",
                    tailscale_node_id=device.tailscale_node_id,
                    extra=dict(device.extra),
                )
            )
            continue
        row.name = _prefer_name(row.name, device.name, device.fingerprint)
        row.ipv4 = device.ipv4 or row.ipv4
        row.ipv6 = device.ipv6 or row.ipv6
        row.fingerprint = device.fingerprint
        row.authorization = "authorized"
        row.tailscale_node_id = device.tailscale_node_id or row.tailscale_node_id
        row.extra = {**dict(row.extra or {}), **dict(device.extra)}
        session.add(row)
    for row in rows:
        if row.authorization == "authorized" and row.public_key not in seen:
            row.authorization = "revoked"
            session.add(row)
    if fresh:
        await _set_alert(
            session,
            relay.id,
            dedupe_key="remote-unregistered",
            level="warning",
            kind="whitelist_anomaly",
            title="远端白名单出现未登记公钥",
            message=f"服务器上有 {len(fresh)} 个这里原先没有的公钥。已按服务器现状显示，没有把它当作新的自动授权来源。",
        )
    else:
        await _clear_alert(session, relay.id, "remote-unregistered")
    return fresh


async def _sync_changes(session: AsyncSession, relay: DerpRelay, changes: list[dict[str, Any]]) -> None:
    rows = await _changes(session, relay.id)
    pending = {(row.kind, row.match_key): row for row in rows if row.status == "pending"}
    seen: set[tuple[str, str]] = set()
    for change in changes:
        key = (str(change["kind"]), str(change["match_key"]))
        seen.add(key)
        row = pending.get(key)
        if row is None:
            session.add(
                DerpChange(
                    relay_id=relay.id,
                    kind=key[0],
                    status="pending",
                    title=str(change["title"]),
                    match_key=key[1],
                    before_state=dict(change.get("before") or {}),
                    after_state=dict(change.get("after") or {}),
                )
            )
            continue
        row.title = str(change["title"])
        row.before_state = dict(change.get("before") or {})
        row.after_state = dict(change.get("after") or {})
        session.add(row)
    for key, row in pending.items():
        if key not in seen:
            row.status = "resolved"
            session.add(row)


async def _apply_metadata(session: AsyncSession, relay: DerpRelay, metadata: list[dict[str, Any]]) -> None:
    if not metadata:
        return
    rows = {row.public_key: row for row in await _devices(session, relay.id)}
    for item in metadata:
        row = rows.get(str(item.get("public_key") or ""))
        if row is None or row.authorization != "authorized":
            continue
        row.name = str(item.get("name") or row.name)
        row.ipv4 = str(item.get("ipv4") or row.ipv4)
        row.ipv6 = str(item.get("ipv6") or row.ipv6)
        row.tailscale_node_id = str(item.get("tailscale_node_id") or row.tailscale_node_id)
        session.add(row)


async def _load_nodes(relay: DerpRelay, source_remote: Any, fetcher: Any) -> tuple[list[TailscaleNode] | None, str]:
    source = dict(relay.tailscale_source or {})
    kind = source.get("kind") or "none"
    if kind == "none":
        return None, "还没有接入 Tailscale 设备数据源"
    try:
        if kind in {"ssh_status", "local"}:
            if source_remote is None:
                return None, "设备数据源服务器不存在" if kind == "ssh_status" else "本机 Tailscale 不可用"
            text = await run_in_threadpool(source_remote.tailscale_status)
            nodes = parse_tailscale_status(text)
        elif kind == "api":
            if not relay.tailscale_api_key_encrypted or not source.get("tailnet"):
                return None, "Tailscale API 数据源不完整"
            payload = await fetcher(str(source["tailnet"]), decrypt_secret(relay.tailscale_api_key_encrypted))
            nodes = parse_tailscale_api_devices(payload)
        else:
            return None, "设备数据源无效"
    except Exception as exc:
        detail = exc.detail if isinstance(exc, HTTPException) else exc.message if isinstance(exc, DerpConfigError) else "无法获取 Tailscale 设备数据"
        return None, str(detail)
    if not nodes:
        return None, "设备数据里没有公钥，不能当作核对成功"
    return nodes, ""


async def fetch_tailscale_api_devices(tailnet: str, api_key: str) -> Any:
    url = f"https://api.tailscale.com/api/v2/tailnet/{quote(tailnet, safe='')}/devices?fields=all"
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.get(url, auth=(api_key, ""))
    if response.status_code != 200:
        raise DerpConfigError("无法获取 Tailscale 设备数据")
    return response.json()


async def _compare(session: AsyncSession, relay: DerpRelay, source_remote: Any, fetcher: Any) -> None:
    source = dict(relay.tailscale_source or {})
    if (source.get("kind") or "none") == "none":
        relay.compare_status = NOT_CONNECTED
        relay.compare_detail = "未接入设备数据源"
        existing = await session.scalar(select(DerpAlert).where(DerpAlert.relay_id == relay.id, DerpAlert.dedupe_key == "compare"))
        if existing is not None and existing.kind == "source_unavailable" and existing.status == "open":
            existing.status = "resolved"
            session.add(existing)
        session.add(relay)
        return
    nodes, error = await _load_nodes(relay, source_remote, fetcher)
    devices = await _devices(session, relay.id)
    rows = await _changes(session, relay.id)
    suppressed = {(row.kind, row.match_key) for row in rows if row.status == "dismissed"}
    result = compare_inventory(
        _authorized(devices),
        nodes,
        source_ok=nodes is not None,
        source_error=error,
        suppressed=suppressed,
        known_public_keys={row.public_key for row in devices},
    )
    relay.compare_status = str(result["status"])
    relay.compare_detail = str(result["detail"])
    if result["status"] == UNVERIFIABLE:
        await _set_alert(session, relay.id, dedupe_key="compare", level="warning", kind="source_unavailable", title="无法核对设备公钥", message=relay.compare_detail)
        return
    await _apply_metadata(session, relay, list(result["metadata"]))
    await _sync_changes(session, relay, list(result["changes"]))
    if result["changes"]:
        await _set_alert(session, relay.id, dedupe_key="compare", level="warning", kind="public_key_change", title="公钥变更等待确认", message=relay.compare_detail)
    else:
        await _clear_alert(session, relay.id, "compare")


def _compose_probe(
    relay: DerpRelay,
    *,
    services: dict[str, Any],
    ports: dict[str, Any],
    listen: list[str] | None,
    whitelist_valid: bool | None,
    fail_open: bool | None,
    previous: dict[str, Any],
) -> dict[str, Any]:
    reject_test = previous.get("reject_test") if isinstance(previous.get("reject_test"), dict) else None
    reject_status = reject_test.get("status") if reject_test else None
    security = evaluate_security(
        admission_active=_active(services, relay.admission_unit),
        listen_addresses=listen,
        fail_open=fail_open,
        whitelist_valid=whitelist_valid,
        reject_test=reject_status if reject_status in {"pass", "fail"} else None,
    )
    relay_state = previous.get("relay") if isinstance(previous.get("relay"), dict) else {"status": "untested", "detail": "还没有做过授权设备的中继测试"}
    return {
        "ports": ports,
        "services": services,
        "listen": listen,
        "security": security,
        "identity": {"status": security["identity_status"], "detail": security["detail"]},
        "relay": relay_state,
        "reject_test": reject_test,
        "relay_test": previous.get("relay_test"),
        "checked_at": utcnow().isoformat(timespec="seconds"),
    }


async def refresh_relay(
    session: AsyncSession,
    relay: DerpRelay,
    remote: Any,
    *,
    operator: str,
    source_remote: Any = None,
    port_probe: Any = probe_ports,
    audit_success: bool = True,
    fetcher: Any = fetch_tailscale_api_devices,
) -> dict[str, Any]:
    previous = dict(relay.probe or {})
    try:
        snapshot = await run_in_threadpool(remote.snapshot, _spec(relay))
    except HTTPException as exc:
        relay.compare_status = UNVERIFIABLE
        relay.compare_detail = "无法核对"
        relay.probe = _compose_probe(
            relay,
            services={},
            ports=port_indicator(None, None),
            listen=None,
            whitelist_valid=None,
            fail_open=relay.fail_open,
            previous=previous,
        )
        relay.last_checked_at = utcnow()
        await _set_alert(session, relay.id, dedupe_key="ssh", level="critical", kind="source_unavailable", title="无法读取中继", message=str(exc.detail))
        await _audit(session, relay, operator=operator, action="refresh", before={}, after={}, execution={"status": "failed", "detail": str(exc.detail)}, verification={"status": UNVERIFIABLE})
        return {"ok": False, "detail": str(exc.detail)}
    services = _service_map(snapshot)
    await _record_service_alerts(session, relay, services)
    await _clear_alert(session, relay.id, "ssh")
    config_text = "\n".join(
        f"{payload.get('exec_start') or ''}\n{payload.get('unit_text') or ''}" for payload in (snapshot.get("services") or {}).values()
    )
    config = parse_service_config(config_text)
    relay.verify_client_url = config["verify_client_url"]
    relay.fail_open = config["fail_open"]
    listen = observed_listen_addresses(config_text, relay.verify_client_url, snapshot.get("listen_text"))
    whitelist_valid: bool | None = False
    parsed = None
    try:
        if snapshot.get("whitelist_error"):
            raise DerpConfigError(str(snapshot["whitelist_error"]))
        parsed = parse_whitelist(str(snapshot.get("whitelist_text") or ""))
    except DerpConfigError as exc:
        whitelist_valid = False
        await _set_alert(session, relay.id, dedupe_key="whitelist", level="critical", kind="whitelist_anomaly", title="白名单异常", message=exc.message)
    else:
        whitelist_valid = True
        await _clear_alert(session, relay.id, "whitelist")
        relay.whitelist_format = parsed.format
        relay.whitelist_extras = dict(parsed.extras)
        relay.remote_sha256 = str(snapshot.get("whitelist_sha256") or raw_sha256(str(snapshot.get("whitelist_text") or "")))
        prior_authorized = {row.public_key for row in await _devices(session, relay.id) if row.authorization == "authorized"}
        await _merge_observed(session, relay, parsed.devices)
        remote_keys = {device.public_key for device in parsed.devices}
        if prior_authorized != remote_keys:
            missing = len(prior_authorized - remote_keys)
            extra = len(remote_keys - prior_authorized)
            await _set_alert(
                session,
                relay.id,
                dedupe_key="whitelist-count",
                level="warning",
                kind="whitelist_anomaly",
                title="白名单和当前授权不一致",
                message=f"服务器上的公钥和当前授权不一致：少 {missing} 个，多 {extra} 个。这次检查没有改写服务器文件。",
            )
        else:
            await _clear_alert(session, relay.id, "whitelist-count")
    try:
        probed = await run_in_threadpool(port_probe, relay.public_host, relay.derp_port, relay.stun_port)
        ports = port_indicator(probed.get("derp_tcp"), probed.get("stun_udp"))
    except Exception as exc:
        ports = port_indicator(None, None)
        ports["detail"] = f"端口检查失败：{exc.__class__.__name__}"
    relay.probe = _compose_probe(relay, services=services, ports=ports, listen=listen, whitelist_valid=whitelist_valid, fail_open=relay.fail_open, previous=previous)
    await _compare(session, relay, source_remote, fetcher)
    relay.last_checked_at = utcnow()
    session.add(relay)
    if audit_success:
        await _audit(
            session,
            relay,
            operator=operator,
            action="refresh",
            before={},
            after={"device_count": len(parsed.devices) if parsed else None, "sha256": relay.remote_sha256},
            execution={"status": "success"},
            verification={"status": "read", "whitelist_valid": whitelist_valid},
        )
    return {"ok": True, "whitelist_valid": whitelist_valid}


async def takeover_relay(
    session: AsyncSession,
    server: Server,
    payload: dict[str, Any],
    remote: Any,
    *,
    operator: str,
    port_probe: Any = probe_ports,
) -> DerpRelay:
    existing = await session.scalar(select(DerpRelay).where(DerpRelay.server_id == server.id))
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="这台服务器已经接管了 DERP 中继")
    if is_local_server(server):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="需要关联已有的 SSH 服务器")
    spec = build_takeover_spec(server, payload)
    try:
        snapshot = await run_in_threadpool(remote.snapshot, spec)
    except HTTPException as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"没有读到现有配置，未写入白名单：{exc.detail}") from exc
    if snapshot.get("whitelist_error"):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"{snapshot['whitelist_error']}，未写入白名单")
    try:
        parsed = parse_whitelist(str(snapshot.get("whitelist_text") or ""))
    except DerpConfigError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"{exc.message}，未写入白名单") from exc
    relay = DerpRelay(
        server_id=server.id,
        name=spec["name"],
        public_host=spec["public_host"],
        derp_port=spec["derp_port"],
        stun_port=spec["stun_port"],
        derp_region_id=spec["derp_region_id"],
        derper_unit=spec["derper_unit"],
        admission_unit=spec["admission_unit"],
        whitelist_path=spec["whitelist_path"],
        whitelist_format=parsed.format,
        whitelist_extras=dict(parsed.extras),
        remote_sha256=str(snapshot.get("whitelist_sha256") or raw_sha256(str(snapshot.get("whitelist_text") or ""))),
        baseline_device_count=len(parsed.devices),
        expected_device_count=spec["expected_device_count"],
        compare_status=NOT_CONNECTED,
        compare_detail="未接入设备数据源",
        deploy_status="none",
        probe={},
        tailscale_source={"kind": "none"},
        acl_policy=deepcopy(TAILNET_ISOLATION),
    )
    session.add(relay)
    await session.flush()
    for device in parsed.devices:
        session.add(
            DerpDevice(
                relay_id=relay.id,
                name=device.name,
                public_key=device.public_key,
                fingerprint=device.fingerprint,
                ipv4=device.ipv4,
                ipv6=device.ipv6,
                authorization="authorized",
                origin="baseline",
                tailscale_node_id=device.tailscale_node_id,
                extra=dict(device.extra),
            )
        )
    await session.flush()
    if spec["expected_device_count"] and len(parsed.devices) != spec["expected_device_count"]:
        await _set_alert(
            session,
            relay.id,
            dedupe_key="whitelist-count",
            level="warning",
            kind="whitelist_anomaly",
            title="设备数量和基线不一致",
            message=f"读取到 {len(parsed.devices)} 台设备，预期 {spec['expected_device_count']} 台。没有改写服务器文件。",
        )
    await upsert_capability(session, server.id, "derp", "available", detail={"whitelist_path": relay.whitelist_path, "devices": len(parsed.devices)})
    await refresh_relay(session, relay, remote, operator=operator, port_probe=port_probe, audit_success=False)
    await _audit(
        session,
        relay,
        operator=operator,
        action="takeover",
        before={},
        after={"device_count": len(parsed.devices), "sha256": relay.remote_sha256, "path": relay.whitelist_path},
        execution={"status": "success", "wrote": False},
        verification={"status": "read", "device_count": len(parsed.devices)},
    )
    return relay


async def _sync_authorized(session: AsyncSession, relay: DerpRelay, desired: list[WhitelistDevice], origin: str) -> None:
    rows = await _devices(session, relay.id)
    by_key = {row.public_key: row for row in rows}
    wanted = {device.public_key for device in desired}
    for device in desired:
        row = by_key.get(device.public_key)
        if row is None:
            session.add(
                DerpDevice(
                    relay_id=relay.id,
                    name=device.name,
                    public_key=device.public_key,
                    fingerprint=device.fingerprint,
                    ipv4=device.ipv4,
                    ipv6=device.ipv6,
                    authorization="authorized",
                    origin=origin,
                    tailscale_node_id=device.tailscale_node_id,
                    extra=dict(device.extra),
                )
            )
            continue
        row.name = device.name
        row.ipv4 = device.ipv4
        row.ipv6 = device.ipv6
        row.fingerprint = device.fingerprint
        already_authorized = row.authorization == "authorized"
        row.authorization = "authorized"
        if not already_authorized:
            row.origin = origin
        row.tailscale_node_id = device.tailscale_node_id
        row.extra = dict(device.extra)
        session.add(row)
    for row in rows:
        if row.public_key not in wanted and row.authorization == "authorized":
            row.authorization = "revoked"
            session.add(row)
    await session.flush()


async def deploy_whitelist(
    session: AsyncSession,
    relay: DerpRelay,
    remote: Any,
    desired: list[WhitelistDevice],
    *,
    operator: str,
    action: str,
    before: dict[str, Any],
    after: dict[str, Any],
    confirm: bool,
    disconnect_now: bool,
) -> dict[str, Any]:
    if disconnect_now and "admission" in relay.derper_unit:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="不能通过重启准入服务来断开连接")
    if not desired:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="拒绝用空白白名单覆盖现有授权")
    await _devices(session, relay.id)
    desired = [_normalized_device(device) for device in desired]
    try:
        content = render_whitelist(relay.whitelist_format, desired, relay.whitelist_extras)
        checked = parse_whitelist(content)
        wire_keys = admission_document_keys(content)
    except DerpConfigError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=exc.message) from exc
    if {device.public_key for device in checked.devices} != {device.public_key for device in desired} or set(wire_keys) != {device.public_key for device in desired}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="生成的白名单和预期公钥不一致，未写入")
    if not str(relay.verify_client_url or "").strip():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="没有本机准入地址，拒绝下发")
    plan = build_deploy_plan(relay.whitelist_path, len(desired), disconnect_now, relay.derper_unit)
    warning = DISCONNECT_WARNING if disconnect_now else ""
    if not confirm:
        return {"needs_confirmation": True, "plan": plan, "warning": warning, "device_count": len(desired), "task": None}
    if not relay.remote_sha256 or not relay.whitelist_format:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="还没有可信的远端白名单摘要，拒绝下发")
    task = await create_task(
        session,
        server_id=relay.server_id,
        title="断开 DERP 连接" if disconnect_now else "下发 DERP 白名单",
        task_type="derp_disconnect" if disconnect_now else "derp_whitelist_apply",
        source="derp",
        risk_level="high" if disconnect_now else "medium",
        plan=plan,
        status="running",
    )
    steps = [step(item["label"], "pending", item["detail"]) for item in plan]
    try:
        snapshot = await run_in_threadpool(remote.snapshot, _spec(relay))
        steps[0] = step("校验白名单", "done", f"{len(desired)} 台设备")
        if snapshot.get("whitelist_error"):
            raise DerpOperationError(status.HTTP_409_CONFLICT, f"无法读取现有白名单，未写入：{snapshot['whitelist_error']}")
        current_sha = str(snapshot.get("whitelist_sha256") or "")
        try:
            current = parse_whitelist(str(snapshot.get("whitelist_text") or ""))
        except DerpConfigError as exc:
            raise DerpOperationError(status.HTTP_409_CONFLICT, f"现有白名单无效，未写入：{exc.message}") from exc
        if not current.devices:
            raise DerpOperationError(status.HTTP_409_CONFLICT, "现有白名单为空，拒绝覆盖")
        if current_sha != relay.remote_sha256:
            raise DerpOperationError(status.HTTP_409_CONFLICT, "远端白名单已变化，请先重新读取，未写入")
        replaced = await run_in_threadpool(
            remote.replace_whitelist,
            {"path": relay.whitelist_path, "baseline_sha256": current_sha, "content": content, "verify_url": relay.verify_client_url},
        )
        admission = replaced.get("admission") or {}
        if admission.get("allow") is not True or admission.get("reject") is not True:
            raise DerpOperationError(status.HTTP_409_CONFLICT, "准入校验没有完成")
        steps[1] = step("备份现有文件", "done", str(replaced.get("backup_path") or ""))
        steps[2] = step("原子替换", "done", relay.whitelist_path)
        verified_snapshot = await run_in_threadpool(remote.snapshot, _spec(relay))
        if verified_snapshot.get("whitelist_error"):
            raise DerpOperationError(status.HTTP_409_CONFLICT, f"回读失败：{verified_snapshot['whitelist_error']}")
        verified = parse_whitelist(str(verified_snapshot.get("whitelist_text") or ""))
        if {normalize_public_key(device.public_key) for device in verified.devices} != {device.public_key for device in desired}:
            raise DerpOperationError(status.HTTP_409_CONFLICT, "回读公钥与下发内容不一致")
        if str(verified_snapshot.get("whitelist_sha256") or "") != str(replaced.get("sha256") or ""):
            raise DerpOperationError(status.HTTP_409_CONFLICT, "回读摘要与刚写入的文件不一致")
        steps[3] = step("回读核对", "done", "公钥和摘要一致")
        relay.remote_sha256 = str(verified_snapshot.get("whitelist_sha256") or "")
        relay.whitelist_format = verified.format
        relay.whitelist_extras = dict(verified.extras)
        await _sync_authorized(session, relay, desired, action)
        restart_result = None
        if disconnect_now:
            restart_result = await run_in_threadpool(remote.restart_derper, relay.derper_unit)
            if restart_result.get("active") != "active":
                raise DerpOperationError(status.HTTP_409_CONFLICT, "白名单已更新，但 DERP 服务重启后没有恢复运行")
            steps[4] = step("重启 DERP 服务", "done", relay.derper_unit)
        relay.deploy_status = "success"
        await _clear_alert(session, relay.id, "deploy")
        await set_task_state(session, task, status="success", steps=steps, result={"backup_path": replaced.get("backup_path"), "sha256": relay.remote_sha256, "restart": restart_result})
        await _audit(
            session,
            relay,
            operator=operator,
            action=action,
            before=before,
            after=after,
            execution={"status": "success", "backup_path": replaced.get("backup_path"), "restart": restart_result},
            verification={"status": "matched", "sha256": relay.remote_sha256, "device_count": len(desired), "admission": admission},
            task_id=task.id,
        )
        session.add(relay)
        return {"needs_confirmation": False, "plan": plan, "warning": warning, "task": serialize_task(task), "device_count": len(desired)}
    except HTTPException as exc:
        failure = DerpOperationError(exc.status_code, str(exc.detail))
        failed_at = next((index for index, item in enumerate(steps) if item["status"] == "pending"), len(steps) - 1)
        steps[failed_at] = step(steps[failed_at]["label"], "failed", failure.detail)
        relay.deploy_status = "failed"
        await _set_alert(session, relay.id, dedupe_key="deploy", level="critical", kind="deploy_failed", title="白名单下发失败", message=failure.detail)
        await set_task_state(session, task, status="failed", steps=steps, result={"error": failure.detail})
        await _audit(
            session,
            relay,
            operator=operator,
            action=action,
            before=before,
            after=after,
            execution={"status": "failed", "detail": failure.detail},
            verification={"status": "failed", "detail": "未关闭准入，也没有改为自动放行"},
            task_id=task.id,
        )
        session.add(relay)
        raise failure from exc
    except DerpConfigError as exc:
        failure = DerpOperationError(status.HTTP_409_CONFLICT, exc.message)
        failed_at = next((index for index, item in enumerate(steps) if item["status"] == "pending"), len(steps) - 1)
        steps[failed_at] = step(steps[failed_at]["label"], "failed", failure.detail)
        relay.deploy_status = "failed"
        await _set_alert(session, relay.id, dedupe_key="deploy", level="critical", kind="deploy_failed", title="白名单下发失败", message=failure.detail)
        await set_task_state(session, task, status="failed", steps=steps, result={"error": failure.detail})
        await _audit(session, relay, operator=operator, action=action, before=before, after=after, execution={"status": "failed", "detail": failure.detail}, verification={"status": "failed", "detail": "未关闭准入，也没有改为自动放行"}, task_id=task.id)
        session.add(relay)
        raise failure from exc
    except DerpOperationError as exc:
        failed_at = next((index for index, item in enumerate(steps) if item["status"] == "pending"), len(steps) - 1)
        steps[failed_at] = step(steps[failed_at]["label"], "failed", exc.detail)
        relay.deploy_status = "failed"
        await _set_alert(session, relay.id, dedupe_key="deploy", level="critical", kind="deploy_failed", title="白名单下发失败", message=exc.detail)
        await set_task_state(session, task, status="failed", steps=steps, result={"error": exc.detail})
        await _audit(
            session,
            relay,
            operator=operator,
            action=action,
            before=before,
            after=after,
            execution={"status": "failed", "detail": exc.detail},
            verification={"status": "failed", "detail": "未关闭准入，也没有改为自动放行"},
            task_id=task.id,
        )
        session.add(relay)
        raise


def _device_or_400(name: str, public_key: str, ipv4: str, ipv6: str, *, node_id: str = "", extra: dict[str, Any] | None = None) -> WhitelistDevice:
    try:
        canonical = normalize_public_key(public_key)
        device = WhitelistDevice(
            name=name.strip(),
            public_key=canonical,
            fingerprint=fingerprint_public_key(canonical),
            ipv4=clean_ip(ipv4, 4),
            ipv6=clean_ip(ipv6, 6),
            tailscale_node_id=node_id,
            extra=dict(extra or {}),
        )
    except DerpConfigError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=exc.message) from exc
    if not device.name or len(device.name) > 160:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="需要填写设备名称")
    return device


async def add_device(session: AsyncSession, relay: DerpRelay, remote: Any, payload: dict[str, Any], *, operator: str, confirm: bool) -> dict[str, Any]:
    device = _device_or_400(str(payload.get("name") or ""), str(payload.get("public_key") or ""), str(payload.get("ipv4") or ""), str(payload.get("ipv6") or ""))
    rows = await _devices(session, relay.id)
    if any(row.public_key == device.public_key and row.authorization == "authorized" for row in rows):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="这台设备已经在白名单中")
    desired = _authorized(rows)
    desired.append(device)
    before = {"device_count": len(desired) - 1}
    after = {"device": device.view(), "device_count": len(desired)}
    return await deploy_whitelist(session, relay, remote, desired, operator=operator, action="add_device", before=before, after=after, confirm=confirm, disconnect_now=False)


async def update_device(session: AsyncSession, relay: DerpRelay, remote: Any, device_id: int, payload: dict[str, Any], *, operator: str, confirm: bool) -> dict[str, Any]:
    row = await session.get(DerpDevice, device_id)
    if row is None or row.relay_id != relay.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="设备不存在")
    updated = _device_or_400(
        str(payload.get("name") or row.name),
        str(payload.get("public_key") or row.public_key),
        str(payload.get("ipv4") if payload.get("ipv4") is not None else row.ipv4),
        str(payload.get("ipv6") if payload.get("ipv6") is not None else row.ipv6),
        node_id=row.tailscale_node_id,
        extra=dict(row.extra or {}),
    )
    rows = await _devices(session, relay.id)
    if any(item.id != row.id and item.public_key == updated.public_key and item.authorization == "authorized" for item in rows):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="这个公钥已经授权给另一台设备")
    key_changed = updated.public_key != row.public_key
    metadata_changed = (updated.name, updated.ipv4, updated.ipv6) != (row.name, row.ipv4, row.ipv6)
    if not key_changed and not (_file_tracks_metadata(relay.whitelist_format) and metadata_changed):
        before = _whitelist_device(row).view()
        row.name = updated.name
        row.ipv4 = updated.ipv4
        row.ipv6 = updated.ipv6
        session.add(row)
        await _audit(session, relay, operator=operator, action="update_device", before=before, after=updated.view(), execution={"status": "success", "wrote": False}, verification={"status": "not_required"})
        return {"needs_confirmation": False, "device": serialize_device(row), "task": None}
    desired = []
    for item in _authorized(rows):
        desired.append(updated if item.public_key == row.public_key else item)
    if row.authorization != "authorized":
        desired.append(updated)
    return await deploy_whitelist(
        session,
        relay,
        remote,
        desired,
        operator=operator,
        action="update_device",
        before=_whitelist_device(row).view(),
        after=updated.view(),
        confirm=confirm,
        disconnect_now=False,
    )


async def revoke_device(session: AsyncSession, relay: DerpRelay, remote: Any, device_id: int, *, operator: str, confirm: bool, disconnect_now: bool) -> dict[str, Any]:
    row = await session.get(DerpDevice, device_id)
    if row is None or row.relay_id != relay.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="设备不存在")
    if row.authorization != "authorized":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="这台设备不在授权中")
    desired = [device for device in _authorized(await _devices(session, relay.id)) if device.public_key != row.public_key]
    return await deploy_whitelist(
        session,
        relay,
        remote,
        desired,
        operator=operator,
        action="revoke_device",
        before=_whitelist_device(row).view(),
        after={"authorization": "revoked", "disconnect_now": disconnect_now},
        confirm=confirm,
        disconnect_now=disconnect_now,
    )


async def reauthorize_device(session: AsyncSession, relay: DerpRelay, remote: Any, device_id: int, *, operator: str, confirm: bool) -> dict[str, Any]:
    row = await session.get(DerpDevice, device_id)
    if row is None or row.relay_id != relay.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="设备不存在")
    if row.authorization == "authorized":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="这台设备已经在授权中")
    updated = _device_or_400(row.name, row.public_key, row.ipv4, row.ipv6, node_id=row.tailscale_node_id, extra=dict(row.extra or {}))
    rows = await _devices(session, relay.id)
    if any(item.id != row.id and item.public_key == updated.public_key and item.authorization == "authorized" for item in rows):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="这个公钥已经授权给另一台设备")
    desired = _authorized(rows)
    desired.append(updated)
    return await deploy_whitelist(
        session,
        relay,
        remote,
        desired,
        operator=operator,
        action="reauthorize_device",
        before={"authorization": "revoked", **updated.view()},
        after={"authorization": "authorized", **updated.view()},
        confirm=confirm,
        disconnect_now=False,
    )


async def confirm_change(session: AsyncSession, relay: DerpRelay, remote: Any, change_id: int, *, operator: str, confirm: bool, disconnect_now: bool) -> dict[str, Any]:
    change = await session.get(DerpChange, change_id)
    if change is None or change.relay_id != relay.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="待处理项不存在")
    if change.status != "pending":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="这个待处理项已经处理过")
    if disconnect_now and change.kind != "device_removed":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="只有撤销已授权设备时才能立即断开")
    desired = _authorized(await _devices(session, relay.id))
    before = dict(change.before_state or {})
    after = dict(change.after_state or {})
    if change.kind == "unknown_device":
        desired.append(_device_or_400(str(after.get("name") or "未命名设备"), str(after.get("public_key") or ""), str(after.get("ipv4") or ""), str(after.get("ipv6") or ""), node_id=str(after.get("tailscale_node_id") or "")))
    elif change.kind in {"key_rotation", "relogin"}:
        replacement = _device_or_400(str(after.get("name") or before.get("name") or "设备"), str(after.get("public_key") or ""), str(after.get("ipv4") or ""), str(after.get("ipv6") or ""), node_id=str(after.get("tailscale_node_id") or ""))
        desired = [replacement if _same_public_key(device.public_key, str(before.get("public_key") or "")) else device for device in desired]
    elif change.kind == "device_removed":
        desired = [device for device in desired if not _same_public_key(device.public_key, str(before.get("public_key") or ""))]
    else:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="不支持的变更类型")
    result = await deploy_whitelist(
        session,
        relay,
        remote,
        desired,
        operator=operator,
        action="confirm_change",
        before=before,
        after=after,
        confirm=confirm,
        disconnect_now=disconnect_now,
    )
    if result.get("needs_confirmation"):
        return result
    change.status = "applied"
    session.add(change)
    pending = [row for row in await _changes(session, relay.id) if row.status == "pending"]
    if relay.compare_status == UNVERIFIABLE:
        if pending:
            relay.compare_detail = f"无法核对。还有 {len(pending)} 项待确认"
        session.add(relay)
        return result
    if pending:
        relay.compare_status = "pending"
        relay.compare_detail = f"还有 {len(pending)} 项公钥变更等待确认"
        await _set_alert(
            session,
            relay.id,
            dedupe_key="compare",
            level="warning",
            kind="public_key_change",
            title="公钥变更等待确认",
            message=relay.compare_detail,
        )
    else:
        relay.compare_status = "normal"
        relay.compare_detail = "已核对，公钥没有变化"
        await _clear_alert(session, relay.id, "compare")
    session.add(relay)
    return result


async def dismiss_change(session: AsyncSession, relay: DerpRelay, change_id: int, *, operator: str) -> DerpChange:
    change = await session.get(DerpChange, change_id)
    if change is None or change.relay_id != relay.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="待处理项不存在")
    if change.status != "pending":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="这个待处理项已经处理过")
    change.status = "dismissed"
    session.add(change)
    await _audit(
        session,
        relay,
        operator=operator,
        action="dismiss_change",
        before=dict(change.before_state or {}),
        after=dict(change.after_state or {}),
        execution={"status": "success", "wrote": False},
        verification={"status": "not_required", "detail": "未修改授权"},
    )
    remaining = [row for row in await _changes(session, relay.id) if row.status == "pending" and row.id != change.id]
    if relay.compare_status == UNVERIFIABLE:
        if remaining:
            relay.compare_detail = f"无法核对。还有 {len(remaining)} 项待确认"
        session.add(relay)
        return change
    if remaining:
        relay.compare_status = "pending"
        relay.compare_detail = f"{len(remaining)} 项公钥变更等待确认"
    else:
        relay.compare_status = "normal"
        relay.compare_detail = "已核对，公钥没有变化"
        await _clear_alert(session, relay.id, "compare")
    session.add(relay)
    return change


async def save_tailscale_source(session: AsyncSession, relay: DerpRelay, payload: dict[str, Any], remote: Any, source_remote: Any, *, operator: str, port_probe: Any = probe_ports, fetcher: Any = fetch_tailscale_api_devices) -> DerpRelay:
    kind = str(payload.get("kind") or "none")
    if kind not in {"none", "ssh_status", "api", "local"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="设备数据源类型无效")
    source: dict[str, Any] = {"kind": kind}
    if kind == "ssh_status":
        server_id = int(payload.get("server_id") or 0)
        server = await session.get(Server, server_id)
        if server is None or is_local_server(server):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="需要选择已有的 SSH 服务器作为设备数据源")
        source["server_id"] = server.id
    elif kind == "api":
        tailnet = str(payload.get("tailnet") or "").strip()
        if not tailnet:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="需要填写 Tailnet")
        source["tailnet"] = tailnet
        api_key = str(payload.get("api_key") or "").strip()
        if api_key:
            relay.tailscale_api_key_encrypted = encrypt_secret(api_key)
        elif not relay.tailscale_api_key_encrypted:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="需要填写 Tailscale API 密钥")
    elif kind == "local":
        pass
    else:
        relay.tailscale_api_key_encrypted = None
    relay.tailscale_source = source
    relay.compare_status = UNVERIFIABLE
    relay.compare_detail = "还没有完成核对"
    session.add(relay)
    await _audit(session, relay, operator=operator, action="update_source", before={}, after={"kind": kind, "server_id": source.get("server_id"), "tailnet": source.get("tailnet", "")}, execution={"status": "success"}, verification={"status": UNVERIFIABLE})
    await refresh_relay(session, relay, remote, operator=operator, source_remote=source_remote, port_probe=port_probe, fetcher=fetcher, audit_success=False)
    return relay


async def run_reject_test(session: AsyncSession, relay: DerpRelay, remote: Any, *, operator: str) -> dict[str, Any]:
    import os
    import base64

    if not relay.verify_client_url:
        result = {"status": "untested", "passed": False, "detail": "没有读到本机准入地址，不能把端口可达当成身份校验正常"}
    else:
        random_key = normalize_public_key(base64.b64encode(os.urandom(32)).decode("ascii"))
        if ADMISSION_KEY_RE.fullmatch(random_key) is None:
            result = {"status": "fail", "passed": False, "detail": "随机公钥不是准入服务接受的十六进制"}
        else:
            try:
                response = await run_in_threadpool(remote.admit, relay.verify_client_url, random_key)
            except HTTPException as exc:
                result = {"status": "untested", "passed": False, "detail": str(exc.detail)}
            else:
                result = interpret_admission(response.get("status_code"), str(response.get("body") or ""), expect="reject")
                if response.get("error") and result["status"] != "pass":
                    result = {"status": "untested", "passed": False, "detail": str(response["error"])}
    probe = dict(relay.probe or {})
    probe["reject_test"] = result
    whitelist_valid: bool | None = None
    for item in (probe.get("security") or {}).get("checks") or []:
        if item.get("key") == "whitelist":
            whitelist_valid = True if item.get("status") == "pass" else False if item.get("status") == "fail" else None
    listen = probe.get("listen")
    security = evaluate_security(
        admission_active=_active(probe.get("services") or {}, relay.admission_unit),
        listen_addresses=listen if isinstance(listen, list) else None,
        fail_open=relay.fail_open,
        whitelist_valid=whitelist_valid,
        reject_test=result["status"] if result["status"] in {"pass", "fail"} else None,
    )
    probe["security"] = security
    probe["identity"] = {"status": security["identity_status"], "detail": security["detail"]}
    relay.probe = probe
    if result["status"] == "fail":
        await _set_alert(session, relay.id, dedupe_key="reject-test", level="critical", kind="whitelist_anomaly", title="随机公钥没有被拒绝", message=result["detail"])
    elif result["status"] == "pass":
        await _clear_alert(session, relay.id, "reject-test")
    await _audit(session, relay, operator=operator, action="reject_test", before={}, after={"public_key_saved": False}, execution=result, verification={"status": result["status"], "detail": result["detail"]})
    session.add(relay)
    return result


async def run_relay_test(session: AsyncSession, relay: DerpRelay, remote: Any, source_remote: Any, *, operator: str) -> dict[str, Any]:
    rows = [row for row in await _devices(session, relay.id) if row.authorization == "authorized"]
    if not rows or not relay.verify_client_url:
        admission = {"status": "untested", "passed": False, "detail": "没有已授权设备或本机准入地址，无法做授权设备测试"}
    else:
        try:
            response = await run_in_threadpool(remote.admit, relay.verify_client_url, normalize_public_key(rows[0].public_key))
            admission = interpret_admission(response.get("status_code"), str(response.get("body") or ""), expect="allow")
            if response.get("error"):
                admission = {"status": "untested", "passed": False, "detail": str(response["error"])}
        except HTTPException as exc:
            admission = {"status": "untested", "passed": False, "detail": str(exc.detail)}
    source = dict(relay.tailscale_source or {})
    if source.get("kind") not in {"ssh_status", "local"} or source_remote is None:
        relay_result = {"status": "unknown", "detail": "没有可用的授权设备来做中继测试，不能把端口可达当成通信正常"}
    else:
        try:
            output = await run_in_threadpool(source_remote.tailscale_netcheck)
            relay_result = interpret_netcheck(output, relay.public_host, relay.derp_region_id)
        except HTTPException as exc:
            relay_result = {"status": "unknown", "detail": str(exc.detail)}
    if admission["status"] == "fail":
        relay_result = {"status": "failed", "detail": admission["detail"]}
    elif relay_result["status"] == "normal" and admission["status"] != "pass":
        relay_result = {"status": "unknown", "detail": "中继探测有结果，但授权设备还没有通过准入，不能视为通信正常"}
    probe = dict(relay.probe or {})
    probe["relay_test"] = {"admission": admission, "relay": relay_result}
    probe["relay"] = relay_result
    relay.probe = probe
    if relay_result["status"] == "failed":
        await _set_alert(session, relay.id, dedupe_key="relay-test", level="critical", kind="deploy_failed", title="授权设备中继测试失败", message=relay_result["detail"])
    elif relay_result["status"] == "normal":
        await _clear_alert(session, relay.id, "relay-test")
    await _audit(session, relay, operator=operator, action="relay_test", before={}, after={"device": rows[0].fingerprint if rows else ""}, execution={"admission": admission, "relay": relay_result}, verification={"status": relay_result["status"]})
    session.add(relay)
    return probe["relay_test"]


async def read_admission_log(relay: DerpRelay, remote: Any) -> dict[str, str]:
    try:
        text = await run_in_threadpool(remote.admission_log, relay.admission_unit)
    except HTTPException as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc.detail)) from exc
    return {"scope": "admission", "unit": relay.admission_unit, "log": redact_admission_log(text)}



async def update_relay_region(session: AsyncSession, relay: DerpRelay, region_id: int, *, operator: str) -> DerpRelay:
    if not 1 <= int(region_id) <= 65535:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="需要填写 DERP 区域编号")
    before = {"derp_region_id": relay.derp_region_id}
    relay.derp_region_id = int(region_id)
    session.add(relay)
    await _audit(
        session,
        relay,
        operator=operator,
        action="update_region",
        before=before,
        after={"derp_region_id": relay.derp_region_id},
        execution={"status": "success", "wrote": False},
        verification={"status": "not_required"},
    )
    return relay


async def acknowledge_alert(session: AsyncSession, relay: DerpRelay, alert_id: int, *, operator: str) -> DerpAlert:
    row = await session.get(DerpAlert, alert_id)
    if row is None or row.relay_id != relay.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="提醒不存在")
    if row.status == "open":
        row.status = "acknowledged"
        session.add(row)
        await _audit(session, relay, operator=operator, action="acknowledge_alert", before={"status": "open"}, after={"status": "acknowledged", "title": row.title}, execution={"status": "success"}, verification={"status": "not_required"})
    return row


async def refresh_due_relays() -> None:
    async with SessionLocal() as session:
        relays = list((await session.scalars(select(DerpRelay).order_by(DerpRelay.id))).all())
        now = utcnow()
        for relay in relays:
            interval = max(5, int(relay.compare_interval_minutes or 30))
            if relay.last_checked_at is not None and relay.last_checked_at > now - timedelta(minutes=interval):
                continue
            try:
                server = await session.get(Server, relay.server_id)
                if server is None:
                    raise HTTPException(status_code=404, detail="关联的服务器不存在")
                remote = await open_remote(session, server)
                source_remote = await open_tailscale_source(session, dict(relay.tailscale_source or {}))
                await refresh_relay(session, relay, remote, operator="系统", source_remote=source_remote, audit_success=False)
            except Exception as exc:
                logger.exception("derp refresh failed for relay %s", relay.id)
                relay.compare_status = UNVERIFIABLE
                relay.compare_detail = "无法核对"
                relay.last_checked_at = now
                detail = exc.detail if isinstance(exc, HTTPException) else "无法读取中继"
                await _set_alert(session, relay.id, dedupe_key="ssh", level="critical", kind="source_unavailable", title="无法核对中继状态", message=str(detail))
                session.add(relay)
            await session.commit()


async def run_derp_scheduler(stop_event: Any) -> None:
    import asyncio

    while not stop_event.is_set():
        try:
            await refresh_due_relays()
        except Exception:
            logger.exception("derp scheduler failed")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=60)
        except TimeoutError:
            pass
