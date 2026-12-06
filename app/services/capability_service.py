from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.models import Server, ServerCapability, utcnow
from app.services.runner_service import RunnerService, is_local_server, local_systemd_available
from app.services.target_service import SUPPORTED_CAPABILITIES, serialize_capability


def _run_capability_probes(runner: Any) -> tuple[Any, Any, Any, Any]:
    reuse = getattr(runner, "reuse_connection", None)
    ctx = reuse() if callable(reuse) else nullcontext()
    with ctx:
        connection = runner.connection_probe()
        resource = runner.resource_probe() if connection.status == "success" else None
        systemd = _probe_systemd(runner) if connection.status == "success" else None
        docker = _probe_docker(runner) if connection.status == "success" else None
    return connection, resource, systemd, docker


async def probe_server_capabilities(session: AsyncSession, server: Server) -> list[ServerCapability]:
    runner = await RunnerService().runner_for(session, server)
    checked_at = utcnow()
    connection, resource, systemd, docker = await run_in_threadpool(_run_capability_probes, runner)
    ssh_status = "available" if connection.status == "success" else "unavailable"
    network_status = _network_service_status(server)

    rows = [
        await upsert_capability(
            session,
            server.id,
            "ssh",
            ssh_status,
            detail={"latency_ms": connection.duration_ms, "transport": (connection.detail or {}).get("transport")},
            checked_at=checked_at,
        ),
        await upsert_capability(
            session,
            server.id,
            "sudo",
            "unknown",
            detail={"message": "尚未执行 sudo 探测"},
            checked_at=checked_at,
        ),
        await upsert_capability(
            session,
            server.id,
            "systemd",
            "available" if systemd and systemd.status == "success" else "unavailable",
            detail=systemd.to_payload() if systemd else {"message": "SSH 不可用"},
            checked_at=checked_at,
        ),
        await upsert_capability(
            session,
            server.id,
            "files",
            "available" if ssh_status == "available" else "unavailable",
            detail={"mode": "local" if is_local_server(server) else "sftp"},
            checked_at=checked_at,
        ),
        await upsert_capability(
            session,
            server.id,
            "metrics",
            "available" if resource and resource.status == "success" else "unavailable",
            detail=resource.to_payload() if resource else {"message": "SSH 不可用"},
            checked_at=checked_at,
        ),
        await upsert_capability(
            session,
            server.id,
            "docker",
            "available" if docker and docker.status == "success" else "unavailable",
            detail=docker.to_payload() if docker else {"message": "Docker 探测未执行"},
            checked_at=checked_at,
        ),
        await upsert_capability(
            session,
            server.id,
            "network_service",
            network_status,
            detail={"sing_box_status": server.sing_box_status, "nginx_status": server.nginx_status},
            checked_at=checked_at,
        ),
    ]
    await session.flush()
    return rows


async def ensure_default_capabilities(session: AsyncSession, server: Server) -> list[ServerCapability]:
    rows: list[ServerCapability] = []
    for key in SUPPORTED_CAPABILITIES:
        status = "available" if key in _default_available_capabilities(server) else "unknown"
        rows.append(await upsert_capability(session, server.id, key, status, detail={"source": "server_record"}))
    await session.flush()
    return rows


async def upsert_capability(
    session: AsyncSession,
    server_id: int,
    key: str,
    status: str,
    *,
    version: str | None = None,
    detail: dict[str, Any] | None = None,
    checked_at: datetime | None = None,
) -> ServerCapability:
    row = await session.scalar(select(ServerCapability).where(ServerCapability.server_id == server_id, ServerCapability.key == key))
    if row is None:
        row = ServerCapability(server_id=server_id, key=key)
    row.status = status
    row.version = version
    row.detail = detail or {}
    row.last_checked_at = checked_at or utcnow()
    session.add(row)
    return row


def serialize_capability_rows(rows: list[ServerCapability]) -> list[dict[str, Any]]:
    return [serialize_capability(row) for row in sorted(rows, key=lambda item: item.key)]


def _probe_systemd(runner) -> Any:
    if is_local_server(runner.server) and not local_systemd_available():
        return None
    return runner.low_risk_command("systemctl is-active ssh || systemctl is-active sshd", timeout=8, allow_composite=True)


def _probe_docker(runner) -> Any:
    command = "docker version --format '{{.Server.Version}}'"
    if not is_local_server(runner.server):
        command = (
            "env -i PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin "
            "HOME=/nonexistent DOCKER_CONFIG=/nonexistent " + command
        )
    return runner.low_risk_command(command, timeout=10, allow_composite=True)


def _network_service_status(server: Server) -> str:
    if server.sing_box_status in {"running", "available"} or server.nginx_status in {"running", "available"}:
        return "available"
    if server.sing_box_status in {"failed", "unavailable"} or server.nginx_status in {"failed", "unavailable"}:
        return "unavailable"
    return "unknown"


def _default_available_capabilities(server: Server) -> set[str]:
    available = set()
    if is_local_server(server):
        available.update({"ssh", "files", "metrics"})
    elif server.status == "online" or server.ssh_status == "available":
        available.add("ssh")
    if _network_service_status(server) == "available":
        available.add("network_service")
    return available
