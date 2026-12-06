import copy
import json
import zipfile
from types import SimpleNamespace

import pytest
from docker.errors import APIError, NotFound
from fastapi import HTTPException

from app.api import backups as backup_api, docker as docker_api, marketplace as market_api
from app.models import AppInstance
from app.services import app_instance_config as configuration
from app.services import app_advanced_config, app_container_association, app_instance_storage, app_market, backup_service, compose_storage_service, docker_service, host_ports


PROJECT = "stackpilot-app-demo-123"


def instance(**overrides):
    values = {
        "id": 3,
        "server_id": 1,
        "app_key": "glances",
        "name": "Glances",
        "version": "4.3",
        "compose_project": PROJECT,
        "install_path": "",
        "status": "running",
        "container_name": f"{PROJECT}-app",
        "host_port": 32108,
        "config": {"runtime": "docker", "management": "managed"},
    }
    values.update(overrides)
    return AppInstance(**values)


def container_attrs():
    return {
        "Id": "container-id",
        "State": {"Status": "running"},
        "Config": {
            "Image": "nicolargo/glances:4.3",
            "Env": ["GLANCES_OPT=-w", "API_TOKEN=private-value", "DUP=first", "DUP=second", "PASSTHROUGH"],
            "Labels": {
                "stackpilot.managed": "true", "stackpilot.app_key": "glances",
                "com.docker.compose.project": PROJECT,
            },
        },
        "HostConfig": {
            "PidMode": "container:another",
            "PortBindings": {"61208/tcp": [{"HostIp": "", "HostPort": "32108"}]},
            "Binds": ["own-data:/data:rw"],
            "Mounts": None,
            "NetworkMode": "demo",
            "RestartPolicy": {"Name": "unless-stopped"},
        },
        "Mounts": [{"Type": "volume", "Name": "own-data", "Destination": "/data", "RW": True}],
        "NetworkSettings": {"Networks": {"demo": {"IPAMConfig": None, "Aliases": ["glances"]}}},
    }


def changes(row, attrs):
    return {
        "revision": configuration._revision(row, attrs),
        "name": row.name,
        "host_port": row.host_port,
        "host_pid": False,
        "docker_socket": False,
        "host_mnt": False,
        "environment_updates": {},
        "environment_remove": [],
    }


def test_glances_defaults_and_empty_volume_template():
    template = app_market.get_template("glances")
    assert template["runtime_options"]["host_pid"] is True
    assert [(mount["source"], mount["destination"], mount["read_only"]) for mount in template["mounts"]] == [
        ("/var/run/docker.sock", "/var/run/docker.sock", True), ("/mnt", "/mnt", True),
    ]
    assert app_market._volume_mounts(template, PROJECT, "", "") == []


def test_port_check_uses_host_network_namespace_and_requires_both_protocols(tmp_path, monkeypatch):
    net = tmp_path / "1" / "net"
    net.mkdir(parents=True)
    (net / "tcp").write_text("header\n0: 0100007F:1F90 00000000:0000 0A\n")
    (net / "tcp6").write_text("header\n0: 00000000000000000000000000000000:1F91 00:0000 0A\n")
    monkeypatch.setattr(host_ports.settings, "host_proc_dir", str(tmp_path))
    assert host_ports.tcp_port_is_listening(8080)
    assert host_ports.tcp_port_is_listening(8081)
    assert not host_ports.tcp_port_is_listening(8082)
    (net / "tcp6").unlink()
    with pytest.raises(HTTPException, match="无法检查宿主机"):
        host_ports.tcp_port_is_listening(8082)


def test_configuration_redacts_secrets_and_detects_drift(monkeypatch):
    row = instance()
    attrs = container_attrs()
    container = SimpleNamespace(attrs=attrs, status="running")
    monkeypatch.setattr(configuration, "_managed_container", lambda _row: (None, container))
    result = configuration.configuration(row)
    token = next(item for item in result["environment"] if item["key"] == "API_TOKEN")
    assert token["sensitive"] and token["value"] is None
    assert not configuration.public_environment_value("GLANCES_OPT", "-w --secret=private")
    request = changes(row, attrs)
    attrs["Config"]["Env"][1] = "API_TOKEN=changed"
    with pytest.raises(HTTPException, match="配置已发生变化"):
        configuration._plan(row, container, request)


