from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api import docker as docker_api
from app.api import files as files_api
from app.api import monitoring as monitoring_api
from app.api import targets as targets_api
from app.models import OpsBatch, OpsBatchTarget, Server, ServerCapability, ServerCredential
from app.services import batch_service, chatops_service, credential_service, runner_service, system_terminal_service
from app.services.runner_service import RunnerResult, SshRunner, ensure_trusted_host_key
from app.services.target_service import TargetResolution, TargetScope, parse_target_scope


PRIVATE_KEY = "-----BEGIN OPENSSH PRIVATE KEY-----\nfake-key\n-----END OPENSSH PRIVATE KEY-----"


def _server(
    server_id: int,
    *,
    host: str = "localhost",
    auth_type: str = "local-docker-socket",
    name: str | None = None,
) -> Server:
    return Server(
        id=server_id,
        name=name or f"server-{server_id}",
        host=host,
        port=22,
        auth_type=auth_type,
        ssh_user="root",
        provider=None,
        region=None,
        environment="prod",
        status="online",
        ssh_status="available",
        ssh_latency_ms=10,
        sing_box_status="unknown",
        sing_box_version=None,
        nginx_status="unknown",
        nginx_version=None,
        certificate_days=None,
        load_15m=None,
        memory_percent=None,
        disk_percent=None,
        subscription_total=0,
        subscription_healthy=0,
        subscription_status="unchecked",
        public_endpoint=None,
        subscription_url=None,
        subscription_domain=None,
        subscription_scheme=None,
        expected_node_host=None,
        sni=None,
        rathole_endpoint=None,
        tunnel_mode=None,
        notes=None,
        install_config={},
        os=None,
        arch=None,
        tags=[],
        last_checked_at=None,
    )


class FakeSession:
    def __init__(self) -> None:
        self.credential: ServerCredential | None = None
        self.added: list[object] = []
        self.next_id = 1

    async def scalar(self, *_args, **_kwargs):
        return self.credential

    def add(self, item):
        if getattr(item, "id", None) is None:
            item.id = self.next_id
            self.next_id += 1
        if item not in self.added:
            self.added.append(item)
        if isinstance(item, ServerCredential):
            self.credential = item

    async def flush(self):
        return None

    async def refresh(self, _item):
        return None

    async def get(self, _model, _record_id):
        return None


def test_target_scope_requires_explicit_valid_target():
    assert parse_target_scope("server:7").to_payload() == {"type": "server", "server_id": 7}
    assert parse_target_scope({"type": "manual", "server_ids": [3, 3, 4]}).to_payload() == {
        "type": "manual",
        "server_ids": [3, 4],
    }
    with pytest.raises(HTTPException) as exc:
        parse_target_scope(None)
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_credential_service_encrypts_private_key_without_plaintext():
    session = FakeSession()
    server = _server(7, host="10.0.0.7", auth_type="ssh-key")

    record = await credential_service.save_server_private_key(
        session,
        server,
        username="root",
        private_key=PRIVATE_KEY,
        host_key_fingerprint="SHA256:host",
        trust_host_key=True,
    )

    assert PRIVATE_KEY not in record.encrypted_private_key
    assert credential_service.decrypt_secret(record.encrypted_private_key) == PRIVATE_KEY
    assert record.status == "available"
    assert record.host_key_status == "trusted"


def test_runner_rejects_untrusted_host_key():
    credential = ServerCredential(
        server_id=1,
        username="root",
        encrypted_private_key="{}",
        host_key_fingerprint="SHA256:host",
        host_key_status="pending_trust",
    )

    with pytest.raises(HTTPException) as exc:
        ensure_trusted_host_key(credential)

    assert exc.value.status_code == 409


def test_ssh_runner_uses_saved_credential_connection(monkeypatch):
    calls = []

    def fail_if_subprocess_runs(*_args, **_kwargs):
        raise AssertionError("remote runner must not call system ssh")

    class FakeStream:
        def __init__(self, content: str, exit_code: int = 0) -> None:
            self.content = content
            self.channel = SimpleNamespace(recv_exit_status=lambda: exit_code)

        def read(self):
            return self.content.encode()

    class FakeClient:
        def set_missing_host_key_policy(self, policy):
            calls.append(("policy", policy.__class__.__name__))

        def connect(self, **kwargs):
            calls.append(("connect", kwargs["hostname"], kwargs["username"], kwargs["allow_agent"]))

        def exec_command(self, command, timeout):
            calls.append(("exec", command, timeout))
            return None, FakeStream("root\n"), FakeStream("")

        def close(self):
            calls.append(("close",))

    monkeypatch.setattr(runner_service.subprocess, "run", fail_if_subprocess_runs)
    monkeypatch.setattr(runner_service.paramiko, "SSHClient", FakeClient)
    monkeypatch.setattr(runner_service, "_load_private_key", lambda _key: object())
    monkeypatch.setattr(runner_service, "_verify_connected_host_key", lambda _client, _fingerprint: None)
    server = _server(10, host="10.0.0.10", auth_type="ssh-key")
    credential = ServerCredential(
        server_id=10,
        username="root",
        encrypted_private_key="{}",
        host_key_fingerprint="SHA256:host",
        host_key_status="trusted",
        status="available",
    )

    result = SshRunner(server, credential=credential, private_key=PRIVATE_KEY).connection_probe()

    assert result.status == "success"
    assert result.stdout == "root\n"
    assert ("connect", "10.0.0.10", "root", False) in calls
    assert ("exec", "whoami", 10) in calls


