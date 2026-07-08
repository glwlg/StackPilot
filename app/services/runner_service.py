from __future__ import annotations

import platform
import base64
import hashlib
import hmac
import io
import re
import shlex
import shutil
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import paramiko
from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Server, ServerCredential
from app.services.credential_service import read_server_private_key


HIGH_RISK_COMMAND_PATTERN = re.compile(
    r"(?ix)"
    r"(^|\s)(rm|mv|chmod\s+-R|chown\s+-R|reboot|shutdown|halt|poweroff)\b|"
    r"\bsystemctl\s+(restart|stop|disable|mask|kill)\b|"
    r"\b(iptables|ufw|firewall-cmd)\b|"
    r">\s*/(?:etc|boot|usr|var|root)/"
)
LOW_RISK_PREFIXES = (
    "uptime",
    "whoami",
    "id",
    "uname",
    "hostname",
    "df ",
    "df",
    "free ",
    "free",
    "ls ",
    "pwd",
    "cat /proc/",
    "systemctl status ",
    "systemctl is-active ",
    "journalctl -n ",
    "docker ps",
    "docker version",
)


@dataclass
class RunnerResult:
    status: str
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    duration_ms: int | None = None
    detail: dict[str, Any] | None = None

    def to_payload(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "exit_code": self.exit_code,
            "stdout_summary": tail_text(self.stdout),
            "stderr_summary": tail_text(self.stderr),
            "duration_ms": self.duration_ms,
            "detail": self.detail or {},
        }


class BaseRunner:
    def __init__(self, server: Server) -> None:
        self.server = server

    def connection_probe(self) -> RunnerResult:
        return self.low_risk_command("whoami", timeout=8)

    def resource_probe(self) -> RunnerResult:
        command = "printf 'hostname='; hostname; printf 'os='; uname -srm; df -P / | tail -1; free -m 2>/dev/null | awk '/Mem:/ {print \"memory_mb=\"$2\" used_mb=\"$3}'"
        return self.low_risk_command(command, timeout=12, allow_composite=True)

    def systemd_status(self, service: str) -> RunnerResult:
        service_name = sanitize_service_name(service)
        return self.low_risk_command(f"systemctl status {shlex.quote(service_name)} --no-pager", timeout=12)

    def low_risk_command(self, command: str, *, timeout: int = 20, allow_composite: bool = False) -> RunnerResult:
        raise NotImplementedError


class LocalRunner(BaseRunner):
    def connection_probe(self) -> RunnerResult:
        started = time.perf_counter()
        return RunnerResult(
            status="success",
            exit_code=0,
            stdout=platform.node() or "localhost",
            duration_ms=max(1, round((time.perf_counter() - started) * 1000)),
            detail={"transport": "local"},
        )

    def low_risk_command(self, command: str, *, timeout: int = 20, allow_composite: bool = False) -> RunnerResult:
        ensure_low_risk_command(command, allow_composite=allow_composite)
        started = time.perf_counter()
        try:
            result = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return RunnerResult(status="failed", exit_code=1, stderr=str(exc), duration_ms=_duration_ms(started), detail={"transport": "local"})
        return RunnerResult(
            status="success" if result.returncode == 0 else "failed",
            exit_code=result.returncode,
            stdout=result.stdout,
            stderr=result.stderr,
            duration_ms=_duration_ms(started),
            detail={"transport": "local"},
        )


class SshRunner(BaseRunner):
    def __init__(self, server: Server, *, credential: ServerCredential, private_key: str) -> None:
        super().__init__(server)
        self.credential = credential
        self.private_key = private_key

    def connection_probe(self) -> RunnerResult:
        return self.low_risk_command("whoami", timeout=10)

    def low_risk_command(self, command: str, *, timeout: int = 20, allow_composite: bool = False) -> RunnerResult:
        ensure_low_risk_command(command, allow_composite=allow_composite)
        started = time.perf_counter()
        client = None
        try:
            client = open_pinned_ssh_client(self.server, self.credential, self.private_key, timeout=min(timeout, 12))
            _stdin, stdout, stderr = client.exec_command(command, timeout=timeout)
            exit_code = stdout.channel.recv_exit_status()
            out = stdout.read().decode("utf-8", errors="replace")
            err = stderr.read().decode("utf-8", errors="replace")
        except (HTTPException, paramiko.AuthenticationException, paramiko.SSHException, OSError, TimeoutError, ValueError) as exc:
            detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
            return RunnerResult(status="failed", exit_code=1, stderr=str(detail), duration_ms=_duration_ms(started), detail={"transport": "ssh"})
        finally:
            if client is not None:
                client.close()
        return RunnerResult(
            status="success" if exit_code == 0 else "failed",
            exit_code=exit_code,
            stdout=out,
            stderr=err,
            duration_ms=_duration_ms(started),
            detail={"transport": "ssh"},
        )


