from __future__ import annotations

import asyncio
import base64
import hashlib
import shlex
import socket
import threading
import time
from types import SimpleNamespace

import httpx
import paramiko
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import vps as vps_api
from app.core.database import Base, get_session
from app.core.deps import get_current_user, require_admin
from app.main import app
from app.models import AppInstance, Server
from app.services import credential_service, vps_service

PRIVATE_KEY = '-----BEGIN PRIVATE KEY-----\ntest-key-material\n-----END PRIVATE KEY-----'
PASSWORD = 'one-time-password-test'
HOST_FINGERPRINT = 'SHA256:current-host'
REAL_CONFIGURE_ACCESS = vps_service._configure_vps_access_with_password


@pytest_asyncio.fixture
async def setup(tmp_path, monkeypatch):
    engine = create_async_engine(f'sqlite+aiosqlite:///{tmp_path / "bootstrap.db"}')
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def get_test_session():
        async with factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    async def admin():
        return SimpleNamespace(id=1, role='admin', is_active=True)

    def fake_access(payload, password):
        assert password == PASSWORD
        return {
            'steps': [
                {'label': '生成密钥', 'status': 'done', 'detail': '密钥已生成'},
                {'label': '密码连接', 'status': 'done', 'detail': '已连接'},
                {'label': '写入公钥', 'status': 'done', 'detail': '已写入'},
                {'label': '免密复验', 'status': 'done', 'detail': '连接成功'},
            ],
            'key': {'fingerprint': 'SHA256:public-key', 'public_key_path': ''},
            'private_key': PRIVATE_KEY,
            'host_key_fingerprint': HOST_FINGERPRINT,
            'probe_result': {'status': 'available', 'summary': '连接成功', 'detected': {}},
        }

    calls = []

    def fake_install(server, config):
        calls.append((server, config))
        return {
            'status': 'success',
            'steps': [
                {'label': '安装脚本', 'status': 'done', 'detail': '安装成功'},
                {'label': '安装验证', 'status': 'done', 'detail': '验证成功'},
            ],
            'probe_result': {
                'status': 'available', 'summary': '验证成功',
                'detected': {'sing_box_status': 'running', 'sing_box_version': 'sing-box version 1.14.4'},
            },
        }

    monkeypatch.setattr(vps_service, '_configure_vps_access_with_password', fake_access)
    monkeypatch.setattr(vps_api, 'run_sing_box_plus_install', fake_install)
    monkeypatch.setattr(vps_api, 'SessionLocal', factory)
    app.dependency_overrides[get_session] = get_test_session
    app.dependency_overrides[get_current_user] = admin
    app.dependency_overrides[require_admin] = admin
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        yield SimpleNamespace(client=client, factory=factory, calls=calls)
    app.dependency_overrides.clear()
    await engine.dispose()


def payload(*, run_install=True, confirm_install=True):
    return {
        'name': 'test-vps', 'host': '192.0.2.42', 'port': 22, 'ssh_user': 'root',
        'password': PASSWORD, 'run_install': run_install, 'confirm_install': confirm_install,
        'config': {
            'node_name': 'safe-node', 'region_label': 'test-region', 'protocols': ['VLESS', 'Hysteria2'],
            'sni': 'example.org', 'web_entry': 'disabled', 'expected_node_host': '192.0.2.42',
        },
    }


@pytest.mark.asyncio
async def test_bootstrap_same_host_keeps_deployment_server_and_its_apps(setup):
    async with setup.factory() as session:
        local = Server(
            name='host', host='192.0.2.42', port=22, ssh_user='root', auth_type='local-docker-socket',
        )
        session.add(local)
        await session.flush()
        local_id = local.id
        session.add(AppInstance(
            server_id=local_id, app_key='glances', name='Glances', version='4',
            compose_project='glances', install_path='', config={'runtime': 'docker'},
        ))
        await session.commit()

    response = await setup.client.post('/api/vps/bootstrap', json=payload(run_install=False))
    assert response.status_code == 200
    assert response.json()['server']['id'] != local_id
    assert response.json()['server']['auth_type'] == 'ssh-key'
    async with setup.factory() as session:
        local = await session.get(Server, local_id)
        assert local.name == 'host'
        assert local.auth_type == 'local-docker-socket'
        assert (await session.get(AppInstance, 1)).server_id == local_id

    repeated = await setup.client.post('/api/vps/bootstrap', json=payload(run_install=False))
    assert repeated.status_code == 200
    assert repeated.json()['server']['id'] == response.json()['server']['id']


