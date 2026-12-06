import copy
import json
import os
import subprocess
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import vps as vps_api
from app.core.database import Base
from app.models import Server

from app.services import vps_service


@pytest.fixture
def sni_files(tmp_path):
    config = {
        "inbounds": [
            {"type": "vless", "tag": "reality", "listen_port": 23456,
             "users": [{"uuid": "existing-user"}],
             "tls": {"enabled": True, "server_name": "old.example.com",
                     "reality": {"enabled": True, "private_key": "existing-key",
                                 "handshake": {"server": "old.example.com", "server_port": 443}}}},
            {"type": "hysteria2", "tag": "rdp", "listen_port": 33901,
             "tls": {"certificate_path": "/existing/cert", "key_path": "/existing/key"}},
        ],
        "route": {"rules": [{"inbound": ["rdp"], "outbound": "rdp-service"}]},
    }
    (tmp_path / "config.json").write_text(json.dumps(config))
    (tmp_path / "env.conf").write_text("REALITY_SERVER=old.example.com\n")
    binary = tmp_path / "sing-box"
    binary.write_text('#!/bin/sh\nexit "${CHECK_RESULT:-0}"\n')
    binary.chmod(0o700)
    source = r'''#!/usr/bin/env bash
set -euo pipefail
CONF_JSON="$SB_DIR/config.json"
BIN_PATH="$SB_DIR/sing-box"
load_env(){ source "$SB_DIR/env.conf"; }
ensure_installed_or_hint(){ test -f "$CONF_JSON"; }
load_creds(){ :; }
load_ports(){ :; }
save_env(){ printf 'REALITY_SERVER=%s\n' "$REALITY_SERVER" > "$SB_DIR/env.conf"; }
restart_singbox_safe(){ echo restarted > "$SB_DIR/restarted"; }
build_links(){ load_env; }
write_subscription_current(){ printf '%s' "$REALITY_SERVER" > "$SB_DIR/subscription"; }
# ===== 入口 =====
menu
'''
    return tmp_path, config, source


def run_sni_script(sni_files, **env):
    path, _, source = sni_files
    script = vps_service.build_sing_box_plus_update_sni_script(source, "new.example.com")
    return subprocess.run(
        ["bash", "-s"], input=script, text=True, capture_output=True,
        env={**os.environ, "SB_DIR": str(path), **env}, timeout=10,
    )


def test_sni_update_preserves_ports_credentials_and_custom_inbounds(sni_files):
    path, original, _ = sni_files
    result = run_sni_script(sni_files)
    assert result.returncode == 0, result.stderr
    expected = copy.deepcopy(original)
    expected["inbounds"][0]["tls"]["server_name"] = "new.example.com"
    expected["inbounds"][0]["tls"]["reality"]["handshake"]["server"] = "new.example.com"
    assert json.loads((path / "config.json").read_text()) == expected
    assert (path / "env.conf").read_text() == "REALITY_SERVER=new.example.com\n"
    assert (path / "subscription").read_text() == "new.example.com"
    assert (path / "restarted").exists()


def test_sni_update_preserves_king_domain_and_local_handshake(sni_files):
    path, original, _ = sni_files
    king = copy.deepcopy(original["inbounds"][0])
    king["tag"] = "vless-reality-king"
    king["listen_port"] = 443
    king["tls"]["server_name"] = "subscription.example.com"
    king["tls"]["reality"]["handshake"] = {"server": "127.0.0.1", "server_port": 18443}
    original["inbounds"].append(king)
    (path / "config.json").write_text(json.dumps(original))
    result = run_sni_script(sni_files)
    assert result.returncode == 0, result.stderr
    updated = json.loads((path / "config.json").read_text())
    assert updated["inbounds"][-1] == king
    assert updated["inbounds"][0]["tls"]["server_name"] == "new.example.com"


def test_sni_invalid_generated_config_leaves_existing_config_intact(sni_files):
    path, original, _ = sni_files
    result = run_sni_script(sni_files, CHECK_RESULT="1")
    assert result.returncode != 0
    assert json.loads((path / "config.json").read_text()) == original
    assert (path / "env.conf").read_text() == "REALITY_SERVER=old.example.com\n"
    assert not (path / "restarted").exists()
    assert not list(path.glob("config.json.sni.*"))


