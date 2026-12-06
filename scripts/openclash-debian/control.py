#!/usr/bin/python3
"""Root-owned service bridge for an isolated OpenClash runtime."""

import argparse
import http.client
import json
import os
import pwd
import re
import shutil
import socket
import socketserver
import stat
import struct
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import quote

import yaml
from candidate import prepare_candidate
from stream_services import STREAM_SERVICES

STATE = Path("/var/lib/stackpilot-openclash")
MIHOMO_HOME = Path("/etc/mihomo")
RUNTIME = Path("/opt/stackpilot-openclash/runtime")
CONTROL = Path("/run/stackpilot-openclash")
SOCKET = CONTROL / "control.sock"
ACCOUNT = "stackpilot-oc"
ACTION_LOCK = threading.Lock()
STATUS_LOCK = threading.Lock()
last_operation = {"state": "idle", "message": "", "updated_at": 0}
_proxy_cache: tuple[tuple[int, int] | None, str | None] = (None, None)
_OVERLAY_PROXY_NAMES = {
    "US-LB",
    *(
        item.strip()
        for item in os.environ.get("STACKPILOT_OC_OVERLAY_PROXIES", "").split(",")
        if item.strip()
    ),
}


def active() -> bool:
    return subprocess.run(["systemctl", "is-active", "--quiet", "mihomo.service"], check=False).returncode == 0


def set_operation(state: str, message: str) -> None:
    with STATUS_LOCK:
        last_operation.update(state=state, message=message, updated_at=int(time.time()))


def snapshot_state() -> tuple[Path, Path]:
    jobs = STATE / "jobs"
    job_stat = jobs.lstat()
    if not stat.S_ISDIR(job_stat.st_mode) or job_stat.st_uid != 0 or job_stat.st_mode & 0o022:
        raise RuntimeError("任务目录权限不安全")
    holder = Path(tempfile.mkdtemp(prefix="job-", dir=jobs))
    snapshot = holder / "profile"
    snapshot.mkdir()
    try:
        shutil.copytree(STATE / "etc", snapshot / "etc", symlinks=True)
        for relative in ("etc/config", "etc/openclash", "etc/init.d", "etc/luci-uploads", "etc/crontabs"):
            item = snapshot / relative
            if item.is_symlink() or not item.is_dir():
                raise RuntimeError(f"配置目录无效：{relative}")
        (snapshot / "tmp/lock").mkdir(parents=True)
        (snapshot / "control").mkdir()
        account = pwd.getpwnam(ACCOUNT)
        for root, directories, files in os.walk(holder, followlinks=False):
            os.chown(root, account.pw_uid, account.pw_gid, follow_symlinks=False)
            for name in directories + files:
                os.chown(Path(root) / name, account.pw_uid, account.pw_gid, follow_symlinks=False)
        return holder, snapshot
    except Exception:
        shutil.rmtree(holder)
        raise


