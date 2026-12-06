from __future__ import annotations

import io
import socket
import threading

import paramiko
import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from starlette.concurrency import run_in_threadpool

from app.api import targets
from app.core.database import Base
from app.models import Server, ServerCredential
from app.services import credential_service, vps_service


@pytest_asyncio.fixture
async def session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as db:
        server = Server(name="rotation-test", host="127.0.0.1", port=22, auth_type="ssh-key")
        db.add(server)
        await db.flush()
        db.add(ServerCredential(
            server_id=server.id, username="root", encrypted_private_key="encrypted-existing-key",
            host_key_fingerprint="SHA256:old", host_key_status="trusted", status="available",
        ))
        await db.commit()
        yield db, server
    await engine.dispose()


@pytest.mark.asyncio
async def test_probe_does_not_replace_trusted_fingerprint(session, monkeypatch):
    db, server = session
    monkeypatch.setattr(targets, "collect_server_host_key_fingerprint", lambda _: "SHA256:new")
    result = await targets.probe_credential_host_key(server.id, db)
    assert result == {"fingerprint": "SHA256:new", "previous_fingerprint": "SHA256:old", "changed": True}
    credential = await credential_service.get_server_credential(db, server.id)
    assert credential.host_key_fingerprint == "SHA256:old"
    assert credential.host_key_status == "trusted"


@pytest.mark.asyncio
@pytest.mark.parametrize("old_status", ["trusted", "fingerprint_mismatch", "unknown"])
async def test_confirm_rotation_persists_new_pin_and_preserves_private_key(session, monkeypatch, old_status):
    db, server = session
    credential = await credential_service.get_server_credential(db, server.id)
    credential.host_key_status = old_status
    await db.commit()
    monkeypatch.setattr(credential_service, "collect_server_host_key_fingerprint", lambda _: "SHA256:new")
    result = await targets.confirm_credential_host_key(server.id, targets.HostKeyConfirmRequest(
        fingerprint="SHA256:new", previous_fingerprint="SHA256:old",
    ), db)
    await db.commit()
    await db.refresh(credential)
    assert result["host_key_fingerprint"] == "SHA256:new"
    assert credential.host_key_fingerprint == "SHA256:new"
    assert credential.host_key_status == "trusted"
    assert credential.status == "available"
    assert credential.encrypted_private_key == "encrypted-existing-key"


@pytest.mark.asyncio
@pytest.mark.parametrize(("actual", "previous", "message"), [
    ("SHA256:changed-again", "SHA256:old", "服务器主机指纹已变化"),
    ("SHA256:new", "SHA256:stale", "已保存的主机指纹已更新"),
])
async def test_stale_confirmation_does_not_modify_pin(session, monkeypatch, actual, previous, message):
    db, server = session
    monkeypatch.setattr(credential_service, "collect_server_host_key_fingerprint", lambda _: actual)
    with pytest.raises(HTTPException) as exc:
        await targets.confirm_credential_host_key(server.id, targets.HostKeyConfirmRequest(
            fingerprint="SHA256:new", previous_fingerprint=previous,
        ), db)
    assert exc.value.status_code == 409
    assert message in exc.value.detail
    credential = await credential_service.get_server_credential(db, server.id)
    assert credential.host_key_fingerprint == "SHA256:old"
    assert credential.host_key_status == "trusted"


@pytest.mark.asyncio
async def test_probe_and_confirm_connection_failure_preserve_pin(session, monkeypatch):
    db, server = session

    def fail(_):
        raise HTTPException(status_code=409, detail="主机指纹读取失败：连接超时")

    monkeypatch.setattr(targets, "collect_server_host_key_fingerprint", fail)
    monkeypatch.setattr(credential_service, "collect_server_host_key_fingerprint", fail)
    with pytest.raises(HTTPException):
        await targets.probe_credential_host_key(server.id, db)
    with pytest.raises(HTTPException):
        await targets.confirm_credential_host_key(server.id, targets.HostKeyConfirmRequest(
            fingerprint="SHA256:new", previous_fingerprint="SHA256:old",
        ), db)
    credential = await credential_service.get_server_credential(db, server.id)
    assert credential.host_key_fingerprint == "SHA256:old"
    assert credential.host_key_status == "trusted"


