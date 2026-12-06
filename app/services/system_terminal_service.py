from __future__ import annotations

import errno
import getpass
import os
from dataclasses import dataclass
from pathlib import Path
import queue
import select
import shlex
import shutil
import signal
import struct
import subprocess
import threading
from typing import Any

import paramiko
from fastapi import HTTPException, status

from app.core.config import settings
from app.models import Server, ServerCredential
from app.services.runner_service import is_high_risk_command, is_local_server, open_pinned_ssh_client

try:
    import fcntl
    import termios
    import pty
except ImportError:  # pragma: no cover - Windows runtime
    fcntl = None
    termios = None
    pty = None

_active_sessions = 0
_session_lock = threading.Lock()


@dataclass(frozen=True)
class TerminalInputDecision:
    write_data: str = ""
    blocked_command: str = ""


class TerminalInputGuard:
    def __init__(self, *, max_buffer: int = 4000) -> None:
        self._buffer = ""
        self._max_buffer = max(80, max_buffer)
        self._escape_state = ""

    def feed(self, data: str) -> list[TerminalInputDecision]:
        decisions: list[TerminalInputDecision] = []
        control_buffer: list[str] = []
        for char in data:
            if char in {"\x03", "\x04"}:
                self._escape_state = ""
                self._buffer = ""
                control_buffer.append(char)
                continue
            if char in {"\r", "\n"}:
                self._escape_state = ""
                if control_buffer:
                    decisions.append(TerminalInputDecision(write_data="".join(control_buffer)))
                    control_buffer = []
                command = self._buffer.strip()
                submitted = self._buffer + char
                self._buffer = ""
                if command and is_high_risk_command(command):
                    decisions.append(TerminalInputDecision(blocked_command=command))
                else:
                    decisions.append(TerminalInputDecision(write_data=submitted))
                continue
            if char == "\x1b":
                self._escape_state = "esc"
                continue
            if self._escape_state:
                if self._escape_state == "esc":
                    if char == "[":
                        self._escape_state = "csi"
                    elif char == "]":
                        self._escape_state = "osc"
                    elif char == "O":
                        self._escape_state = "ss3"
                    else:
                        self._escape_state = ""
                elif self._escape_state == "csi":
                    if 0x40 <= ord(char) <= 0x7E:
                        self._escape_state = ""
                elif self._escape_state == "osc":
                    if char == "\x07":
                        self._escape_state = ""
                elif self._escape_state == "ss3":
                    self._escape_state = ""
                continue
            if char in {"\b", "\x7f"}:
                self._buffer = self._buffer[:-1]
                continue
            if len(self._buffer) < self._max_buffer:
                self._buffer += char
        if control_buffer:
            decisions.append(TerminalInputDecision(write_data="".join(control_buffer)))
        return decisions


