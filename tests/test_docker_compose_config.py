import hashlib
from pathlib import Path

from fastapi import HTTPException
import pytest

from app.services import docker_service


VALID_COMPOSE = "services:\n  web:\n    image: nginx\n"
SAFE_PROJECT = "stackpilot-prod"
OTHER_PROJECT = "demo"


class _FakeImage:
    tags = ["demo:latest"]


class _FakeComposeContainer:
    id = "abc123"
    short_id = "abc123"
    name = "demo-web-1"
    status = "running"
    image = _FakeImage()

    def __init__(self, labels):
        self.attrs = {
            "Config": {"Image": "demo:latest", "Labels": labels},
            "State": {"Status": "running"},
            "NetworkSettings": {"Ports": {}},
            "Mounts": [],
        }


class _FakeContainers:
    def __init__(self, rows):
        self._rows = rows

    def list(self, all=True, filters=None):
        if not filters:
            return self._rows
        label = filters.get("label") if isinstance(filters, dict) else None
        if label and label.startswith("com.docker.compose.project="):
            expected = label.split("=", 1)[1]
            return [
                row
                for row in self._rows
                if row.attrs.get("Config", {}).get("Labels", {}).get("com.docker.compose.project") == expected
            ]
        return []


class _FakeClient:
    def __init__(self, rows):
        self.containers = _FakeContainers(rows)


def _prepare_project(tmp_path, monkeypatch, content: str = VALID_COMPOSE, project_name: str = SAFE_PROJECT):
    managed_dir = tmp_path / "apps"
    data_dir = tmp_path / "data"
    backup_dir = tmp_path / "backups"
    project_dir = managed_dir / project_name
    project_dir.mkdir(parents=True)
    compose_path = project_dir / "compose.yml"
    compose_path.write_bytes(content.encode("utf-8"))
    monkeypatch.setattr(docker_service.settings, "data_dir", str(data_dir))
    monkeypatch.setattr(docker_service.settings, "managed_apps_dir", str(managed_dir))
    monkeypatch.setattr(docker_service.settings, "backup_dir", str(backup_dir))
    return compose_path


def test_compose_change_plan_rejects_unchanged_config(tmp_path, monkeypatch):
    _prepare_project(tmp_path, monkeypatch)

    with pytest.raises(HTTPException) as exc:
        docker_service.compose_config_change_plan(SAFE_PROJECT, VALID_COMPOSE)

    assert exc.value.status_code == 409
    assert "配置未变更" in str(exc.value.detail)


def test_compose_change_plan_rejects_trailing_newline_only_diff(tmp_path, monkeypatch):
    _prepare_project(tmp_path, monkeypatch, "services:\n  web:\n    image: nginx")

    with pytest.raises(HTTPException) as exc:
        docker_service.compose_config_change_plan(SAFE_PROJECT, "services:\n  web:\n    image: nginx\n\n")

    assert exc.value.status_code == 409
    assert "配置未变更" in str(exc.value.detail)


def test_compose_change_plan_rejects_line_ending_only_diff(tmp_path, monkeypatch):
    _prepare_project(tmp_path, monkeypatch, "services:\r\n  web:\r\n    image: nginx\r\n")

    with pytest.raises(HTTPException) as exc:
        docker_service.compose_config_change_plan(SAFE_PROJECT, VALID_COMPOSE)

    assert exc.value.status_code == 409
    assert "配置未变更" in str(exc.value.detail)


def test_compose_change_plan_accepts_service_change(tmp_path, monkeypatch):
    _prepare_project(tmp_path, monkeypatch)

    plan = docker_service.compose_config_change_plan(SAFE_PROJECT, "services:\n  web:\n    image: nginx\n  worker:\n    image: redis\n")

    assert plan["diff_summary"]["changed"] is True
    assert plan["validation"]["service_count"] == 2
    assert len(plan["baseline_sha256"]) == 64
    assert len(plan["content_sha256"]) == 64