def test_revision_is_stable_when_docker_reorders_mounts():
    row = instance()
    attrs = container_attrs()
    attrs["Mounts"].append({"Type": "bind", "Source": "/mnt", "Destination": "/mnt", "RW": False})
    before = configuration._revision(row, attrs)
    attrs["Mounts"].reverse()
    assert configuration._revision(row, attrs) == before
    attrs["Mounts"][0]["RW"] = True
    assert configuration._revision(row, attrs) != before


def test_recreation_preserves_unedited_environment_pid_and_resources():
    row = instance()
    attrs = container_attrs()
    request = changes(row, attrs)
    request["environment_updates"] = {"GLANCES_OPT": "-w --quiet"}
    result = configuration._recreation_config(attrs, request, row)
    assert result["Env"] == ["GLANCES_OPT=-w --quiet", "API_TOKEN=private-value", "DUP=first", "DUP=second", "PASSTHROUGH"]
    assert result["HostConfig"]["PidMode"] == "container:another"
    assert result["HostConfig"]["RestartPolicy"] == {"Name": "unless-stopped"}
    assert result["HostConfig"]["Binds"] == ["own-data:/data:rw"]
    assert result["NetworkingConfig"]["EndpointsConfig"]["demo"]["Aliases"] == ["glances"]
    request["environment_updates"] = {"DUP": "new"}
    with pytest.raises(HTTPException, match="多个值"):
        configuration._recreation_config(attrs, request, row)


def test_recreation_keeps_anonymous_volume_and_rejects_static_network():
    row = instance()
    attrs = container_attrs()
    attrs["HostConfig"]["Binds"] = []
    attrs["Mounts"][0]["Name"] = "anonymous-volume-id"
    result = configuration._recreation_config(attrs, changes(row, attrs), row)
    assert "anonymous-volume-id:/data:rw" in result["HostConfig"]["Binds"]
    attrs["NetworkSettings"]["Networks"]["demo"]["IPAMConfig"] = {"IPv4Address": "10.0.0.5"}
    with pytest.raises(HTTPException, match="无法安全保留"):
        configuration._recreation_config(attrs, changes(row, attrs), row)


def test_recreation_rejects_automatically_allocated_port():
    row = instance()
    attrs = container_attrs()
    attrs["HostConfig"]["PortBindings"]["61208/tcp"][0]["HostPort"] = ""
    with pytest.raises(HTTPException, match="自动分配"):
        configuration._recreation_config(attrs, changes(row, attrs), row)


def test_advanced_configuration_preserves_other_fields_and_hides_command(monkeypatch):
    row = instance()
    attrs = container_attrs()
    attrs['Config']['Cmd'] = ['--token=private-command-secret']
    container = SimpleNamespace(attrs=attrs, status='running')
    monkeypatch.setattr(configuration, '_managed_container', lambda _: (None, container))
    exposed = configuration.configuration(row)
    assert exposed['advanced']['command_set']
    assert 'private-command-secret' not in json.dumps(exposed)
    request = changes(row, attrs)
    request['advanced'] = {
        'command': ['serve', '--port', '9000'],
        'restart_policy': {'name': 'on-failure', 'maximum_retry_count': 3},
        'memory_bytes': 256 * 1024 * 1024, 'nano_cpus': 500_000_000,
        'add_ports': [{'container_port': 53, 'protocol': 'udp', 'host_ip': '', 'host_port': 1053}],
        'remove_ports': [],
        'add_mounts': [{'type': 'volume', 'source': 'existing-data', 'destination': '/extra', 'read_only': True}],
        'remove_mounts': ['/data'],
    }
    plan = configuration._plan(row, container, request)
    assert plan['recreate']
    assert 'private-command-secret' not in json.dumps(plan)
    result = configuration._recreation_config(attrs, request, row)
    assert result['Cmd'] == ['serve', '--port', '9000']
    assert result['HostConfig']['RestartPolicy'] == {'Name': 'on-failure', 'MaximumRetryCount': 3}
    assert result['HostConfig']['Memory'] == 256 * 1024 * 1024
    assert result['HostConfig']['NanoCpus'] == 500_000_000
    assert result['HostConfig']['PortBindings']['53/udp'][0]['HostPort'] == '1053'
    assert result['HostConfig']['PortBindings']['61208/tcp'][0]['HostPort'] == '32108'
    assert result['HostConfig']['Mounts'] == [{'Type': 'volume', 'Source': 'existing-data', 'Target': '/extra', 'ReadOnly': True}]
    assert not result['HostConfig']['Binds']
    assert result['Env'] == attrs['Config']['Env']
    assert result['NetworkingConfig']['EndpointsConfig']['demo']['Aliases'] == ['glances']


