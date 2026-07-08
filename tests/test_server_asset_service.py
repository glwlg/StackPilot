import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.database import Base
from app.models import Server, ServerCapability
from app.services import server_asset_service
from app.services.capability_service import upsert_capability
from app.services.server_asset_service import ensure_control_plane_server


async def _session_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return async_sessionmaker(engine, expire_on_commit=False)


def _remote_server(index: int) -> Server:
    return Server(
        name=f"VPS {index}",
        host=f"10.0.0.{index}",
        port=22,
        auth_type="ssh-key",
        ssh_user="root",
        status="online",
        ssh_status="available",
        tags=["vps"],
    )


@pytest.mark.asyncio
async def test_ensure_control_plane_server_adds_deployment_host_to_existing_vps_inventory(monkeypatch):
    monkeypatch.setattr(server_asset_service.settings, "public_host", "192.168.1.100")
    session_factory = await _session_factory()
    async with session_factory() as session:
        session.add_all([_remote_server(1), _remote_server(2), _remote_server(3)])
        await session.flush()

        server = await ensure_control_plane_server(session, probe_capabilities=False)
        await ensure_control_plane_server(session, probe_capabilities=False)

        rows = (await session.execute(select(Server).order_by(Server.id))).scalars().all()

    assert len(rows) == 4
    assert server.id == 4
    assert server.name == "StackPilot 部署机"
    assert server.host == "192.168.1.100"
    assert server.auth_type == "local-docker-socket"
    assert server.status == "online"
    assert server.ssh_status == "available"
    assert "部署机" in server.tags
    assert [row.auth_type for row in rows[:3]] == ["ssh-key", "ssh-key", "ssh-key"]


@pytest.mark.asyncio
async def test_ensure_control_plane_server_does_not_rewrite_same_host_ssh_server(monkeypatch):
    monkeypatch.setattr(server_asset_service.settings, "public_host", "192.168.1.100")
    session_factory = await _session_factory()
    async with session_factory() as session:
        ssh_server = Server(
            name="美国VPS",
            host="192.168.1.100",
            port=22,
            auth_type="ssh-key",
            ssh_user="root",
            status="unchecked",
            ssh_status="unchecked",
            tags=["vps"],
        )
        session.add(ssh_server)
        await session.flush()

        deployment_server = await ensure_control_plane_server(session, probe_capabilities=False)
        rows = (await session.execute(select(Server).order_by(Server.id))).scalars().all()

    assert len(rows) == 2
    assert rows[0].id == ssh_server.id
    assert rows[0].name == "美国VPS"
    assert rows[0].host == "192.168.1.100"
    assert rows[0].auth_type == "ssh-key"
    assert rows[0].status == "unchecked"
    assert rows[0].ssh_status == "unchecked"
    assert rows[0].tags == ["vps"]
    assert deployment_server.id == rows[1].id
    assert rows[1].name == "StackPilot 部署机"
    assert rows[1].host == "192.168.1.100"
    assert rows[1].auth_type == "local-docker-socket"
    assert rows[1].status == "online"
    assert rows[1].ssh_status == "available"
    assert rows[1].tags == ["部署机"]


@pytest.mark.asyncio
async def test_ensure_control_plane_server_normalizes_existing_local_socket_record(monkeypatch):
    monkeypatch.setattr(server_asset_service.settings, "public_host", "192.168.1.100")
    session_factory = await _session_factory()
    async with session_factory() as session:
        local_server = Server(
            name="本机服务器",
            host="localhost",
            port=22,
            auth_type="local-docker-socket",
            ssh_user="root",
            status="unchecked",
            ssh_status="unchecked",
            tags=[],
        )
        session.add(local_server)
        await session.flush()

        deployment_server = await ensure_control_plane_server(session, probe_capabilities=False)
        rows = (await session.execute(select(Server).order_by(Server.id))).scalars().all()

    assert len(rows) == 1
    assert deployment_server.id == local_server.id
    assert rows[0].name == "StackPilot 部署机"
    assert rows[0].host == "192.168.1.100"
    assert rows[0].auth_type == "local-docker-socket"
    assert rows[0].status == "online"
    assert rows[0].ssh_status == "available"
    assert rows[0].tags == ["部署机"]


@pytest.mark.asyncio
async def test_control_plane_probe_keeps_docker_capability_on_deployment_host_only(monkeypatch):
    monkeypatch.setattr(server_asset_service.settings, "public_host", "192.168.1.100")

    async def fake_probe(session, server):
        await upsert_capability(session, server.id, "ssh", "available")
        await upsert_capability(session, server.id, "docker", "available")
        return []

    monkeypatch.setattr(server_asset_service, "probe_server_capabilities", fake_probe)
    session_factory = await _session_factory()
    async with session_factory() as session:
        session.add_all([_remote_server(1), _remote_server(2), _remote_server(3)])
        await session.flush()

        server = await ensure_control_plane_server(session)
        docker_rows = (
            await session.execute(select(ServerCapability).where(ServerCapability.key == "docker").order_by(ServerCapability.server_id))
        ).scalars().all()

    assert [(row.server_id, row.status) for row in docker_rows] == [(server.id, "available")]
