from __future__ import annotations

import io
import warnings

import paramiko
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import openclash_gateway
from app.core.config import settings
from app.models import utcnow
from app.services import docker_service, ssh_client, system_terminal_service, vps_service


def _generate_ed25519_openssh_pem() -> str:
    key = ed25519.Ed25519PrivateKey.generate()
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.OpenSSH,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")


def _generate_rsa_pem() -> str:
    key = paramiko.RSAKey.generate(bits=2048)
    buf = io.StringIO()
    key.write_private_key(buf)
    return buf.getvalue()


def test_ssh_client_loads_rsa_and_ed25519_and_verifies_host_key():
    rsa_key = ssh_client.load_private_key(_generate_rsa_pem())
    ed_key = ssh_client.load_private_key(_generate_ed25519_openssh_pem())
    assert rsa_key.get_name() == "ssh-rsa"
    assert ed_key.get_name() == "ssh-ed25519"

    fp = ssh_client.host_key_fingerprint(ed_key)
    assert fp.startswith("SHA256:")
    ssh_client.compare_host_key(ed_key, fp)

    with pytest.raises(HTTPException) as exc_info:
        ssh_client.compare_host_key(ed_key, "SHA256:wrong")
    assert exc_info.value.status_code == 409


def test_ssh_exec_command_output_reads_streams_before_recv_exit_status():
    events: list[str] = []

    class FakeChannel:
        def shutdown_write(self):
            events.append("shutdown_write")

        def recv_exit_status(self):
            events.append("recv_exit_status")
            return 0

    class FakeStdin:
        def __init__(self, channel):
            self.channel = channel
            self.written = ""

        def write(self, data):
            self.written += data
            events.append("stdin_write")

        def flush(self):
            events.append("stdin_flush")

    class FakeStream:
        def __init__(self, name, payload, channel):
            self.name = name
            self.payload = payload
            self.channel = channel

        def read(self):
            events.append(f"{self.name}_read")
            return self.payload

    class FakeClient:
        def exec_command(self, command, timeout=20):
            channel = FakeChannel()
            return (
                FakeStdin(channel),
                FakeStream("stdout", b"hello\n", channel),
                FakeStream("stderr", b"warn\n", channel),
            )

    code, out, err = ssh_client.exec_command_output(FakeClient(), "echo hi", timeout=5, stdin_data="input\n")
    assert code == 0
    assert out == "hello\n"
    assert err == "warn\n"
    assert events.index("stdout_read") < events.index("recv_exit_status")
    assert events.index("stderr_read") < events.index("recv_exit_status")


def test_vps_bootstrap_probe_accepts_ed25519_key(monkeypatch):
    events: list[str] = []

    class FakeChannel:
        def recv_exit_status(self):
            events.append("recv_exit_status")
            return 0

    class FakeStream:
        def __init__(self, name, payload, channel):
            self.name = name
            self.payload = payload
            self.channel = channel

        def read(self):
            events.append(f"{self.name}_read")
            return self.payload

    class FakeClient:
        def get_host_keys(self):
            return type("Keys", (), {"add": lambda *args, **kwargs: None})()

        def set_missing_host_key_policy(self, _policy):
            pass

        def connect(self, **kwargs):
            assert kwargs["pkey"].get_name() == "ssh-ed25519"

        def exec_command(self, _command, timeout=10):
            channel = FakeChannel()
            return None, FakeStream("stdout", b"ok\n", channel), FakeStream("stderr", b"", channel)

        def close(self):
            pass

    monkeypatch.setattr(vps_service.paramiko, "SSHClient", FakeClient)
    result = vps_service._probe_bootstrap_private_key(
        {"host": "127.0.0.1", "port": 22, "ssh_user": "root"},
        _generate_ed25519_openssh_pem(),
        host_key=None,
    )
    assert result["status"] == "available"
    assert events.index("stdout_read") < events.index("recv_exit_status")


def test_terminal_input_guard_strips_ansi_escape_sequences():
    guard = system_terminal_service.TerminalInputGuard()
    # Arrow keys (CSI), modified arrows, SS3, OSC, and split escape sequences must not pollute buffer
    assert guard.feed("up\x1b[A\x1b[1;5C") == []
    assert guard.feed("ti\x1b") == []
    assert guard.feed("[Bme\x1bOP\x1b]0;title\x07") == []
    decisions = guard.feed("\r")
    assert len(decisions) == 1
    assert decisions[0].blocked_command == ""
    assert decisions[0].write_data == "uptime\r"

    # High-risk command interspersed with arrow keys is still caught
    assert guard.feed("rm \x1b[D-rf /tmp/demo") == []
    blocked = guard.feed("\n")
    assert len(blocked) == 1
    assert blocked[0].blocked_command == "rm -rf /tmp/demo"
    assert blocked[0].write_data == ""


def test_openclash_gateway_lifespan_closes_sessions():
    closed = []

    class FakeAsyncClient:
        async def aclose(self):
            closed.append(True)

    openclash_gateway.sessions.clear()
    openclash_gateway.sessions["test-session"] = openclash_gateway.GatewaySession(
        user_id=1,
        expires_at=9999999999,
        parent_origin="http://127.0.0.1:8080",
        client=FakeAsyncClient(),
    )
    with TestClient(openclash_gateway.app) as client:
        resp = client.get("/bootstrap")
        assert resp.status_code == 200
    assert closed == [True]
    assert openclash_gateway.sessions == {}


def test_compose_known_roots_respects_config_override(monkeypatch):
    monkeypatch.setattr(settings, "compose_scan_roots", " /srv/a , /opt/b , ")
    assert docker_service._compose_known_roots() == ("/srv/a", "/opt/b")
    monkeypatch.setattr(settings, "compose_scan_roots", "")
    assert docker_service._compose_known_roots() == docker_service._COMPOSE_KNOWN_ROOTS


def test_utcnow_is_naive_and_deprecation_free():
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", DeprecationWarning)
        now = utcnow()
    assert now.tzinfo is None
    assert not [w for w in caught if issubclass(w.category, DeprecationWarning)]


def test_drain_paramiko_channel_fails_fast_on_abrupt_close():
    class AbruptClosedChannel:
        closed = True

        def recv_ready(self):
            return False

        def recv_stderr_ready(self):
            return False

        def exit_status_ready(self):
            return False

    with pytest.raises(paramiko.SSHException, match="意外关闭"):
        ssh_client._drain_paramiko_channel(AbruptClosedChannel(), timeout=30)
