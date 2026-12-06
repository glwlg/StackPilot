import asyncio
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest
from docker import auth
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from starlette.concurrency import run_in_threadpool

from app.core.database import _migrate_app_instance_target_uniqueness
from app.services import compose_storage_service, docker_service, docker_target, host_ports, managed_compose, remote_docker_files


@pytest.mark.asyncio
async def test_parallel_target_contexts_remain_isolated_in_worker_threads():
    local = docker_target.DockerTarget(1)
    remote = docker_target.DockerTarget(2, runner=SimpleNamespace())

    async def read(target):
        with docker_target.use_target(target):
            await asyncio.sleep(0)
            return await run_in_threadpool(lambda: docker_target.current_target().server_id)

    assert await asyncio.gather(read(local), read(remote)) == [1, 2]
    assert docker_target.current_target() is None


def test_failed_remote_connection_never_falls_through_to_local(monkeypatch):
    target = docker_target.DockerTarget(2, runner=SimpleNamespace())
    monkeypatch.setattr(target, "docker_client", lambda: (_ for _ in ()).throw(OSError("disconnected")))
    monkeypatch.setattr(docker_service.docker, "from_env", lambda **_: pytest.fail("local Docker must not be accessed"))
    with docker_target.use_target(target), pytest.raises(HTTPException, match="目标服务器的 Docker"):
        docker_service.get_docker_client()


def test_remote_image_pull_never_loads_control_plane_credentials(monkeypatch):
    monkeypatch.setattr(auth, "load_config", lambda **_: pytest.fail("local Docker credentials accessed"))
    client = SimpleNamespace(_auth_configs=docker_target._IsolatedAuth({}), credstore_env=None)
    assert auth.get_config_header(client, "docker.io") is None


def test_remote_storage_never_inspects_local_bind_paths(monkeypatch):
    labels = {"com.docker.compose.project": "demo"}
    owner = SimpleNamespace(
        name="demo-web",
        attrs={"Config": {"Labels": labels}, "Mounts": [
            {"Type": "bind", "Source": "/srv/data", "Destination": "/data"},
            {"Type": "volume", "Name": "demo-data", "Destination": "/vol"},
        ]},
    )
    volume = SimpleNamespace(
        name="demo-data", attrs={"Driver": "local", "CreatedAt": "date", "Labels": labels, "Options": {}},
    )
    client = SimpleNamespace(
        containers=SimpleNamespace(list=lambda **_: [owner]),
        volumes=SimpleNamespace(list=lambda **_: [volume], get=lambda _: volume),
        info=lambda: {"DockerRootDir": "/var/lib/docker"},
    )
    monkeypatch.setattr(compose_storage_service, "_resolve_host_path", lambda *_: pytest.fail("local path accessed"))
    monkeypatch.setattr(remote_docker_files, "storage_paths", lambda payload: [
        {"path": path, "kind": "unknown", "removable": False, "reason": "路径不存在",
         "fingerprint": "", "_resolved": ""}
        for path in payload["paths"]
    ])
    first = docker_target.DockerTarget(2, runner=SimpleNamespace())
    second = docker_target.DockerTarget(3, runner=SimpleNamespace())
    with docker_target.use_target(first):
        storage = compose_storage_service.compose_storage_preview(client, "demo", "/")
        assert storage["binds"][0]["path"] == "/srv/data"
        assert not storage["binds"][0]["removable"]
        fingerprint = storage["volumes"][0]["fingerprint"]
        with pytest.raises(HTTPException, match="所选存储"):
            compose_storage_service.validate_storage_selection(storage, [], [{"path": "/srv/data", "fingerprint": "x"}])
    with docker_target.use_target(second):
        assert compose_storage_service.compose_storage_preview(client, "demo", "/")["volumes"][0]["fingerprint"] != fingerprint


def test_compose_install_checks_target_tcp_and_udp_ports(monkeypatch):
    monkeypatch.setattr(host_ports, "tcp_port_is_listening", lambda port: port == 8080)
    monkeypatch.setattr(host_ports, "udp_port_is_bound", lambda port: port == 5353)
    result = {"services": [{"ports": [{"published": "8080", "protocol": "tcp"}]}]}
    with pytest.raises(HTTPException, match="8080/tcp"):
        managed_compose.check_install_ports(result)
    result["services"][0]["ports"] = [{"published": "5353", "protocol": "udp"}]
    with pytest.raises(HTTPException, match="5353/udp"):
        managed_compose.check_install_ports(result)
    result["services"][0]["ports"] = [{"published": "8090", "protocol": "tcp"}, {"published": "8090", "protocol": "tcp"}]
    with pytest.raises(HTTPException, match="重复使用"):
        managed_compose.check_install_ports(result)


