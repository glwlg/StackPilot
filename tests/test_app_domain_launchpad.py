from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import marketplace as marketplace_api, overview as overview_api
from app.core.database import Base, _ensure_sqlite_schema, _table_columns, get_session
from app.core.deps import get_current_user, require_admin
from app.main import app
from app.models import AppInstance, Server, ServerCapability
from app.services import app_market


@pytest.mark.asyncio
async def test_access_url_migration_on_fresh_and_legacy_14_column_sqlite_db(tmp_path):
    # 1. Fresh DB via Base.metadata.create_all + _ensure_sqlite_schema
    fresh_engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'fresh.db'}")
    try:
        async with fresh_engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await _ensure_sqlite_schema(conn)
            cols = await _table_columns(conn, "app_instances")
            zoraxy_cols = await _table_columns(conn, "zoraxy_connections")
            assert "access_url" in cols
            assert "encrypted_password" in zoraxy_cols
    finally:
        await fresh_engine.dispose()

    # 2. Legacy 14-column SQLite schema (without access_url, with old UNIQUE(compose_project))
    legacy_engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'legacy.db'}")
    try:
        async with legacy_engine.begin() as conn:
            await conn.exec_driver_sql(
                """
                CREATE TABLE app_instances (
                    id INTEGER PRIMARY KEY,
                    server_id INTEGER NOT NULL,
                    app_key VARCHAR(80) NOT NULL,
                    name VARCHAR(160) NOT NULL,
                    version VARCHAR(80) NOT NULL,
                    compose_project VARCHAR(120) NOT NULL UNIQUE,
                    install_path VARCHAR(500) NOT NULL,
                    status VARCHAR(40) NOT NULL,
                    url VARCHAR(500),
                    container_name VARCHAR(160),
                    host_port INTEGER,
                    config JSON NOT NULL,
                    created_at DATETIME NOT NULL,
                    updated_at DATETIME NOT NULL
                )
                """
            )
            await conn.exec_driver_sql("CREATE INDEX ix_app_instances_app_key ON app_instances (app_key)")
            await conn.exec_driver_sql(
                """
                INSERT INTO app_instances VALUES
                (8, 5, 'compose-project', 'Immich', 'v1.132.3', 'immich', '/opt/immich',
                 'running', 'http://192.168.1.10:2283', NULL, 2283,
                 '{"runtime":"compose","management":"associated"}', '2026-10-31', '2026-10-31')
                """
            )
            await _ensure_sqlite_schema(conn)
            # Idempotent second run
            await _ensure_sqlite_schema(conn)

            cols = await _table_columns(conn, "app_instances")
            assert "access_url" in cols

            rows = (
                await conn.exec_driver_sql(
                    "SELECT id, server_id, name, compose_project, url, access_url, host_port FROM app_instances"
                )
            ).all()
            assert rows == [(8, 5, "Immich", "immich", "http://192.168.1.10:2283", None, 2283)]

            indexes = (await conn.exec_driver_sql("PRAGMA index_list('app_instances')")).mappings().all()
            unique_cols = []
            for idx in indexes:
                if idx["unique"]:
                    escaped = str(idx["name"]).replace("'", "''")
                    cols_info = (await conn.exec_driver_sql(f"PRAGMA index_info('{escaped}')")).mappings().all()
                    unique_cols.append([str(c["name"]) for c in cols_info])
            assert ["server_id", "compose_project"] in unique_cols
            with pytest.raises(IntegrityError):
                await conn.exec_driver_sql(
                    """
                    INSERT INTO app_instances (id, server_id, app_key, name, version, compose_project, install_path, status, config, created_at, updated_at)
                    VALUES (9, 5, 'compose-project', 'Dup', '1', 'immich', '/opt/immich2', 'running', '{}', '2026-10-31', '2026-10-31')
                    """
                )
    finally:
        await legacy_engine.dispose()


