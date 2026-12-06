import pytest
from types import SimpleNamespace

from app.api import docker as docker_api


TARGET_SCOPE = "server:1"


@pytest.fixture
def docker_target_gate(monkeypatch):
    calls = []

    async def fake_gate(session, target_scope: str):
        calls.append((session, target_scope))
        return SimpleNamespace(id=1)

    monkeypatch.setattr(docker_api, "_ensure_local_docker_target", fake_gate)
    monkeypatch.setattr(docker_api.docker_service, "is_stackpilot_docker_project", lambda _project: False)
    return calls


class EmptyInstanceSession:
    async def scalar(self, _query):
        return None


@pytest.mark.anyio
async def test_container_runtime_action_requires_target_gate(monkeypatch, docker_target_gate):
    calls = []

    def fake_container_action(container_id: str, action: str):
        calls.append((container_id, action))
        return {"id": container_id, "name": "demo", "status": "exited"}

    monkeypatch.setattr(docker_api.docker_service, "container_action", fake_container_action)
    session = object()

    result = await docker_api.container_action(
        "abc123",
        docker_api.ContainerActionRequest(action="stop"),
        target_scope=TARGET_SCOPE,
        session=session,
    )

    assert result["status"] == "exited"
    assert calls == [("abc123", "stop")]
    assert docker_target_gate == [(session, TARGET_SCOPE)]


@pytest.mark.anyio
async def test_container_delete_requires_target_gate(monkeypatch, docker_target_gate):
    calls = []

    def fake_remove_container(container_id: str, force: bool = False):
        calls.append((container_id, force))
        return {"id": container_id, "removed": True}

    monkeypatch.setattr(docker_api.docker_service, "remove_container", fake_remove_container)
    session = object()

    result = await docker_api.remove_container(
        "abc123",
        docker_api.RemoveRequest(force=True),
        target_scope=TARGET_SCOPE,
        session=session,
    )

    assert result["removed"] is True
    assert calls == [("abc123", True)]
    assert docker_target_gate == [(session, TARGET_SCOPE)]


@pytest.mark.anyio
async def test_container_exec_requires_target_gate(monkeypatch, docker_target_gate):
    calls = []

    def fake_exec_in_container(container_id: str, command: str, workdir: str = "", user: str = ""):
        calls.append((container_id, command, workdir, user))
        return {"container_id": container_id, "exit_code": 0, "output": "ok"}

    monkeypatch.setattr(docker_api.docker_service, "exec_in_container", fake_exec_in_container)
    session = object()

    result = await docker_api.container_exec(
        "abc123",
        docker_api.ContainerExecRequest(command="whoami", workdir="/tmp", user="root"),
        target_scope=TARGET_SCOPE,
        session=session,
    )

    assert result["exit_code"] == 0
    assert calls == [("abc123", "whoami", "/tmp", "root")]
    assert docker_target_gate == [(session, TARGET_SCOPE)]


@pytest.mark.anyio
async def test_image_pull_requires_target_gate(monkeypatch, docker_target_gate):
    calls = []

    def fake_pull_image(image: str, registry_config_dir: str = ""):
        calls.append((image, registry_config_dir))
        return {"id": "sha256:demo", "tags": [image]}

    monkeypatch.setattr(docker_api.docker_service, "pull_image", fake_pull_image)
    session = object()

    result = await docker_api.pull_image(
        docker_api.PullImageRequest(image="nginx:latest"),
        target_scope=TARGET_SCOPE,
        session=session,
    )

    assert result["tags"] == ["nginx:latest"]
    assert calls == [("nginx:latest", "")]
    assert docker_target_gate == [(session, TARGET_SCOPE)]


