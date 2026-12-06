import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api import marketplace as market_api
from app.models import AppInstance
from app.services import managed_compose as compose

PROJECT = 'stackpilot-compose-1234567890abcdef1234'


@pytest.fixture
def compose_context(tmp_path, monkeypatch):
    (tmp_path / 'base.yml').write_text('services:\n  app:\n    image: redis\n')
    (tmp_path / 'override.yml').write_text('services:\n  app:\n    command: sleep\n')
    (tmp_path / 'app.env').write_text('SECRET=private-value\n')
    (tmp_path / 'secret.txt').write_text('private-file')
    monkeypatch.setattr(compose.settings, 'host_root_dir', '/')
    model = {
        'services': {
            'app': {'image': 'redis:8-alpine', 'environment': {'SECRET': 'private-value'}, 'volumes': [{'type': 'volume', 'source': 'data', 'target': '/data'}]},
            'worker': {'image': 'redis:8-alpine'},
        },
        'volumes': {'data': {'name': PROJECT + '_data'}},
        'networks': {'default': {'name': PROJECT + '_default'}},
        'secrets': {'app-secret': {'file': str(tmp_path / 'secret.txt')}},
    }
    calls = []
    def run(project, context, args):
        calls.append((project, context, args))
        return 'app ' + 'a' * 64 + '\nworker ' + 'b' * 64 + '\n' if args == ['config', '--hash', '*'] else json.dumps(model)
    monkeypatch.setattr(compose, '_run', run)
    client = SimpleNamespace(
        containers=SimpleNamespace(list=lambda **_: []),
        networks=SimpleNamespace(list=lambda **_: []),
        volumes=SimpleNamespace(list=lambda **_: []),
    )
    monkeypatch.setattr(compose, 'get_docker_client', lambda: client)
    context = {'working_dir': str(tmp_path), 'files': ['base.yml', 'override.yml'], 'env_files': ['app.env'], 'profiles': ['extra']}
    return context, model, calls, client


def test_preview_uses_ordered_context_and_redacts_environment(compose_context):
    context, _, calls, _ = compose_context
    result = compose.preview(PROJECT, context)
    assert [item['name'] for item in result['services']] == ['app', 'worker']
    assert 'private-value' not in json.dumps(result)
    assert 'private-file' not in json.dumps(result)
    assert result['context']['files'] == [context['working_dir'] + '/base.yml', context['working_dir'] + '/override.yml']
    assert result['context']['env_files'] == [context['working_dir'] + '/app.env']
    assert all(call[1] == result['context'] for call in calls)
    command = compose._command(PROJECT, result['context'], ['up', '-d'])
    assert command.index(result['context']['files'][0]) < command.index(result['context']['files'][1])
    assert command[-2:] == ['up', '-d']
    assert '--env-file' in command and '--profile' in command


def test_preview_detects_file_environment_and_runtime_drift(compose_context):
    context, _, _, client = compose_context
    original = compose.preview(PROJECT, context)
    with open(context['env_files'][0] if context['env_files'][0].startswith('/') else context['working_dir'] + '/app.env', 'w') as stream:
        stream.write('SECRET=changed\n')
    assert compose.preview(PROJECT, context)['revision'] != original['revision']
    with open(context['working_dir'] + '/secret.txt', 'w') as stream:
        stream.write('changed')
    assert compose.preview(PROJECT, context)['revision'] != original['revision']
    client.containers.list = lambda **_: [SimpleNamespace(id='new-id', name='app-1', attrs={'Config': {'Labels': {'com.docker.compose.service': 'app', 'com.docker.compose.config-hash': 'c' * 64}}, 'State': {'Status': 'running'}})]
    changed = compose.preview(PROJECT, context)
    assert changed['runtime_revision'] != original['runtime_revision']
    assert changed['containers'][0]['drift'] is True