def test_compose_revision_is_bound_to_remote_server(monkeypatch):
    context = {"working_dir": "/srv/app", "files": ["/srv/app/compose.yaml"], "env_files": [], "profiles": []}
    monkeypatch.setattr(managed_compose, "normalize_context", lambda _: context)
    monkeypatch.setattr(managed_compose, "_read_host_file", lambda _: b"same source")
    monkeypatch.setattr(managed_compose.compose_build_context, "build_sources", lambda *_: ([], {}))
    monkeypatch.setattr(managed_compose, "_run", lambda _project, _context, args: (
        json.dumps({"services": {"app": {"image": "nginx"}}}) if "--format" in args else "app " + "a" * 64
    ))
    collection = SimpleNamespace(list=lambda **_: [])
    monkeypatch.setattr(managed_compose, "get_docker_client", lambda: SimpleNamespace(
        containers=collection, networks=collection, volumes=collection,
    ))
    first = docker_target.DockerTarget(2, runner=SimpleNamespace())
    second = docker_target.DockerTarget(3, runner=SimpleNamespace())
    with docker_target.use_target(first):
        preview1 = managed_compose.preview("demo", context)
    with docker_target.use_target(second):
        preview2 = managed_compose.preview("demo", context)
    assert preview1["revision"] != preview2["revision"]
    assert preview1["runtime_revision"] != preview2["runtime_revision"]


def test_target_file_editor_rejects_drift_and_hardlinks(tmp_path):
    script = Path(__file__).resolve().parents[1] / "app/services/remote_scripts/compose_file_editor.py"
    source = tmp_path / "compose.yaml"
    source.write_text("services: {}\n")
    backup = tmp_path / "backup.yaml"

    def editor(payload):
        process = subprocess.run([sys.executable, str(script)], input=json.dumps(payload), capture_output=True, text=True, check=True)
        return json.loads(process.stdout)

    assert editor({"action": "inspect", "path": str(source)})["result"]["editable"]
    baseline = hashlib.sha256(source.read_bytes()).hexdigest()
    secret = "private-value"
    saved = editor({"action": "save", "path": str(source), "baseline": baseline, "content": secret, "backup": str(backup)})
    assert saved["ok"] and secret not in json.dumps(saved)
    assert backup.read_text() == "services: {}\n"
    assert os.stat(backup).st_mode & 0o777 == 0o600
    stale = editor({"action": "save", "path": str(source), "baseline": baseline, "content": "changed", "backup": str(tmp_path / "stale")})
    assert not stale["ok"] and source.read_text() == secret
    (tmp_path / "hardlink").hardlink_to(source)
    assert not editor({"action": "inspect", "path": str(source)})["result"]["editable"]


@pytest.mark.asyncio
async def test_legacy_project_uniqueness_migrates_without_losing_data():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as conn:
            await conn.exec_driver_sql("""
                CREATE TABLE app_instances (
                    id INTEGER PRIMARY KEY, server_id INTEGER NOT NULL, app_key VARCHAR(80) NOT NULL,
                    name VARCHAR(160) NOT NULL, version VARCHAR(80) NOT NULL,
                    compose_project VARCHAR(120) NOT NULL UNIQUE, install_path VARCHAR(500) NOT NULL,
                    status VARCHAR(40) NOT NULL, url VARCHAR(500), container_name VARCHAR(160),
                    host_port INTEGER, config JSON NOT NULL, created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL
                )
            """)
            await conn.exec_driver_sql("CREATE INDEX ix_app_instances_app_key ON app_instances (app_key)")
            await conn.exec_driver_sql("""
                INSERT INTO app_instances VALUES
                (1, 1, 'demo', 'Existing', '1', 'shared', '/srv/demo', 'running', NULL, NULL, NULL,
                 '{"runtime":"compose"}', '2026-10-31', '2026-10-31')
            """)
            await _migrate_app_instance_target_uniqueness(conn)
            await _migrate_app_instance_target_uniqueness(conn)
            await conn.exec_driver_sql("""
                INSERT INTO app_instances VALUES
                (2, 2, 'demo', 'Remote', '1', 'shared', '/srv/demo', 'running', NULL, NULL, NULL,
                 '{"runtime":"compose"}', '2026-10-31', '2026-10-31')
            """)
            rows = (await conn.exec_driver_sql("SELECT id, server_id, name FROM app_instances ORDER BY id")).all()
            assert rows == [(1, 1, "Existing"), (2, 2, "Remote")]
            indexes = (await conn.exec_driver_sql("PRAGMA index_list('app_instances')")).mappings().all()
            assert any(index["name"] == "ix_app_instances_app_key" for index in indexes)
            with pytest.raises(IntegrityError):
                await conn.exec_driver_sql("""
                    INSERT INTO app_instances VALUES
                    (3, 2, 'demo', 'Duplicate', '1', 'shared', '/srv/demo', 'running', NULL, NULL, NULL,
                     '{}', '2026-10-31', '2026-10-31')
                """)
    finally:
        await engine.dispose()
