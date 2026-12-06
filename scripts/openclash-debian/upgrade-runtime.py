#!/usr/bin/env python3
"""Install Debian port updates into an existing pinned OpenClash runtime."""

import argparse
import os
import tempfile
from pathlib import Path

from patch_streaming import patch_streaming
from patch_theme import themed_header

ROOT = Path(__file__).resolve().parent
OLD_SETTINGS = '\tentry({"admin", "services", "openclash", "settings"},cbi("openclash/settings"),_("Plugin Settings"), 30).leaf = true\n'
NEW_SETTINGS = OLD_SETTINGS.replace('cbi("openclash/settings")', 'form("openclash/debian-settings")')
MENU_ANCHOR = '\tentry({"admin", "services", "openclash", "config-overwrite"}'
OLD_GSO = "(Value['experimental'] ||= {})['quic-go-disable-gso'] = true if quic_gso"
NEW_GSO = "(Value['experimental'] ||= {})['quic-go-disable-gso'] = quic_gso"
OLD_SWITCH_CALL = '''\tif SYS.call("/etc/init.d/openclash restart >/dev/null 2>&1") ~= 0 then
\t\tif previous_path then uci:set("openclash", "config", "config_path", previous_path)
\t\telse uci:delete("openclash", "config", "config_path") end
\t\tif previous_enable then uci:set("openclash", "config", "enable", previous_enable)
\t\telse uci:delete("openclash", "config", "enable") end
\t\tuci:commit("openclash")
\t\tHTTP.prepare_content("application/json")
\t\tHTTP.write_json({status = "error", message = "配置应用失败，请查看日志"})
\t\treturn
\tend'''
BROKEN_SWITCH_CALL = '''\tlocal output = SYS.exec("/etc/init.d/openclash restart 2>&1; printf '\\n__STACKPILOT_EXIT_%s' "$?"")
\tlocal message, code = output:match("^(.*)
__STACKPILOT_EXIT_(%d+)%s*$")'''
NEW_SWITCH_CALL = '''\tlocal output = SYS.exec("/etc/init.d/openclash restart 2>&1; printf '\\\\n__STACKPILOT_EXIT_%s' \\"$?\\"")
\tlocal message, code = output:match("^(.*)\\n__STACKPILOT_EXIT_(%d+)%s*$")
\tif code ~= "0" then
\t\tif previous_path then uci:set("openclash", "config", "config_path", previous_path)
\t\telse uci:delete("openclash", "config", "config_path") end
\t\tif previous_enable then uci:set("openclash", "config", "enable", previous_enable)
\t\telse uci:delete("openclash", "config", "enable") end
\t\tuci:commit("openclash")
\t\tlocal detail = message and message:gsub("^%s+", ""):gsub("%s+$", "") or ""
\t\tHTTP.prepare_content("application/json")
\t\tHTTP.write_json({status = "error", message = detail ~= "" and detail or "配置应用失败，请查看日志"})
\t\treturn
\tend'''


