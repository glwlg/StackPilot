import base64
import json
from datetime import datetime
from types import SimpleNamespace

import httpx
import pytest

from app.services import vps_service
from app.services.vps_service import (
    apply_probe_result,
    build_sing_box_plus_install_env,
    build_sing_box_plus_noninteractive_script,
    build_install_plan,
    build_inventory_diff,
    resolve_sing_box_plus_script_path,
    normalize_bootstrap_payload,
    mask_subscription_url,
    prepare_vps_operation,
    read_sing_box_inventory,
    scrub_known_secrets,
    serialize_server,
    verify_public_subscription,
)


def _server(**overrides):
    data = {
        "id": 3,
        "name": "东京 VPS",
        "host": "103.12.0.21",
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
        "expected_node_host": "103.12.0.21",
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
    server = _server(host="82.40.32.152")
    monkeypatch.setattr(vps_service.settings, "vps_ssh_run_as_user", "luwei")

    command = vps_service._ssh_command(server)

    assert command[:5] == ["sudo", "-n", "-H", "-u", "luwei"]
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
                "subscription_domain": "jj.651971564.xyz",
                "public_endpoint": "https://jj.651971564.xyz",
                "subscription_scheme": "https",
                "expected_node_host": "82.40.32.152",
                "subscription_url_masked": "https://jj.651971564.xyz/sub/<redacted>",
                "subscription_total": "12",
                "subscription_healthy": "12",
                "subscription_status": "available",
                "public_subscription": {
                    "status": "available",
                    "http_status": 200,
                    "node_count": 12,
                    "expected_refs": 12,
                    "blocked_refs": [],
                    "url": "https://jj.651971564.xyz/sub/<redacted>",
                },
                "sni": "www.tesla.com",
                "rathole_endpoint": "82.40.32.152:24445",
                "tunnel_mode": "cloudflared QUIC + rathole noise",
                "detected_protocols_json": '["VLESS","Hysteria2","Shadowsocks"]',
                "detected_nodes_json": '[{"tag":"vless-reality","type":"VLESS","port":36392,"sni":"www.tesla.com","warp":false}]',
            },
        },
    )

    assert server.subscription_status == "available"
    assert server.subscription_total == 12
    assert server.subscription_healthy == 12
    assert server.public_endpoint == "https://jj.651971564.xyz"
    assert server.subscription_url is None
    assert server.subscription_scheme == "https"
    assert server.expected_node_host == "82.40.32.152"
    assert server.sni == "www.tesla.com"
    assert server.rathole_endpoint == "82.40.32.152:24445"
    assert server.tunnel_mode == "cloudflared QUIC + rathole noise"
    assert server.install_config["template"] == "balanced"
    assert server.install_config["detected"]["subscription_url_masked"] == "https://jj.651971564.xyz/sub/<redacted>"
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
                    "expected_node_host": "91.213.174.232",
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


def test_verify_public_subscription_decodes_base64_and_checks_expected_refs():
    body = base64.b64encode("vless://91.213.174.232:443#hk\nhysteria2://91.213.174.232:8443#hy2".encode()).decode()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/sub/secret-token":
            return httpx.Response(200, text=body)
        return httpx.Response(404, text="")

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://vh.example")

    result = verify_public_subscription(
        "https://vh.example/sub/secret-token",
        expected_node_host="91.213.174.232",
        blocked_domains=["651971564.xyz"],
        client=client,
    )

    assert result["status"] == "available"
    assert result["node_count"] == 2
    assert result["expected_refs"] == 2
    assert result["blocked_refs"] == []
    assert result["url"] == "https://vh.example/sub/<redacted>"
    assert "secret-token" not in json.dumps(result, default=str)


def test_verify_public_subscription_flags_blocked_refs():
    body = base64.b64encode("vless://old.651971564.xyz:443#bad".encode()).decode()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=body)

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://vh.example")

    result = verify_public_subscription(
        "https://vh.example/sub/secret-token",
        expected_node_host="91.213.174.232",
        blocked_domains=["651971564.xyz"],
        client=client,
    )

    assert result["status"] == "warning"
    assert result["expected_refs"] == 0
    assert result["blocked_refs"] == [{"value": "651971564.xyz", "count": 1}]


def test_read_inventory_and_diff_omit_subscription_secret(tmp_path):
    inventory_path = tmp_path / "servers.local.json"
    inventory_path.write_text(
        json.dumps(
            {
                "defaults": {"sshUser": "root", "blockedDomains": ["blocked.example"]},
                "servers": [
                    {
                        "name": "hk",
                        "ip": "91.213.174.232",
                        "region": "Hong Kong",
                        "expectedNodeHost": "91.213.174.232",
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
    diff = build_inventory_diff([_server(name="hk", host="91.213.174.232", subscription_domain="", subscription_scheme="")], inventory)

    assert inventory["servers"][0]["has_subscription_url"] is True
    assert "subscriptionUrl" not in inventory["servers"][0]
    assert "secret-token" not in json.dumps(inventory, default=str)
    assert diff["summary"]["drift"] == 1
    assert any(item["field"] == "subscription_host" for item in diff["rows"][0]["diffs"])


def test_prepare_high_risk_operation_requires_confirmation():
    operation = prepare_vps_operation(_server(), "install", confirm=False)

    assert operation["status"] == "waiting_confirmation"
    assert operation["risk_level"] == "high"
    assert operation["confirmations"]
    assert operation["steps"] == []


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
                "tunnel_mode": "cloudflared QUIC",
            },
        }

    monkeypatch.setattr(vps_service, "detect_server_state", fake_detect)

    operation = prepare_vps_operation(_server(), "health")

    assert operation["status"] == "success"
    assert operation["steps"][0]["status"] == "done"
    assert operation["result"]["probe_result"]["detected"]["public_subscription"]["node_count"] == 2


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
            "host": "91.213.174.232",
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
    assert script.index("export ENABLE_VLESS_REALITY=false") < script.index("export ENABLE_VLESS_REALITY=true")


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
    app_dir = tmp_path / "workspace" / "glwlg" / "app" / "StackPilot"
    sibling_repo = tmp_path / "workspace" / "glwlg" / "Sing-Box-Plus"
    app_dir.mkdir(parents=True)
    sibling_repo.mkdir(parents=True)
    (sibling_repo / "sing-box-plus.sh").write_text("#!/usr/bin/env bash\n# ===== 入口 =====\nmenu\n", encoding="utf-8")
    monkeypatch.chdir(app_dir)
    monkeypatch.setattr(vps_service.settings, "sing_box_plus_script_path", "")
    monkeypatch.setattr(vps_service.settings, "sing_box_plus_inventory_path", "")

    with pytest.raises(FileNotFoundError, match="未配置 Sing-Box-Plus 安装脚本路径"):
        resolve_sing_box_plus_script_path()
