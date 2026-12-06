#!/usr/bin/env python3
"""Prepare and validate a complete Mihomo candidate without touching its live config."""

import argparse
import ipaddress
import json
import os
import shutil
import stat
import subprocess
from pathlib import Path
from uuid import uuid4

import yaml

RESOURCE_DIRS = ("rule_provider", "proxy_provider", "proxy_providers")
GEO_FILES = ("Country.mmdb", "GeoIP.dat", "GeoSite.dat", "GeoLite2-ASN.mmdb")


def regular_bytes(path: Path, limit: int = 16 * 1024 * 1024) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise RuntimeError(f"Not a regular file: {path.name}")
        data = stream.read(limit + 1)
        if len(data) > limit:
            raise RuntimeError(f"File is too large: {path.name}")
        return data


def verify_geo_data(home: Path) -> None:
    # Mihomo's own geodata updater owns these files. The same files are used
    # during validation and by the running service.
    for name in GEO_FILES:
        path = home / name
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise RuntimeError(f"Geodata must be a regular file: {name}")


def copy_resources(source: Path, revision: Path) -> None:
    for name in RESOURCE_DIRS:
        src = source / name
        if not src.exists():
            continue
        if src.is_symlink() or not src.is_dir():
            raise RuntimeError(f"Invalid provider directory: {name}")
        for root, dirs, files in os.walk(src, followlinks=False):
            root_path = Path(root)
            if any((root_path / child).is_symlink() for child in dirs + files):
                raise RuntimeError(f"Provider directory contains a symbolic link: {name}")
        shutil.copytree(src, revision / name)


def relocate_providers(config: dict, revision_name: str) -> None:
    for key, directory in (("rule-providers", "rule_provider"), ("proxy-providers", "proxy_provider")):
        providers = config.get(key) or {}
        if not isinstance(providers, dict):
            raise RuntimeError(f"{key} is not a mapping")
        for provider in providers.values():
            if not isinstance(provider, dict) or not provider.get("path"):
                continue
            old = Path(str(provider["path"]))
            if old.is_absolute() or ".." in old.parts or len(old.parts) != 2 or old.parts[0] != directory:
                raise RuntimeError(f"Unsupported provider path: {provider['path']}")
            provider["path"] = f"./stackpilot-revisions/{revision_name}/{directory}/{old.name}"


def select_subscription_proxy(config: dict, preferred: object) -> str:
    groups = [
        item for item in (config.get("proxy-groups") or [])
        if isinstance(item, dict) and isinstance(item.get("name"), str) and item.get("name")
    ]
    proxies = [
        item for item in (config.get("proxies") or [])
        if isinstance(item, dict) and isinstance(item.get("name"), str) and item.get("name")
    ]
    available = {item["name"] for item in groups + proxies}
    if isinstance(preferred, str) and preferred in available:
        return preferred
    for item in groups:
        if item.get("type") == "select":
            return item["name"]
    if groups:
        return groups[0]["name"]
    raise RuntimeError("订阅更新出口不存在，请检查策略组")


def add_subscription_listener(config: dict, transport: dict) -> None:
    group = select_subscription_proxy(config, transport.get("proxy"))
    username = transport["username"]
    password = transport["password"]
    if not all(isinstance(value, str) and value.isascii() and value and value.replace("-", "").replace("_", "").isalnum()
               for value in (username, password)):
        raise RuntimeError("订阅更新入口认证配置无效")
    listeners = config.setdefault("listeners", [])
    if not isinstance(listeners, list):
        raise RuntimeError("Mihomo 监听配置无效")
    if any(str(config.get(key)) == "32183" for key in ("port", "socks-port", "mixed-port", "redir-port", "tproxy-port")):
        raise RuntimeError("订阅更新入口端口已被配置占用")
    if any(
        isinstance(item, dict) and (item.get("name") == "stackpilot-subscription" or str(item.get("port")) == "32183")
        for item in listeners
    ):
        raise RuntimeError("订阅更新入口端口已被配置占用")
    listeners.append({
        "name": "stackpilot-subscription",
        "type": "mixed",
        "listen": "127.0.0.1",
        "port": 32183,
        "udp": False,
        "proxy": group,
        "users": [{"username": username, "password": password}],
    })


