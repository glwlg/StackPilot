import base64
import json
from types import SimpleNamespace

import pytest
import httpx
from docker.errors import NotFound
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import marketplace as marketplace_api
from app.api.marketplace import serialize_operation
from app.core.database import Base, get_session
from app.core.deps import get_current_user
from app.main import app
from app.models import AppInstance, OpsTask, Server
from app.services import app_market, docker_service
from app.services.app_market import (
    APP_TEMPLATES,
    BUILTIN_APP_SOURCE,
    BUILTIN_APP_SOURCE_PATH,
    COMMON_APP_TEMPLATES,
    get_template,
    load_app_template_source,
    template_install_enabled,
)


REQUIRED_TEMPLATE_FIELDS = {
    "key",
    "name",
    "category",
    "description",
    "image",
    "version",
    "default_port",
    "container_port",
    "risk_level",
    "capabilities",
    "volumes",
    "install_enabled",
}


def test_uptime_kuma_template_exists():
    template = get_template("uptime-kuma")
    assert template["name"] == "Uptime Kuma"
    assert template["default_port"] == 32101
    assert template["install_enabled"] is True


def test_market_contains_101_new_installable_common_templates():
    assert len(COMMON_APP_TEMPLATES) == 101
    assert len(APP_TEMPLATES) == 103
    assert all(template["install_enabled"] is True for template in COMMON_APP_TEMPLATES)


def test_builtin_templates_are_loaded_from_manifest_file():
    assert BUILTIN_APP_SOURCE_PATH.exists()
    assert BUILTIN_APP_SOURCE["source"]["key"] == "builtin"
    assert BUILTIN_APP_SOURCE["source"]["type"] == "local"
    assert load_app_template_source(BUILTIN_APP_SOURCE_PATH)["templates"] == APP_TEMPLATES


def test_builtin_template_keys_are_unique():
    keys = [template["key"] for template in APP_TEMPLATES]
    assert len(keys) == len(set(keys))


def test_builtin_template_fields_are_complete():
    for template in APP_TEMPLATES:
        assert REQUIRED_TEMPLATE_FIELDS <= set(template), template["key"]
        assert str(template["key"]).strip()
        assert str(template["name"]).strip()
        assert str(template["category"]).strip()
        assert str(template["description"]).strip()
        assert str(template["image"]).strip()
        assert str(template["version"]).strip()
        assert 1024 <= int(template["default_port"]) <= 65535
        assert 1 <= int(template["container_port"]) <= 65535
        assert template["risk_level"] in {"low", "medium", "high"}
        assert isinstance(template["capabilities"], list)
        assert template["capabilities"], template["key"]
        assert isinstance(template["volumes"], list)
        assert isinstance(template["install_enabled"], bool)


def test_builtin_template_default_ports_are_unique():
    ports = [template["default_port"] for template in APP_TEMPLATES]
    assert len(ports) == len(set(ports))


def test_install_enabled_must_be_explicit_true():
    assert template_install_enabled({"install_enabled": True}) is True
    assert template_install_enabled({"install_enabled": False}) is False
    assert template_install_enabled({}) is False
    assert get_template("glances")["install_enabled"] is True


def test_marketplace_operation_serialization_includes_launchpad_fields():
    task = OpsTask(
        id=7,
        server_id=1,
        source="marketplace",
        title="安装 Glances",
        task_type="app_install",
        status="running",
        risk_level="medium",
        plan=[{"label": "拉取镜像", "status": "pending", "detail": ""}],
        steps=[{"label": "检查端口", "status": "done", "detail": "通过"}],
        confirmations=[],
        result={},
    )

    payload = serialize_operation(task)

    assert payload["source"] == "marketplace"
    assert payload["task_type"] == "app_install"
    assert payload["plan"] == task.plan
    assert payload["steps"] == task.steps


def test_glances_template_starts_in_web_mode():
    template = get_template("glances")
    assert template["environment"]["GLANCES_OPT"] == "-w"


def test_vaultwarden_template_uses_current_release_and_version_replaces_only_the_tag():
    template = get_template("vaultwarden")

    assert template["image"] == "vaultwarden/server:1.37.0"
    assert template["version"] == "1.37.0"
    assert app_market._image_with_version("registry.example:5000/vaultwarden/server:1.31.0", "1.37.0") == "registry.example:5000/vaultwarden/server:1.37.0"