def test_advanced_ports_and_mounts_reject_unsafe_changes():
    row = instance()
    attrs = container_attrs()
    container = SimpleNamespace(attrs=attrs, status='running')
    primary = {'container_port': 61208, 'protocol': 'tcp', 'host_ip': '', 'host_port': 32108}
    request = changes(row, attrs)
    request['advanced'] = {'remove_ports': [primary]}
    with pytest.raises(HTTPException, match='访问端口'):
        configuration._plan(row, container, request)
    request['advanced'] = {'add_ports': [{**primary, 'container_port': 80}]}
    with pytest.raises(HTTPException, match='宿主端口不能重复'):
        configuration._plan(row, container, request)
    attrs['Config']['Volumes'] = {'/data': {}}
    request = changes(row, attrs)
    request['advanced'] = {'remove_mounts': ['/data']}
    with pytest.raises(HTTPException, match='镜像声明'):
        configuration._plan(row, container, request)
    request['advanced'] = {'add_mounts': [{'type': 'bind', 'source': '/a/../etc', 'destination': '/extra', 'read_only': True}]}
    with pytest.raises(HTTPException, match='规范的绝对路径'):
        configuration._plan(row, container, request)


def test_advanced_resource_checks_detect_conflicts_and_missing_volume(tmp_path, monkeypatch):
    row = instance()
    attrs = container_attrs()
    container = SimpleNamespace(id='current', attrs=attrs, status='running')
    other = SimpleNamespace(id='other', attrs={'HostConfig': {'PortBindings': {'53/udp': [{'HostPort': '1053'}]}}})
    client = SimpleNamespace(containers=SimpleNamespace(list=lambda **_: [container, other]), volumes=SimpleNamespace(get=lambda _: (_ for _ in ()).throw(NotFound('missing'))))
    monkeypatch.setattr(app_advanced_config, 'udp_port_is_bound', lambda _: False)
    udp = {'container_port': 53, 'protocol': 'udp', 'host_ip': '', 'host_port': 1053}
    with pytest.raises(HTTPException, match='其他容器'):
        app_advanced_config.check_resources(client, container, {'add_ports': [udp]})
    with pytest.raises(HTTPException, match='数据卷 .* 不存在'):
        app_advanced_config.check_resources(client, container, {'add_mounts': [{'type': 'volume', 'source': 'missing'}]})
    monkeypatch.setattr(app_advanced_config.settings, 'host_root_dir', str(tmp_path))
    with pytest.raises(HTTPException, match='无法访问宿主路径'):
        app_advanced_config.check_resources(client, container, {'add_mounts': [{'type': 'bind', 'source': '/missing'}]})


def test_container_takeover_checks_identity_revision_and_compose_ownership(monkeypatch):
    attrs = container_attrs()
    attrs['Config']['Labels'] = {'external.owner': 'test'}
    container = SimpleNamespace(
        id='container-id', short_id='container-id', name='external', status='exited',
        attrs=attrs, reload=lambda: None,
    )
    client = SimpleNamespace(containers=SimpleNamespace(get=lambda _: container))
    monkeypatch.setattr(app_container_association, 'get_docker_client', lambda: client)
    row = instance(
        app_key='associated-container', container_name='external', host_port=None,
        config={'runtime': 'docker', 'management': 'associated', 'container_id': 'container-id'},
    )
    inspected = app_container_association.preview(row)
    captured = {}

    def replace(_client, _row, _container, config, revision):
        captured.update(config=config, revision=revision)
        return SimpleNamespace(id='new-container-id', status='exited')

    monkeypatch.setattr(configuration, '_replace_container', replace)
    attrs['State']['Status'] = 'exited'
    with pytest.raises(HTTPException, match='已变化'):
        app_container_association.take_over(row, inspected['revision'])
    assert not captured
    inspected = app_container_association.preview(row)
    result = app_container_association.take_over(row, inspected['revision'])
    assert result['status'] == 'exited'
    assert captured['config']['Labels']['stackpilot.managed'] == 'true'
    assert captured['config']['Labels']['external.owner'] == 'test'
    assert captured['config']['Env'] == attrs['Config']['Env']
    attrs['Config']['Labels']['com.docker.compose.project'] = 'external-project'
    with pytest.raises(HTTPException, match='属于 Compose 项目'):
        app_container_association.preview(row)


