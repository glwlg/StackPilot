from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models import Server
from app.services.capability_service import probe_server_capabilities

LOCAL_HOSTS = {"", "localhost", "127.0.0.1", "::1", "0.0.0.0"}
CONTROL_PLANE_NAME = "host"
CONTROL_PLANE_PROVIDER = "StackPilot"
CONTROL_PLANE_TAG = "部署机"


async def ensure_control_plane_server(session: AsyncSession, *, probe_capabilities: bool = True) -> Server:
    host = _control_plane_host()
    server = await _find_control_plane_server(session)
    if server is None:
        server = Server(
            name=CONTROL_PLANE_NAME,
            host=host,
            port=22,
            auth_type="local-docker-socket",
            ssh_user="root",
            provider=CONTROL_PLANE_PROVIDER,
            region="本机",
            environment=_environment_label(),
            status="online",
            ssh_status="available",
            tags=[CONTROL_PLANE_TAG],
        )
    else:
        _apply_control_plane_identity(server, host)

    session.add(server)
    await session.flush()
    if probe_capabilities:
        await probe_server_capabilities(session, server)
    return server


async def _find_control_plane_server(session: AsyncSession) -> Server | None:
    return await session.scalar(select(Server).where(Server.auth_type == "local-docker-socket").order_by(Server.id).limit(1))


def _apply_control_plane_identity(server: Server, host: str) -> None:
    if _should_update_host(server.host, host):
        server.host = host
    if server.name in {"", "StackPilot 部署机", "本机服务器", "localhost", "Local Server"}:
        server.name = CONTROL_PLANE_NAME
    server.auth_type = "local-docker-socket"
    server.status = "online"
    server.ssh_status = "available"
    server.provider = server.provider or CONTROL_PLANE_PROVIDER
    server.region = server.region or "本机"
    server.environment = server.environment or _environment_label()
    tags = list(server.tags or [])
    if CONTROL_PLANE_TAG not in tags:
        tags.append(CONTROL_PLANE_TAG)
    server.tags = tags


def _control_plane_host() -> str:
    host = str(settings.public_host or "").strip()
    return host or "localhost"


def _should_update_host(current: str, desired: str) -> bool:
    current_host = str(current or "").strip()
    desired_host = str(desired or "").strip()
    if not desired_host:
        return False
    if current_host in LOCAL_HOSTS:
        return True
    return desired_host not in LOCAL_HOSTS and current_host != desired_host


def _environment_label() -> str:
    value = str(settings.environment or "").strip().lower()
    return "prod" if value == "production" else value or "prod"
