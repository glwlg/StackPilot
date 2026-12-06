from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
import os
import socket
import sys
import threading
import time
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
import uvicorn
from mcp import ClientSession
from mcp.client.sse import sse_client
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import main as app_main
from app.api import overview as overview_api
from app.core import database as core_db
from app.core.config import settings
from app.core.database import Base
from app.core.security import create_access_token, hash_password
from app.mcp import http as mcp_http, server as mcp_server_mod
from app.models import AppInstance, Server, ServerCapability, ServerCredential, User, ZoraxyConnection
from app.services import app_market, docker_target, managed_compose, zoraxy_service
from app.services.credential_service import encrypt_secret
from tests.test_zoraxy_integration import FakeZoraxyServer, TEST_ZORAXY_PASSWORD


EXPECTED_ZORAXY_TOOLS = {
    "zoraxy_get_connection",
    "zoraxy_test_connection",
    "zoraxy_list_proxy_rules",
    "zoraxy_create_proxy_rule",
    "zoraxy_update_proxy_rule",
    "zoraxy_delete_proxy_rule",
    "zoraxy_sync_app_domains",
}

EXPECTED_STACKPILOT_TOOLS = {
    "stackpilot_overview",
    "stackpilot_list_servers",
    "stackpilot_check_server",
    "stackpilot_list_apps",
    "stackpilot_get_app",
    "stackpilot_set_app_access_url",
    "stackpilot_compose_action",
    "stackpilot_list_containers",
    "stackpilot_container_action",
    "stackpilot_container_logs",
    "stackpilot_list_tasks",
}


def _parse_tool_result(result) -> dict:
    assert not result.is_error, f"MCP tool returned error: {result.content}"
    structured = getattr(result, "structured_content", None)
    if structured is not None:
        return structured
    texts = [getattr(item, "text", "") for item in result.content if getattr(item, "text", None)]
    assert texts, "Expected text or structured_content from MCP tool"
    return json.loads("\n".join(texts))


def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


async def _seed_mcp_db(factory: async_sessionmaker) -> dict[str, int]:
    async with factory() as session:
        admin = User(
            id=1,
            email="mcpadmin@example.com",
            display_name="MCP Admin",
            role="admin",
            hashed_password=hash_password("AdminPass!123"),
            is_active=True,
        )
        viewer = User(
            id=2,
            email="mcpviewer@example.com",
            display_name="MCP Viewer",
            role="viewer",
            hashed_password=hash_password("ViewerPass!123"),
            is_active=True,
        )
        inactive_admin = User(
            id=3,
            email="mcpdisabled@example.com",
            display_name="Disabled Admin",
            role="admin",
            hashed_password=hash_password("DisabledPass!123"),
            is_active=False,
        )
        session.add_all([admin, viewer, inactive_admin])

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
            tags=["local"],
        )
        session.add(server)
        session.add(
            ServerCredential(
                server_id=5,
                auth_type="ssh-key",
                username="root",
                encrypted_private_key=encrypt_secret("PRIVATE-SSH-KEY-DO-NOT-LEAK"),
                passphrase_secret_ref="SSH-PASSPHRASE-DO-NOT-LEAK",
            )
        )
        session.add_all(
            [
                ServerCapability(server_id=5, key="docker", status="available", detail={}),
                ServerCapability(server_id=5, key="metrics", status="available", detail={}),
            ]
        )

        immich = AppInstance(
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
            config={
                "runtime": "compose",
                "management": "managed",
                "compose_context": {"working_dir": "/opt/immich", "files": ["/opt/immich/compose.yaml"], "env_files": [], "profiles": []},
                "compose_revision": "rev-immich-001",
                "environment": {"DB_PASSWORD": "super-secret-db-password", "PUBLIC_URL": "https://immich.example.com"},
            },
        )
        glances = AppInstance(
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
        )
        session.add_all([immich, glances])

        session.add(
            ZoraxyConnection(
                name="FakeZoraxy",
                base_url="http://127.0.0.1:18000",
                username="testadmin",
                encrypted_password=encrypt_secret(TEST_ZORAXY_PASSWORD),
                verify_tls=False,
                public_scheme="https",
            )
        )
        await session.commit()
    return {"admin_id": 1, "viewer_id": 2, "inactive_id": 3, "server_id": 5, "immich_id": 8}


