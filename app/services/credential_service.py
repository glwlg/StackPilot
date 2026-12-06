from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import socket
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

import paramiko
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.models import Server, ServerCredential
from app.services.ssh_client import host_key_fingerprint, load_private_key


ENCRYPTION_VERSION = "sp1"


async def save_server_private_key(
    session: AsyncSession,
    server: Server,
    *,
    username: str,
    private_key: str,
    passphrase_secret_ref: str | None = None,
    host_key_fingerprint: str | None = None,
    trust_host_key: bool = False,
) -> ServerCredential:
    normalized_key = private_key.strip()
    if not normalized_key:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="SSH 私钥不能为空")
    if "PRIVATE KEY" not in normalized_key:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="SSH 私钥格式无效")

    record = await get_server_credential(session, server.id, required=False)
    if record is None:
        record = ServerCredential(server_id=server.id)
    record.auth_type = "ssh-key"
    record.username = username.strip() or server.ssh_user or "root"
    record.encrypted_private_key = encrypt_secret(normalized_key)
    record.passphrase_secret_ref = passphrase_secret_ref
    record.fingerprint = private_key_fingerprint(normalized_key)
    if host_key_fingerprint:
        update_host_key_status(record, host_key_fingerprint, trust=trust_host_key)
    elif not record.host_key_fingerprint:
        record.host_key_status = "unknown"
    record.status = "available" if record.host_key_status == "trusted" else "pending_host_key"
    session.add(record)
    await session.flush()
    await session.refresh(record)
    return record


async def get_server_credential(
    session: AsyncSession,
    server_id: int,
    *,
    required: bool = True,
) -> ServerCredential | None:
    record = await session.scalar(select(ServerCredential).where(ServerCredential.server_id == server_id))
    if record is None and required:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="目标服务器未配置 SSH 私钥凭据")
    return record


async def read_server_private_key(session: AsyncSession, server_id: int) -> str:
    record = await get_server_credential(session, server_id)
    assert record is not None
    if record.status not in {"available", "pending_host_key"}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="目标服务器 SSH 凭据不可用")
    return decrypt_secret(record.encrypted_private_key)


def server_public_key(record: ServerCredential) -> dict[str, str]:
    private_key = decrypt_secret(record.encrypted_private_key)
    key = load_private_key(
        private_key,
        password_required_factory=lambda _exc: HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="SSH 私钥受口令保护，无法读取公钥",
        ),
        error_factory=lambda _errors: HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="保存的 SSH 私钥格式不受支持，无法读取公钥",
        ),
    )

    return {
        "username": record.username,
        "public_key": f"{key.get_name()} {key.get_base64()} stackpilot-vps",
        "fingerprint": host_key_fingerprint(key),
    }


async def confirm_server_host_key(
    session: AsyncSession,
    server_id: int,
    *,
    fingerprint: str,
    previous_fingerprint: str | None = None,
) -> ServerCredential:
    record = await get_server_credential(session, server_id)
    assert record is not None
    normalized = fingerprint.strip()
    if not normalized:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="主机指纹不能为空")
    if previous_fingerprint is not None:
        server = await session.get(Server, server_id)
        if server is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标服务器不存在")
        actual = await run_in_threadpool(collect_server_host_key_fingerprint, server)
        if not hmac.compare_digest(actual, normalized):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="服务器主机指纹已变化，请重新检测后再确认")
        await session.refresh(record)
        if not hmac.compare_digest(record.host_key_fingerprint or "", previous_fingerprint.strip()):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="已保存的主机指纹已更新，请重新检测后再确认")
        record.host_key_fingerprint = normalized
    elif record.host_key_status == "fingerprint_mismatch":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="主机指纹不一致，请重新检测后确认更新")
    elif not record.host_key_fingerprint:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="目标服务器没有待确认的主机指纹")
    elif not hmac.compare_digest(record.host_key_fingerprint, normalized):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="主机指纹不匹配，请重新检测后再确认")
    record.host_key_status = "trusted"
    record.status = "available"
    session.add(record)
    await session.flush()
    await session.refresh(record)
    return record