@pytest.mark.anyio
async def test_image_delete_requires_target_gate(monkeypatch, docker_target_gate):
    calls = []

    def fake_remove_image(image_id: str, force: bool = False):
        calls.append((image_id, force))
        return {"id": image_id, "removed": True}

    monkeypatch.setattr(docker_api.docker_service, "remove_image", fake_remove_image)
    session = object()

    result = await docker_api.remove_image(
        "sha256:abc",
        docker_api.RemoveRequest(force=True),
        target_scope=TARGET_SCOPE,
        session=session,
    )

    assert result["removed"] is True
    assert calls == [("sha256:abc", True)]
    assert docker_target_gate == [(session, TARGET_SCOPE)]


@pytest.mark.anyio
async def test_batch_image_delete_requires_target_gate(monkeypatch, docker_target_gate):
    calls = []

    def fake_remove_images(image_ids: list[str], force: bool = False):
        calls.append((image_ids, force))
        return {"requested_count": 2, "removed_count": 2, "failed_count": 0}

    monkeypatch.setattr(docker_api.docker_service, "remove_images", fake_remove_images)
    session = object()

    result = await docker_api.remove_images(
        docker_api.BatchImageDeleteRequest(image_ids=["img1", "img2"], force=True),
        target_scope=TARGET_SCOPE,
        session=session,
    )

    assert result["removed_count"] == 2
    assert calls == [(["img1", "img2"], True)]
    assert docker_target_gate == [(session, TARGET_SCOPE)]


@pytest.mark.anyio
async def test_volume_delete_requires_target_gate(monkeypatch, docker_target_gate):
    calls = []

    def fake_remove_volume(volume_name: str, force: bool = False):
        calls.append((volume_name, force))
        return {"name": volume_name, "removed": True}

    monkeypatch.setattr(docker_api.docker_service, "remove_volume", fake_remove_volume)
    session = object()

    result = await docker_api.remove_volume(
        "demo-data",
        docker_api.RemoveRequest(force=False),
        target_scope=TARGET_SCOPE,
        session=session,
    )

    assert result["removed"] is True
    assert calls == [("demo-data", False)]
    assert docker_target_gate == [(session, TARGET_SCOPE)]


@pytest.mark.anyio
async def test_batch_volume_delete_requires_target_gate(monkeypatch, docker_target_gate):
    calls = []

    def fake_remove_volumes(volume_names: list[str], force: bool = False):
        calls.append((volume_names, force))
        return {"requested_count": 2, "removed_count": 2, "failed_count": 0}

    monkeypatch.setattr(docker_api.docker_service, "remove_volumes", fake_remove_volumes)
    session = object()

    result = await docker_api.remove_volumes(
        docker_api.BatchVolumeDeleteRequest(volume_names=["v1", "v2"], force=False),
        target_scope=TARGET_SCOPE,
        session=session,
    )

    assert result["removed_count"] == 2
    assert calls == [(["v1", "v2"], False)]
    assert docker_target_gate == [(session, TARGET_SCOPE)]


@pytest.mark.anyio
async def test_compose_runtime_action_requires_target_gate(monkeypatch, docker_target_gate):
    calls = []

    def fake_compose_project_action(project_name: str, action: str, config_path: str | None = None):
        calls.append((project_name, action, config_path))
        return {"project": project_name, "action": action, "exit_code": 0}

    monkeypatch.setattr(docker_api.docker_service, "compose_project_action", fake_compose_project_action)
    session = EmptyInstanceSession()

    result = await docker_api.compose_project_action(
        "demo",
        docker_api.ComposeActionRequest(action="down", config_path="/srv/demo/compose.yml"),
        target_scope=TARGET_SCOPE,
        session=session,
    )

    assert result["project"] == "demo"
    assert result["action"] == "down"
    assert calls == [("demo", "down", "/srv/demo/compose.yml")]
    assert docker_target_gate == [(session, TARGET_SCOPE)]


