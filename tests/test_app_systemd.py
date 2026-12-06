import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import marketplace
from app.core.database import Base
from app.models import AppInstance, OpsTask, Server
from app.services import app_systemd


@pytest.mark.asyncio
async def test_system_service_association_takeover_and_audited_action(monkeypatch):
    engine = create_async_engine('sqlite+aiosqlite:///:memory:')
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    state = {'active': 'active', 'sub': 'running', 'generation': 1}
    calls = []

    def execute(_runner, args, **_kwargs):
        calls.append(args)
        if args[0] == 'journalctl':
            return 'test log\n'
        if args[1] == 'show':
            return '\n'.join([
                'Id=example.service', 'Description=Example Service', 'LoadState=loaded',
                f'ActiveState={state["active"]}', f'SubState={state["sub"]}', 'UnitFileState=enabled',
                'FragmentPath=/etc/systemd/system/example.service', 'DropInPaths=',
                f'ActiveEnterTimestampMonotonic={state["generation"]}', 'ExecMainStartTimestampMonotonic=1',
            ])
        if args[1] in {'start', 'stop', 'restart'}:
            if args[1] == 'stop':
                state.update(active='inactive', sub='dead', generation=state['generation'] + 1)
            return ''
        raise AssertionError(args)

    monkeypatch.setattr(app_systemd, '_execute', execute)
    try:
        async with sessions() as session:
            server = Server(id=1, name='Local', host='localhost', auth_type='local-docker-socket')
            session.add(server)
            await session.flush()
            request = marketplace.AssociateServiceRequest(
                target_scope={'type': 'server', 'server_id': 1}, unit='example.service', name='Example',
            )
            associated = await marketplace.associate_system_service(request, session)
            row = await session.get(AppInstance, associated['instance_id'])
            assert row.config['management'] == 'associated'
            initial = await marketplace.system_service_details(row.id, session)
            with pytest.raises(HTTPException, match='仅关联'):
                await marketplace.system_service_action(
                    row.id, marketplace.SystemServiceActionRequest(action='stop', revision=initial['revision']), session,
                )
            state['generation'] += 1
            with pytest.raises(HTTPException, match='服务状态已变化'):
                await marketplace.take_over_system_service(row.id, marketplace.ComposeRevisionRequest(revision=initial['revision']), session)
            current = await marketplace.system_service_details(row.id, session)
            await marketplace.take_over_system_service(row.id, marketplace.ComposeRevisionRequest(revision=current['revision']), session)
            assert row.config['management'] == 'managed'
            stopped = await marketplace.system_service_action(
                row.id, marketplace.SystemServiceActionRequest(action='stop', revision=current['revision']), session,
            )
            assert stopped['service']['active'] == 'inactive'
            assert stopped['operation']['status'] == 'success'
            assert ['systemctl', 'stop', '--', 'example.service'] in calls
            with pytest.raises(HTTPException, match='服务状态已变化'):
                await marketplace.system_service_action(
                    row.id, marketplace.SystemServiceActionRequest(action='start', revision=current['revision']), session,
                )
            tasks = (await session.execute(select(OpsTask).order_by(OpsTask.id))).scalars().all()
            assert [task.status for task in tasks] == ['success', 'failed']
            assert ['systemctl', 'start', '--', 'example.service'] not in calls
            assert (await marketplace.system_service_logs(row.id, session))['logs'] == 'test log\n'
            await marketplace.unregister_system_service(row.id, session)
            assert state['active'] == 'inactive'
    finally:
        await engine.dispose()


def test_service_discovery_and_unit_validation(monkeypatch):
    def execute(_runner, args, **_kwargs):
        if args[1] == 'list-units':
            return 'ssh.service loaded active running OpenSSH Server\n'
        return 'ssh.service enabled enabled\nexample.service disabled enabled\n'

    monkeypatch.setattr(app_systemd, '_execute', execute)
    rows = app_systemd.discover(object())
    assert [(item['unit'], item['active']) for item in rows] == [('example.service', 'unknown'), ('ssh.service', 'active')]
    for invalid in ('--all.service', 'demo.service;reboot', '../ssh.service', 'ssh.socket'):
        with pytest.raises(HTTPException, match='名称无效'):
            app_systemd.validate_unit(invalid)
