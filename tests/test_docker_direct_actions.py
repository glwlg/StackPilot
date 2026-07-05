import pytest

from app.api import docker as docker_api


@pytest.mark.anyio
async def test_container_runtime_action_executes_directly(monkeypatch):
    calls = []

    def fake_container_action(container_id: str, action: str):
        calls.append((container_id, action))
        return {"id": container_id, "name": "demo", "status": "exited"}

    monkeypatch.setattr(docker_api.docker_service, "container_action", fake_container_action)

    result = await docker_api.container_action("abc123", docker_api.ContainerActionRequest(action="stop"))

    assert result["status"] == "exited"
    assert calls == [("abc123", "stop")]


@pytest.mark.anyio
async def test_container_delete_executes_directly(monkeypatch):
    calls = []

    def fake_remove_container(container_id: str, force: bool = False):
        calls.append((container_id, force))
        return {"id": container_id, "removed": True}

    monkeypatch.setattr(docker_api.docker_service, "remove_container", fake_remove_container)

    result = await docker_api.remove_container("abc123", docker_api.RemoveRequest(force=True))

    assert result["removed"] is True
    assert calls == [("abc123", True)]


@pytest.mark.anyio
async def test_container_exec_executes_directly(monkeypatch):
    calls = []

    def fake_exec_in_container(container_id: str, command: str, workdir: str = "", user: str = ""):
        calls.append((container_id, command, workdir, user))
        return {"container_id": container_id, "exit_code": 0, "output": "ok"}

    monkeypatch.setattr(docker_api.docker_service, "exec_in_container", fake_exec_in_container)

    result = await docker_api.container_exec(
        "abc123",
        docker_api.ContainerExecRequest(command="whoami", workdir="/tmp", user="root"),
    )

    assert result["exit_code"] == 0
    assert calls == [("abc123", "whoami", "/tmp", "root")]


@pytest.mark.anyio
async def test_image_pull_executes_directly(monkeypatch):
    calls = []

    def fake_pull_image(image: str):
        calls.append(image)
        return {"id": "sha256:demo", "tags": [image]}

    monkeypatch.setattr(docker_api.docker_service, "pull_image", fake_pull_image)

    result = await docker_api.pull_image(docker_api.PullImageRequest(image="nginx:latest"))

    assert result["tags"] == ["nginx:latest"]
    assert calls == ["nginx:latest"]


@pytest.mark.anyio
async def test_image_delete_executes_directly(monkeypatch):
    calls = []

    def fake_remove_image(image_id: str, force: bool = False):
        calls.append((image_id, force))
        return {"id": image_id, "removed": True}

    monkeypatch.setattr(docker_api.docker_service, "remove_image", fake_remove_image)

    result = await docker_api.remove_image("sha256:abc", docker_api.RemoveRequest(force=True))

    assert result["removed"] is True
    assert calls == [("sha256:abc", True)]


@pytest.mark.anyio
async def test_batch_image_delete_executes_directly(monkeypatch):
    calls = []

    def fake_remove_images(image_ids: list[str], force: bool = False):
        calls.append((image_ids, force))
        return {"requested_count": 2, "removed_count": 2, "failed_count": 0}

    monkeypatch.setattr(docker_api.docker_service, "remove_images", fake_remove_images)

    result = await docker_api.remove_images(docker_api.BatchImageDeleteRequest(image_ids=["img1", "img2"], force=True))

    assert result["removed_count"] == 2
    assert calls == [(["img1", "img2"], True)]


@pytest.mark.anyio
async def test_volume_delete_executes_directly(monkeypatch):
    calls = []

    def fake_remove_volume(volume_name: str, force: bool = False):
        calls.append((volume_name, force))
        return {"name": volume_name, "removed": True}

    monkeypatch.setattr(docker_api.docker_service, "remove_volume", fake_remove_volume)

    result = await docker_api.remove_volume("demo-data", docker_api.RemoveRequest(force=False))

    assert result["removed"] is True
    assert calls == [("demo-data", False)]


@pytest.mark.anyio
async def test_batch_volume_delete_executes_directly(monkeypatch):
    calls = []

    def fake_remove_volumes(volume_names: list[str], force: bool = False):
        calls.append((volume_names, force))
        return {"requested_count": 2, "removed_count": 2, "failed_count": 0}

    monkeypatch.setattr(docker_api.docker_service, "remove_volumes", fake_remove_volumes)

    result = await docker_api.remove_volumes(docker_api.BatchVolumeDeleteRequest(volume_names=["v1", "v2"], force=False))

    assert result["removed_count"] == 2
    assert calls == [(["v1", "v2"], False)]


@pytest.mark.anyio
async def test_compose_runtime_action_executes_directly(monkeypatch):
    calls = []

    def fake_compose_project_action(project_name: str, action: str):
        calls.append((project_name, action))
        return {"project": project_name, "action": action, "exit_code": 0}

    monkeypatch.setattr(docker_api.docker_service, "compose_project_action", fake_compose_project_action)

    result = await docker_api.compose_project_action("demo", docker_api.ComposeActionRequest(action="down"))

    assert result["project"] == "demo"
    assert result["action"] == "down"
    assert calls == [("demo", "down")]


@pytest.mark.anyio
async def test_compose_delete_executes_directly(monkeypatch):
    calls = []

    def fake_remove_compose_project(project_name: str, delete_manifest: bool = False):
        calls.append((project_name, delete_manifest))
        return {"project": project_name, "removed": True, "delete_manifest": delete_manifest}

    monkeypatch.setattr(docker_api.docker_service, "remove_compose_project", fake_remove_compose_project)

    result = await docker_api.remove_compose_project(
        "demo",
        docker_api.ComposeDeleteRequest(delete_manifest=True),
    )

    assert result["removed"] is True
    assert calls == [("demo", True)]


@pytest.mark.anyio
async def test_network_delete_executes_directly(monkeypatch):
    calls = []

    def fake_remove_network(network_id: str):
        calls.append(network_id)
        return {"id": network_id, "name": "demo_default", "removed": True}

    monkeypatch.setattr(docker_api.docker_service, "remove_network", fake_remove_network)

    result = await docker_api.remove_network("net123")

    assert result["removed"] is True
    assert calls == ["net123"]


@pytest.mark.anyio
async def test_batch_network_delete_executes_directly(monkeypatch):
    calls = []

    def fake_remove_networks(network_ids: list[str]):
        calls.append(network_ids)
        return {"requested_count": 2, "removed_count": 2, "failed_count": 0}

    monkeypatch.setattr(docker_api.docker_service, "remove_networks", fake_remove_networks)

    result = await docker_api.remove_networks(docker_api.BatchNetworkDeleteRequest(network_ids=["net1", "net2"]))

    assert result["removed_count"] == 2
    assert calls == [["net1", "net2"]]