def generate_snapshot(snapshot: Path) -> None:
    result = subprocess.run(
        [
            "runuser", "-u", ACCOUNT, "--", "/bin/bash", str(RUNTIME / "bin/debian-sandbox"),
            str(snapshot), str(RUNTIME / "share/openclash/debian-generate.sh"),
        ],
        capture_output=True,
        text=True,
        timeout=150,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(f"配置生成失败：{result.stderr[-1200:] or result.stdout[-1200:]}")
    logfile = snapshot / "tmp/openclash.log"
    if logfile.exists() and "[Error]" in logfile.read_text(errors="replace"):
        raise RuntimeError("OpenClash 配置生成失败，请检查运行日志")


def controller_address(config: dict) -> tuple[str, int]:
    value = config.get("external-controller")
    if not isinstance(value, str) or ":" not in value:
        raise RuntimeError("Mihomo 未配置控制接口")
    host, port = value.rsplit(":", 1)
    if host in {"0.0.0.0", "127.0.0.1", "localhost"}:
        number = int(port)
        if 1 <= number <= 65535:
            return "127.0.0.1", number
    raise RuntimeError("Mihomo 控制接口未监听本机回环地址")


def controller_request(config: dict, method: str, endpoint: str, payload: dict | None = None) -> tuple[int, bytes]:
    host, port = controller_address(config)
    headers = {"Content-Type": "application/json"}
    if config.get("secret"):
        headers["Authorization"] = f"Bearer {config['secret']}"
    connection = http.client.HTTPConnection(host, port, timeout=15)
    try:
        connection.request(method, endpoint, json.dumps(payload) if payload is not None else None, headers)
        response = connection.getresponse()
        return response.status, response.read(16 * 1024 * 1024)
    finally:
        connection.close()


def reload_via_controller(path: Path, config: dict) -> None:
    status, body = controller_request(config, "PUT", "/configs?force=true", {"path": str(path)})
    if status != 204:
        raise RuntimeError(f"Mihomo 加载配置失败：HTTP {status} {body[:4096].decode('utf-8', errors='replace')}")


def _source_proxy_names(config: dict) -> set[str]:
    return {
        item["name"]
        for item in (config.get("proxies") or [])
        if isinstance(item, dict) and isinstance(item.get("name"), str) and item["name"] not in _OVERLAY_PROXY_NAMES
    }


def selection_plan(old_config: dict, new_config: dict) -> tuple[dict[str, str], dict[str, str]]:
    status, body = controller_request(old_config, "GET", "/proxies")
    if status != 200:
        raise RuntimeError(f"读取策略组失败：HTTP {status}")
    current = json.loads(body).get("proxies", {})
    old_proxies = _source_proxy_names(old_config)
    new_proxies = _source_proxy_names(new_config)
    switched_profile = bool(old_proxies and new_proxies and old_proxies.isdisjoint(new_proxies))
    before, after = {}, {}
    replacements = (
        ("vless-reality-king", "vr-443"),
        ("vless-reality", "vr"),
        ("hysteria2", "hy2"),
        ("anytls", "at"),
        ("warp", "w"),
    )
    for group in new_config.get("proxy-groups", []):
        if not isinstance(group, dict) or group.get("type") != "select":
            continue
        name = group.get("name")
        selected = current.get(name, {}).get("now")
        if not isinstance(selected, str) or not selected:
            continue
        choices = group.get("proxies") or []
        target = selected
        if target not in choices:
            for old, new in replacements:
                target = target.replace(old, new)
        if target not in choices:
            if switched_profile:
                before[name] = selected
                continue
            raise RuntimeError(f"策略组 {name} 当前选择的节点已不存在：{selected}")
        before[name] = selected
        after[name] = target
    return before, after


def set_selections(config: dict, selections: dict[str, str]) -> None:
    for group, selected in selections.items():
        status, body = controller_request(config, "PUT", "/proxies/" + quote(group, safe=""), {"name": selected})
        if status != 204:
            raise RuntimeError(f"恢复策略组 {group} 的选择失败：HTTP {status} {body[:512].decode('utf-8', errors='replace')}")


def has_subscription_listener(config: dict) -> bool:
    return any(
        isinstance(item, dict) and item.get("name") == "stackpilot-subscription"
        for item in config.get("listeners", [])
    )


def check_controller_port(old_config: dict, new_config: dict) -> None:
    _, old_port = controller_address(old_config)
    _, new_port = controller_address(new_config)
    if new_port == old_port:
        return
    host = new_config["external-controller"].rsplit(":", 1)[0]
    listen_host = "0.0.0.0" if host == "0.0.0.0" else "127.0.0.1"
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind((listen_host, new_port))
        except OSError as exc:
            raise RuntimeError(f"Mihomo 控制接口端口 {new_port} 已被占用") from exc


def restore_runtime(path: Path, old_config: dict, new_config: dict, selections: dict[str, str]) -> None:
    try:
        reload_via_controller(path, new_config)
    except Exception:
        # A changed controller address may itself be the reason the new
        # configuration failed. The durable file is already the old one.
        subprocess.run(["systemctl", "restart", "mihomo.service"], check=True, timeout=90)
        if not active():
            raise RuntimeError("恢复 Mihomo 运行配置失败")
        wait_for_controller(old_config, selections)
    set_selections(old_config, selections)


def write_config(path: Path, contents: bytes, mode: int) -> None:
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".stackpilot-config-", delete=False) as stream:
            temporary = Path(stream.name)
            os.fchmod(stream.fileno(), mode)
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def verify_controller(config: dict) -> None:
    status, _ = controller_request(config, "GET", "/version")
    if status != 200:
        raise RuntimeError(f"Mihomo 控制接口验证失败：HTTP {status}")
    if has_subscription_listener(config):
        with socket.create_connection(("127.0.0.1", 32183), timeout=3):
            pass


