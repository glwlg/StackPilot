#!/usr/bin/env python3
"""Stage pinned upstream files and apply the Debian path and safety adaptations."""

import shutil
import subprocess
import sys
from pathlib import Path

from patch_subscription import patch_jobs, patch_subscription
from patch_generation import patch_generation
from patch_streaming import patch_streaming
from patch_ui import patch_ui
from patch_theme import install_theme

build, prefix = map(Path, sys.argv[1:])
luci = build / "luci"
oc = build / "openclash/luci-app-openclash"


def merge(source: Path, destination: Path) -> None:
    if source.exists():
        shutil.copytree(source, destination, dirs_exist_ok=True, symlinks=True)


for package in (
    luci / "modules/luci-base",
    luci / "modules/luci-compat",
    luci / "modules/luci-lua-runtime",
    luci / "libs/luci-lib-base",
    luci / "themes/luci-theme-bootstrap",
    oc,
):
    merge(package / "luasrc", prefix / "lib/lua/5.1/luci")
    merge(package / "ucode", prefix / "share/ucode/luci")
    merge(package / "htdocs", prefix / "www")
    merge(package / "root/www", prefix / "www")
    # OpenWrt package roots use /usr; map only those files into the prefix.
    merge(package / "root/usr/share", prefix / "share")
    merge(package / "root/etc", prefix / "etc")

merge(build / "openwrt/lib", prefix / "share/openwrt/lib")
merge(luci / "libs/luci-lib-nixio/root/usr/lib/lua/nixio", prefix / "lib/lua/5.1/nixio")
shutil.copy2(luci / "modules/luci-base/src/version.uc", prefix / "share/ucode/luci/version.uc")
shutil.copy2(luci / "modules/luci-lua-runtime/src/version.lua", prefix / "lib/lua/5.1/luci/version.lua")
shutil.copy2(prefix / "share/ucode/luci/luciplugins.uc", prefix / "share/ucode/luciplugins.uc")

replacements = {
    "/usr/lib/lua/luci": str(prefix / "lib/lua/5.1/luci"),
    "/usr/share/ucode": str(prefix / "share/ucode"),
    "/usr/share/luci": str(prefix / "share/luci"),
    "/usr/share/openclash": str(prefix / "share/openclash"),
    "/www/luci-static": str(prefix / "www/luci-static"),
    "/lib/functions.sh": str(prefix / "share/openwrt/lib/functions.sh"),
    "/lib/config/uci.sh": str(prefix / "share/openwrt/lib/config/uci.sh"),
    "/lib/functions/procd.sh": str(prefix / "share/openwrt/lib/functions/procd.sh"),
    "/lib/functions/network.sh": str(prefix / "share/openwrt/lib/functions/network.sh"),
    "/sbin/uci": str(prefix / "bin/uci"),
}
for base in (
    prefix / "lib/lua/5.1/luci",
    prefix / "share/ucode",
    prefix / "share/openclash",
    prefix / "share/openwrt",
    prefix / "share/luci",
    prefix / "share/rpcd",
    prefix / "www",
    prefix / "etc",
):
    if not base.exists():
        continue
    for path in base.rglob("*"):
        if not path.is_file() or path.is_symlink() or path.suffix not in {
            ".lua", ".uc", ".ut", ".htm", ".html", ".sh", ".rb", ".js", ".json", ""
        }:
            continue
        try:
            content = path.read_text()
        except (UnicodeDecodeError, OSError):
            continue
        updated = content
        for old, new in replacements.items():
            updated = updated.replace(old, new)
        updated = updated.replace("@OPENCLASH_VERSION@", "0.48.002")
        if path.suffix == ".lua" and updated.startswith("#!/usr/bin/lua\n"):
            updated = updated.replace("#!/usr/bin/lua\n", "#!/usr/bin/lua5.1\n", 1)
        if updated != content:
            path.write_text(updated)

# OpenWrt's package Makefile marks the shipped script directory executable.
for path in (prefix / "share/openclash").rglob("*"):
    if path.is_file() and not path.is_symlink() and path.suffix in {".sh", ".lua"}:
        path.chmod(path.stat().st_mode | 0o111)
(prefix / "bin/lua").symlink_to("/usr/bin/lua5.1")

