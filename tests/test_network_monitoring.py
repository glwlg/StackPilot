import io
import socket
import subprocess
import threading
from types import SimpleNamespace

import paramiko
import pytest
from fastapi import HTTPException

from app.api import monitoring as monitoring_api
from app.models import ServerCredential
from app.services import network_monitor_service as network
from app.services.runner_service import RunnerResult, SshRunner, _host_key_fingerprint


def _socket_file(path, states):
    rows = ["sl local_address rem_address st"]
    rows.extend(f"{index}: 12345678:0001 87654321:0002 {state}" for index, state in enumerate(states))
    path.write_text("\n".join(rows) + "\n")


@pytest.fixture
def net_dir(tmp_path):
    path = tmp_path / "1" / "net"
    path.mkdir(parents=True)
    _socket_file(path / "tcp", ["01", "01", "0A", "06", "08", "03"])
    _socket_file(path / "tcp6", ["01", "0A"])
    _socket_file(path / "udp", ["07", "01"])
    _socket_file(path / "udp6", ["07"])
    (path / "dev").write_text(
        "Inter-| Receive | Transmit\n"
        " face |bytes packets errs drop fifo frame compressed multicast|bytes packets errs drop fifo colls carrier compressed\n"
        " eth0: 12345 1 0 3 0 0 0 0 67890 2 0 4 0 0 0 0\n"
        "   lo: 10 1 0 0 0 0 0 0 20 1 0 0 0 0 0 0\n"
    )
    return path


def test_local_collects_host_network_namespace_and_counts_states(monkeypatch, net_dir):
    monkeypatch.setattr(network.settings, "host_proc_dir", str(net_dir.parent.parent))

    result = network.local_network_snapshot()

    assert result["tcp"]["ipv4"] == {
        "established": 2,
        "listening": 1,
        "time_wait": 1,
        "close_wait": 1,
        "other": 1,
    }
    assert result["tcp"]["ipv6"]["established"] == 1
    assert result["udp"] == {"ipv4": {"sockets": 2}, "ipv6": {"sockets": 1}}
    assert result["interfaces"][0] == {
        "name": "eth0",
        "bytes_recv": 12345,
        "bytes_sent": 67890,
        "drops_recv": 3,
        "drops_sent": 4,
    }


def test_remote_collector_matches_local_results_without_sending_socket_addresses(monkeypatch, net_dir):
    monkeypatch.setattr(network.settings, "host_proc_dir", str(net_dir.parent.parent))
    command = network.NETWORK_PROBE_COMMAND.replace("/proc/net", str(net_dir))

    completed = subprocess.run(["sh", "-c", command], text=True, capture_output=True, check=True)
    remote = network.remote_network_snapshot(completed.stdout)
    local = network.local_network_snapshot()

    assert "12345678" not in completed.stdout
    assert "87654321" not in completed.stdout
    assert remote["tcp"] == local["tcp"]
    assert remote["udp"] == local["udp"]
    assert remote["interfaces"] == local["interfaces"]


def test_unavailable_protocol_and_interfaces_are_not_reported_as_zero(monkeypatch, net_dir):
    monkeypatch.setattr(network.settings, "host_proc_dir", str(net_dir.parent.parent))
    (net_dir / "tcp6").unlink()
    (net_dir / "udp").unlink()
    (net_dir / "dev").unlink()

    local = network.local_network_snapshot()
    command = network.NETWORK_PROBE_COMMAND.replace("/proc/net", str(net_dir))
    completed = subprocess.run(["sh", "-c", command], text=True, capture_output=True, check=True)
    remote = network.remote_network_snapshot(completed.stdout)

    assert local["tcp"]["ipv4"]["established"] == 2
    assert local["tcp"]["ipv6"] is None
    assert local["udp"]["ipv4"] is None
    assert local["interfaces"] is None
    assert remote["tcp"] == local["tcp"]
    assert remote["udp"] == local["udp"]
    assert remote["interfaces"] is None