def test_network_transition_preserves_original_bridge_and_port():
    row = instance()
    attrs = container_attrs()
    request = changes(row, attrs)
    request.update(network_mode="host", host_port=61208)
    plan = configuration._plan(row, SimpleNamespace(attrs=attrs, status="running"), request)
    assert [change["label"] for change in plan["changes"]] == ["网络模式", "访问端口"]
    saved = configuration._bridge_network_snapshot(attrs, row)
    host_config = configuration._recreation_config(attrs, request, row)
    assert host_config["HostConfig"]["NetworkMode"] == "host"
    assert host_config["HostConfig"]["PortBindings"] is None
    assert "NetworkingConfig" not in host_config
    assert host_config["HostConfig"]["Binds"] == ["own-data:/data:rw"]

    row.host_port = 61208
    row.config = {**row.config, "bridge_network": saved}
    host_attrs = copy.deepcopy(attrs)
    host_attrs["HostConfig"] = host_config["HostConfig"]
    host_attrs["NetworkSettings"] = {"Networks": {"host": {}}}
    request = changes(row, host_attrs)
    request.update(network_mode="bridge", host_port=32109)
    configuration._plan(row, SimpleNamespace(attrs=host_attrs, status="running"), request)
    restored = configuration._recreation_config(host_attrs, request, row)
    assert restored["HostConfig"]["NetworkMode"] == "demo"
    assert restored["HostConfig"]["PortBindings"]["61208/tcp"][0]["HostPort"] == "32109"
    assert restored["NetworkingConfig"]["EndpointsConfig"]["demo"]["Aliases"] == ["glances"]
    assert saved["bindings"]["61208/tcp"][0]["HostPort"] == "32108"


def test_network_transition_rejects_ambiguous_or_missing_configuration():
    row = instance()
    attrs = container_attrs()
    request = changes(row, attrs)
    request.update(network_mode="host", host_port=61208)
    attrs["HostConfig"]["PortBindings"]["80/tcp"] = [{"HostIp": "", "HostPort": "32110"}]
    request["revision"] = configuration._revision(row, attrs)
    with pytest.raises(HTTPException, match="一个固定"):
        configuration._plan(row, SimpleNamespace(attrs=attrs, status="running"), request)
    del attrs["HostConfig"]["PortBindings"]["80/tcp"]
    attrs["NetworkSettings"]["Networks"]["demo"]["IPAMConfig"] = {"IPv4Address": "10.0.0.5"}
    request["revision"] = configuration._revision(row, attrs)
    with pytest.raises(HTTPException, match="无法安全保留"):
        configuration._plan(row, SimpleNamespace(attrs=attrs, status="running"), request)
    attrs["HostConfig"]["NetworkMode"] = "host"
    request = changes(row, attrs)
    request.update(network_mode="bridge", host_port=32109)
    with pytest.raises(HTTPException, match="缺少原桥接网络配置"):
        configuration._plan(row, SimpleNamespace(attrs=attrs, status="running"), request)


def test_host_network_access_port_must_match_application_listener():
    row = instance()
    attrs = container_attrs()
    request = changes(row, attrs)
    request.update(network_mode="host", host_port=32108)
    with pytest.raises(HTTPException, match="实际监听端口 61208"):
        configuration._plan(row, SimpleNamespace(attrs=attrs, status="running"), request)


def test_network_transition_checks_a_running_containers_same_port():
    row = instance(host_port=61208)
    attrs = container_attrs()
    attrs["HostConfig"]["PortBindings"]["61208/tcp"][0]["HostPort"] = "61208"
    request = changes(row, attrs)
    request["network_mode"] = "host"
    with pytest.raises(HTTPException, match="请先停止容器"):
        configuration._plan(row, SimpleNamespace(attrs=attrs, status="running"), request)


def test_failed_recreation_identifies_resources_for_manual_inspection():
    row = instance()
    attrs = container_attrs()

    def fail_rename(_name):
        raise APIError("rename failed")

    container = SimpleNamespace(
        name=row.container_name, status="running", attrs=attrs,
        reload=lambda: None, stop=lambda **_kwargs: None, rename=fail_rename,
    )
    staged = SimpleNamespace()
    client = SimpleNamespace(
        api=SimpleNamespace(create_container_from_config=lambda *_args, **_kwargs: {"Id": "new"}),
        containers=SimpleNamespace(get=lambda _id: staged),
    )
    with pytest.raises(HTTPException) as exc:
        configuration._replace_container(client, row, container, {}, configuration._revision(row, attrs))
    assert row.container_name in exc.value.detail
    assert "-previous-" in exc.value.detail and "-new-" in exc.value.detail