@pytest.mark.asyncio
async def test_old_confirmation_cannot_retrust_mismatched_pin(session):
    db, server = session
    credential = await credential_service.get_server_credential(db, server.id)
    credential.host_key_status = "fingerprint_mismatch"
    await db.commit()
    with pytest.raises(HTTPException) as exc:
        await targets.confirm_credential_host_key(server.id, targets.HostKeyConfirmRequest(fingerprint="SHA256:old"), db)
    assert exc.value.status_code == 409
    assert credential.host_key_status == "fingerprint_mismatch"


@pytest.mark.asyncio
async def test_probe_missing_server_returns_404(session):
    db, _ = session
    with pytest.raises(HTTPException) as exc:
        await targets.probe_credential_host_key(99999, db)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_real_ssh_maintenance_recovers_after_host_key_rotation(session):
    """Exercise the same SSH script path used by network service maintenance."""
    db, server = session
    host_key = paramiko.RSAKey.generate(2048)
    user_key = paramiko.RSAKey.generate(2048)
    key_text = io.StringIO()
    user_key.write_private_key(key_text)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(8)
    listener.settimeout(0.2)
    stopped = threading.Event()
    commands = []
    transports = []

    class SSHServer(paramiko.ServerInterface):
        def check_auth_publickey(self, username, key):
            return paramiko.AUTH_SUCCESSFUL if username == "root" and key == user_key else paramiko.AUTH_FAILED

        def get_allowed_auths(self, username):
            return "publickey"

        def check_channel_request(self, kind, chanid):
            return paramiko.OPEN_SUCCEEDED if kind == "session" else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

        def check_channel_exec_request(self, channel, command):
            commands.append(command)
            return True

    def serve():
        while not stopped.is_set():
            try:
                conn, _ = listener.accept()
            except socket.timeout:
                continue
            transport = paramiko.Transport(conn)
            transports.append(transport)
            transport.add_server_key(host_key)
            try:
                transport.start_server(server=SSHServer())
                channel = transport.accept(1)
                if channel is not None:
                    while channel.recv(8192):
                        pass
                    channel.sendall(b"maintenance-ok\n")
                    channel.send_exit_status(0)
                    channel.shutdown_write()
                    channel.close()
            except (EOFError, OSError, paramiko.SSHException):
                pass
            finally:
                transport.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        server.port = listener.getsockname()[1]
        server.execution_private_key = key_text.getvalue()
        server.credential_status = "available"
        server.credential_host_key_status = "trusted"
        server.credential_host_key_fingerprint = "SHA256:old"
        await db.commit()
        failed = await run_in_threadpool(vps_service._run_ssh_script, server, "echo maintenance-ok", timeout=3, action="健康检查")
        assert failed["returncode"] == 1
        assert "主机指纹不匹配" in failed["stderr"]
        assert commands == []

        probe = await targets.probe_credential_host_key(server.id, db)
        assert probe["changed"] is True
        assert commands == []
        confirmed = await targets.confirm_credential_host_key(server.id, targets.HostKeyConfirmRequest(
            fingerprint=probe["fingerprint"], previous_fingerprint=probe["previous_fingerprint"],
        ), db)
        await db.commit()
        server.credential_host_key_fingerprint = confirmed["host_key_fingerprint"]
        succeeded = await run_in_threadpool(vps_service._run_ssh_script, server, "echo maintenance-ok", timeout=3, action="健康检查")
        assert succeeded["returncode"] == 0, succeeded
        assert succeeded["stdout"] == "maintenance-ok\n"
        assert len(commands) == 1
    finally:
        stopped.set()
        for transport in transports:
            transport.close()
        await run_in_threadpool(thread.join, 3)
        listener.close()
