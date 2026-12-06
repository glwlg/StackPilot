from __future__ import annotations

import platform
from contextlib import contextmanager
import re
import shlex
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Any, Iterator

import paramiko
from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Server, ServerCredential
from app.services.credential_service import read_server_private_key
from app.services.ssh_client import (
    PinnedHostKeyPolicy as _PinnedHostKeyPolicy,
    compare_host_key as _compare_host_key,
    exec_command_output,
    host_key_fingerprint as _host_key_fingerprint,
    load_private_key as _load_private_key,
    open_pinned_ssh_client as _open_pinned_ssh_client,
    verify_connected_host_key as _verify_connected_host_key,
)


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

    @contextmanager
    def reuse_connection(self) -> Iterator[None]:
        yield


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
        self._shared_client: paramiko.SSHClient | None = None
        self._reuse_depth: int = 0
        self._client_lock = threading.Lock()

    @contextmanager
    def reuse_connection(self) -> Iterator[None]:
        with self._client_lock:
            self._reuse_depth += 1
        try:
            yield
        finally:
            with self._client_lock:
                self._reuse_depth = max(0, self._reuse_depth - 1)
                if self._reuse_depth == 0:
                    self._close_shared_client_locked()

    def _close_shared_client_locked(self) -> None:
        if self._shared_client is not None:
            try:
                self._shared_client.close()
            except Exception:
                pass
            self._shared_client = None

    def _get_reusable_client(self, timeout: int) -> paramiko.SSHClient:
        with self._client_lock:
            client = self._shared_client
            if client is not None:
                get_transport = getattr(client, "get_transport", None)
                if not callable(get_transport):
                    return client
                transport = get_transport()
                if transport is not None and transport.is_active():
                    return client
                self._close_shared_client_locked()
            self._shared_client = open_pinned_ssh_client(
                self.server, self.credential, self.private_key, timeout=timeout,
            )
            return self._shared_client

    def connection_probe(self) -> RunnerResult:
        return self.low_risk_command("whoami", timeout=10)

    def low_risk_command(self, command: str, *, timeout: int = 20, allow_composite: bool = False) -> RunnerResult:
        ensure_low_risk_command(command, allow_composite=allow_composite)
        started = time.perf_counter()
        with self._client_lock:
            reused = self._reuse_depth > 0
        client = None
        try:
            if reused:
                client = self._get_reusable_client(min(timeout, 12))
            else:
                client = open_pinned_ssh_client(self.server, self.credential, self.private_key, timeout=min(timeout, 12))
            exit_code, out, err = exec_command_output(client, command, timeout=timeout)
        except (HTTPException, paramiko.AuthenticationException, paramiko.SSHException, OSError, TimeoutError, ValueError) as exc:
            if reused:
                with self._client_lock:
                    if client is self._shared_client:
                        self._close_shared_client_locked()
            detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
            return RunnerResult(status="failed", exit_code=1, stderr=str(detail), duration_ms=_duration_ms(started), detail={"transport": "ssh"})
        finally:
            if not reused and client is not None:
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
    return server.auth_type == "local-docker-socket"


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
    return _open_pinned_ssh_client(
        hostname=server.host,
        port=int(server.port or 22),
        username=credential.username or server.ssh_user or "root",
        private_key=private_key,
        expected_fingerprint=expected_fingerprint,
        timeout=timeout,
        key_loader=_load_private_key,
        host_key_verifier=_verify_connected_host_key,
    )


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