def update_host_key_status(record: ServerCredential, fingerprint: str, *, trust: bool = False) -> None:
    normalized = fingerprint.strip()
    if not normalized:
        record.host_key_status = "unknown"
        return
    if record.host_key_fingerprint and record.host_key_fingerprint != normalized:
        record.host_key_status = "fingerprint_mismatch"
        return
    record.host_key_fingerprint = normalized
    record.host_key_status = "trusted" if trust else "pending_trust"


def collect_server_host_key_fingerprint(server: Server, *, timeout: float = 8.0) -> str:
    transport: paramiko.Transport | None = None
    sock = None
    try:
        sock = socket.create_connection((server.host, int(server.port or 22)), timeout=timeout)
        transport = paramiko.Transport(sock)
        transport.start_client(timeout=timeout)
        key = transport.get_remote_server_key()
    except (OSError, paramiko.SSHException) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"主机指纹读取失败：{exc}") from exc
    finally:
        if transport is not None:
            transport.close()
        elif sock is not None:
            sock.close()
    return host_key_fingerprint(key)


def serialize_credential_status(record: ServerCredential | None) -> dict[str, object]:
    if record is None:
        return {
            "configured": False,
            "status": "missing",
            "fingerprint": None,
            "host_key_fingerprint": None,
            "host_key_status": "unknown",
            "updated_at": None,
        }
    return {
        "configured": True,
        "status": record.status,
        "fingerprint": record.fingerprint,
        "host_key_fingerprint": record.host_key_fingerprint,
        "host_key_status": record.host_key_status,
        "updated_at": record.updated_at,
    }


@contextmanager
def materialized_private_key(private_key: str) -> Iterator[Path]:
    fd, raw_path = tempfile.mkstemp(prefix="stackpilot-ssh-", suffix=".key")
    path = Path(raw_path)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(private_key.strip() + "\n")
        if os.name != "nt":
            os.chmod(path, 0o600)
        yield path
    finally:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def encrypt_secret(value: str) -> str:
    nonce = os.urandom(16)
    plaintext = value.encode("utf-8")
    ciphertext = _xor_bytes(plaintext, _keystream(nonce, len(plaintext)))
    tag = hmac.new(_encryption_key(), b"sp1" + nonce + ciphertext, hashlib.sha256).digest()
    payload = {
        "v": ENCRYPTION_VERSION,
        "n": base64.b64encode(nonce).decode("ascii"),
        "c": base64.b64encode(ciphertext).decode("ascii"),
        "t": base64.b64encode(tag).decode("ascii"),
    }
    return json.dumps(payload, separators=(",", ":"))


def decrypt_secret(payload: str) -> str:
    try:
        data = json.loads(payload)
        if data.get("v") != ENCRYPTION_VERSION:
            raise ValueError("unsupported version")
        nonce = base64.b64decode(data["n"])
        ciphertext = base64.b64decode(data["c"])
        tag = base64.b64decode(data["t"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="SSH 私钥密文格式无效") from exc
    expected = hmac.new(_encryption_key(), b"sp1" + nonce + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="SSH 私钥无法解密")
    plaintext = _xor_bytes(ciphertext, _keystream(nonce, len(ciphertext)))
    return plaintext.decode("utf-8")


def private_key_fingerprint(private_key: str) -> str:
    digest = hashlib.sha256(private_key.strip().encode("utf-8")).digest()
    return "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")


def _encryption_key() -> bytes:
    secret = settings.secret_key
    if not secret or secret == "dev-only-change-me":
        secret = f"{settings.secret_key}:{settings.data_dir}"
    return hashlib.sha256(secret.encode("utf-8")).digest()


def _keystream(nonce: bytes, length: int) -> bytes:
    chunks: list[bytes] = []
    counter = 0
    while sum(len(chunk) for chunk in chunks) < length:
        chunks.append(hmac.new(_encryption_key(), nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest())
        counter += 1
    return b"".join(chunks)[:length]


def _xor_bytes(left: bytes, right: bytes) -> bytes:
    return bytes(a ^ b for a, b in zip(left, right))