# Keep generation helpers, never the OpenWrt service implementation, as an executable service.
init = prefix / "etc/init.d/openclash"
shutil.copy2(init, prefix / "share/openclash/init-functions.sh")
init.unlink()
generator = Path(__file__).with_name("generate.sh")
shutil.copy2(generator, prefix / "share/openclash/debian-generate.sh")
generator_path = prefix / "share/openclash/debian-generate.sh"
generator_path.chmod(0o755)
shutil.copy2(Path(__file__).with_name("run-luci.sh"), prefix / "share/openclash/debian-luci.sh")
(prefix / "share/openclash/debian-luci.sh").chmod(0o755)
shutil.copy2(Path(__file__).with_name("subscription-env.sh"), prefix / "share/openclash/debian-subscription-env.sh")
shutil.copy2(
    Path(__file__).with_name("debian-settings.lua"),
    prefix / "lib/lua/5.1/luci/model/cbi/openclash/debian-settings.lua",
)
shutil.copy2(
    Path(__file__).with_name("debian-settings-section.htm"),
    prefix / "lib/lua/5.1/luci/view/openclash/debian-settings-section.htm",
)
for source_name, destination_name in (
    ("sandbox.sh", "debian-sandbox"),
    ("init-bridge.py", "debian-init-bridge"),
    ("control.py", "debian-control"),
    ("candidate.py", "candidate.py"),
    ("schedule.py", "debian-schedule"),
    ("initialize-settings.py", "debian-initialize-settings"),
    ("stream_services.py", "stream_services.py"),
):
    destination = prefix / "bin" / destination_name
    shutil.copy2(Path(__file__).with_name(source_name), destination)
    destination.chmod(0o755)

controller = prefix / "lib/lua/5.1/luci/controller/openclash.lua"
text = controller.read_text()
start = text.index("local function kill_process()")
end = text.index("\nfunction action_oc_action()", start)
text = text[:start] + "local function kill_process()\n\t-- Debian service actions are handled by the service bridge.\nend\n" + text[end:]
old_status = 'return SYS.call("pidof clash >/dev/null") == 0'
assert text.count(old_status) == 1
text = text.replace(old_status, 'return SYS.call("/etc/init.d/openclash status >/dev/null 2>&1") == 0')
old_clash_status = 'clash = uci:get("openclash", "config", "enable") == "1",'
assert text.count(old_clash_status) == 1
text = text.replace(old_clash_status, "clash = is_running(),")
start = text.index("local function service_running()")
end = text.index("\nlocal CONFIG_PATH_PREFIX", start)
text = text[:start] + "local function service_running()\n\treturn is_running()\nend\n" + text[end:]
controller.write_text(text)
patch_ui(prefix)
install_theme(prefix)

patch_subscription(prefix / "share/openclash/openclash.sh")
patch_jobs(prefix / "share/openclash/openclash_ps.sh")
patch_generation(prefix / "share/openclash/yml_change.sh")
patch_streaming(prefix / "share/openclash/openclash_streaming_unlock.lua")

# uhttpd loads the dispatcher before forking request handlers. Sharing a
# pre-fork ubus socket between concurrent handlers corrupts replies.
dispatcher = prefix / "share/ucode/luci/dispatcher.uc"
text = dispatcher.read_text()
assert text.count("let ubus = connect();") == 1
assert text.count("dispatch = function(_http, path) {") == 1
text = text.replace("let ubus = connect();", "let ubus;")
text = text.replace(
    "dispatch = function(_http, path) {",
    "dispatch = function(_http, path) {\n\tubus = connect();",
)
dispatcher.write_text(text)

po2lmo = luci / "modules/luci-base/src/po2lmo"
i18n = prefix / "lib/lua/5.1/luci/i18n"
i18n.mkdir(parents=True, exist_ok=True)
for package in (luci / "modules/luci-base", luci / "modules/luci-compat", luci / "themes/luci-theme-bootstrap", oc):
    for po in (package / "po/zh-cn").glob("*.po"):
        subprocess.run([str(po2lmo), str(po), str(i18n / (po.stem + ".lmo"))], check=True)
for po in (luci / "modules/luci-base/po/zh_Hans").glob("*.po"):
    subprocess.run([str(po2lmo), str(po), str(i18n / (po.stem + ".zh-cn.lmo"))], check=True)

luci_config = prefix / "etc/config/luci"
luci_text = luci_config.read_text()
marker = "config internal 'languages'"
assert luci_text.count(marker) == 1
luci_config.write_text(luci_text.replace(marker, marker + "\n\toption zh_cn '简体中文'"))

licenses = prefix / "share/licenses"
licenses.mkdir(parents=True, exist_ok=True)
for name in ("openclash", "luci", "libubox", "uci", "ubus", "libnl-tiny", "ucode", "liblucihttp", "rpcd", "uhttpd"):
    source = build / name
    for candidate in ("LICENSE", "COPYING", "LICENSES"):
        path = source / candidate
        if path.is_file():
            shutil.copy2(path, licenses / f"{name}-{candidate}")
        elif path.is_dir():
            merge(path, licenses / name)

print("Staged upstream LuCI and OpenClash runtime")
