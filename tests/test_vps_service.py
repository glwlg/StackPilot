import base64
import json
import subprocess
from datetime import datetime
from types import SimpleNamespace

import httpx
import pytest

from app.services import vps_service
from app.services.vps_service import (
    apply_probe_result,
    build_sing_box_plus_install_env,
    build_sing_box_plus_noninteractive_script,
    build_sing_box_plus_rotate_ports_script,
    build_install_plan,
    build_inventory_diff,
    resolve_sing_box_plus_script_path,
    normalize_bootstrap_payload,
    mask_subscription_url,
    prepare_vps_operation,
    read_sing_box_inventory,
    resolve_vps_subscription_url,
    scrub_known_secrets,
    serialize_server,
    VpsSubscriptionUrlError,
    verify_public_subscription,
)


def _server(**overrides):
    data = {
        "id": 3,
        "name": "东京 VPS",
        "host": "203.0.113.21",
        "port": 22,
        "auth_type": "ssh-key",
        "ssh_user": "root",
        "provider": "demo",
        "region": "日本东京",
        "environment": "prod",
        "status": "unchecked",
        "ssh_status": "unchecked",
        "ssh_latency_ms": None,
        "sing_box_status": "running",
        "sing_box_version": "v1.10.3",
        "nginx_status": "running",
        "nginx_version": "1.24.0",
        "certificate_days": 12,
        "load_15m": "0.23",
        "memory_percent": 42,
        "disk_percent": 37,
        "subscription_total": 3,
        "subscription_healthy": 3,
        "subscription_status": "available",
        "public_endpoint": "https://panel.example.com",
        "subscription_url": "https://sub.example.com/sub/demo-secret-token",
        "subscription_domain": "sub.example.com",
        "subscription_scheme": "https",
        "expected_node_host": "203.0.113.21",
        "sni": "www.bing.com",
        "rathole_endpoint": "host:24444",
        "tunnel_mode": "cloudflared QUIC + rathole noise",
        "notes": "prod node",
        "install_config": {},
        "os": "Ubuntu",
        "arch": "x86_64",
        "tags": ["jp", "prod"],
        "last_checked_at": None,
        "created_at": datetime(2026, 7, 4, 8, 0, 0),
        "updated_at": datetime(2026, 7, 4, 8, 0, 0),
    }
    data.update(overrides)
    return SimpleNamespace(**data)


def test_serialize_server_marks_expiring_certificate_warning():
    payload = serialize_server(_server(certificate_days=12))

    assert payload["certificate_status"] == "warning"
    assert payload["subscription_healthy"] == 3
    assert payload["subscription_url"] == "https://sub.example.com/sub/<redacted>"
    assert payload["sni"] == "www.bing.com"
    assert "demo-secret-token" not in json.dumps(payload, default=str)


def test_apply_probe_result_updates_status_and_latency():
    server = _server()

    apply_probe_result(server, {"status": "available", "latency_ms": 24, "checked_at": datetime(2026, 7, 4, 9, 0, 0)})

    assert server.status == "online"
    assert server.ssh_status == "available"
    assert server.ssh_latency_ms == 24
    assert server.last_checked_at == datetime(2026, 7, 4, 9, 0, 0)


def test_ssh_command_uses_configured_run_as_user(monkeypatch):
    server = _server(host="203.0.113.52")
    monkeypatch.setattr(vps_service.settings, "vps_ssh_run_as_user", "opsuser")

    command = vps_service._ssh_command(server)

    assert command[:5] == ["sudo", "-n", "-H", "-u", "opsuser"]
    assert command[5] == "ssh"
    assert f"{server.ssh_user}@{server.host}" in command


def test_apply_probe_result_updates_subscription_and_detected_config():
    server = _server(subscription_status="unchecked", subscription_total=0, subscription_healthy=0, install_config={"template": "balanced"})

    apply_probe_result(
        server,
        {
            "status": "available",
            "latency_ms": 1484,
            "checked_at": datetime(2026, 7, 4, 10, 0, 0),
            "detected": {
                "subscription_domain": "jj.example.com",
                "public_endpoint": "https://jj.example.com",
                "subscription_scheme": "https",
                "expected_node_host": "203.0.113.52",
                "subscription_url_masked": "https://jj.example.com/sub/<redacted>",
                "subscription_total": "12",
                "subscription_healthy": "12",
                "subscription_status": "available",
                "public_subscription": {
                    "status": "available",
                    "http_status": 200,
                    "node_count": 12,
                    "expected_refs": 12,
                    "blocked_refs": [],
                    "url": "https://jj.example.com/sub/<redacted>",
                },
                "sni": "www.tesla.com",
                "rathole_endpoint": "203.0.113.52:24445",
                "tunnel_mode": "cloudflared QUIC + rathole noise",
                "detected_protocols_json": '["VLESS","Hysteria2","Shadowsocks"]',
                "detected_nodes_json": '[{"tag":"vless-reality","type":"VLESS","port":36392,"sni":"www.tesla.com","warp":false}]',
            },
        },
    )

    assert server.subscription_status == "available"
    assert server.subscription_total == 12
    assert server.subscription_healthy == 12
    assert server.public_endpoint == "https://jj.example.com"
    assert server.subscription_url is None
    assert server.subscription_scheme == "https"
    assert server.expected_node_host == "203.0.113.52"
    assert server.sni == "www.tesla.com"
    assert server.rathole_endpoint == "host:24444"
    assert server.tunnel_mode == "cloudflared QUIC + rathole noise"
    assert "rathole_endpoint" not in server.install_config["detected"]
    assert "tunnel_mode" not in server.install_config["detected"]
    assert server.install_config["template"] == "balanced"
    assert server.install_config["detected"]["subscription_url_masked"] == "https://jj.example.com/sub/<redacted>"
    assert server.install_config["detected"]["public_subscription"]["node_count"] == 12
    assert server.install_config["detected"]["protocols"] == ["VLESS", "Hysteria2", "Shadowsocks"]
    assert server.install_config["detected"]["nodes"][0]["tag"] == "vless-reality"


