"""Inspect listening TCP ports in the target host's network namespace."""

from pathlib import Path

from fastapi import HTTPException

from app.core.config import settings
from app.services import docker_target, remote_docker_files


def tcp_port_is_listening(port: int) -> bool:
    return _port_is_bound(port, ("tcp", "tcp6"), listening_only=True)


def udp_port_is_bound(port: int) -> bool:
    return _port_is_bound(port, ("udp", "udp6"), listening_only=False)


def _port_is_bound(port: int, protocols: tuple[str, str], *, listening_only: bool) -> bool:
    network_dir = Path(settings.host_proc_dir) / "1" / "net" if settings.host_proc_dir else Path("/proc/net")
    for protocol in protocols:
        try:
            if docker_target.remote_target() is not None:
                lines = remote_docker_files.read(f"/proc/net/{protocol}", limit=16 * 1024 * 1024).decode("ascii").splitlines()
            else:
                lines = (network_dir / protocol).read_text(encoding="ascii").splitlines()
            if not lines:
                raise ValueError("端口记录为空")
            for line in lines[1:]:
                fields = line.split()
                if len(fields) < 4:
                    raise ValueError("端口记录格式无效")
                local_port = int(fields[1].rsplit(":", 1)[1], 16)
                if local_port == port and (not listening_only or fields[3].upper() == "0A"):
                    return True
        except (OSError, ValueError, IndexError, StopIteration) as exc:
            raise HTTPException(status_code=409, detail=f"无法检查宿主机 {protocol} 监听端口：{exc}") from exc
    return False