def wait_for_controller(config: dict, selections: dict[str, str], timeout: float = 20) -> None:
    deadline = time.monotonic() + timeout
    detail = "控制接口尚未就绪"
    while time.monotonic() < deadline:
        if not active():
            raise RuntimeError("Mihomo 未能正常运行")
        try:
            verify_controller(config)
            status, body = controller_request(config, "GET", "/proxies")
            if status != 200:
                raise RuntimeError(f"读取策略组失败：HTTP {status}")
            proxies = json.loads(body).get("proxies", {})
            if all(group in proxies for group in selections):
                return
            detail = "策略组尚未加载完成"
        except (OSError, ValueError, RuntimeError) as exc:
            detail = str(exc)
        time.sleep(0.2)
    raise RuntimeError(f"Mihomo 控制接口未就绪：{detail}")


def requires_restart(old_config: dict, new_config: dict) -> bool:
    return (
        old_config.get("external-controller") != new_config.get("external-controller")
        or (old_config.get("secret") or "") != (new_config.get("secret") or "")
        or bool((old_config.get("experimental") or {}).get("quic-go-disable-gso"))
        != bool((new_config.get("experimental") or {}).get("quic-go-disable-gso"))
    )


def prune_revisions(home: Path, active_path: Path, keep: int = 3) -> int:
    revisions = home / "stackpilot-revisions"
    if not revisions.is_dir() or revisions.is_symlink():
        return 0
    protected: set[str] = set()
    try:
        active_text = active_path.read_text(encoding="utf-8", errors="replace")
        protected.update(re.findall(r"stackpilot-revisions/([0-9a-f]+)/", active_text))
    except OSError:
        return 0
    entries: list[tuple[float, Path]] = []
    for item in revisions.iterdir():
        if item.is_symlink() or not item.is_dir() or item.name in protected:
            continue
        try:
            mtime = item.stat().st_mtime
        except OSError:
            continue
        entries.append((mtime, item))
    entries.sort(key=lambda pair: pair[0], reverse=True)
    budget = max(0, keep - len(protected))
    removed = 0
    for _mtime, stale in entries[budget:]:
        try:
            shutil.rmtree(stale)
            removed += 1
        except OSError:
            pass
    return removed


