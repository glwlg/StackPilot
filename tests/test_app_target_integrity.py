from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.database import Base, get_session
from app.core.deps import get_current_user
from app.main import app
from app.models import AppInstance, Server
from app.services import app_instance_config, app_market, docker_target


@pytest_asyncio.fixture
async def api():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def test_session():
        async with factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    async def admin():
        return SimpleNamespace(id=1, role="admin", is_active=True)

    app.dependency_overrides[get_session] = test_session
    app.dependency_overrides[get_current_user] = admin
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            yield SimpleNamespace(client=client, factory=factory)
    finally:
        app.dependency_overrides.pop(get_session, None)
        app.dependency_overrides.pop(get_current_user, None)
        await engine.dispose()


def _instance(*, server_id=None, name="Glances", project="glances"):
    values = {
        "app_key": "glances",
        "name": name,
        "version": "4",
        "compose_project": project,
        "install_path": "",
        "status": "running",
        "container_name": project,
        "config": {"runtime": "docker"},
    }
    if server_id is not None:
        values["server_id"] = server_id
    return AppInstance(**values)


@pytest.mark.asyncio
async def test_server_with_app_cannot_be_deleted_or_change_connection_type(api):
    async with api.factory() as session:
        session.add_all([
            Server(id=5, name="host", host="localhost", auth_type="local-docker-socket"),
            Server(id=6, name="empty", host="192.0.2.6", auth_type="ssh-key"),
            _instance(server_id=5),
        ])
        await session.commit()

    deleted = await api.client.delete("/api/vps/servers/5")
    changed_type = await api.client.patch("/api/vps/servers/5", json={"auth_type": "ssh-key"})
    assert deleted.status_code == changed_type.status_code == 409
    assert "Glances" in deleted.json()["detail"]
    assert "Glances" in changed_type.json()["detail"]

    renamed = await api.client.patch("/api/vps/servers/5", json={"name": "renamed host"})
    assert renamed.status_code == 200
    assert (await api.client.delete("/api/vps/servers/6")).status_code == 200
    async with api.factory() as session:
        server = await session.get(Server, 5)
        assert server.name == "renamed host"
        assert server.auth_type == "local-docker-socket"
        assert await session.get(Server, 6) is None


@pytest.mark.asyncio
async def test_app_must_explicitly_specify_its_server(api):
    async with api.factory() as session:
        session.add(_instance())
        with pytest.raises(IntegrityError):
            await session.flush()
        await session.rollback()


@pytest.mark.asyncio
async def test_instance_status_and_configuration_use_its_existing_target(api, monkeypatch):
    async with api.factory() as session:
        session.add_all([
            Server(id=5, name="host", host="localhost", auth_type="local-docker-socket"),
            _instance(server_id=5),
            _instance(server_id=99, name="Orphan", project="orphan"),
        ])
        await session.commit()

    inspected = []

    def get_container(name):
        inspected.append((name, docker_target.current_target().server_id))
        return SimpleNamespace()

    client = SimpleNamespace(containers=SimpleNamespace(get=get_container))
    monkeypatch.setattr(app_market, "get_docker_client", lambda: client)
    monkeypatch.setattr(app_market, "summarize_container", lambda _: {"status": "running"})
    monkeypatch.setattr(app_instance_config, "configuration", lambda instance: {"instance_id": instance.id})

    response = await api.client.get("/api/marketplace/instances")
    assert response.status_code == 200
    rows = {row["name"]: row for row in response.json()}
    assert rows["Glances"]["status"] == "running"
    assert rows["Glances"]["server_id"] == 5
    assert rows["Orphan"]["status"] == "unavailable"
    assert rows["Orphan"]["service_error"] == "目标服务器不存在"
    assert inspected == [("glances", 5)]

    available = await api.client.get(f"/api/marketplace/instances/{rows['Glances']['id']}/configuration")
    missing = await api.client.get(f"/api/marketplace/instances/{rows['Orphan']['id']}/configuration")
    assert available.status_code == 200
    assert missing.status_code == 404
    assert missing.json()["detail"] == "目标服务器不存在"