def test_mnt_and_socket_changes_do_not_override_other_mounts():
    row = instance()
    attrs = container_attrs()
    request = changes(row, attrs)
    request.update(host_pid=True, docker_socket=True, host_mnt=True)
    result = configuration._recreation_config(attrs, request, row)
    assert result["HostConfig"]["PidMode"] == "host"
    assert "/var/run/docker.sock:/var/run/docker.sock:ro" in result["HostConfig"]["Binds"]
    assert "/mnt:/mnt:ro" in result["HostConfig"]["Binds"]
    attrs["Mounts"].append({"Type": "bind", "Source": "/other", "Destination": "/mnt", "RW": True})
    with pytest.raises(HTTPException, match="已被其他挂载占用"):
        configuration._recreation_config(attrs, request, row)


def test_socket_and_mnt_are_editable_as_regular_mounts():
    row = instance()
    attrs = container_attrs()
    attrs["Mounts"].extend([
        {"Type": "bind", "Source": "/var/run/docker.sock", "Destination": "/var/run/docker.sock", "RW": False},
        {"Type": "bind", "Source": "/mnt", "Destination": "/mnt", "RW": False},
    ])
    attrs["HostConfig"]["Binds"].extend(["/var/run/docker.sock:/var/run/docker.sock:ro", "/mnt:/mnt:ro"])
    assert app_advanced_config.mount_editability(attrs, "/mnt")[0]
    assert app_advanced_config.mount_editability(attrs, "/var/run/docker.sock")[0]
    request = changes(row, attrs)
    request.pop("docker_socket")
    request.pop("host_mnt")
    request["advanced"] = {
        "remove_mounts": ["/mnt"],
        "add_mounts": [{"type": "bind", "source": "/srv/media", "destination": "/mnt", "read_only": True}],
    }
    plan = configuration._plan(row, SimpleNamespace(attrs=attrs, status="running"), request)
    assert plan["recreate"]
    result = configuration._recreation_config(attrs, request, row)
    assert "/var/run/docker.sock:/var/run/docker.sock:ro" in result["HostConfig"]["Binds"]
    assert "/mnt:/mnt:ro" not in result["HostConfig"]["Binds"]
    assert result["HostConfig"]["Mounts"] == [
        {"Type": "bind", "Source": "/srv/media", "Target": "/mnt", "ReadOnly": True},
    ]


def test_pid_mode_preview_names_the_docker_setting():
    row = instance()
    attrs = container_attrs()
    attrs["HostConfig"]["PidMode"] = ""
    request = changes(row, attrs)
    request["host_pid"] = True
    plan = configuration._plan(row, SimpleNamespace(attrs=attrs, status="running"), request)
    assert plan["changes"] == [{
        "label": "PID 命名空间", "before": "容器独立", "after": "共享宿主机（--pid=host）",
    }]


class FakeSession:
    def __init__(self):
        self.deleted = []
        self.added = []

    def add(self, row):
        self.added.append(row)

    async def flush(self):
        pass

    async def refresh(self, row):
        if not row.id:
            row.id = len(self.added)

    async def delete(self, row):
        self.deleted.append(row)


@pytest.mark.asyncio
async def test_queued_install_has_independent_identity():
    first = await app_market.queue_app_install(FakeSession(), server_id=1, app_key="glances", name="one", host_port=32108)
    second = await app_market.queue_app_install(FakeSession(), server_id=1, app_key="glances", name="two", host_port=32109)
    assert first["task"].result["project"] != second["task"].result["project"]


@pytest.mark.asyncio
async def test_image_update_preserves_stopped_state(monkeypatch):
    row = instance(server_id=7, status="exited", config={"image": "nicolargo/glances:4.3"})
    fake_client = SimpleNamespace(images=SimpleNamespace(pull=lambda image: None))
    rebuilt = SimpleNamespace(name=row.container_name)
    calls = []
    monkeypatch.setattr(app_market, "get_docker_client", lambda: fake_client)
    monkeypatch.setattr(configuration, "configuration", lambda _: {"revision": "current", "running": False})
    monkeypatch.setattr(configuration, "recreate_with_image", lambda obj, image, revision: calls.append((obj, image, revision)) or rebuilt)
    monkeypatch.setattr(app_market, "summarize_container", lambda _: {"status": "created"})
    result = await app_market.update_instance(FakeSession(), row, version="4.4")
    assert calls == [(row, "nicolargo/glances:4.4", "current")]
    assert row.status == "exited"
    assert result["task"].server_id == 7
    assert result["task"].steps[-1]["detail"] == "容器未运行，未执行健康检查"