def test_action_rejects_changed_sources_or_resources(compose_context):
    context, _, calls, client = compose_context
    original = compose.preview(PROJECT, context)
    row = AppInstance(compose_project=PROJECT, config={'runtime': 'compose', 'management': 'managed', 'compose_context': context, 'compose_revision': original['revision']})
    client.networks.list = lambda **_: [SimpleNamespace(id='network', name='network')]
    with pytest.raises(HTTPException, match='运行资源已变化'):
        compose.action(row, 'up', original['revision'], original['runtime_revision'])
    assert not any(call[2] == ['up', '-d'] for call in calls)
    client.networks.list = lambda **_: []
    with open(context['working_dir'] + '/override.yml', 'a') as stream:
        stream.write('# changed\n')
    with pytest.raises(HTTPException, match='配置已变化'):
        compose.action(row, 'up', original['revision'], original['runtime_revision'])
    assert not any(call[2] == ['up', '-d'] for call in calls)


def test_compose_uninstall_command_retains_volumes(compose_context):
    context, _, calls, _ = compose_context
    original = compose.preview(PROJECT, context)
    row = AppInstance(compose_project=PROJECT, config={
        'runtime': 'compose', 'management': 'managed', 'compose_context': context, 'compose_revision': original['revision'],
    })
    compose.action(row, 'down', original['revision'], original['runtime_revision'])
    assert calls[-1][2] == ['down', '--remove-orphans']
    assert '--volumes' not in calls[-1][2]


def test_compose_storage_prevents_external_and_unknown_deletion(monkeypatch):
    row = AppInstance(compose_project=PROJECT, config={
        'runtime': 'compose', 'management': 'managed',
        'compose_volumes': [{'name': 'shared', 'external': True}],
    })
    preview = {'volumes': [
        {'name': 'owned', 'removable': True, 'reason': ''},
        {'name': 'shared', 'removable': True, 'reason': ''},
        {'name': 'unknown', 'removable': True, 'reason': ''},
    ], 'binds': [{'path': '/srv/app', 'removable': True, 'reason': '', '_resolved': '/srv/app'}]}
    monkeypatch.setattr(compose.compose_storage_service, 'compose_storage_preview', lambda *_: preview)
    def volume(name):
        labels = {'com.docker.compose.project': PROJECT, 'com.docker.compose.volume': name} if name != 'unknown' else {}
        return SimpleNamespace(attrs={'Labels': labels})
    monkeypatch.setattr(compose, 'get_docker_client', lambda: SimpleNamespace(volumes=SimpleNamespace(get=volume)))
    result = compose.public_storage_scope(row)
    assert result['volumes'][0]['removable']
    assert not result['volumes'][1]['removable'] and '外部' in result['volumes'][1]['reason']
    assert not result['volumes'][2]['removable'] and '归属' in result['volumes'][2]['reason']
    assert not result['binds'][0]['removable'] and '_resolved' not in result['binds'][0]


def test_compose_rejects_unsupported_build_and_invalid_context(compose_context):
    context, model, _, _ = compose_context
    model['services']['app']['build'] = {'context': '.', 'additional_contexts': {'other': 'https://example.com'}}
    with pytest.raises(HTTPException, match='附加上下文'):
        compose.preview(PROJECT, context)
    with pytest.raises(HTTPException, match='宿主机绝对路径'):
        compose.normalize_context({**context, 'working_dir': 'relative'})
    with pytest.raises(HTTPException, match='不能重复'):
        compose.normalize_context({**context, 'files': ['base.yml', 'base.yml']})


def test_local_build_context_and_registry_credentials_are_fingerprinted(compose_context, tmp_path):
    context, model, calls, _ = compose_context
    build_dir = tmp_path / 'build'
    build_dir.mkdir()
    (build_dir / 'Dockerfile').write_text('FROM redis:8-alpine\n')
    credentials = tmp_path / 'registry'
    credentials.mkdir()
    (credentials / 'config.json').write_text('{"auths":{"registry.example":{"auth":"private-value"}}}')
    model['services']['app']['build'] = {'context': str(build_dir), 'dockerfile': 'Dockerfile'}
    context = {**context, 'registry_config_dir': str(credentials)}
    initial = compose.preview(PROJECT, context)
    assert initial['builds'][0]['context'] == str(build_dir)
    assert initial['context']['registry_config_dir'] == str(credentials)
    assert 'private-value' not in json.dumps(initial)
    (build_dir / 'Dockerfile').write_text('FROM redis:8-alpine\nLABEL changed=true\n')
    updated = compose.preview(PROJECT, context)
    assert updated['revision'] != initial['revision']
    (credentials / 'config.json').write_text('{"auths":{"registry.example":{"auth":"new-value"}}}')
    changed_credentials = compose.preview(PROJECT, context)
    assert changed_credentials['revision'] != updated['revision']
    row = AppInstance(compose_project=PROJECT, config={
        'runtime': 'compose', 'management': 'managed', 'compose_context': context,
        'compose_revision': changed_credentials['revision'],
    })
    compose.action(row, 'up', changed_credentials['revision'], changed_credentials['runtime_revision'])
    assert calls[-1][2] == ['up', '-d', '--build']
    (build_dir / 'link').symlink_to(tmp_path / 'secret.txt')
    with pytest.raises(HTTPException, match='符号链接'):
        compose.preview(PROJECT, context)