def test_apply_probe_result_replaces_existing_detected_config_without_in_place_mutation():
    server = _server(
        install_config={
            "template": "balanced",
            "detected": {
                "subscription_domain": "old.example",
                "subscription_url_masked": "https://old.example/sub/<redacted>",
            },
        }
    )
    previous_detected = server.install_config["detected"]

    apply_probe_result(
        server,
        {
            "status": "available",
            "latency_ms": 221,
            "checked_at": datetime(2026, 7, 4, 11, 0, 0),
            "detected": {
                "subscription_domain": "vh.example",
                "subscription_scheme": "http",
                "subscription_url_masked": "http://vh.example/sub/<redacted>",
                "subscription_status": "available",
                "subscription_total": "14",
                "subscription_healthy": "14",
                "public_subscription": {
                    "status": "available",
                    "http_status": 200,
                    "node_count": 14,
                    "expected_node_host": "203.0.113.32",
                    "expected_refs": 14,
                    "blocked_refs": [],
                    "url": "http://vh.example/sub/<redacted>",
                },
            },
        },
    )

    assert previous_detected == {
        "subscription_domain": "old.example",
        "subscription_url_masked": "https://old.example/sub/<redacted>",
    }
    assert server.install_config["detected"] is not previous_detected
    assert server.install_config["detected"]["public_subscription"]["expected_refs"] == 14
    assert server.install_config["detected"]["public_subscription"]["url"] == "http://vh.example/sub/<redacted>"


def test_mask_subscription_url_redacts_path_and_query_token():
    masked = mask_subscription_url("https://sub.example.com/sub/secret-token-value?token=abc123&name=demo")

    assert masked == "https://sub.example.com/sub/<redacted>?token=<redacted>&name=demo"
    assert "secret-token-value" not in masked
    assert "abc123" not in masked


def test_resolve_subscription_url_uses_remote_env_and_returns_masked_pair(monkeypatch):
    monkeypatch.setattr(
        vps_service,
        "_read_remote_subscription_env",
        lambda server: {
            "domain": "sub.example.com",
            "scheme": "https",
            "token": "secret-token-value",
            "source": "remote:/opt/sing-box/subserver.env",
        },
    )

    result = resolve_vps_subscription_url(_server(subscription_url=None))

    assert result == {
        "url": "https://sub.example.com/sub/secret-token-value",
        "masked_url": "https://sub.example.com/sub/<redacted>",
        "source": "remote:/opt/sing-box/subserver.env",
    }


def test_resolve_subscription_url_rejects_masked_only_values(monkeypatch):
    monkeypatch.setattr(vps_service, "_read_remote_subscription_env", lambda server: {"domain": "sub.example.com", "token": ""})

    with pytest.raises(VpsSubscriptionUrlError, match="未取得完整订阅 token"):
        resolve_vps_subscription_url(
            _server(
                subscription_url=None,
                install_config={"detected": {"subscription_url_masked": "https://sub.example.com/sub/<redacted>"}},
            )
        )


def test_serialize_server_omits_detected_subscription_secrets():
    payload = serialize_server(
        _server(
            subscription_url="https://sub.example.com/sub/server-secret-token",
            install_config={
                "detected": {
                    "subscription_url_private": "https://sub.example.com/sub/private-secret-token",
                    "subscription_url": "https://sub.example.com/sub/detected-secret-token",
                    "subscription_token_private": "token-secret-value",
                    "subscription_url_masked": "https://sub.example.com/sub/<redacted>",
                }
            },
        )
    )
    serialized = json.dumps(payload, ensure_ascii=False, default=str)

    assert payload["subscription_url"] == "https://sub.example.com/sub/<redacted>"
    assert "server-secret-token" not in serialized
    assert "private-secret-token" not in serialized
    assert "detected-secret-token" not in serialized
    assert "token-secret-value" not in serialized


