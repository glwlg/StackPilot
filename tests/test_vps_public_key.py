import base64
import hashlib
import io
from types import SimpleNamespace

import httpx
import paramiko
import pytest
import pytest_asyncio
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.database import Base, get_session
from app.core.deps import get_current_user
from app.main import app
from app.models import Server
from app.services.credential_service import encrypt_secret, save_server_private_key


@pytest_asyncio.fixture
async def api(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'public-keys.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def test_session():
        async with factory() as session:
            yield session

    async def admin():
        return SimpleNamespace(id=1, role="admin", is_active=True)

    app.dependency_overrides[get_session] = test_session
    app.dependency_overrides[get_current_user] = admin
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield SimpleNamespace(client=client, factory=factory)
    app.dependency_overrides.clear()
    await engine.dispose()


def private_and_public_key(key_type):
    if key_type == "ed25519":
        key = ed25519.Ed25519PrivateKey.generate()
        private = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.OpenSSH,
            serialization.NoEncryption(),
        ).decode()
        public = key.public_key().public_bytes(
            serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH,
        ).decode()
        return private, public
    key = paramiko.RSAKey.generate(2048) if key_type == "rsa" else paramiko.ECDSAKey.generate()
    buffer = io.StringIO()
    key.write_private_key(buffer)
    return buffer.getvalue(), f"{key.get_name()} {key.get_base64()}"


async def save_key(api, private_key):
    async with api.factory() as session:
        server = Server(name="offline", host="192.0.2.1", ssh_user="root", ssh_status="unavailable")
        session.add(server)
        await session.flush()
        record = await save_server_private_key(
            session, server, username="deploy", private_key=private_key,
            host_key_fingerprint="SHA256:stored", trust_host_key=False,
        )
        record.host_key_status = "fingerprint_mismatch"
        await session.commit()
        return server.id


@pytest.mark.asyncio
@pytest.mark.parametrize("key_type", ["rsa", "ecdsa", "ed25519"])
async def test_public_key_is_available_without_connecting_or_trusting_host(api, key_type):
    private, expected = private_and_public_key(key_type)
    server_id = await save_key(api, private)

    response = await api.client.get(f"/api/targets/servers/{server_id}/credential/public-key")

    assert response.status_code == 200
    result = response.json()
    assert result["username"] == "deploy"
    assert result["public_key"] == expected + " stackpilot-vps"
    digest = hashlib.sha256(base64.b64decode(expected.split()[1])).digest()
    assert result["fingerprint"] == "SHA256:" + base64.b64encode(digest).decode().rstrip("=")
    assert private.strip() not in response.text
    assert "PRIVATE KEY" not in response.text
    assert "no-store" in response.headers["cache-control"]


@pytest.mark.asyncio
async def test_public_key_requires_admin_and_login(api):
    private, _ = private_and_public_key("ed25519")
    server_id = await save_key(api, private)

    async def viewer():
        return SimpleNamespace(id=2, role="viewer", is_active=True)

    app.dependency_overrides[get_current_user] = viewer
    response = await api.client.get(f"/api/targets/servers/{server_id}/credential/public-key")
    assert response.status_code == 403
    app.dependency_overrides.pop(get_current_user)
    response = await api.client.get(f"/api/targets/servers/{server_id}/credential/public-key")
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_passphrase_protected_key_reports_that_public_key_cannot_be_read(api):
    key = ed25519.Ed25519PrivateKey.generate()
    private = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.OpenSSH,
        serialization.BestAvailableEncryption(b"test-passphrase"),
    ).decode()
    server_id = await save_key(api, private)

    response = await api.client.get(f"/api/targets/servers/{server_id}/credential/public-key")

    assert response.status_code == 409
    assert "口令保护" in response.json()["detail"]


@pytest.mark.asyncio
async def test_missing_and_invalid_credentials_report_clear_errors(api):
    async with api.factory() as session:
        server = Server(name="no-key", host="192.0.2.2")
        session.add(server)
        await session.commit()
        server_id = server.id

    assert (await api.client.get("/api/targets/servers/9999/credential/public-key")).status_code == 404
    missing = await api.client.get(f"/api/targets/servers/{server_id}/credential/public-key")
    assert missing.status_code == 409

    async with api.factory() as session:
        server = await session.get(Server, server_id)
        record = await save_server_private_key(
            session, server, username="root", private_key="-----BEGIN PRIVATE KEY-----\ninvalid\n-----END PRIVATE KEY-----",
        )
        record.encrypted_private_key = encrypt_secret("-----BEGIN PRIVATE KEY-----\ninvalid\n-----END PRIVATE KEY-----")
        await session.commit()
    invalid = await api.client.get(f"/api/targets/servers/{server_id}/credential/public-key")
    assert invalid.status_code == 409
    assert "私钥格式" in invalid.json()["detail"]
    assert "invalid" not in invalid.text
