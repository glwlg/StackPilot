#!/usr/bin/env python3
"""Keep aTrust's own private-network traffic out of its host's Mihomo TUN."""

import argparse
import ipaddress
import json
import queue
import re
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass

TABLE = "stackpilot_atrust_bypass"
OWNER = "stackpilot-atrust-bypass-v1"
MARK = "0x40000000"
MASK = "0x40000000"
PRIORITY = 8990


@dataclass(frozen=True)
class Identity:
    address: str
    mac: str


def command(*args: str, input_text: str | None = None, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(args, input=input_text, capture_output=True, text=True, check=check, timeout=15)


def matching_containers(image: str) -> list[tuple[str, str]]:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", image):
        raise ValueError("aTrust 镜像名称无效")
    result = command(
        "/usr/bin/docker", "ps", "--no-trunc", "--format", "{{json .}}",
    )
    containers = []
    for line in result.stdout.splitlines():
        info = json.loads(line)
        # Match the repository's image name, not its registry, namespace or tag.
        repository = info["Image"].split("@", 1)[0].rsplit("/", 1)[-1].split(":", 1)[0]
        if image.lower() in repository.lower():
            containers.append((info["ID"], info["Names"]))
    return containers


def container_identities(image: str, network: str) -> list[tuple[str, Identity]]:
    containers = matching_containers(image)
    for _ in range(3):
        identities = []
        for container_id, name in containers:
            result = command("/usr/bin/docker", "inspect", "--type", "container", container_id, check=False)
            if result.returncode:
                # Refresh the whole snapshot if a container was replaced while
                # it was being inspected, so its replacement is not missed.
                refreshed = matching_containers(image)
                if container_id in {item[0] for item in refreshed}:
                    raise RuntimeError(f"无法检查 aTrust 容器：{result.stderr.strip()}")
                containers = refreshed
                break
            info = json.loads(result.stdout)[0]
            if not info["State"]["Running"]:
                continue
            endpoint = info["NetworkSettings"]["Networks"].get(network)
            if not endpoint or not endpoint.get("IPAddress") or not endpoint.get("MacAddress"):
                continue
            address = str(ipaddress.IPv4Address(endpoint["IPAddress"]))
            mac = endpoint["MacAddress"].lower()
            if not re.fullmatch(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", mac):
                raise RuntimeError("aTrust 容器的网络地址无效")
            identities.append((name, Identity(address, mac)))
        else:
            return identities
    raise RuntimeError("aTrust 容器持续变化，无法确认网络地址")


def validate_bridge(bridge: str) -> None:
    if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,15}", bridge):
        raise ValueError("Docker 网桥名称无效")


def nft_batch(identities: list[Identity], bridge: str, replace: bool) -> str:
    validate_bridge(bridge)
    for identity in identities:
        address = str(ipaddress.IPv4Address(identity.address))
        mac = identity.mac.lower()
        if not re.fullmatch(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", mac):
            raise ValueError("aTrust 容器的 MAC 地址无效")
    commands = []
    if replace:
        commands.append(f"delete table inet {TABLE}")
    commands.extend([
        f'add table inet {TABLE} {{ comment "{OWNER}"; }}',
        f"add chain inet {TABLE} mark_packets {{ type filter hook prerouting priority mangle; policy accept; }}",
        f"add chain inet {TABLE} early_nat {{ type nat hook prerouting priority dstnat; policy accept; }}",
    ])
    for identity in identities:
        address = str(ipaddress.IPv4Address(identity.address))
        mac = identity.mac.lower()
        match = (
            f'iifname "{bridge}" ether saddr {mac} ip saddr {address} '
            "ip daddr 10.0.0.0/8 meta l4proto { tcp, udp }"
        )
        commands.append(f"add rule inet {TABLE} mark_packets {match} counter meta mark set meta mark | {MARK}")
        # A same-destination DNAT keeps Mihomo's later auto-redirect from
        # intercepting TCP while preserving the original destination.
        commands.append(f"add rule inet {TABLE} early_nat {match} fib daddr type != local counter dnat ip to ip daddr")
    return "\n".join(commands) + "\n"


def table_contents() -> str | None:
    result = command("/usr/sbin/nft", "list", "table", "inet", TABLE, check=False)
    if result.returncode:
        if "No such file or directory" in result.stderr:
            return None
        raise RuntimeError(f"无法检查 aTrust 网络规则：{result.stderr.strip()}")
    if OWNER not in result.stdout:
        raise RuntimeError("aTrust 网络规则表已被其他程序占用")
    return result.stdout


def own_rule(rule: dict) -> bool:
    return (
        rule.get("priority") == PRIORITY
        and rule.get("table") == "main"
        and rule.get("fwmark") == MARK
        and rule.get("fwmask") == MASK
    )


def ensure_ip_rule() -> None:
    result = command("/usr/sbin/ip", "-j", "-4", "rule", "show")
    rules = [rule for rule in json.loads(result.stdout) if rule.get("priority") == PRIORITY]
    if rules:
        if len(rules) != 1 or not own_rule(rules[0]):
            raise RuntimeError(f"策略路由优先级 {PRIORITY} 已被占用")
        return
    command("/usr/sbin/ip", "-4", "rule", "add", "priority", str(PRIORITY), "fwmark", f"{MARK}/{MASK}", "lookup", "main")


def rules_match(current: str, identities: list[Identity], bridge: str) -> bool:
    lines = [line.strip() for line in current.splitlines() if "iifname " in line]
    if len(lines) != len(identities) * 2:
        return False
    for identity in identities:
        match = (
            f'iifname "{bridge}" ether saddr {identity.mac.lower()} ip saddr {identity.address} '
            "ip daddr 10.0.0.0/8 meta l4proto { tcp, udp } "
        )
        selected = [line for line in lines if match in line]
        if (
            len(selected) != 2
            or not any(f"meta mark set meta mark | {MARK}" in line for line in selected)
            or not any("dnat ip to ip daddr" in line for line in selected)
        ):
            return False
    return True


def reconcile(image: str, network: str, bridge: str) -> None:
    containers = container_identities(image, network)
    identities = sorted({identity for _, identity in containers}, key=lambda item: (item.address, item.mac))
    current = table_contents()
    ensure_ip_rule()
    if current is not None and rules_match(current, identities, bridge):
        return
    command("/usr/sbin/nft", "-f", "-", input_text=nft_batch(identities, bridge, current is not None))
    if containers:
        print(f"aTrust 网络规则已更新：{', '.join(name for name, _ in containers)}", flush=True)
    else:
        print("aTrust 容器不存在、未运行或未连接网络", flush=True)


def remove_rules() -> None:
    current = table_contents()
    if current is not None:
        command("/usr/sbin/nft", "delete", "table", "inet", TABLE)
    result = command("/usr/sbin/ip", "-j", "-4", "rule", "show")
    rules = [rule for rule in json.loads(result.stdout) if rule.get("priority") == PRIORITY]
    if len(rules) == 1 and own_rule(rules[0]):
        command("/usr/sbin/ip", "-4", "rule", "del", "priority", str(PRIORITY), "fwmark", f"{MARK}/{MASK}", "lookup", "main")


def watch(image: str, network: str, bridge: str) -> None:
    events = subprocess.Popen(
        [
            "/usr/bin/docker", "events", "--format", "{{json .}}",
            "--filter", "type=container", "--filter", "type=network",
            "--since", str(int(time.time()) - 5),
        ],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1,
    )
    messages: queue.Queue[str | None] = queue.Queue()

    def read_events() -> None:
        assert events.stdout is not None
        for line in events.stdout:
            messages.put(line)
        messages.put(None)

    threading.Thread(target=read_events, daemon=True).start()
    try:
        reconcile(image, network, bridge)
        while True:
            try:
                message = messages.get(timeout=15)
            except queue.Empty:
                reconcile(image, network, bridge)
                continue
            if message is None:
                raise RuntimeError("Docker 事件流已中断")
            event = json.loads(message)
            if event.get("Action") in {"start", "die", "destroy", "rename", "connect", "disconnect"}:
                reconcile(image, network, bridge)
    finally:
        events.terminate()
        try:
            events.wait(timeout=3)
        except subprocess.TimeoutExpired:
            events.kill()
            events.wait()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--image", required=True)
    parser.add_argument("--network", required=True)
    parser.add_argument("--bridge", required=True)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    validate_bridge(args.bridge)

    def stop(_signum: int, _frame: object) -> None:
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    try:
        if args.once:
            reconcile(args.image, args.network, args.bridge)
        else:
            watch(args.image, args.network, args.bridge)
    except KeyboardInterrupt:
        # Docker live-restore can keep the container running after dockerd
        # stops, so removing the last known rules here could reopen the loop.
        print("aTrust 网络规则已保留", flush=True)
    except Exception as exc:
        print(f"aTrust 网络规则维护失败：{exc}", file=sys.stderr, flush=True)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