class SystemTerminalSession:
    def __init__(
        self,
        *,
        process: subprocess.Popen[bytes],
        command: list[str],
        shell_label: str,
        cwd: str,
        user: str,
        master_fd: int | None,
        output_queue: queue.Queue[bytes],
        release_callback: Any,
    ) -> None:
        self.process = process
        self.command = command
        self.cwd = cwd
        self.user = user
        self.master_fd = master_fd
        self.output_queue = output_queue
        self._release_callback = release_callback
        self._released = False
        self.closed = False
        self.shell = shell_label

    @property
    def pid(self) -> int:
        return int(self.process.pid or 0)

    def read_output(self, size: int = 4096, timeout: float = 0.0) -> bytes | None:
        if self.closed:
            return b""
        if self.master_fd is not None:
            return self._read_pty_output(size, timeout=timeout)
        try:
            if timeout > 0:
                return self.output_queue.get(timeout=timeout)
            return self.output_queue.get_nowait()
        except queue.Empty:
            if self.process.poll() is not None:
                self.closed = True
                self._release_once()
                return b""
            return None

    def write_input(self, data: str) -> None:
        if self.closed or not data:
            return
        payload = data.encode("utf-8", errors="replace")
        try:
            if self.master_fd is not None:
                os.write(self.master_fd, payload)
                return
            if self.process.stdin is not None:
                self.process.stdin.write(payload)
                self.process.stdin.flush()
        except (BrokenPipeError, OSError):
            self.closed = True

    def resize(self, cols: int, rows: int) -> None:
        width = terminal_dimension(cols, 120, 20, 240)
        height = terminal_dimension(rows, 30, 6, 80)
        if self.master_fd is None or fcntl is None or termios is None:
            return
        packed = struct.pack("HHHH", height, width, 0, 0)
        try:
            fcntl.ioctl(self.master_fd, termios.TIOCSWINSZ, packed)
        except OSError:
            return

    def exit_code(self) -> int | None:
        value = self.process.poll()
        return int(value) if value is not None else None

    def close(self) -> None:
        if self.closed:
            self._release_once()
            return
        self.closed = True
        if self.master_fd is not None:
            try:
                os.close(self.master_fd)
            except OSError:
                pass
            self.master_fd = None
        if self.process.poll() is None:
            try:
                if os.name != "nt":
                    os.killpg(self.process.pid, signal.SIGTERM)
                else:
                    self.process.terminate()
                self.process.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    self.process.kill()
                except OSError:
                    pass
        self._release_once()

    def _read_pty_output(self, size: int, *, timeout: float = 0.0) -> bytes | None:
        assert self.master_fd is not None
        try:
            readable, _, _ = select.select([self.master_fd], [], [], max(0.0, timeout))
        except (OSError, ValueError):
            self.closed = True
            self._release_once()
            return b""
        if not readable:
            if self.process.poll() is not None:
                self.closed = True
                self._release_once()
                return b""
            return None
        try:
            chunk = os.read(self.master_fd, size)
        except OSError as exc:
            if exc.errno != errno.EIO:
                self.closed = True
                self._release_once()
                return b""
            chunk = b""
        if chunk == b"":
            self.closed = True
            self._release_once()
        return chunk

    def _release_once(self) -> None:
        if self._released:
            return
        self._released = True
        self._release_callback()


class ParamikoTerminalSession:
    def __init__(
        self,
        *,
        client: paramiko.SSHClient,
        channel: paramiko.Channel,
        shell_label: str,
        user: str,
        release_callback: Any,
    ) -> None:
        self.client = client
        self.channel = channel
        self.shell = shell_label
        self.user = user
        self.command = [shell_label]
        self.cwd = ""
        self.output_queue: queue.Queue[bytes] = queue.Queue()
        self.master_fd = None
        self._release_callback = release_callback
        self._released = False
        self.closed = False

    @property
    def pid(self) -> int:
        return 0

    def read_output(self, size: int = 4096, timeout: float = 0.0) -> bytes | None:
        if self.closed:
            return b""
        try:
            if self.channel.recv_ready():
                return self.channel.recv(size)
            if self.channel.recv_stderr_ready():
                return self.channel.recv_stderr(size)
            if self.channel.exit_status_ready():
                self.closed = True
                self._release_once()
                return b""
            if timeout > 0:
                try:
                    select.select([self.channel], [], [], timeout)
                except (AttributeError, TypeError, ValueError, OSError):
                    pass
                if self.channel.recv_ready():
                    return self.channel.recv(size)
                if self.channel.recv_stderr_ready():
                    return self.channel.recv_stderr(size)
                if self.channel.exit_status_ready():
                    self.closed = True
                    self._release_once()
                    return b""
        except (OSError, paramiko.SSHException):
            self.closed = True
            self._release_once()
            return b""
        return None

    def write_input(self, data: str) -> None:
        if self.closed or not data:
            return
        try:
            self.channel.send(data.encode("utf-8", errors="replace"))
        except (OSError, paramiko.SSHException):
            self.closed = True

    def resize(self, cols: int, rows: int) -> None:
        width = terminal_dimension(cols, 120, 20, 240)
        height = terminal_dimension(rows, 30, 6, 80)
        try:
            self.channel.resize_pty(width=width, height=height)
        except (OSError, paramiko.SSHException):
            return

    def exit_code(self) -> int | None:
        if not self.channel.exit_status_ready():
            return None
        try:
            return int(self.channel.recv_exit_status())
        except (OSError, paramiko.SSHException):
            return 1

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            try:
                self.channel.close()
            except (OSError, paramiko.SSHException):
                pass
            self.client.close()
        self._release_once()

    def _release_once(self) -> None:
        if self._released:
            return
        self._released = True
        self._release_callback()