def test_source_editor_preserves_order_and_checks_revision(compose_context, monkeypatch, tmp_path):
    context, _, _, _ = compose_context
    normalized = compose.normalize_context(context)
    row = AppInstance(id=8, compose_project=PROJECT, config={'runtime': 'compose', 'management': 'managed', 'compose_context': normalized})
    monkeypatch.setattr(compose.settings, 'compose_host_write_enabled', True)
    monkeypatch.setattr(compose.settings, 'backup_dir', str(tmp_path / 'backups'))
    files = compose.source_files(row)
    assert [item['name'] for item in files] == ['base.yml', 'override.yml']
    assert all(item['editable'] for item in files)
    original = compose.source_config(row, normalized['files'][1])
    edited = '# overlay comment\nvolumes:\n  extra:\n    external: true\n'
    result = compose.save_source_file(row, normalized['files'][1], original['content_sha256'], edited)
    assert (tmp_path / 'override.yml').read_text() == edited
    assert Path(result['backup_path']).read_text() == original['content']
    assert (Path(result['backup_path']).stat().st_mode & 0o777) == 0o600
    with pytest.raises(HTTPException, match='已发生变化'):
        compose.save_source_file(row, normalized['files'][1], original['content_sha256'], 'different')


def test_source_editor_refuses_symlink_and_hardlinked_files(compose_context, monkeypatch, tmp_path):
    context, _, _, _ = compose_context
    monkeypatch.setattr(compose.settings, 'compose_host_write_enabled', True)
    (tmp_path / 'linked.yml').symlink_to(tmp_path / 'base.yml')
    (tmp_path / 'hard.yml').hardlink_to(tmp_path / 'override.yml')
    normalized = compose.normalize_context({**context, 'files': ['linked.yml', 'hard.yml']})
    row = AppInstance(id=8, compose_project=PROJECT, config={'runtime': 'compose', 'management': 'managed', 'compose_context': normalized})
    files = compose.source_files(row)
    assert all(not item['editable'] for item in files)
    with pytest.raises(HTTPException, match='不能保存'):
        compose.save_source_file(row, normalized['files'][0], compose.source_config(row, normalized['files'][0])['content_sha256'], 'changed')


