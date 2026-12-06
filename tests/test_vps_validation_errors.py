import json
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.core.deps import get_current_user, require_admin
from app.main import app
from app.api.vps import _apply_install_config


def test_apply_install_config_ignores_removed_optional_services():
    server = SimpleNamespace(
        install_config={"detected": {"rdp_guardian_status": "active", "derper_status": "active"}},
        subscription_domain=None,
        subscription_scheme=None,
        expected_node_host=None,
        sni=None,
    )

    config = _apply_install_config(server, {"rdp_suite_enabled": True, "derp_enabled": True})

    assert "rdp_suite_enabled" not in config
    assert "derp_enabled" not in config
    assert config["detected"] == {"rdp_guardian_status": "active", "derper_status": "active"}


def test_vps_bootstrap_422_response_redacts_password_input():
    secret = "SecretAuditPassword!" + "x" * 4097

    async def admin_user():
        return SimpleNamespace(id=1, role="admin", is_active=True)

    app.dependency_overrides[get_current_user] = admin_user
    app.dependency_overrides[require_admin] = admin_user
    try:
        response = TestClient(app).post(
            "/api/vps/bootstrap",
            json={
                "name": "hk",
                "host": "203.0.113.32",
                "port": 22,
                "ssh_user": "root",
                "password": secret,
                "run_install": False,
                "confirm_install": False,
                "config": {"protocols": ["VLESS"]},
            },
        )
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(require_admin, None)

    body = response.json()
    serialized = json.dumps(body, ensure_ascii=False)

    assert response.status_code == 422
    assert secret not in serialized
    assert "SecretAuditPassword!" not in serialized
    assert any(error.get("loc") == ["body", "password"] and error.get("input") == "<redacted>" for error in body["detail"])


def test_vps_bootstrap_422_response_redacts_sensitive_key_variants():
    secrets = {
        "privateKey": "PRIVATEKEY-SHOULD-NOT-ECHO",
        "private-key": "PRIVATE-KEY-SHOULD-NOT-ECHO",
        "private_key": "PRIVATE_KEY_SHOULD_NOT_ECHO",
        "apiKey": "APIKEY-SHOULD-NOT-ECHO",
        "api-key": "API-KEY-SHOULD-NOT-ECHO",
        "api_key": "API_KEY_SHOULD_NOT_ECHO",
        "apiSecret": "APISECRET-SHOULD-NOT-ECHO",
        "accessToken": "ACCESSTOKEN-SHOULD-NOT-ECHO",
    }

    async def admin_user():
        return SimpleNamespace(id=1, role="admin", is_active=True)

    app.dependency_overrides[get_current_user] = admin_user
    app.dependency_overrides[require_admin] = admin_user
    try:
        response = TestClient(app).post("/api/vps/bootstrap", json=[secrets])
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(require_admin, None)

    serialized = json.dumps(response.json(), ensure_ascii=False)

    assert response.status_code == 422
    for secret in secrets.values():
        assert secret not in serialized