@pytest.mark.asyncio
async def test_mcp_stdio_subprocess_discovery_execution_and_clean_stdout(tmp_path):
    db_path = tmp_path / "mcp_stdio.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    await _seed_mcp_db(factory)
    await engine.dispose()

    env = {
        **os.environ,
        "STACKPILOT_ENVIRONMENT": "development",
        "STACKPILOT_SECRET_KEY": settings.secret_key,
        "STACKPILOT_DATABASE_URL": f"sqlite+aiosqlite:///{db_path}",
        "STACKPILOT_DATA_DIR": str(tmp_path / "data"),
        "STACKPILOT_MANAGED_APPS_DIR": str(tmp_path / "apps"),
        "STACKPILOT_FILE_WORKSPACE_DIR": str(tmp_path / "files"),
        "STACKPILOT_BACKUP_DIR": str(tmp_path / "backups"),
    }
    params = StdioServerParameters(command=sys.executable, args=["-m", "app.mcp"], env=env)

    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as mcp_session:
            init_result = await mcp_session.initialize()
            assert init_result.server_info.name == "StackPilot"

            tools_result = await mcp_session.list_tools()
            tool_names = {tool.name for tool in tools_result.tools}
            assert EXPECTED_ZORAXY_TOOLS <= tool_names
            assert EXPECTED_STACKPILOT_TOOLS <= tool_names

            conn_res = _parse_tool_result(await mcp_session.call_tool("zoraxy_get_connection", {}))
            assert conn_res["configured"] is True
            assert conn_res["has_password"] is True
            assert TEST_ZORAXY_PASSWORD not in json.dumps(conn_res)
            assert "encrypted_password" not in json.dumps(conn_res).lower()

            servers_res = _parse_tool_result(await mcp_session.call_tool("stackpilot_list_servers", {}))
            assert servers_res["count"] == 1
            assert servers_res["servers"][0]["name"] == "debian"
            assert "PRIVATE-SSH-KEY-DO-NOT-LEAK" not in json.dumps(servers_res)
            assert "SSH-PASSPHRASE-DO-NOT-LEAK" not in json.dumps(servers_res)

            apps_res = _parse_tool_result(await mcp_session.call_tool("stackpilot_list_apps", {"server_id": 5}))
            assert apps_res["count"] == 2
            serialized_apps = json.dumps(apps_res, ensure_ascii=False)
            assert "super-secret-db-password" not in serialized_apps
            by_name = {item["name"]: item for item in apps_res["apps"]}
            assert by_name["Immich"]["access_url"] == "https://immich.example.com"
            assert by_name["Immich"]["url"] == "http://192.168.1.10:2283"

            updated = _parse_tool_result(
                await mcp_session.call_tool(
                    "stackpilot_set_app_access_url",
                    {"instance_id": 8, "access_url": "https://photos.example.com"},
                )
            )
            assert updated["access_url"] == "https://photos.example.com"
            assert updated["url"] == "http://192.168.1.10:2283"

            tasks_res = _parse_tool_result(await mcp_session.call_tool("stackpilot_list_tasks", {"limit": 5}))
            assert "tasks" in tasks_res and "batches" in tasks_res