def test_sni_without_reality_fails_without_writing(sni_files):
    path, _, _ = sni_files
    config = {"inbounds": [{"type": "hysteria2", "listen_port": 23456}]}
    (path / "config.json").write_text(json.dumps(config))
    result = run_sni_script(sni_files)
    assert result.returncode != 0
    assert "没有启用 Reality" in result.stderr
    assert json.loads((path / "config.json").read_text()) == config
    assert not (path / "restarted").exists()


@pytest.mark.parametrize("value", ["", "https://example.com", "example.com:443", "x/../x", "$(touch /tmp/pwn)", "-bad.example"])
def test_invalid_sni_rejected_before_remote_execution(monkeypatch, value):
    def unexpected(*args, **kwargs):
        pytest.fail("Invalid SNI must not connect to a server")
    monkeypatch.setattr(vps_service, "_run_remote_shell", unexpected)
    with pytest.raises(ValueError):
        vps_service.run_sing_box_plus_update_sni(SimpleNamespace(), value)


def test_sni_requires_confirmation(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Unconfirmed task must not change a server")
    monkeypatch.setattr(vps_service, "run_sing_box_plus_update_sni", unexpected)
    result = vps_service.prepare_vps_operation(SimpleNamespace(id=10, name="US02"), "update-sni", config={"sni": "new.example.com"})
    assert result["status"] == "waiting_confirmation"


@pytest.mark.parametrize("failed_stage", [None, "backup", "reload", "subscription"])
def test_confirmed_sni_task_reports_actual_failed_stage(monkeypatch, sni_files, failed_stage):
    path, _, source = sni_files
    source_path = path / "source.sh"
    source_path.write_text(source)
    monkeypatch.setattr(vps_service, "resolve_sing_box_plus_script_path", lambda: source_path)
    calls = []

    def remote(server, script, timeout):
        calls.append(script)
        backup = "stackpilot-backups" in script
        failed = failed_stage == "backup" if backup else failed_stage in {"reload", "subscription"}
        return {
            "returncode": 1 if failed else 0,
            "stdout": "backup_path=/backup/config.tar.gz\n" if backup else f"stackpilot_stage={failed_stage}\n",
            "stderr": "expected failure" if failed else "",
        }

    monkeypatch.setattr(vps_service, "_run_remote_shell", remote)
    monkeypatch.setattr(vps_service, "detect_server_state", lambda _: {
        "status": "available",
        "detected": {"sni": "new.example.com", "sing_box_status": "running", "subscription_status": "available"},
    })
    result = vps_service.prepare_vps_operation(
        SimpleNamespace(name="US02"), "update-sni", confirm=True, config={"sni": "new.example.com"},
    )
    assert result["status"] == ("failed" if failed_stage else "success")
    if failed_stage:
        index = {"backup": 1, "reload": 3, "subscription": 4}[failed_stage]
        assert result["steps"][index]["status"] == "failed"
        assert all(step["status"] == "done" for step in result["steps"][:index])
    assert len(calls) == (1 if failed_stage == "backup" else 2)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["waiting_confirmation", "failed", "success"])
async def test_sni_api_only_records_observed_sni(monkeypatch, status):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    def prepare(server, operation_type, *, confirm, config):
        assert server.sni == "old.example.com"
        assert config == {"sni": "new.example.com"}
        result = {}
        if status == "success":
            result["probe_result"] = {"status": "available", "detected": {"sni": "new.example.com"}}
        return {
            "title": "更新 SNI", "task_type": "vps_update-sni", "status": status,
            "risk_level": "high", "plan": [], "steps": [], "confirmations": [], "result": result,
        }

    async def no_probe(*args):
        return []

    monkeypatch.setattr(vps_api, "prepare_vps_operation", prepare)
    monkeypatch.setattr(vps_api, "probe_server_capabilities", no_probe)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            server = Server(name="US02", host="203.0.113.10", auth_type="ssh-key", sni="old.example.com")
            session.add(server)
            await session.commit()
            response = await vps_api.create_server_operation(
                server.id, vps_api.VpsOperationRequest(
                    operation_type="update-sni", confirm=status != "waiting_confirmation",
                    config={"sni": "new.example.com"},
                ), session,
            )
            await session.commit()
            await session.refresh(server)
            expected = "new.example.com" if status == "success" else "old.example.com"
            assert server.sni == expected
            assert response["server"]["sni"] == expected
    finally:
        await engine.dispose()
