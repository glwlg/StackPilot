import asyncio
import sqlite3
import threading
import time
import zipfile
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import monitoring as monitoring_api
from app.api import vps as vps_api
from app.core.database import Base
from app.models import (
    Server,
    ServerCapability,
    ServerCredential,
    ServerNetworkProfile,
)
from app.services import (
    backup_service,
    batch_service,
    capability_service,
    docker_service,
    file_service,
    runner_service,
)
from app.services.runner_service import RunnerResult, SshRunner
from app.services.target_service import TargetResolution, TargetScope


async def _sqlite_session_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _server(server_id: int, *, auth_type: str = "local-docker-socket", host: str = "localhost") -> Server:
    return Server(
        id=server_id,
        name=f"server-{server_id}",
        host=host,
        port=22,
        auth_type=auth_type,
        ssh_user="root",
        environment="prod",
        status="online",
        ssh_status="available",
        tags=[],
    )


@pytest.mark.asyncio
async def test_create_sqlite_backup_uses_online_backup_on_wal_database(tmp_path, monkeypatch):
    db_path = tmp_path / "live.db"
    backup_dir = tmp_path / "backups"
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
        conn.execute("INSERT INTO items (name) VALUES ('persisted')")
        conn.commit()

        # Keep an active writer/WAL file open while online backup runs
        conn.execute("INSERT INTO items (name) VALUES ('wal-row')")
        conn.commit()

        monkeypatch.setattr(backup_service.settings, "database_url", f"sqlite+aiosqlite:///{db_path}")
        monkeypatch.setattr(backup_service.settings, "backup_dir", str(backup_dir))

        engine, factory = await _sqlite_session_factory()
        try:
            async with factory() as session:
                record = await backup_service.create_sqlite_backup(session)
                assert record.size > 0
                assert record.target_type == "sqlite"
        finally:
            await engine.dispose()
    finally:
        conn.close()

    restored = sqlite3.connect(record.path)
    try:
        rows = restored.execute("SELECT name FROM items ORDER BY id").fetchall()
        assert rows == [("persisted",), ("wal-row",)]
    finally:
        restored.close()


@pytest.mark.asyncio
async def test_run_backup_scheduler_survives_transient_error(monkeypatch):
    stop_event = asyncio.Event()
    attempts = 0

    async def fake_run_due():
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("transient error")
        stop_event.set()

    async def fast_wait_for(awaitable, timeout):
        _ = timeout
        if stop_event.is_set():
            return await awaitable
        if hasattr(awaitable, "close"):
            awaitable.close()
        await asyncio.sleep(0)
        return None

    monkeypatch.setattr(backup_service, "_run_due_schedules", fake_run_due)
    monkeypatch.setattr(backup_service.asyncio, "wait_for", fast_wait_for)

    await backup_service.run_backup_scheduler(stop_event)

    assert attempts == 2