@pytest_asyncio.fixture
async def mcp_http_env(tmp_path, monkeypatch):
    db_path = tmp_path / "mcp_http.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    ids = await _seed_mcp_db(factory)

    monkeypatch.setattr(core_db, "engine", engine)
    monkeypatch.setattr(core_db, "SessionLocal", factory)
    monkeypatch.setattr(mcp_http, "SessionLocal", factory)
    monkeypatch.setattr(mcp_server_mod, "SessionLocal", factory)
    monkeypatch.setattr(app_main, "SessionLocal", factory)

    static_mcp_token = "fake-static-mcp-bearer-token-999"
    monkeypatch.setattr(mcp_http.settings, "mcp_token", static_mcp_token)

    fake_zoraxy = FakeZoraxyServer(
        global_tls=True,
        initial_rules=[
            {
                "ProxyType": 1,
                "RootOrMatchingDomain": "immich.example.com",
                "MatchingDomainAlias": [],
                "ActiveOrigins": [
                    {
                        "OriginIpOrDomain": "immich-server:2283",
                        "RequireTLS": False,
                        "SkipCertValidations": False,
                        "SkipWebSocketOriginCheck": True,
                        "Weight": 0,
                        "MaxConn": 0,
                        "RespTimeout": 0,
                    }
                ],
                "InactiveOrigins": [],
                "Disabled": False,
                "BypassGlobalTLS": False,
                "DisableWebSocket": False,
                "Tags": [],
            }
        ],
    )
    RealClient = zoraxy_service.ZoraxyClient

    class PatchedZoraxyClient(RealClient):
        def __init__(self, *args, **kwargs):
            if kwargs.get("transport") is None:
                kwargs["transport"] = fake_zoraxy.transport()
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(zoraxy_service, "ZoraxyClient", PatchedZoraxyClient)

    # Mock Docker & monitoring backends for deterministic MCP tool execution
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
    monkeypatch.setattr(zoraxy_service, "is_local_server", lambda _s: True)
    monkeypatch.setattr(zoraxy_service, "list_compose_projects", lambda: fake_projects)
    monkeypatch.setattr(zoraxy_service, "list_containers", lambda *_a, **_kw: [])
    monkeypatch.setattr(mcp_server_mod.docker_service, "list_compose_projects", lambda: fake_projects)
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
            "system": {"hostname": "debian", "os": "Linux", "arch": "x86_64", "cpu_percent": 15, "memory": {"percent": 42}},
            "docker": {"containers": 2, "containers_running": 2, "images": 4, "volumes": 1, "networks": 2},
            "alerts": [],
        },
    )

    compose_calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        managed_compose,
        "preview",
        lambda project, _context: {"revision": "rev-immich-001", "runtime_revision": "rt-001", "project": project},
    )

    def fake_compose_action(instance, action, revision, runtime_revision):
        compose_calls.append((instance.compose_project, action))
        return {"project": instance.compose_project, "action": action, "revision": revision, "runtime_revision": runtime_revision}

    monkeypatch.setattr(managed_compose, "action", fake_compose_action)

    monkeypatch.setattr(docker_target, "make_target", lambda _s, server: asyncio.sleep(0, result=docker_target.DockerTarget(server.id)))

    admin_jwt = create_access_token(str(ids["admin_id"]), {"username": "mcpadmin", "role": "admin"})
    viewer_jwt = create_access_token(str(ids["viewer_id"]), {"username": "mcpviewer", "role": "viewer"})
    inactive_jwt = create_access_token(str(ids["inactive_id"]), {"username": "mcpdisabled", "role": "admin"})

    try:
        yield SimpleNamespace(
            engine=engine,
            factory=factory,
            fake_zoraxy=fake_zoraxy,
            compose_calls=compose_calls,
            admin_jwt=admin_jwt,
            viewer_jwt=viewer_jwt,
            inactive_jwt=inactive_jwt,
            static_mcp_token=static_mcp_token,
        )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_mcp_http_auth_rbac_status_codes_and_host_headers_over_asgi(mcp_http_env):
    env = mcp_http_env
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app_main.app), base_url="http://test") as client:
        # Unauthenticated requests to /mcp, /mcp/sse, /mcp/messages/ must return 401 with WWW-Authenticate
        for method, path in (
            ("GET", "/mcp"),
            ("POST", "/mcp"),
            ("GET", "/mcp/sse"),
            ("POST", "/mcp/messages/"),
            ("POST", "/mcp/messages"),
        ):
            resp = await client.request(method, path)
            assert resp.status_code == 401, f"{method} {path} returned {resp.status_code}"
            assert resp.headers.get("www-authenticate") == "Bearer"

        # Invalid Bearer / non-Bearer / inactive user -> 401
        for header in ("Bearer invalid-token", "Basic dXNlcjpwYXNz", "Bearer ", f"Bearer {env.inactive_jwt}"):
            resp = await client.post("/mcp", headers={"Authorization": header})
            assert resp.status_code == 401
            assert resp.headers.get("www-authenticate") == "Bearer"

        # Active non-admin user JWT -> 403
        resp = await client.post("/mcp", headers={"Authorization": f"Bearer {env.viewer_jwt}"})
        assert resp.status_code == 403

        # Non-localhost Host headers must NOT trigger 421 Misdirected Request
        init_payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "pytest", "version": "1.0"},
            },
        }
        for host_header in ("192.168.1.10:32180", "sp.example.com", "test"):
            resp = await client.post(
                "/mcp",
                headers={
                    "Authorization": f"Bearer {env.admin_jwt}",
                    "Host": host_header,
                    "Accept": "application/json, text/event-stream",
                },
                json=init_payload,
            )
            assert resp.status_code != 421
            assert resp.status_code == 200


