import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import zipfile

import pytest
from fastapi import HTTPException

from app.api import marketplace as marketplace_api
from app.models import AppInstance, Server
from app.services import app_backup_resources as resources
from app.services import backup_service, docker_target, remote_backup_files
from app.services.app_backup_lock import app_backup_lock


SCRIPT = Path(__file__).resolve().parents[1] / "app/services/remote_scripts/backup_files.py"


def local_target_execute(request, *, download=None, upload=None):
    data = json.dumps(request, ensure_ascii=False).encode() + b"\n"
    if upload is not None:
        data += upload.read_bytes()
    completed = subprocess.run([sys.executable, str(SCRIPT)], input=data, capture_output=True)
    if completed.returncode:
        try:
            detail = json.loads(completed.stderr)["error"]
        except (ValueError, KeyError):
            detail = completed.stderr.decode(errors="replace")
        raise HTTPException(status_code=409, detail=detail)
    if download is not None:
        with os.fdopen(os.open(download, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
            stream.write(completed.stdout)
        return None
    return json.loads(completed.stdout)["result"]


class Session:
    def __init__(self):
        self.rows = []

    def add(self, row):
        self.rows.append(row)

    async def flush(self):
        pass

    async def refresh(self, row):
        row.id = len(self.rows)


class Container:
    id = "container-id"
    name = "demo"
    status = "running"

    def stop(self, timeout):
        self.status = "exited"

    def start(self):
        self.status = "running"


@pytest.fixture
def remote_setup(tmp_path, monkeypatch):
    docker_root = tmp_path / "target" / "docker"
    volume = docker_root / "volumes" / "demo-data" / "_data"
    bind = tmp_path / "target" / "project" / "data"
    volume.mkdir(parents=True)
    bind.mkdir(parents=True)
    (volume / "db.txt").write_text("original database")
    (bind / "config.txt").write_text("original config")
    (bind / "symlink").symlink_to(tmp_path / "outside")
    storage = {
        "container_id": "container-id",
        "volumes": [{"name": "demo-data", "mounts": [{"container": "demo", "destination": "/db"}],
                     "removable": True, "reason": "", "fingerprint": "a" * 64}],
        "binds": [{"path": str(bind), "_resolved": str(bind), "kind": "directory",
                   "mounts": [{"container": "demo", "destination": "/config"}],
                   "removable": True, "reason": "", "fingerprint": "b" * 64}],
    }
    client = SimpleNamespace(
        info=lambda: {"DockerRootDir": str(docker_root)},
        volumes=SimpleNamespace(get=lambda _: SimpleNamespace(attrs={
            "Driver": "local", "Options": {}, "Mountpoint": str(volume),
        })),
    )
    monkeypatch.setattr(remote_backup_files, "execute", local_target_execute)
    monkeypatch.setattr(resources.settings, "backup_dir", str(tmp_path / "control-backups"))
    monkeypatch.setattr(resources, "get_docker_client", lambda: client)
    monkeypatch.setattr(resources.app_instance_storage, "preview", lambda *_: storage)
    monkeypatch.setattr(resources, "_managed_container", lambda _: (client, container))
    monkeypatch.setattr(resources, "_path_for", lambda *_: pytest.fail("remote data accessed through control host paths"))
    container = Container()
    instance = AppInstance(
        id=41, server_id=7, app_key="demo", name="Demo", version="1", compose_project="demo",
        container_name="demo", config={"runtime": "docker", "management": "managed", "TOKEN": "{{SECRET_lgrstt22}}"},
    )
    target = docker_target.DockerTarget(7, runner=SimpleNamespace())
    return target, instance, storage, container, volume, bind


def selection(scope):
    return {
        "container_id": scope["container_id"],
        "resources": [
            {"kind": item["kind"], "identifier": item.get("name") or item["path"], "fingerprint": item["fingerprint"]}
            for item in scope["resources"]
        ],
    }


@pytest.mark.asyncio
async def test_remote_backup_preview_restore_and_target_drift(remote_setup):
    target, instance, _, container, volume, bind = remote_setup
    with docker_target.use_target(target):
        public = resources.public_scope(instance)
        assert all(item["selectable"] for item in public["resources"])
        assert "_remote_root" not in repr(public)
        request = selection(public)
        backup = await resources.create_resource_backup(Session(), instance, request)
        assert os.stat(backup.path).st_mode & 0o777 == 0o600
        with zipfile.ZipFile(backup.path) as archive:
            metadata = json.loads(archive.read("metadata.json"))
            assert metadata["server_id"] == 7
            assert "{{SECRET_lgrstt22}}" not in json.dumps(metadata)
            assert archive.read("resources/0/db.txt") == b"original database"
            assert archive.read("resources/1/config.txt") == b"original config"
            assert not any("symlink" in name for name in archive.namelist())
        (volume / "db.txt").write_text("changed")
        (bind / "keep.txt").write_text("keep")
        preview = resources.restore_preview(backup, instance)
        assert any(item["change"] == "覆盖" for item in preview["changes"])
        assert any(item["change"] == "保留" for item in preview["changes"])
        selected = resources._validated_resources(backup, instance)[1]
        with pytest.raises(HTTPException, match="备份文件已变化"):
            remote_backup_files.restore(resources._remote_sources(selected), preview["_remote_signature"], "0" * 64, Path(backup.path))
        assert (volume / "db.txt").read_text() == "changed"
        (volume / "db.txt").write_text("changed again")
        with pytest.raises(HTTPException, match="恢复目标已变化"):
            resources._restore_files(backup, instance, preview["revision"])
        preview = resources.restore_preview(backup, instance)
        assert resources._restore_files(backup, instance, preview["revision"])
        assert container.status == "running"
        assert (volume / "db.txt").read_text() == "original database"
        assert (bind / "keep.txt").read_text() == "keep"
    with docker_target.use_target(docker_target.DockerTarget(8, runner=SimpleNamespace())):
        with pytest.raises(HTTPException, match="目标服务器"):
            resources.restore_preview(backup, instance)


@pytest.mark.asyncio
async def test_remote_backup_rejects_hardlinks_and_symlink_restore(remote_setup, tmp_path):
    target, instance, _, container, volume, bind = remote_setup
    with docker_target.use_target(target):
        backup = await resources.create_resource_backup(Session(), instance, selection(resources.public_scope(instance)))
        db = volume / "db.txt"
        db.unlink()
        outside = tmp_path / "outside"
        outside.write_text("safe")
        db.symlink_to(outside)
        with pytest.raises(HTTPException, match="独立普通文件"):
            resources.restore_preview(backup, instance)
        assert outside.read_text() == "safe"
        db.unlink()
        db.hardlink_to(outside)
        with pytest.raises(HTTPException, match="硬链接"):
            await resources.create_resource_backup(Session(), instance, selection(resources.public_scope(instance)))
        assert outside.read_text() == "safe"
        assert container.status == "running"


@pytest.mark.asyncio
async def test_remote_backup_rechecks_directory_identity(remote_setup):
    target, instance, _, _, volume, _ = remote_setup
    with docker_target.use_target(target):
        old = selection(resources.public_scope(instance))
        volume.rename(volume.with_name("_old"))
        volume.mkdir()
        with pytest.raises(HTTPException, match="已变化或不可备份"):
            await resources.create_resource_backup(Session(), instance, old)


@pytest.mark.asyncio
async def test_scheduled_remote_backup_uses_instance_target_and_fails_closed_on_disconnect(remote_setup, monkeypatch):
    target, instance, _, _, _, _ = remote_setup
    server = SimpleNamespace(id=7, auth_type="ssh-key")

    class ScheduleSession(Session):
        async def get(self, model, identifier):
            if model is Server and identifier == server.id:
                return server
            if model is AppInstance and identifier == instance.id:
                return instance
            return None

    async def make_target(session, selected_server):
        assert selected_server.id == 7
        return target

    monkeypatch.setattr(docker_target, "make_target", make_target)
    session = ScheduleSession()
    with docker_target.use_target(target):
        request = selection(resources.public_scope(instance))
    async with docker_target.request_scope():
        schedule = await backup_service.create_backup_schedule(
            session, name="remote", target_type="app", target_id=str(instance.id),
            interval_minutes=60, resource_selection=request,
        )
    backup = await backup_service._run_schedule_backup(session, schedule)
    assert docker_target.current_target() is None
    with zipfile.ZipFile(backup.path) as archive:
        assert archive.read("resources/0/db.txt") == b"original database"
    monkeypatch.setattr(
        remote_backup_files, "execute",
        lambda *args, **kwargs: (_ for _ in ()).throw(HTTPException(status_code=503, detail="连接断开")),
    )
    with pytest.raises(HTTPException, match="连接断开"):
        await backup_service._run_schedule_backup(session, schedule)
    assert docker_target.current_target() is None


@pytest.mark.asyncio
async def test_uninstall_is_blocked_while_backup_or_restore_is_running(remote_setup, monkeypatch):
    _, instance, _, _, _, _ = remote_setup

    class InstanceSession(Session):
        async def get(self, model, identifier):
            return instance if model is AppInstance and identifier == instance.id else None

    async def bind(*_args):
        pass

    async def find_compose(*_args):
        return instance

    monkeypatch.setattr(marketplace_api, "_bind_instance_docker_target", bind)
    monkeypatch.setattr(marketplace_api, "_local_managed_compose_instance", find_compose)
    with app_backup_lock(instance.id):
        with pytest.raises(HTTPException, match="正在备份或恢复"):
            await marketplace_api.uninstall_app_instance(
                instance.id, marketplace_api.UninstallAppRequest(), InstanceSession(),
            )
        with pytest.raises(HTTPException, match="正在备份或恢复"):
            await marketplace_api.uninstall_managed_compose(
                instance.id, marketplace_api.ComposeInstanceUninstallRequest(revision="a" * 64, runtime_revision="b" * 64),
                InstanceSession(),
            )
