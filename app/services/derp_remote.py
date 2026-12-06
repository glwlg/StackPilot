"""SSH actions for an existing DERP host.

The remote program only reads the admission files, replaces the whitelist, restarts
derper when explicitly asked, and queries the local admission service. It never
disables verification or writes a Tailnet ACL.
"""
from __future__ import annotations

import inspect
import json
import os
import shlex
import shutil
import socket
import struct
import subprocess
import zlib
from typing import Any, Callable

import paramiko
from fastapi import HTTPException, status

from app.models import Server, ServerCredential
from app.services.derp_keys import validate_unit_name, validate_whitelist_path
from app.services.runner_service import open_pinned_ssh_client
from app.services.ssh_client import exec_command_output


def execute_remote_program(request: dict[str, Any]) -> dict[str, Any]:
    import hashlib
    import os
    import pathlib
    import re
    import secrets
    import subprocess
    import urllib.error
    import urllib.parse
    import urllib.request
    from datetime import datetime, timezone

    def fail(message: str) -> dict[str, Any]:
        return {"ok": False, "error": message}

    def ensure_path(raw_path: str) -> pathlib.Path:
        test_root = str(request.get("_test_root") or "")
        path = pathlib.Path(raw_path)
        if not path.is_absolute() or ".." in path.parts:
            raise ValueError("白名单路径无效")
        if test_root:
            root = pathlib.Path(test_root)
            if root not in path.parents and path != root:
                raise ValueError("白名单路径无效")
            return path
        text = str(path)
        if not text.startswith("/etc/derper-admission/") or not text.endswith(".json"):
            raise ValueError("白名单路径必须位于 /etc/derper-admission")
        return path

    def run(args: list[str], timeout: int = 20) -> subprocess.CompletedProcess[str]:
        return subprocess.run(args, text=True, capture_output=True, timeout=timeout, check=False)

    def service_block(unit: str) -> dict[str, Any]:
        shown = run(["systemctl", "show", "--no-pager", "--property=Id,ActiveState,SubState,FragmentPath,ExecStart", "--", unit])
        catalog = run(["systemctl", "cat", "--", unit])
        properties: dict[str, str] = {}
        for line in shown.stdout.splitlines():
            key, separator, value = line.partition("=")
            if separator:
                properties[key] = value
        active = properties.get("ActiveState") or "unknown"
        if shown.returncode and not properties:
            active = "unknown"
        return {
            "unit": unit,
            "active": active,
            "sub": properties.get("SubState") or "",
            "fragment": properties.get("FragmentPath") or "",
            "exec_start": properties.get("ExecStart") or "",
            "unit_text": catalog.stdout if catalog.returncode == 0 else "",
            "error": "" if shown.returncode == 0 or properties else (shown.stderr or catalog.stderr or "无法读取服务状态").strip(),
        }

    def admission_keys(document: str) -> list[str]:
        payload = json.loads(document)
        if not isinstance(payload, list) or not payload or not all(isinstance(item, dict) for item in payload):
            raise ValueError("白名单不是准入服务接受的设备列表，未写入")
        found: list[str] = []
        for item in payload:
            key = item.get("public_key")
            if not isinstance(key, str) or not re.fullmatch(r"nodekey:[0-9a-f]{64}", key):
                raise ValueError("白名单公钥不是准入服务接受的十六进制，未写入")
            found.append(key)
        if len(set(found)) != len(found):
            raise ValueError("白名单存在重复公钥，未写入")
        return found

    def restore_backup(target: pathlib.Path, backup_path: pathlib.Path, expected: bytes, mode: int) -> bool:
        try:
            if target.read_bytes() != expected:
                return False
            restore_tmp = target.with_name(f".{target.name}.{secrets.token_hex(6)}.restore")
            restore_tmp.write_bytes(backup_path.read_bytes())
            os.chmod(restore_tmp, mode)
            os.replace(restore_tmp, target)
            restored = target.read_bytes() == backup_path.read_bytes() and (target.stat().st_mode & 0o777) == mode
            return restored
        except OSError:
            return False

    def admission_decision(url: str, public_key: str) -> bool | None:
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme != "http" or (parsed.hostname or "") not in {"127.0.0.1", "::1", "localhost"}:
            return None
        body = json.dumps({"NodePublic": public_key, "Source": "127.0.0.1"}).encode("utf-8")
        call = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(call, timeout=8) as response:
                raw = response.read(8192)
                code = int(response.status)
        except urllib.error.HTTPError as exc:
            raw = exc.read(8192)
            code = int(exc.code)
        except Exception:
            return None
        if code != 200:
            return None
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError):
            return None
        if not isinstance(payload, dict) or not isinstance(payload.get("Allow"), bool):
            return None
        return payload["Allow"]

    action = str(request.get("action") or "")
    if action == "snapshot":
        derper_unit = str(request["derper_unit"])
        admission_unit = str(request["admission_unit"])
        path = ensure_path(str(request["whitelist_path"]))
        whitelist_text = ""
        whitelist_error = ""
        whitelist_sha = ""
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            whitelist_error = "白名单文件不存在，未创建"
        except OSError as exc:
            whitelist_error = f"无法读取白名单：{exc.strerror or exc}"
        else:
            if len(raw) > 1_000_000:
                whitelist_error = "白名单文件过大，已拒绝读取"
            else:
                whitelist_text = raw.decode("utf-8", errors="replace")
                whitelist_sha = hashlib.sha256(raw).hexdigest()
        listen = run(["ss", "-H", "-ltnp"])
        return {
            "ok": True,
            "result": {
                "services": {derper_unit: service_block(derper_unit), admission_unit: service_block(admission_unit)},
                "whitelist_text": whitelist_text,
                "whitelist_sha256": whitelist_sha,
                "whitelist_error": whitelist_error,
                "listen_text": listen.stdout if listen.returncode == 0 else None,
                "listen_error": "" if listen.returncode == 0 else (listen.stderr or "无法读取监听地址").strip(),
            },
        }

    if action == "replace":
        try:
            path = ensure_path(str(request["path"]))
            baseline = str(request["baseline_sha256"] or "")
            content = str(request["content"])
        except (KeyError, ValueError) as exc:
            return fail(str(exc))
        if not content.strip():
            return fail("拒绝写入空白白名单")
        verify_url = str(request.get("verify_url") or "")
        wire_keys: list[str] = []
        try:
            json.loads(content)
            if verify_url:
                wire_keys = admission_keys(content)
        except json.JSONDecodeError:
            return fail("下发内容不是有效 JSON，未写入")
        except ValueError as exc:
            return fail(str(exc))
        if verify_url:
            parsed_url = urllib.parse.urlparse(verify_url)
            if parsed_url.scheme != "http" or (parsed_url.hostname or "") not in {"127.0.0.1", "::1", "localhost"}:
                return fail("准入地址不是本机，未写入")
        if not path.exists():
            return fail("白名单文件不存在，拒绝创建")
        try:
            current_stat = path.stat()
            current = path.read_bytes()
        except OSError as exc:
            return fail(f"无法读取现有白名单，未写入：{exc.strerror or exc}")
        original_mode = current_stat.st_mode & 0o777
        digest = hashlib.sha256(current).hexdigest()
        if not baseline or digest != baseline:
            return fail("远端白名单已变化，未写入")
        backup_dir = path.parent / "backups"
        try:
            backup_dir.mkdir(mode=0o700, exist_ok=True)
        except OSError as exc:
            return fail(f"无法创建备份目录，未写入：{exc.strerror or exc}")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        backup = backup_dir / f"{path.name}.{stamp}-{secrets.token_hex(4)}.json"
        temporary = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
        try:
            descriptor = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                os.write(descriptor, current)
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                os.write(descriptor, content.encode("utf-8"))
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
            os.chmod(temporary, original_mode)
            os.replace(temporary, path)
        except OSError as exc:
            temporary.unlink(missing_ok=True)
            return fail(f"写入失败，未关闭准入：{exc.strerror or exc}")
        try:
            readback = path.read_bytes()
        except OSError as exc:
            return fail(f"回读失败：{exc.strerror or exc}")
        if readback != content.encode("utf-8"):
            restored = False
            try:
                restore_tmp = path.with_name(f".{path.name}.{secrets.token_hex(6)}.restore")
                restore_tmp.write_bytes(backup.read_bytes())
                os.chmod(restore_tmp, original_mode)
                os.replace(restore_tmp, path)
                restored = path.read_bytes() == current
            except OSError:
                restored = False
            message = "回读内容与下发内容不一致"
            message += "，已恢复刚备份的文件" if restored else "，恢复备份失败"
            return fail(message)
        admission = None
        if verify_url:
            allowed = admission_decision(verify_url, wire_keys[0])
            random_key = "nodekey:" + secrets.token_hex(32)
            while random_key in wire_keys:
                random_key = "nodekey:" + secrets.token_hex(32)
            rejected = admission_decision(verify_url, random_key)
            if allowed is not True or rejected is not False:
                restored = restore_backup(path, backup, content.encode("utf-8"), original_mode)
                message = "准入校验未通过，已恢复原来的白名单" if restored else "准入校验未通过，恢复原来的白名单失败"
                return fail(message)
            admission = {"allow": True, "reject": True}
        return {
            "ok": True,
            "result": {"backup_path": str(backup), "sha256": hashlib.sha256(readback).hexdigest(), "verified": True, "admission": admission},
        }

    if action == "restart":
        unit = str(request.get("unit") or "")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@:-]{0,80}\.service", unit) or "admission" in unit:
            return fail("拒绝重启这个服务")
        restarted = run(["systemctl", "restart", "--", unit], timeout=40)
        if restarted.returncode != 0:
            detail = (restarted.stderr or restarted.stdout or "重启失败").strip()
            return fail(f"DERP 服务重启失败：{detail}")
        active = run(["systemctl", "is-active", "--", unit])
        state = active.stdout.strip() or "unknown"
        if state != "active":
            return fail(f"DERP 服务重启后状态为 {state}")
        return {"ok": True, "result": {"unit": unit, "active": state}}

    if action == "admit":
        url = str(request.get("url") or "")
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme != "http" or (parsed.hostname or "") not in {"127.0.0.1", "::1", "localhost"}:
            return fail("准入地址不是本机，已拒绝发起测试")
        body = json.dumps({"NodePublic": request.get("public_key"), "Source": "127.0.0.1"}).encode("utf-8")
        call = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(call, timeout=8) as response:
                response_body = response.read(8192).decode("utf-8", errors="replace")
                code = int(response.status)
        except urllib.error.HTTPError as exc:
            response_body = exc.read(8192).decode("utf-8", errors="replace")
            code = int(exc.code)
        except Exception as exc:
            return {"ok": True, "result": {"status_code": None, "body": "", "error": f"无法连接准入服务：{exc.__class__.__name__}"}}
        return {"ok": True, "result": {"status_code": code, "body": response_body, "error": ""}}

    if action == "logs":
        unit = str(request.get("unit") or "")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@:-]{0,80}\.service", unit):
            return fail("服务名称无效")
        completed = run(["journalctl", "-u", unit, "-n", "80", "--no-pager", "-o", "short-iso"], timeout=20)
        if completed.returncode != 0:
            return fail((completed.stderr or "无法读取准入日志").strip())
        return {"ok": True, "result": {"log": completed.stdout}}

    if action == "tailscale_status":
        completed = run(["tailscale", "status", "--json"], timeout=30)
        if completed.returncode != 0:
            return fail((completed.stderr or completed.stdout or "无法获取 Tailscale 设备数据").strip())
        return {"ok": True, "result": {"output": completed.stdout}}

    if action == "tailscale_netcheck":
        completed = run(["tailscale", "netcheck", "--format=json"], timeout=45)
        if completed.returncode != 0 and not completed.stdout.strip():
            return fail((completed.stderr or completed.stdout or "无法执行中继测试").strip())
        return {"ok": True, "result": {"output": completed.stdout, "error": completed.stderr.strip()}}

    return fail("不支持的远端操作")


