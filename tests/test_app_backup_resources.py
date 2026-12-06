import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import create_async_engine

from app.api import backups as backup_api
from app.core.database import _ensure_sqlite_schema
from app.models import AppInstance, Server
from app.services import app_backup_resources as resources
from app.services import backup_service
from app.services.app_backup_lock import app_backup_lock


class FakeSession:
    def __init__(self):
        self.rows = []

    def add(self, item):
        self.rows.append(item)

    async def flush(self):
        pass

    async def refresh(self, item):
        item.id = len(self.rows)


def test_backup_lock_prevents_overlapping_operations(tmp_path, monkeypatch):
    monkeypatch.setattr(resources.settings, 'backup_dir', str(tmp_path))
    with app_backup_lock(7):
        with pytest.raises(HTTPException, match='正在备份或恢复'):
            with app_backup_lock(7):
                pass
        with app_backup_lock(8):
            pass
    with app_backup_lock(7):
        pass


class FakeContainer:
    id = 'container-id'
    status = 'exited'

    def stop(self, timeout):
        assert timeout == 15
        self.status = 'exited'

    def start(self):
        self.status = 'running'


@pytest.fixture
def backup_setup(tmp_path, monkeypatch):
    volume_root = tmp_path / 'docker-volumes'
    bind = tmp_path / 'exports' / 'app-data'
    for name in ('one', 'two'):
        path = volume_root / name / '_data'
        path.mkdir(parents=True)
        (path / 'data.txt').write_text(f'original-{name}')
    bind.mkdir(parents=True)
    (bind / 'config.txt').write_text('original-bind')
    (bind / 'outside-link').symlink_to(tmp_path / 'outside')
    monkeypatch.setattr(resources.settings, 'host_root_dir', str(tmp_path))
    monkeypatch.setattr(resources.settings, 'host_docker_volumes_dir', str(volume_root))
    monkeypatch.setattr(resources.settings, 'backup_dir', str(tmp_path / 'backups'))
    volumes = [
        {'name': name, 'mounts': [{'container': 'app', 'destination': f'/{name}'}],
         'removable': True, 'reason': '', 'fingerprint': digit * 64}
        for name, digit in [('one', '1'), ('two', '2')]
    ]
    binds = [{
        'path': '/exports/app-data', '_resolved': '/exports/app-data', 'kind': 'directory',
        'mounts': [{'container': 'app', 'destination': '/config'}], 'removable': True,
        'reason': '', 'fingerprint': '3' * 64,
    }]
    storage = {'container_id': 'container-id', 'volumes': volumes, 'binds': binds}
    docker = SimpleNamespace(volumes=SimpleNamespace(get=lambda name: SimpleNamespace(attrs={'Driver': 'local', 'Options': {}})))
    monkeypatch.setattr(resources, 'get_docker_client', lambda: docker)
    monkeypatch.setattr(resources.app_instance_storage, 'preview', lambda instance, client: storage)
    container = FakeContainer()
    monkeypatch.setattr(resources, '_managed_container', lambda instance: (docker, container))
    instance = AppInstance(id=7, app_key='demo', name='Demo', version='1', compose_project='demo-project', container_name='demo', config={'environment': {'TOKEN': 'private-secret'}})
    request = {'container_id': 'container-id', 'resources': [
        {'kind': 'volume', 'identifier': 'one', 'fingerprint': '1' * 64},
        {'kind': 'volume', 'identifier': 'two', 'fingerprint': '2' * 64},
        {'kind': 'bind', 'identifier': '/exports/app-data', 'fingerprint': '3' * 64},
    ]}
    return instance, request, storage, container, volume_root, bind


@pytest.mark.asyncio
async def test_multiple_resources_backup_preview_restore_and_drift(backup_setup):
    instance, request, storage, container, volumes, bind = backup_setup
    backup = await resources.create_resource_backup(FakeSession(), instance, request)
    assert backup_api.serialize_backup(backup)['restorable']
    with zipfile.ZipFile(backup.path) as archive:
        metadata = json.loads(archive.read('metadata.json'))
        assert 'private-secret' not in json.dumps(metadata)
        assert archive.read('resources/0/data.txt') == b'original-one'
        assert archive.read('resources/1/data.txt') == b'original-two'
        assert archive.read('resources/2/config.txt') == b'original-bind'
        assert not any('outside-link' in name for name in archive.namelist())
    (volumes / 'one' / '_data' / 'data.txt').write_text('changed')
    (bind / 'keep.txt').write_text('keep')
    preview = resources.restore_preview(backup, instance)
    assert len(preview['resources']) == 3
    assert any(change['change'] == '覆盖' for change in preview['changes'])
    assert any(change['change'] == '保留' for change in preview['changes'])
    (bind / 'config.txt').write_text('changed after preview')
    with pytest.raises(HTTPException, match='恢复目标已变化'):
        resources._restore_files(backup, instance, preview['revision'])
    preview = resources.restore_preview(backup, instance)
    assert resources._restore_files(backup, instance, preview['revision']) is False
    assert (volumes / 'one' / '_data' / 'data.txt').read_text() == 'original-one'
    assert (bind / 'config.txt').read_text() == 'original-bind'
    assert (bind / 'keep.txt').read_text() == 'keep'
    assert container.status == 'exited'