def test_verify_public_subscription_decodes_base64_and_checks_expected_refs():
    body = base64.b64encode("vless://203.0.113.32:443#hk\nhysteria2://203.0.113.32:8443#hy2".encode()).decode()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/sub/secret-token":
            return httpx.Response(200, text=body)
        return httpx.Response(404, text="")

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://vh.example")

    result = verify_public_subscription(
        "https://vh.example/sub/secret-token",
        expected_node_host="203.0.113.32",
        blocked_domains=["example.com"],
        client=client,
    )

    assert result["status"] == "available"
    assert result["node_count"] == 2
    assert result["expected_refs"] == 2
    assert result["blocked_refs"] == []
    assert result["url"] == "https://vh.example/sub/<redacted>"
    assert "secret-token" not in json.dumps(result, default=str)


def test_verify_public_subscription_flags_blocked_refs():
    body = base64.b64encode("vless://old.example.com:443#bad".encode()).decode()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=body)

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://vh.example")

    result = verify_public_subscription(
        "https://vh.example/sub/secret-token",
        expected_node_host="203.0.113.32",
        blocked_domains=["example.com"],
        client=client,
    )

    assert result["status"] == "warning"
    assert result["expected_refs"] == 0
    assert result["blocked_refs"] == [{"value": "example.com", "count": 1}]


def test_verify_public_subscription_ignores_blocked_domain_in_sni():
    body = base64.b64encode(
        "hysteria2://secret@198.51.100.41:443?sni=us3.example.com#hy2".encode()
    ).decode()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=body)

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://vh.example")

    result = verify_public_subscription(
        "https://vh.example/sub/secret-token",
        expected_node_host="198.51.100.41",
        blocked_domains=["example.com"],
        client=client,
    )

    assert result["status"] == "available"
    assert result["expected_refs"] == 1
    assert result["blocked_refs"] == []