def install_config(candidate: Path) -> None:
    active_path = MIHOMO_HOME / "config.yaml"
    previous = active_path.read_bytes()
    old_config = yaml.safe_load(previous)
    mode = active_path.stat().st_mode & 0o777
    was_active = active()
    candidate_bytes = candidate.read_bytes()
    new_config = yaml.safe_load(candidate_bytes)
    check_controller_port(old_config, new_config)
    restart_required = requires_restart(old_config, new_config)
    if has_subscription_listener(new_config) and not has_subscription_listener(old_config):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind(("127.0.0.1", 32183))
            except OSError as exc:
                raise RuntimeError("订阅更新入口端口 32183 已被占用") from exc

    # The controller listener and quic-go GSO environment need a restart.
    before, after = ({}, {})
    if was_active:
        before, after = selection_plan(old_config, new_config)
        if not restart_required:
            reload_via_controller(candidate, old_config)
            try:
                set_selections(new_config, after)
                verify_controller(new_config)
            except Exception:
                restore_runtime(active_path, old_config, new_config, before)
                raise
    service_changed = False
    try:
        write_config(active_path, candidate_bytes, mode)
        if was_active and restart_required:
            service_changed = True
            subprocess.run(["systemctl", "restart", "mihomo.service"], check=True, timeout=90)
        elif not was_active:
            service_changed = True
            subprocess.run(["systemctl", "start", "mihomo.service"], check=True, timeout=90)
        if not active():
            raise RuntimeError("Mihomo 未能正常运行")
        if restart_required or not was_active:
            wait_for_controller(new_config, after)
            if was_active:
                set_selections(new_config, after)
    except Exception:
        write_config(active_path, previous, mode)
        if was_active:
            if restart_required and service_changed:
                subprocess.run(["systemctl", "restart", "mihomo.service"], check=True, timeout=90)
                if not active():
                    raise RuntimeError("恢复 Mihomo 运行配置失败")
                wait_for_controller(old_config, before)
                set_selections(old_config, before)
            elif not restart_required:
                restore_runtime(active_path, old_config, new_config, before)
        elif service_changed and active():
            subprocess.run(["systemctl", "stop", "mihomo.service"], check=True, timeout=90)
        raise
    prune_revisions(MIHOMO_HOME, active_path, keep=3)


def apply() -> None:
    holder, snapshot = snapshot_state()
    try:
        generate_snapshot(snapshot)
        candidate = prepare_candidate(
            snapshot / "etc/openclash",
            MIHOMO_HOME,
            STATE / "debian-overlay.py",
            Path("/usr/local/bin/mihomo"),
            json.loads((STATE / "subscription-transport.json").read_text()),
        )
        install_config(candidate)
    finally:
        shutil.rmtree(holder)


def restart_service() -> None:
    if not active():
        raise RuntimeError("Mihomo 当前未运行")
    config = yaml.safe_load((MIHOMO_HOME / "config.yaml").read_bytes())
    before, _ = selection_plan(config, config)
    subprocess.run(["systemctl", "restart", "mihomo.service"], check=True, timeout=90)
    if not active():
        raise RuntimeError("Mihomo 重启失败")
    wait_for_controller(config, before)
    set_selections(config, before)


