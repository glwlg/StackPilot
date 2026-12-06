"""Stream application backup data over the pinned SSH connection."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
import time
from typing import Any

import paramiko
from fastapi import HTTPException

from app.services.docker_target import remote_target


def execute(request: dict[str, Any], *, download: Path | None = None, upload: Path | None = None) -> Any:
    target = remote_target()
    if target is None:
        raise RuntimeError("没有远程目标")
    script = (Path(__file__).parent / "remote_scripts" / "backup_files.py").read_text(encoding="utf-8")
    channel = None
    destination = None
    try:
        channel = target.ssh().get_transport().open_session(timeout=12)
        channel.settimeout(300)
        channel.exec_command("python3 -c " + shlex.quote(script))
        channel.sendall(json.dumps(request, ensure_ascii=False).encode() + b"\n")
        if upload is not None:
            with upload.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    channel.sendall(chunk)
        channel.shutdown_write()
        if download is not None:
            destination = os.fdopen(os.open(download, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), "wb")
        output = bytearray()
        errors = bytearray()
        last_progress = time.monotonic()
        while True:
            progressed = False
            while channel.recv_ready():
                chunk = channel.recv(65536)
                if destination is not None:
                    destination.write(chunk)
                else:
                    output.extend(chunk)
                    if len(output) > 64 * 1024 * 1024:
                        raise ValueError("目标备份操作返回的数据过大")
                progressed = True
            while channel.recv_stderr_ready():
                errors.extend(channel.recv_stderr(65536))
                if len(errors) > 65536:
                    raise ValueError("目标备份操作错误信息过大")
                progressed = True
            if (channel.exit_status_ready() or channel.closed) and not channel.recv_ready() and not channel.recv_stderr_ready():
                break
            if progressed:
                last_progress = time.monotonic()
            elif time.monotonic() - last_progress > 300:
                raise ValueError("目标备份操作长时间没有响应")
            else:
                time.sleep(0.02)
        if channel.closed and not channel.exit_status_ready():
            raise paramiko.SSHException("目标备份通道已意外关闭")
        code = channel.recv_exit_status()
        if destination is not None:
            destination.close()
            destination = None
        if code:
            try:
                error = json.loads(errors.decode("utf-8")).get("error")
            except (ValueError, UnicodeDecodeError, AttributeError):
                error = None
            raise ValueError(str(error or "目标服务器需要可用的 Python 3 和文件访问权限"))
        if download is not None:
            return None
        result = json.loads(output.decode("utf-8"))
        if not isinstance(result, dict) or not result.get("ok"):
            raise ValueError("目标备份操作返回无效结果")
        return result["result"]
    except HTTPException:
        raise
    except (paramiko.SSHException, OSError, EOFError, ValueError, UnicodeDecodeError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=409, detail=f"目标备份操作失败：{exc}") from exc
    finally:
        if destination is not None:
            destination.close()
        if channel is not None:
            channel.close()


def inspect(paths: list[str]) -> list[dict[str, Any]]:
    return execute({"action": "inspect", "sources": [{"path": path} for path in paths]})


def scan(sources: list[dict[str, Any]], destinations: list[list[str]]) -> list[list[list[Any]]]:
    return execute({"action": "scan", "sources": sources, "destinations": destinations})


def export(sources: list[dict[str, Any]], metadata: dict[str, Any], path: Path) -> None:
    execute({"action": "export", "sources": sources, "metadata": metadata}, download=path)


def restore(sources: list[dict[str, Any]], signature: str, archive_sha256: str, path: Path) -> None:
    execute({"action": "restore", "sources": sources, "signature": signature, "archive_sha256": archive_sha256}, upload=path)