@pytest.mark.asyncio
async def test_backup_scope_and_metadata_do_not_overstate_or_expose_secrets(tmp_path, monkeypatch):
    monkeypatch.setattr(backup_service.settings, "backup_dir", str(tmp_path / "backups"))
    monkeypatch.setattr(backup_service.settings, "host_docker_volumes_dir", str(tmp_path / "volumes"))
    data = tmp_path / "volumes" / "app-data" / "_data"
    data.mkdir(parents=True)
    (data / "file").write_text("content")
    row = instance(config={"volume": "app-data", "environment": {"API_TOKEN": "secret", "GLANCES_OPT": "-w"}})
    scope = backup_service.app_backup_scope(row)
    assert scope["can_create"] and scope["contains_volume"]
    backup = await backup_service.create_app_backup(FakeSession(), row)
    with zipfile.ZipFile(backup.path) as archive:
        metadata = json.loads(archive.read("metadata.json"))
        assert metadata["config"]["environment"] == {"API_TOKEN": None, "GLANCES_OPT": "-w"}
        assert archive.read("volume/file") == b"content"
    assert backup_api.serialize_backup(backup)["restorable"]
    row.config = {"environment": {"API_TOKEN": "secret"}}
    metadata_only = await backup_service.create_app_backup(FakeSession(), row)
    assert metadata_only.path != backup.path
    serialized = backup_api.serialize_backup(metadata_only)
    assert not serialized["restorable"]
    assert serialized["status_label"] == "仅配置备份"
    assert not backup_service.app_backup_scope(row)["contains_volume"]


def test_backup_preview_redacts_secrets_in_legacy_archive(tmp_path):
    archive_path = tmp_path / "legacy.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("metadata.json", json.dumps({"config": {"volume": "", "environment": {"TOKEN": "legacy-secret"}}}))
    backup = SimpleNamespace(path=str(archive_path), target_type="app")
    assert backup_service.backup_preview(backup)["metadata"]["config"]["environment"]["TOKEN"] is None


def test_restore_rejects_backup_for_different_current_volume(tmp_path, monkeypatch):
    archive_path = tmp_path / "backup.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("metadata.json", json.dumps({
            "instance_id": 3, "app_key": "glances", "compose_project": PROJECT,
            "config": {"volume": "original-data"},
        }))
    row = instance(config={"volume": "different-data"})
    monkeypatch.setattr(backup_service, "get_docker_client", lambda: pytest.fail("Docker must not be touched"))
    with pytest.raises(HTTPException, match="数据卷不一致"):
        backup_service.validate_app_restore_target(SimpleNamespace(path=str(archive_path)), row)


class StorageVolume:
    def __init__(self, name, labels):
        self.name = name
        self.attrs = {"Driver": "local", "CreatedAt": "now", "Labels": labels, "Options": {}}
        self.removed = False

    def remove(self, force=False):
        assert force is False
        self.removed = True


class StorageContainer:
    def __init__(self, attrs, client):
        self.id = "container-id"
        self.name = f"{PROJECT}-app"
        self.attrs = attrs
        self.client = client
        self.removed = False

    def remove(self, force=False):
        assert force
        self.removed = True
        self.client.containers.rows.remove(self)


class StorageClient:
    def __init__(self, attrs, volumes):
        self.volumes = SimpleNamespace(
            get=lambda name: next(volume for volume in volumes if volume.name == name),
            list=lambda filters: [volume for volume in volumes if volume.attrs["Labels"].get("com.docker.compose.project") == PROJECT],
        )
        self.containers = SimpleNamespace(rows=[])
        container = StorageContainer(attrs, self)
        self.containers.rows.append(container)
        self.containers.list = lambda all=True: self.containers.rows[:]

        def get_container(name):
            matches = [item for item in self.containers.rows if item.name == name]
            if not matches:
                raise NotFound("missing")
            return matches[0]

        self.containers.get = get_container
        self.networks = SimpleNamespace(get=lambda name: None)

    def info(self):
        return {"DockerRootDir": "/var/lib/docker"}


