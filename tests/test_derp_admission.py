import base64
import hashlib
import json
import re
import secrets
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.database import Base
from app.models import DerpAlert, DerpDevice, DerpRelay, OpsTask, Server
from app.services.derp_keys import (
    RAINYUN_RELAY,
    UNVERIFIABLE,
    DerpConfigError,
    WhitelistDevice,
    build_deploy_plan,
    compare_inventory,
    evaluate_security,
    fingerprint_public_key,
    interpret_admission,
    interpret_netcheck,
    normalize_public_key,
    observed_listen_addresses,
    parse_service_config,
    parse_whitelist,
    port_indicator,
    render_whitelist,
)
from app.services.derp_remote import (
    LocalTailscale,
    _probe_stun,
    execute_remote_program,
    remote_program_source,
    run_local_tailscale,
    stun_success_response,
    tailscale_stun_request,
)
from app.services.derp_service import (
    DerpOperationError,
    add_device,
    build_takeover_spec,
    reauthorize_device,
    refresh_relay,
    revoke_device,
    run_reject_test,
    run_relay_test,
    save_tailscale_source,
    serialize_relay,
    takeover_relay,
)
from app.services import derp_service


def _key(seed: int) -> str:
    return "nodekey:" + base64.b64encode(bytes([seed]) * 32).decode("ascii")


def _hex_key(seed: int) -> str:
    return "nodekey:" + (bytes([seed]) * 32).hex()


def _document(count: int = 7) -> str:
    return json.dumps([{"name": f"device-{index}", "public_key": _key(index)} for index in range(1, count + 1)], ensure_ascii=False)


class FakeRemote:
    def __init__(self, text: str) -> None:
        self.text = text
        self.calls: list[object] = []
        self.fail = False
        self.listen_text = "LISTEN 0 128 127.0.0.1:8081 0.0.0.0:*\n"
        self.derper_exec = "--verify-client-url=http://127.0.0.1:8081/verify --verify-client-url-fail-open=false"
        self.admission_exec = "--addr 127.0.0.1:8081"
        self.admit_results: dict[str, dict] = {}
        self.status_text = "{}"
        self.netcheck_text = ""

    def snapshot(self, _spec: dict) -> dict:
        self.calls.append("snapshot")
        present = bool(self.text)
        return {
            "services": {
                "derper.service": {
                    "active": "active",
                    "sub": "running",
                    "exec_start": self.derper_exec,
                    "unit_text": f"ExecStart=/usr/local/bin/derper {self.derper_exec}\n",
                    "error": "",
                },
                "derper-admission.service": {
                    "active": "active",
                    "sub": "running",
                    "exec_start": self.admission_exec,
                    "unit_text": f"ExecStart=/usr/local/bin/derper-admission {self.admission_exec}\n",
                    "error": "",
                },
            },
            "whitelist_text": self.text if present else "",
            "whitelist_sha256": hashlib.sha256(self.text.encode()).hexdigest() if present else "",
            "whitelist_error": "" if present else "白名单文件为空，不能当作有效基线",
            "listen_text": self.listen_text,
            "listen_error": "",
        }

    def replace_whitelist(self, spec: dict) -> dict:
        self.calls.append("replace")
        if self.fail:
            raise HTTPException(status_code=409, detail="写入失败，未关闭准入")
        current = hashlib.sha256(self.text.encode()).hexdigest()
        if spec["baseline_sha256"] != current:
            raise HTTPException(status_code=409, detail="远端白名单已变化，未写入")
        if not str(spec["content"]).strip():
            raise HTTPException(status_code=409, detail="拒绝写入空白白名单")
        verify_url = str(spec.get("verify_url") or "")
        wire_keys: list[str] = []
        if verify_url:
            try:
                payload = json.loads(spec["content"])
                if not isinstance(payload, list) or not payload or not all(isinstance(item, dict) for item in payload):
                    raise ValueError("白名单不是准入服务接受的设备列表，未写入")
                for item in payload:
                    key = item.get("public_key")
                    if not isinstance(key, str) or not re.fullmatch(r"nodekey:[0-9a-f]{64}", key):
                        raise ValueError("白名单公钥不是准入服务接受的十六进制，未写入")
                    wire_keys.append(key)
                if len(set(wire_keys)) != len(wire_keys):
                    raise ValueError("白名单存在重复公钥，未写入")
            except (ValueError, json.JSONDecodeError) as exc:
                detail = str(exc).strip() or "白名单公钥不是准入服务接受的十六进制，未写入"
                raise HTTPException(status_code=409, detail=detail) from exc
        previous = self.text
        self.text = spec["content"]
        if verify_url:
            allowed = self.admit(verify_url, wire_keys[0])
            denied = self.admit(verify_url, "nodekey:" + secrets.token_hex(32))

            def decision(response: dict) -> bool | None:
                if response.get("status_code") != 200:
                    return None
                try:
                    body = json.loads(response.get("body") or "")
                except json.JSONDecodeError:
                    return None
                value = body.get("Allow") if isinstance(body, dict) else None
                return value if isinstance(value, bool) else None

            if decision(allowed) is not True or decision(denied) is not False:
                self.text = previous
                raise HTTPException(status_code=409, detail="准入校验未通过，已恢复原来的白名单")
        return {
            "backup_path": "/etc/derper-admission/backups/allowed-keys.json.bak",
            "sha256": hashlib.sha256(self.text.encode()).hexdigest(),
            "verified": True,
            "admission": {"allow": True, "reject": True} if verify_url else None,
        }

    def restart_derper(self, unit: str) -> dict:
        self.calls.append(("restart", unit))
        if "admission" in unit:
            raise HTTPException(status_code=409, detail="不能重启准入服务")
        return {"unit": unit, "active": "active"}

    def admit(self, url: str, public_key: str) -> dict:
        self.calls.append(("admit", url, public_key))
        if public_key in self.admit_results:
            return self.admit_results[public_key]
        if "*" in self.admit_results:
            return self.admit_results["*"]
        if not re.fullmatch(r"nodekey:[0-9a-f]{64}", public_key or ""):
            return {"status_code": 400, "body": "invalid", "error": ""}
        try:
            payload = json.loads(self.text)
            keys = [item["public_key"] for item in payload if isinstance(item, dict)]
        except (json.JSONDecodeError, TypeError, KeyError):
            return {"status_code": 503, "body": "allowlist unavailable", "error": ""}
        if not keys or any(not re.fullmatch(r"nodekey:[0-9a-f]{64}", key) for key in keys):
            return {"status_code": 503, "body": "allowlist unavailable", "error": ""}
        return {"status_code": 200, "body": json.dumps({"Allow": public_key in keys}), "error": ""}

    def tailscale_status(self) -> str:
        return self.status_text

    def tailscale_netcheck(self) -> str:
        return self.netcheck_text


