import copy
import json

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import marketplace
from app.core.database import Base
from app.models import AppTemplateRecord
from app.services import app_catalog_sources, app_market


def manifest():
    template = copy.deepcopy(app_market.APP_TEMPLATES[0])
    template.update(key='community-example', name='Community Example', image='nginx:stable-alpine')
    return {
        'schema_version': 1,
        'source': {'key': 'community', 'name': 'Community', 'maintainer': 'Example Maintainer', 'version': '1'},
        'templates': [template],
    }


@pytest.mark.asyncio
async def test_source_import_update_collision_and_queued_install_drift():
    engine = create_async_engine('sqlite+aiosqlite:///:memory:')
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions() as session:
            payload = manifest()
            text = json.dumps(payload)
            _, preview, _ = await app_catalog_sources.inspect(session, text)
            assert preview['added'] == ['community-example']
            await app_catalog_sources.save(session, text, preview['revision'])
            apps = await app_market.list_templates(session)
            installed_template = next(item for item in apps if item['key'] == 'community-example')
            assert installed_template['source']['kind'] == 'external'
            queued = await app_market.queue_app_install(
                session, server_id=1, app_key='community-example', name='Example', host_port=32001,
                expected_template_revision=installed_template['template_revision'],
            )
            previous_revision = queued['task'].result['template_revision']
            payload['templates'][0]['image'] = 'nginx:alpine'
            changed = json.dumps(payload)
            _, update, _ = await app_catalog_sources.inspect(session, changed)
            assert update['changed'] == ['community-example']
            await app_catalog_sources.save(session, changed, update['revision'])
            with pytest.raises(HTTPException, match='应用源已变化'):
                await app_catalog_sources.save(session, text, preview['revision'])
            with pytest.raises(HTTPException, match='应用模板已变化'):
                await app_market.install_app(
                    session, server_id=1, app_key='community-example', name='Example', host_port=32001,
                    expected_template_revision=previous_revision,
                )
            conflict = manifest()
            conflict['source']['key'] = 'other-source'
            with pytest.raises(HTTPException, match='模板标识已存在'):
                await app_catalog_sources.inspect(session, json.dumps(conflict))
            session.add(AppTemplateRecord(
                key='custom-example', name='Custom', category='Custom', description='Custom',
                image='nginx', version='1', default_port=32111, container_port=80,
                risk_level='medium', capabilities=[], volumes=[],
            ))
            await session.flush()
            conflict['templates'][0]['key'] = 'custom-example'
            with pytest.raises(HTTPException, match='模板标识已存在'):
                await app_catalog_sources.inspect(session, json.dumps(conflict))
    finally:
        await engine.dispose()


def test_source_rejects_unsupported_scripts_and_unsafe_mounts():
    payload = manifest()
    payload['templates'][0]['install_script'] = 'echo nope'
    with pytest.raises(HTTPException, match='不支持的字段'):
        app_catalog_sources._decode(json.dumps(payload))
    payload = manifest()
    payload['templates'][0]['volumes'] = ['/data/../etc']
    with pytest.raises(HTTPException, match='挂载目录无效'):
        app_catalog_sources._decode(json.dumps(payload))
    payload = manifest()
    payload['templates'][0]['runtime_options'] = {'unknown': True}
    with pytest.raises(HTTPException, match='不支持的运行选项'):
        app_catalog_sources._decode(json.dumps(payload))


def test_import_converts_legacy_mount_switches_to_regular_mounts():
    payload = manifest()
    payload['templates'][0]['runtime_options'] = {'host_pid': True, 'docker_socket': True, 'host_mnt': False}
    result = app_catalog_sources._decode(json.dumps(payload))['templates'][0]
    assert result['runtime_options'] == {'host_pid': True}
    assert result['mounts'] == [{
        'type': 'bind', 'source': '/var/run/docker.sock', 'destination': '/var/run/docker.sock',
        'read_only': True, 'description': '',
    }]


@pytest.mark.asyncio
async def test_custom_template_round_trip_and_stale_update():
    engine = create_async_engine('sqlite+aiosqlite:///:memory:')
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions() as session:
            payload = {
                'key': 'custom-example', 'name': 'Example', 'category': '监控', 'description': '示例服务',
                'image': 'example:1', 'version': '1', 'default_port': 32121, 'container_port': 8080,
                'risk_level': 'high', 'capabilities': ['监控'], 'volumes': ['/data'],
                'environment_fields': [{'key': 'SECRET', 'label': '密钥', 'type': 'password', 'required': True}],
                'runtime_options': {'host_pid': True, 'host_network': False},
                'mounts': [{'type': 'bind', 'source': '/var/run/docker.sock', 'destination': '/var/run/docker.sock',
                            'read_only': True, 'description': 'Docker 信息'}],
            }
            created = await marketplace.create_template(marketplace.AppTemplateRequest(**payload), session)
            assert created['environment_fields'] == payload['environment_fields']
            assert created['runtime_options'] == payload['runtime_options']
            assert created['mounts'] == payload['mounts']
            payload['image'] = 'example:2'
            payload['environment_fields'][0]['required'] = False
            payload['mounts'][0]['source'] = '/run/docker.sock'
            updated = await marketplace.update_template(
                'custom-example', marketplace.AppTemplateUpdateRequest(**payload, revision=created['template_revision']), session,
            )
            assert updated['image'] == 'example:2'
            assert not updated['environment_fields'][0]['required']
            assert updated['mounts'][0]['source'] == '/run/docker.sock'
            assert updated['template_revision'] != created['template_revision']
            with pytest.raises(HTTPException, match='模板已变化'):
                await marketplace.update_template(
                    'custom-example', marketplace.AppTemplateUpdateRequest(**payload, revision=created['template_revision']), session,
                )
            assert (await app_market.get_template(session, 'custom-example'))['image'] == 'example:2'
    finally:
        await engine.dispose()