@pytest.mark.asyncio
async def test_backup_and_restore_reject_changed_or_shared_resources(backup_setup):
    instance, request, storage, _, _, _ = backup_setup
    backup = await resources.create_resource_backup(FakeSession(), instance, request)
    storage['volumes'][0]['removable'] = False
    storage['volumes'][0]['reason'] = '其他容器正在使用'
    with pytest.raises(HTTPException, match='不可备份'):
        resources.restore_preview(backup, instance)
    with pytest.raises(HTTPException, match='不可备份'):
        await resources.create_resource_backup(FakeSession(), instance, request)


@pytest.mark.asyncio
async def test_restore_rejects_symlink_destination_and_archive_traversal(backup_setup, tmp_path):
    instance, request, _, _, volumes, _ = backup_setup
    backup = await resources.create_resource_backup(FakeSession(), instance, request)
    target = volumes / 'one' / '_data' / 'data.txt'
    target.unlink()
    outside = tmp_path / 'outside'
    outside.write_text('safe')
    target.symlink_to(outside)
    with pytest.raises(HTTPException, match='符号链接'):
        resources.restore_preview(backup, instance)
    assert outside.read_text() == 'safe'
    target.unlink()
    with zipfile.ZipFile(backup.path, 'a') as archive:
        archive.writestr('resources/0/../../outside', 'unsafe')
    with pytest.raises(HTTPException, match='备份路径无效'):
        resources.restore_preview(backup, instance)
    assert outside.read_text() == 'safe'


@pytest.mark.asyncio
async def test_restore_refuses_to_overwrite_hardlinks(backup_setup, tmp_path):
    instance, request, _, _, volumes, _ = backup_setup
    backup = await resources.create_resource_backup(FakeSession(), instance, request)
    target = volumes / 'one' / '_data' / 'data.txt'
    target.unlink()
    outside = tmp_path / 'outside-hardlink'
    outside.write_text('safe')
    target.hardlink_to(outside)
    with pytest.raises(HTTPException, match='硬链接'):
        resources.restore_preview(backup, instance)
    assert outside.read_text() == 'safe'


@pytest.mark.asyncio
async def test_compose_backup_restores_running_state_per_container(backup_setup, monkeypatch):
    instance, request, storage, _, volumes, _ = backup_setup
    instance.config = {'runtime': 'compose', 'management': 'managed'}

    class ComposeContainer:
        def __init__(self, identifier, state):
            self.id = identifier
            self.name = identifier
            self.status = state
            self.attrs = {'Config': {'Labels': {'com.docker.compose.project': instance.compose_project}}}
            self.stops = 0
            self.starts = 0

        def stop(self, timeout):
            assert timeout == 15
            self.status = 'exited'
            self.stops += 1

        def start(self):
            self.status = 'running'
            self.starts += 1

    running = ComposeContainer('running-service', 'running')
    stopped = ComposeContainer('stopped-service', 'exited')
    client = SimpleNamespace(
        containers=SimpleNamespace(list=lambda **_: [running, stopped]),
        volumes=SimpleNamespace(get=lambda name: SimpleNamespace(attrs={'Driver': 'local', 'Options': {}})),
    )
    monkeypatch.setattr(resources, 'get_docker_client', lambda: client)
    monkeypatch.setattr(resources.managed_compose, 'storage_scope', lambda instance: storage)
    scope = resources.resource_scope(instance)
    selected = {'container_id': scope['container_id'], 'resources': request['resources'][:2]}
    backup = await resources.create_resource_backup(FakeSession(), instance, selected)
    (volumes / 'one' / '_data' / 'data.txt').write_text('changed')
    preview = resources.restore_preview(backup, instance)
    assert [(item['name'], item['status']) for item in preview['containers']] == [
        ('running-service', 'running'), ('stopped-service', 'exited'),
    ]
    stopped.status = 'running'
    with pytest.raises(HTTPException, match='恢复目标已变化'):
        resources._restore_files(backup, instance, preview['revision'])
    stopped.status = 'paused'
    with pytest.raises(HTTPException, match='无法安全恢复'):
        resources.restore_preview(backup, instance)
    stopped.status = 'exited'
    preview = resources.restore_preview(backup, instance)
    assert resources._restore_files(backup, instance, preview['revision']) is True
    assert (volumes / 'one' / '_data' / 'data.txt').read_text() == 'original-one'
    assert (running.status, running.stops, running.starts) == ('running', 1, 1)
    assert (stopped.status, stopped.stops, stopped.starts) == ('exited', 0, 0)


