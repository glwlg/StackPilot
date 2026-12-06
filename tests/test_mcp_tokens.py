from __future__ import annotations

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.database import Base, get_session
from app.core.security import create_access_token, hash_password
from app.main import app
from app.mcp import http as mcp_http
from app.models import McpApiToken, User


@pytest_asyncio.fixture
async def mcp_token_env(tmp_path, monkeypatch):
    db_file = tmp_path / "mcp_tokens.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}", future=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with factory() as session:
        session.add_all(
            [
                User(
                    id=1,
                    email="admin@example.com",
                    display_name="Admin",
                    role="admin",
                    hashed_password=hash_password("AdminPass!123"),
                    is_active=True,
                ),
                User(
                    id=2,
                    email="viewer@example.com",
                    display_name="Viewer",
                    role="viewer",
                    hashed_password=hash_password("ViewerPass!123"),
                    is_active=True,
                ),
            ]
        )
        await session.commit()

    async def _override_session():
        async with factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_session] = _override_session
    monkeypatch.setattr(mcp_http, "SessionLocal", factory)
    try:
        yield factory
    finally:
        app.dependency_overrides.pop(get_session, None)
        await engine.dispose()


@pytest.mark.asyncio
async def test_mcp_token_crud_encryption_and_bearer_auth(mcp_token_env):
    factory = mcp_token_env
    admin_headers = {"Authorization": f"Bearer {create_access_token('1')}"}
    viewer_headers = {"Authorization": f"Bearer {create_access_token('2')}"}

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Non-admin users cannot access MCP token endpoints
        res = await client.get("/api/settings/mcp-tokens", headers=viewer_headers)
        assert res.status_code == 403

        # Create persistent MCP token
        created = await client.post(
            "/api/settings/mcp-tokens",
            headers=admin_headers,
            json={"name": "Cursor Agent"},
        )
        assert created.status_code == 201
        created_data = created.json()
        raw_token = created_data["token"]
        token_id = created_data["id"]
        assert raw_token.startswith("sp_mcp_")
        assert created_data["name"] == "Cursor Agent"
        assert "••••••••" in created_data["masked_token"]

        # Verify DB stores encrypted secret, never plaintext
        async with factory() as session:
            row = await session.scalar(select(McpApiToken).where(McpApiToken.id == token_id))
            assert row is not None
            assert '"v":"sp1"' in row.encrypted_token
            assert raw_token not in row.encrypted_token
            assert row.last_used_at is None

        # List endpoint never returns plaintext token
        listed = await client.get("/api/settings/mcp-tokens", headers=admin_headers)
        assert listed.status_code == 200
        list_body = listed.json()
        assert len(list_body["tokens"]) == 1
        assert "token" not in list_body["tokens"][0]

        # Explicit admin reveal returns exact plaintext token
        revealed = await client.get(f"/api/settings/mcp-tokens/{token_id}/reveal", headers=admin_headers)
        assert revealed.status_code == 200
        assert revealed.json()["token"] == raw_token

        # Authenticate against /mcp using the persistent DB token (initialize JSON-RPC)
        mcp_init = await client.post(
            "/mcp",
            headers={
                "Authorization": f"Bearer {raw_token}",
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
            },
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "pytest", "version": "1.0"},
                },
            },
        )
        assert mcp_init.status_code == 200

        # Confirm last_used_at got recorded
        async with factory() as session:
            row = await session.scalar(select(McpApiToken).where(McpApiToken.id == token_id))
            assert row is not None and row.last_used_at is not None

        # Rotate token -> old token immediately rejected with 401, new token succeeds
        rotated = await client.post(f"/api/settings/mcp-tokens/{token_id}/rotate", headers=admin_headers)
        assert rotated.status_code == 200
        new_token = rotated.json()["token"]
        assert new_token != raw_token and new_token.startswith("sp_mcp_")

        old_try = await client.post(
            "/mcp",
            headers={
                "Authorization": f"Bearer {raw_token}",
                "Accept": "application/json, text/event-stream",
            },
            json={"jsonrpc": "2.0", "id": 2, "method": "initialize", "params": {}},
        )
        assert old_try.status_code == 401

        new_try = await client.post(
            "/mcp",
            headers={
                "Authorization": f"Bearer {new_token}",
                "Accept": "application/json, text/event-stream",
            },
            json={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "pytest", "version": "1.0"},
                },
            },
        )
        assert new_try.status_code == 200

        # Delete/revoke token -> new token immediately rejected with 401
        deleted = await client.delete(f"/api/settings/mcp-tokens/{token_id}", headers=admin_headers)
        assert deleted.status_code == 204

        revoked_try = await client.post(
            "/mcp",
            headers={
                "Authorization": f"Bearer {new_token}",
                "Accept": "application/json, text/event-stream",
            },
            json={"jsonrpc": "2.0", "id": 4, "method": "initialize", "params": {}},
        )
        assert revoked_try.status_code == 401
