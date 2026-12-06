from __future__ import annotations

import json
import logging
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.database import Base, get_session
from app.core.deps import get_current_user, require_admin
from app.main import app
from app.models import AppInstance, Server, ZoraxyConnection
from app.services import zoraxy_service
from app.services.credential_service import decrypt_secret, encrypt_secret


TEST_ZORAXY_PASSWORD = "fake-zoraxy-test-secret"
TEST_UPDATED_PASSWORD = "fake-zoraxy-rotated-secret"


class FakeZoraxyServer:
    """In-memory fake Zoraxy v3.3.5 HTTP/CSRF/cookie server over httpx.AsyncBaseTransport."""

    def __init__(
        self,
        *,
        username: str = "testadmin",
        password: str = TEST_ZORAXY_PASSWORD,
        global_tls: bool = True,
        initial_rules: list[dict] | None = None,
    ) -> None:
        self.username = username
        self.password = password
        self.global_tls = global_tls
        self.rules: list[dict] = list(initial_rules or [])
        self.login_csrf = "fake-login-csrf-token-001"
        self.session_csrf = "fake-session-csrf-token-002"
        self.session_cookie = "fake-zoraxy-session-cookie-secret"
        self.csrf_cookie = "fake-zoraxy-csrf-cookie-secret"
        self.expire_next_api_calls = 0
        self.login_calls = 0
        self.call_log: list[tuple[str, str, dict]] = []
        self.fail_login_message: str | None = None
        self.fail_api_error: str | None = None

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle_request)

    def _has_valid_session(self, request: httpx.Request) -> bool:
        cookie_header = request.headers.get("cookie", "")
        return f"Zoraxy={self.session_cookie}" in cookie_header

    def _has_valid_csrf(self, request: httpx.Request, expected: str) -> bool:
        return request.headers.get("x-csrf-token", "") == expected

    def _find_rule(self, domain: str) -> dict | None:
        target = domain.strip().lower()
        for rule in self.rules:
            if str(rule.get("RootOrMatchingDomain") or "").strip().lower() == target:
                return rule
        return None

    async def handle_request(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        method = request.method.upper()
        body_text = request.content.decode("utf-8", errors="replace") if request.content else ""
        form = {k: v[0] if len(v) == 1 else v for k, v in parse_qs(body_text, keep_blank_values=True).items()}
        query = dict(request.url.params)
        self.call_log.append((method, path, {"query": query, "form": form}))

        if method == "GET" and path == "/login.html":
            html = f'<html><head><meta name="zoraxy.csrf.Token" content="{self.login_csrf}"></head></html>'
            return httpx.Response(
                200,
                text=html,
                headers={"Set-Cookie": f"zoraxy_csrf={self.csrf_cookie}; HttpOnly; SameSite=Lax"},
            )

        if method == "POST" and path == "/api/auth/login":
            self.login_calls += 1
            if not self._has_valid_csrf(request, self.login_csrf):
                return httpx.Response(403, json={"error": "invalid login csrf"})
            if self.fail_login_message:
                return httpx.Response(200, json={"error": self.fail_login_message})
            if form.get("username") != self.username or form.get("password") != self.password:
                return httpx.Response(200, json={"error": f"invalid credentials for password={form.get('password', '')}"})
            return httpx.Response(
                200,
                json="OK",
                headers={"Set-Cookie": f"Zoraxy={self.session_cookie}; Path=/; HttpOnly"},
            )

        if method == "GET" and path == "/":
            if not self._has_valid_session(request):
                return httpx.Response(307, headers={"Location": "/login.html"})
            html = f'<html><head><meta name="zoraxy.csrf.Token" content="{self.session_csrf}"></head></html>'
            return httpx.Response(200, text=html)

        # Authenticated API endpoints
        if self.expire_next_api_calls > 0:
            self.expire_next_api_calls -= 1
            return httpx.Response(307, headers={"Location": "/login.html"})

        if not self._has_valid_session(request):
            return httpx.Response(307, headers={"Location": "/login.html"})

        if method == "POST" and not self._has_valid_csrf(request, self.session_csrf):
            return httpx.Response(403, json={"error": "csrf token mismatch"})

        if self.fail_api_error:
            return httpx.Response(200, json={"error": self.fail_api_error})

        if method == "GET" and path == "/api/cert/tls":
            return httpx.Response(200, json=self.global_tls)

        if method == "GET" and path == "/api/proxy/list":
            return httpx.Response(200, json=self.rules)

        if method == "POST" and path == "/api/proxy/add":
            domain = str(form.get("rootname") or "")
            upstream = str(form.get("ep") or "")
            tags = [t.strip() for t in str(form.get("tags") or "").split(",") if t.strip()]
            rule = {
                "ProxyType": 1,
                "RootOrMatchingDomain": domain,
                "MatchingDomainAlias": [],
                "ActiveOrigins": [
                    {
                        "OriginIpOrDomain": upstream,
                        "RequireTLS": form.get("tls") == "true",
                        "SkipCertValidations": form.get("tlsval") == "true",
                        "SkipWebSocketOriginCheck": form.get("bpwsorg") == "true",
                        "Weight": 10,
                        "MaxConn": 250,
                        "RespTimeout": 30,
                    }
                ],
                "InactiveOrigins": [],
                "Disabled": False,
                "BypassGlobalTLS": form.get("bypassGlobalTLS") == "true",
                "DisableWebSocket": form.get("disableWebSocket") == "true",
                "EnableUpgradeForwarding": True,
                "EnableConnectSupport": False,
                "UseStickySession": True,
                "DisableUptimeMonitor": True,
                "UptimeMonitorURI": "/healthz",
                "DisableAutoFallback": True,
                "AuthenticationProvider": {"AuthMethod": 2},
                "AccessFilterUUID": "default",
                "RequireRateLimit": True,
                "RateLimit": 777,
                "DisableChunkedTransferEncoding": True,
                "ForceHTTP11": True,
                "WebsocketTimeout": 45,
                "EnableTimeoutRefreshOnActivity": True,
                "DisableLogging": True,
                "DisableStatisticCollection": True,
                "BlockCommonExploits": True,
                "BlockAICrawlers": True,
                "MitigationAction": 2,
                "RequireCaptcha": True,
                "CaptchaConfig": None,
                "Tags": tags,
            }
            self.rules.append(rule)
            return httpx.Response(200, json="OK")

        if method == "POST" and path == "/api/proxy/setHostname":
            rule = self._find_rule(str(form.get("oldHostname") or ""))
            if rule is None:
                return httpx.Response(200, json={"error": "rule not found"})
            rule["RootOrMatchingDomain"] = str(form.get("newHostname") or "")
            return httpx.Response(200, json="OK")

        if method == "GET" and path == "/api/proxy/upstream/list":
            rule = self._find_rule(str(query.get("ep") or ""))
            if rule is None:
                return httpx.Response(200, json={"error": "rule not found"})
            return httpx.Response(
                200,
                json={
                    "ActiveOrigins": rule.get("ActiveOrigins") or [],
                    "InactiveOrigins": rule.get("InactiveOrigins") or [],
                },
            )

        if method == "POST" and path == "/api/proxy/upstream/update":
            rule = self._find_rule(str(form.get("ep") or ""))
            if rule is None:
                return httpx.Response(200, json={"error": "rule not found"})
            old_origin = str(form.get("origin") or "")
            payload = json.loads(str(form.get("payload") or "{}"))
            is_active = form.get("active") == "true"
            bucket = "ActiveOrigins" if is_active else "InactiveOrigins"
            origins = rule.get(bucket) or []
            for idx, item in enumerate(origins):
                if item.get("OriginIpOrDomain") == old_origin:
                    origins[idx] = payload
                    return httpx.Response(200, json="OK")
            return httpx.Response(200, json={"error": "origin not found"})

        if method == "POST" and path == "/api/proxy/upstream/add":
            rule = self._find_rule(str(form.get("ep") or ""))
            if rule is None:
                return httpx.Response(200, json={"error": "rule not found"})
            bucket = "ActiveOrigins" if form.get("active", "true") == "true" else "InactiveOrigins"
            rule.setdefault(bucket, []).append(
                {
                    "OriginIpOrDomain": form.get("origin", ""),
                    "RequireTLS": form.get("tls") == "true",
                    "SkipCertValidations": form.get("tlsval") == "true",
                    "SkipWebSocketOriginCheck": form.get("bpwsorg") == "true",
                    "Weight": 0,
                    "MaxConn": int(form.get("maxconn") or 0),
                    "RespTimeout": int(form.get("respt") or 0),
                }
            )
            return httpx.Response(200, json="OK")

        if method == "POST" and path == "/api/proxy/edit":
            rule = self._find_rule(str(form.get("rootname") or ""))
            if rule is None:
                return httpx.Response(200, json={"error": "rule not found"})
            if not str(form.get("authprovider") or "").isdigit():
                return httpx.Response(200, json={"error": "Invalid auth provider type"})
            rule["BypassGlobalTLS"] = form.get("bpgtls") == "true"
            rule["DisableWebSocket"] = form.get("disableWebSocket") == "true"
            rule["Tags"] = [t.strip() for t in str(form.get("tags") or "").split(",") if t.strip()]
            rule["_last_edit_form"] = dict(form)
            return httpx.Response(200, json="OK")

        if method == "POST" and path == "/api/proxy/toggle":
            rule = self._find_rule(str(form.get("ep") or ""))
            if rule is None:
                return httpx.Response(200, json={"error": "rule not found"})
            rule["Disabled"] = form.get("enable") != "true"
            return httpx.Response(200, json="OK")

        if method == "POST" and path == "/api/proxy/del":
            target = str(form.get("ep") or "").strip().lower()
            before = len(self.rules)
            self.rules = [r for r in self.rules if str(r.get("RootOrMatchingDomain") or "").strip().lower() != target]
            if len(self.rules) == before:
                return httpx.Response(200, json={"error": "rule not found"})
            return httpx.Response(200, json="OK")

        return httpx.Response(404, json={"error": f"unexpected route {method} {path}"})


@pytest_asyncio.fixture
async def zoraxy_test_env(tmp_path, monkeypatch):
    db_path = tmp_path / "zoraxy_test.db"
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

    role_holder = {"role": "admin"}

    async def current_user():
        return SimpleNamespace(id=1, username="admin", role=role_holder["role"], is_active=True)

    async def admin_user():
        if role_holder["role"] != "admin":
            from fastapi import HTTPException

            raise HTTPException(status_code=403, detail="需要管理员权限")
        return SimpleNamespace(id=1, username="admin", role="admin", is_active=True)

    app.dependency_overrides[get_session] = get_test_session
    app.dependency_overrides[get_current_user] = current_user
    app.dependency_overrides[require_admin] = admin_user
    try:
        yield SimpleNamespace(
            engine=engine,
            factory=factory,
            fake_zoraxy=fake_zoraxy,
            role_holder=role_holder,
        )
    finally:
        app.dependency_overrides.pop(get_session, None)
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(require_admin, None)
        await engine.dispose()


def _assert_no_secrets(payload: object, *secrets: str) -> None:
    serialized = json.dumps(payload, ensure_ascii=False, default=str)
    for secret in secrets:
        if secret:
            assert secret not in serialized
    lowered = serialized.lower()
    assert "encrypted_password" not in lowered
    assert "fake-zoraxy-session-cookie-secret" not in serialized
    assert "fake-zoraxy-csrf-cookie-secret" not in serialized
    assert "fake-session-csrf-token" not in serialized
    assert "fake-login-csrf-token" not in serialized


@pytest.mark.asyncio
async def test_zoraxy_connection_encryption_validation_and_secret_scrubbing(zoraxy_test_env, caplog):
    env = zoraxy_test_env
    caplog.set_level(logging.DEBUG)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        # Unconfigured GET returns configured=False
        resp = await client.get("/api/zoraxy/connection")
        assert resp.status_code == 200
        assert resp.json()["configured"] is False
        assert resp.json()["has_password"] is False

        # Non-admin user cannot mutate connection
        env.role_holder["role"] = "viewer"
        resp = await client.put(
            "/api/zoraxy/connection",
            json={"base_url": "http://127.0.0.1:18000", "username": "testadmin", "password": TEST_ZORAXY_PASSWORD},
        )
        assert resp.status_code == 403
        env.role_holder["role"] = "admin"

        # Initial creation requires non-empty password
        for bad_password in (None, "", "   "):
            resp = await client.put(
                "/api/zoraxy/connection",
                json={"base_url": "http://127.0.0.1:18000", "username": "testadmin", "password": bad_password},
            )
            assert resp.status_code in {400, 422}

        # Validation error (422) must redact submitted password
        too_long_secret = "SecretShouldNotLeak-" + "x" * 510
        resp = await client.put(
            "/api/zoraxy/connection",
            json={"base_url": "http://127.0.0.1:18000", "username": "testadmin", "password": too_long_secret},
        )
        assert resp.status_code == 422
        _assert_no_secrets(resp.json(), too_long_secret)

        # Save initial connection with test_connection=True
        resp = await client.put(
            "/api/zoraxy/connection",
            json={
                "name": "Lab Zoraxy",
                "base_url": "http://127.0.0.1:18000/",
                "username": "testadmin",
                "password": TEST_ZORAXY_PASSWORD,
                "verify_tls": False,
                "public_scheme": "https",
                "test_connection": True,
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["configured"] is True
        assert body["base_url"] == "http://127.0.0.1:18000"
        assert body["has_password"] is True
        assert body["status"] == "connected"
        _assert_no_secrets(body, TEST_ZORAXY_PASSWORD)

        # Verify DB stores sp1 encrypted secret, decryptable back to original password
        async with env.factory() as session:
            row = await session.scalar(select(ZoraxyConnection))
            assert row is not None
            assert json.loads(row.encrypted_password)["v"] == "sp1"
            assert TEST_ZORAXY_PASSWORD not in row.encrypted_password
            assert decrypt_secret(row.encrypted_password) == TEST_ZORAXY_PASSWORD
            original_cipher = row.encrypted_password

        # Partial update omitting password preserves encrypted_password
        resp = await client.put(
            "/api/zoraxy/connection",
            json={
                "name": "Lab Zoraxy Updated",
                "base_url": "http://127.0.0.1:18000",
                "username": "testadmin",
                "verify_tls": False,
                "public_scheme": "https",
                "test_connection": True,
            },
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "connected"
        async with env.factory() as session:
            row = await session.scalar(select(ZoraxyConnection))
            assert row is not None
            assert row.encrypted_password == original_cipher

        # Error scrubbing: force Zoraxy to echo password, cookie, and CSRF token in error message
        env.fake_zoraxy.fail_api_error = (
            f"upstream error password={TEST_ZORAXY_PASSWORD} "
            f"Zoraxy={env.fake_zoraxy.session_cookie} "
            f"X-CSRF-Token: {env.fake_zoraxy.session_csrf}"
        )
        resp = await client.get("/api/zoraxy/rules")
        assert resp.status_code == 400
        _assert_no_secrets(resp.json(), TEST_ZORAXY_PASSWORD)

        test_resp = await client.post("/api/zoraxy/connection/test")
        assert test_resp.status_code == 200
        assert test_resp.json()["ok"] is False
        _assert_no_secrets(test_resp.json(), TEST_ZORAXY_PASSWORD)

        conn_resp = await client.get("/api/zoraxy/connection")
        assert conn_resp.status_code == 200
        conn_data = conn_resp.json()
        assert conn_data["status"] == "error"
        assert conn_data["last_error"]
        _assert_no_secrets(conn_data, TEST_ZORAXY_PASSWORD)

        # Update password rotation works and clears error
        env.fake_zoraxy.fail_api_error = None
        env.fake_zoraxy.password = TEST_UPDATED_PASSWORD
        resp = await client.put(
            "/api/zoraxy/connection",
            json={
                "base_url": "http://127.0.0.1:18000",
                "username": "testadmin",
                "password": TEST_UPDATED_PASSWORD,
                "verify_tls": False,
                "test_connection": True,
            },
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "connected"
        assert resp.json()["last_error"] is None
        _assert_no_secrets(resp.json(), TEST_UPDATED_PASSWORD, TEST_ZORAXY_PASSWORD)

        # Delete connection
        del_resp = await client.delete("/api/zoraxy/connection")
        assert del_resp.status_code == 200
        assert del_resp.json() == {"deleted": True}
        assert (await client.get("/api/zoraxy/connection")).json()["configured"] is False

    # Ensure logs emitted during test never contain plaintext secrets
    assert TEST_ZORAXY_PASSWORD not in caplog.text
    assert TEST_UPDATED_PASSWORD not in caplog.text


@pytest.mark.asyncio
async def test_zoraxy_client_csrf_auth_and_single_relogin_retry():
    fake = FakeZoraxyServer(global_tls=True)
    async with zoraxy_service.ZoraxyClient(
        base_url="http://127.0.0.1:18000",
        username="testadmin",
        password=TEST_ZORAXY_PASSWORD,
        verify_tls=False,
        transport=fake.transport(),
    ) as client:
        assert await client.check_global_tls() is True
        assert fake.login_calls == 1
        auth_sequence = [(m, p) for m, p, _ in fake.call_log[:4]]
        assert auth_sequence == [
            ("GET", "/login.html"),
            ("POST", "/api/auth/login"),
            ("GET", "/"),
            ("GET", "/api/cert/tls"),
        ]

        # Simulate session expiry (307 -> /login.html): triggers single transparent re-login
        fake.expire_next_api_calls = 1
        assert await client.list_raw_rules() == []
        assert fake.login_calls == 2

        # Persistent 307 beyond single retry raises ZoraxyAuthError instead of infinite loop
        fake.expire_next_api_calls = 5
        with pytest.raises(zoraxy_service.ZoraxyAuthError):
            await client.list_raw_rules()
        assert fake.login_calls == 3


@pytest.mark.asyncio
async def test_zoraxy_rule_crud_multistep_put_ordering_and_flag_preservation(zoraxy_test_env):
    env = zoraxy_test_env

    # Seed ZoraxyConnection and an AppInstance to bind
    async with env.factory() as session:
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
        app_row = AppInstance(
            server_id=5,
            app_key="demo",
            name="DemoApp",
            version="1.0",
            compose_project="demo-app",
            install_path="/srv/demo",
            status="running",
            url="http://192.168.1.10:8088",
            host_port=8088,
            config={"runtime": "compose", "management": "associated"},
        )
        session.add(app_row)
        await session.commit()
        await session.refresh(app_row)
        app_id = app_row.id

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        # 1. Create rule
        create_resp = await client.post(
            "/api/zoraxy/rules",
            json={
                "domain": "demo.example.com",
                "upstream": "192.168.1.10:8088",
                "require_tls": False,
                "skip_cert_validation": False,
                "bypass_global_tls": False,
                "websocket_enabled": True,
                "skip_ws_origin_check": True,
                "tags": ["app", "prod"],
                "app_instance_id": app_id,
            },
        )
        assert create_resp.status_code == 201
        created = create_resp.json()
        assert created["domain"] == "demo.example.com"
        assert created["upstream"] == "192.168.1.10:8088"
        assert created["websocket_enabled"] is True
        assert created["bypass_global_tls"] is False
        assert created["tags"] == ["app", "prod"]

        # Bound AppInstance received domain access_url while preserving LAN url
        async with env.factory() as session:
            refreshed = await session.get(AppInstance, app_id)
            assert refreshed is not None
            assert refreshed.access_url == "https://demo.example.com"
            assert refreshed.url == "http://192.168.1.10:8088"

        # 2. List rules
        list_resp = await client.get("/api/zoraxy/rules")
        assert list_resp.status_code == 200
        assert len(list_resp.json()["rules"]) == 1
        assert list_resp.json()["global_tls"] is True

        # 3. Multi-step PUT ordering: setHostname -> upstream/list + upstream/update -> edit -> toggle
        env.fake_zoraxy.call_log.clear()
        put_resp = await client.put(
            "/api/zoraxy/rules/demo.example.com",
            json={
                "new_domain": "demo-v2.example.com",
                "upstream": "192.168.1.10:9099",
                "require_tls": True,
                "skip_cert_validation": True,
                "bypass_global_tls": True,
                "websocket_enabled": False,
                "skip_ws_origin_check": False,
                "enabled": False,
                "tags": ["v2"],
                "app_instance_id": app_id,
            },
        )
        assert put_resp.status_code == 200
        updated = put_resp.json()
        assert updated["domain"] == "demo-v2.example.com"
        assert updated["upstream"] == "192.168.1.10:9099"
        assert updated["require_tls"] is True
        assert updated["skip_cert_validation"] is True
        assert updated["bypass_global_tls"] is True
        assert updated["websocket_enabled"] is False
        assert updated["skip_ws_origin_check"] is False
        assert updated["enabled"] is False
        assert updated["tags"] == ["v2"]

        # Verify exact API call order on Zoraxy
        paths = [path for _method, path, _data in env.fake_zoraxy.call_log]
        assert paths.index("/api/proxy/setHostname") < paths.index("/api/proxy/upstream/list")
        assert paths.index("/api/proxy/upstream/list") < paths.index("/api/proxy/upstream/update")
        assert paths.index("/api/proxy/upstream/update") < paths.index("/api/proxy/edit")
        assert paths.index("/api/proxy/edit") < paths.index("/api/proxy/toggle")

        # Verify Weight/MaxConn/RespTimeout and unmodified flags preserved
        raw_rule = env.fake_zoraxy.rules[0]
        origin = raw_rule["ActiveOrigins"][0]
        assert origin["Weight"] == 10
        assert origin["MaxConn"] == 250
        assert origin["RespTimeout"] == 30
        edit_form = raw_rule["_last_edit_form"]
        assert edit_form["bpgtls"] == "true"
        assert edit_form["disableWebSocket"] == "true"
        assert edit_form["authprovider"] == "2"
        assert edit_form["ss"] == "true"
        assert edit_form["rate"] == "true"
        assert edit_form["ratenum"] == "777"
        assert edit_form["dChunkedEnc"] == "true"
        assert edit_form["blockCommonExploits"] == "true"
        assert edit_form["blockAICrawlers"] == "true"
        assert edit_form["mitigationAction"] == "2"
        assert edit_form["captcha"] == "true"

        # bypass_global_tls=True downgraded bound access_url scheme to http://
        async with env.factory() as session:
            refreshed = await session.get(AppInstance, app_id)
            assert refreshed is not None
            assert refreshed.access_url == "http://demo-v2.example.com"

        # 4. Updating an inactive origin (ActiveOrigins=[], InactiveOrigins=[...]) preserves active="false"
        raw_rule["InactiveOrigins"] = [
            {
                "OriginIpOrDomain": "10.0.0.5:8000",
                "RequireTLS": False,
                "SkipCertValidations": False,
                "SkipWebSocketOriginCheck": True,
                "Weight": 5,
                "MaxConn": 100,
                "RespTimeout": 60,
            }
        ]
        raw_rule["ActiveOrigins"] = []
        env.fake_zoraxy.call_log.clear()
        inactive_put = await client.put(
            "/api/zoraxy/rules/demo-v2.example.com",
            json={"upstream": "10.0.0.6:8000"},
        )
        assert inactive_put.status_code == 200
        update_calls = [d["form"] for _m, p, d in env.fake_zoraxy.call_log if p == "/api/proxy/upstream/update"]
        assert len(update_calls) == 1
        assert update_calls[0]["active"] == "false"
        assert update_calls[0]["origin"] == "10.0.0.5:8000"
        saved_inactive = env.fake_zoraxy.rules[0]["InactiveOrigins"][0]
        assert saved_inactive["OriginIpOrDomain"] == "10.0.0.6:8000"
        assert (saved_inactive["Weight"], saved_inactive["MaxConn"], saved_inactive["RespTimeout"]) == (5, 100, 60)

        # 5. Toggle endpoint
        toggle_resp = await client.post("/api/zoraxy/rules/demo-v2.example.com/toggle", json={"enabled": True})
        assert toggle_resp.status_code == 200
        assert toggle_resp.json()["enabled"] is True

        # 6. Delete rule
        del_resp = await client.delete("/api/zoraxy/rules/demo-v2.example.com")
        assert del_resp.status_code == 200
        assert del_resp.json() == {"domain": "demo-v2.example.com", "deleted": True}
        assert len(env.fake_zoraxy.rules) == 0


@pytest.mark.asyncio
async def test_zoraxy_domain_sync_matching_scheme_sidecar_1panel_and_unmapped(zoraxy_test_env, monkeypatch):
    env = zoraxy_test_env

    # Seed realistic Zoraxy rules matching production scenarios (synthetic rules, not touching live Zoraxy)
    def make_raw(domain: str, upstream: str, *, bypass_global_tls: bool = False, disabled: bool = False):
        return {
            "ProxyType": 1,
            "RootOrMatchingDomain": domain,
            "MatchingDomainAlias": [],
            "ActiveOrigins": [
                {
                    "OriginIpOrDomain": upstream,
                    "RequireTLS": False,
                    "SkipCertValidations": False,
                    "SkipWebSocketOriginCheck": True,
                    "Weight": 0,
                    "MaxConn": 0,
                    "RespTimeout": 0,
                }
            ],
            "InactiveOrigins": [],
            "Disabled": disabled,
            "BypassGlobalTLS": bypass_global_tls,
            "DisableWebSocket": False,
            "Tags": [],
        }

    env.fake_zoraxy.rules = [
        make_raw("immich.example.com", "immich-server:2283"),
        make_raw("grafana.example.com", "teslamate-grafana:3000"),
        make_raw("teslamate.example.com", "teslamate:4000"),
        make_raw("1p.example.com", "192.168.1.10:10086"),
        make_raw("http-only.example.com", "vert:80", bypass_global_tls=True),
        make_raw("disabled.example.com", "glances:61208", disabled=True),
    ]

    async with env.factory() as session:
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
        apps = [
            AppInstance(
                id=1, server_id=5, app_key="glances", name="Glances", version="4.3",
                compose_project="stackpilot-app-glances-e06143e465", install_path="",
                status="running", url="http://192.168.1.10:32108", container_name="glances",
                host_port=32108, config={"runtime": "docker", "management": "managed"},
            ),
            AppInstance(
                id=2, server_id=5, app_key="compose-project", name="VERT", version="latest",
                compose_project="vert", install_path="/opt/vert",
                status="running", url=None, container_name=None,
                host_port=13030, config={"runtime": "compose", "management": "associated"},
            ),
            AppInstance(
                id=3, server_id=5, app_key="compose-project", name="Cloudflared", version="latest",
                compose_project="cloudflared", install_path="/opt/cloudflared",
                status="running", url=None, container_name=None,
                host_port=None, config={"runtime": "compose", "management": "associated"},
            ),
            AppInstance(
                id=7, server_id=5, app_key="compose-project", name="TeslaMate", version="latest",
                compose_project="teslamate", install_path="/opt/teslamate",
                status="running", url="http://192.168.1.10:4000", container_name=None,
                host_port=4000, config={"runtime": "compose", "management": "associated"},
            ),
            AppInstance(
                id=8, server_id=5, app_key="compose-project", name="Immich", version="latest",
                compose_project="immich", install_path="/opt/immich",
                status="running", url="http://192.168.1.10:2283", container_name=None,
                host_port=2283, config={"runtime": "compose", "management": "associated"},
            ),
            AppInstance(
                id=10, server_id=5, app_key="compose-project", name="1Panel", version="latest",
                compose_project="1panel", install_path="/opt/1panel",
                status="running", url=None, container_name=None,
                host_port=None, config={"runtime": "compose", "management": "associated"},
            ),
            AppInstance(
                id=12, server_id=5, app_key="compose-project", name="Milvus", version="latest",
                compose_project="milvus", install_path="/opt/milvus",
                status="running", url=None, container_name=None,
                host_port=None, config={"runtime": "compose", "management": "associated"},
            ),
        ]
        session.add_all(apps)
        await session.commit()

    fake_compose_projects = [
        {
            "name": "vert",
            "containers": [{"name": "big-bear-vert", "compose_service": "vert", "image": "vert:latest", "ports": [{"container": "80/tcp", "host_port": 13030}]}],
        },
        {
            "name": "teslamate",
            "containers": [
                {"name": "teslamate", "compose_service": "teslamate", "image": "teslamate/teslamate:latest", "ports": [{"container": "4000/tcp", "host_port": 4000}]},
                {"name": "teslamate-grafana", "compose_service": "grafana", "image": "teslamate/grafana:latest", "ports": [{"container": "3000/tcp", "host_port": 3003}]},
            ],
        },
        {
            "name": "immich",
            "containers": [
                {"name": "immich-server", "compose_service": "immich-server", "image": "ghcr.io/immich-app/immich-server:release", "ports": [{"container": "2283/tcp", "host_port": 2283}]},
                {"name": "immich-postgres", "compose_service": "database", "image": "postgres:14", "ports": []},
            ],
        },
        {
            "name": "1panel",
            "containers": [{"name": "1panel", "compose_service": "1panel", "image": "moelin/1panel:latest", "ports": []}],
        },
        {
            "name": "cloudflared",
            "containers": [{"name": "cloudflared", "compose_service": "cloudflared", "image": "cloudflare/cloudflared:latest", "ports": []}],
        },
        {
            "name": "milvus",
            "containers": [{"name": "milvus-standalone", "compose_service": "standalone", "image": "milvusdb/milvus:latest", "ports": [{"container": "19530/tcp", "host_port": 19530}]}],
        },
    ]
    monkeypatch.setattr(zoraxy_service, "is_local_server", lambda _s: True)
    monkeypatch.setattr(zoraxy_service, "list_compose_projects", lambda: fake_compose_projects)
    monkeypatch.setattr(zoraxy_service, "list_containers", lambda *_a, **_kw: [])

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        # Dry run first
        preview_resp = await client.post("/api/zoraxy/sync", json={"apply_mappings": False, "server_id": 5})
        assert preview_resp.status_code == 200
        preview_data = preview_resp.json()
        assert preview_data["matched_count"] == 4
        assert preview_data["updated_count"] == 0

        # Apply mappings
        apply_resp = await client.post("/api/zoraxy/sync", json={"apply_mappings": True, "server_id": 5})
        assert apply_resp.status_code == 200
        apply_data = apply_resp.json()
        assert apply_data["matched_count"] == 4
        assert apply_data["updated_count"] == 4
        by_name = {m["instance_name"]: m for m in apply_data["mappings"]}

        assert by_name["Immich"]["access_url"] == "https://immich.example.com"
        # Primary service teslamate preferred over teslamate-grafana
        assert by_name["TeslaMate"]["domain"] == "teslamate.example.com"
        assert by_name["TeslaMate"]["access_url"] == "https://teslamate.example.com"
        # bypass_global_tls=True derives http://
        assert by_name["VERT"]["access_url"] == "http://http-only.example.com"
        # 1Panel gets both domain access_url and LAN url
        assert by_name["1Panel"]["access_url"] == "https://1p.example.com"
        assert by_name["1Panel"]["lan_url"] == "http://192.168.1.10:10086"

    async with env.factory() as session:
        assert (await session.get(AppInstance, 1)).access_url is None  # Glances (disabled rule ignored)
        assert (await session.get(AppInstance, 1)).url == "http://192.168.1.10:32108"
        assert (await session.get(AppInstance, 3)).access_url is None  # Cloudflared unmapped
        assert (await session.get(AppInstance, 12)).access_url is None  # Milvus unmapped
        assert (await session.get(AppInstance, 8)).url == "http://192.168.1.10:2283"  # LAN url preserved
        assert (await session.get(AppInstance, 10)).url == "http://192.168.1.10:10086"  # 1Panel LAN url set

    # global_tls=False forces http:// scheme even when bypass_global_tls=False
    env.fake_zoraxy.global_tls = False
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post("/api/zoraxy/sync", json={"apply_mappings": True, "overwrite": True, "server_id": 5})
        assert resp.status_code == 200
        by_name = {m["instance_name"]: m for m in resp.json()["mappings"]}
        assert by_name["Immich"]["access_url"] == "http://immich.example.com"


@pytest.mark.asyncio
async def test_zoraxy_edit_rule_preserves_live_v335_field_shapes(zoraxy_test_env):
    env = zoraxy_test_env
    env.fake_zoraxy.rules = [
        {
            "ProxyType": 1,
            "RootOrMatchingDomain": "live-shape.example.com",
            "MatchingDomainAlias": [],
            "ActiveOrigins": [
                {
                    "OriginIpOrDomain": "192.168.1.10:32180",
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
            "EnableUpgradeForwarding": False,
            "EnableConnectSupport": False,
            "UseStickySession": True,
            "DisableUptimeMonitor": False,
            "UptimeMonitorURI": "",
            "DisableAutoFallback": False,
            "AuthenticationProvider": {"AuthMethod": 0, "BasicAuthCredentials": []},
            "AccessFilterUUID": "default",
            "RequireRateLimit": False,
            "RateLimit": 1000,
            "RequireCaptcha": False,
            "CaptchaConfig": None,
            "DisableLogging": False,
            "DisableStatisticCollection": False,
            "BlockCommonExploits": False,
            "BlockAICrawlers": False,
            "MitigationAction": 0,
            "DisableChunkedTransferEncoding": True,
            "ForceHTTP11": False,
            "WebsocketTimeout": 0,
            "EnableTimeoutRefreshOnActivity": False,
            "Tags": ["live"],
        }
    ]

    async with env.factory() as session:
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

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.put(
            "/api/zoraxy/rules/live-shape.example.com",
            json={"websocket_enabled": False, "bypass_global_tls": True},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["websocket_enabled"] is False
        assert body["bypass_global_tls"] is True

    edit_form = env.fake_zoraxy.rules[0]["_last_edit_form"]
    assert edit_form["authprovider"] == "0"
    assert edit_form["rate"] == "false"
    assert edit_form["ratenum"] == "1000"
    assert edit_form["ss"] == "true"
    assert edit_form["dChunkedEnc"] == "true"
    assert edit_form["captcha"] == "false"
    assert edit_form["bpgtls"] == "true"
    assert edit_form["disableWebSocket"] == "true"
    assert edit_form["tags"] == "live"


@pytest.mark.asyncio
async def test_zoraxy_remote_inventory_closes_docker_target(zoraxy_test_env, monkeypatch):
    env = zoraxy_test_env
    env.fake_zoraxy.rules = [
        {
            "ProxyType": 1,
            "RootOrMatchingDomain": "remote.example.com",
            "MatchingDomainAlias": [],
            "ActiveOrigins": [
                {
                    "OriginIpOrDomain": "remote-app:8080",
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
    ]

    async with env.factory() as session:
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
        session.add(
            Server(
                id=22,
                name="remote-node",
                host="203.0.113.22",
                port=22,
                auth_type="ssh-key",
                ssh_user="root",
                environment="prod",
                status="online",
                ssh_status="available",
                tags=[],
            )
        )
        session.add(
            AppInstance(
                id=22,
                server_id=22,
                app_key="compose-project",
                name="RemoteApp",
                version="1.0",
                compose_project="remote-app",
                install_path="/opt/remote-app",
                status="running",
                url="http://203.0.113.22:8080",
                host_port=8080,
                config={"runtime": "compose", "management": "associated"},
            )
        )
        await session.commit()

    created_targets: list[object] = []
    raise_on_list = {"enabled": False}

    class FakeRemoteTarget:
        def __init__(self, server_id: int) -> None:
            self.server_id = server_id
            self.closed = 0

        def close(self) -> None:
            self.closed += 1

    async def fake_make_target(_session, server):
        target = FakeRemoteTarget(server.id)
        created_targets.append(target)
        return target

    def fake_list_compose_projects():
        if raise_on_list["enabled"]:
            raise RuntimeError("remote docker inspect failed")
        return [
            {
                "name": "remote-app",
                "containers": [
                    {
                        "name": "remote-app",
                        "compose_service": "remote-app",
                        "image": "remote-app:1.0",
                        "ports": [{"container": "8080/tcp", "host_port": 8080}],
                    }
                ],
            }
        ]

    monkeypatch.setattr(zoraxy_service, "is_local_server", lambda _s: False)
    monkeypatch.setattr(zoraxy_service.docker_target, "make_target", fake_make_target)
    monkeypatch.setattr(zoraxy_service, "list_compose_projects", fake_list_compose_projects)
    monkeypatch.setattr(zoraxy_service, "list_containers", lambda *_a, **_kw: [])

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        # 1. GET /api/zoraxy/rules closes remote DockerTarget on success
        rules_resp = await client.get("/api/zoraxy/rules")
        assert rules_resp.status_code == 200
        assert rules_resp.json()["rules"][0]["matched_instance_id"] == 22
        assert len(created_targets) == 1
        assert created_targets[0].closed == 1

        # 2. POST /api/zoraxy/sync closes remote DockerTarget even when inspection raises
        raise_on_list["enabled"] = True
        sync_resp = await client.post("/api/zoraxy/sync", json={"apply_mappings": False, "server_id": 22})
        assert sync_resp.status_code == 200
        assert len(created_targets) == 2
        assert created_targets[1].closed == 1