@pytest_asyncio.fixture
async def launchpad_api_env(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'launchpad.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with factory() as session:
        server = Server(
            id=5,
            name="debian",
            host="192.168.1.10",
            port=22,
            auth_type="local-docker-socket",
            ssh_user="root",
            environment="prod",
            status="online",
            ssh_status="available",
            tags=[],
        )
        session.add(server)
        session.add(ServerCapability(server_id=5, key="docker", status="available", detail={}))
        session.add(ServerCapability(server_id=5, key="metrics", status="available", detail={}))
        session.add_all(
            [
                AppInstance(
                    id=1,
                    server_id=5,
                    app_key="glances",
                    name="Glances",
                    version="4.3",
                    compose_project="stackpilot-app-glances-e06143e465",
                    install_path="",
                    status="running",
                    url="http://192.168.1.10:32108",
                    access_url=None,
                    container_name="glances",
                    host_port=32108,
                    config={"runtime": "docker", "management": "managed"},
                ),
                AppInstance(
                    id=8,
                    server_id=5,
                    app_key="compose-project",
                    name="Immich",
                    version="latest",
                    compose_project="immich",
                    install_path="/opt/immich",
                    status="running",
                    url="http://192.168.1.10:2283",
                    access_url="https://immich.example.com",
                    container_name=None,
                    host_port=2283,
                    config={"runtime": "compose", "management": "associated"},
                ),
            ]
        )
        await session.commit()

    async def get_test_session():
        async with factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    role_holder = {"role": "admin", "authed": True}

    async def current_user():
        if not role_holder["authed"]:
            from fastapi import HTTPException

            raise HTTPException(status_code=401, detail="请先登录", headers={"WWW-Authenticate": "Bearer"})
        return SimpleNamespace(id=1, username="user", role=role_holder["role"], is_active=True)

    async def admin_user():
        user = await current_user()
        if user.role != "admin":
            from fastapi import HTTPException

            raise HTTPException(status_code=403, detail="需要管理员权限")
        return user

    app.dependency_overrides[get_session] = get_test_session
    app.dependency_overrides[get_current_user] = current_user
    app.dependency_overrides[require_admin] = admin_user
    try:
        yield SimpleNamespace(factory=factory, role_holder=role_holder)
    finally:
        app.dependency_overrides.pop(get_session, None)
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(require_admin, None)
        await engine.dispose()


@pytest.mark.asyncio
async def test_patch_access_url_partial_update_validation_and_rbac(launchpad_api_env):
    env = launchpad_api_env
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        # Unauthenticated -> 401
        env.role_holder["authed"] = False
        resp = await client.patch("/api/marketplace/instances/1/access-url", json={"access_url": "https://glances.example.com"})
        assert resp.status_code == 401

        # Non-admin -> 403
        env.role_holder["authed"] = True
        env.role_holder["role"] = "viewer"
        resp = await client.patch("/api/marketplace/instances/1/access-url", json={"access_url": "https://glances.example.com"})
        assert resp.status_code == 403
        env.role_holder["role"] = "admin"

        # Nonexistent instance -> 404
        resp = await client.patch("/api/marketplace/instances/999/access-url", json={"access_url": "https://x.example.com"})
        assert resp.status_code == 404

        # Invalid URLs rejected (422)
        for bad_url in ("ftp://immich.example.com", "javascript:alert(1)", "https://bad host.com", "https://user:pass@immich.example.com", "not-a-url"):
            resp = await client.patch("/api/marketplace/instances/8/access-url", json={"access_url": bad_url})
            assert resp.status_code == 422, bad_url

        # Partial update: updating access_url alone preserves existing instance.url
        resp = await client.patch(
            "/api/marketplace/instances/8/access-url",
            json={"access_url": "https://photos.example.com/"},
        )
        assert resp.status_code == 200
        assert resp.json() == {
            "id": 8,
            "access_url": "https://photos.example.com",
            "url": "http://192.168.1.10:2283",
        }

        # Partial update: updating lan_url alone preserves existing instance.access_url
        resp = await client.patch(
            "/api/marketplace/instances/8/access-url",
            json={"lan_url": "http://192.168.1.101:2283"},
        )
        assert resp.status_code == 200
        assert resp.json() == {
            "id": 8,
            "access_url": "https://photos.example.com",
            "url": "http://192.168.1.101:2283",
        }

        # Clearing access_url with empty string or None sets None while preserving url
        resp = await client.patch("/api/marketplace/instances/8/access-url", json={"access_url": ""})
        assert resp.status_code == 200
        assert resp.json() == {
            "id": 8,
            "access_url": None,
            "url": "http://192.168.1.101:2283",
        }

        resp = await client.patch("/api/marketplace/instances/8/access-url", json={"access_url": "https://immich.example.com"})
        assert resp.status_code == 200
        resp = await client.patch("/api/marketplace/instances/8/access-url", json={"access_url": None})
        assert resp.status_code == 200
        assert resp.json()["access_url"] is None
        assert resp.json()["url"] == "http://192.168.1.101:2283"

    async with env.factory() as session:
        row = await session.scalar(select(AppInstance).where(AppInstance.id == 8))
        assert row is not None
        assert row.access_url is None
        assert row.url == "http://192.168.1.101:2283"


@pytest.mark.asyncio
async def test_access_url_exposed_in_marketplace_and_overview_serialization(launchpad_api_env, monkeypatch):
    env = launchpad_api_env

    # Inspect instance directly
    async with env.factory() as session:
        immich = await session.get(AppInstance, 8)
        glances = await session.get(AppInstance, 1)
        assert immich is not None and glances is not None

        fake_projects = [
            {
                "name": "immich",
                "services": ["immich-server"],
                "container_count": 1,
                "running_count": 1,
                "config_files": [],
                "containers": [
                    {
                        "id": "c-immich",
                        "name": "immich-server",
                        "compose_service": "immich-server",
                        "image": "ghcr.io/immich-app/immich-server:release",
                        "status": "running",
                        "ports": [{"container": "2283/tcp", "host_port": 2283}],
                    }
                ],
            }
        ]
        inspected_immich = app_market.inspect_instance(immich, compose_projects=fake_projects)
        assert inspected_immich["access_url"] == "https://immich.example.com"
        assert inspected_immich["url"] == "http://192.168.1.10:2283"

        unavailable = marketplace_api._unavailable_market_instance(immich, "offline")
        assert unavailable["access_url"] == "https://immich.example.com"
        assert overview_api.serialize_app(immich)["access_url"] == "https://immich.example.com"
        assert overview_api.serialize_app(glances)["access_url"] is None

    # Test GET /api/marketplace/instances, /api/marketplace/instances/{id}, and /api/overview
    monkeypatch.setattr(marketplace_api, "list_compose_projects", lambda: fake_projects)
    monkeypatch.setattr(
        app_market,
        "get_docker_client",
        lambda: SimpleNamespace(
            containers=SimpleNamespace(
                get=lambda name: SimpleNamespace(
                    id="c-glances",
                    name=name,
                    status="running",
                    attrs={
                        "Id": "c-glances",
                        "State": {"Status": "running"},
                        "Config": {"Image": "nicolargo/glances:4.3", "Env": [], "Labels": {}},
                        "HostConfig": {"PortBindings": {"61208/tcp": [{"HostPort": "32108"}]}},
                        "Mounts": [],
                        "NetworkSettings": {"Networks": {}},
                    },
                )
            )
        ),
    )
    monkeypatch.setattr(app_market, "summarize_container", lambda c: {"id": c.id, "name": c.name, "status": "running", "ports": []})
    monkeypatch.setattr(
        overview_api,
        "monitoring_payload",
        lambda include_container_stats=False: {
            "system": {"hostname": "debian", "os": "Linux", "arch": "x86_64", "cpu_percent": 12, "memory": {"percent": 40}},
            "docker": {"containers": 2, "containers_running": 2, "images": 5, "volumes": 1, "networks": 2},
            "alerts": [],
        },
    )

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        list_resp = await client.get("/api/marketplace/instances")
        assert list_resp.status_code == 200
        by_name = {item["name"]: item for item in list_resp.json()}
        assert by_name["Immich"]["access_url"] == "https://immich.example.com"
        assert by_name["Immich"]["url"] == "http://192.168.1.10:2283"
        assert by_name["Glances"]["access_url"] is None
        assert by_name["Glances"]["url"] == "http://192.168.1.10:32108"

        detail_resp = await client.get("/api/marketplace/instances/8")
        assert detail_resp.status_code == 200
        assert detail_resp.json()["access_url"] == "https://immich.example.com"

        ov_resp = await client.get("/api/overview", params={"target_scope": "server:5"})
        assert ov_resp.status_code == 200
        ov_by_name = {item["name"]: item for item in ov_resp.json()["recent_apps"]}
        assert ov_by_name["Immich"]["access_url"] == "https://immich.example.com"
        assert ov_by_name["Glances"]["access_url"] is None
