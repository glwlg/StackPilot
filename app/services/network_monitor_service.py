from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from app.core.config import settings


TCP_STATES = {
    "01": "established",
    "0A": "listening",
    "06": "time_wait",
    "08": "close_wait",
}

# Aggregate on the target so SSH never has to transfer individual socket addresses.
NETWORK_PROBE_COMMAND = r"""
set -e
for protocol in tcp tcp6 udp udp6; do
    file="/proc/net/$protocol"
    if [ ! -r "$file" ]; then
        printf '%s\tunavailable\n' "$protocol"
        continue
    fi
    awk -v protocol="$protocol" '
        NR > 1 {
            if (NF < 4) exit 1
            states[toupper($4)]++
            total++
        }
        END {
            if (protocol ~ /^tcp/) {
                printf "%s\tok\t%d\t%d\t%d\t%d\t%d\n", protocol, states["01"], states["0A"], states["06"], states["08"], total - states["01"] - states["0A"] - states["06"] - states["08"]
            } else {
                printf "%s\tok\t%d\n", protocol, total
            }
        }
    ' "$file"
done
if [ -r /proc/net/dev ]; then
    printf 'interfaces\tok\n'
    awk -F: '
        NR > 2 {
            name = $1
            values = $2
            gsub(/^[[:space:]]+|[[:space:]]+$/, "", name)
            gsub(/^[[:space:]]+|[[:space:]]+$/, "", values)
            if (split(values, fields, /[[:space:]]+/) < 16) exit 1
            printf "interface\t%s\t%s\t%s\t%s\t%s\n", name, fields[1], fields[9], fields[4], fields[12]
        }
    ' /proc/net/dev
else
    printf 'interfaces\tunavailable\n'
fi
"""


def local_network_snapshot() -> dict[str, Any]:
    # /proc/net points at the caller's network namespace. A mounted host proc
    # must use PID 1 to avoid reporting the StackPilot container's namespace.
    net_dir = Path(settings.host_proc_dir) / "1" / "net" if settings.host_proc_dir else Path("/proc/net")
    return {
        "sampled_at": time.time(),
        "tcp": {
            "ipv4": _read_protocol(net_dir / "tcp", tcp=True),
            "ipv6": _read_protocol(net_dir / "tcp6", tcp=True),
        },
        "udp": {
            "ipv4": _read_protocol(net_dir / "udp", tcp=False),
            "ipv6": _read_protocol(net_dir / "udp6", tcp=False),
        },
        "interfaces": _read_interfaces(net_dir / "dev"),
    }


def remote_network_snapshot(stdout: str) -> dict[str, Any]:
    protocols: dict[str, dict[str, int] | None] = {}
    interfaces: list[dict[str, Any]] | None = None
    interfaces_seen = False
    for line in stdout.splitlines():
        fields = line.split("\t")
        kind = fields[0]
        if kind in {"tcp", "tcp6", "udp", "udp6"}:
            if kind in protocols:
                raise ValueError("duplicate network protocol")
            if fields[1:] == ["unavailable"]:
                protocols[kind] = None
            elif kind.startswith("tcp") and len(fields) == 7 and fields[1] == "ok":
                protocols[kind] = dict(zip((*TCP_STATES.values(), "other"), _nonnegative_ints(fields[2:])))
            elif kind.startswith("udp") and len(fields) == 3 and fields[1] == "ok":
                protocols[kind] = {"sockets": _nonnegative_ints(fields[2:])[0]}
            else:
                raise ValueError("invalid network protocol data")
        elif kind == "interfaces" and len(fields) == 2 and fields[1] in {"ok", "unavailable"}:
            if interfaces_seen:
                raise ValueError("duplicate network interface status")
            interfaces_seen = True
            interfaces = [] if fields[1] == "ok" else None
        elif kind == "interface" and len(fields) == 6 and interfaces is not None:
            interfaces.append(_interface(fields[1], _nonnegative_ints(fields[2:])))
        else:
            raise ValueError("invalid network probe output")
    if set(protocols) != {"tcp", "tcp6", "udp", "udp6"} or not interfaces_seen:
        raise ValueError("incomplete network probe output")
    return {
        "sampled_at": time.time(),
        "tcp": {"ipv4": protocols["tcp"], "ipv6": protocols["tcp6"]},
        "udp": {"ipv4": protocols["udp"], "ipv6": protocols["udp6"]},
        "interfaces": interfaces,
    }


def _read_protocol(path: Path, *, tcp: bool) -> dict[str, int] | None:
    counts = {name: 0 for name in TCP_STATES.values()} | {"other": 0} if tcp else {"sockets": 0}
    try:
        with path.open(encoding="ascii") as stream:
            next(stream)
            for line in stream:
                fields = line.split()
                if len(fields) < 4:
                    raise ValueError("invalid socket data")
                if tcp:
                    counts[TCP_STATES.get(fields[3].upper(), "other")] += 1
                else:
                    counts["sockets"] += 1
    except OSError:
        return None
    return counts


def _read_interfaces(path: Path) -> list[dict[str, Any]] | None:
    try:
        with path.open(encoding="ascii") as stream:
            next(stream)
            next(stream)
            rows = []
            for line in stream:
                name, values = line.split(":", 1)
                fields = values.split()
                if len(fields) < 16:
                    raise ValueError("invalid network interface data")
                rows.append(_interface(name.strip(), _nonnegative_ints([fields[0], fields[8], fields[3], fields[11]])))
    except OSError:
        return None
    return rows


def _nonnegative_ints(values: list[str]) -> list[int]:
    result = [int(value) for value in values]
    if any(value < 0 for value in result):
        raise ValueError("negative network counter")
    return result


def _interface(name: str, values: list[int]) -> dict[str, Any]:
    if not name:
        raise ValueError("missing network interface name")
    return dict(zip(("name", "bytes_recv", "bytes_sent", "drops_recv", "drops_sent"), (name, *values)))
