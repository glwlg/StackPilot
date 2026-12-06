import socket

from fastapi import HTTPException
import pytest

from app.services import docker_service


class _FakeExecSocket:
    def __init__(self):
        self.sent: list[bytes] = []
        self.timeout: float | None = None
        self.closed = False
        self._chunks: list[bytes | BaseException] = [b"$ ", socket.timeout(), b""]

    def settimeout(self, value: float):
        self.timeout = value

    def recv(self, size: int):
        item = self._chunks.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    def sendall(self, payload: bytes):
        self.sent.append(payload)

    def close(self):
        self.closed = True


class _FakeContainer:
    id = "container-id"
    name = "demo"

    def __init__(self, status: str = "running"):
        self.status = status

    def reload(self):
        return None


class _FakeContainers:
    def __init__(self, container: _FakeContainer):
        self.container = container
        self.requested_id = ""

    def get(self, container_id: str):
        self.requested_id = container_id
        return self.container


class _FakeApi:
    def __init__(self, exec_socket: _FakeExecSocket):
        self.exec_socket = exec_socket
        self.exec_create_payload: dict | None = None
        self.exec_start_payload: dict | None = None
        self.resize_payload: dict | None = None

    def exec_create(self, container_id: str, command: list[str], **kwargs):
        self.exec_create_payload = {"container_id": container_id, "command": command, **kwargs}
        return {"Id": "exec-id"}

    def exec_start(self, exec_id: str, **kwargs):
        self.exec_start_payload = {"exec_id": exec_id, **kwargs}
        return self.exec_socket

    def exec_resize(self, exec_id: str, **kwargs):
        self.resize_payload = {"exec_id": exec_id, **kwargs}

    def exec_inspect(self, exec_id: str):
        return {"ID": exec_id, "ExitCode": 0}


class _FakeClient:
    def __init__(self, container_status: str = "running"):
        self.exec_socket = _FakeExecSocket()
        self.api = _FakeApi(self.exec_socket)
        self.containers = _FakeContainers(_FakeContainer(container_status))


def test_open_container_exec_session_creates_interactive_shell(monkeypatch):
    client = _FakeClient()
    monkeypatch.setattr(docker_service, "get_docker_client", lambda: client)

    session = docker_service.open_container_exec_session("demo", cols=100, rows=24, workdir="/app", user="root")

    assert client.containers.requested_id == "demo"
    assert client.api.exec_create_payload == {
        "container_id": "container-id",
        "command": ["zsh"],
        "stdin": True,
        "stdout": True,
        "stderr": True,
        "tty": True,
        "workdir": "/app",
        "user": "root",
    }
    assert client.api.exec_start_payload == {"exec_id": "exec-id", "tty": True, "socket": True}
    assert client.api.resize_payload == {"exec_id": "exec-id", "width": 100, "height": 24}
    assert client.exec_socket.timeout == 0.2
    session.write_input("pwd\r")
    assert client.exec_socket.sent == [b"pwd\r"]
    assert session.read_output() == b"$ "
    assert session.read_output() is None
    assert session.read_output() == b""
    assert session.exit_code() == 0
    assert session.shell == "zsh"
    session.close()
    assert client.exec_socket.closed is True


def test_open_container_exec_session_rejects_stopped_container(monkeypatch):
    client = _FakeClient(container_status="exited")
    monkeypatch.setattr(docker_service, "get_docker_client", lambda: client)

    with pytest.raises(HTTPException) as exc:
        docker_service.open_container_exec_session("demo")

    assert exc.value.status_code == 409
    assert exc.value.detail == "容器当前不是运行状态，不能打开终端"
    assert client.api.exec_create_payload is None


def test_open_container_exec_session_unwraps_readonly_socketio(monkeypatch):
    left, right = socket.socketpair()
    fp = left.makefile("rb")
    try:
        raw_sio = fp.raw
        assert isinstance(raw_sio, socket.SocketIO)
        client = _FakeClient()
        client.api.exec_socket = raw_sio
        monkeypatch.setattr(docker_service, "get_docker_client", lambda: client)

        session = docker_service.open_container_exec_session("demo", cols=80, rows=24)
        assert session.socket is left
        assert session.raw_socket is raw_sio
        assert left.gettimeout() == pytest.approx(0.2)

        # Writing input must go through the underlying socket instead of raising UnsupportedOperation on SocketIO
        session.write_input("echo ok\n")
        assert session.closed is False
        assert right.recv(64) == b"echo ok\n"

        # Idle reads must time out quickly (0.2s) and return None without closing
        assert session.read_output() is None
        assert session.closed is False

        # Output from container is read cleanly
        right.sendall(b"ok\r\n")
        assert session.read_output() == b"ok\r\n"

        session.close()
        assert session.closed is True
    finally:
        fp.close()
        left.close()
        right.close()
