#!/usr/bin/python3
"""Initialize Debian-specific settings from the active Mihomo configuration."""

import argparse
import ipaddress
import subprocess
from pathlib import Path

import yaml

SANDBOX = Path("/opt/stackpilot-openclash/runtime/bin/debian-sandbox")


def initial_values(config: dict) -> dict:
    if not isinstance(config, dict) or not isinstance(config.get("tun"), dict):
        raise RuntimeError("当前 Mihomo 配置缺少 TUN 设置")
    tun = config["tun"]
    stack = tun.get("stack")
    routes = tun.get("route-exclude-address", [])
    if stack not in {"system", "gvisor", "mixed"} or not isinstance(routes, list):
        raise RuntimeError("当前 Mihomo TUN 设置无效")
    try:
        for route in routes:
            if not isinstance(route, str):
                raise ValueError()
            ipaddress.ip_network(route, strict=False)
    except ValueError as exc:
        raise RuntimeError("当前 Mihomo 直连网段无效") from exc
    auto = config.get("geo-auto-update")
    if auto is not None and not isinstance(auto, bool):
        raise RuntimeError("当前 GEO 自动更新设置无效")
    interval = config.get("geo-update-interval")
    if interval is not None and (type(interval) is not int or not 1 <= interval <= 8760):
        raise RuntimeError("当前 GEO 更新间隔无效")
    return {
        "debian_tun_stack": stack,
        "debian_route_exclude": routes,
        "debian_geo_auto_update": "source" if auto is None else ("1" if auto else "0"),
        "debian_geo_update_interval": "source" if interval is None else str(interval),
    }


def initialize(state: Path, config: dict) -> bool:
    def uci(*args: str, missing_ok: bool = False) -> str:
        result = subprocess.run(
            ["/bin/bash", str(SANDBOX), str(state), "uci", "-q", *args],
            capture_output=True, text=True, timeout=30, check=False,
        )
        if result.returncode and not (missing_ok and result.returncode == 1 and not result.stdout):
            raise RuntimeError("初始化 OpenClash 插件设置失败")
        return result.stdout.strip()

    version = uci("get", "openclash.config.debian_settings_version", missing_ok=True)
    if version == "1":
        return False
    if version:
        raise RuntimeError("不支持的 Debian 插件设置版本")
    values = initial_values(config)
    for key in values:
        if uci("get", f"openclash.config.{key}", missing_ok=True):
            raise RuntimeError(f"插件设置初始化冲突：{key}")
    for key, value in values.items():
        if isinstance(value, list):
            for item in value:
                uci("add_list", f"openclash.config.{key}={item}")
        else:
            uci("set", f"openclash.config.{key}={value}")
    uci("set", "openclash.config.debian_settings_version=1")
    uci("commit", "openclash")
    return True


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--active-config", type=Path, required=True)
    args = parser.parse_args()
    config = yaml.safe_load(args.active_config.read_text())
    initialize(args.state, config)


if __name__ == "__main__":
    main()