def remote_program_source() -> str:
    source = inspect.getsource(execute_remote_program)
    # The function is executed on the relay with python3 -c. Annotations are
    # evaluated at definition time there, and that interpreter does not have
    # this module's typing import. Postpone them so Any is never resolved.
    return "from __future__ import annotations\n" + source + """
import json
import sys

request = json.loads(sys.stdin.read() or "{}")
request.pop("_test_root", None)
result = execute_remote_program(request)
sys.stdout.write(json.dumps(result, ensure_ascii=False))
if not result.get("ok"):
    sys.exit(1)
"""


class SshDerpRemote:
    def __init__(self, server: Server, credential: ServerCredential, private_key: str) -> None:
        self.server = server
        self.credential = credential
        self.private_key = private_key

    def call(self, request: dict[str, Any], *, timeout: int = 40) -> dict[str, Any]:
        payload = {key: value for key, value in request.items() if not str(key).startswith("_")}
        client: paramiko.SSHClient | None = None
        try:
            client = open_pinned_ssh_client(self.server, self.credential, self.private_key, timeout=min(timeout, 12))
            command = "python3 -c " + shlex.quote(remote_program_source())
            code, out, err = exec_command_output(
                client,
                command,
                timeout=timeout,
                stdin_data=json.dumps(payload, ensure_ascii=False),
            )
        except (HTTPException, paramiko.SSHException, OSError, TimeoutError, ValueError) as exc:
            detail = exc.detail if isinstance(exc, HTTPException) else exc.__class__.__name__
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"SSH 操作失败：{detail}") from exc
        finally:
            if client is not None:
                client.close()
        try:
            result = json.loads(out or "{}")
        except json.JSONDecodeError as exc:
            detail = (err or out or "远端没有返回结果").strip()[:500]
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"远端操作失败：{detail}") from exc
        if code != 0 or not result.get("ok"):
            message = str(result.get("error") or err or "远端操作失败").strip()
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=message[:500])
        return result["result"]

    def snapshot(self, spec: dict[str, Any]) -> dict[str, Any]:
        validate_unit_name(spec["derper_unit"])
        validate_unit_name(spec["admission_unit"])
        validate_whitelist_path(spec["whitelist_path"])
        return self.call({"action": "snapshot", **spec}, timeout=30)

    def replace_whitelist(self, spec: dict[str, Any]) -> dict[str, Any]:
        validate_whitelist_path(spec["path"])
        payload = {"action": "replace", "path": spec["path"], "baseline_sha256": spec["baseline_sha256"], "content": spec["content"]}
        if spec.get("verify_url"):
            payload["verify_url"] = spec["verify_url"]
        return self.call(payload, timeout=30)

    def restart_derper(self, unit: str) -> dict[str, Any]:
        validate_unit_name(unit)
        if "admission" in unit:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="不能通过重启准入服务来断开连接")
        return self.call({"action": "restart", "unit": unit}, timeout=45)

    def admit(self, url: str, public_key: str) -> dict[str, Any]:
        return self.call({"action": "admit", "url": url, "public_key": public_key}, timeout=20)

    def admission_log(self, unit: str) -> str:
        result = self.call({"action": "logs", "unit": unit}, timeout=25)
        return str(result.get("log") or "")

    def tailscale_status(self) -> str:
        result = self.call({"action": "tailscale_status"}, timeout=35)
        return str(result.get("output") or "")

    def tailscale_netcheck(self) -> str:
        result = self.call({"action": "tailscale_netcheck"}, timeout=50)
        return str(result.get("output") or "")