@pytest.mark.asyncio
async def test_scheduled_compose_backup_keeps_selected_volume_identity(backup_setup, monkeypatch):
    instance, request, storage, _, _, _ = backup_setup
    instance.config = {'runtime': 'compose', 'management': 'managed'}
    container = SimpleNamespace(
        id='compose-container', name='app', status='running',
        attrs={'Config': {'Labels': {'com.docker.compose.project': instance.compose_project}}},
    )
    client = SimpleNamespace(
        containers=SimpleNamespace(list=lambda **_: [container]),
        volumes=SimpleNamespace(get=lambda name: SimpleNamespace(attrs={'Driver': 'local', 'Options': {}})),
    )
    monkeypatch.setattr(resources, 'get_docker_client', lambda: client)
    monkeypatch.setattr(resources.managed_compose, 'storage_scope', lambda _: storage)

    class Session(FakeSession):
        async def get(self, model, identifier):
            if model is Server:
                return SimpleNamespace(auth_type='local-docker-socket')
            return instance if model is AppInstance and identifier == instance.id else None

    session = Session()
    scope = resources.resource_scope(instance)
    selection = {'container_id': scope['container_id'], 'resources': request['resources'][:2]}
    schedule = await backup_service.create_backup_schedule(
        session, name='Compose 数据', target_type='app', target_id=str(instance.id),
        interval_minutes=60, resource_selection=selection,
    )
    assert schedule.resource_selection == {'resources': request['resources'][:2]}
    container.status = 'exited'
    backup = await backup_service._run_schedule_backup(session, schedule)
    with zipfile.ZipFile(backup.path) as archive:
        assert archive.read('resources/0/data.txt') == b'original-one'
        assert archive.read('resources/1/data.txt') == b'original-two'
    storage['volumes'][0]['fingerprint'] = '9' * 64
    with pytest.raises(HTTPException, match='已变化或不可备份'):
        await backup_service._run_schedule_backup(session, schedule)


@pytest.mark.asyncio
async def test_schedule_requires_explicit_current_app_resources(backup_setup):
    instance, request, storage, _, _, _ = backup_setup

    class Session(FakeSession):
        async def get(self, model, identifier):
            if model is Server:
                return SimpleNamespace(auth_type='local-docker-socket')
            return instance if model is AppInstance and identifier == instance.id else None

    session = Session()
    with pytest.raises(HTTPException, match='请选择定时备份'):
        await backup_service.create_backup_schedule(
            session, name='数据', target_type='app', target_id=str(instance.id), interval_minutes=60,
        )
    storage['volumes'][0]['fingerprint'] = '9' * 64
    with pytest.raises(HTTPException, match='已变化或不可备份'):
        await backup_service.create_backup_schedule(
            session, name='数据', target_type='app', target_id=str(instance.id),
            interval_minutes=60, resource_selection=request,
        )


@pytest.mark.asyncio
async def test_existing_sqlite_schedules_keep_legacy_selection_on_migration():
    engine = create_async_engine('sqlite+aiosqlite:///:memory:')
    try:
        async with engine.begin() as connection:
            await connection.exec_driver_sql('CREATE TABLE backup_schedules (id INTEGER PRIMARY KEY, name TEXT NOT NULL)')
            await connection.exec_driver_sql("INSERT INTO backup_schedules (name) VALUES ('existing')")
            await _ensure_sqlite_schema(connection)
            row = (await connection.exec_driver_sql('SELECT name, resource_selection FROM backup_schedules')).one()
            assert row.name == 'existing' and row.resource_selection is None
    finally:
        await engine.dispose()