@pytest.mark.asyncio
async def test_takeover_requires_unchanged_sources_and_resources(compose_context):
    context, _, calls, client = compose_context
    project = 'casa-glances'
    labels = {
        'com.docker.compose.service': 'app',
        'com.docker.compose.config-hash': 'a' * 64,
        'com.docker.compose.project.working_dir': context['working_dir'],
        'com.docker.compose.project.config_files': 'base.yml,override.yml',
    }
    container = SimpleNamespace(
        id='external-id', name='external-app',
        attrs={'Config': {'Labels': labels}, 'State': {'Status': 'running'}},
    )
    client.containers.list = lambda **_: [container]
    row = AppInstance(
        id=51, server_id=1, compose_project=project, install_path='',
        config={'runtime': 'compose', 'management': 'associated'},
    )

    class Session:
        async def get(self, model, _item_id):
            return row if model is AppInstance else SimpleNamespace(auth_type='local-docker-socket')

        def add(self, _item):
            pass

        async def flush(self):
            pass

    session = Session()
    request = market_api.ComposeContextRequest(**context)
    initial = await market_api.preview_compose_takeover(row.id, request, session)
    assert initial['containers'][0]['source_match'] == 'match'
    assert not initial['containers'][0]['drift']
    payload = market_api.ComposeTakeoverRequest(
        context=request, revision=initial['revision'], runtime_revision=initial['runtime_revision'],
    )
    (Path(context['working_dir']) / 'app.env').write_text('SECRET=changed\n')
    with pytest.raises(HTTPException, match='配置已变化'):
        await market_api.take_over_compose(row.id, payload, session)
    assert row.config['management'] == 'associated'
    refreshed = await market_api.preview_compose_takeover(row.id, request, session)
    payload.revision = refreshed['revision']
    payload.runtime_revision = refreshed['runtime_revision']
    container.attrs['State']['Status'] = 'exited'
    with pytest.raises(HTTPException, match='运行资源已变化'):
        await market_api.take_over_compose(row.id, payload, session)
    assert row.config['management'] == 'associated'
    refreshed = await market_api.preview_compose_takeover(row.id, request, session)
    payload.revision = refreshed['revision']
    payload.runtime_revision = refreshed['runtime_revision']
    await market_api.take_over_compose(row.id, payload, session)
    assert row.config['management'] == 'managed'
    assert row.config['compose_context'] == refreshed['context']
    assert row.config['compose_revision'] == refreshed['revision']
    assert not any(call[2] in (['up', '-d'], ['stop'], ['down', '--remove-orphans']) for call in calls)
    with pytest.raises(HTTPException, match='只有仅关联'):
        await market_api.take_over_compose(row.id, payload, session)


def test_takeover_preview_reports_different_or_unknown_source(compose_context):
    context, _, _, client = compose_context
    labels = {
        'com.docker.compose.service': 'app',
        'com.docker.compose.config-hash': 'a' * 64,
        'com.docker.compose.project.working_dir': context['working_dir'],
        'com.docker.compose.project.config_files': 'override.yml,base.yml',
    }
    container = SimpleNamespace(
        id='external-id', name='external-app',
        attrs={'Config': {'Labels': labels}, 'State': {'Status': 'running'}},
    )
    client.containers.list = lambda **_: [container]
    row = AppInstance(compose_project='external-app', config={'runtime': 'compose', 'management': 'associated'})
    assert compose.takeover_preview(row, context)['containers'][0]['source_match'] == 'different'
    labels.pop('com.docker.compose.project.config_files')
    assert compose.takeover_preview(row, context)['containers'][0]['source_match'] == 'unknown'
    assert compose._command('external-app', compose.normalize_context(context), ['stop'])[-1] == 'stop'
    with pytest.raises(HTTPException, match='项目标识无效'):
        compose._command('../unsafe', compose.normalize_context(context), ['stop'])


@pytest.mark.asyncio
async def test_compose_context_edit_rechecks_old_new_and_runtime(compose_context):
    context, _, _, client = compose_context
    current = compose.preview(PROJECT, context)
    row = AppInstance(id=52, server_id=1, compose_project=PROJECT, config={
        'runtime': 'compose', 'management': 'managed', 'compose_context': current['context'],
        'compose_revision': current['revision'],
    })

    class Session:
        async def get(self, model, _item_id):
            return row if model is AppInstance else SimpleNamespace(auth_type='local-docker-socket')

        def add(self, _item):
            pass

        async def flush(self):
            pass

    session = Session()
    changed_context = {**context, 'profiles': ['other']}
    request = market_api.ComposeContextChangeRequest(
        context=market_api.ComposeContextRequest(**changed_context),
        base_revision=current['revision'], runtime_revision=current['runtime_revision'],
    )
    proposed = await market_api.preview_compose_context_change(row.id, request, session)
    save = market_api.ComposeContextSaveRequest(**request.model_dump(), revision=proposed['revision'])
    client.networks.list = lambda **_: [SimpleNamespace(id='new-network', name='new-network')]
    with pytest.raises(HTTPException, match='运行资源已变化'):
        await market_api.save_compose_context_change(row.id, save, session)
    assert row.config['compose_context']['profiles'] == ['extra']
    client.networks.list = lambda **_: []
    (Path(context['working_dir']) / 'app.env').write_text('SECRET=changed\n')
    with pytest.raises(HTTPException, match='当前 Compose 配置已变化'):
        await market_api.save_compose_context_change(row.id, save, session)
    (Path(context['working_dir']) / 'app.env').write_text('SECRET=private-value\n')
    await market_api.save_compose_context_change(row.id, save, session)
    assert row.config['compose_context']['profiles'] == ['other']
    assert row.config['compose_revision'] == proposed['revision']