def probe_ports(host: str, derp_port: int, stun_port: int) -> dict[str, bool | None]:
    return {"derp_tcp": _probe_tcp(host, derp_port), "stun_udp": _probe_stun(host, stun_port)}


def _probe_tcp(host: str, port: int) -> bool | None:
    try:
        with socket.create_connection((host, int(port)), timeout=3):
            return True
    except OSError:
        return False


_STUN_COOKIE = bytes.fromhex("2112A442")
_STUN_SOFTWARE = b"tailnode"
_STUN_FINGERPRINT_XOR = 0x5354554E


def tailscale_stun_request(txid: bytes | None = None) -> tuple[bytes, bytes]:
    """Binding request derper accepts: SOFTWARE tailnode, then FINGERPRINT.

    A bare STUN binding request is discarded by ParseBindingRequest.
    """
    if txid is None:
        txid = os.urandom(12)
    if len(txid) != 12:
        raise ValueError("STUN transaction id 必须是 12 字节")
    attribute = struct.pack("!HH", 0x8022, len(_STUN_SOFTWARE)) + _STUN_SOFTWARE
    header = struct.pack("!HH", 0x0001, len(attribute) + 8) + _STUN_COOKIE + txid
    fingerprint = (zlib.crc32(header + attribute) & 0xFFFFFFFF) ^ _STUN_FINGERPRINT_XOR
    return header + attribute + struct.pack("!HHI", 0x8028, 4, fingerprint), txid