def read_state_script(parts: tuple[str, ...], *, optional: bool = False) -> str | None:
    """Read one fixed script without following links in the writable state tree."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directories = [os.open(STATE, flags)]
    try:
        for part in parts[:-1]:
            directories.append(os.open(part, flags, dir_fd=directories[-1]))
        try:
            fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directories[-1])
        except FileNotFoundError:
            if optional:
                return None
            raise
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise RuntimeError("覆写脚本不是普通文件")
            contents = stream.read(65537)
        if len(contents) > 65536:
            raise RuntimeError("覆写脚本超过 64 KB")
        return contents.decode("utf-8")
    finally:
        for fd in reversed(directories):
            os.close(fd)


def overwrite_scripts() -> list[dict]:
    custom_parts = ("etc", "openclash", "custom", "openclash_custom_overwrite.sh")
    overlay_parts = ("debian-overlay.py",)
    return [
        {
            "id": "openclash",
            "path": str(STATE.joinpath(*custom_parts)),
            "content": read_state_script(custom_parts, optional=True),
        },
        {
            "id": "debian",
            "path": str(STATE.joinpath(*overlay_parts)),
            "content": read_state_script(overlay_parts),
        },
    ]


def active_subscription_proxy(fallback: str) -> str:
    global _proxy_cache
    active_path = MIHOMO_HOME / "config.yaml"
    try:
        st = active_path.stat()
    except OSError:
        return fallback
    sig = (st.st_mtime_ns, st.st_size)
    with STATUS_LOCK:
        if _proxy_cache[0] == sig and _proxy_cache[1]:
            return _proxy_cache[1]
    proxy_name = None
    try:
        config = yaml.safe_load(active_path.read_bytes()) or {}
        for item in config.get("listeners") or []:
            if isinstance(item, dict) and item.get("name") == "stackpilot-subscription" and isinstance(item.get("proxy"), str):
                proxy_name = item["proxy"]
                break
    except Exception:
        proxy_name = None
    resolved = proxy_name or fallback
    with STATUS_LOCK:
        _proxy_cache = (sig, resolved)
    return resolved


def execute(action: str, service: str | None = None, *, peer_uid: int | None = None) -> dict:
    if not isinstance(action, str):
        return {"ok": False, "message": "不支持此服务操作"}
    if action == "status":
        with STATUS_LOCK:
            operation = dict(last_operation)
        transport = json.loads((STATE / "subscription-transport.json").read_text())
        return {
            "ok": True,
            "running": active(),
            "operation": operation,
            "subscription_proxy": active_subscription_proxy(transport["proxy"]),
        }
    if action == "overwrite-scripts":
        if peer_uid != 0:
            return {"ok": False, "message": "无权读取覆写脚本"}
        try:
            return {"ok": True, "scripts": overwrite_scripts()}
        except (OSError, UnicodeError, RuntimeError):
            return {"ok": False, "message": "读取覆写脚本失败，请检查文件及权限"}
    if action not in {"apply", "start", "stop", "restart-service", "stream"}:
        return {"ok": False, "message": "不支持此服务操作"}
    if action == "stream" and (not isinstance(service, str) or service not in {name for _, name in STREAM_SERVICES}):
        return {"ok": False, "message": "不支持此流媒体服务"}
    if not ACTION_LOCK.acquire(blocking=False):
        return {"ok": False, "message": "已有操作进行中"}
    set_operation("running", "正在检测流媒体解锁状态" if action == "stream" else "正在处理配置")
    try:
        if action == "stop":
            subprocess.run(["systemctl", "stop", "mihomo.service"], check=True, timeout=90)
            message = "Mihomo 已停止"
        elif action == "restart-service":
            restart_service()
            message = "Mihomo 已重启"
        elif action == "stream":
            if not active():
                raise RuntimeError("Mihomo 当前未运行")
            result = subprocess.run(
                [
                    "runuser", "-u", ACCOUNT, "--", "/bin/bash", str(RUNTIME / "bin/debian-sandbox"),
                    str(STATE), "/bin/sh", "-c", 'exec "$@" >> /tmp/openclash.log 2>&1',
                    "openclash-stream", str(RUNTIME / "share/openclash/openclash_streaming_unlock.lua"), service,
                ],
                timeout=900, check=False,
            )
            if result.returncode:
                raise RuntimeError(f"{service} 解锁检测失败，请查看运行日志")
            message = f"{service} 解锁检测已完成"
        else:
            apply()
            message = "配置已应用"
        set_operation("success", message)
        return {"ok": True, "message": message}
    except Exception as exc:
        message = str(exc) or type(exc).__name__
        set_operation("error", message)
        return {"ok": False, "message": message}
    finally:
        ACTION_LOCK.release()


class Handler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        raw = self.request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        _pid, uid, _gid = struct.unpack("3i", raw)
        if uid not in {0, pwd.getpwnam(ACCOUNT).pw_uid}:
            return
        try:
            request = json.loads(self.rfile.readline(4096))
            result = execute(request.get("action", ""), request.get("service"), peer_uid=uid)
        except (ValueError, AttributeError):
            result = {"ok": False, "message": "请求格式错误"}
        self.wfile.write((json.dumps(result, ensure_ascii=False) + "\n").encode())


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.parse_args()
    account = pwd.getpwnam(ACCOUNT)
    CONTROL.mkdir(mode=0o750, exist_ok=True)
    os.chown(CONTROL, 0, account.pw_gid)
    if SOCKET.exists():
        if not SOCKET.is_socket():
            raise RuntimeError("Control socket path is already in use")
        SOCKET.unlink()
    with Server(str(SOCKET), Handler) as server:
        os.chown(SOCKET, 0, account.pw_gid)
        os.chmod(SOCKET, 0o660)
        server.serve_forever()


if __name__ == "__main__":
    main()