def test_speedtest_tracker_template_generates_laravel_app_key():
    template = get_template("speedtest-tracker")

    first = app_market._template_environment(template)["APP_KEY"]
    second = app_market._template_environment(template)["APP_KEY"]

    assert first.startswith("base64:")
    assert second.startswith("base64:")
    assert first != second
    assert len(base64.b64decode(first.removeprefix("base64:"), validate=True)) == 32


def test_bitwarden_template_requires_official_installation_credentials():
    template = get_template("bitwarden")

    assert template["image"] == "ghcr.io/bitwarden/lite:2026.7.0"
    assert template["environment"] == {"BW_DB_PROVIDER": "sqlite", "BW_DB_FILE": "/etc/bitwarden/bitwarden.db"}
    assert [field["key"] for field in template["environment_fields"]] == ["BW_DOMAIN", "BW_INSTALLATION_ID", "BW_INSTALLATION_KEY"]
    with pytest.raises(HTTPException, match="访问域名"):
        app_market._install_environment(template, {})


def test_manifest_loader_rejects_templates_without_install_enabled(tmp_path):
    manifest_path = tmp_path / "source.json"
    manifest_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "source": {"key": "external", "name": "External", "type": "remote"},
                "templates": [
                    {
                        "key": "example",
                        "name": "Example",
                        "category": "测试",
                        "description": "测试应用模板。",
                        "image": "example/app:latest",
                        "version": "latest",
                        "default_port": 33000,
                        "container_port": 80,
                        "risk_level": "medium",
                        "capabilities": ["测试"],
                        "volumes": [],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(RuntimeError, match="install_enabled"):
        load_app_template_source(manifest_path)


@pytest.mark.asyncio
async def test_disabled_template_install_and_recommendation_are_rejected_before_docker(monkeypatch):
    async def disabled_template(*args, **kwargs):
        return {
            "key": "disabled-example",
            "name": "Disabled Example",
            "category": "测试",
            "description": "测试应用模板。",
            "image": "example/app:latest",
            "version": "latest",
            "default_port": 33000,
            "container_port": 80,
            "risk_level": "medium",
            "capabilities": ["测试"],
            "volumes": [],
            "install_enabled": False,
        }

    def fail_if_reached(*args, **kwargs):
        raise AssertionError("Docker checks should not run for disabled templates")

    monkeypatch.setattr(app_market, "get_template", disabled_template)
    monkeypatch.setattr(app_market, "next_available_port", fail_if_reached)
    monkeypatch.setattr(app_market, "port_is_allocated", fail_if_reached)

    with pytest.raises(HTTPException) as recommendation_error:
        await app_market.install_recommendation(None, "disabled-example")  # type: ignore[arg-type]
    assert recommendation_error.value.status_code == 400
    assert recommendation_error.value.detail == "该应用当前不可安装"

    with pytest.raises(HTTPException) as install_error:
        await app_market.install_app(None, server_id=1, app_key="disabled-example", name="", host_port=33000)  # type: ignore[arg-type]
    assert install_error.value.status_code == 400
    assert install_error.value.detail == "该应用当前不可安装"


@pytest.mark.asyncio
async def test_queue_app_install_creates_background_operation_without_docker(monkeypatch):
    async def enabled_template(*_args, **_kwargs):
        return {
            "key": "glances",
            "name": "Glances",
            "category": "监控",
            "description": "资源观察工具。",
            "image": "nicolargo/glances:4.3.0.8-full",
            "version": "4.3",
            "default_port": 32108,
            "container_port": 61208,
            "risk_level": "medium",
            "capabilities": ["资源监控"],
            "volumes": [],
            "install_enabled": True,
        }

    def fail_if_reached(*_args, **_kwargs):
        raise AssertionError("Queueing should not touch Docker")

    monkeypatch.setattr(app_market, "get_template", enabled_template)
    monkeypatch.setattr(app_market, "get_docker_client", fail_if_reached)
    monkeypatch.setattr(app_market, "port_is_allocated", fail_if_reached)

    result = await app_market.queue_app_install(FakeSession(), server_id=1, app_key="glances", name="Glances", host_port=32108)  # type: ignore[arg-type]

    task = result["task"]
    assert task.status == "queued"
    assert task.server_id == 1
    assert task.task_type == "app_install"
    assert task.result["app_key"] == "glances"
    assert task.result["host_port"] == 32108


class FakeSession:
    def __init__(self):
        self.added = []
        self.deleted = []

    async def scalar(self, *_args, **_kwargs):
        return None

    def add(self, item):
        self.added.append(item)

    async def flush(self):
        return None

    async def refresh(self, item):
        if getattr(item, "id", None) is None:
            item.id = len(self.added)

    async def delete(self, item):
        self.deleted.append(item)


class FakeContainer:
    name = "stackpilot-app-glances-app"
    id = "test-container"

    def __init__(self):
        self.removed = False
        self.attrs = {"Config": {"Labels": {
            "stackpilot.managed": "true",
            "stackpilot.app_key": "glances",
            "com.docker.compose.project": "stackpilot-app-glances",
        }}}

    def remove(self, force=False):
        self.removed = force

    def logs(self, *_args, **_kwargs):
        return b"An application key is missing, halting init!\n"


class FakeNetwork:
    def __init__(self, name):
        self.name = name
        self.removed = False
        self.attrs = {"Labels": {
            "stackpilot.managed": "true",
            "stackpilot.app_key": "glances",
            "com.docker.compose.project": "stackpilot-app-glances",
        }}

    def remove(self):
        self.removed = True


class FakeContainers:
    def __init__(self):
        self.created = None
        self.run_options = None

    def list(self, *_args, **_kwargs):
        return [self.created] if self.created and not self.created.removed else []

    def get(self, name):
        if self.created and name == self.created.name:
            return self.created
        raise NotFound("missing")

    def run(self, *_args, **kwargs):
        self.run_options = kwargs
        self.created = FakeContainer()
        self.created.name = kwargs["name"]
        self.created.attrs["Config"]["Labels"] = kwargs["labels"]
        return self.created


class FakeNetworks:
    def __init__(self):
        self.created = None

    def get(self, name):
        if self.created and name == self.created.name:
            return self.created
        raise NotFound("missing")

    def create(self, name, **kwargs):
        self.created = FakeNetwork(name)
        self.created.attrs["Labels"] = kwargs.get("labels") or {}
        return self.created


class FakeVolumes:
    def get(self, _name):
        raise NotFound("missing")

    def create(self, name, **kwargs):
        return type("FakeVolume", (), {"name": name, "attrs": {"Labels": kwargs.get("labels") or {}}})()


class FakeImages:
    def pull(self, _image):
        return None


class FakeDockerClient:
    def __init__(self):
        self.containers = FakeContainers()
        self.networks = FakeNetworks()
        self.volumes = FakeVolumes()
        self.images = FakeImages()

    def ping(self):
        return True


@pytest.mark.asyncio
async def test_install_glances_uses_user_adjusted_mounts_and_no_implicit_volume(monkeypatch, tmp_path):
    fake_client = FakeDockerClient()

    template = app_market.get_template("glances")

    async def template_lookup(*_args, **_kwargs):
        return template

    async def healthy(_url):
        return "HTTP 200"

    monkeypatch.setattr(app_market, "get_template", template_lookup)
    monkeypatch.setattr(app_market, "get_docker_client", lambda: fake_client)
    monkeypatch.setattr(app_market, "port_is_allocated", lambda _port: False)
    monkeypatch.setattr(app_market, "tcp_port_is_listening", lambda _port: False)
    monkeypatch.setattr(app_market, "_wait_for_http", healthy)
    monkeypatch.setattr(app_market, "summarize_container", lambda container: {"name": container.name})
    monkeypatch.setattr(app_market.settings, "managed_apps_dir", str(tmp_path))
    checked = []
    monkeypatch.setattr(app_market.app_advanced_config, "check_mount_resources", lambda _client, mounts: checked.extend(mounts))
    selected = [
        {"type": "bind", "source": "/custom/disks", "destination": "/mnt", "read_only": False},
        {"type": "volume", "source": "shared_data", "destination": "/extra", "read_only": True},
    ]
    result = await app_market.install_app(
        FakeSession(), server_id=1, app_key="glances", name="Glances", host_port=32108,
        runtime_options={"host_pid": True}, mounts=selected,
    )
    options = fake_client.containers.run_options
    assert options["pid_mode"] == "host"
    assert options["volumes"] == {}
    assert options["mounts"] == [
        {"Type": "bind", "Source": "/custom/disks", "Target": "/mnt", "ReadOnly": False},
        {"Type": "volume", "Source": "shared_data", "Target": "/extra", "ReadOnly": True},
    ]
    assert [item["source"] for item in checked] == ["/custom/disks", "shared_data"]
    assert result["instance"].config["runtime"] == "docker"
    assert not result["instance"].config["volume"]
    assert not list(tmp_path.rglob("compose.yml"))


def test_install_mounts_reject_invalid_or_conflicting_targets():
    template = {"volumes": ["/data"]}
    options = app_market._validate_runtime_options({})
    with pytest.raises(HTTPException, match="重复"):
        app_market._install_mounts(template, options, [
            {"type": "bind", "source": "/srv/data", "destination": "/data", "read_only": True},
        ])
    with pytest.raises(HTTPException, match="规范的绝对路径"):
        app_market._install_mounts(template, options, [
            {"type": "bind", "source": "../etc", "destination": "/host", "read_only": True},
        ])


@pytest.mark.asyncio
async def test_install_api_passes_adjusted_mounts_to_background_container_creation(monkeypatch, tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'market.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add(Server(id=5, name="host", host="localhost", auth_type="local-docker-socket"))
        await session.commit()

    async def get_test_session():
        async with factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    async def admin():
        return SimpleNamespace(id=1, role="admin", is_active=True)

    async def target(session, _scope):
        return await session.get(Server, 5)

    async def healthy(_url):
        return "HTTP 200"

    client = FakeDockerClient()
    monkeypatch.setattr(marketplace_api, "_compose_install_target", target)
    monkeypatch.setattr(app_market, "SessionLocal", factory)
    monkeypatch.setattr(app_market, "get_docker_client", lambda: client)
    monkeypatch.setattr(app_market, "port_is_allocated", lambda _port: False)
    monkeypatch.setattr(app_market, "tcp_port_is_listening", lambda _port: False)
    monkeypatch.setattr(app_market.app_advanced_config, "check_mount_resources", lambda *_: None)
    monkeypatch.setattr(app_market, "_wait_for_http", healthy)
    monkeypatch.setattr(app_market, "summarize_container", lambda container: {"name": container.name})
    monkeypatch.setattr(app_market.settings, "managed_apps_dir", str(tmp_path / "apps"))
    app.dependency_overrides[get_session] = get_test_session
    app.dependency_overrides[get_current_user] = admin
    try:
        selected = [{"type": "bind", "source": "/srv/media", "destination": "/mnt", "read_only": True}]
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
            response = await api.post("/api/marketplace/install", json={
                "target_scope": {"type": "server", "server_id": 5},
                "app_key": "glances", "name": "Glances", "host_port": 32108,
                "runtime_options": {"host_pid": True, "host_network": False}, "mounts": selected,
            })
        assert response.status_code == 202
        assert client.containers.run_options["mounts"] == [
            {"Type": "bind", "Source": "/srv/media", "Target": "/mnt", "ReadOnly": True},
        ]
        async with factory() as session:
            task = await session.get(OpsTask, response.json()["operation"]["id"])
            instance = await session.scalar(select(AppInstance))
            assert task.status == "success"
            assert instance.server_id == 5
    finally:
        app.dependency_overrides.pop(get_session, None)
        app.dependency_overrides.pop(get_current_user, None)
        await engine.dispose()
@pytest.mark.asyncio
async def test_install_glances_with_host_network_preserves_bridge_settings(monkeypatch, tmp_path):
    fake_client = FakeDockerClient()
    template = app_market.get_template("glances")

    async def template_lookup(*_args, **_kwargs):
        return template

    async def healthy(_url):
        return "HTTP 200"

    monkeypatch.setattr(app_market, "get_template", template_lookup)
    monkeypatch.setattr(app_market, "get_docker_client", lambda: fake_client)
    monkeypatch.setattr(app_market, "port_is_allocated", lambda _port: False)
    monkeypatch.setattr(app_market, "tcp_port_is_listening", lambda _port: False)
    monkeypatch.setattr(app_market, "_wait_for_http", healthy)
    monkeypatch.setattr(app_market, "summarize_container", lambda container: {"name": container.name})
    monkeypatch.setattr(app_market.settings, "managed_apps_dir", str(tmp_path))
    with pytest.raises(HTTPException, match="监听端口 61208"):
        await app_market.queue_app_install(FakeSession(), server_id=1, app_key="glances", name="Glances", host_port=32108, runtime_options={"host_network": True})
    result = await app_market.install_app(
        FakeSession(), server_id=1, app_key="glances", name="Glances", host_port=61208,
        runtime_options={"host_network": True},
    )
    assert fake_client.containers.run_options["network"] == "host"
    assert fake_client.containers.run_options["ports"] is None
    bridge = result["instance"].config["bridge_network"]
    assert bridge["mode"] == fake_client.networks.created.name
    assert bridge["bindings"]["61208/tcp"][0]["HostPort"] == "32108"
    assert result["instance"].url.endswith(":61208")


@pytest.mark.asyncio
async def test_install_does_not_store_environment_secrets_in_instance_record(monkeypatch, tmp_path):
    fake_client = FakeDockerClient()

    async def template_lookup(*_args, **_kwargs):
        return {
            "key": "glances", "name": "Glances", "image": "example:1", "version": "1",
            "default_port": 32108, "container_port": 61208, "risk_level": "medium",
            "volumes": [], "install_enabled": True,
            "environment": {"GLANCES_OPT": "-w", "APP_KEY": "generated-secret"},
            "environment_fields": [{"key": "TOKEN", "label": "令牌", "type": "password", "required": True}],
        }

    async def healthy(_url):
        return "HTTP 200"

    monkeypatch.setattr(app_market, "get_template", template_lookup)
    monkeypatch.setattr(app_market, "get_docker_client", lambda: fake_client)
    monkeypatch.setattr(app_market, "port_is_allocated", lambda _port: False)
    monkeypatch.setattr(app_market, "tcp_port_is_listening", lambda _port: False)
    monkeypatch.setattr(app_market, "_wait_for_http", healthy)
    monkeypatch.setattr(app_market, "summarize_container", lambda container: {"name": container.name})
    monkeypatch.setattr(app_market.settings, "managed_apps_dir", str(tmp_path))
    result = await app_market.install_app(
        FakeSession(), server_id=1, app_key="glances", name="Glances", host_port=32108,
        environment={"TOKEN": "submitted-secret"},
    )
    assert result["instance"].config["environment"] == {"GLANCES_OPT": "-w"}
    assert fake_client.containers.run_options["environment"]["TOKEN"] == "submitted-secret"
    assert fake_client.containers.run_options["environment"]["APP_KEY"] == "generated-secret"


@pytest.mark.asyncio
async def test_install_health_failure_removes_unregistered_container(monkeypatch, tmp_path):
    fake_client = FakeDockerClient()

    async def enabled_template(*_args, **_kwargs):
        return {
            "key": "glances",
            "name": "Glances",
            "category": "监控",
            "description": "资源观察工具。",
            "image": "nicolargo/glances:4.3.0.8-full",
            "version": "4.3",
            "default_port": 32108,
            "container_port": 61208,
            "risk_level": "medium",
            "capabilities": ["资源监控"],
            "volumes": [],
            "environment": {"GLANCES_OPT": "-w"},
            "install_enabled": True,
        }

    async def failed_health(_url):
        raise httpx.HTTPError("All connection attempts failed")

    monkeypatch.setattr(app_market, "get_template", enabled_template)
    monkeypatch.setattr(app_market, "get_docker_client", lambda: fake_client)
    monkeypatch.setattr(app_market, "port_is_allocated", lambda _port: False)
    monkeypatch.setattr(app_market, "tcp_port_is_listening", lambda _port: False)
    monkeypatch.setattr(app_market, "_wait_for_http", failed_health)
    monkeypatch.setattr(app_market.settings, "managed_apps_dir", str(tmp_path))

    with pytest.raises(HTTPException) as exc:
        await app_market.install_app(FakeSession(), server_id=1, app_key="glances", name="Glances", host_port=32108)  # type: ignore[arg-type]

    assert exc.value.status_code == 409
    assert "已清理未完成容器" in str(exc.value.detail)
    assert "缺少 APP_KEY" in str(exc.value.detail)
    assert fake_client.containers.created is not None
    assert fake_client.containers.created.removed is True
    assert fake_client.networks.created is not None
    assert fake_client.networks.created.removed is True


@pytest.mark.asyncio
async def test_install_failure_redacts_environment_in_task_and_error(monkeypatch, tmp_path):
    fake_client = FakeDockerClient()
    secret = "sensitive-install-value"

    async def template_lookup(*_args, **_kwargs):
        return {
            "key": "glances", "name": "Glances", "category": "监控", "description": "监控",
            "image": "example:1", "version": "1", "default_port": 32108, "container_port": 61208,
            "risk_level": "medium", "capabilities": [], "volumes": [], "install_enabled": True,
            "environment_fields": [{"key": "TOKEN", "label": "令牌", "type": "password", "required": True}],
        }

    async def failed_health(_url):
        raise httpx.HTTPError(f"request failed: {secret}")

    monkeypatch.setattr(app_market, "get_template", template_lookup)
    monkeypatch.setattr(app_market, "get_docker_client", lambda: fake_client)
    monkeypatch.setattr(app_market, "port_is_allocated", lambda _port: False)
    monkeypatch.setattr(app_market, "tcp_port_is_listening", lambda _port: False)
    monkeypatch.setattr(app_market, "_wait_for_http", failed_health)
    monkeypatch.setattr(app_market, "_container_log_tail", lambda *_args: f"startup token={secret}")
    monkeypatch.setattr(app_market.settings, "managed_apps_dir", str(tmp_path))
    session = FakeSession()
    with pytest.raises(HTTPException) as exc:
        await app_market.install_app(
            session, server_id=1, app_key="glances", name="Glances", host_port=32108,
            environment={"TOKEN": secret},
        )
    task = next(item for item in session.added if isinstance(item, OpsTask))
    assert secret not in str(exc.value.detail)
    assert secret not in json.dumps({"result": task.result, "steps": task.steps})
    assert "<redacted>" in task.result["container_log_tail"]


@pytest.mark.asyncio
async def test_registry_pull_error_reports_safe_reason_and_cleans_new_network(monkeypatch, tmp_path):
    fake_client = FakeDockerClient()
    template = app_market.get_template("glances")

    async def template_lookup(*_args, **_kwargs):
        return template

    def failed_pull(*_args):
        raise HTTPException(status_code=409, detail="目标镜像操作失败：认证信息无效")

    monkeypatch.setattr(app_market, "get_template", template_lookup)
    monkeypatch.setattr(app_market, "get_docker_client", lambda: fake_client)
    monkeypatch.setattr(app_market, "port_is_allocated", lambda _port: False)
    monkeypatch.setattr(app_market, "tcp_port_is_listening", lambda _port: False)
    monkeypatch.setattr(app_market.remote_docker_files, "pull_image", failed_pull)
    monkeypatch.setattr(app_market.settings, "managed_apps_dir", str(tmp_path))
    session = FakeSession()
    with pytest.raises(HTTPException, match="认证信息无效"):
        await app_market.install_app(session, server_id=1, app_key="glances", name="Glances", host_port=32108)
    task = next(item for item in session.added if isinstance(item, OpsTask))
    assert "认证信息无效" in task.result["error"]
    assert fake_client.networks.created.removed
    assert not list(tmp_path.iterdir())


def test_failed_install_never_removes_container_from_another_project():
    fake_client = FakeDockerClient()
    fake_client.containers.created = FakeContainer()
    fake_client.containers.created.attrs["Config"]["Labels"]["com.docker.compose.project"] = "another-project"
    with pytest.raises(HTTPException, match="不属于当前应用"):
        app_market._remove_managed_app_container(
            fake_client, app_key="glances", project="stackpilot-app-glances",
            container_name=fake_client.containers.created.name,
        )
    assert not fake_client.containers.created.removed


@pytest.mark.asyncio
async def test_uninstall_hides_removed_stackpilot_project_from_compose_catalog(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    install_dir = tmp_path / "apps" / "stackpilot-app-glances"
    install_dir.mkdir(parents=True)
    (install_dir / "compose.yml").write_text("services:\n  app:\n    image: glances\n", encoding="utf-8")
    fake_client = FakeDockerClient()
    fake_client.containers.created = FakeContainer()
    fake_client.networks.created = FakeNetwork("stackpilot-app-glances_network")
    instance = AppInstance(
        id=8,
        server_id=1,
        app_key="glances",
        name="Glances",
        version="4.3",
        compose_project="stackpilot-app-glances",
        install_path=str(install_dir),
        status="running",
        url="http://127.0.0.1:32108",
        container_name="stackpilot-app-glances-app",
        host_port=32108,
        config={"network": "stackpilot-app-glances_network", "volumes": ["stackpilot-app-glances_data"]},
    )

    monkeypatch.setattr(app_market, "get_docker_client", lambda: fake_client)
    monkeypatch.setattr(docker_service, "get_docker_client", lambda: fake_client)
    monkeypatch.setattr(app_market.settings, "data_dir", str(data_dir))
    monkeypatch.setattr(app_market.settings, "managed_apps_dir", str(tmp_path / "apps"))
    docker_service._remember_compose_project("stackpilot-app-glances", [], {"app"})

    await app_market.uninstall_instance(FakeSession(), instance, delete_data=False)  # type: ignore[arg-type]

    project_names = {project["name"] for project in docker_service.list_compose_projects()}
    assert "stackpilot-app-glances" not in project_names
