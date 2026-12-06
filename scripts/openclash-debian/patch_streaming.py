"""Adapt upstream streaming detection to the Debian TUN runtime."""

from pathlib import Path


def patch_streaming(path: Path) -> None:
    text = path.read_text()
    marker = 'local FS = require "luci.openclash"\n'
    assert text.count(marker) == 1
    text = text.replace(marker, marker + 'local NXFS = require "nixio.fs"\nlocal UCI = require "uci".cursor()\n')
    old = 'value = FS.uci_get_config("config", key)'
    assert text.count(old) == 1
    text = text.replace(old, 'value = UCI:get("openclash", "@overwrite[0]", key) or UCI:get("openclash", "config", key)')
    assert text.count("FS.readfile(unlock_cache_file)") == 1
    assert text.count("FS.writefile(unlock_cache_file,") == 1
    text = text.replace("FS.readfile(unlock_cache_file)", "NXFS.readfile(unlock_cache_file)")
    text = text.replace("FS.writefile(unlock_cache_file,", "NXFS.writefile(unlock_cache_file,")

    old = '''if (tonumber(get_config("router_self_proxy")) or 1) == 0 then
\tbail(MSG.err_router_self_proxy)
elseif tonumber(self_status) > 1 and not check_only then'''
    new = '''if tonumber(self_status) > 1 and not check_only then'''
    assert text.count(old) == 1
    text = text.replace(old, new)

    old = '''\tSYS.exec(string.format("curl -sL -m 5 --retry 2 -w %%{http_code} -o /dev/null -H 'Authorization: Bearer %s' -H 'Content-Type:application/json' -X PUT -d '{\\"name\\":\\"%s\\"}' http://%s:%s/proxies/%s", passwd, node, ip, port, urlencode(group)))'''
    new = '''\tlocal auth = shell_quote("Authorization: Bearer " .. passwd)
\tlocal payload = shell_quote(JSON.stringify({name = node}))
\tlocal endpoint = shell_quote("http://" .. ip .. ":" .. port .. "/proxies/" .. urlencode(group))
\tSYS.exec("curl -sL -m 5 --retry 2 -w %{http_code} -o /dev/null -H " .. auth .. " -H 'Content-Type:application/json' -X PUT -d " .. payload .. " " .. endpoint)'''
    assert text.count(old) == 1
    text = text.replace(old, new)
    old_header = '-H "Authorization: Bearer %s"'
    assert text.count(old_header) == 7
    text = text.replace(old_header, "-H %s")
    assert text.count(", passwd, ip, port") == 7
    text = text.replace(", passwd, ip, port", ', shell_quote("Authorization: Bearer " .. passwd), ip, port')

    old = '''\telse
\t\tlog_error(message)
\tend
\tos.exit(0)
end'''
    new = '''\telse
\t\tlog_error(message)
\t\tos.exit(1)
\tend
\tos.exit(0)
end'''
    assert text.count(old) == 1
    text = text.replace(old, new)
    old = '''\tlog_error(MSG.err_network)
end

if check_only then'''
    new = '''\tlog_error(MSG.err_network)
\tos.exit(1)
end

if check_only then'''
    assert text.count(old) == 1
    path.write_text(text.replace(old, new))