@pytest.mark.anyio
async def test_compose_update_requires_target_gate(monkeypatch, docker_target_gate):
    calls = []

    def fake_compose_project_update(project_name: str, config_path: str | None = None):
        calls.append((project_name, config_path))
        return {"project": project_name, "action": "up", "published": True}

    monkeypatch.setattr(docker_api.docker_service, "compose_project_update", fake_compose_project_update)
    session = EmptyInstanceSession()

    result = await docker_api.compose_project_update(
        "demo",
        docker_api.ComposeUpdateRequest(config_path="/srv/demo/compose.yml"),
        target_scope=TARGET_SCOPE,
        session=session,
    )

    assert result["published"] is True
    assert result["action"] == "up"
    assert calls == [("demo", "/srv/demo/compose.yml")]
    assert docker_target_gate == [(session, TARGET_SCOPE)]


@pytest.mark.anyio
async def test_compose_delete_requires_target_gate(monkeypatch, docker_target_gate):
    calls = []

    def fake_remove_compose_project(project_name: str, delete_manifest: bool = False, volumes=None, binds=None):
        calls.append((project_name, delete_manifest, volumes, binds))
        return {"project": project_name, "removed": True, "delete_manifest": delete_manifest}

    monkeypatch.setattr(docker_api.docker_service, "remove_compose_project", fake_remove_compose_project)
    session = EmptyInstanceSession()

    result = await docker_api.remove_compose_project(
        "demo",
        docker_api.ComposeDeleteRequest(delete_manifest=True),
        target_scope=TARGET_SCOPE,
        session=session,
    )

    assert result["removed"] is True
    assert calls == [("demo", True, [], [])]
    assert docker_target_gate == [(session, TARGET_SCOPE)]


@pytest.mark.anyio
async def test_compose_storage_and_selection_require_target_gate(monkeypatch, docker_target_gate):
    calls = []
    monkeypatch.setattr(docker_api.docker_service, "compose_project_storage", lambda project: {"project": project, "volumes": [], "binds": []})
    monkeypatch.setattr(
        docker_api.docker_service,
        "remove_compose_project",
        lambda project, delete_manifest, volumes, binds: calls.append((project, delete_manifest, volumes, binds)) or {"removed": True},
    )
    session = EmptyInstanceSession()
    result = await docker_api.compose_project_storage("demo", target_scope=TARGET_SCOPE, session=session)
    volume_selection = {"name": "demo_data", "fingerprint": "a" * 64}
    bind_selection = {"path": "/apps/demo", "fingerprint": "b" * 64}
    await docker_api.remove_compose_project(
        "demo",
        docker_api.ComposeDeleteRequest(volumes=[volume_selection], binds=[bind_selection]),
        target_scope=TARGET_SCOPE,
        session=session,
    )
    assert result["project"] == "demo"
    assert calls == [("demo", False, [volume_selection], [bind_selection])]
    assert docker_target_gate == [(session, TARGET_SCOPE), (session, TARGET_SCOPE)]


@pytest.mark.anyio
async def test_network_delete_requires_target_gate(monkeypatch, docker_target_gate):
    calls = []

    def fake_remove_network(network_id: str):
        calls.append(network_id)
        return {"id": network_id, "name": "demo_default", "removed": True}

    monkeypatch.setattr(docker_api.docker_service, "remove_network", fake_remove_network)
    session = object()

    result = await docker_api.remove_network("net123", target_scope=TARGET_SCOPE, session=session)

    assert result["removed"] is True
    assert calls == ["net123"]
    assert docker_target_gate == [(session, TARGET_SCOPE)]


@pytest.mark.anyio
async def test_batch_network_delete_requires_target_gate(monkeypatch, docker_target_gate):
    calls = []

    def fake_remove_networks(network_ids: list[str]):
        calls.append(network_ids)
        return {"requested_count": 2, "removed_count": 2, "failed_count": 0}

    monkeypatch.setattr(docker_api.docker_service, "remove_networks", fake_remove_networks)
    session = object()

    result = await docker_api.remove_networks(
        docker_api.BatchNetworkDeleteRequest(network_ids=["net1", "net2"]),
        target_scope=TARGET_SCOPE,
        session=session,
    )

    assert result["removed_count"] == 2
    assert calls == [["net1", "net2"]]
    assert docker_target_gate == [(session, TARGET_SCOPE)]