def test_compose_change_plan_accepts_other_writable_project(tmp_path, monkeypatch):
    _prepare_project(tmp_path, monkeypatch, project_name=OTHER_PROJECT)

    plan = docker_service.compose_config_change_plan(OTHER_PROJECT, "services:\n  web:\n    image: nginx:alpine\n")

    assert plan["project"] == OTHER_PROJECT
    assert plan["diff_summary"]["changed"] is True


def test_save_compose_accepts_other_writable_project(tmp_path, monkeypatch):
    compose_path = _prepare_project(tmp_path, monkeypatch, project_name=OTHER_PROJECT)
    baseline = hashlib.sha256(VALID_COMPOSE.encode("utf-8")).hexdigest()
    updated = "services:\n  web:\n    image: nginx:alpine\n"

    result = docker_service.save_compose_project_config(OTHER_PROJECT, updated, baseline)

    assert result["project"] == OTHER_PROJECT
    assert compose_path.read_text(encoding="utf-8") == updated


def test_compose_change_plan_rejects_config_without_services(tmp_path, monkeypatch):
    _prepare_project(tmp_path, monkeypatch)

    with pytest.raises(HTTPException) as exc:
        docker_service.compose_config_change_plan(SAFE_PROJECT, "version: '3'\n")

    assert exc.value.status_code == 409
    assert "缺少 services 配置段" in str(exc.value.detail)


def test_save_compose_rejects_baseline_drift(tmp_path, monkeypatch):
    compose_path = _prepare_project(tmp_path, monkeypatch)
    updated = "services:\n  web:\n    image: nginx:alpine\n"
    plan = docker_service.compose_config_change_plan(SAFE_PROJECT, updated)
    drifted = "services:\n  web:\n    image: redis\n".encode("utf-8")
    compose_path.write_bytes(drifted)

    with pytest.raises(HTTPException) as exc:
        docker_service.save_compose_project_config(SAFE_PROJECT, updated, plan["baseline_sha256"])

    assert exc.value.status_code == 409
    assert "重新加载配置后再保存" in str(exc.value.detail)
    assert compose_path.read_bytes() == drifted


def test_save_compose_writes_lf_bytes_and_exact_backup(tmp_path, monkeypatch):
    original = VALID_COMPOSE.encode("utf-8")
    compose_path = _prepare_project(tmp_path, monkeypatch)
    updated = "services:\n  web:\n    image: nginx:alpine\n"
    updated_bytes = updated.encode("utf-8")
    plan = docker_service.compose_config_change_plan(SAFE_PROJECT, updated)

    result = docker_service.save_compose_project_config(SAFE_PROJECT, updated, plan["baseline_sha256"])

    assert compose_path.read_bytes() == updated_bytes
    assert Path(result["backup_path"]).read_bytes() == original
    assert result["content_sha256"] == hashlib.sha256(updated_bytes).hexdigest()
    assert result["content_sha256"] == plan["content_sha256"]


def test_save_compose_writes_crlf_bytes_without_extra_carriage_returns(tmp_path, monkeypatch):
    original = "services:\r\n  web:\r\n    image: nginx\r\n"
    compose_path = _prepare_project(tmp_path, monkeypatch, original)
    updated = "services:\r\n  web:\r\n    image: nginx:alpine\r\n"
    updated_bytes = updated.encode("utf-8")
    plan = docker_service.compose_config_change_plan(SAFE_PROJECT, updated)

    result = docker_service.save_compose_project_config(SAFE_PROJECT, updated, plan["baseline_sha256"])

    assert b"\r\r\n" not in compose_path.read_bytes()
    assert compose_path.read_bytes() == updated_bytes
    assert Path(result["backup_path"]).read_bytes() == original.encode("utf-8")
    assert result["content_sha256"] == hashlib.sha256(updated_bytes).hexdigest()


