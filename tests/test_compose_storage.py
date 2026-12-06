from pathlib import Path
from types import SimpleNamespace

from docker.errors import APIError
from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest

from app.core.deps import get_current_user
from app.main import app
from app.services import compose_storage_service as storage
from app.services import docker_service


class Container:
    def __init__(self, name, project, mounts):
        self.name = name
        self.attrs = {"Config": {"Labels": {"com.docker.compose.project": project}}, "Mounts": mounts}


class Volume:
    def __init__(self, name, project="demo", options=None):
        self.name = name
        self.attrs = {
            "Driver": "local",
            "CreatedAt": "2026-10-30T00:00:00Z",
            "Labels": {"com.docker.compose.project": project},
            "Options": options or {},
        }
        self.removed = False
        self.fail = False

    def remove(self, force=False):
        assert force is False
        if self.fail:
            raise APIError("volume in use")
        self.removed = True


class Containers:
    def __init__(self, rows):
        self.rows = rows

    def list(self, all=True):
        return self.rows


class Volumes:
    def __init__(self, rows):
        self.rows = rows

    def list(self, filters):
        project = filters["label"].split("=", 1)[1]
        return [row for row in self.rows if row.attrs["Labels"]["com.docker.compose.project"] == project]

    def get(self, name):
        return next(item for item in self.rows if item.name == name)


class Client:
    def __init__(self, containers=(), volumes=()):
        self.containers = Containers(list(containers))
        self.volumes = Volumes(list(volumes))

    def info(self):
        return {"DockerRootDir": "/var/lib/docker"}


def bind(path, destination="/data"):
    return {"Type": "bind", "Source": path, "Destination": destination}


def volume(name, destination="/data"):
    return {"Type": "volume", "Name": name, "Destination": destination}


@pytest.fixture
def host(tmp_path, monkeypatch):
    root = tmp_path / "host"
    (root / "apps" / "demo").mkdir(parents=True)
    monkeypatch.setattr(storage, "_mount_points", lambda: [])
    monkeypatch.setattr(docker_service.settings, "host_root_dir", str(root))
    return root


def selection(item, key):
    return {key: item[key], "fingerprint": item["fingerprint"]}


def preview(client, root):
    return storage.compose_storage_preview(client, "demo", str(root))


def test_preview_deduplicates_mounts_shows_shared_usage_and_orphan_volume(host):
    (host / "apps" / "demo" / "shared").mkdir()
    (host / "apps" / "demo" / "mine").mkdir()
    (host / "alias").symlink_to("/apps/demo", target_is_directory=True)
    own = Container("demo-web", "demo", [
        volume("demo_data", "/one"), volume("demo_data", "/two"),
        bind("/apps/demo/shared"), bind("/apps/demo/mine"),
    ])
    other = Container("other", "other", [volume("demo_data"), bind("/alias/shared")])
    client = Client([own, other], [Volume("demo_data"), Volume("demo_orphan")])

    result = preview(client, host)
    assert [item["name"] for item in result["volumes"]] == ["demo_data", "demo_orphan"]
    assert len(result["volumes"][0]["mounts"]) == 2
    assert result["volumes"][0]["shared_by"] == ["other"]
    assert not result["volumes"][0]["removable"]
    assert result["volumes"][1]["removable"]
    binds = {item["path"]: item for item in result["binds"]}
    assert binds["/apps/demo/shared"]["shared_by"] == ["other"]
    assert not binds["/apps/demo/shared"]["removable"]
    assert binds["/apps/demo/mine"]["removable"]


def test_preview_lists_labelled_volume_without_containers(host):
    result = preview(Client(volumes=[Volume("demo_orphan")]), host)
    assert result["container_count"] == 0
    assert [item["name"] for item in result["volumes"]] == ["demo_orphan"]
    assert result["binds"] == []