def open_system_terminal_session(*, cols: int = 120, rows: int = 30, workdir: str = "") -> SystemTerminalSession:
    _reserve_session()
    command = system_shell_command()
    shell_label = system_shell_label(command)
    cwd = system_terminal_cwd(workdir)
    user = current_execution_user()
    try:
        if os.name == "nt":
            return _open_pipe_session(command, cwd, user=user, shell_label=shell_label)
        return _open_pty_session(command, cwd, user=user, shell_label=shell_label, cols=cols, rows=rows)
    except Exception:
        _release_session()
        raise


def open_target_terminal_session(
    server: Server,
    *,
    credential: ServerCredential | None = None,
    private_key: str | None = None,
    cols: int = 120,
    rows: int = 30,
    workdir: str = "",
) -> SystemTerminalSession:
    if is_local_server(server):
        return open_system_terminal_session(cols=cols, rows=rows, workdir=workdir)
    if credential is None or private_key is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="目标服务器未配置 SSH 私钥凭据")
    _reserve_session()
    shell_label = f"ssh {credential.username or server.ssh_user}@{server.host}"
    client = None
    try:
        client = open_pinned_ssh_client(server, credential, private_key, timeout=12)
        channel = client.invoke_shell(width=terminal_dimension(cols, 120, 20, 240), height=terminal_dimension(rows, 30, 6, 80))
        if workdir.strip():
            channel.send(f"cd {shlex.quote(workdir.strip())}\n")
        return ParamikoTerminalSession(
            client=client,
            channel=channel,
            user=credential.username or server.ssh_user,
            shell_label=shell_label,
            release_callback=_release_session,
        )
    except Exception:
        if client is not None:
            client.close()
        _release_session()
        raise


def system_shell_command() -> list[str]:
    configured = settings.system_terminal_shell.strip()
    if configured:
        return shlex.split(configured, posix=os.name != "nt")
    if os.name == "nt":
        return [
            "powershell.exe",
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-NoExit",
            "-Command",
            windows_powershell_utf8_startup_command(),
        ]
    for shell in ("zsh", "bash", "sh"):
        if shutil.which(shell):
            return [shell]
    return ["sh"]


def system_shell_label(command: list[str]) -> str:
    if os.name == "nt" and not settings.system_terminal_shell.strip():
        return "powershell.exe -NoLogo -NoProfile -NonInteractive"
    return " ".join(command)


def current_execution_user() -> str:
    if os.name == "nt":
        username = os.environ.get("USERNAME") or getpass.getuser()
        domain = os.environ.get("USERDOMAIN")
        return f"{domain}\\{username}" if domain and username else username
    try:
        import pwd

        return pwd.getpwuid(os.geteuid()).pw_name
    except (ImportError, KeyError, OSError):
        return getpass.getuser()


def windows_powershell_utf8_startup_command() -> str:
    return (
        "[Console]::InputEncoding = [System.Text.Encoding]::UTF8; "
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "$OutputEncoding = [System.Text.UTF8Encoding]::new($false)"
    )


def system_terminal_cwd(requested: str = "") -> str:
    raw = requested.strip() or settings.system_terminal_cwd.strip()
    if not raw:
        return str(Path.cwd())
    path = Path(raw).expanduser()
    try:
        resolved = path.resolve()
    except OSError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="工作目录不可用") from exc
    if not resolved.exists() or not resolved.is_dir():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="工作目录不存在或不可进入")
    return str(resolved)