@pytest.mark.asyncio
async def test_confirm_host_key_promotes_matching_pending_credential_only():
    session = FakeSession()
    server = _server(8, host="10.0.0.8", auth_type="ssh-key")

    record = await credential_service.save_server_private_key(
        session,
        server,
        username="root",
        private_key=PRIVATE_KEY,
        host_key_fingerprint="SHA256:host",
        trust_host_key=False,
    )

    assert record.status == "pending_host_key"
    assert record.host_key_status == "pending_trust"
    with pytest.raises(HTTPException) as mismatch:
        await credential_service.confirm_server_host_key(session, server.id, fingerprint="SHA256:other")
    assert mismatch.value.status_code == 409
    assert record.status == "pending_host_key"
    assert record.host_key_status == "pending_trust"
    with pytest.raises(HTTPException):
        ensure_trusted_host_key(record)

    confirmed = await credential_service.confirm_server_host_key(session, server.id, fingerprint="SHA256:host")

    assert confirmed.status == "available"
    assert confirmed.host_key_status == "trusted"
    ensure_trusted_host_key(confirmed)


@pytest.mark.asyncio
async def test_confirm_host_key_api_returns_available_status():
    session = FakeSession()
    session.credential = ServerCredential(
        server_id=9,
        username="root",
        encrypted_private_key="{}",
        fingerprint="SHA256:key",
        host_key_fingerprint="SHA256:host",
        host_key_status="pending_trust",
        status="pending_host_key",
    )

    result = await targets_api.confirm_credential_host_key(
        9,
        targets_api.HostKeyConfirmRequest(fingerprint="SHA256:host"),
        session,
    )

    assert result["status"] == "available"
    assert result["host_key_status"] == "trusted"
    assert result["host_key_fingerprint"] == "SHA256:host"


@pytest.mark.asyncio
async def test_batch_service_runs_each_target_through_runner(monkeypatch):
    session = FakeSession()
    server = _server(1)
    runner_calls = []

    async def fake_resolve(_session, raw, *, allow_multi=True, server_id=None):
        return TargetResolution(TargetScope(type="server", server_id=1), [server])

    class FakeRunner:
        def resource_probe(self):
            runner_calls.append("resource_probe")
            return RunnerResult(status="success", exit_code=0, stdout="ok", detail={"transport": "test"})

    class FakeRunnerService:
        async def runner_for(self, _session, target):
            assert target is server
            return FakeRunner()

    monkeypatch.setattr(batch_service, "resolve_target_scope", fake_resolve)
    monkeypatch.setattr(batch_service, "RunnerService", FakeRunnerService)

    batch = await batch_service.create_ops_batch(
        session,
        target_scope=TargetScope(type="server", server_id=1),
        operation_type="resource-check",
        created_by="test",
    )

    targets = [item for item in session.added if isinstance(item, OpsBatchTarget)]
    assert isinstance(batch, OpsBatch)
    assert batch.status == "success"
    assert runner_calls == ["resource_probe"]
    assert len(targets) == 1
    assert targets[0].status == "success"
    assert targets[0].batch_id == batch.id


@pytest.mark.asyncio
async def test_docker_target_gate_rejects_remote_target(monkeypatch):
    remote = _server(2, host="10.0.0.2", auth_type="ssh-key")

    async def fake_resolve(_session, raw, *, allow_multi=True, server_id=None):
        return TargetResolution(TargetScope(type="server", server_id=2), [remote])

    async def fake_capabilities(_session, server_ids):
        return {server_ids[0]: {"docker": ServerCapability(server_id=server_ids[0], key="docker", status="available")}}

    monkeypatch.setattr(docker_api, "resolve_target_scope", fake_resolve)
    monkeypatch.setattr(docker_api, "capabilities_for_servers", fake_capabilities)

    with pytest.raises(HTTPException) as exc:
        await docker_api._ensure_local_docker_target(object(), "server:2")

    assert exc.value.status_code == 409
    assert exc.value.detail == docker_api.DOCKER_TARGET_UNAVAILABLE


@pytest.mark.asyncio
async def test_file_api_dispatches_remote_target_to_remote_service(monkeypatch):
    remote = _server(3, host="10.0.0.3", auth_type="ssh-key")
    calls = []

    class FakeRemoteFileService:
        def list_directory(self, path):
            calls.append(path)
            return {"root": "/", "path": path, "entries": []}

    async def fake_resolve_file_target(_session, target_scope):
        assert target_scope == "server:3"
        return files_api.FileTarget(server=remote, remote=FakeRemoteFileService())

    monkeypatch.setattr(files_api, "_resolve_file_target", fake_resolve_file_target)

    result = await files_api.files(path="etc", target_scope="server:3", session=object())

    assert calls == ["etc"]
    assert result == {"root": "/", "path": "etc", "entries": []}


