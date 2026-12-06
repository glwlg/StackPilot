"""Files and commands on the SSH target selected for a Docker operation."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import posixpath
import secrets
import shlex
import stat
import time
from typing import Any, Iterator

import paramiko
from fastapi import HTTPException

from app.core.config import settings
from app.services.docker_target import remote_target

MAX_FILE_BYTES = 4 * 1024 * 1024


@contextmanager
def sftp() -> Iterator[Any]:
    target = remote_target()
    if target is None:
        raise RuntimeError("没有远程目标")
    try:
        connection = target.ssh().open_sftp()
    except (paramiko.SSHException, OSError, EOFError) as exc:
        raise HTTPException(status_code=503, detail="无法连接目标服务器的文件服务") from exc
    try:
        yield connection
    except (paramiko.SSHException, EOFError) as exc:
        raise HTTPException(status_code=503, detail="目标服务器的文件连接已断开") from exc
    finally:
        connection.close()


def _absolute(path: str) -> str:
    if not path.startswith("/") or "\0" in path or posixpath.normpath(path) != path:
        raise HTTPException(status_code=400, detail="目标路径必须是规范的绝对路径")
    return path


def _read(connection: Any, path: str, limit: int = MAX_FILE_BYTES) -> bytes:
    metadata = connection.stat(path)
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > limit:
        raise ValueError("文件不是普通文件或超过大小限制")
    with connection.open(path, "rb") as stream:
        data = stream.read(limit + 1)
        current = stream.stat()
    if len(data) > limit or (metadata.st_size, metadata.st_mtime) != (current.st_size, current.st_mtime):
        raise ValueError("文件已变化或超过大小限制")
    return data


def read(path: str, limit: int = MAX_FILE_BYTES) -> bytes:
    try:
        with sftp() as connection:
            return _read(connection, _absolute(path), limit)
    except HTTPException:
        raise
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=f"无法读取目标文件 {path}：{exc}") from exc


def check_directory(path: str) -> None:
    try:
        with sftp() as connection:
            if not stat.S_ISDIR(connection.stat(_absolute(path)).st_mode):
                raise ValueError("不是目录")
    except HTTPException:
        raise
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=f"无法访问目标目录 {path}：{exc}") from exc


def file_info(path: str, *, check_editable: bool = True) -> dict[str, Any]:
    try:
        with sftp() as connection:
            path = _absolute(path)
            metadata = connection.lstat(path)
            canonical = connection.normalize(path)
            regular = stat.S_ISREG(metadata.st_mode)
            result = {
                "path": path, "size": metadata.st_size, "mtime": metadata.st_mtime,
                "readable": regular and metadata.st_size <= MAX_FILE_BYTES,
                "editable": False, "canonical": canonical, "reason": "未开放目标文件写入",
            }
        if check_editable and settings.compose_host_write_enabled and result["readable"]:
            inspected = _editor({"action": "inspect", "path": path})
            result.update(editable=bool(inspected["editable"]), reason=inspected["reason"])
        return result
    except HTTPException:
        raise
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=f"无法访问目标文件 {path}：{exc}") from exc


def _editor(payload: dict[str, Any]) -> dict[str, Any]:
    target = remote_target()
    if target is None:
        raise RuntimeError("没有远程目标")
    script = (Path(__file__).parent / "remote_scripts" / "compose_file_editor.py").read_text(encoding="utf-8")
    try:
        channel = target.ssh().get_transport().open_session(timeout=12)
        try:
            channel.settimeout(30)
            channel.exec_command("python3 -c " + shlex.quote(script))
            channel.sendall(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
            channel.shutdown_write()
            output = bytearray()
            while True:
                data = channel.recv(65536)
                if not data:
                    break
                output.extend(data)
                if len(output) > 65536:
                    raise ValueError("文件操作返回的数据过大")
            code = channel.recv_exit_status()
            if code:
                raise ValueError("目标服务器需要可用的 Python 3")
        finally:
            channel.close()
        result = json.loads(output.decode("utf-8"))
        if not isinstance(result, dict):
            raise ValueError("目标文件操作返回无效结果")
        if not result.get("ok"):
            raise ValueError(str(result.get("error") or "文件操作失败"))
        return result["result"]
    except HTTPException:
        raise
    except (paramiko.SSHException, OSError, EOFError, ValueError, UnicodeDecodeError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=409, detail=f"目标文件操作失败：{exc}") from exc


def registry_operation(action: str, directory: str, image: str) -> None:
    """Use only the explicitly selected target-side configuration."""
    target = remote_target()
    if target is None:
        raise HTTPException(status_code=400, detail="指定 Docker 认证目录仅适用于远程目标")
    _absolute(directory)
    script = (Path(__file__).parent / "remote_scripts" / "registry_pull.py").read_text(encoding="utf-8")
    try:
        channel = target.ssh().get_transport().open_session(timeout=12)
        try:
            channel.settimeout(620 if action == "pull" else 30)
            channel.exec_command("python3 -c " + shlex.quote(script))
            channel.sendall(json.dumps({"action": action, "directory": directory, "image": image}).encode())
            channel.shutdown_write()
            output = bytearray()
            while True:
                chunk = channel.recv(65536)
                if not chunk:
                    break
                output.extend(chunk)
                if len(output) > 65536:
                    raise ValueError("目标镜像操作返回的数据过大")
            if channel.recv_exit_status():
                raise ValueError("目标服务器需要可用的 Python 3")
        finally:
            channel.close()
        result = json.loads(output.decode("utf-8"))
        if not isinstance(result, dict) or not result.get("ok"):
            raise ValueError(str(result.get("error") or "目标镜像操作失败") if isinstance(result, dict) else "目标镜像操作返回无效结果")
    except HTTPException:
        raise
    except (paramiko.SSHException, OSError, EOFError, ValueError, UnicodeDecodeError, TypeError) as exc:
        raise HTTPException(status_code=409, detail=f"目标镜像操作失败：{exc}") from exc


def pull_image(client: Any, image: str, registry_config_dir: str = "") -> Any:
    if not registry_config_dir:
        return client.images.pull(image)
    registry_operation("pull", registry_config_dir, image)
    return client.images.get(image)


def storage_paths(payload: dict[str, Any]) -> Any:
    target = remote_target()
    if target is None:
        raise RuntimeError("没有远程目标")
    script = (Path(__file__).parent / "remote_scripts" / "storage_paths.py").read_text(encoding="utf-8")
    try:
        channel = target.ssh().get_transport().open_session(timeout=12)
        try:
            channel.settimeout(120)
            channel.exec_command("python3 -c " + shlex.quote(script))
            channel.sendall(json.dumps({**payload, "server_id": target.server_id}, ensure_ascii=False).encode())
            channel.shutdown_write()
            output = bytearray()
            while True:
                chunk = channel.recv(65536)
                if not chunk:
                    break
                output.extend(chunk)
                if len(output) > 4 * 1024 * 1024:
                    raise ValueError("目标存储操作返回的数据过大")
            if channel.recv_exit_status():
                raise ValueError("目标服务器需要可用的 Python 3")
        finally:
            channel.close()
        result = json.loads(output.decode("utf-8"))
        if not isinstance(result, dict) or not result.get("ok"):
            raise ValueError(str(result.get("error") or "目标存储操作失败") if isinstance(result, dict) else "目标存储操作返回无效结果")
        return result["result"]
    except HTTPException:
        raise
    except (paramiko.SSHException, OSError, EOFError, ValueError, UnicodeDecodeError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=409, detail=f"目标存储操作失败：{exc}") from exc


def is_private_project(project: str, directory: str) -> bool:
    try:
        with sftp() as connection:
            apps = posixpath.join(private_base(connection), "apps")
            _private_directory(connection, apps)
            expected = posixpath.join(apps, project)
            return (_absolute(directory) == expected and connection.normalize(directory) == expected
                    and stat.S_ISDIR(connection.lstat(directory).st_mode))
    except (OSError, ValueError):
        return False


def atomic_replace(path: str, baseline: str, content: str, project: str, suffix: str) -> dict[str, Any]:
    if not settings.compose_host_write_enabled:
        raise HTTPException(status_code=409, detail="未开放目标文件写入")
    _absolute(path)
    try:
        with sftp() as connection:
            backup_dir = posixpath.join(private_base(connection), "backups")
            _private_directory(connection, backup_dir)
            backup = posixpath.join(backup_dir, f"{project}-{secrets.token_hex(12)}.{suffix}")
        return _editor({"action": "save", "path": path, "baseline": baseline, "content": content, "backup": backup})
    except HTTPException:
        raise
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=f"无法准备目标文件备份：{exc}") from exc


def _private_directory(connection: Any, path: str) -> None:
    try:
        connection.mkdir(path, mode=0o700)
    except OSError:
        metadata = connection.lstat(path)
        if not stat.S_ISDIR(metadata.st_mode):
            raise ValueError(f"路径不是普通目录：{path}")
    metadata = connection.lstat(path)
    if not stat.S_ISDIR(metadata.st_mode) or metadata.st_mode & 0o077:
        raise ValueError(f"目录权限必须仅允许当前用户访问：{path}")


def private_base(connection: Any) -> str:
    home = _absolute(connection.normalize("."))
    # A dedicated private directory is created directly under the SSH user's
    # home; existing parent directories do not need their permissions changed.
    base = posixpath.join(home, ".stackpilot")
    _private_directory(connection, base)
    return base


def create_project(project: str, compose_content: str, env_content: str) -> str:
    try:
        with sftp() as connection:
            base = private_base(connection)
            apps = posixpath.join(base, "apps")
            _private_directory(connection, apps)
            directory = posixpath.join(apps, project)
            connection.mkdir(directory, mode=0o700)
            try:
                for name, content in (("compose.yaml", compose_content), ("stackpilot.env", env_content)):
                    with connection.open(posixpath.join(directory, name), "wx") as stream:
                        stream.chmod(0o600)
                        stream.write(content.encode("utf-8"))
            except Exception:
                for name in ("compose.yaml", "stackpilot.env"):
                    try:
                        connection.remove(posixpath.join(directory, name))
                    except FileNotFoundError:
                        pass
                connection.rmdir(directory)
                raise
            return directory
    except HTTPException:
        raise
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=f"无法创建目标应用目录：{exc}") from exc


def create_empty_project(project: str) -> str:
    try:
        with sftp() as connection:
            apps = posixpath.join(private_base(connection), "apps")
            _private_directory(connection, apps)
            directory = posixpath.join(apps, project)
            connection.mkdir(directory, mode=0o700)
            return directory
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=f"无法创建目标应用目录：{exc}") from exc


def remove_empty_project(project: str, directory: str) -> None:
    try:
        with sftp() as connection:
            apps = posixpath.join(private_base(connection), "apps")
            if _absolute(directory) != posixpath.join(apps, project):
                raise ValueError("应用目录归属无法确认")
            if not stat.S_ISDIR(connection.lstat(directory).st_mode):
                raise ValueError("应用目录不是普通目录")
            connection.rmdir(directory)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=f"无法删除目标应用目录：{exc}") from exc


def check_path(path: str) -> None:
    try:
        with sftp() as connection:
            connection.stat(_absolute(path))
    except HTTPException:
        raise
    except OSError as exc:
        raise HTTPException(status_code=409, detail=f"无法访问目标路径 {path}：{exc}") from exc


def remove_staged_project(directory: str) -> None:
    try:
        with sftp() as connection:
            base = posixpath.join(private_base(connection), "apps")
            if posixpath.dirname(_absolute(directory)) != base:
                raise ValueError("应用目录不属于当前目标")
            for name in ("compose.yaml", "stackpilot.env"):
                connection.remove(posixpath.join(directory, name))
            connection.rmdir(directory)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=f"无法清理预览目录 {directory}：{exc}") from exc


def run_compose(command: list[str], context: dict[str, Any], timeout: int) -> str:
    target = remote_target()
    if target is None:
        raise RuntimeError("没有远程目标")
    temporary = ""
    try:
        with sftp() as connection:
            base = private_base(connection)
            temporary = posixpath.join(base, "exec-" + secrets.token_hex(16))
            connection.mkdir(temporary, mode=0o700)
            registry = context.get("registry_config_dir")
            if registry:
                credentials = _read(connection, posixpath.join(registry, "config.json"))
                with connection.open(posixpath.join(temporary, "config.json"), "wx") as stream:
                    stream.chmod(0o600)
                    stream.write(credentials)
        environment = [
            "env", "-i", "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
            f"HOME={temporary}", f"DOCKER_CONFIG={temporary}",
            "COMPOSE_DISABLE_ENV_FILE=1", "COMPOSE_ANSI=never", "docker", *command,
        ]
        shell_command = f"cd -- {shlex.quote(context['working_dir'])} && exec {shlex.join(environment)}"
        channel = target.ssh().get_transport().open_session(timeout=12)
        try:
            channel.exec_command(shell_command)
            deadline = time.monotonic() + timeout
            output = bytearray()
            while True:
                while channel.recv_ready():
                    output.extend(channel.recv(65536))
                    if len(output) > 16 * 1024 * 1024:
                        raise HTTPException(status_code=409, detail="Compose 输出超过大小限制")
                while channel.recv_stderr_ready():
                    channel.recv_stderr(65536)
                if (channel.exit_status_ready() or channel.closed) and not channel.recv_ready() and not channel.recv_stderr_ready():
                    break
                if time.monotonic() >= deadline:
                    raise HTTPException(status_code=409, detail="目标服务器上的 Compose 操作超时")
                time.sleep(0.02)
            if channel.closed and not channel.exit_status_ready():
                raise paramiko.SSHException("目标服务器 Compose 通道已意外关闭")
            code = channel.recv_exit_status()
            if code:
                raise HTTPException(status_code=409, detail=f"Compose 执行失败（退出码 {code}），请检查配置文件、环境文件和目标资源")
            return output.decode("utf-8")
        finally:
            channel.close()
    except HTTPException:
        raise
    except (paramiko.SSHException, OSError, EOFError, ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=409, detail=f"无法在目标服务器执行 Compose：{type(exc).__name__}") from exc
    finally:
        if temporary:
            with sftp() as connection:
                if context.get("registry_config_dir"):
                    connection.remove(posixpath.join(temporary, "config.json"))
                connection.rmdir(temporary)


def build_fingerprint(path: str, max_files: int, max_bytes: int) -> str:
    try:
        with sftp() as connection:
            path = _absolute(path)
            canonical = connection.normalize(path)
            if canonical != path or not stat.S_ISDIR(connection.lstat(path).st_mode):
                raise ValueError("构建目录必须是可访问的普通目录，不能包含符号链接")
            digest = hashlib.sha256(path.encode())
            total = 0
            count = 0
            pending = [("", path)]
            while pending:
                relative, directory = pending.pop()
                entries = sorted(connection.listdir_attr(directory), key=lambda entry: entry.filename, reverse=True)
                for entry in entries:
                    child = posixpath.join(directory, entry.filename)
                    name = posixpath.join(relative, entry.filename)
                    digest.update(f"{name}\0{entry.st_mode}\0{entry.st_size}\0".encode())
                    if stat.S_ISLNK(entry.st_mode):
                        raise ValueError(f"构建目录包含符号链接：{name}")
                    if stat.S_ISDIR(entry.st_mode):
                        pending.append((name, child))
                        continue
                    if not stat.S_ISREG(entry.st_mode):
                        raise ValueError(f"构建目录包含不支持的文件：{name}")
                    count += 1
                    total += entry.st_size
                    if count > max_files or total > max_bytes:
                        raise ValueError("构建目录超过文件数量或大小限制")
                    with connection.open(child, "rb") as stream:
                        before = stream.stat()
                        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                            digest.update(chunk)
                        after = stream.stat()
                    if (entry.st_size, entry.st_mtime) != (before.st_size, before.st_mtime) or (
                        before.st_size, before.st_mtime
                    ) != (after.st_size, after.st_mtime):
                        raise ValueError("构建目录内容已变化，请重新检查")
            return digest.hexdigest()
    except HTTPException:
        raise
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=f"无法检查目标构建目录：{exc}") from exc