def test_compose_pull_and_pull_up_actions_and_timeouts(compose_context, tmp_path):
    context, model, calls, _ = compose_context
    assert compose._command_timeout(['up', '-d']) == max(120, compose.settings.docker_timeout * 20)
    assert compose._command_timeout(['pull']) == max(600, compose.settings.docker_timeout * 30)
    assert compose._command_timeout(['pull', '--ignore-buildable']) == max(600, compose.settings.docker_timeout * 30)

    initial = compose.preview(PROJECT, context)
    row = AppInstance(compose_project=PROJECT, config={
        'runtime': 'compose', 'management': 'managed', 'compose_context': initial['context'],
        'compose_revision': initial['revision'],
    })

    calls.clear()
    compose.action(row, 'pull', initial['revision'], initial['runtime_revision'])
    assert calls[-1][2] == ['pull']

    calls.clear()
    compose.action(row, 'pull_up', initial['revision'], initial['runtime_revision'])
    assert [c[2] for c in calls[-2:]] == [['pull'], ['up', '-d']]

    # With local build services, pull ignores buildable and pull_up rebuilds cleanly
    build_dir = tmp_path / 'build'
    build_dir.mkdir()
    (build_dir / 'Dockerfile').write_text('FROM redis:8-alpine\n')
    model['services']['app']['build'] = {'context': str(build_dir), 'dockerfile': 'Dockerfile'}
    with_build = compose.preview(PROJECT, context)
    row.config = {**row.config, 'compose_revision': with_build['revision']}

    calls.clear()
    compose.action(row, 'pull', with_build['revision'], with_build['runtime_revision'])
    assert calls[-1][2] == ['pull', '--ignore-buildable']

    calls.clear()
    compose.action(row, 'pull_up', with_build['revision'], with_build['runtime_revision'])
    assert [c[2] for c in calls[-2:]] == [['pull', '--ignore-buildable'], ['up', '-d', '--build']]

    # Stale revision rejected for both pull and pull_up
    with pytest.raises(HTTPException, match='配置已变化'):
        compose.action(row, 'pull', initial['revision'], with_build['runtime_revision'])
    with pytest.raises(HTTPException, match='配置已变化'):
        compose.action(row, 'pull_up', initial['revision'], with_build['runtime_revision'])


@pytest.mark.asyncio
async def test_compose_instance_action_api_preserves_status_on_pull(compose_context):
    context, _, calls, _ = compose_context
    current = compose.preview(PROJECT, context)
    row = AppInstance(id=53, server_id=1, compose_project=PROJECT, status='exited', config={
        'runtime': 'compose', 'management': 'managed', 'compose_context': current['context'],
        'compose_revision': current['revision'],
    })

    class Session:
        async def get(self, model, _item_id):
            return row if model is AppInstance else SimpleNamespace(auth_type='local-docker-socket')

        def add(self, _item):
            pass

        async def flush(self):
            pass

    session = Session()
    pull_req = market_api.ComposeInstanceActionRequest(
        action='pull', revision=current['revision'], runtime_revision=current['runtime_revision'],
    )
    res_pull = await market_api.compose_instance_action(row.id, pull_req, session)
    assert res_pull == {'instance_id': row.id, 'project': PROJECT, 'action': 'pull'}
    assert row.status == 'exited'

    pull_up_req = market_api.ComposeInstanceActionRequest(
        action='pull_up', revision=current['revision'], runtime_revision=current['runtime_revision'],
    )
    res_update = await market_api.compose_instance_action(row.id, pull_up_req, session)
    assert res_update == {'instance_id': row.id, 'project': PROJECT, 'action': 'pull_up'}
    assert row.status == 'running'
    assert [c[2] for c in calls[-2:]] == [['pull'], ['up', '-d']]
