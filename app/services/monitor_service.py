from __future__ import annotations

import platform
import time
from pathlib import Path
from typing import Any

import psutil

from app.core.config import settings
from app.services.docker_service import docker_summary, list_containers
from app.services.runner_service import RunnerResult


def system_snapshot(*, cpu_interval: float | None = 0.2) -> dict[str, Any]:
    memory = psutil.virtual_memory()
    disk = psutil.disk_usage("/")
    net = psutil.net_io_counters()
    boot_time = psutil.boot_time()
    try:
        load = psutil.getloadavg()
    except (AttributeError, OSError):
        load = (0.0, 0.0, 0.0)
    return {
        "hostname": platform.node() or "localhost",
        "os": f"{platform.system()} {platform.release()}".strip(),
        "arch": platform.machine(),
        "cpu_percent": psutil.cpu_percent(interval=cpu_interval),
        "cpu_count": psutil.cpu_count() or 0,
        "load": [round(value, 2) for value in load],
        "memory": {
            "total": memory.total,
            "used": memory.used,
            "percent": memory.percent,
        },
        "disk": {
            "total": disk.total,
            "used": disk.used,
            "percent": disk.percent,
        },
        "network": {
            "bytes_sent": net.bytes_sent,
            "bytes_recv": net.bytes_recv,
        },
        "boot_time": boot_time,
    }


def _top_containers(containers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        containers,
        key=lambda item: item.get("stats", {}).get("memory_usage") or 0,
        reverse=True,
    )[:8]


def monitoring_payload(*, include_container_stats: bool = True) -> dict[str, Any]:
    psutil.cpu_percent(interval=None)
    started = time.monotonic()
    containers = list_containers(all_containers=True, include_stats=include_container_stats)
    docker = docker_summary()
    temperatures = temperature_sensors()
    power = power_status()
    disks = disk_health()
    host_proc = Path(settings.host_proc_dir) if settings.host_proc_dir else None
    if host_proc and host_proc.exists():
        top_processes, services = _scan_host_proc(host_proc, limit=8)
    else:
        top_processes = process_rankings()
        services = []
    elapsed = time.monotonic() - started
    cpu_interval = None if elapsed >= 0.05 else max(0.01, 0.05 - elapsed)
    return {
        "system": system_snapshot(cpu_interval=cpu_interval),
        "docker": docker,
        "temperatures": temperatures,
        "power": power,
        "disks": disks,
        "services": services,
        "top_containers": _top_containers(containers),
        "top_processes": top_processes,
        "alerts": build_alerts(containers),
    }


def container_stats_payload() -> dict[str, Any]:
    containers = list_containers(all_containers=True, include_stats=True)
    return {
        "top_containers": _top_containers(containers),
        "alerts": build_alerts(containers),
    }


def remote_monitoring_payload(probe: RunnerResult) -> dict[str, Any]:
    values = _parse_probe_stdout(probe.stdout)
    memory_total = _int_value(values.get("memory_mb")) * 1024 * 1024
    memory_used = _int_value(values.get("used_mb")) * 1024 * 1024
    disk_total = _int_value(values.get("disk_total_kb")) * 1024
    disk_used = _int_value(values.get("disk_used_kb")) * 1024
    return {
        "system": {
            "hostname": values.get("hostname") or "remote",
            "os": values.get("os") or "Linux",
            "arch": "",
            "cpu_percent": 0,
            "cpu_count": 0,
            "load": [0, 0, 0],
            "memory": {
                "total": memory_total,
                "used": memory_used,
                "percent": _percent(memory_used, memory_total),
            },
            "disk": {
                "total": disk_total,
                "used": disk_used,
                "percent": _percent(disk_used, disk_total),
            },
            "network": {"bytes_sent": 0, "bytes_recv": 0},
            "boot_time": None,
        },
        "docker": {"containers": 0, "containers_running": 0, "images": 0, "volumes": 0, "networks": 0},
        "temperatures": [],
        "power": [],
        "disks": [],
        "services": [],
        "top_containers": [],
        "top_processes": [],
        "alerts": [],
    }