@pytest.mark.asyncio
async def test_probe_server_capabilities_reuses_single_ssh_connection(monkeypatch):
    connect_calls = 0
    close_calls = 0
    exec_commands: list[str] = []

    class FakeStream:
        def __init__(self, text: str) -> None:
            self._data = text.encode()
            self.channel = SimpleNamespace(recv_exit_status=lambda: 0)

        def read(self) -> bytes:
            return self._data

    class FakeTransport:
        def is_active(self) -> bool:
            return True

    class FakeClient:
        def get_transport(self):
            return FakeTransport()

        def exec_command(self, command: str, timeout: int):
            _ = timeout
            exec_commands.append(command)
            if command == "whoami":
                return None, FakeStream("root\n"), FakeStream("")
            if "hostname=" in command:
                return None, FakeStream("hostname=vps-1\nos=Linux\n/dev/sda1 1000 500 500 50% /\nmemory_mb=2048 used_mb=512\n"), FakeStream("")
            return None, FakeStream("27.0.0\n"), FakeStream("")

        def close(self) -> None:
            nonlocal close_calls
            close_calls += 1

    def fake_open_client(_server, _credential, _private_key, timeout=12):
        nonlocal connect_calls
        _ = timeout
        connect_calls += 1
        return FakeClient()

    monkeypatch.setattr(runner_service, "open_pinned_ssh_client", fake_open_client)

    server = _server(2, auth_type="ssh-key", host="10.0.0.2")
    credential = ServerCredential(
        server_id=2,
        username="root",
        encrypted_private_key="{}",
        host_key_fingerprint="SHA256:host",
        host_key_status="trusted",
        status="available",
    )
    runner = SshRunner(server, credential=credential, private_key="fake-key")

    class FakeRunnerService:
        async def runner_for(self, _session, _target):
            return runner

    monkeypatch.setattr(capability_service, "RunnerService", FakeRunnerService)

    engine, factory = await _sqlite_session_factory()
    try:
        async with factory() as session:
            session.add(server)
            await session.flush()
            rows = await capability_service.probe_server_capabilities(session, server)
            statuses = {row.key: row.status for row in rows}
    finally:
        await engine.dispose()

    assert connect_calls == 1
    assert close_calls == 1
    assert len(exec_commands) == 4
    assert statuses["ssh"] == "available"
    assert statuses["metrics"] == "available"
    assert statuses["systemd"] == "available"
    assert statuses["docker"] == "available"


@pytest.mark.asyncio
async def test_batch_service_executes_targets_concurrently_and_aggregates_summaries(monkeypatch):
    engine, factory = await _sqlite_session_factory()
    servers = [_server(i, host=f"10.0.0.{i}") for i in range(1, 5)]

    lock = threading.Lock()
    active = 0
    max_active = 0

    class SlowRunner:
        def resource_probe(self):
            nonlocal active, max_active
            with lock:
                active += 1
                max_active = max(max_active, active)
            time.sleep(0.06)
            with lock:
                active -= 1
            return RunnerResult(status="success", exit_code=0, stdout="ok", detail={"transport": "test"})

    class FakeRunnerService:
        async def runner_for(self, _session, _target):
            return SlowRunner()

    async def fake_resolve(_session, _raw, *, allow_multi=True, server_id=None):
        _ = allow_multi, server_id
        return TargetResolution(TargetScope(type="manual", server_ids=[s.id for s in servers]), servers)

    monkeypatch.setattr(batch_service, "resolve_target_scope", fake_resolve)
    monkeypatch.setattr(batch_service, "RunnerService", FakeRunnerService)

    try:
        async with factory() as session:
            session.add_all(servers)
            await session.flush()
            batch = await batch_service.create_ops_batch(
                session,
                target_scope=TargetScope(type="manual", server_ids=[s.id for s in servers]),
                operation_type="resource-check",
                concurrency=3,
                created_by="test",
            )
            await session.commit()

            batches = await batch_service.list_ops_batches(session, limit=10)
            assert batch.status == "success"
            assert max_active >= 2
            assert max_active <= 3
            assert len(batches) == 1
            assert batches[0]["summary"] == {
                "total": 4,
                "success": 4,
                "failed": 0,
                "waiting_confirmation": 0,
                "running": 0,
                "queued": 0,
            }
    finally:
        await engine.dispose()


def test_file_service_utf8_error_atomic_write_and_clean_extract_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(file_service.settings, "host_root_dir", str(tmp_path))

    binary = tmp_path / "binary.bin"
    binary.write_bytes(b"\xff\xfe\x00\x01")
    with pytest.raises(HTTPException) as exc:
        file_service.read_text_file("binary.bin")
    assert exc.value.status_code == 400

    target = tmp_path / "config.txt"
    target.write_text("old", encoding="utf-8")
    target.chmod(0o640)
    written = file_service.write_text_file("config.txt", "new-content")
    assert written["path"] == "config.txt"
    assert target.read_text(encoding="utf-8") == "new-content"
    assert (target.stat().st_mode & 0o777) == 0o640
    assert not list(tmp_path.glob(".stackpilot-write-*"))

    evil_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil_zip, "w") as archive:
        archive.writestr("../escape.txt", "oops")
    with pytest.raises(HTTPException) as extract_exc:
        file_service.extract_archive("evil.zip")
    assert extract_exc.value.status_code == 400
    assert not (tmp_path / "evil").exists()