def terminal_dimension(value: Any, default: int, minimum: int, maximum: int) -> int:
    try:
        return max(minimum, min(int(value or default), maximum))
    except (TypeError, ValueError):
        return default


def _open_pty_session(
    command: list[str],
    cwd: str,
    *,
    user: str,
    shell_label: str,
    cols: int,
    rows: int,
) -> SystemTerminalSession:
    if pty is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="当前运行环境不支持系统终端 PTY")
    master_fd, slave_fd = pty.openpty()
    output_queue: queue.Queue[bytes] = queue.Queue()
    try:
        process = subprocess.Popen(
            command,
            cwd=cwd,
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            start_new_session=True,
            close_fds=True,
        )
    except (OSError, ValueError) as exc:
        os.close(master_fd)
        os.close(slave_fd)
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"系统终端启动失败：{exc}") from exc
    os.close(slave_fd)
    try:
        os.set_blocking(master_fd, False)
    except OSError:
        pass
    session = SystemTerminalSession(
        process=process,
        command=command,
        shell_label=shell_label,
        cwd=cwd,
        user=user,
        master_fd=master_fd,
        output_queue=output_queue,
        release_callback=_release_session,
    )
    session.resize(cols, rows)
    return session


def _open_pipe_session(
    command: list[str],
    cwd: str,
    *,
    user: str,
    shell_label: str,
) -> SystemTerminalSession:
    try:
        process = subprocess.Popen(
            command,
            cwd=cwd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"系统终端启动失败：{exc}") from exc
    output_queue: queue.Queue[bytes] = queue.Queue()
    thread = threading.Thread(target=_read_pipe_output, args=(process, output_queue), daemon=True)
    thread.start()
    return SystemTerminalSession(
        process=process,
        command=command,
        shell_label=shell_label,
        cwd=cwd,
        user=user,
        master_fd=None,
        output_queue=output_queue,
        release_callback=_release_session,
    )


def _read_pipe_output(process: subprocess.Popen[bytes], output_queue: queue.Queue[bytes]) -> None:
    stdout = process.stdout
    if stdout is None:
        output_queue.put(b"")
        return
    fd = stdout.fileno()
    normalizer = _WindowsPipeOutputNormalizer()
    while True:
        try:
            chunk = os.read(fd, 4096)
        except OSError:
            chunk = b""
        if chunk == b"":
            trailing = normalizer.flush()
            if trailing:
                output_queue.put(trailing)
            output_queue.put(b"")
            return
        normalized = normalizer.normalize(chunk)
        if normalized:
            output_queue.put(normalized)


class _WindowsPipeOutputNormalizer:
    def __init__(self) -> None:
        self._pending_cr = False

    def normalize(self, chunk: bytes) -> bytes:
        output = bytearray()
        index = 0
        if self._pending_cr:
            if chunk[:1] == b"\n":
                output.extend(b"\r\n")
                index = 1
            else:
                output.extend(b"\r\n")
            self._pending_cr = False
        while index < len(chunk):
            byte = chunk[index]
            if byte == 13:
                if index + 1 >= len(chunk):
                    self._pending_cr = True
                    index += 1
                elif chunk[index + 1] == 10:
                    output.extend(b"\r\n")
                    index += 2
                else:
                    output.extend(b"\r\n")
                    index += 1
            elif byte == 10:
                output.extend(b"\r\n")
                index += 1
            else:
                output.append(byte)
                index += 1
        return bytes(output)

    def flush(self) -> bytes:
        if not self._pending_cr:
            return b""
        self._pending_cr = False
        return b"\r\n"


def _reserve_session() -> None:
    global _active_sessions
    with _session_lock:
        if _active_sessions >= max(1, int(settings.system_terminal_max_sessions)):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="系统终端会话已达到上限")
        _active_sessions += 1


def _release_session() -> None:
    global _active_sessions
    with _session_lock:
        _active_sessions = max(0, _active_sessions - 1)