def test_compose_files_map_docker_label_path_through_host_root(tmp_path, monkeypatch):
    host_root = tmp_path / "host-root"
    compose_path = host_root / "srv" / "demo" / "docker-compose.yml"
    compose_path.parent.mkdir(parents=True)
    compose_path.write_bytes(VALID_COMPOSE.encode("utf-8"))
    labels = {
        "com.docker.compose.project": SAFE_PROJECT,
        "com.docker.compose.service": "web",
        "com.docker.compose.project.config_files": "/srv/demo/docker-compose.yml",
        "com.docker.compose.project.working_dir": "/srv/demo",
    }
    monkeypatch.setattr(docker_service, "get_docker_client", lambda: _FakeClient([_FakeComposeContainer(labels)]))
    monkeypatch.setattr(docker_service.settings, "host_root_dir", str(host_root))
    monkeypatch.setattr(docker_service.settings, "compose_host_write_enabled", True)

    files = docker_service.compose_project_files(SAFE_PROJECT)
    config = docker_service.compose_project_config(SAFE_PROJECT, "/srv/demo/docker-compose.yml")

    assert files[0]["host_path"] == "/srv/demo/docker-compose.yml"
    assert files[0]["container_path"] == str(compose_path)
    assert files[0]["editable"] is True
    assert config["content"] == VALID_COMPOSE


def test_list_compose_projects_includes_managed_project_without_containers(tmp_path, monkeypatch):
    managed_dir = tmp_path / "apps"
    data_dir = tmp_path / "data"
    compose_path = managed_dir / SAFE_PROJECT / "compose.yml"
    compose_path.parent.mkdir(parents=True)
    compose_path.write_text("services:\n  web:\n    image: nginx\n  worker:\n    image: redis\n", encoding="utf-8")
    monkeypatch.setattr(docker_service, "get_docker_client", lambda: _FakeClient([]))
    monkeypatch.setattr(docker_service.settings, "data_dir", str(data_dir))
    monkeypatch.setattr(docker_service.settings, "managed_apps_dir", str(managed_dir))

    projects = docker_service.list_compose_projects()

    project = next(item for item in projects if item["name"] == SAFE_PROJECT)
    assert project["services"] == ["web", "worker"]
    assert project["container_count"] == 0
    assert project["running_count"] == 0
    assert project["config_available"] is True
    assert project["config_file_count"] == 1


