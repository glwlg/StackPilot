import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.services import compose_storage_service, docker_target, managed_compose, remote_docker_files


SCRIPTS = Path(__file__).resolve().parents[1] / "app/services/remote_scripts"


def remote_storage(payload):
    request = {**payload, "server_id": docker_target.remote_target().server_id}
    completed = subprocess.run(
        [sys.executable, str(SCRIPTS / "storage_paths.py")],
        input=json.dumps(request), text=True, capture_output=True, check=True,
    )
    result = json.loads(completed.stdout)
    if not result["ok"]:
        raise HTTPException(status_code=409, detail=result["error"])
    return result["result"]


class Client:
    def __init__(self, containers):
        self.rows = containers
        self.containers = SimpleNamespace(list=lambda **_: self.rows)
        self.volumes = SimpleNamespace(list=lambda **_: [])

    def info(self):
        return {"DockerRootDir": "/var/lib/docker"}


def container(name, project, path):
    return SimpleNamespace(name=name, attrs={
        "Config": {"Labels": {"com.docker.compose.project": project}},
        "Mounts": [{"Type": "bind", "Source": str(path), "Destination": "/data"}],
    })


def test_remote_storage_checks_shared_aliases_and_selective_deletion(tmp_path, monkeypatch):
    chosen = tmp_path / "chosen"
    chosen.mkdir()
    (chosen / "data").write_text("delete")
    retained = tmp_path / "retained"
    retained.mkdir()
    (retained / "data").write_text("keep")
    alias = tmp_path / "alias"
    alias.symlink_to(chosen)
    client = Client([container("app", "demo", chosen), container("other", "other", alias)])
    monkeypatch.setattr(remote_docker_files, "storage_paths", remote_storage)
    monkeypatch.setattr(compose_storage_service, "_resolve_host_path", lambda *_: pytest.fail("control host path accessed"))
    target = docker_target.DockerTarget(7, runner=SimpleNamespace())
    with docker_target.use_target(target):
        shared = compose_storage_service.compose_storage_preview(client, "demo", "/")
        assert not shared["binds"][0]["removable"]
        assert shared["binds"][0]["shared_by"] == ["other"]
        client.rows = [container("app", "demo", chosen)]
        preview = compose_storage_service.compose_storage_preview(client, "demo", "/")
        item = preview["binds"][0]
        selected = compose_storage_service.validate_storage_selection(preview, [], [
            {"path": item["path"], "fingerprint": item["fingerprint"]},
        ])
        client.rows = [container("new-user", "other", chosen)]
        outcome = compose_storage_service.delete_selected_storage(client, "/", selected)
        assert outcome["errors"] and chosen.exists()
        client.rows = []
        outcome = compose_storage_service.delete_selected_storage(client, "/", selected)
        assert outcome["binds_deleted"] == [str(chosen)]
        assert not chosen.exists()
        assert (retained / "data").read_text() == "keep"


def test_remote_storage_rejects_stale_symlink_hardlink_and_cross_target(tmp_path, monkeypatch):
    chosen = tmp_path / "data"
    chosen.mkdir()
    file = tmp_path / "file"
    file.write_text("keep")
    (tmp_path / "hardlink").hardlink_to(file)
    link = tmp_path / "link"
    link.symlink_to(chosen)
    monkeypatch.setattr(remote_docker_files, "storage_paths", remote_storage)
    client = Client([container("app", "demo", chosen)])
    first = docker_target.DockerTarget(7, runner=SimpleNamespace())
    second = docker_target.DockerTarget(8, runner=SimpleNamespace())
    with docker_target.use_target(first):
        entries = remote_storage({"action": "inspect", "paths": [str(file), str(link)], "docker_root": "/var/lib/docker"})
        assert not entries[0]["removable"] and "硬链接" in entries[0]["reason"]
        assert not entries[1]["removable"] and "符号链接" in entries[1]["reason"]
        preview = compose_storage_service.compose_storage_preview(client, "demo", "/")
        item = preview["binds"][0]
        selected = compose_storage_service.validate_storage_selection(preview, [], [
            {"path": item["path"], "fingerprint": item["fingerprint"]},
        ])
    with docker_target.use_target(second):
        assert compose_storage_service.compose_storage_preview(client, "demo", "/")["binds"][0]["fingerprint"] != item["fingerprint"]
        assert compose_storage_service.delete_selected_storage(client, "/", selected)["errors"]
    with docker_target.use_target(first):
        chosen.rename(tmp_path / "old")
        chosen.mkdir()
        client.rows = []
        assert compose_storage_service.delete_selected_storage(client, "/", selected)["errors"]
        assert chosen.exists()


