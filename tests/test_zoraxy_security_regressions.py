from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.database import Base, get_session
from app.core.deps import get_current_user, require_admin
from app.main import app
from app.models import ZoraxyConnection
from app.services import zoraxy_service
from app.services.credential_service import decrypt_secret
from tests.test_zoraxy_integration import FakeZoraxyServer, TEST_ZORAXY_PASSWORD


@pytest_asyncio.fixture
async def regression_db_env(tmp_path, monkeypatch):
    db_path = tmp_path / "zoraxy_regressions.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    fake_zoraxy = FakeZoraxyServer()
    RealClient = zoraxy_service.ZoraxyClient

    class PatchedZoraxyClient(RealClient):
        def __init__(self, *args, **kwargs):
            if kwargs.get("transport") is None:
                kwargs["transport"] = fake_zoraxy.transport()
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(zoraxy_service, "ZoraxyClient", PatchedZoraxyClient)

    async def get_test_session():
        async with factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    async def admin_user():
        return SimpleNamespace(id=1, username="admin", role="admin", is_active=True)

    app.dependency_overrides[get_session] = get_test_session
    app.dependency_overrides[get_current_user] = admin_user
    app.dependency_overrides[require_admin] = admin_user
    try:
        yield SimpleNamespace(factory=factory, fake_zoraxy=fake_zoraxy)
    finally:
        app.dependency_overrides.pop(get_session, None)
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(require_admin, None)
        await engine.dispose()


@pytest.mark.asyncio
async def test_partial_connection_update_does_not_corrupt_password_with_whitespace(regression_db_env):
    env = regression_db_env
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        create_resp = await client.put(
            "/api/zoraxy/connection",
            json={
                "base_url": "http://127.0.0.1:18000",
                "username": "testadmin",
                "password": TEST_ZORAXY_PASSWORD,
                "verify_tls": False,
                "test_connection": False,
            },
        )
        assert create_resp.status_code == 200

        # Updating connection with whitespace-only password must either preserve existing password
        # or reject with 400/422 — never overwrite encrypted_password with whitespace.
        update_resp = await client.put(
            "/api/zoraxy/connection",
            json={
                "base_url": "http://127.0.0.1:18000",
                "username": "testadmin",
                "password": "   ",
                "verify_tls": False,
                "test_connection": False,
            },
        )
        assert update_resp.status_code in {200, 400, 422}

    async with env.factory() as session:
        row = await session.scalar(select(ZoraxyConnection))
        assert row is not None
        assert decrypt_secret(row.encrypted_password) == TEST_ZORAXY_PASSWORD


@pytest.mark.asyncio
async def test_zoraxy_login_error_and_dict_repr_scrub_login_csrf_and_cookies():
    login_csrf = "login-csrf-token-must-not-leak-98765"
    csrf_cookie = "zoraxy-csrf-cookie-must-not-leak-54321"

    class LeakOnLoginTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            if request.url.path == "/login.html":
                return httpx.Response(
                    200,
                    text=f'<meta name="zoraxy.csrf.Token" content="{login_csrf}">',
                    headers={"Set-Cookie": f"zoraxy_csrf={csrf_cookie}; HttpOnly"},
                )
            if request.url.path == "/api/auth/login":
                return httpx.Response(200, json={"error": f"csrf validation failed for {login_csrf}"})
            return httpx.Response(404)

    with pytest.raises(zoraxy_service.ZoraxyError) as exc_info:
        async with zoraxy_service.ZoraxyClient(
            base_url="http://127.0.0.1:18000",
            username="testadmin",
            password=TEST_ZORAXY_PASSWORD,
            verify_tls=False,
            transport=LeakOnLoginTransport(),
        ) as client:
            await client.login()

    assert login_csrf not in exc_info.value.message
    assert csrf_cookie not in exc_info.value.message

    scrubbed = zoraxy_service.sanitize_error_message(
        "Request failed with headers={'X-CSRF-Token': 'dict-csrf-secret-111', 'Cookie': 'Zoraxy=dict-cookie-secret-222'}"
    )
    assert "dict-csrf-secret-111" not in scrubbed
    assert "dict-cookie-secret-222" not in scrubbed