def test_docker_service_skips_stopped_container_stats_and_batches_port_lookup(monkeypatch):
    def fail_stats(*_args, **_kwargs):
        raise AssertionError("stopped container must not request stats")

    stopped = SimpleNamespace(
        id="stopped-1",
        short_id="stopped",
        name="stopped-app",
        status="exited",
        image=SimpleNamespace(tags=["nginx:latest"]),
        attrs={"Config": {"Image": "nginx:latest", "Labels": {}}, "State": {"Status": "exited"}, "Mounts": []},
        stats=fail_stats,
    )
    summary = docker_service.summarize_container(stopped, include_stats=True)
    assert summary["stats"] == {"cpu_percent": None, "memory_usage": None, "memory_limit": None, "memory_percent": None}

    list_calls = 0

    def fake_list_containers(*, all_containers: bool = True):
        nonlocal list_calls
        _ = all_containers
        list_calls += 1
        return [
            {"ports": [{"host_port": 8080}, {"host_port": 8081}]},
            {"ports": [{"host_port": 8082}]},
        ]

    monkeypatch.setattr(docker_service, "list_containers", fake_list_containers)
    assert docker_service.next_available_port(8080) == 8083
    assert list_calls == 1


@pytest.mark.asyncio
async def test_monitoring_container_stats_endpoint_local_and_remote(monkeypatch):
    local_server = _server(1, auth_type="local-docker-socket")
    remote_server = _server(2, auth_type="ssh-key", host="10.0.0.2")

    async def fake_resolve(_session, raw, *, allow_multi=True, server_id=None):
        _ = allow_multi, server_id
        target = local_server if raw == "server:1" else remote_server
        return TargetResolution(TargetScope(type="server", server_id=target.id), [target])

    async def fake_capabilities(_session, server_ids):
        return {server_ids[0]: {"metrics": ServerCapability(server_id=server_ids[0], key="metrics", status="available")}}

    monkeypatch.setattr(monitoring_api, "resolve_target_scope", fake_resolve)
    monkeypatch.setattr(monitoring_api, "capabilities_for_servers", fake_capabilities)
    monkeypatch.setattr(monitoring_api, "container_stats_payload", lambda: {"top_containers": [{"id": "c1"}], "alerts": []})

    local_result = await monitoring_api.container_stats(target_scope="server:1", session=object())
    assert local_result == {"top_containers": [{"id": "c1"}], "alerts": []}

    monkeypatch.setattr(
        monitoring_api,
        "container_stats_payload",
        lambda: (_ for _ in ()).throw(AssertionError("remote target must not query local containers")),
    )
    remote_result = await monitoring_api.container_stats(target_scope="server:2", session=object())
    assert remote_result == {"top_containers": [], "alerts": []}


@pytest.mark.asyncio
async def test_delete_server_cleans_up_related_records():
    engine, factory = await _sqlite_session_factory()
    try:
        async with factory() as session:
            server = _server(10, auth_type="ssh-key", host="10.0.0.10")
            session.add(server)
            await session.flush()
            session.add(
                ServerCredential(
                    server_id=server.id,
                    username="root",
                    encrypted_private_key="enc",
                )
            )
            session.add(ServerCapability(server_id=server.id, key="ssh", status="available"))
            session.add(ServerNetworkProfile(server_id=server.id))
            await session.commit()

            result = await vps_api.delete_server(server.id, session)
            await session.commit()
            assert result == {"id": server.id, "deleted": True}

            assert (await session.execute(select(ServerCredential).where(ServerCredential.server_id == server.id))).all() == []
            assert (await session.execute(select(ServerCapability).where(ServerCapability.server_id == server.id))).all() == []
            assert (await session.execute(select(ServerNetworkProfile).where(ServerNetworkProfile.server_id == server.id))).all() == []
    finally:
        await engine.dispose()