def test_compose_template_only_owns_paths_inside_its_private_project(monkeypatch):
    client = SimpleNamespace(volumes=SimpleNamespace(get=lambda _: None))
    rows = [
        {"path": "/home/user/.stackpilot/apps/demo/data", "removable": True, "reason": ""},
        {"path": "/home/user/.stackpilot/apps/demo", "removable": True, "reason": ""},
        {"path": "/srv/external", "removable": True, "reason": ""},
    ]
    monkeypatch.setattr(managed_compose, "get_docker_client", lambda: client)
    monkeypatch.setattr(managed_compose.compose_storage_service, "compose_storage_preview",
                        lambda *_: {"volumes": [], "binds": [dict(row) for row in rows]})
    monkeypatch.setattr(remote_docker_files, "is_private_project", lambda project, path: True)
    monkeypatch.setattr(remote_docker_files, "file_info", lambda path, **_: {"canonical": path})
    instance = SimpleNamespace(compose_project="demo", config={
        "runtime": "compose", "management": "managed", "template_revision": "revision",
        "compose_context": {"working_dir": "/home/user/.stackpilot/apps/demo",
                            "files": ["/home/user/.stackpilot/apps/demo/compose.yaml"], "env_files": []},
    })
    with docker_target.use_target(docker_target.DockerTarget(7, runner=SimpleNamespace())):
        scope = managed_compose.storage_scope(instance)
    assert [item["removable"] for item in scope["binds"]] == [True, False, False]
    monkeypatch.setattr(remote_docker_files, "file_info", lambda path, **_: {
        "canonical": "/home/user/.stackpilot/apps/demo/data/compose.yaml",
    })
    with docker_target.use_target(docker_target.DockerTarget(7, runner=SimpleNamespace())):
        assert not managed_compose.storage_scope(instance)["binds"][0]["removable"]
    monkeypatch.setattr(remote_docker_files, "file_info", lambda *_args, **_kwargs: (_ for _ in ()).throw(
        HTTPException(status_code=409, detail="cannot verify"),
    ))
    with docker_target.use_target(docker_target.DockerTarget(7, runner=SimpleNamespace())):
        assert not managed_compose.storage_scope(instance)["binds"][0]["removable"]


def load_registry_script():
    spec = importlib.util.spec_from_file_location("remote_registry_pull", SCRIPTS / "registry_pull.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_registry_uses_only_explicit_target_config_and_never_exposes_credentials(tmp_path, monkeypatch, capsys):
    registry = load_registry_script()
    secret = "c2VjcmV0LXBhc3M="
    (tmp_path / "config.json").write_text(json.dumps({"auths": {"https://registry.example/v1/": {"auth": secret}}}))
    calls = []
    monkeypatch.setattr(registry.subprocess, "run", lambda *args, **kwargs: calls.append((args, kwargs)) or SimpleNamespace(returncode=0))
    monkeypatch.setattr(sys, "stdin", __import__("io").StringIO(json.dumps({
        "action": "pull", "directory": str(tmp_path), "image": "registry.example/team/app:1",
    })))
    registry.main()
    assert json.loads(capsys.readouterr().out)["ok"]
    assert calls[0][1]["env"]["DOCKER_CONFIG"] == str(tmp_path)
    assert calls[0][1]["env"]["HOME"] == "/nonexistent"
    assert secret not in repr(calls)
    with pytest.raises(ValueError, match="没有该镜像仓库"):
        registry.check(str(tmp_path), "other.example/team/app:1")
    (tmp_path / "config.json").write_text(json.dumps({"credsStore": "osxkeychain"}))
    with pytest.raises(ValueError, match="凭据助手"):
        registry.check(str(tmp_path), "registry.example/team/app:1")


def test_image_pull_does_not_load_local_credentials_for_explicit_remote_config(monkeypatch):
    target = docker_target.DockerTarget(7, runner=SimpleNamespace())
    captured = []
    monkeypatch.setattr(remote_docker_files, "registry_operation", lambda *args: captured.append(args))
    client = SimpleNamespace(images=SimpleNamespace(
        pull=lambda *_: pytest.fail("SDK pull must not use control host credentials"),
        get=lambda image: image,
    ))
    with docker_target.use_target(target):
        assert remote_docker_files.pull_image(client, "registry.example/app:1", "/home/user/.docker") == "registry.example/app:1"
    assert captured == [("pull", "/home/user/.docker", "registry.example/app:1")]
