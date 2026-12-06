"""Request-scoped Docker connections to a specific, host-key-verified target."""
from __future__ import annotations

from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
import threading
from typing import Any, Iterator

import docker
from docker.auth import AuthConfig
from docker.transport.sshconn import SSHConnection, SSHConnectionPool, SSHHTTPAdapter
from docker.utils.proxy import ProxyConfig
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.services.runner_service import RunnerService, SshRunner, is_local_server, open_pinned_ssh_client


class _IsolatedAuth(AuthConfig):
    @property
    def is_empty(self) -> bool:
        # Docker SDK otherwise reloads credentials from the control-plane
        # user's home directory during an image pull.
        return False


class _TargetConnection(SSHConnection):
    def connect(self) -> None:
        if not self.ssh_transport or not self.ssh_transport.is_active():
            raise OSError("SSH 连接已断开")
        channel = self.ssh_transport.open_session()
        channel.settimeout(self.timeout)
        # Ignore both the service host's and the remote user's Docker contexts.
        channel.exec_command(
            "env -i PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin "
            "HOME=/nonexistent DOCKER_CONFIG=/nonexistent docker system dial-stdio"
        )
        self.sock = channel


class _TargetPool(SSHConnectionPool):
    def _new_conn(self) -> _TargetConnection:
        return _TargetConnection(self.ssh_transport, self.timeout, self.ssh_host)


class _TargetAdapter(SSHHTTPAdapter):
    def __init__(self, ssh_client: Any) -> None:
        super().__init__("ssh://stackpilot-target", timeout=settings.docker_timeout, shell_out=True)
        self.ssh_client = ssh_client

    def get_connection(self, url: str, proxies: Any = None) -> _TargetPool:
        with self.pools.lock:
            # A pool per request URL exhausts the SSH server's MaxSessions
            # when Docker lists many containers. All URLs share one daemon.
            pool = self.pools.get("target")
            if pool is None:
                pool = _TargetPool(
                    ssh_client=self.ssh_client, timeout=self.timeout,
                    maxsize=6, host=self.ssh_host,
                )
                pool.block = True
                self.pools["target"] = pool
            return pool


class DockerTarget:
    def __init__(self, server_id: int, runner: SshRunner | None = None) -> None:
        self.server_id = server_id
        self.runner = runner
        self._ssh: Any = None
        self._docker: Any = None
        self._lock = threading.RLock()

    @property
    def remote(self) -> bool:
        return self.runner is not None

    def ssh(self) -> Any:
        if not self.runner:
            raise RuntimeError("本机目标没有 SSH 连接")
        with self._lock:
            if self._ssh is None:
                self._ssh = open_pinned_ssh_client(
                    self.runner.server, self.runner.credential, self.runner.private_key,
                )
            transport = self._ssh.get_transport()
            if transport is None or not transport.is_active():
                raise HTTPException(status_code=503, detail="目标服务器 SSH 连接已断开")
            return self._ssh

    def docker_client(self) -> docker.DockerClient:
        with self._lock:
            if self._docker is None:
                ssh = self.ssh()
                client = docker.DockerClient(
                    base_url="unix:///var/run/docker.sock", version="1.41", timeout=settings.docker_timeout,
                )
                try:
                    old_adapter = client.api._custom_adapter
                    adapter = _TargetAdapter(ssh)
                    client.api.mount("http+docker://ssh", adapter)
                    client.api._custom_adapter = adapter
                    client.api.base_url = "http+docker://ssh"
                    client.api.trust_env = False
                    client.api._general_configs = {}
                    client.api._auth_configs = _IsolatedAuth({})
                    client.api._proxy_configs = ProxyConfig()
                    old_adapter.close()
                    client.api._version = client.api._retrieve_server_version()
                    client.ping()
                except Exception:
                    client.close()
                    raise
                self._docker = client
            return self._docker

    def close(self) -> None:
        with self._lock:
            if self._docker is not None:
                self._docker.close()
                self._docker = None
            if self._ssh is not None:
                self._ssh.close()
                self._ssh = None


class _RequestTargets:
    def __init__(self) -> None:
        self.targets: list[DockerTarget] = []

    def close(self) -> None:
        for target in self.targets:
            target.close()


_request_targets: ContextVar[_RequestTargets | None] = ContextVar("docker_request_targets", default=None)
_current_target: ContextVar[DockerTarget | None] = ContextVar("docker_current_target", default=None)


@asynccontextmanager
async def request_scope():
    targets = _RequestTargets()
    request_token = _request_targets.set(targets)
    target_token = _current_target.set(None)
    try:
        yield
    finally:
        targets.close()
        _current_target.reset(target_token)
        _request_targets.reset(request_token)


async def request_scope_dependency():
    async with request_scope():
        yield


async def make_target(session: AsyncSession, server: Any) -> DockerTarget:
    runner = None if is_local_server(server) else await RunnerService().runner_for(session, server)
    target = DockerTarget(server.id, runner)
    targets = _request_targets.get()
    if targets is not None:
        targets.targets.append(target)
    return target


async def bind_target(session: AsyncSession, server: Any) -> DockerTarget:
    target = await make_target(session, server)
    _current_target.set(target)
    return target


@contextmanager
def use_target(target: DockerTarget) -> Iterator[None]:
    token = _current_target.set(target)
    try:
        yield
    finally:
        _current_target.reset(token)


def current_target() -> DockerTarget | None:
    return _current_target.get()


def remote_target() -> DockerTarget | None:
    target = current_target()
    return target if target is not None and target.remote else None


def require_local(feature: str) -> None:
    if remote_target() is not None:
        raise HTTPException(status_code=409, detail=f"远程目标暂不支持{feature}")