@pytest.mark.asyncio
async def test_confirmed_install_waits_for_host_key_then_runs_once_with_original_config(setup):
    start = await setup.client.post('/api/vps/bootstrap', json=payload())
    assert start.status_code == 200
    data = start.json()
    assert data['status'] == 'waiting_confirmation'
    assert data['host_key_probe']['fingerprint'] == HOST_FINGERPRINT
    assert not setup.calls
    assert PASSWORD not in start.text and PRIVATE_KEY not in start.text
    operation_id = data['operation']['id']

    confirmed = await setup.client.post(
        f'/api/vps/bootstrap/{operation_id}/confirm-host-key', json={'fingerprint': HOST_FINGERPRINT},
    )
    assert confirmed.status_code == 200
    assert confirmed.json()['status'] == 'running'
    assert len(setup.calls) == 1
    snapshot, config = setup.calls[0]
    assert snapshot.credential_host_key_status == 'trusted'
    assert snapshot.credential_host_key_fingerprint == HOST_FINGERPRINT
    assert snapshot.execution_private_key == PRIVATE_KEY
    assert config == payload()['config']

    progress = await setup.client.get(f'/api/vps/bootstrap/{operation_id}')
    assert progress.status_code == 200
    assert progress.json()['status'] == 'success'
    assert progress.json()['server']['sing_box_version'] == 'sing-box version 1.14.4'
    assert [step['status'] for step in progress.json()['steps'][-3:]] == ['done', 'done', 'done']
    assert PASSWORD not in progress.text and PRIVATE_KEY not in progress.text

    repeated = await setup.client.post(
        f'/api/vps/bootstrap/{operation_id}/confirm-host-key', json={'fingerprint': HOST_FINGERPRINT},
    )
    assert repeated.status_code == 200 and repeated.json()['status'] == 'success'
    assert len(setup.calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(('run_install', 'confirm_install', 'expected_status'), [
    (False, False, 'success'),
    (True, False, 'waiting_confirmation'),
])
async def test_confirm_never_runs_unrequested_or_unconfirmed_install(setup, run_install, confirm_install, expected_status):
    started = (await setup.client.post('/api/vps/bootstrap', json=payload(run_install=run_install, confirm_install=confirm_install))).json()
    confirmed = await setup.client.post(
        f'/api/vps/bootstrap/{started["operation"]["id"]}/confirm-host-key', json={'fingerprint': HOST_FINGERPRINT},
    )
    assert confirmed.status_code == 200
    assert confirmed.json()['status'] == expected_status
    assert confirmed.json()['credential_status']['host_key_status'] == 'trusted'
    assert not setup.calls


@pytest.mark.asyncio
async def test_wrong_host_fingerprint_is_rejected_without_install(setup):
    started = (await setup.client.post('/api/vps/bootstrap', json=payload())).json()
    response = await setup.client.post(
        f'/api/vps/bootstrap/{started["operation"]["id"]}/confirm-host-key', json={'fingerprint': 'SHA256:wrong'},
    )
    assert response.status_code == 409
    progress = (await setup.client.get(f'/api/vps/bootstrap/{started["operation"]["id"]}')).json()
    assert progress['credential_status']['host_key_status'] == 'pending_trust'
    assert not setup.calls


@pytest.mark.asyncio
async def test_changed_credential_cannot_resume_old_bootstrap(setup):
    started = (await setup.client.post('/api/vps/bootstrap', json=payload())).json()
    async with setup.factory() as session:
        credential = await credential_service.get_server_credential(session, started['server']['id'])
        credential.fingerprint = 'SHA256:replacement'
        await session.commit()
    response = await setup.client.post(
        f'/api/vps/bootstrap/{started["operation"]["id"]}/confirm-host-key', json={'fingerprint': HOST_FINGERPRINT},
    )
    assert response.status_code == 409
    assert not setup.calls


@pytest.mark.asyncio
async def test_failed_install_is_recorded_and_not_retried_by_duplicate_confirmation(setup, monkeypatch):
    def fail_install(server, config):
        raise RuntimeError(f'安装器故障 {PRIVATE_KEY}')

    monkeypatch.setattr(vps_api, 'run_sing_box_plus_install', fail_install)
    started = (await setup.client.post('/api/vps/bootstrap', json=payload())).json()
    path = f'/api/vps/bootstrap/{started["operation"]["id"]}/confirm-host-key'
    response = await setup.client.post(path, json={'fingerprint': HOST_FINGERPRINT})
    assert response.status_code == 200
    progress = (await setup.client.get(f'/api/vps/bootstrap/{started["operation"]["id"]}')).json()
    assert progress['status'] == 'failed'
    assert progress['steps'][-2]['detail'] == '安装执行异常（RuntimeError）'
    assert PRIVATE_KEY not in str(progress)
    assert (await setup.client.post(path, json={'fingerprint': HOST_FINGERPRINT})).json()['status'] == 'failed'


@pytest.mark.asyncio
async def test_rotated_host_key_shows_new_and_old_then_rechecks_before_install(setup, monkeypatch):
    async with setup.factory() as session:
        server = Server(name='existing', host='192.0.2.42', port=22, ssh_user='root', auth_type='ssh-key')
        session.add(server)
        await session.flush()
        await credential_service.save_server_private_key(
            session, server, username='root', private_key=PRIVATE_KEY,
            host_key_fingerprint='SHA256:old-host', trust_host_key=True,
        )
        await session.commit()
    monkeypatch.setattr(credential_service, 'collect_server_host_key_fingerprint', lambda _: HOST_FINGERPRINT)
    started = (await setup.client.post('/api/vps/bootstrap', json=payload())).json()
    assert started['host_key_probe'] == {
        'fingerprint': HOST_FINGERPRINT, 'previous_fingerprint': 'SHA256:old-host', 'changed': True,
    }
    assert started['credential_status']['host_key_status'] == 'fingerprint_mismatch'
    confirmed = await setup.client.post(
        f'/api/vps/bootstrap/{started["operation"]["id"]}/confirm-host-key', json={'fingerprint': HOST_FINGERPRINT},
    )
    assert confirmed.status_code == 200
    assert len(setup.calls) == 1
    assert setup.calls[0][0].credential_host_key_fingerprint == HOST_FINGERPRINT


@pytest.mark.asyncio
async def test_concurrent_confirmations_do_not_launch_install_twice(setup, monkeypatch):
    initial_install = vps_api.run_sing_box_plus_install

    def slow_install(server, config):
        time.sleep(0.2)
        return initial_install(server, config)

    monkeypatch.setattr(vps_api, 'run_sing_box_plus_install', slow_install)
    started = (await setup.client.post('/api/vps/bootstrap', json=payload())).json()
    path = f'/api/vps/bootstrap/{started["operation"]["id"]}/confirm-host-key'
    first, second = await asyncio.gather(*[
        setup.client.post(path, json={'fingerprint': HOST_FINGERPRINT}) for _ in range(2)
    ])
    assert first.status_code in {200, 409}
    assert second.status_code in {200, 409}
    assert 200 in {first.status_code, second.status_code}
    assert len(setup.calls) == 1


@pytest.mark.asyncio
async def test_real_password_to_key_bootstrap_on_nonstandard_port_continues_after_confirmation(setup, monkeypatch):
    host_key = paramiko.RSAKey.generate(2048)
    listener = socket.socket()
    listener.bind(('127.0.0.1', 0))
    listener.listen(8)
    listener.settimeout(0.2)
    stopped = threading.Event()
    authorized_keys: set[str] = set()
    commands: list[bytes] = []
    transports: list[paramiko.Transport] = []

    class LocalSshServer(paramiko.ServerInterface):
        def __init__(self):
            self.command = b''
            self.ready = threading.Event()

        def get_allowed_auths(self, username):
            return 'password,publickey'

        def check_auth_password(self, username, password):
            return paramiko.AUTH_SUCCESSFUL if username == 'root' and password == 'local-test-password' else paramiko.AUTH_FAILED

        def check_auth_publickey(self, username, key):
            return paramiko.AUTH_SUCCESSFUL if username == 'root' and key.get_base64() in authorized_keys else paramiko.AUTH_FAILED

        def check_channel_request(self, kind, chanid):
            return paramiko.OPEN_SUCCEEDED if kind == 'session' else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

        def check_channel_exec_request(self, channel, command):
            self.command = command
            commands.append(command)
            self.ready.set()
            return True

    def serve():
        while not stopped.is_set():
            try:
                connection, _ = listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            transport = paramiko.Transport(connection)
            transports.append(transport)
            transport.add_server_key(host_key)
            handler = LocalSshServer()
            try:
                transport.start_server(server=handler)
                channel = transport.accept(4)
                if channel is None or not handler.ready.wait(4):
                    continue
                command = handler.command.decode('utf-8')
                if 'authorized_keys' in command:
                    assignment = next(line for line in command.splitlines() if line.startswith('KEY='))
                    public_key = shlex.split(assignment)[0].removeprefix('KEY=')
                    authorized_keys.add(public_key.split()[1])
                    channel.sendall(b'authorized_keys=added\n')
                elif "printf 'ok" in command:
                    channel.sendall(b'ok\n')
                else:
                    channel.sendall(b'unexpected command\n')
                channel.send_exit_status(0)
                channel.shutdown_write()
                channel.close()
            except (EOFError, OSError, paramiko.SSHException):
                pass
            finally:
                transport.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    monkeypatch.setattr(vps_service, '_configure_vps_access_with_password', REAL_CONFIGURE_ACCESS)
    request = payload()
    request.update(host='127.0.0.1', port=listener.getsockname()[1], password='local-test-password')
    try:
        started = await setup.client.post('/api/vps/bootstrap', json=request)
        assert started.status_code == 200, started.text
        result = started.json()
        expected = 'SHA256:' + base64.b64encode(hashlib.sha256(host_key.asbytes()).digest()).decode().rstrip('=')
        assert result['status'] == 'waiting_confirmation'
        assert result['host_key_probe']['fingerprint'] == expected
        assert len(commands) == 2 and len(authorized_keys) == 1
        assert not setup.calls
        confirmed = await setup.client.post(
            f'/api/vps/bootstrap/{result["operation"]["id"]}/confirm-host-key', json={'fingerprint': expected},
        )
        assert confirmed.status_code == 200
        assert len(setup.calls) == 1
        assert setup.calls[0][0].credential_host_key_fingerprint == expected
    finally:
        stopped.set()
        listener.close()
        for transport in transports:
            transport.close()
        await asyncio.to_thread(thread.join, 3)