def stun_success_response(data: bytes, txid: bytes) -> bool:
    return len(data) >= 20 and data[:2] == b"\x01\x01" and data[4:8] == _STUN_COOKIE and data[8:20] == txid


def _probe_stun(host: str, port: int) -> bool | None:
    packet, txid = tailscale_stun_request()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.settimeout(2)
        sock.sendto(packet, (host, int(port)))
        data, _addr = sock.recvfrom(2048)
    except OSError:
        return False
    finally:
        sock.close()
    return stun_success_response(data, txid)


_LOCAL_TAILSCALE_COMMANDS = (
    ["tailscale", "status", "--json"],
    ["tailscale", "netcheck", "--format=json"],
)


def _redact_command_error(text: str) -> str:
    lowered = (text or "").lower()
    if "nodekey:" in lowered or "privkey:" in lowered or "private key" in lowered or "-----begin" in lowered:
        return "无法读取本机 Tailscale"
    cleaned = " ".join((text or "").split())
    return cleaned[:300] or "无法读取本机 Tailscale"


def run_local_tailscale(args: list[str], *, timeout: int, allow_partial: bool = False) -> str:
    if list(args) not in _LOCAL_TAILSCALE_COMMANDS:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="不支持的本机 Tailscale 操作")
    binary = shutil.which("tailscale")
    if binary is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="本机没有 Tailscale")
    try:
        completed = subprocess.run([binary, *args[1:]], capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="读取本机 Tailscale 超时") from exc
    except OSError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="无法读取本机 Tailscale") from exc
    stdout = completed.stdout or ""
    if completed.returncode != 0 and not (allow_partial and stdout.strip()):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_redact_command_error(completed.stderr or completed.stdout))
    if not stdout.strip():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="本机 Tailscale 没有返回设备数据")
    return stdout


class LocalTailscale:
    def __init__(self, runner: Callable[..., str] | None = None) -> None:
        self._runner = runner or run_local_tailscale

    def tailscale_status(self) -> str:
        return self._runner(["tailscale", "status", "--json"], timeout=30, allow_partial=False)

    def tailscale_netcheck(self) -> str:
        return self._runner(["tailscale", "netcheck", "--format=json"], timeout=45, allow_partial=True)
