from __future__ import annotations

import base64
import hashlib
import hmac
import io
import select
import time
from typing import Any, Callable

import paramiko
from fastapi import HTTPException, status

ErrorFactory = Callable[[str], Exception]


def _default_host_key_error(message: str) -> Exception:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=message)


def _default_private_key_error(errors: list[str]) -> Exception:
    return ValueError("SSH 私钥无法用于远程连接：" + "; ".join(errors[:2]))


def host_key_fingerprint(key: paramiko.PKey | None) -> str:
    if key is None:
        return ""
    digest = hashlib.sha256(key.asbytes()).digest()
    return "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")


def load_private_key(
    private_key: str,
    *,
    error_factory: Callable[[list[str]], Exception] | None = None,
    password_required_factory: Callable[[Exception], Exception] | None = None,
) -> paramiko.PKey:
    key_classes = [
        paramiko.RSAKey,
        paramiko.ECDSAKey,
        paramiko.Ed25519Key,
        getattr(paramiko, "DSSKey", None),
    ]
    errors: list[str] = []
    for key_class in [item for item in key_classes if item is not None]:
        try:
            return key_class.from_private_key(io.StringIO(private_key))
        except paramiko.PasswordRequiredException as exc:
            if password_required_factory is not None:
                raise password_required_factory(exc) from exc
            errors.append(str(exc))
        except (paramiko.SSHException, ValueError) as exc:
            errors.append(str(exc))
    factory = error_factory or _default_private_key_error
    raise factory(errors)


def compare_host_key(
    key: paramiko.PKey | None,
    expected_fingerprint: str,
    *,
    error_factory: ErrorFactory | None = None,
) -> None:
    make_error = error_factory or _default_host_key_error
    actual = host_key_fingerprint(key)
    if not actual:
        raise make_error("未获取到目标服务器主机指纹")
    if not expected_fingerprint or not hmac.compare_digest(actual, expected_fingerprint):
        raise make_error("目标服务器主机指纹不匹配")


def verify_connected_host_key(
    client: paramiko.SSHClient,
    expected_fingerprint: str,
    *,
    error_factory: ErrorFactory | None = None,
) -> None:
    transport = client.get_transport()
    key = transport.get_remote_server_key() if transport else None
    compare_host_key(key, expected_fingerprint, error_factory=error_factory)


class PinnedHostKeyPolicy(paramiko.MissingHostKeyPolicy):
    def __init__(
        self,
        expected_fingerprint: str,
        *,
        error_factory: ErrorFactory | None = None,
    ) -> None:
        self.expected_fingerprint = expected_fingerprint
        self.error_factory = error_factory

    def missing_host_key(self, client: paramiko.SSHClient, hostname: str, key: paramiko.PKey) -> None:
        compare_host_key(key, self.expected_fingerprint, error_factory=self.error_factory)
        client.get_host_keys().add(hostname, key.get_name(), key)


def open_pinned_ssh_client(
    *,
    hostname: str,
    port: int,
    username: str,
    private_key: str,
    expected_fingerprint: str,
    timeout: int = 12,
    key_loader: Callable[[str], paramiko.PKey] | None = None,
    host_key_verifier: Callable[[paramiko.SSHClient, str], None] | None = None,
    error_factory: ErrorFactory | None = None,
) -> paramiko.SSHClient:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(
        PinnedHostKeyPolicy(expected_fingerprint, error_factory=error_factory)
    )
    loader = key_loader or load_private_key
    verifier = host_key_verifier or (
        lambda active_client, expected: verify_connected_host_key(
            active_client, expected, error_factory=error_factory
        )
    )
    try:
        client.connect(
            hostname=hostname,
            port=int(port or 22),
            username=username or "root",
            pkey=loader(private_key),
            timeout=timeout,
            banner_timeout=timeout,
            auth_timeout=timeout,
            look_for_keys=False,
            allow_agent=False,
        )
        verifier(client, expected_fingerprint)
    except Exception:
        client.close()
        raise
    return client


def _decode_stream_output(raw: Any) -> str:
    if isinstance(raw, bytes):
        return raw.decode("utf-8", errors="replace")
    return str(raw or "")


def _drain_paramiko_channel(channel: paramiko.Channel, *, timeout: int) -> tuple[int, str, str]:
    stdout_chunks: list[bytes] = []
    stderr_chunks: list[bytes] = []
    deadline = time.monotonic() + max(float(timeout), 1.0)
    while True:
        while channel.recv_ready():
            chunk = channel.recv(65536)
            if not chunk:
                break
            stdout_chunks.append(chunk)
        while channel.recv_stderr_ready():
            chunk = channel.recv_stderr(65536)
            if not chunk:
                break
            stderr_chunks.append(chunk)
        if (channel.exit_status_ready() or channel.closed) and not channel.recv_ready() and not channel.recv_stderr_ready():
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            try:
                channel.close()
            except Exception:
                pass
            raise TimeoutError(f"SSH 命令执行超时（>{timeout}s）")
        wait_seconds = min(0.1, remaining)
        try:
            select.select([channel], [], [], wait_seconds)
        except (OSError, ValueError):
            time.sleep(min(0.02, wait_seconds))

    while channel.recv_ready():
        chunk = channel.recv(65536)
        if not chunk:
            break
        stdout_chunks.append(chunk)
    while channel.recv_stderr_ready():
        chunk = channel.recv_stderr(65536)
        if not chunk:
            break
        stderr_chunks.append(chunk)

    if channel.closed and not channel.exit_status_ready():
        raise paramiko.SSHException("SSH 通道已意外关闭")
    exit_code = channel.recv_exit_status()
    return (
        exit_code,
        b"".join(stdout_chunks).decode("utf-8", errors="replace"),
        b"".join(stderr_chunks).decode("utf-8", errors="replace"),
    )


def exec_command_output(
    client: paramiko.SSHClient,
    command: str,
    *,
    timeout: int = 20,
    stdin_data: str | None = None,
) -> tuple[int, str, str]:
    stdin, stdout, stderr = client.exec_command(command, timeout=timeout)
    if stdin_data is not None:
        stdin.write(stdin_data)
        stdin.flush()
        stdin.channel.shutdown_write()

    channel = getattr(stdout, "channel", None)
    if isinstance(channel, paramiko.Channel):
        return _drain_paramiko_channel(channel, timeout=timeout)

    out = _decode_stream_output(stdout.read())
    err = _decode_stream_output(stderr.read())
    exit_code = channel.recv_exit_status()
    return exit_code, out, err