def test_preview_protects_system_mounts_symlinks_and_mount_points(host, monkeypatch):
    (host / "apps" / "demo" / "real").mkdir()
    (host / "apps" / "demo" / "link").symlink_to("real")
    monkeypatch.setattr(storage, "_mount_points", lambda: [str(host / "apps" / "demo" / "real" / "nested")])
    client = Client([Container("demo", "demo", [
        bind("/apps/demo/real"), bind("/apps/demo/link"), bind("/var/lib/docker/volumes"), bind("/var/run/docker.sock"),
    ])])
    items = {item["path"]: item for item in preview(client, host)["binds"]}
    assert "挂载点" in items["/apps/demo/real"]["reason"]
    assert "符号链接" in items["/apps/demo/link"]["reason"]
    assert "不可删除" in items["/var/lib/docker/volumes"]["reason"]
    assert "不可删除" in items["/var/run/docker.sock"]["reason"]


def test_selection_rejects_unselected_nested_mount_and_preserves_manifest(host):
    (host / "apps" / "demo" / "child").mkdir()
    (host / "apps" / "demo" / "compose.yml").write_text("services: {}")
    client = Client([Container("demo", "demo", [bind("/apps/demo"), bind("/apps/demo/child")])])
    result = preview(client, host)
    parent, child = result["binds"]
    with pytest.raises(HTTPException, match="包含未选择"):
        storage.validate_storage_selection(result, [], [selection(parent, "path")])
    selected = storage.validate_storage_selection(result, [], [selection(parent, "path"), selection(child, "path")])
    with pytest.raises(HTTPException, match="包含部署清单"):
        storage.validate_preserved_manifests(selected["binds"], [{"host_path": "/apps/demo/compose.yml"}], str(host))


def test_selection_preserves_unavailable_nested_mount(host):
    client = Client([Container("demo", "demo", [bind("/apps/demo"), bind("/apps/demo/missing")])])
    result = preview(client, host)
    parent = next(item for item in result["binds"] if item["path"] == "/apps/demo")
    with pytest.raises(HTTPException, match="包含未选择"):
        storage.validate_storage_selection(result, [], [selection(parent, "path")])


def test_selective_project_deletion_keeps_unselected_data(host, monkeypatch):
    chosen = host / "apps" / "demo" / "chosen"
    kept = host / "apps" / "demo" / "kept"
    chosen.mkdir()
    kept.mkdir()
    (chosen / "content").write_text("delete")
    (kept / "content").write_text("keep")
    chosen_volume, kept_volume = Volume("chosen"), Volume("kept")
    client = Client([Container("demo", "demo", [bind("/apps/demo/chosen"), bind("/apps/demo/kept"), volume("chosen"), volume("kept")])], [chosen_volume, kept_volume])
    result = preview(client, host)
    selected_bind = next(item for item in result["binds"] if item["path"].endswith("chosen"))
    selected_volume = next(item for item in result["volumes"] if item["name"] == "chosen")
    monkeypatch.setattr(docker_service, "get_docker_client", lambda: client)
    monkeypatch.setattr(docker_service, "_compose_config_files_without_not_found", lambda project: [])
    monkeypatch.setattr(docker_service, "_forget_compose_project", lambda *args, **kwargs: None)

    def remove_containers(project):
        client.containers.rows = []
        return {"container_removed_count": 1, "network_removed_count": 0}

    monkeypatch.setattr(docker_service, "_remove_compose_project_labeled_resources", remove_containers)
    response = docker_service.remove_compose_project(
        "demo", False, [selection(selected_volume, "name")], [selection(selected_bind, "path")]
    )
    assert response["volumes_deleted"] == ["chosen"]
    assert response["binds_deleted"] == ["/apps/demo/chosen"]
    assert response["errors"] == []
    assert chosen_volume.removed and not kept_volume.removed
    assert not chosen.exists()
    assert (kept / "content").read_text() == "keep"


def test_forged_and_stale_selection_rejected_before_removing_project(host, monkeypatch):
    vol = Volume("demo_data")
    client = Client([Container("demo", "demo", [volume("demo_data")])], [vol])
    original = preview(client, host)["volumes"][0]
    monkeypatch.setattr(docker_service, "get_docker_client", lambda: client)
    monkeypatch.setattr(docker_service, "_compose_config_files_without_not_found", lambda project: [])
    calls = []
    monkeypatch.setattr(docker_service, "_remove_compose_project_labeled_resources", lambda project: calls.append(project))
    with pytest.raises(HTTPException, match="所选存储已变化"):
        docker_service.remove_compose_project("demo", volumes=[{"name": "forged", "fingerprint": original["fingerprint"]}])
    vol.attrs["CreatedAt"] = "2026-10-31T00:00:00Z"
    with pytest.raises(HTTPException, match="所选存储已变化"):
        docker_service.remove_compose_project("demo", volumes=[selection(original, "name")])
    assert calls == []