def apply_debian_settings(config: dict, settings: dict) -> None:
    """Apply validated Debian-specific settings after the host overlay."""
    if not isinstance(settings, dict):
        raise RuntimeError("Debian 插件设置无效")
    stack = settings.get("tun_stack")
    routes = settings.get("route_exclude")
    auto_update = settings.get("geo_auto_update")
    interval = settings.get("geo_update_interval")
    if stack not in {"system", "gvisor", "mixed"}:
        raise RuntimeError("TUN 网络栈无效")
    if not isinstance(routes, list) or not all(isinstance(item, str) for item in routes):
        raise RuntimeError("TUN 直连网段无效")
    try:
        for item in routes:
            ipaddress.ip_network(item, strict=False)
    except ValueError as exc:
        raise RuntimeError(f"TUN 直连网段无效：{item}") from exc
    if auto_update not in {"source", "0", "1"}:
        raise RuntimeError("GEO 自动更新设置无效")
    if interval != "source":
        if not isinstance(interval, str) or not interval.isascii() or not interval.isdecimal() or not 1 <= int(interval) <= 8760:
            raise RuntimeError("GEO 更新间隔必须为 1 至 8760 小时")
    tun = config.get("tun")
    if not isinstance(tun, dict) or not tun.get("enable"):
        raise RuntimeError("Debian TUN 配置无效")
    tun["stack"] = stack
    tun["route-exclude-address"] = routes
    if auto_update != "source":
        config["geo-auto-update"] = auto_update == "1"
    if interval != "source":
        config["geo-update-interval"] = int(interval)


def prepare_candidate(source: Path, home: Path, overlay: Path, mihomo: Path, transport: dict | None = None) -> Path:
    """Create a separate revision; any failure leaves the active config untouched."""
    source, home, overlay, mihomo = map(Path, (source, home, overlay, mihomo))
    generated = source / "debian-generated.yaml"
    generated_bytes = regular_bytes(generated)
    settings = json.loads(regular_bytes(source / "debian-settings.json", 1024 * 1024))
    verify_geo_data(home)

    revisions = home / "stackpilot-revisions"
    if revisions.is_symlink():
        raise RuntimeError("Revision directory must not be a symbolic link")
    revisions.mkdir(mode=0o700, exist_ok=True)
    name = uuid4().hex
    revision = revisions / name
    revision.mkdir(mode=0o700)
    try:
        input_path = revision / "openclash.yaml"
        output_path = revision / "config.yaml"
        input_path.write_bytes(generated_bytes)
        os.chmod(input_path, 0o600)
        copy_resources(source, revision)
        env = os.environ.copy()
        env.update(STACKPILOT_OC_SOURCE=str(input_path), STACKPILOT_OC_OUTPUT=str(output_path))
        process = subprocess.run(
            ["/usr/bin/python3", str(overlay)],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if process.returncode != 0:
            raise RuntimeError(f"Debian overwrite failed: {process.stderr[-2000:]}")
        config = yaml.safe_load(regular_bytes(output_path))
        if not isinstance(config, dict):
            raise RuntimeError("Generated configuration is not a mapping")
        apply_debian_settings(config, settings)
        relocate_providers(config, name)
        if transport is not None:
            add_subscription_listener(config, transport)
        output_path.write_text(yaml.safe_dump(config, allow_unicode=True, sort_keys=False))
        os.chmod(output_path, 0o600)
        result = subprocess.run(
            [str(mihomo), "-t", "-d", str(home), "-f", str(output_path)],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(f"Mihomo validation failed: {result.stderr[-2000:]} {result.stdout[-2000:]}")
        return output_path
    except Exception:
        shutil.rmtree(revision)
        raise


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--mihomo-home", type=Path, required=True)
    parser.add_argument("--overlay", type=Path, required=True)
    parser.add_argument("--mihomo-bin", type=Path, required=True)
    parser.add_argument("--transport", type=Path)
    args = parser.parse_args()
    transport = None
    if args.transport:
        transport = json.loads(args.transport.read_text())
    print(prepare_candidate(args.source, args.mihomo_home, args.overlay, args.mihomo_bin, transport))


if __name__ == "__main__":
    main()
