#!/usr/bin/python3
"""Run OpenClash's configured subscription and service schedules."""

import datetime
import fcntl
import json
import os
import subprocess
from pathlib import Path

from stream_services import STREAM_SERVICES

STATE = Path("/var/lib/stackpilot-openclash")
RUNTIME = Path("/opt/stackpilot-openclash/runtime")
SANDBOX = RUNTIME / "bin/debian-sandbox"
MARKER = STATE / "tmp/schedule.json"
RESTART_MARKER = STATE / "tmp/schedule-restart.json"
STREAM_MARKER = STATE / "tmp/schedule-stream.json"


def setting(name: str, default: str) -> str:
    result = subprocess.run(
        ["/bin/bash", str(SANDBOX), str(STATE), "uci", "-q", "get", f"openclash.config.{name}"],
        capture_output=True, text=True, timeout=15, check=False,
    )
    if result.returncode == 1 and not result.stdout:
        return default
    if result.returncode:
        raise RuntimeError(f"无法读取 OpenClash 设置：{name}")
    return result.stdout.strip()


def scheduled_key(now: datetime.datetime, week: str, hour: int) -> str | None:
    if not 0 <= hour <= 23 or week not in {"*", "0", "1", "2", "3", "4", "5", "6"}:
        raise ValueError("订阅更新时间无效")
    cron_weekday = (now.weekday() + 1) % 7
    if (week == "*" or int(week) == cron_weekday) and now.hour >= hour:
        return now.strftime("%Y-%m-%d") + f"/{week}/{hour}"
    return None


def write_marker(path: Path, value: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value))
    os.replace(temporary, path)


def run_restart(now: datetime.datetime) -> None:
    if setting("auto_restart", "0") != "1" or now.minute != 0:
        return
    hour = int(setting("auto_restart_day_time", "0"))
    if now.hour != hour:
        return
    key = scheduled_key(now, setting("auto_restart_week_time", "1"), hour)
    previous = json.loads(RESTART_MARKER.read_text()) if RESTART_MARKER.exists() else {}
    if not key or key == previous.get("key"):
        return
    result = subprocess.run(
        ["/bin/bash", str(SANDBOX), str(STATE), "/etc/init.d/openclash", "restart-service"],
        timeout=180, capture_output=True, text=True, check=False,
    )
    if result.returncode:
        raise RuntimeError(f"定时重启失败：{result.stdout.strip() or result.stderr.strip()}")
    write_marker(RESTART_MARKER, {"key": key, "timestamp": int(now.timestamp())})


def run_subscription(now: datetime.datetime) -> None:
    if setting("auto_update", "0") != "1":
        return
    previous = json.loads(MARKER.read_text()) if MARKER.exists() else {}
    mode = setting("config_auto_update_mode", "0")
    if mode == "0":
        key = scheduled_key(now, setting("config_update_week_time", "1"), int(setting("auto_update_time", "0")))
        if not key or key == previous.get("key"):
            return
    elif mode == "1":
        interval = int(setting("config_update_interval", "60"))
        if interval <= 0:
            raise ValueError("订阅更新间隔无效")
        if now.timestamp() - previous.get("timestamp", 0) < interval * 60:
            return
        key = ""
    else:
        raise ValueError("订阅更新模式无效")

    write_marker(MARKER, {"key": key, "timestamp": int(now.timestamp())})
    result = subprocess.run(
        ["/bin/bash", str(SANDBOX), str(STATE), str(RUNTIME / "share/openclash/openclash.sh")],
        timeout=1800, check=False,
    )
    if result.returncode:
        raise RuntimeError("订阅更新失败，请检查 OpenClash 运行日志")


def run_streaming(now: datetime.datetime) -> None:
    if setting("stream_auto_select", "0") != "1":
        return
    interval = int(setting("stream_auto_select_interval", "30"))
    if not 1 <= interval <= 10080:
        raise ValueError("流媒体检测间隔必须为 1 至 10080 分钟")
    if subprocess.run(["systemctl", "is-active", "--quiet", "mihomo.service"], check=False).returncode:
        return
    previous = json.loads(STREAM_MARKER.read_text()) if STREAM_MARKER.exists() else {}
    errors = []
    for key, service in STREAM_SERVICES:
        if setting(f"stream_auto_select_{key}", "0") != "1":
            continue
        if now.timestamp() - previous.get(key, 0) < interval * 60:
            continue
        try:
            result = subprocess.run(
                ["/bin/bash", str(SANDBOX), str(STATE), "/etc/init.d/openclash", "stream", service],
                timeout=1000, capture_output=True, text=True, check=False,
            )
        except subprocess.TimeoutExpired:
            errors.append(f"{service} 解锁检测超时")
            continue
        if result.returncode:
            errors.append(f"{service} 解锁检测失败：{result.stdout.strip() or result.stderr.strip()}")
            continue
        previous[key] = int(now.timestamp())
        write_marker(STREAM_MARKER, previous)
    if errors:
        raise RuntimeError("；".join(errors))


def main() -> None:
    if not (STATE / "etc/config/openclash").is_file():
        raise RuntimeError("OpenClash 配置不存在")
    lockfile = STATE / "tmp/schedule.lock"
    with lockfile.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        now = datetime.datetime.now().astimezone()
        errors = []
        for job in (run_restart, run_subscription, run_streaming):
            try:
                job(now)
            except Exception as exc:
                errors.append(str(exc))
        if errors:
            raise RuntimeError("；".join(errors))


if __name__ == "__main__":
    main()