@pytest.mark.asyncio
async def test_mcp_streamable_http_asgi_with_jwt_and_static_token(mcp_http_env):
    env = mcp_http_env

    for label, token, host in (
        ("admin_jwt", env.admin_jwt, "192.168.1.10:32180"),
        ("static_mcp_token", env.static_mcp_token, "sp.example.com"),
    ):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_main.app),
            base_url=f"http://{host}",
            headers={"Authorization": f"Bearer {token}"},
        ) as http_client:
            async with streamable_http_client(
                f"http://{host}/mcp",
                http_client=http_client,
                terminate_on_close=False,
            ) as (read_stream, write_stream):
                async with ClientSession(read_stream, write_stream) as mcp_session:
                    await mcp_session.initialize()
                    tools = {t.name for t in (await mcp_session.list_tools()).tools}
                    assert EXPECTED_ZORAXY_TOOLS <= tools
                    assert EXPECTED_STACKPILOT_TOOLS <= tools

                    # Zoraxy proxy tool execution
                    rules_res = _parse_tool_result(
                        await mcp_session.call_tool("zoraxy_list_proxy_rules", {"search": "immich"})
                    )
                    assert rules_res["count"] == 1
                    assert rules_res["rules"][0]["domain"] == "immich.example.com"
                    assert TEST_ZORAXY_PASSWORD not in json.dumps(rules_res)

                    temp_domain = f"mcp-temp-{label.replace('_', '-')}.example.com"
                    created = _parse_tool_result(
                        await mcp_session.call_tool(
                            "zoraxy_create_proxy_rule",
                            {"domain": temp_domain, "upstream": "127.0.0.1:9001"},
                        )
                    )
                    assert created["domain"] == temp_domain

                    updated = _parse_tool_result(
                        await mcp_session.call_tool(
                            "zoraxy_update_proxy_rule",
                            {"domain": temp_domain, "websocket_enabled": False, "bypass_global_tls": True},
                        )
                    )
                    assert updated["websocket_enabled"] is False
                    assert updated["bypass_global_tls"] is True

                    deleted = _parse_tool_result(
                        await mcp_session.call_tool("zoraxy_delete_proxy_rule", {"domain": temp_domain})
                    )
                    assert deleted == {"domain": temp_domain, "deleted": True}

                    # StackPilot core tool execution
                    ov = _parse_tool_result(await mcp_session.call_tool("stackpilot_overview", {}))
                    assert ov["metrics"]["servers"] == 1
                    assert ov["server"]["hostname"] == "debian"

                    compose_res = _parse_tool_result(
                        await mcp_session.call_tool(
                            "stackpilot_compose_action",
                            {"instance_id": 8, "action": "start"},
                        )
                    )
                    assert compose_res["mode"] == "managed"
                    assert compose_res["action"] == "up"
                    assert ("immich", "up") in env.compose_calls


@pytest.mark.asyncio
async def test_mcp_live_uvicorn_http_and_sse_transports(mcp_http_env, monkeypatch):
    env = mcp_http_env

    @asynccontextmanager
    async def test_lifespan(_application):
        async with mcp_http.mcp_http_runtime.lifespan():
            yield

    monkeypatch.setattr(app_main.app.router, "lifespan_context", test_lifespan)

    port = _free_tcp_port()
    config = uvicorn.Config(app_main.app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    base_url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 10.0
        while not server.started:
            if time.monotonic() > deadline:
                raise RuntimeError("Ephemeral uvicorn server failed to start")
            await asyncio.sleep(0.05)

        # Unauthenticated SSE & StreamableHTTP rejected with 401
        async with httpx.AsyncClient(base_url=base_url) as client:
            assert (await client.get("/mcp/sse")).status_code == 401
            assert (await client.post("/mcp")).status_code == 401
            assert (await client.post("/mcp/messages/")).status_code == 401

        # Authenticated SSE transport over live HTTP server
        async with sse_client(
            f"{base_url}/mcp/sse",
            headers={"Authorization": f"Bearer {env.admin_jwt}"},
        ) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as mcp_session:
                await mcp_session.initialize()
                tools = {t.name for t in (await mcp_session.list_tools()).tools}
                assert "zoraxy_list_proxy_rules" in tools
                assert "stackpilot_list_apps" in tools

                apps_res = _parse_tool_result(await mcp_session.call_tool("stackpilot_list_apps", {"server_id": 5}))
                assert apps_res["count"] == 2

                sync_res = _parse_tool_result(
                    await mcp_session.call_tool("zoraxy_sync_app_domains", {"apply_mappings": False, "server_id": 5})
                )
                assert sync_res["matched_count"] >= 1

        # Authenticated StreamableHTTP transport over live HTTP server with static token
        async with httpx.AsyncClient(headers={"Authorization": f"Bearer {env.static_mcp_token}"}) as http_client:
            async with streamable_http_client(f"{base_url}/mcp", http_client=http_client) as (read_stream, write_stream):
                async with ClientSession(read_stream, write_stream) as mcp_session:
                    await mcp_session.initialize()
                    srv_res = _parse_tool_result(await mcp_session.call_tool("stackpilot_list_servers", {}))
                    assert srv_res["count"] == 1
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)