def test_network_probe_over_a_real_pinned_ssh_connection():
    host_key = paramiko.RSAKey.generate(2048)
    client_key = paramiko.RSAKey.generate(2048)
    command_ready = threading.Event()
    errors = []

    class TestServer(paramiko.ServerInterface):
        command = ""

        def check_auth_publickey(self, username, key):
            return paramiko.AUTH_SUCCESSFUL if username == "qa" and key == client_key else paramiko.AUTH_FAILED

        def check_channel_request(self, kind, _channel_id):
            return paramiko.OPEN_SUCCEEDED if kind == "session" else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

        def check_channel_exec_request(self, _channel, command):
            self.command = command.decode()
            command_ready.set()
            return True

    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    listener.settimeout(10)

    def serve():
        transport = None
        try:
            connection, _ = listener.accept()
            transport = paramiko.Transport(connection)
            transport.add_server_key(host_key)
            server = TestServer()
            transport.start_server(server=server)
            channel = transport.accept(timeout=10)
            assert channel is not None and command_ready.wait(10)
            completed = subprocess.run(server.command, shell=True, capture_output=True, timeout=10)
            channel.sendall(completed.stdout)
            channel.sendall_stderr(completed.stderr)
            channel.send_exit_status(completed.returncode)
            channel.close()
        except Exception as exc:
            errors.append(exc)
        finally:
            if transport is not None:
                transport.close()
            listener.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    private_key = io.StringIO()
    client_key.write_private_key(private_key)
    server = SimpleNamespace(host="127.0.0.1", port=listener.getsockname()[1], ssh_user="qa")
    credential = ServerCredential(
        server_id=1,
        username="qa",
        encrypted_private_key="",
        host_key_status="trusted",
        host_key_fingerprint=_host_key_fingerprint(host_key),
    )
    result = SshRunner(server, credential=credential, private_key=private_key.getvalue()).low_risk_command(
        network.NETWORK_PROBE_COMMAND, timeout=12, allow_composite=True
    )
    thread.join(timeout=10)

    assert not thread.is_alive()
    assert not errors
    assert result.status == "success", result.stderr
    snapshot = network.remote_network_snapshot(result.stdout)
    assert snapshot["tcp"]["ipv4"] is not None
    assert any(item["name"] == "lo" for item in snapshot["interfaces"])


@pytest.mark.parametrize(
    "stdout",
    [
        "tcp\tok\t1\t0\t0\t0\t0\n",
        "tcp\tok\t-1\t0\t0\t0\t0\ntcp6\tunavailable\nudp\tunavailable\nudp6\tunavailable\ninterfaces\tunavailable\n",
        "tcp\tunavailable\ntcp\tunavailable\ntcp6\tunavailable\nudp\tunavailable\nudp6\tunavailable\ninterfaces\tunavailable\n",
    ],
)
def test_remote_rejects_incomplete_or_invalid_probe_output(stdout):
    with pytest.raises(ValueError):
        network.remote_network_snapshot(stdout)


@pytest.mark.asyncio
async def test_network_endpoint_uses_selected_remote_target(monkeypatch):
    server = SimpleNamespace(id=4, auth_type="ssh-key")
    calls = []

    async def resolve(_session, scope, *, allow_multi):
        assert scope == "server:4"
        assert not allow_multi
        return SimpleNamespace(servers=[server])

    async def capabilities(_session, ids):
        assert ids == [4]
        return {4: {"metrics": SimpleNamespace(status="available")}}

    class Runner:
        def low_risk_command(self, command, *, timeout, allow_composite):
            calls.append((command, timeout, allow_composite))
            return RunnerResult(
                status="success",
                stdout=(
                    "tcp\tok\t4\t2\t1\t0\t0\n"
                    "tcp6\tok\t1\t0\t0\t0\t0\n"
                    "udp\tok\t3\n"
                    "udp6\tok\t1\n"
                    "interfaces\tok\n"
                    "interface\teth0\t100\t200\t0\t0\n"
                ),
            )

    class RunnerService:
        async def runner_for(self, _session, selected):
            assert selected is server
            return Runner()

    def no_local_collection():
        raise AssertionError("remote monitoring must not read local network data")

    monkeypatch.setattr(monitoring_api, "resolve_target_scope", resolve)
    monkeypatch.setattr(monitoring_api, "capabilities_for_servers", capabilities)
    monkeypatch.setattr(monitoring_api, "RunnerService", RunnerService)
    monkeypatch.setattr(monitoring_api, "local_network_snapshot", no_local_collection)

    result = await monitoring_api.network_monitoring(target_scope="server:4", session=object())

    assert result["tcp"]["ipv4"]["established"] == 4
    assert result["tcp"]["ipv6"]["established"] == 1
    assert result["interfaces"][0]["name"] == "eth0"
    assert calls == [(network.NETWORK_PROBE_COMMAND, 12, True)]


@pytest.mark.asyncio
async def test_network_endpoint_rejects_missing_metrics_capability(monkeypatch):
    async def resolve(_session, _scope, *, allow_multi):
        return SimpleNamespace(servers=[SimpleNamespace(id=4)])

    async def capabilities(_session, _ids):
        return {4: {}}

    monkeypatch.setattr(monitoring_api, "resolve_target_scope", resolve)
    monkeypatch.setattr(monitoring_api, "capabilities_for_servers", capabilities)

    with pytest.raises(HTTPException) as exc:
        await monitoring_api.network_monitoring(target_scope="server:4", session=object())

    assert exc.value.status_code == 409