def _ports(_host: str, _derp: int, _stun: int) -> dict:
    return {"derp_tcp": True, "stun_udp": True}


async def _session_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
def _derp_preset_fixture(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setitem(RAINYUN_RELAY, "host", "203.0.113.69")
    monkeypatch.setitem(RAINYUN_RELAY, "ssh_port", 2222)
    monkeypatch.setitem(RAINYUN_RELAY, "name", "Relay01 DERP")
    monkeypatch.setitem(RAINYUN_RELAY, "public_host", "203.0.113.69")
    monkeypatch.setitem(RAINYUN_RELAY, "derp_port", 54443)
    monkeypatch.setitem(RAINYUN_RELAY, "stun_port", 34780)
    monkeypatch.setitem(RAINYUN_RELAY, "expected_device_count", 7)


def _server() -> Server:
    return Server(name="Relay01", host=RAINYUN_RELAY["host"], port=RAINYUN_RELAY["ssh_port"], auth_type="ssh-key", sing_box_status="unknown")


def test_public_key_rejects_private_material_without_echoing_it():
    secret = "privkey:" + "ab" * 32
    with pytest.raises(DerpConfigError) as caught:
        normalize_public_key(secret)
    assert "ab" * 16 not in str(caught.value)
    with pytest.raises(DerpConfigError) as caught:
        parse_whitelist(json.dumps({"keys": [_key(1)], "private_key": "supersecretvalue"}))
    assert "supersecretvalue" not in str(caught.value)


def test_whitelist_roundtrip_preserves_extra_fields_and_refuses_blank():
    original = json.dumps({"comment": "baseline", "keys": [_key(index) for index in range(1, 8)]}, ensure_ascii=False)
    parsed = parse_whitelist(original)
    rendered = render_whitelist(parsed.format, parsed.devices, parsed.extras)
    payload = json.loads(rendered)
    assert payload["comment"] == "baseline"
    assert payload["keys"] == [_hex_key(index) for index in range(1, 8)]
    assert _key(1) not in rendered
    with pytest.raises(DerpConfigError, match="空白"):
        render_whitelist(parsed.format, [], parsed.extras)


def test_hex_whitelist_roundtrip_does_not_become_base64():
    original = json.dumps([{"name": "home", "public_key": _hex_key(1).upper(), "ipv4": "100.64.0.1"}], ensure_ascii=False)
    parsed = parse_whitelist(original)
    rendered = render_whitelist(parsed.format, parsed.devices, parsed.extras)
    again = parse_whitelist(rendered)
    assert json.loads(rendered)[0]["public_key"] == _hex_key(1)
    assert again.devices[0].public_key == _hex_key(1)
    assert _key(1) not in rendered
    assert normalize_public_key(_key(1)) == _hex_key(1)
    base64_document = json.dumps([{"name": "home", "public_key": _key(1)}], ensure_ascii=False)
    rewritten = render_whitelist("list-devices", parse_whitelist(base64_document).devices, {})
    assert json.loads(rewritten)[0]["public_key"] == _hex_key(1)
    assert _key(1) not in rewritten


def test_missing_device_source_is_not_treated_as_normal_and_unknown_is_not_authorized():
    authorized = [WhitelistDevice(name="home", public_key=_key(1), fingerprint=fingerprint_public_key(_key(1)), tailscale_node_id="n1")]
    unavailable = compare_inventory(authorized, None, source_ok=False, source_error="无法获取 Tailscale 设备数据")
    assert unavailable["status"] == UNVERIFIABLE
    assert unavailable["treat_as_normal"] is False
    assert unavailable["changes"] == []
    from app.services.derp_keys import TailscaleNode

    rotated = _key(2)
    unknown = _key(3)
    result = compare_inventory(
        authorized,
        [
            TailscaleNode("n1", "home", rotated, "100.64.0.1", "fd7a:115c:a1e0::1"),
            TailscaleNode("n9", "guest", unknown, "100.64.0.9", ""),
        ],
        source_ok=True,
    )
    kinds = {item["kind"] for item in result["changes"]}
    assert kinds == {"key_rotation", "unknown_device"}
    assert all(item["kind"] != "unknown_device" or item["after"]["public_key"] == normalize_public_key(unknown) for item in result["changes"])
    assert unknown not in {device.public_key for device in authorized}


def test_identity_port_and_relay_are_separate():
    ports = port_indicator(True, True)
    security = evaluate_security(admission_active=True, listen_addresses=["127.0.0.1:8081"], fail_open=False, whitelist_valid=True, reject_test=None)
    assert ports["status"] == "reachable"
    assert security["identity_status"] != "normal"
    assert interpret_netcheck('{"UDP": true, "IPv4": true}', "203.0.113.69", None)["status"] != "normal"
    assert interpret_admission(200, '{"Allow": true}', expect="reject")["status"] == "fail"
    plan = build_deploy_plan("/etc/derper-admission/allowed-keys.json", 7, True, "derper.service")
    assert "systemctl stop" not in json.dumps(plan)
    assert "fail-open=true" not in json.dumps(plan).lower()


def test_shipped_remote_program_defines_without_local_typing_import():
    import subprocess
    import sys

    completed = subprocess.run(
        [sys.executable, "-c", remote_program_source()],
        input=json.dumps({"action": "restart", "unit": "derper-admission.service"}),
        capture_output=True,
        text=True,
        check=False,
    )
    assert "NameError" not in completed.stderr
    result = json.loads(completed.stdout)
    assert result["ok"] is False
    assert "拒绝重启" in result["error"]


def test_remote_replace_refuses_blank_or_stale_baseline_and_does_not_restart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    path = tmp_path / "allowed-keys.json"
    original = _document()
    path.write_text(original, encoding="utf-8")
    digest = hashlib.sha256(original.encode()).hexdigest()

    def fail_run(*_args, **_kwargs):
        raise AssertionError("replace must not run commands")

    monkeypatch.setattr("subprocess.run", fail_run)
    blank = execute_remote_program({"action": "replace", "path": str(path), "baseline_sha256": digest, "content": "  ", "_test_root": str(tmp_path)})
    stale = execute_remote_program({"action": "replace", "path": str(path), "baseline_sha256": "0" * 64, "content": original, "_test_root": str(tmp_path)})
    assert blank["ok"] is False
    assert stale["ok"] is False
    assert path.read_text(encoding="utf-8") == original
    updated = render_whitelist("object-keys:keys", parse_whitelist(original).devices[:6], {"comment": "baseline"})
    replaced = execute_remote_program({"action": "replace", "path": str(path), "baseline_sha256": digest, "content": updated, "_test_root": str(tmp_path)})
    assert replaced["ok"] is True
    assert path.read_text(encoding="utf-8") == updated
    assert list((tmp_path / "backups").glob("allowed-keys.json.*.json"))
    rejected = execute_remote_program({"action": "restart", "unit": "derper-admission.service"})
    assert rejected["ok"] is False


def test_rainyun_spec_uses_known_ports_without_sing_box():
    server = _server()
    spec = build_takeover_spec(server, {})
    assert spec["derp_port"] == 54443
    assert spec["stun_port"] == 34780
    assert spec["expected_device_count"] == 7
    other = Server(name="其他", host="203.0.113.10", port=22, auth_type="ssh-key")
    with pytest.raises(HTTPException, match="端口"):
        build_takeover_spec(other, {})


@pytest.mark.asyncio
async def test_takeover_reads_baseline_and_never_writes_it():
    engine, sessions = await _session_factory()
    remote = FakeRemote(_document())
    try:
        async with sessions() as session:
            server = _server()
            session.add(server)
            await session.flush()
            relay = await takeover_relay(session, server, {}, remote, operator="管理员", port_probe=_ports)
            body = await serialize_relay(session, relay)
            assert body["device_count"] == 7
            assert body["baseline_device_count"] == 7
            assert body["ports"]["status"] == "reachable"
            assert body["identity"]["status"] != "normal"
            assert body["relay"]["status"] == "untested"
            assert body["compare_status"] == "未接入"
            assert body["open_alert_count"] == 0
            assert body["acl_policy"]["derp_allows_access"] is False
            assert "replace" not in remote.calls
            assert remote.text == _document()
            assert "sing-box" not in json.dumps(body).lower()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_empty_or_private_whitelist_does_not_create_or_erase_authorization():
    engine, sessions = await _session_factory()
    try:
        async with sessions() as session:
            server = _server()
            session.add(server)
            await session.flush()
            remote = FakeRemote("")
            with pytest.raises(HTTPException, match="未写入"):
                await takeover_relay(session, server, {}, remote, operator="管理员", port_probe=_ports)
            assert await session.scalar(select(DerpRelay.id)) is None
            remote = FakeRemote(json.dumps({"keys": [_key(1)], "private_key": "supersecretvalue"}))
            with pytest.raises(HTTPException) as caught:
                await takeover_relay(session, server, {}, remote, operator="管理员", port_probe=_ports)
            assert "supersecretvalue" not in caught.value.detail
            remote = FakeRemote(_document())
            relay = await takeover_relay(session, server, {}, remote, operator="管理员", port_probe=_ports)
            remote.text = ""
            await refresh_relay(session, relay, remote, operator="管理员", port_probe=_ports, audit_success=False)
            rows = list((await session.scalars(select(DerpDevice).where(DerpDevice.relay_id == relay.id))).all())
            assert sum(row.authorization == "authorized" for row in rows) == 7
            assert relay.compare_status == "未接入"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_deploy_failure_keeps_whitelist_and_does_not_restart_or_open_access():
    engine, sessions = await _session_factory()
    remote = FakeRemote(_document())
    try:
        async with sessions() as session:
            server = _server()
            session.add(server)
            await session.flush()
            relay = await takeover_relay(session, server, {}, remote, operator="管理员", port_probe=_ports)
            original = remote.text
            remote.fail = True
            with pytest.raises(DerpOperationError, match="未关闭准入"):
                await add_device(session, relay, remote, {"name": "新设备", "public_key": _key(9), "ipv4": "100.64.0.9", "ipv6": ""}, operator="管理员", confirm=True)
            assert remote.text == original
            assert not any(call == ("restart", "derper.service") or (isinstance(call, tuple) and call[0] == "restart") for call in remote.calls)
            task = (await session.scalars(select(OpsTask).order_by(OpsTask.id.desc()))).first()
            assert task is not None and task.status == "failed"
            alert = (await session.scalars(select(DerpAlert).where(DerpAlert.kind == "deploy_failed"))).first()
            assert alert is not None
            assert "自动放行" not in json.dumps(task.result)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_revoke_can_restart_derper_only_after_confirmation():
    engine, sessions = await _session_factory()
    remote = FakeRemote(_document())
    try:
        async with sessions() as session:
            server = _server()
            session.add(server)
            await session.flush()
            relay = await takeover_relay(session, server, {}, remote, operator="管理员", port_probe=_ports)
            device = (await session.scalars(select(DerpDevice).where(DerpDevice.relay_id == relay.id))).first()
            assert device is not None
            preview = await revoke_device(session, relay, remote, device.id, operator="管理员", confirm=False, disconnect_now=True)
            assert preview["needs_confirmation"] is True
            assert "短暂重启" in preview["warning"]
            assert "replace" not in remote.calls
            await revoke_device(session, relay, remote, device.id, operator="管理员", confirm=True, disconnect_now=True)
            assert ("restart", "derper.service") in remote.calls
            assert device.public_key not in remote.text
            await session.refresh(device)
            assert device.authorization == "revoked"
            body = await serialize_relay(session, relay)
            assert body["device_count"] == 6
            assert body["acl_policy"]["statements"][2] == "VPS 不能主动访问家用设备"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_key_changes_wait_for_admin_and_failed_source_does_not_clear_them():
    engine, sessions = await _session_factory()
    remote = FakeRemote(_document())
    try:
        async with sessions() as session:
            server = _server()
            session.add(server)
            await session.flush()
            relay = await takeover_relay(session, server, {}, remote, operator="管理员", port_probe=_ports)
            device = list((await session.scalars(select(DerpDevice).where(DerpDevice.relay_id == relay.id).order_by(DerpDevice.id))).all())[0]
            device.name = "phone"
            device.tailscale_node_id = "phone-id"
            session.add(device)
            await session.flush()
            peers = {device.tailscale_node_id: {"HostName": "phone", "ID": "phone-id", "PublicKey": _key(21), "TailscaleIPs": ["100.64.0.21"]}}
            for index, row in enumerate((await session.scalars(select(DerpDevice).where(DerpDevice.relay_id == relay.id))).all(), start=1):
                if row.id == device.id:
                    continue
                peers[f"node-{index}"] = {"HostName": row.name, "ID": f"node-{index}", "PublicKey": row.public_key, "TailscaleIPs": []}
            peers["guest"] = {"HostName": "guest", "ID": "guest", "PublicKey": _key(22), "TailscaleIPs": ["100.64.0.22"]}
            remote.status_text = json.dumps({"Self": peers.pop("guest"), "Peer": peers})
            # Self was guest, Peer contains phone with rotated key and the other authorized keys.
            relay.tailscale_source = {"kind": "ssh_status", "server_id": server.id}
            await refresh_relay(session, relay, remote, operator="管理员", source_remote=remote, port_probe=_ports, audit_success=False)
            changes = await derp_service._changes(session, relay.id)
            pending = [row for row in changes if row.status == "pending"]
            kinds = {row.kind for row in pending}
            assert "key_rotation" in kinds
            assert "unknown_device" in kinds
            authorized = {row.public_key for row in (await session.scalars(select(DerpDevice).where(DerpDevice.authorization == "authorized"))).all()}
            assert normalize_public_key(_key(21)) not in authorized
            assert normalize_public_key(_key(22)) not in authorized
            assert device.public_key in authorized

            class Broken:
                def tailscale_status(self) -> str:
                    raise HTTPException(status_code=409, detail="无法获取 Tailscale 设备数据")

            await refresh_relay(session, relay, remote, operator="管理员", source_remote=Broken(), port_probe=_ports, audit_success=False)
            assert relay.compare_status == UNVERIFIABLE
            assert relay.compare_detail != "已核对，公钥没有变化"
            still = [row for row in await derp_service._changes(session, relay.id) if row.status == "pending"]
            assert still
            await derp_service.dismiss_change(session, relay, still[0].id, operator="管理员")
            assert relay.compare_status == UNVERIFIABLE
            assert "无法核对" in relay.compare_detail
            assert relay.compare_detail != "已核对，公钥没有变化"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_reject_and_relay_tests_do_not_promote_port_reachability():
    engine, sessions = await _session_factory()
    remote = FakeRemote(_document())
    try:
        async with sessions() as session:
            server = _server()
            session.add(server)
            await session.flush()
            relay = await takeover_relay(session, server, {}, remote, operator="管理员", port_probe=_ports)
            remote.admit_results = {}
            # default admit response allows the random key through Allow true only when overridden
            remote.admit_results["*"] = {"status_code": 200, "body": '{"Allow": true}', "error": ""}

            def admit(url: str, public_key: str) -> dict:
                remote.calls.append(("admit", url, public_key))
                if public_key == _key(1):
                    return {"status_code": 200, "body": '{"Allow": true}', "error": ""}
                return {"status_code": 200, "body": '{"Allow": true}', "error": ""}

            remote.admit = admit
            failed = await run_reject_test(session, relay, remote, operator="管理员")
            assert failed["status"] == "fail"
            body = await serialize_relay(session, relay)
            assert body["identity"]["status"] == "failed"
            assert body["ports"]["status"] == "reachable"
            assert body["relay"]["status"] == "untested"

            def reject(url: str, public_key: str) -> dict:
                remote.calls.append(("admit", url, public_key))
                return {"status_code": 403, "body": '{"Allow": false}', "error": ""}

            remote.admit = reject
            passed = await run_reject_test(session, relay, remote, operator="管理员")
            assert passed["status"] == "pass"
            body = await serialize_relay(session, relay)
            assert body["identity"]["status"] == "normal"
            assert body["relay"]["status"] == "untested"
            relay.derp_region_id = 900
            relay.tailscale_source = {"kind": "ssh_status", "server_id": server.id}
            remote.netcheck_text = json.dumps({"UDP": True, "RegionLatency": {"900": 0.03}})

            def allow_known(url: str, public_key: str) -> dict:
                remote.calls.append(("admit", url, public_key))
                return {"status_code": 200, "body": '{"Allow": true}', "error": ""}

            remote.admit = allow_known
            tested = await run_relay_test(session, relay, remote, remote, operator="管理员")
            assert tested["admission"]["status"] == "pass"
            assert tested["relay"]["status"] == "normal"
            remote.netcheck_text = json.dumps({"UDP": True, "IPv4": True})
            unknown = await run_relay_test(session, relay, remote, remote, operator="管理员")
            assert unknown["relay"]["status"] != "normal"
    finally:
        await engine.dispose()

def test_single_dash_derper_flags_do_not_treat_relay_port_as_admission():
    command = (
        "-a :34641 -stun-port 3478 -verify-clients=false "
        "-verify-client-url=http://127.0.0.1:9088/verify -verify-client-url-fail-open=false"
    )
    parsed = parse_service_config(command)
    assert parsed["verify_client_url"] == "http://127.0.0.1:9088/verify"
    assert parsed["fail_open"] is False
    assert parsed["verify_clients"] is False
    assert parse_service_config("-verify-client-url-fail-open=false")["verify_client_url"] is None
    double = parse_service_config("--verify-client-url=http://127.0.0.1:8081/verify --verify-client-url-fail-open=false")
    assert double["verify_client_url"] == "http://127.0.0.1:8081/verify"
    assert double["fail_open"] is False
    spaced = parse_service_config("--verify-client-url http://127.0.0.1:8081/verify --verify-clients=false")
    assert spaced["verify_client_url"] == "http://127.0.0.1:8081/verify"
    assert spaced["verify_clients"] is False

    ss_text = """LISTEN 0 128 127.0.0.1:9088 0.0.0.0:* users:(("python3",pid=9,fd=3))
LISTEN 0 4096 *:34641 *:* users:(("derper",pid=8,fd=7))
"""
    found = observed_listen_addresses(command, parsed["verify_client_url"], ss_text)
    assert found == ["127.0.0.1:9088"]
    security = evaluate_security(
        admission_active=True,
        listen_addresses=found,
        fail_open=False,
        whitelist_valid=True,
        reject_test=None,
    )
    assert security["identity_status"] == "unverified"
    assert "已配置失败拒绝" in security["detail"]
    assert "随机公钥" in security["detail"]


def test_tailscale_stun_request_has_software_and_fingerprint():
    txid = bytes([0x11]) * 12
    packet, returned = tailscale_stun_request(txid)
    assert returned == txid
    assert packet.hex() == "000100142112a442111111111111111111111111802200087461696c6e6f64658028000413d35478"
    assert stun_success_response(b"\x01\x01" + b"\x00\x00" + bytes.fromhex("2112A442") + txid, txid)
    assert not stun_success_response(b"\x00\x01" + b"\x00\x00" + bytes.fromhex("2112A442") + txid, txid)
    assert not stun_success_response(b"\x01\x01" + b"\x00\x00" + bytes.fromhex("2112A442") + txid, b"\x22" * 12)


def test_probe_stun_accepts_only_a_matching_success_response():
    import socket
    import struct
    import threading

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    seen: dict[str, bytes] = {}

    def serve(reply_type: bytes) -> None:
        sock.settimeout(2)
        data, addr = sock.recvfrom(2048)
        seen["data"] = data
        txid = data[8:20]
        sock.sendto(reply_type + struct.pack("!H", 0) + bytes.fromhex("2112A442") + txid, addr)

    thread = threading.Thread(target=serve, args=(b"\x01\x01",))
    thread.start()
    try:
        assert _probe_stun("127.0.0.1", port) is True
    finally:
        thread.join(timeout=3)
        sock.close()
    assert b"tailnode" in seen["data"]
    assert seen["data"][:2] == b"\x00\x01"


@pytest.mark.asyncio
async def test_refresh_reads_real_derper_flags_without_calling_identity_normal():
    engine, sessions = await _session_factory()
    remote = FakeRemote(_document())
    remote.derper_exec = (
        "-a :34641 -stun-port 3478 -verify-clients=false "
        "-verify-client-url=http://127.0.0.1:9088/verify -verify-client-url-fail-open=false"
    )
    remote.admission_exec = ""
    remote.listen_text = """LISTEN 0 128 127.0.0.1:9088 0.0.0.0:* users:(("python3",pid=9,fd=3))
LISTEN 0 4096 *:34641 *:* users:(("derper",pid=8,fd=7))
"""
    try:
        async with sessions() as session:
            server = _server()
            session.add(server)
            await session.flush()
            relay = await takeover_relay(session, server, {}, remote, operator="管理员", port_probe=_ports)
            assert relay.verify_client_url == "http://127.0.0.1:9088/verify"
            assert relay.fail_open is False
            assert relay.probe["listen"] == ["127.0.0.1:9088"]
            body = await serialize_relay(session, relay)
            assert body["identity"]["status"] == "unverified"
            assert "已配置失败拒绝" in body["identity"]["detail"]
            assert body["compare_status"] == "未接入"
            assert body["device_count"] == 7
            assert "replace" not in remote.calls
    finally:
        await engine.dispose()



def test_known_key_is_not_reported_as_an_unknown_device():
    from app.services.derp_keys import TailscaleNode

    revoked = _key(2)
    stranger = _key(3)
    result = compare_inventory(
        [WhitelistDevice(name="home", public_key=_key(1), fingerprint=fingerprint_public_key(_key(1)))],
        [
            TailscaleNode("n1", "home", _key(1)),
            TailscaleNode("n2", "revoked-device", revoked),
            TailscaleNode("n3", "guest", stranger),
        ],
        source_ok=True,
        known_public_keys={_key(1), revoked},
    )
    assert [item["kind"] for item in result["changes"]] == ["unknown_device"]
    assert result["changes"][0]["after"]["public_key"] == normalize_public_key(stranger)


def test_local_tailscale_only_runs_fixed_commands(monkeypatch):
    calls = []

    def runner(args, *, timeout, allow_partial):
        calls.append((args, timeout, allow_partial))
        return "{}"

    client = LocalTailscale(runner=runner)
    assert client.tailscale_status() == "{}"
    assert client.tailscale_netcheck() == "{}"
    assert calls == [
        (["tailscale", "status", "--json"], 30, False),
        (["tailscale", "netcheck", "--format=json"], 45, True),
    ]
    monkeypatch.setattr("app.services.derp_remote.shutil.which", lambda _name: None)
    with pytest.raises(HTTPException, match="本机没有 Tailscale"):
        run_local_tailscale(["tailscale", "status", "--json"], timeout=1)
    with pytest.raises(HTTPException, match="不支持的本机 Tailscale 操作"):
        run_local_tailscale(["tailscale", "debug"], timeout=1)


@pytest.mark.asyncio
async def test_reauthorize_restores_only_the_revoked_device_without_restart():
    engine, sessions = await _session_factory()
    remote = FakeRemote(_document())
    try:
        async with sessions() as session:
            server = _server()
            session.add(server)
            await session.flush()
            relay = await takeover_relay(session, server, {}, remote, operator="管理员", port_probe=_ports)
            device = (await session.scalars(select(DerpDevice).where(DerpDevice.relay_id == relay.id))).first()
            assert device is not None
            await revoke_device(session, relay, remote, device.id, operator="管理员", confirm=True, disconnect_now=False)
            await session.refresh(device)
            assert device.authorization == "revoked"
            assert device.public_key not in remote.text
            replaces = remote.calls.count("replace")
            preview = await reauthorize_device(session, relay, remote, device.id, operator="管理员", confirm=False)
            assert preview["needs_confirmation"] is True
            assert remote.calls.count("replace") == replaces
            assert not any(isinstance(call, tuple) and call[0] == "restart" for call in remote.calls)
            await reauthorize_device(session, relay, remote, device.id, operator="管理员", confirm=True)
            await session.refresh(device)
            assert device.authorization == "authorized"
            assert device.public_key in remote.text
            assert remote.calls.count("replace") == replaces + 1
            assert not any(isinstance(call, tuple) and call[0] == "restart" for call in remote.calls)
            authorized = [row for row in (await session.scalars(select(DerpDevice).where(DerpDevice.relay_id == relay.id))).all() if row.authorization == "authorized"]
            assert len(authorized) == 7
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_local_source_checks_keys_without_reauthorizing_revoked_device():
    engine, sessions = await _session_factory()
    remote = FakeRemote(_document())
    try:
        async with sessions() as session:
            server = _server()
            session.add(server)
            await session.flush()
            relay = await takeover_relay(session, server, {}, remote, operator="管理员", port_probe=_ports)
            revoked = (await session.scalars(select(DerpDevice).where(DerpDevice.relay_id == relay.id).order_by(DerpDevice.id))).first()
            assert revoked is not None
            await revoke_device(session, relay, remote, revoked.id, operator="管理员", confirm=True, disconnect_now=False)
            original = remote.text
            peers = {}
            rows = list((await session.scalars(select(DerpDevice).where(DerpDevice.relay_id == relay.id))).all())
            for index, row in enumerate(rows):
                peers[f"node-{index}"] = {"HostName": row.name, "ID": f"node-{index}", "PublicKey": row.public_key, "TailscaleIPs": [row.ipv4] if row.ipv4 else []}
            stranger = _key(30)
            peers["stranger"] = {"HostName": "guest", "ID": "stranger", "PublicKey": stranger, "TailscaleIPs": ["100.64.0.30"]}

            class Local:
                def tailscale_status(self) -> str:
                    return json.dumps({"Self": peers.pop("node-0"), "Peer": peers})

            await save_tailscale_source(session, relay, {"kind": "local"}, remote, Local(), operator="管理员", port_probe=_ports)
            await session.refresh(revoked)
            assert relay.tailscale_source["kind"] == "local"
            assert revoked.authorization == "revoked"
            assert remote.text == original
            assert not any(isinstance(call, tuple) and call[0] == "restart" for call in remote.calls)
            pending = [row for row in await derp_service._changes(session, relay.id) if row.status == "pending"]
            assert [row.kind for row in pending] == ["unknown_device"]
            assert pending[0].after_state["public_key"] == normalize_public_key(stranger)
            authorized = {row.public_key for row in rows if row.authorization == "authorized"}
            assert normalize_public_key(stranger) not in authorized
            assert revoked.public_key not in authorized

            class Broken:
                def tailscale_status(self) -> str:
                    raise HTTPException(status_code=409, detail="本机没有 Tailscale")

            await refresh_relay(session, relay, remote, operator="管理员", source_remote=Broken(), port_probe=_ports, audit_success=False)
            assert relay.compare_status == UNVERIFIABLE
            assert relay.compare_detail != "已核对，公钥没有变化"
            await session.refresh(revoked)
            assert revoked.authorization == "revoked"
            still = [row for row in await derp_service._changes(session, relay.id) if row.status == "pending"]
            assert still
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_revoke_does_not_keep_a_baseline_count_warning():
    engine, sessions = await _session_factory()
    remote = FakeRemote(_document())
    try:
        async with sessions() as session:
            server = _server()
            session.add(server)
            await session.flush()
            relay = await takeover_relay(session, server, {}, remote, operator="管理员", port_probe=_ports)
            device = (await session.scalars(select(DerpDevice).where(DerpDevice.relay_id == relay.id))).first()
            assert device is not None
            await revoke_device(session, relay, remote, device.id, operator="管理员", confirm=True, disconnect_now=False)
            session.add(
                DerpAlert(
                    relay_id=relay.id,
                    level="warning",
                    kind="whitelist_anomaly",
                    dedupe_key="whitelist-count",
                    title="设备数量和基线不一致",
                    message="读取到 6 台设备，预期 7 台。没有改写服务器文件。",
                    status="open",
                )
            )
            await session.flush()
            await refresh_relay(session, relay, remote, operator="管理员", port_probe=_ports, audit_success=False)
            alert = await session.scalar(select(DerpAlert).where(DerpAlert.relay_id == relay.id, DerpAlert.dedupe_key == "whitelist-count"))
            assert alert is not None and alert.status == "resolved"
            body = await serialize_relay(session, relay)
            assert body["device_count"] == 6
            assert body["revoked_count"] == 1
            assert body["open_alert_count"] == 0
            await session.refresh(device)
            assert device.authorization == "revoked"
    finally:
        await engine.dispose()


def test_http_error_is_not_treated_as_a_rejection():
    invalid = interpret_admission(400, "invalid node public key", expect="reject")
    assert invalid["passed"] is False
    assert invalid["detail"] == "准入服务没有返回允许或拒绝"
    assert interpret_admission(200, '{"Allow": false}', expect="reject")["passed"] is True
    assert interpret_admission(200, '{"Allow": true}', expect="allow")["passed"] is True


def test_remote_replace_rejects_base64_before_writing_and_restores_failed_admission(tmp_path: Path):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading

    path = tmp_path / "allowed-keys.json"
    original = json.dumps([{"name": "home", "public_key": _hex_key(1)}], ensure_ascii=False)
    path.write_text(original, encoding="utf-8")
    digest = hashlib.sha256(original.encode()).hexdigest()
    base64_content = json.dumps([{"name": "home", "public_key": _key(1)}], ensure_ascii=False)
    rejected = execute_remote_program(
        {
            "action": "replace",
            "path": str(path),
            "baseline_sha256": digest,
            "content": base64_content,
            "verify_url": "http://127.0.0.1:9/verify",
            "_test_root": str(tmp_path),
        }
    )
    assert rejected["ok"] is False
    assert "十六进制" in rejected["error"]
    assert path.read_text(encoding="utf-8") == original

    class Handler(BaseHTTPRequestHandler):
        mode = "match"

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            request = json.loads(self.rfile.read(length))
            key = request.get("NodePublic")
            devices = json.loads(path.read_text(encoding="utf-8"))
            allowed = Handler.mode == "match" and key in {item["public_key"] for item in devices}
            body = json.dumps({"Allow": allowed}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    verify_url = f"http://127.0.0.1:{server.server_address[1]}/verify"
    try:
        Handler.mode = "deny"
        updated = json.dumps([{"name": "home", "public_key": _hex_key(1)}, {"name": "guest", "public_key": _hex_key(2)}], ensure_ascii=False)
        failed = execute_remote_program(
            {"action": "replace", "path": str(path), "baseline_sha256": digest, "content": updated, "verify_url": verify_url, "_test_root": str(tmp_path)}
        )
        assert failed["ok"] is False
        assert "已恢复" in failed["error"]
        assert path.read_text(encoding="utf-8") == original
        Handler.mode = "match"
        accepted = execute_remote_program(
            {"action": "replace", "path": str(path), "baseline_sha256": digest, "content": updated, "verify_url": verify_url, "_test_root": str(tmp_path)}
        )
        assert accepted["ok"] is True
        assert accepted["result"]["admission"] == {"allow": True, "reject": True}
        assert path.read_text(encoding="utf-8") == updated
        assert _key(1) not in updated
    finally:
        server.shutdown()
        thread.join(timeout=3)
        server.server_close()


def test_remote_replace_keeps_whitelist_mode_when_admission_cannot_read_owner_only_file(tmp_path: Path):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import os
    import threading

    path = tmp_path / "allowed-keys.json"
    original = json.dumps([{"name": "home", "public_key": _hex_key(1)}], ensure_ascii=False)
    path.write_text(original, encoding="utf-8")
    path.chmod(0o644)
    digest = hashlib.sha256(original.encode()).hexdigest()

    class Handler(BaseHTTPRequestHandler):
        force_unavailable = False

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            request = json.loads(self.rfile.read(length))
            if Handler.force_unavailable or path.stat().st_mode & 0o004 == 0:
                self.send_error(503, "allowlist unavailable")
                return
            devices = json.loads(path.read_text(encoding="utf-8"))
            allowed = request.get("NodePublic") in {item["public_key"] for item in devices}
            body = json.dumps({"Allow": allowed}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    verify_url = f"http://127.0.0.1:{server.server_address[1]}/verify"
    previous_umask = os.umask(0o077)
    updated = json.dumps(
        [{"name": "home", "public_key": _hex_key(1)}, {"name": "guest", "public_key": _hex_key(2)}],
        ensure_ascii=False,
    )
    try:
        Handler.force_unavailable = True
        rejected = execute_remote_program(
            {
                "action": "replace",
                "path": str(path),
                "baseline_sha256": digest,
                "content": updated,
                "verify_url": verify_url,
                "_test_root": str(tmp_path),
            }
        )
        assert rejected["ok"] is False
        assert "已恢复" in rejected["error"]
        assert path.read_text(encoding="utf-8") == original
        assert path.stat().st_mode & 0o777 == 0o644
        Handler.force_unavailable = False
        accepted = execute_remote_program(
            {
                "action": "replace",
                "path": str(path),
                "baseline_sha256": digest,
                "content": updated,
                "verify_url": verify_url,
                "_test_root": str(tmp_path),
            }
        )
        assert accepted["ok"] is True, accepted
        assert path.read_text(encoding="utf-8") == updated
        assert path.stat().st_mode & 0o777 == 0o644
        assert (tmp_path / "backups").exists()
        backup = next((tmp_path / "backups").iterdir())
        assert backup.stat().st_mode & 0o777 == 0o600
    finally:
        os.umask(previous_umask)
        server.shutdown()
        thread.join(timeout=3)
        server.server_close()


@pytest.mark.asyncio
async def test_base64_rows_refresh_does_not_rewrite_file_or_reauthorize():
    devices = [{"name": f"device-{index}", "public_key": _hex_key(index)} for index in range(1, 7)]
    remote = FakeRemote(json.dumps(devices, ensure_ascii=False))
    engine, sessions = await _session_factory()
    try:
        async with sessions() as session:
            server = _server()
            session.add(server)
            await session.flush()
            relay = await takeover_relay(session, server, {}, remote, operator="管理员", port_probe=_ports)
            rows = list((await session.scalars(select(DerpDevice).where(DerpDevice.relay_id == relay.id).order_by(DerpDevice.id))).all())
            assert len(rows) == 6
            for index, row in enumerate(rows, start=1):
                row.public_key = _key(index)
                session.add(row)
            session.add(
                DerpDevice(
                    relay_id=relay.id,
                    name="hk91-backup",
                    public_key=_key(7),
                    fingerprint=fingerprint_public_key(_key(7)),
                    authorization="revoked",
                    origin="revoked",
                )
            )
            await session.flush()
            original = remote.text
            await refresh_relay(session, relay, remote, operator="管理员", port_probe=_ports, audit_success=False)
            assert remote.text == original
            assert "replace" not in remote.calls
            assert not any(isinstance(call, tuple) and call[0] == "restart" for call in remote.calls)
            stored = list((await session.scalars(select(DerpDevice).where(DerpDevice.relay_id == relay.id).order_by(DerpDevice.id))).all())
            assert len(stored) == 7
            revoked = [row for row in stored if row.name == "hk91-backup"]
            assert len(revoked) == 1
            assert revoked[0].authorization == "revoked"
            assert revoked[0].public_key == _hex_key(7)
            authorized = [row for row in stored if row.authorization == "authorized"]
            assert {row.public_key for row in authorized} == {_hex_key(index) for index in range(1, 7)}
            assert _key(1) not in {row.public_key for row in stored}
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_deploy_rolls_back_when_admission_does_not_accept_the_whitelist():
    engine, sessions = await _session_factory()
    remote = FakeRemote(_document())
    try:
        async with sessions() as session:
            server = _server()
            session.add(server)
            await session.flush()
            relay = await takeover_relay(session, server, {}, remote, operator="管理员", port_probe=_ports)
            original = remote.text

            def deny(url: str, public_key: str) -> dict:
                remote.calls.append(("admit", url, public_key))
                return {"status_code": 400, "body": "invalid", "error": ""}

            remote.admit = deny
            with pytest.raises(DerpOperationError, match="已恢复"):
                await add_device(
                    session,
                    relay,
                    remote,
                    {"name": "新设备", "public_key": _key(9), "ipv4": "100.64.0.9", "ipv6": ""},
                    operator="管理员",
                    confirm=True,
                )
            assert remote.text == original
            assert _key(9) not in remote.text
            assert not any(isinstance(call, tuple) and call[0] == "restart" for call in remote.calls)
            task = (await session.scalars(select(OpsTask).order_by(OpsTask.id.desc()))).first()
            assert task is not None and task.status == "failed"
    finally:
        await engine.dispose()