def atomic_install(path: Path, data: bytes, mode: int) -> None:
    old = path.stat() if path.exists() else None
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".stackpilot-update-", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            os.fchmod(stream.fileno(), mode)
            if old:
                os.fchown(stream.fileno(), old.st_uid, old.st_gid)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        except Exception:
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def plan(prefix: Path, state: Path) -> list[tuple[Path, bytes, int]]:
    controller = prefix / "lib/lua/5.1/luci/controller/openclash.lua"
    text = controller.read_text()
    if NEW_SETTINGS not in text:
        if text.count(OLD_SETTINGS) == 1:
            text = text.replace(OLD_SETTINGS, NEW_SETTINGS)
        elif 'entry({"admin", "services", "openclash", "settings"}' not in text and text.count(MENU_ANCHOR) == 1:
            text = text.replace(MENU_ANCHOR, NEW_SETTINGS + MENU_ANCHOR)
        else:
            raise RuntimeError("无法识别 OpenClash 插件设置菜单")
    if text.count(NEW_SETTINGS) != 1:
        raise RuntimeError("OpenClash 插件设置菜单重复")
    if OLD_SWITCH_CALL in text:
        text = text.replace(OLD_SWITCH_CALL, NEW_SWITCH_CALL, 1)
    elif BROKEN_SWITCH_CALL in text:
        fixed_head = '\tlocal output = SYS.exec("/etc/init.d/openclash restart 2>&1; printf \'\\\\n__STACKPILOT_EXIT_%s\' \\"$?\\"")\n\tlocal message, code = output:match("^(.*)\\n__STACKPILOT_EXIT_(%d+)%s*$")'
        text = text.replace(BROKEN_SWITCH_CALL, fixed_head, 1)

    generator = prefix / "share/openclash/yml_change.sh"
    generator_text = generator.read_text()
    if generator_text.count(OLD_GSO) == 1:
        generator_text = generator_text.replace(OLD_GSO, NEW_GSO)
    elif generator_text.count(NEW_GSO) != 1:
        raise RuntimeError("无法识别 QUIC GSO 设置")

    streaming = prefix / "share/openclash/openclash_streaming_unlock.lua"
    streaming_text = streaming.read_text()
    if 'local UCI = require "uci".cursor()' not in streaming_text:
        with tempfile.TemporaryDirectory(prefix="openclash-stream-patch-") as directory:
            target = Path(directory) / "stream.lua"
            target.write_text(streaming_text)
            patch_streaming(target)
            streaming_text = target.read_text()
    elif "shell_quote(JSON.stringify({name = node}))" not in streaming_text:
        raise RuntimeError("无法识别已适配的流媒体检测脚本")

    files = [
        (controller, text.encode(), 0o644),
        (generator, generator_text.encode(), 0o755),
        (streaming, streaming_text.encode(), 0o755),
    ]
    theme_header = prefix / "share/ucode/luci/template/themes/bootstrap/header.ut"
    for source, destination, mode in (
        ("theme.css", prefix / "www/luci-static/bootstrap/stackpilot-openclash.css", 0o644),
        ("theme.js", prefix / "www/luci-static/bootstrap/stackpilot-openclash.js", 0o644),
        ("debian-settings.lua", prefix / "lib/lua/5.1/luci/model/cbi/openclash/debian-settings.lua", 0o644),
        ("debian-settings-section.htm", prefix / "lib/lua/5.1/luci/view/openclash/debian-settings-section.htm", 0o644),
        ("generate.sh", prefix / "share/openclash/debian-generate.sh", 0o755),
        ("candidate.py", prefix / "bin/candidate.py", 0o755),
        ("control.py", prefix / "bin/debian-control", 0o755),
        ("schedule.py", prefix / "bin/debian-schedule", 0o755),
        ("stream_services.py", prefix / "bin/stream_services.py", 0o644),
        ("initialize-settings.py", prefix / "bin/debian-initialize-settings", 0o755),
        ("init-bridge.py", prefix / "bin/debian-init-bridge", 0o755),
        ("init-bridge.py", state / "etc/init.d/openclash", 0o755),
    ):
        if not destination.parent.is_dir():
            raise RuntimeError(f"运行环境目录不存在：{destination.parent}")
        files.append((destination, (ROOT / source).read_bytes(), mode))
    files.append((theme_header, themed_header(theme_header.read_text()).encode(), 0o644))
    return files


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--prefix", type=Path, default=Path("/opt/stackpilot-openclash/runtime"))
    parser.add_argument("--state", type=Path, default=Path("/var/lib/stackpilot-openclash"))
    args = parser.parse_args()
    updates = plan(args.prefix, args.state)
    for path, data, mode in updates:
        atomic_install(path, data, mode)
    print("OpenClash runtime updated")


if __name__ == "__main__":
    main()