def _parse_probe_stdout(stdout: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("hostname="):
            values["hostname"] = line.split("=", 1)[1].strip()
        elif line.startswith("os="):
            values["os"] = line.split("=", 1)[1].strip()
        elif line.startswith("memory_mb="):
            for part in line.split():
                if "=" in part:
                    key, value = part.split("=", 1)
                    values[key] = value
        elif " " in line and line.endswith(" /"):
            parts = line.split()
            if len(parts) >= 5:
                values["disk_total_kb"] = parts[1]
                values["disk_used_kb"] = parts[2]
    return values


def process_rankings(limit: int = 8) -> list[dict[str, Any]]:
    host_proc = Path(settings.host_proc_dir) if settings.host_proc_dir else None
    if host_proc and host_proc.exists():
        return host_process_rankings(host_proc, limit)
    rows: list[dict[str, Any]] = []
    for process in psutil.process_iter(["pid", "name", "username", "cpu_percent", "memory_percent", "status"]):
        try:
            info = process.info
            rows.append(
                {
                    "pid": info.get("pid"),
                    "name": info.get("name") or "--",
                    "user": info.get("username") or "--",
                    "status": info.get("status") or "--",
                    "cpu_percent": round(float(info.get("cpu_percent") or 0), 2),
                    "memory_percent": round(float(info.get("memory_percent") or 0), 2),
                }
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return sorted(rows, key=lambda item: (item["memory_percent"], item["cpu_percent"]), reverse=True)[:limit]


def _scan_host_proc(
    proc_dir: Path,
    *,
    limit: int = 8,
    include_processes: bool = True,
    include_services: bool = True,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    memory_total = host_memory_total(proc_dir) if include_processes else 0
    process_rows: list[dict[str, Any]] = []
    service_processes: list[tuple[int, str, str]] = []
    for item in proc_dir.iterdir():
        if not item.name.isdigit():
            continue
        pid = int(item.name)
        if include_processes:
            try:
                status_data = parse_proc_status(item / "status")
                rss = int(status_data.get("VmRSS", "0").split()[0]) * 1024 if status_data.get("VmRSS") else 0
                process_rows.append(
                    {
                        "pid": pid,
                        "name": status_data.get("Name") or "--",
                        "user": status_data.get("Uid", "--").split()[0],
                        "status": status_data.get("State", "--").split()[0],
                        "cpu_percent": 0,
                        "memory_percent": round((rss / memory_total) * 100, 2) if memory_total else 0,
                    }
                )
            except (OSError, ValueError):
                pass
        if include_services:
            comm = _read_text(item / "comm") or ""
            cmdline = (_read_text(item / "cmdline") or "").replace("\x00", " ")
            service_processes.append((pid, comm, cmdline))

    ranked = sorted(process_rows, key=lambda row: row["memory_percent"], reverse=True)[:limit] if include_processes else []
    if not include_services:
        return ranked, []
    targets = {
        "Docker": ("dockerd",),
        "SSH": ("sshd",),
        "Cron": ("cron", "crond"),
        "Journal": ("systemd-journald",),
    }
    services = []
    for name, patterns in targets.items():
        matches = [
            {"pid": pid, "name": comm}
            for pid, comm, cmdline in service_processes
            if any(pattern in comm or pattern in cmdline for pattern in patterns)
        ]
        services.append(
            {
                "name": name,
                "status": "running" if matches else "missing",
                "processes": matches[:5],
                "count": len(matches),
            }
        )
    return ranked, services


def host_process_rankings(proc_dir: Path, limit: int) -> list[dict[str, Any]]:
    ranked, _ = _scan_host_proc(proc_dir, limit=limit, include_processes=True, include_services=False)
    return ranked


def host_memory_total(proc_dir: Path) -> int:
    try:
        for line in (proc_dir / "meminfo").read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        return 0
    return 0


def parse_proc_status(path: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        result[key] = value.strip()
    return result


def build_alerts(containers: list[dict[str, Any]]) -> list[dict[str, str]]:
    alerts: list[dict[str, str]] = []
    for container in containers:
        if container["status"] == "running" and container.get("health") == "unhealthy":
            alerts.append(
                {
                    "level": "critical",
                    "title": f"{container['name']} 健康检查失败",
                    "message": "容器报告 unhealthy",
                }
            )
    return alerts[:10]


def temperature_sensors() -> list[dict[str, Any]]:
    sys_dir = Path(settings.host_sys_dir) if settings.host_sys_dir else None
    if sys_dir is None or not sys_dir.exists():
        return []
    rows: list[dict[str, Any]] = []
    thermal_dir = sys_dir / "class" / "thermal"
    if thermal_dir.exists():
        for zone in sorted(thermal_dir.glob("thermal_zone*")):
            temp = _temperature_value(_read_text(zone / "temp"))
            if temp is None:
                continue
            rows.append(
                {
                    "name": _read_text(zone / "type") or zone.name,
                    "value": temp,
                    "source": zone.name,
                    "status": _temperature_status(temp),
                }
            )
    hwmon_dir = sys_dir / "class" / "hwmon"
    if hwmon_dir.exists():
        for chip in sorted(hwmon_dir.glob("hwmon*")):
            chip_name = _read_text(chip / "name") or chip.name
            for item in sorted(chip.glob("temp*_input")):
                temp = _temperature_value(_read_text(item))
                if temp is None:
                    continue
                label = _read_text(item.with_name(item.name.replace("_input", "_label"))) or chip_name
                rows.append(
                    {
                        "name": label,
                        "value": temp,
                        "source": chip_name,
                        "status": _temperature_status(temp),
                    }
                )
    return rows[:24]


def power_status() -> list[dict[str, Any]]:
    sys_dir = Path(settings.host_sys_dir) if settings.host_sys_dir else None
    if sys_dir is None or not sys_dir.exists():
        return []
    power_dir = sys_dir / "class" / "power_supply"
    if not power_dir.exists():
        return []
    rows: list[dict[str, Any]] = []
    for item in sorted(power_dir.iterdir()):
        if not item.is_dir():
            continue
        status_value = _read_text(item / "status") or "unknown"
        capacity = _read_text(item / "capacity")
        rows.append(
            {
                "name": item.name,
                "type": _read_text(item / "type") or "power",
                "status": status_value,
                "capacity": int(capacity) if capacity and capacity.isdigit() else None,
                "online": _read_text(item / "online"),
            }
        )
    return rows


def disk_health() -> list[dict[str, Any]]:
    sys_dir = Path(settings.host_sys_dir) if settings.host_sys_dir else None
    if sys_dir is None or not sys_dir.exists():
        return []
    block_dir = sys_dir / "block"
    if not block_dir.exists():
        return []
    rows: list[dict[str, Any]] = []
    for item in sorted(block_dir.iterdir()):
        name = item.name
        if name.startswith(("loop", "ram")):
            continue
        size_text = _read_text(item / "size")
        sectors = int(size_text) if size_text and size_text.isdigit() else 0
        state = _read_text(item / "device" / "state") or _read_text(item / "device" / "status")
        rows.append(
            {
                "name": name,
                "model": _read_text(item / "device" / "model") or _read_text(item / "device" / "name") or name,
                "size": sectors * 512,
                "rotational": _read_text(item / "queue" / "rotational") == "1",
                "removable": _read_text(item / "removable") == "1",
                "state": state,
                "status": _disk_status(state),
            }
        )
    return rows


def service_statuses() -> list[dict[str, Any]]:
    host_proc = Path(settings.host_proc_dir) if settings.host_proc_dir else None
    if host_proc is None or not host_proc.exists():
        return []
    _, services = _scan_host_proc(host_proc, include_processes=False, include_services=True)
    return services


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None


def _temperature_value(raw: str | None) -> float | None:
    if raw is None:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    if value > 1000:
        value = value / 1000
    return round(value, 1)


def _temperature_status(value: float) -> str:
    if value >= 85:
        return "failed"
    if value >= 70:
        return "warning"
    return "ok"


def _disk_status(state: str | None) -> str:
    if not state:
        return "unchecked"
    return "ok" if state.lower() in {"running", "live", "active"} else "warning"


def _int_value(value: str | None) -> int:
    try:
        return int(float(str(value or 0)))
    except ValueError:
        return 0


def _percent(used: int, total: int) -> int:
    if total <= 0:
        return 0
    return round((used / total) * 100)