def test_deletion_reports_failures_and_new_container_usage(host):
    path = host / "apps" / "demo" / "data"
    path.mkdir()
    vol = Volume("demo_data")
    client = Client([Container("demo", "demo", [bind("/apps/demo/data"), volume("demo_data")])], [vol])
    result = preview(client, host)
    selected = storage.validate_storage_selection(
        result, [selection(result["volumes"][0], "name")], [selection(result["binds"][0], "path")]
    )
    vol.fail = True
    client.containers.rows = [Container("new-user", "other", [bind("/apps/demo/data")])]
    deleted = storage.delete_selected_storage(client, str(host), selected)
    assert len(deleted["errors"]) == 2
    assert "new-user" in deleted["errors"][1]["message"]
    assert path.exists()
    assert not vol.removed


def test_parent_mount_is_shared_and_new_parent_mount_blocks_deletion(host):
    path = host / "apps" / "demo" / "data"
    path.mkdir()
    own = Container("demo", "demo", [bind("/apps/demo/data")])
    parent = Container("other", "other", [bind("/apps/demo")])
    client = Client([own, parent])
    item = preview(client, host)["binds"][0]
    assert not item["removable"]
    assert item["covered_by"] == ["other"]
    client.containers.rows = [own]
    item = preview(client, host)["binds"][0]
    selected = storage.validate_storage_selection({"volumes": [], "binds": [item]}, [], [selection(item, "path")])
    client.containers.rows = [parent]
    result = storage.delete_selected_storage(client, str(host), selected)
    assert result["errors"] and path.exists()


def test_unreadable_external_bind_blocks_directory_deletion_but_not_volume_preview(host, monkeypatch):
    own = Container("demo", "demo", [bind("/apps/demo"), volume("owned")])
    other = Container("other", "other", [bind("/inaccessible/data")])
    client = Client([own, other], [Volume("owned")])
    real_resolve = storage._resolve_host_path

    def resolve(root, path):
        if path == "/inaccessible/data":
            raise PermissionError("denied")
        return real_resolve(root, path)

    monkeypatch.setattr(storage, "_resolve_host_path", resolve)
    result = preview(client, host)
    assert result["volumes"][0]["removable"]
    assert not result["binds"][0]["removable"]
    assert "无法检查" in result["binds"][0]["reason"]


def test_path_identity_change_does_not_delete_replacement(host):
    path = host / "apps" / "demo" / "data"
    path.mkdir()
    client = Client([Container("demo", "demo", [bind("/apps/demo/data")])])
    item = preview(client, host)["binds"][0]
    selected = storage.validate_storage_selection({"volumes": [], "binds": [item]}, [], [selection(item, "path")])
    path.rename(path.with_name("old"))
    path.mkdir()
    (path / "new").write_text("keep")
    client.containers.rows = []
    response = storage.delete_selected_storage(client, str(host), selected)
    assert response["errors"]
    assert (path / "new").read_text() == "keep"


def test_manifest_also_selected_as_bind_is_counted_once(host):
    manifest = host / "apps" / "demo" / "compose.yml"
    manifest.write_text("services: {}")
    client = Client([Container("demo", "demo", [bind("/apps/demo/compose.yml")])])
    result = preview(client, host)
    selected = storage.validate_storage_selection(result, [], [selection(result["binds"][0], "path")])
    client.containers.rows = []
    manifest.unlink()
    outcome = storage.delete_selected_storage(client, str(host), selected, [str(manifest)])
    assert outcome["errors"] == []
    assert outcome["binds_deleted"] == ["/apps/demo/compose.yml"]


def test_non_admin_cannot_delete_project_storage():
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(role="viewer")
    try:
        response = TestClient(app).request(
            "DELETE",
            "/api/docker/compose-projects/demo?target_scope=server:1",
            json={"binds": [{"path": "/apps/demo/data", "fingerprint": "a" * 64}]},
        )
        assert response.status_code == 403
    finally:
        app.dependency_overrides.pop(get_current_user, None)