def test_read_inventory_and_diff_omit_subscription_secret(tmp_path):
    inventory_path = tmp_path / "servers.local.json"
    inventory_path.write_text(
        json.dumps(
            {
                "defaults": {"sshUser": "root", "blockedDomains": ["blocked.example"]},
                "servers": [
                    {
                        "name": "hk",
                        "ip": "203.0.113.32",
                        "region": "Hong Kong",
                        "expectedNodeHost": "203.0.113.32",
                        "subscriptionScheme": "http",
                        "subscriptionHost": "vh.example",
                        "subscriptionUrl": "http://vh.example/sub/secret-token",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    inventory = read_sing_box_inventory(str(inventory_path))
    diff = build_inventory_diff([_server(name="hk", host="203.0.113.32", subscription_domain="", subscription_scheme="")], inventory)

    assert inventory["servers"][0]["has_subscription_url"] is True
    assert "subscriptionUrl" not in inventory["servers"][0]
    assert "secret-token" not in json.dumps(inventory, default=str)
    assert diff["summary"]["drift"] == 1
    assert any(item["field"] == "subscription_host" for item in diff["rows"][0]["diffs"])


def test_append_missing_stackpilot_server_to_inventory_document():
    raw = {
        "defaults": {"sshUser": "root"},
        "servers": [
            {
                "name": "hk",
                "ip": "203.0.113.32",
                "region": "Hong Kong",
                "expectedNodeHost": "203.0.113.32",
            }
        ],
    }
    inventory = {
        "defaults": {"ssh_user": "root"},
        "servers": [
            {
                "name": "hk",
                "host": "203.0.113.32",
                "ssh_user": "root",
                "ssh_port": 22,
                "region": "Hong Kong",
                "expected_node_host": "203.0.113.32",
                "subscription_scheme": "",
                "subscription_host": "",
                "notes": "",
                "blocked_domains": [],
                "has_subscription_url": False,
            }
        ],
    }

    exported = vps_service._append_stackpilot_servers_to_inventory(
        raw,
        [_server(name="美国VPS", host="198.51.100.85", region="美国", subscription_domain="us.example.com", subscription_scheme="https", expected_node_host="us.example.com")],
        inventory,
        selected_names=set(),
    )

    assert exported == 1
    assert raw["servers"][1] == {
        "name": "美国VPS",
        "ip": "198.51.100.85",
        "region": "美国",
        "expectedNodeHost": "us.example.com",
        "subscriptionScheme": "https",
        "subscriptionHost": "us.example.com",
        "notes": "prod node",
    }


def test_inventory_diff_ignores_deployment_host():
    inventory = {"path": "servers.local.json", "defaults": {"ssh_user": "root"}, "servers": []}
    deployment_host = _server(
        id=99,
        name="StackPilot 部署机",
        host="192.168.1.10",
        auth_type="local-docker-socket",
        sing_box_status="unknown",
        nginx_status="unknown",
        tags=["部署机"],
    )

    diff = build_inventory_diff([deployment_host], inventory)

    assert diff["summary"]["stackpilot_total"] == 0
    assert diff["summary"]["missing_in_inventory"] == 0
    assert diff["rows"] == []


def test_append_missing_stackpilot_server_skips_deployment_host():
    raw = {"defaults": {"sshUser": "root"}, "servers": []}
    inventory = {"defaults": {"ssh_user": "root"}, "servers": []}
    deployment_host = _server(
        id=99,
        name="StackPilot 部署机",
        host="192.168.1.10",
        auth_type="local-docker-socket",
        sing_box_status="unknown",
        nginx_status="unknown",
        tags=["部署机"],
    )

    exported = vps_service._append_stackpilot_servers_to_inventory(
        raw,
        [deployment_host],
        inventory,
        selected_names=set(),
    )

    assert exported == 0
    assert raw["servers"] == []


def test_prepare_high_risk_operation_requires_confirmation():
    operation = prepare_vps_operation(_server(), "install", confirm=False)

    assert operation["status"] == "waiting_confirmation"
    assert operation["risk_level"] == "high"
    assert operation["confirmations"]
    assert operation["steps"] == []


def test_rotate_ports_requires_confirmation_before_remote_execution(monkeypatch):
    called = False

    def fake_rotate(server):
        nonlocal called
        called = True
        return {"status": "success", "steps": [], "probe_result": {}}

    monkeypatch.setattr(vps_service, "run_sing_box_plus_rotate_ports", fake_rotate)

    operation = prepare_vps_operation(_server(), "rotate-ports", confirm=False)

    assert operation["status"] == "waiting_confirmation"
    assert operation["confirmations"]
    assert operation["steps"] == []
    assert called is False


def test_rotate_ports_confirmed_executes_remote_and_returns_probe(monkeypatch, tmp_path):
    script = tmp_path / "sing-box-plus.sh"
    script.write_text(
        """#!/usr/bin/env bash
ensure_installed_or_hint(){ return 0; }
rotate_ports(){ echo rotated; }
# ===== 入口 =====
menu
""",
        encoding="utf-8",
    )
    remote_scripts: list[str] = []

    def fake_run_remote(server, remote_script, timeout):
        remote_scripts.append(remote_script)
        if "stackpilot-backups" in remote_script:
            return {"returncode": 0, "stdout": "backup_path=/root/stackpilot-backups/config.tar.gz\n", "stderr": ""}
        return {"returncode": 0, "stdout": "rotated\n", "stderr": ""}

    monkeypatch.setattr(vps_service, "resolve_sing_box_plus_script_path", lambda: script)
    monkeypatch.setattr(vps_service, "_run_remote_shell", fake_run_remote)
    monkeypatch.setattr(
        vps_service,
        "detect_server_state",
        lambda server: {
            "status": "available",
            "latency_ms": 31,
            "summary": "ok",
            "checked_at": datetime(2026, 7, 5, 8, 0, 0),
            "detected": {
                "subscription_status": "available",
                "subscription_total": "2",
                "public_subscription": {
                    "status": "available",
                    "http_status": 200,
                    "node_count": 2,
                    "expected_refs": 2,
                    "blocked_refs": [],
                    "url": "https://sub.example.com/sub/<redacted>",
                },
            },
        },
    )

    operation = prepare_vps_operation(_server(), "rotate-ports", confirm=True)

    assert operation["status"] == "success"
    assert len(remote_scripts) == 2
    assert "stackpilot-sing-box-plus" in remote_scripts[1]
    assert operation["result"]["backup_path"] == "/root/stackpilot-backups/config.tar.gz"
    assert operation["result"]["probe_result"]["detected"]["subscription_total"] == "2"


def test_rotate_ports_failed_output_is_redacted(monkeypatch, tmp_path):
    script = tmp_path / "sing-box-plus.sh"
    script.write_text(
        """#!/usr/bin/env bash
ensure_installed_or_hint(){ return 0; }
rotate_ports(){ echo rotated; }
# ===== 入口 =====
menu
""",
        encoding="utf-8",
    )
    calls = 0

    def fake_run_remote(server, remote_script, timeout):
        nonlocal calls
        calls += 1
        if calls == 1:
            return {"returncode": 0, "stdout": "backup_path=/root/stackpilot-backups/config.tar.gz\n", "stderr": ""}
        return {
            "returncode": 1,
            "stdout": "",
            "stderr": "failed vless://uuid-secret@example.com:443?token=abc /sub/secret-token",
        }

    monkeypatch.setattr(vps_service, "resolve_sing_box_plus_script_path", lambda: script)
    monkeypatch.setattr(vps_service, "_run_remote_shell", fake_run_remote)

    operation = prepare_vps_operation(_server(), "rotate-ports", confirm=True)
    serialized = json.dumps(operation, ensure_ascii=False, default=str)

    assert operation["status"] == "failed"
    assert "<node-uri-redacted>" in serialized
    assert "vless://" not in serialized
    assert "uuid-secret" not in serialized
    assert "secret-token" not in serialized


def test_prepare_health_operation_executes_probe(monkeypatch):
    def fake_detect(server):
        return {
            "status": "available",
            "latency_ms": 18,
            "summary": "ok",
            "checked_at": datetime(2026, 7, 4, 11, 0, 0),
            "detected": {
                "subscription_status": "available",
                "public_subscription": {
                    "status": "available",
                    "http_status": 200,
                    "node_count": 2,
                    "expected_refs": 2,
                    "blocked_refs": [],
                    "url": "https://sub.example.com/sub/<redacted>",
                },
            },
        }

    monkeypatch.setattr(vps_service, "detect_server_state", fake_detect)

    operation = prepare_vps_operation(_server(), "health")

    assert operation["status"] == "success"
    assert operation["steps"][0]["status"] == "done"
    assert [step["label"] for step in operation["steps"]] == ["连接 VPS", "读取运行状态", "验证公共订阅", "汇总风险"]
    assert operation["result"]["probe_result"]["detected"]["public_subscription"]["node_count"] == 2


def test_tunnel_checks_are_removed():
    with pytest.raises(ValueError, match="不支持"):
        prepare_vps_operation(_server(), "tunnel-check")
    script = vps_service._detection_script()
    assert "rathole" not in script.lower()
    assert "cloudflared" not in script.lower()
    assert subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True).returncode == 0
    embedded = script.split("python3 - <<'PY'\n", 1)[1].split("\nPY\n", 1)[0]
    compile(embedded, "<remote detection>", "exec")


def test_confirmed_install_operation_executes_with_current_region_label(monkeypatch):
    calls = []

    def fake_install(server, config):
        calls.append((server, config))
        return {
            "status": "success",
            "steps": [
                {"label": "安装脚本", "status": "done", "detail": "ok"},
                {"label": "安装验证", "status": "done", "detail": "ok"},
            ],
            "probe_result": {
                "status": "available",
                "summary": "ok",
                "detected": {
                    "subscription_status": "available",
                    "public_subscription": {"status": "available", "node_count": 6},
                },
            },
        }

    monkeypatch.setattr(vps_service, "run_sing_box_plus_install", fake_install)

    operation = prepare_vps_operation(
        _server(install_config={"region_label": "old"}),
        "install",
        confirm=True,
        config={
            "node_name": "us-001",
            "region_label": "us美国",
            "protocols": ["VLESS", "AnyTLS"],
            "web_entry": "built-in",
            "subscription_domain": "us.example.com",
        },
    )

    assert operation["status"] == "success"
    assert calls[0][1]["region_label"] == "us美国"
    assert operation["result"]["probe_result"]["detected"]["public_subscription"]["node_count"] == 6


def test_install_plan_flags_unchecked_ssh_and_udp_protocol():
    plan = build_install_plan(
        _server(ssh_status="unchecked", subscription_domain="", sni=""),
        {
            "node_name": "Tokyo-01",
            "region_label": "JP",
            "protocols": ["VMess", "Hysteria2"],
            "warp_enabled": True,
            "web_entry": "built-in",
        },
    )

    assert plan["risk_level"] == "medium"
    assert plan["configured"] == 5
    assert any("SSH" in item["message"] for item in plan["risk_items"])
    assert any("UDP" in item["message"] for item in plan["risk_items"])
    assert plan["steps"][0]["status"] == "pending"


def test_install_plan_marks_environment_check_done_after_ssh_probe():
    plan = build_install_plan(
        _server(ssh_status="available"),
        {
            "node_name": "Tokyo-01",
            "region_label": "JP",
            "sni": "www.bing.com",
            "protocols": ["VMess", "VLESS"],
            "warp_enabled": True,
            "web_entry": "built-in",
            "subscription_domain": "sub.example.com",
        },
    )

    assert plan["risk_level"] == "low"
    assert plan["configured"] == 7
    assert plan["steps"][0]["status"] == "done"


def test_bootstrap_payload_and_secret_scrub_do_not_leak_one_time_password():
    password = "FixedRootPass!123"
    normalized = normalize_bootstrap_payload(
        {
            "name": "hk",
            "host": "203.0.113.32",
            "port": 22,
            "ssh_user": "root",
            "password": password,
            "config": {"protocols": ["VLESS"], "password": password},
            "run_install": False,
            "confirm_install": False,
        }
    )
    response = {
        "status": "failed",
        "steps": [{"label": "密码连接", "status": "failed", "detail": f"bad password {password}"}],
        "server": {"install_config": {"password": password, "node_name": "hk"}},
        "result": {"error": password},
    }

    serialized = json.dumps(scrub_known_secrets(response, [password]), ensure_ascii=False, default=str)

    assert "password" not in normalized
    assert "password" not in normalized["config"]
    assert password not in serialized


def test_bootstrap_scrub_preserves_safe_credential_status():
    response = {
        "credential_status": {
            "configured": True,
            "status": "pending_host_key",
            "fingerprint": "SHA256:key",
            "host_key_fingerprint": "SHA256:host",
            "host_key_status": "pending_trust",
        },
        "credential": "secret",
        "private_key": "secret",
    }

    cleaned = scrub_known_secrets(response, ["secret"])

    assert cleaned["credential_status"]["host_key_fingerprint"] == "SHA256:host"
    assert cleaned["credential_status"]["host_key_status"] == "pending_trust"
    assert "credential" not in cleaned
    assert "private_key" not in cleaned


def test_bootstrap_expected_node_host_defaults_to_server_ip_for_web_entry():
    payload = normalize_bootstrap_payload(
        {
            "name": "us",
            "host": "198.51.100.85",
            "port": 22,
            "ssh_user": "root",
            "password": "FixedRootPass!123",
            "config": {
                "web_entry": "built-in",
                "subscription_domain": "us.example.com",
                "subscription_scheme": "https",
            },
            "run_install": True,
            "confirm_install": True,
        }
    )
    server = _server(expected_node_host="198.51.100.85")

    vps_service._apply_bootstrap_server_metadata(server, payload)

    # 订阅域名只用于订阅入口，节点地址应始终使用服务器 IP
    assert server.expected_node_host == "198.51.100.85"
    assert server.install_config["expected_node_host"] == "198.51.100.85"
    assert vps_service._runtime_payload(payload)["expected_node_host"] == "198.51.100.85"


def test_generate_bootstrap_keypair_keeps_private_key_in_memory(tmp_path, monkeypatch):
    monkeypatch.setattr(vps_service.settings, "data_dir", str(tmp_path))

    key = vps_service.generate_bootstrap_keypair()

    assert "PRIVATE KEY" in key["private_key"]
    assert key["public_key"].startswith("ssh-rsa ")
    assert key["public_key_path"] == ""
    assert not list(tmp_path.rglob("*"))


def test_detect_remote_server_state_requires_saved_credential_before_ssh(monkeypatch):
    def fail_if_shell_runs(*_args, **_kwargs):
        raise AssertionError("remote network service check must not use legacy ssh")

    monkeypatch.setattr(vps_service.subprocess, "run", fail_if_shell_runs)

    result = vps_service.detect_server_state(_server(host="10.0.0.8", auth_type="ssh-key"))

    assert result["status"] == "unavailable"
    assert "保存 SSH 私钥" in result["summary"]


def test_detect_remote_server_state_uses_saved_ssh_credential(monkeypatch):
    def fail_if_shell_runs(*_args, **_kwargs):
        raise AssertionError("remote network service check must not use legacy ssh")

    calls: list[dict[str, object]] = []

    def fake_run_ssh(server, script, *, timeout, action):
        calls.append({"server": server, "script": script, "timeout": timeout, "action": action})
        return {
            "returncode": 0,
            "stdout": "\n".join(
                [
                    "os=Ubuntu 24.04",
                    "arch=x86_64",
                    "load_15m=0.08",
                    "memory_percent=31",
                    "disk_percent=42",
                    "sing_box_status=running",
                    "nginx_status=running",
                    "subscription_status=available",
                ]
            ),
            "stderr": "",
        }

    monkeypatch.setattr(vps_service.subprocess, "run", fail_if_shell_runs)
    monkeypatch.setattr(vps_service, "_run_ssh_script", fake_run_ssh)
    server = _server(
        host="10.0.0.8",
        auth_type="ssh-key",
        credential_status="available",
        credential_host_key_status="trusted",
        credential_host_key_fingerprint="SHA256:host",
        execution_private_key="-----BEGIN OPENSSH PRIVATE KEY-----\nfake\n-----END OPENSSH PRIVATE KEY-----",
    )

    result = vps_service.detect_server_state(server)

    assert result["status"] == "available"
    assert result["detected"]["os"] == "Ubuntu 24.04"
    assert result["detected"]["nginx_status"] == "running"
    assert calls[0]["action"] == "网络服务状态检查"


def test_remote_network_service_shell_requires_saved_credential_before_ssh(monkeypatch):
    def fail_if_shell_runs(*_args, **_kwargs):
        raise AssertionError("remote network service maintenance must not use legacy ssh")

    monkeypatch.setattr(vps_service.subprocess, "run", fail_if_shell_runs)

    result = vps_service._run_remote_shell(_server(host="10.0.0.9", auth_type="ssh-key"), "echo ok", timeout=1)

    assert result["returncode"] == 1
    assert "保存 SSH 私钥" in result["stderr"]


def test_remote_network_service_shell_uses_saved_ssh_credential(monkeypatch):
    def fail_if_shell_runs(*_args, **_kwargs):
        raise AssertionError("remote network service maintenance must not use legacy ssh")

    calls: list[dict[str, object]] = []

    def fake_run_ssh(server, script, *, timeout, action):
        calls.append({"server": server, "script": script, "timeout": timeout, "action": action})
        return {"returncode": 0, "stdout": "ok /sub/secret-token", "stderr": ""}

    monkeypatch.setattr(vps_service.subprocess, "run", fail_if_shell_runs)
    monkeypatch.setattr(vps_service, "_run_ssh_script", fake_run_ssh)
    server = _server(
        host="10.0.0.9",
        auth_type="ssh-key",
        credential_status="available",
        credential_host_key_status="trusted",
        credential_host_key_fingerprint="SHA256:host",
        execution_private_key="-----BEGIN OPENSSH PRIVATE KEY-----\nfake\n-----END OPENSSH PRIVATE KEY-----",
    )

    result = vps_service._run_remote_shell(server, "echo ok", timeout=3)

    assert result["returncode"] == 0
    assert result["stdout"] == "ok /sub/<redacted>"
    assert calls[0]["action"] == "网络服务维护"


def test_remote_network_service_shell_reports_auth_failure_in_product_copy(monkeypatch):
    class FakeClient:
        def set_missing_host_key_policy(self, _policy):
            return None

        def connect(self, **_kwargs):
            raise vps_service.paramiko.AuthenticationException("Authentication failed.")

        def close(self):
            return None

    monkeypatch.setattr(vps_service.paramiko, "SSHClient", FakeClient)
    monkeypatch.setattr(vps_service, "_load_ssh_private_key", lambda _key: object())
    server = _server(
        host="10.0.0.9",
        auth_type="ssh-key",
        credential_status="available",
        credential_host_key_status="trusted",
        credential_host_key_fingerprint="SHA256:host",
        execution_private_key="-----BEGIN OPENSSH PRIVATE KEY-----\nfake\n-----END OPENSSH PRIVATE KEY-----",
    )

    result = vps_service._run_remote_shell(server, "echo ok", timeout=3)

    assert result["returncode"] == 1
    assert "SSH 认证失败" in result["stderr"]
    assert "authorized_keys" in result["stderr"]


def test_sing_box_plus_install_env_maps_protocols_and_defaults():
    env = build_sing_box_plus_install_env(
        {
            "protocols": ["VLESS", "Hysteria2", "Shadowsocks 2022", "Shadowsocks", "TUIC", "AnyTLS", "VMess", "Trojan"],
            "sni": "",
            "region_label": "",
            "subscription_domain": "sub.example.com",
            "web_entry": "disabled",
            "warp_enabled": False,
        },
        "Tokyo VPS",
    )

    assert env["ENABLE_VLESS_REALITY"] == "true"
    assert env["ENABLE_HYSTERIA2"] == "true"
    assert env["ENABLE_SS2022"] == "true"
    assert env["ENABLE_SS"] == "true"
    assert env["ENABLE_TUIC"] == "true"
    assert env["ENABLE_ANYTLS"] == "true"
    assert env["ENABLE_VMESS_WS"] == "true"
    assert env["ENABLE_TROJAN_REALITY"] == "true"
    assert env["REALITY_SERVER"] == "www.tesla.com"
    assert env["REGION_TAG"] == "Tokyo VPS"
    assert env["WEB_DOMAIN"] == ""
    assert env["ENABLE_WARP"] == "false"


def test_selected_protocols_have_explicit_env_flag_mapping():
    selected = vps_service._selected_protocols(["Shadowsocks 2022", "Shadowsocks", "SS2022", "SS"])

    assert selected == ["shadowsocks2022", "shadowsocks"]
    assert set(selected).issubset(vps_service.PROTOCOL_ENV_FLAGS)
    assert vps_service.PROTOCOL_ENV_FLAGS["shadowsocks2022"] == "ENABLE_SS2022"
    assert vps_service.PROTOCOL_ENV_FLAGS["shadowsocks"] == "ENABLE_SS"


def test_tail_text_redacts_node_uris():
    raw = "\n".join(
        [
            "vless://uuid-secret@example.com:443?pbk=secret#jp",
            "trojan://trojan-secret@example.com:443#jp",
            "hysteria2://hy2-secret@example.com:443#jp",
            "hy2://hy2-short-secret@example.com:443#jp",
            "vmess://encoded-secret",
            "ss://method:secret@example.com:8388#jp",
            "ssr://encoded-secret",
            "tuic://uuid:secret@example.com:443#jp",
            "anytls://secret@example.com:443#jp",
        ]
    )

    tailed = vps_service._tail_text(raw)

    assert tailed.count("<node-uri-redacted>") == 9
    for scheme in ["vless://", "trojan://", "hysteria2://", "hy2://", "vmess://", "ss://", "ssr://", "tuic://", "anytls://"]:
        assert scheme not in tailed
    assert "secret" not in tailed


def test_sing_box_plus_install_result_omits_success_stdout(monkeypatch, tmp_path):
    script = tmp_path / "sing-box-plus.sh"
    script.write_text("#!/usr/bin/env bash\n# ===== 入口 =====\nmenu\n", encoding="utf-8")
    stdout = "installed\nvless://uuid-secret@example.com:443?pbk=secret#jp\nss://method:secret@example.com:8388#jp\n"

    monkeypatch.setattr(vps_service, "resolve_sing_box_plus_script_path", lambda: script)
    monkeypatch.setattr(vps_service, "_run_remote_shell", lambda server, remote_script, timeout: {"returncode": 0, "stdout": stdout, "stderr": ""})
    monkeypatch.setattr(vps_service, "detect_server_state", lambda server: {"status": "available", "summary": "SSH available"})

    result = vps_service.run_sing_box_plus_install(_server(), {"protocols": ["VLESS"]})
    serialized = json.dumps(result, ensure_ascii=False, default=str)

    assert "output" not in result
    assert "vless://" not in serialized
    assert "ss://" not in serialized
    assert "uuid-secret" not in serialized


def test_sing_box_plus_install_installs_iptables_when_missing(monkeypatch, tmp_path):
    script = tmp_path / "sing-box-plus.sh"
    script.write_text("#!/usr/bin/env bash\n# ===== 入口 =====\nmenu\n", encoding="utf-8")
    remote_scripts: list[str] = []

    def fake_run_remote(server, remote_script, timeout):
        remote_scripts.append(remote_script)
        return {"returncode": 0, "stdout": "installed\n", "stderr": ""}

    monkeypatch.setattr(vps_service, "resolve_sing_box_plus_script_path", lambda: script)
    monkeypatch.setattr(vps_service, "_run_remote_shell", fake_run_remote)
    monkeypatch.setattr(vps_service, "detect_server_state", lambda server: {"status": "available", "summary": "SSH available"})

    result = vps_service.run_sing_box_plus_install(_server(), {"protocols": ["Hysteria2"]})

    assert result["status"] == "success"
    assert "command -v iptables" in remote_scripts[0]
    assert "apt-get install -y iptables" in remote_scripts[0]


def test_sing_box_plus_install_result_redacts_failed_error_tail(monkeypatch, tmp_path):
    script = tmp_path / "sing-box-plus.sh"
    script.write_text("#!/usr/bin/env bash\n# ===== 入口 =====\nmenu\n", encoding="utf-8")
    stdout = "failed\nhysteria2://hy2-secret@example.com:443#jp\ntuic://uuid:secret@example.com:443#jp\n"

    monkeypatch.setattr(vps_service, "resolve_sing_box_plus_script_path", lambda: script)
    monkeypatch.setattr(vps_service, "_run_remote_shell", lambda server, remote_script, timeout: {"returncode": 1, "stdout": stdout, "stderr": ""})

    result = vps_service.run_sing_box_plus_install(_server(), {"protocols": ["Hysteria2", "TUIC"]})
    serialized = json.dumps(result, ensure_ascii=False, default=str)

    assert result["error_tail"].count("<node-uri-redacted>") == 2
    assert "hysteria2://" not in serialized
    assert "tuic://" not in serialized
    assert "hy2-secret" not in serialized


def test_sing_box_plus_noninteractive_script_replaces_menu_entry():
    source = """#!/usr/bin/env bash
deploy_native(){ echo ok; }
ensure_any_protocol_enabled(){ :; }
save_env(){ :; }
# ===== 入口 =====
menu
"""
    script = build_sing_box_plus_noninteractive_script(
        source,
        build_sing_box_plus_install_env({"protocols": [], "warp_enabled": True}, "hk"),
    )

    assert "# ===== 入口 =====" not in script
    assert script.rstrip().endswith("deploy_native")
    assert script.index("load_env || true") < script.index("export ENABLE_VLESS_REALITY=false")
    assert script.index("export ENABLE_VLESS_REALITY=false") < script.index("export ENABLE_VLESS_REALITY=true")


def test_sing_box_plus_rotate_ports_script_calls_rotate_ports():
    source = """#!/usr/bin/env bash
ensure_installed_or_hint(){ :; }
rotate_ports(){ echo rotated; }
# ===== 入口 =====
menu
"""

    script = build_sing_box_plus_rotate_ports_script(source)

    assert "# ===== 入口 =====" not in script
    assert "rotate_ports" in script
    assert "menu" not in script.split("# ===== StackPilot 非交互入口 =====", 1)[1]


def test_resolve_sing_box_plus_script_path_uses_configured_path(tmp_path):
    script = tmp_path / "sing-box-plus.sh"
    script.write_text("#!/usr/bin/env bash\n# ===== 入口 =====\nmenu\n", encoding="utf-8")

    assert resolve_sing_box_plus_script_path(str(script)) == script


def test_resolve_sing_box_plus_script_path_uses_explicit_inventory_path(monkeypatch, tmp_path):
    repo = tmp_path / "Sing-Box-Plus"
    ops = repo / "ops"
    ops.mkdir(parents=True)
    inventory = ops / "servers.local.json"
    inventory.write_text("{}", encoding="utf-8")
    script = repo / "sing-box-plus.sh"
    script.write_text("#!/usr/bin/env bash\n# ===== 入口 =====\nmenu\n", encoding="utf-8")
    monkeypatch.setattr(vps_service.settings, "sing_box_plus_script_path", "")
    monkeypatch.setattr(vps_service.settings, "sing_box_plus_inventory_path", str(inventory))

    assert resolve_sing_box_plus_script_path() == script


def test_resolve_sing_box_plus_script_path_does_not_use_cwd_sibling_fallback(monkeypatch, tmp_path):
    app_dir = tmp_path / "workspace" / "org" / "app" / "StackPilot"
    sibling_repo = tmp_path / "workspace" / "org" / "Sing-Box-Plus"
    app_dir.mkdir(parents=True)
    sibling_repo.mkdir(parents=True)
    (sibling_repo / "sing-box-plus.sh").write_text("#!/usr/bin/env bash\n# ===== 入口 =====\nmenu\n", encoding="utf-8")
    monkeypatch.chdir(app_dir)
    monkeypatch.setattr(vps_service.settings, "sing_box_plus_script_path", "")
    monkeypatch.setattr(vps_service.settings, "sing_box_plus_inventory_path", "")

    with pytest.raises(FileNotFoundError, match="未配置 Sing-Box-Plus 安装脚本路径"):
        resolve_sing_box_plus_script_path()