class RunnerService:
    async def runner_for(self, session: AsyncSession, server: Server) -> BaseRunner:
        if is_local_server(server):
            return LocalRunner(server)
        credential = await _credential_for_runner(session, server)
        private_key = await read_server_private_key(session, server.id)
        return SshRunner(server, credential=credential, private_key=private_key)


async def _credential_for_runner(session: AsyncSession, server: Server) -> ServerCredential:
    from app.services.credential_service import get_server_credential

    credential = await get_server_credential(session, server.id)
    assert credential is not None
    return credential


def is_local_server(server: Server) -> bool:
    return server.auth_type == "local-docker-socket" or server.host in {"localhost", "127.0.0.1", "::1"}


def ensure_trusted_host_key(credential: ServerCredential) -> None:
    if credential.host_key_status != "trusted":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="目标服务器主机指纹未确认")


def open_pinned_ssh_client(
    server: Server,
    credential: ServerCredential,
    private_key: str,
    *,
    timeout: int = 12,
) -> paramiko.SSHClient:
    ensure_trusted_host_key(credential)
    expected_fingerprint = credential.host_key_fingerprint or ""
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(_PinnedHostKeyPolicy(expected_fingerprint))
    try:
        client.connect(
            hostname=server.host,
            port=int(server.port or 22),
            username=credential.username or server.ssh_user or "root",
            pkey=_load_private_key(private_key),
            timeout=timeout,
            banner_timeout=timeout,
            auth_timeout=timeout,
            look_for_keys=False,
            allow_agent=False,
        )
        _verify_connected_host_key(client, expected_fingerprint)
    except Exception:
        client.close()
        raise
    return client


def ensure_low_risk_command(command: str, *, allow_composite: bool = False) -> None:
    normalized = " ".join(command.strip().split())
    if not normalized:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="命令不能为空")
    if is_high_risk_command(normalized):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="高风险命令需要确认")
    if allow_composite:
        return
    lowered = normalized.lower()
    if not any(lowered == prefix.strip() or lowered.startswith(prefix) for prefix in LOW_RISK_PREFIXES):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="该命令需要确认后执行")


def is_high_risk_command(command: str) -> bool:
    return bool(HIGH_RISK_COMMAND_PATTERN.search(command.strip()))


def command_risk_level(command: str) -> str:
    if is_high_risk_command(command):
        return "high"
    lowered = " ".join(command.strip().lower().split())
    if any(lowered == prefix.strip() or lowered.startswith(prefix) for prefix in LOW_RISK_PREFIXES):
        return "low"
    return "medium"


def sanitize_service_name(service: str) -> str:
    value = service.strip()
    if not value or len(value) > 160 or not re.match(r"^[A-Za-z0-9_.@:-]+$", value):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="服务名称无效")
    return value


def tail_text(value: str, limit: int = 1600) -> str:
    text = (value or "").strip()
    if len(text) <= limit:
        return text
    return text[-limit:]


def _duration_ms(started: float) -> int:
    return max(1, round((time.perf_counter() - started) * 1000))


def local_systemd_available() -> bool:
    return shutil.which("systemctl") is not None


class _PinnedHostKeyPolicy(paramiko.MissingHostKeyPolicy):
    def __init__(self, expected_fingerprint: str) -> None:
        self.expected_fingerprint = expected_fingerprint

    def missing_host_key(self, client: paramiko.SSHClient, hostname: str, key: paramiko.PKey) -> None:
        _compare_host_key(key, self.expected_fingerprint)
        client.get_host_keys().add(hostname, key.get_name(), key)


def _load_private_key(private_key: str) -> paramiko.PKey:
    key_classes = [
        paramiko.RSAKey,
        paramiko.ECDSAKey,
        paramiko.Ed25519Key,
        getattr(paramiko, "DSSKey", None),
    ]
    errors = []
    for key_class in [item for item in key_classes if item is not None]:
        try:
            return key_class.from_private_key(io.StringIO(private_key))
        except (paramiko.SSHException, ValueError) as exc:
            errors.append(str(exc))
    raise ValueError("SSH 私钥无法用于远程连接：" + "; ".join(errors[:2]))


def _verify_connected_host_key(client: paramiko.SSHClient, expected_fingerprint: str) -> None:
    transport = client.get_transport()
    key = transport.get_remote_server_key() if transport else None
    _compare_host_key(key, expected_fingerprint)


def _compare_host_key(key: paramiko.PKey | None, expected_fingerprint: str) -> None:
    if key is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="未获取到目标服务器主机指纹")
    actual = _host_key_fingerprint(key)
    if not expected_fingerprint or not hmac.compare_digest(actual, expected_fingerprint):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="目标服务器主机指纹不匹配")


def _host_key_fingerprint(key: paramiko.PKey) -> str:
    digest = hashlib.sha256(key.asbytes()).digest()
    return "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")