def test_restore_rejects_volume_shared_with_other_container(tmp_path, monkeypatch):
    archive_path = tmp_path / "backup.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("metadata.json", json.dumps({
            "instance_id": 3, "app_key": "glances", "compose_project": PROJECT, "config": {"volume": "owned"},
        }))
    labels = {"stackpilot.managed": "true", "stackpilot.app_key": "glances", "com.docker.compose.project": PROJECT}
    volume = StorageVolume("owned", labels)
    attrs = container_attrs()
    attrs["Mounts"] = [{"Type": "volume", "Name": "owned", "Destination": "/data"}]
    client = StorageClient(attrs, [volume])
    other = SimpleNamespace(name="other-app", attrs={"Config": {"Labels": {}}, "Mounts": attrs["Mounts"]})
    client.containers.rows.append(other)
    monkeypatch.setattr(compose_storage_service, "_mount_points", lambda: [])
    monkeypatch.setattr(backup_service.settings, "host_root_dir", str(tmp_path))
    monkeypatch.setattr(backup_service, "get_docker_client", lambda: client)
    with pytest.raises(HTTPException, match="其他容器正在使用"):
        backup_service.validate_app_restore_target(SimpleNamespace(path=str(archive_path)), instance(config={"volume": "owned"}))
    assert not volume.removed and len(client.containers.rows) == 2


@pytest.mark.asyncio
async def test_uninstall_selects_owned_storage_and_preserves_external_resources(tmp_path, monkeypatch):
    root = tmp_path / "host"
    data = root / "apps" / "demo"
    data.mkdir(parents=True)
    (data / "content").write_text("data")
    labels = {"stackpilot.managed": "true", "stackpilot.app_key": "glances", "com.docker.compose.project": PROJECT}
    owned = StorageVolume("owned", labels)
    external = StorageVolume("external", {"owner": "outside"})
    attrs = container_attrs()
    attrs["Mounts"] = [
        {"Type": "volume", "Name": "owned", "Destination": "/one"},
        {"Type": "volume", "Name": "external", "Destination": "/two"},
        {"Type": "bind", "Source": "/apps/demo", "Destination": "/files"},
        {"Type": "bind", "Source": "/var/run/docker.sock", "Destination": "/var/run/docker.sock"},
    ]
    client = StorageClient(attrs, [owned, external])
    row = instance(server_id=7, config={"runtime": "docker", "managed_bind_paths": ["/apps/demo"]})
    monkeypatch.setattr(compose_storage_service, "_mount_points", lambda: [])
    monkeypatch.setattr(app_market.settings, "host_root_dir", str(root))
    monkeypatch.setattr(app_market, "get_docker_client", lambda: client)
    monkeypatch.setattr(app_market, "hide_compose_project_from_catalog", lambda _: None)
    preview = app_instance_storage.preview(row, client)
    volumes = {item["name"]: item for item in preview["volumes"]}
    binds = {item["path"]: item for item in preview["binds"]}
    assert volumes["owned"]["removable"]
    assert not volumes["external"]["removable"]
    assert binds["/apps/demo"]["removable"]
    assert not binds["/var/run/docker.sock"]["removable"]
    with pytest.raises(HTTPException, match="不可删除"):
        await app_market.uninstall_instance(FakeSession(), row, volumes=[{"name": "external", "fingerprint": volumes["external"]["fingerprint"]}])
    assert client.containers.rows
    session = FakeSession()
    response = await app_market.uninstall_instance(
        session, row, expected_container_id=preview["container_id"],
        volumes=[{"name": "owned", "fingerprint": volumes["owned"]["fingerprint"]}],
        binds=[{"path": "/apps/demo", "fingerprint": binds["/apps/demo"]["fingerprint"]}],
    )
    assert response["task"].status == "success"
    assert response["task"].server_id == 7
    assert owned.removed and not external.removed
    assert not data.exists()
    assert row in session.deleted


@pytest.mark.asyncio
async def test_stale_storage_selection_and_associated_uninstall_are_rejected(tmp_path, monkeypatch):
    root = tmp_path / "host"
    root.mkdir()
    labels = {"stackpilot.managed": "true", "stackpilot.app_key": "glances", "com.docker.compose.project": PROJECT}
    volume = StorageVolume("owned", labels)
    attrs = container_attrs()
    attrs["Mounts"] = [{"Type": "volume", "Name": "owned", "Destination": "/data"}]
    client = StorageClient(attrs, [volume])
    monkeypatch.setattr(compose_storage_service, "_mount_points", lambda: [])
    monkeypatch.setattr(app_market.settings, "host_root_dir", str(root))
    monkeypatch.setattr(app_market, "get_docker_client", lambda: client)
    row = instance()
    preview = app_instance_storage.preview(row, client)
    volume.attrs["CreatedAt"] = "changed"
    with pytest.raises(HTTPException, match="所选存储已变化"):
        await app_market.uninstall_instance(FakeSession(), row, expected_container_id=preview["container_id"],
            volumes=[{"name": "owned", "fingerprint": preview["volumes"][0]["fingerprint"]}])
    row.config = {"runtime": "compose", "management": "associated"}
    with pytest.raises(HTTPException, match="仅关联"):
        await app_market.uninstall_instance(FakeSession(), row)
    assert client.containers.rows and not volume.removed


