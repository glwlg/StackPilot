"""Hide OpenWrt-only controls and report Debian service failures."""

import json
from pathlib import Path


def patch_ui(prefix: Path) -> None:
    controller = prefix / "lib/lua/5.1/luci/controller/openclash.lua"
    text = controller.read_text()
    setting = '\tentry({"admin", "services", "openclash", "settings"},cbi("openclash/settings"),_("Plugin Settings"), 30).leaf = true\n'
    assert text.count(setting) == 1
    text = text.replace(setting, setting.replace('cbi("openclash/settings")', 'form("openclash/debian-settings")'))
    start = text.index("function action_oc_action()")
    end = text.index("\nfunction action_config_file_list()", start)
    block = text[start:end]
    marker = '\tlocal action = HTTP.formvalue("action")\n'
    assert block.count(marker) == 1
    block = block.replace(marker, marker + "\tlocal action_result = 0\n")
    assert block.count("SYS.call(") == 4
    block = block.replace("SYS.call(", "action_result = SYS.call(")
    marker = '\tHTTP.prepare_content("application/json")\n\tHTTP.write_json({status = "success", action = action})'
    assert block.count(marker) == 1
    block = block.replace(marker, '''\tif action_result ~= 0 then
\t\tHTTP.status(500, "Mihomo operation failed")
\t\tHTTP.prepare_content("application/json")
\t\tHTTP.write_json({status = "error", message = "操作失败，请查看日志"})
\t\treturn
\tend
\tHTTP.prepare_content("application/json")
\tHTTP.write_json({status = "success", action = action})''')
    controller.write_text(text[:start] + block + text[end:])

    overwrite = prefix / "lib/lua/5.1/luci/model/cbi/openclash/config-overwrite.lua"
    text = overwrite.read_text()
    start_marker = 'o = s:taboption("settings", Value, "dns_port")\n'
    end_marker = 'o = s:taboption("settings", Value, "proxy_port")\n'
    assert text.count(start_marker) == 1 and text.count(end_marker) == 1
    start, end = text.index(start_marker), text.index(end_marker)
    overwrite.write_text(text[:start] + text[end:])

    menu = prefix / "share/luci/menu.d/luci-base.json"
    data = json.loads(menu.read_text())
    del data["admin/logout"]
    menu.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")

    patch_workflow(prefix)
    patch_dashboard(prefix)


def patch_workflow(prefix: Path) -> None:
    controller = prefix / "lib/lua/5.1/luci/controller/openclash.lua"
    text = controller.read_text()
    start = text.index("function action_update_config()")
    end = text.index("\nfunction action_restore_config()", start)
    block = text[start:end]
    old = '''local update_result = SYS.call(string.format("/opt/stackpilot-openclash/runtime/share/openclash/openclash.sh '%s'%s >/dev/null 2>&1", filename, restart_arg))'''
    new = '''local update_result = SYS.call(string.format("/opt/stackpilot-openclash/runtime/share/openclash/openclash.sh %s%s >/dev/null 2>&1", UTIL.shellquote(filename), restart_arg))'''
    assert block.count(old) == 1
    text = text[:start] + block.replace(old, new) + text[end:]

    start = text.index("function action_switch_config()")
    end = text.index("\nfunction set_subinfo_url()", start)
    block = text[start:end]
    old = '''\tuci:set("openclash", "config", "config_path", config_file)
\tuci:set("openclash", "config", "enable", "1")
\tuci:commit("openclash")

\tSYS.call("/etc/init.d/openclash restart >/dev/null 2>&1 &")'''
    new = '''\tif not config_file:match("^/etc/openclash/config/[^/]+$") then
\t\tHTTP.prepare_content("application/json")
\t\tHTTP.write_json({status = "error", message = "配置文件路径无效"})
\t\treturn
\tend
\tlocal previous_path = uci:get("openclash", "config", "config_path")
\tlocal previous_enable = uci:get("openclash", "config", "enable")
\tuci:set("openclash", "config", "config_path", config_file)
\tuci:set("openclash", "config", "enable", "1")
\tuci:commit("openclash")

\tlocal output = SYS.exec("/etc/init.d/openclash restart 2>&1; printf '\\\\n__STACKPILOT_EXIT_%s' \\"$?\\"")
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
    assert block.count(old) == 1
    text = text[:start] + block.replace(old, new) + text[end:]

    start = text.index("function action_oc_action()")
    end = text.index("\nfunction action_config_file_list()", start)
    block = text[start:end]
    marker = '\tlocal action_result = 0\n'
    assert block.count(marker) == 1
    block = block.replace(marker, marker + '''\tlocal previous_path = uci:get("openclash", "config", "config_path")
\tlocal previous_enable = uci:get("openclash", "config", "enable")
''')
    marker = '''\t\t\tuci:set("openclash", "config", "config_path", config_path)
\t\tend'''
    assert block.count(marker) == 1
    block = block.replace(marker, '''\t\t\tuci:set("openclash", "config", "config_path", config_path)
\t\t\tuci:commit("openclash")
\t\tend''')
    marker = '''\tif action_result ~= 0 then
\t\tHTTP.status(500, "Mihomo operation failed")'''
    assert block.count(marker) == 1
    block = block.replace(marker, '''\tif action_result ~= 0 then
\t\tif previous_path then uci:set("openclash", "config", "config_path", previous_path)
\t\telse uci:delete("openclash", "config", "config_path") end
\t\tif previous_enable then uci:set("openclash", "config", "enable", previous_enable)
\t\telse uci:delete("openclash", "config", "enable") end
\t\tuci:commit("openclash")
\t\tHTTP.status(500, "Mihomo operation failed")''')
    controller.write_text(text[:start] + block + text[end:])


def patch_dashboard(prefix: Path) -> None:
    """Hide controls whose OpenWrt implementation is not available on Debian."""
    path = prefix / "lib/lua/5.1/luci/view/openclash/status.htm"
    text = path.read_text()
    marker = '''                            <div class="sub-card">
                                <div class="stats-card-header">
                                    <div class="stats-title"><%:Running Mode%></div>'''
    assert text.count(marker) == 1
    text = text.replace(marker, marker.replace('class="sub-card"', 'class="sub-card debian-unsupported"'))
    marker = '<div class="card-row stats-grid">\n                            <div class="sub-card">\n                                <div class="card-title"><%:Area Bypass%>'
    assert text.count(marker) == 1
    text = text.replace(marker, marker.replace('class="card-row stats-grid"', 'class="card-row stats-grid debian-unsupported"'))
    for element_id in ("_reload_firewall_btn", "_one_key_update_btn"):
        marker = f'class="dashboard-btn" id="{element_id}"'
        assert text.count(marker) == 1
        text = text.replace(marker, f'class="dashboard-btn debian-unsupported" id="{element_id}"')
    path.write_text(
        '<style>.debian-unsupported, #_reload_firewall_btn.debian-unsupported, '
        '#_one_key_update_btn.debian-unsupported { display: none !important; }</style>\n' + text
    )