def test_list_compose_projects_remembers_label_config_for_after_down(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    host_root = tmp_path / "host-root"
    compose_path = host_root / "srv" / "demo" / "docker-compose.yml"
    compose_path.parent.mkdir(parents=True)
    compose_path.write_text(VALID_COMPOSE, encoding="utf-8")
    labels = {
        "com.docker.compose.project": SAFE_PROJECT,
        "com.docker.compose.service": "web",
        "com.docker.compose.project.config_files": "/srv/demo/docker-compose.yml",
        "com.docker.compose.project.working_dir": "/srv/demo",
    }
    monkeypatch.setattr(docker_service.settings, "data_dir", str(data_dir))
    monkeypatch.setattr(docker_service.settings, "host_root_dir", str(host_root))
    monkeypatch.setattr(docker_service, "get_docker_client", lambda: _FakeClient([_FakeComposeContainer(labels)]))

    docker_service.list_compose_projects()
    monkeypatch.setattr(docker_service, "get_docker_client", lambda: _FakeClient([]))

    projects = docker_service.list_compose_projects()

    project = next(item for item in projects if item["name"] == SAFE_PROJECT)
    assert project["services"] == ["web"]
    assert project["container_count"] == 0
    assert project["config_available"] is True
    assert docker_service.compose_project_files(SAFE_PROJECT)[0]["host_path"] == "/srv/demo/docker-compose.yml"


def test_remove_compose_project_uses_down_without_volumes(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    compose_path = _prepare_project(tmp_path, monkeypatch)
    calls = []

    class FakeCompletedProcess:
        returncode = 0
        stdout = "removed"
        stderr = ""

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return FakeCompletedProcess()

    monkeypatch.setattr(docker_service.settings, "data_dir", str(data_dir))
    monkeypatch.setattr(docker_service, "get_docker_client", lambda: _FakeClient([]))
    monkeypatch.setattr(docker_service.shutil, "which", lambda command: "/usr/bin/docker" if command == "docker" else None)
    monkeypatch.setattr(docker_service.subprocess, "run", fake_run)

    result = docker_service.remove_compose_project(SAFE_PROJECT)

    delete_command = calls[1][0]
    assert delete_command == ["docker", "compose", "-p", SAFE_PROJECT, "-f", str(compose_path), "down", "--remove-orphans"]
    assert "-v" not in delete_command
    assert "--volumes" not in delete_command
    assert result["data_removed"] is False
    assert result["manifest_deleted"] is False


def test_remove_compose_project_hides_preserved_manifest_from_catalog(tmp_path, monkeypatch):
    compose_path = _prepare_project(tmp_path, monkeypatch)
    calls = []

    class FakeCompletedProcess:
        returncode = 0
        stdout = "removed"
        stderr = ""

    monkeypatch.setattr(docker_service, "get_docker_client", lambda: _FakeClient([]))
    monkeypatch.setattr(docker_service.shutil, "which", lambda command: "/usr/bin/docker" if command == "docker" else None)
    monkeypatch.setattr(docker_service.subprocess, "run", lambda command, **kwargs: calls.append((command, kwargs)) or FakeCompletedProcess())

    result = docker_service.remove_compose_project(SAFE_PROJECT)
    projects = docker_service.list_compose_projects()

    assert result["removed"] is True
    assert compose_path.exists()
    assert SAFE_PROJECT not in {item["name"] for item in projects}


def test_remove_compose_project_deletes_manifest_file_only(tmp_path, monkeypatch):
    compose_path = _prepare_project(tmp_path, monkeypatch)
    data_file = compose_path.parent / "data.sqlite"
    data_file.write_text("keep", encoding="utf-8")

    class FakeCompletedProcess:
        returncode = 0
        stdout = "removed"
        stderr = ""

    monkeypatch.setattr(docker_service, "get_docker_client", lambda: _FakeClient([]))
    monkeypatch.setattr(docker_service.shutil, "which", lambda command: "/usr/bin/docker" if command == "docker" else None)
    monkeypatch.setattr(docker_service.subprocess, "run", lambda command, **kwargs: FakeCompletedProcess())

    result = docker_service.remove_compose_project(SAFE_PROJECT, delete_manifest=True)

    assert result["manifest_deleted"] is True
    assert result["manifest_paths"] == [str(compose_path)]
    assert not compose_path.exists()
    assert compose_path.parent.exists()
    assert data_file.read_text(encoding="utf-8") == "keep"


def test_compose_file_status_reports_permission_denied(tmp_path, monkeypatch):
    host_root = tmp_path / "host-root"
    compose_path = host_root / "srv" / "demo" / "docker-compose.yml"
    compose_path.parent.mkdir(parents=True)
    compose_path.write_bytes(VALID_COMPOSE.encode("utf-8"))
    monkeypatch.setattr(docker_service.settings, "host_root_dir", str(host_root))
    monkeypatch.setattr(docker_service.settings, "compose_host_write_enabled", True)
    monkeypatch.setattr(docker_service.os, "access", lambda path, mode: False)

    record = docker_service._compose_file_record(SAFE_PROJECT, "/srv/demo/docker-compose.yml", "docker_label", True)

    assert record["exists"] is True
    assert record["readable"] is False
    assert record["editable"] is False
    assert record["status"] == "permission_denied"
    assert record["status_label"] == "无权限"
    assert "没有读取权限" in record["readonly_reason"]


def test_compose_file_status_requires_file_write_permission(tmp_path, monkeypatch):
    host_root = tmp_path / "host-root"
    compose_path = host_root / "srv" / "demo" / "docker-compose.yml"
    compose_path.parent.mkdir(parents=True)
    compose_path.write_bytes(VALID_COMPOSE.encode("utf-8"))
    monkeypatch.setattr(docker_service.settings, "host_root_dir", str(host_root))
    monkeypatch.setattr(docker_service.settings, "compose_host_write_enabled", True)
    monkeypatch.setattr(docker_service.os, "access", lambda path, mode: mode == docker_service.os.R_OK)

    record = docker_service._compose_file_record(SAFE_PROJECT, "/srv/demo/docker-compose.yml", "docker_label", True)

    assert record["readable"] is True
    assert record["writable"] is False
    assert record["editable"] is False
    assert record["status"] == "readable"
    assert record["status_label"] == "只读"
    assert "只读" in record["readonly_reason"]


def test_compose_file_status_reports_missing_path(tmp_path, monkeypatch):
    host_root = tmp_path / "host-root"
    monkeypatch.setattr(docker_service.settings, "host_root_dir", str(host_root))
    monkeypatch.setattr(docker_service.settings, "compose_host_write_enabled", True)

    record = docker_service._compose_file_record(SAFE_PROJECT, "/srv/demo/docker-compose.yml", "docker_label", True)

    assert record["exists"] is False
    assert record["readable"] is False
    assert record["editable"] is False
    assert record["status"] == "missing"
    assert record["status_label"] == "路径缺失"
    assert "路径不存在" in record["readonly_reason"]


def test_save_compose_uses_selected_label_file_and_backup(tmp_path, monkeypatch):
    host_root = tmp_path / "host-root"
    backup_dir = tmp_path / "backups"
    compose_path = host_root / "srv" / "demo" / "docker-compose.yml"
    compose_path.parent.mkdir(parents=True)
    compose_path.write_bytes(VALID_COMPOSE.encode("utf-8"))
    labels = {
        "com.docker.compose.project": SAFE_PROJECT,
        "com.docker.compose.service": "web",
        "com.docker.compose.project.config_files": "/srv/demo/docker-compose.yml",
    }
    updated = "services:\n  web:\n    image: nginx:alpine\n"
    monkeypatch.setattr(docker_service, "get_docker_client", lambda: _FakeClient([_FakeComposeContainer(labels)]))
    monkeypatch.setattr(docker_service.settings, "host_root_dir", str(host_root))
    monkeypatch.setattr(docker_service.settings, "backup_dir", str(backup_dir))
    monkeypatch.setattr(docker_service.settings, "compose_host_write_enabled", True)

    plan = docker_service.compose_config_change_plan(SAFE_PROJECT, updated, "/srv/demo/docker-compose.yml")
    result = docker_service.save_compose_project_config(SAFE_PROJECT, updated, plan["baseline_sha256"], "/srv/demo/docker-compose.yml")

    assert compose_path.read_text(encoding="utf-8") == updated
    assert result["host_path"] == "/srv/demo/docker-compose.yml"
    assert Path(result["backup_path"]).read_text(encoding="utf-8") == VALID_COMPOSE


def test_compose_update_plan_is_executable(tmp_path, monkeypatch):
    _prepare_project(tmp_path, monkeypatch)
    labels = {
        "com.docker.compose.project": SAFE_PROJECT,
        "com.docker.compose.service": "web",
    }
    monkeypatch.setattr(docker_service, "get_docker_client", lambda: _FakeClient([_FakeComposeContainer(labels)]))

    plan = docker_service.compose_project_update_plan(SAFE_PROJECT)

    assert plan["executable"] is True
    assert plan["steps"][-1] == "发布项目服务"
    assert plan["services"][0]["service"] == "web"


def test_compose_project_update_runs_up_with_selected_config(tmp_path, monkeypatch):
    compose_path = _prepare_project(tmp_path, monkeypatch)
    calls = []

    class FakeCompletedProcess:
        returncode = 0
        stdout = "ok"
        stderr = ""

    monkeypatch.setattr(docker_service, "get_docker_client", lambda: _FakeClient([]))
    monkeypatch.setattr(docker_service.shutil, "which", lambda command: "/usr/bin/docker" if command == "docker" else None)
    monkeypatch.setattr(docker_service.subprocess, "run", lambda command, **kwargs: calls.append((command, kwargs)) or FakeCompletedProcess())

    result = docker_service.compose_project_update(SAFE_PROJECT, str(compose_path))

    assert result["published"] is True
    assert result["action"] == "up"
    assert calls[0][0] == ["docker", "compose", "version"]
    assert calls[1][0] == ["docker", "compose", "-p", SAFE_PROJECT, "-f", str(compose_path), "up", "-d"]
    assert calls[1][1]["cwd"] == str(compose_path.parent)