@pytest.mark.asyncio
async def test_remote_monitoring_rejects_missing_metrics_without_local_payload(monkeypatch):
    remote = _server(4, host="10.0.0.4", auth_type="ssh-key")

    async def fake_resolve(_session, raw, *, allow_multi=True, server_id=None):
        return TargetResolution(TargetScope(type="server", server_id=4), [remote])

    async def fake_capabilities(_session, server_ids):
        return {server_ids[0]: {}}

    def forbidden_local_payload(**_kwargs):
        raise AssertionError("local monitoring payload must not be used for remote targets")

    monkeypatch.setattr(monitoring_api, "resolve_target_scope", fake_resolve)
    monkeypatch.setattr(monitoring_api, "capabilities_for_servers", fake_capabilities)
    monkeypatch.setattr(monitoring_api, "monitoring_payload", forbidden_local_payload)

    with pytest.raises(HTTPException) as exc:
        await monitoring_api.monitoring(target_scope="server:4", session=object())

    assert exc.value.status_code == 409
    assert "监控指标" in str(exc.value.detail)


def test_terminal_input_guard_blocks_split_high_risk_command():
    guard = system_terminal_service.TerminalInputGuard()
    decisions = []
    for chunk in ["r", "m", " -", "rf", " /", "\r"]:
        decisions.extend(guard.feed(chunk))

    assert decisions[-1].blocked_command == "rm -rf /"
    assert all(not item.write_data for item in decisions)


def test_terminal_input_guard_handles_backspace_before_submit():
    guard = system_terminal_service.TerminalInputGuard()

    decisions = guard.feed("echx\bo ok\n")

    assert decisions == [system_terminal_service.TerminalInputDecision(write_data="echo ok\n")]


def test_target_terminal_uses_pinned_paramiko_session(monkeypatch):
    calls = []

    def fail_if_subprocess_runs(*_args, **_kwargs):
        raise AssertionError("remote terminal must not call system ssh")

    class FakeChannel:
        def __init__(self) -> None:
            self.sent = []
            self.closed = False

        def recv_ready(self):
            return False

        def recv_stderr_ready(self):
            return False

        def exit_status_ready(self):
            return False

        def send(self, payload):
            self.sent.append(payload)

        def resize_pty(self, **kwargs):
            calls.append(("resize", kwargs["width"], kwargs["height"]))

        def close(self):
            self.closed = True

    class FakeClient:
        def __init__(self) -> None:
            self.channel = FakeChannel()
            self.closed = False

        def invoke_shell(self, width, height):
            calls.append(("shell", width, height))
            return self.channel

        def close(self):
            self.closed = True

    fake_client = FakeClient()
    monkeypatch.setattr(system_terminal_service.subprocess, "Popen", fail_if_subprocess_runs)
    monkeypatch.setattr(
        system_terminal_service,
        "open_pinned_ssh_client",
        lambda server, credential, private_key, timeout: fake_client,
    )
    server = _server(11, host="10.0.0.11", auth_type="ssh-key")
    credential = ServerCredential(
        server_id=11,
        username="root",
        encrypted_private_key="{}",
        host_key_fingerprint="SHA256:host",
        host_key_status="trusted",
        status="available",
    )

    session = system_terminal_service.open_target_terminal_session(
        server,
        credential=credential,
        private_key=PRIVATE_KEY,
        cols=100,
        rows=24,
        workdir="/root",
    )
    session.write_input("whoami\n")
    session.resize(120, 30)
    session.close()

    assert ("shell", 100, 24) in calls
    assert ("resize", 120, 30) in calls
    assert fake_client.channel.sent[0] == "cd /root\n"
    assert fake_client.channel.sent[1] == b"whoami\n"
    assert fake_client.closed is True


@pytest.mark.asyncio
async def test_chatops_does_not_read_local_docker_for_remote_target(monkeypatch):
    remote = _server(5, host="10.0.0.5", auth_type="ssh-key")

    async def fake_resolve(_session, raw, *, allow_multi=True, server_id=None):
        return TargetResolution(TargetScope(type="server", server_id=5), [remote])

    async def fake_capabilities(_session, server_ids):
        return {server_ids[0]: {"docker": ServerCapability(server_id=server_ids[0], key="docker", status="available")}}

    def forbidden_list_containers(*_args, **_kwargs):
        raise AssertionError("ChatOps must not inspect local Docker for a remote target")

    monkeypatch.setattr(chatops_service, "resolve_target_scope", fake_resolve)
    monkeypatch.setattr(chatops_service, "capabilities_for_servers", fake_capabilities)
    monkeypatch.setattr(chatops_service, "container_action", forbidden_list_containers)

    result = await chatops_service.run_chatops(
        object(),
        "重启容器 nginx",
        TargetScope(type="server", server_id=5),
    )

    assert result["operation"]["status"] == "unavailable"
    assert result["answer"] == chatops_service.CHATOPS_DOCKER_TARGET_UNAVAILABLE