@pytest.mark.asyncio
async def test_uninstall_reports_cleanup_failure_after_container_removal(tmp_path, monkeypatch):
    root = tmp_path / "host"
    root.mkdir()
    client = StorageClient(container_attrs(), [])
    row = instance()
    monkeypatch.setattr(app_market.settings, "host_root_dir", str(root))
    monkeypatch.setattr(app_market, "get_docker_client", lambda: client)

    def fail_index(_project):
        raise HTTPException(status_code=409, detail="索引不可用")

    monkeypatch.setattr(app_market, "hide_compose_project_from_catalog", fail_index)
    session = FakeSession()
    result = await app_market.uninstall_instance(session, row)
    assert result["task"].status == "failed"
    assert result["task"].result["errors"][0]["type"] == "项目索引"
    assert row in session.deleted and not client.containers.rows


@pytest.mark.asyncio
async def test_compose_association_and_removal_do_not_modify_source(tmp_path, monkeypatch):
    compose_file = tmp_path / "compose.yml"
    compose_file.write_text("services:\n  app:\n    image: example\n")
    content = compose_file.read_bytes()

    async def resolve(*_args, **_kwargs):
        return SimpleNamespace(servers=[SimpleNamespace(id=1)])

    async def capabilities(*_args, **_kwargs):
        return {1: {}}

    class Session(FakeSession):
        async def scalar(self, _query):
            return None

        async def flush(self):
            for item in self.added:
                if isinstance(item, AppInstance) and not item.id:
                    item.id = 42

        async def get(self, _model, item_id):
            return next((item for item in self.added if isinstance(item, AppInstance) and item.id == item_id), None)

    monkeypatch.setattr(market_api, "resolve_target_scope", resolve)
    monkeypatch.setattr(market_api, "capabilities_for_servers", capabilities)
    monkeypatch.setattr(market_api, "capability_status", lambda *_args: "available")
    monkeypatch.setattr(market_api, "is_local_server", lambda _: True)
    monkeypatch.setattr(market_api, "list_compose_projects", lambda: [{"name": "external"}])
    session = Session()
    payload = market_api.AssociateComposeRequest(target_scope={"type": "server", "server_id": 1}, project="external", name="External")
    result = await market_api.associate_compose(payload, session)
    created = await session.get(AppInstance, result["instance_id"])
    assert created.config == {"runtime": "compose", "management": "associated"}
    await market_api.remove_association(created.id, session)
    assert created in session.deleted
    assert compose_file.read_bytes() == content


def test_compose_list_excludes_legacy_single_container(monkeypatch):
    singleton = {"compose_project": PROJECT, "compose_service": "app", "labels": {
        "stackpilot.managed": "true", "stackpilot.app_key": "glances"
    }}
    external = {"compose_project": "real-compose", "compose_service": "web", "labels": {}, "status": "running"}
    monkeypatch.setattr(docker_service, "list_containers", lambda **_: [singleton, external])
    monkeypatch.setattr(docker_service, "_known_compose_project_hints", lambda: {PROJECT: {"services": {"app"}}})
    monkeypatch.setattr(docker_service, "_compose_config_files", lambda *_args: [])
    monkeypatch.setattr(docker_service, "_remember_compose_project", lambda *_args: None)
    assert [project["name"] for project in docker_service.list_compose_projects()] == ["real-compose"]


@pytest.mark.asyncio
async def test_compose_api_blocks_single_container_instances(monkeypatch):
    row = instance()
    monkeypatch.setattr(docker_api, "_ensure_local_docker_target", lambda *_args: None)

    async def gate(*_args):
        return SimpleNamespace(id=1)

    class Session:
        async def scalar(self, _query):
            return row

    monkeypatch.setattr(docker_api, "_ensure_local_docker_target", gate)
    with pytest.raises(HTTPException, match="Docker 单容器"):
        await docker_api._ensure_compose_project(Session(), PROJECT, "server:1")
