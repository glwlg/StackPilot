import importlib.util
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import jwt
import pytest
from fastapi import FastAPI
from fastapi import HTTPException
from fastapi.testclient import TestClient
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app import openclash_gateway as gateway
from app.api import openclash
from app.api.openclash import EMBED_AUDIENCE, gateway_origin_for_parent
from app.core.config import settings
from app.core.deps import get_current_user
from app.core.security import JWT_ALGORITHM


def load_candidate():
    path = Path(__file__).resolve().parents[1] / "scripts/openclash-debian/candidate.py"
    spec = importlib.util.spec_from_file_location("openclash_candidate", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_script(name):
    path = Path(__file__).resolve().parents[1] / f"scripts/openclash-debian/{name}.py"
    if str(path.parent) not in sys.path:
        sys.path.insert(0, str(path.parent))
    spec = importlib.util.spec_from_file_location(f"openclash_{name.replace('-', '_')}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_theme_is_installed_once_for_new_and_existing_runtimes(tmp_path):
    theme = load_script("patch_theme")
    header = tmp_path / "share/ucode/luci/template/themes/bootstrap/header.ut"
    assets = tmp_path / "www/luci-static/bootstrap"
    header.parent.mkdir(parents=True)
    assets.mkdir(parents=True)
    header.write_text("<html>\n\t</head>\n<body></body></html>\n")

    theme.install_theme(tmp_path)
    first = header.read_text()
    theme.install_theme(tmp_path)
    assert header.read_text() == first
    assert first.count("stackpilot-openclash.css") == 1
    assert first.count("stackpilot-openclash.js") == 1
    assert (assets / "stackpilot-openclash.css").is_file()
    assert (assets / "stackpilot-openclash.js").is_file()
    with pytest.raises(RuntimeError, match="页面模板"):
        theme.themed_header("<html></html>")


def test_overwrite_scripts_show_the_current_fixed_files_only_to_root(monkeypatch, tmp_path):
    control = load_script("control")
    monkeypatch.setattr(control, "STATE", tmp_path)
    custom = tmp_path / "etc/openclash/custom/openclash_custom_overwrite.sh"
    custom.parent.mkdir(parents=True)
    custom.write_text("echo company\n", encoding="utf-8")
    (tmp_path / "debian-overlay.py").write_text("print('local')\n", encoding="utf-8")

    assert control.execute("overwrite-scripts", peer_uid=1000) == {
        "ok": False, "message": "无权读取覆写脚本"
    }
    result = control.execute("overwrite-scripts", peer_uid=0)
    assert result["ok"]
    assert [(item["id"], item["content"]) for item in result["scripts"]] == [
        ("openclash", "echo company\n"), ("debian", "print('local')\n")
    ]
    custom.unlink()
    assert control.execute("overwrite-scripts", peer_uid=0)["scripts"][0]["content"] is None


def test_overwrite_scripts_reject_links_and_oversized_files(monkeypatch, tmp_path):
    control = load_script("control")
    monkeypatch.setattr(control, "STATE", tmp_path)
    custom = tmp_path / "etc/openclash/custom/openclash_custom_overwrite.sh"
    custom.parent.mkdir(parents=True)
    overlay = tmp_path / "debian-overlay.py"
    overlay.write_text("local\n")
    custom.symlink_to(overlay)
    assert not control.execute("overwrite-scripts", peer_uid=0)["ok"]
    custom.unlink()
    custom.write_bytes(b"x" * 65537)
    assert not control.execute("overwrite-scripts", peer_uid=0)["ok"]
    custom.unlink()
    custom.parent.rmdir()
    custom.parent.symlink_to(tmp_path, target_is_directory=True)
    assert not control.execute("overwrite-scripts", peer_uid=0)["ok"]


def test_overwrite_scripts_api_requires_admin_and_disables_caching(monkeypatch):
    app = FastAPI()
    app.include_router(openclash.router, prefix="/api")
    requests = []

    async def read_scripts(action):
        requests.append(action)
        return {"ok": True, "scripts": [{"id": "debian", "path": "/local", "content": "script"}]}

    monkeypatch.setattr(openclash, "control_request", read_scripts)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(role="viewer")
    client = TestClient(app)
    assert client.get("/api/openclash/overwrite-scripts").status_code == 403
    assert requests == []

    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(role="admin")
    response = client.get("/api/openclash/overwrite-scripts")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["scripts"][0]["content"] == "script"
    assert requests == ["overwrite-scripts"]


def test_debian_settings_preserve_host_overlay_and_update_requested_fields():
    candidate = load_candidate()
    config = {
        "tun": {"enable": True, "stack": "mixed", "auto-route": True, "device": "mihomo-tun"},
        "dns": {"listen": "0.0.0.0:53"},
        "geo-auto-update": True,
        "geo-update-interval": 24,
    }
    settings = {
        "tun_stack": "gvisor",
        "route_exclude": ["192.168.0.0/16", "fd00::/8"],
        "geo_auto_update": "0",
        "geo_update_interval": "72",
    }
    candidate.apply_debian_settings(config, settings)
    assert config["tun"] == {
        "enable": True, "stack": "gvisor", "auto-route": True, "device": "mihomo-tun",
        "route-exclude-address": ["192.168.0.0/16", "fd00::/8"],
    }
    assert config["dns"]["listen"] == "0.0.0.0:53"
    assert config["geo-auto-update"] is False and config["geo-update-interval"] == 72
    settings.update(geo_auto_update="source", geo_update_interval="source")
    candidate.apply_debian_settings(config, settings)
    assert config["geo-auto-update"] is False and config["geo-update-interval"] == 72
    for key, value in (
        ("tun_stack", "mips"), ("route_exclude", ["192.168.0.0/99"]),
        ("geo_auto_update", "yes"), ("geo_update_interval", "0"),
    ):
        with pytest.raises(RuntimeError):
            candidate.apply_debian_settings(config, {**settings, key: value})


def test_initial_settings_reflect_the_existing_mihomo_configuration():
    initialize = load_script("initialize-settings")
    values = initialize.initial_values({
        "tun": {"stack": "mixed", "route-exclude-address": ["10.0.0.0/8"]},
        "geo-auto-update": True, "geo-update-interval": 24,
    })
    assert values == {
        "debian_tun_stack": "mixed",
        "debian_route_exclude": ["10.0.0.0/8"],
        "debian_geo_auto_update": "1",
        "debian_geo_update_interval": "24",
    }
    values = initialize.initial_values({"tun": {"stack": "system"}})
    assert values["debian_geo_auto_update"] == "source"
    assert values["debian_geo_update_interval"] == "source"
    with pytest.raises(RuntimeError, match="直连网段"):
        initialize.initial_values({"tun": {"stack": "mixed", "route-exclude-address": ["invalid"]}})


def test_initialization_checks_all_conflicts_before_writing(monkeypatch, tmp_path):
    initialize = load_script("initialize-settings")
    commands = []

    def run(args, **kwargs):
        commands.append(args)
        key = args[-1]
        if key == "openclash.config.debian_geo_auto_update":
            return subprocess.CompletedProcess(args, 0, "1\n", "")
        return subprocess.CompletedProcess(args, 1, "", "")

    monkeypatch.setattr(initialize.subprocess, "run", run)
    with pytest.raises(RuntimeError, match="初始化冲突"):
        initialize.initialize(tmp_path, {"tun": {"stack": "mixed"}})
    assert all(args[-2] == "get" for args in commands)


def test_provider_paths_are_confined_to_the_new_revision():
    candidate = load_candidate()
    config = {"rule-providers": {"rules": {"path": "./rule_provider/rules.yaml"}}}
    candidate.relocate_providers(config, "rev123")
    assert config["rule-providers"]["rules"]["path"] == "./stackpilot-revisions/rev123/rule_provider/rules.yaml"

    for path in ("/etc/shadow", "../rule_provider/rules.yaml", "./rule_provider/../other"):
        with pytest.raises(RuntimeError, match="Unsupported provider path"):
            candidate.relocate_providers({"rule-providers": {"rules": {"path": path}}}, "rev123")


def test_subscription_listener_requires_an_existing_group_and_uses_local_auth():
    candidate = load_candidate()
    config = {"proxy-groups": [{"name": "Preferred", "type": "select", "proxies": ["DIRECT"]}]}
    route = {"proxy": "Preferred", "username": "client_123", "password": "secret_123"}
    candidate.add_subscription_listener(config, route)
    listener = config["listeners"][0]
    assert listener["listen"] == "127.0.0.1" and listener["port"] == 32183
    assert listener["proxy"] == "Preferred"
    assert listener["users"] == [{"username": "client_123", "password": "secret_123"}]
    with pytest.raises(RuntimeError, match="出口不存在"):
        candidate.add_subscription_listener({"proxy-groups": []}, route)
    with pytest.raises(RuntimeError, match="端口"):
        candidate.add_subscription_listener(config, route)

    # Fallback to first select proxy-group when switching to a different profile
    alt_config = {
        "proxy-groups": [
            {"name": "Auto", "type": "url-test", "proxies": ["NodeA"]},
            {"name": "🚧Proxy", "type": "select", "proxies": ["NodeA", "DIRECT"]},
        ]
    }
    candidate.add_subscription_listener(alt_config, route)
    assert alt_config["listeners"][0]["proxy"] == "🚧Proxy"


def test_geodata_and_provider_symlinks_are_rejected(tmp_path):
    candidate = load_candidate()
    source = tmp_path / "source"
    home = tmp_path / "home"
    source.mkdir()
    home.mkdir()
    (source / "GeoSite.dat").write_bytes(b"data")
    (home / "GeoSite.dat").symlink_to(source / "GeoSite.dat")
    with pytest.raises(RuntimeError, match="regular file"):
        candidate.verify_geo_data(home)

    providers = source / "rule_provider"
    providers.mkdir()
    (providers / "linked.yaml").symlink_to(home / "GeoSite.dat")
    with pytest.raises(RuntimeError, match="symbolic link"):
        candidate.copy_resources(source, tmp_path / "revision")


def test_subscription_schedule_respects_day_and_hour():
    schedule = load_script("schedule")
    monday = datetime(2026, 10, 26, 9, 30)
    assert schedule.scheduled_key(monday, "1", 9) == "2026-10-26/1/9"
    assert schedule.scheduled_key(monday, "2", 9) is None
    assert schedule.scheduled_key(monday, "*", 10) is None
    with pytest.raises(ValueError):
        schedule.scheduled_key(monday, "*", 24)


def test_scheduled_restart_runs_once_at_the_requested_time_even_without_subscription(monkeypatch, tmp_path):
    schedule = load_script("schedule")
    marker = tmp_path / "restart.json"
    monkeypatch.setattr(schedule, "RESTART_MARKER", marker)
    values = {
        "auto_restart": "1", "auto_restart_week_time": "1",
        "auto_restart_day_time": "9", "auto_update": "0",
    }
    monkeypatch.setattr(schedule, "setting", lambda key, default: values.get(key, default))
    calls = []
    monkeypatch.setattr(
        schedule.subprocess, "run",
        lambda args, **kwargs: calls.append(args) or subprocess.CompletedProcess(args, 0, "ok", ""),
    )
    schedule.run_restart(datetime(2026, 10, 26, 8, 0))
    schedule.run_restart(datetime(2026, 10, 26, 9, 1))
    assert calls == []
    schedule.run_restart(datetime(2026, 10, 26, 9, 0))
    schedule.run_restart(datetime(2026, 10, 26, 9, 0))
    schedule.run_subscription(datetime(2026, 10, 26, 9, 0))
    assert len(calls) == 1 and calls[0][-1] == "restart-service"
    assert marker.exists()


def test_failed_scheduled_restart_is_reported_and_not_recorded(monkeypatch, tmp_path):
    schedule = load_script("schedule")
    marker = tmp_path / "restart.json"
    monkeypatch.setattr(schedule, "RESTART_MARKER", marker)
    values = {"auto_restart": "1", "auto_restart_week_time": "*", "auto_restart_day_time": "9"}
    monkeypatch.setattr(schedule, "setting", lambda key, default: values.get(key, default))
    monkeypatch.setattr(
        schedule.subprocess, "run",
        lambda args, **kwargs: subprocess.CompletedProcess(args, 1, "service unavailable", ""),
    )
    with pytest.raises(RuntimeError, match="定时重启失败"):
        schedule.run_restart(datetime(2026, 10, 26, 9, 0))
    assert not marker.exists()


def test_streaming_schedule_runs_only_enabled_services_and_respects_interval(monkeypatch, tmp_path):
    schedule = load_script("schedule")
    marker = tmp_path / "stream.json"
    monkeypatch.setattr(schedule, "STREAM_MARKER", marker)
    values = {
        "stream_auto_select": "1", "stream_auto_select_interval": "30",
        "stream_auto_select_netflix": "1", "stream_auto_select_ytb": "1",
    }
    monkeypatch.setattr(schedule, "setting", lambda key, default: values.get(key, default))
    calls = []

    def run(args, **kwargs):
        if args[0] != "systemctl":
            calls.append(args[-1])
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(schedule.subprocess, "run", run)
    schedule.run_streaming(datetime(2026, 10, 26, 9, 0))
    schedule.run_streaming(datetime(2026, 10, 26, 9, 29))
    assert calls == ["Netflix", "YouTube Premium"]
    schedule.run_streaming(datetime(2026, 10, 26, 9, 30))
    assert calls == ["Netflix", "YouTube Premium", "Netflix", "YouTube Premium"]
    assert marker.exists()


def test_streaming_schedule_reports_failures_without_recording_success(monkeypatch, tmp_path):
    schedule = load_script("schedule")
    marker = tmp_path / "stream.json"
    monkeypatch.setattr(schedule, "STREAM_MARKER", marker)
    values = {"stream_auto_select": "1", "stream_auto_select_netflix": "1"}
    monkeypatch.setattr(schedule, "setting", lambda key, default: values.get(key, default))
    monkeypatch.setattr(
        schedule.subprocess, "run",
        lambda args, **kwargs: subprocess.CompletedProcess(
            args, 0 if args[0] == "systemctl" else 1, "detector failed", ""
        ),
    )
    with pytest.raises(RuntimeError, match="Netflix 解锁检测失败"):
        schedule.run_streaming(datetime(2026, 10, 26, 9, 0))
    assert not marker.exists()


def test_one_streaming_failure_does_not_block_other_services(monkeypatch, tmp_path):
    schedule = load_script("schedule")
    marker = tmp_path / "stream.json"
    monkeypatch.setattr(schedule, "STREAM_MARKER", marker)
    values = {
        "stream_auto_select": "1", "stream_auto_select_netflix": "1",
        "stream_auto_select_ytb": "1",
    }
    monkeypatch.setattr(schedule, "setting", lambda key, default: values.get(key, default))
    calls = []

    def run(args, **kwargs):
        if args[0] == "systemctl":
            return subprocess.CompletedProcess(args, 0)
        calls.append(args[-1])
        return subprocess.CompletedProcess(args, 1 if args[-1] == "Netflix" else 0, "", "")

    monkeypatch.setattr(schedule.subprocess, "run", run)
    with pytest.raises(RuntimeError, match="Netflix"):
        schedule.run_streaming(datetime(2026, 10, 26, 9, 0))
    assert calls == ["Netflix", "YouTube Premium"]
    assert '"ytb"' in marker.read_text() and '"netflix"' not in marker.read_text()


def test_streaming_bridge_accepts_only_known_services_and_runs_unprivileged(monkeypatch):
    control = load_script("control")
    assert not control.execute("stream", "unrecognized service")["ok"]
    monkeypatch.setattr(control, "active", lambda: True)
    calls = []
    monkeypatch.setattr(
        control.subprocess, "run",
        lambda args, **kwargs: calls.append(args) or subprocess.CompletedProcess(args, 0),
    )
    assert control.execute("stream", "Netflix")["ok"]
    assert calls[0][:4] == ["runuser", "-u", "stackpilot-oc", "--"]
    assert calls[0][-1] == "Netflix"


def test_quic_gso_can_be_disabled_and_reenabled(tmp_path):
    patch = load_script("patch_generation")
    script = tmp_path / "yml_change.sh"
    script.write_text(
        "      # Built-in hosts for common OpenWrt router hostnames, resolve to router LAN IP\n"
        "removed\n"
        "      # DNS Loop Check\n"
        "(Value['experimental'] ||= {})['quic-go-disable-gso'] = true if quic_gso\n"
    )
    patch.patch_generation(script)
    assert "(Value['experimental'] ||= {})['quic-go-disable-gso'] = quic_gso" in script.read_text()


def test_gso_and_controller_changes_restart_mihomo():
    control = load_script("control")
    old = {"external-controller": "127.0.0.1:9090", "secret": "testing"}
    assert not control.requires_restart(old, {**old, "mode": "direct"})
    assert not control.requires_restart(old, {**old, "experimental": {"quic-go-disable-gso": False}})
    assert control.requires_restart(old, {**old, "experimental": {"quic-go-disable-gso": True}})
    assert control.requires_restart({**old, "experimental": {"quic-go-disable-gso": True}}, old)
    assert control.requires_restart(old, {**old, "secret": "changed"})
    assert control.requires_restart(old, {**old, "external-controller": "127.0.0.1:9091"})


@pytest.mark.parametrize("bridge_exit", [0, 1])
def test_subscription_restart_waits_for_bridge_and_propagates_failure(tmp_path, bridge_exit):
    script_dir = Path(__file__).resolve().parents[1] / "scripts/openclash-debian"
    spec = importlib.util.spec_from_file_location("openclash_subscription_patch", script_dir / "patch_subscription.py")
    patch = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(patch)
    job_script = tmp_path / "jobs.sh"
    job_script.write_text('''dec_job_counter_and_restart() {
   local restart_flag="$1"
   exec 999>"$JOB_LOCK"
   flock -x 999
   local cnt=0
   local restart=0
   [ -f "$JOB_COUNTER_FILE" ] && cnt=$(cat "$JOB_COUNTER_FILE" | awk '{print $1}') && restart=$(cat "$JOB_COUNTER_FILE" | awk '{print $2}')
   cnt=$((cnt-1))
   [ $cnt -lt 0 ] && cnt=0
   if [ "$restart_flag" -eq 1 ]; then
      restart=1
   fi
   echo "$cnt $restart" > "$JOB_COUNTER_FILE"
   if [ $cnt -eq 0 ] && [ "$restart" -eq 1 ] && [ "$(unify_ps_prevent)" -eq 0 ]; then
      /etc/init.d/openclash restart >/dev/null 2>&1 &
      rm -rf "$JOB_COUNTER_FILE" >/dev/null 2>&1
   fi

   flock -u 999
}
''')
    patch.patch_jobs(job_script)
    bridge = tmp_path / "bridge"
    bridge.write_text(f'#!/bin/sh\nsleep 0.2\necho finished > "{tmp_path / "completed"}"\nexit {bridge_exit}\n')
    bridge.chmod(0o755)
    job_script.write_text(job_script.read_text().replace("/etc/init.d/openclash", str(bridge)))
    counter = tmp_path / "counter"
    counter.write_text("1 0\n")
    result = subprocess.run(
        ["/bin/bash", "-c", f'. "$1"; JOB_LOCK="$2"; JOB_COUNTER_FILE="$3"; dec_job_counter_and_restart 1',
         "test", str(job_script), str(tmp_path / "lock"), str(counter)],
        timeout=5,
        check=False,
    )
    assert result.returncode == bridge_exit
    assert (tmp_path / "completed").read_text().strip() == "finished"
    assert not counter.exists()


def test_selection_migration_keeps_existing_choices_and_rejects_missing_nodes(monkeypatch):
    script_dir = Path(__file__).resolve().parents[1] / "scripts/openclash-debian"
    monkeypatch.syspath_prepend(str(script_dir))
    spec = importlib.util.spec_from_file_location("openclash_control", script_dir / "control.py")
    control = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(control)
    monkeypatch.setattr(
        control, "controller_request",
        lambda *_args: (200, b'{"proxies":{"Primary":{"now":"US02-hysteria2"}}}'),
    )
    new = {"proxy-groups": [{"name": "Primary", "type": "select", "proxies": ["US02-hy2"]}]}
    before, after = control.selection_plan({}, new)
    assert before == {"Primary": "US02-hysteria2"}
    assert after == {"Primary": "US02-hy2"}
    new["proxy-groups"][0]["proxies"] = ["DIRECT"]
    with pytest.raises(RuntimeError, match="当前选择的节点已不存在"):
        control.selection_plan({}, new)

    # Cross-profile switch with disjoint proxy sets skips missing selections instead of aborting
    old_profile = {"proxies": [{"name": "US02-hysteria2"}]}
    new_profile = {
        "proxies": [{"name": "HK-New-01"}],
        "proxy-groups": [{"name": "Primary", "type": "select", "proxies": ["HK-New-01", "DIRECT"]}],
    }
    before, after = control.selection_plan(old_profile, new_profile)
    assert before == {"Primary": "US02-hysteria2"}
    assert after == {}


def test_prune_revisions_protects_active_and_keeps_latest(tmp_path):
    control = load_script("control")
    revisions = tmp_path / "stackpilot-revisions"
    revisions.mkdir()
    names = ["aaaa1111", "bbbb2222", "cccc3333", "dddd4444", "eeee5555"]
    for idx, name in enumerate(names):
        d = revisions / name
        d.mkdir()
        (d / "config.yaml").write_text("ok")
        ts = 1700000000 + idx * 100
        import os
        os.utime(d, (ts, ts))
    active_config = tmp_path / "config.yaml"
    # Even if the active revision is the oldest one, it must never be deleted
    active_config.write_text("path: ./stackpilot-revisions/aaaa1111/rule_provider/a.mrs\n")
    removed = control.prune_revisions(tmp_path, active_config, keep=3)
    assert removed == 2
    remaining = sorted(p.name for p in revisions.iterdir())
    assert remaining == ["aaaa1111", "dddd4444", "eeee5555"]


def test_switch_config_lua_patch_escapes_quotes_and_newlines():
    upgrade = load_script("upgrade-runtime")
    lines = upgrade.NEW_SWITCH_CALL.splitlines()
    assert lines[0] == '\tlocal output = SYS.exec("/etc/init.d/openclash restart 2>&1; printf \'\\\\n__STACKPILOT_EXIT_%s\' \\"$?\\"")'
    assert lines[1] == '\tlocal message, code = output:match("^(.*)\\n__STACKPILOT_EXIT_(%d+)%s*$")'


def test_embed_gateway_uses_configured_https_origin_and_keeps_http_separate(monkeypatch):
    monkeypatch.setattr(settings, "openclash_https_gateway_origin", "https://openclash.example.test")
    assert gateway_origin_for_parent("https://sp.example.test") == "https://openclash.example.test"
    assert gateway_origin_for_parent("http://192.0.2.10:32180") == "http://192.0.2.10:32181"
    assert gateway_origin_for_parent("http://[::1]:32180") == "http://[::1]:32181"
    for invalid in ("http://openclash.example.test", "https://sp.example.test", "https://openclash.example.test/path"):
        monkeypatch.setattr(settings, "openclash_https_gateway_origin", invalid)
        with pytest.raises(HTTPException) as exc:
            gateway_origin_for_parent("https://sp.example.test")
        assert exc.value.status_code == 503
    monkeypatch.setattr(settings, "openclash_https_gateway_origin", None)
    with pytest.raises(HTTPException):
        gateway_origin_for_parent("https://sp.example.test")


@pytest.mark.asyncio
async def test_gateway_requires_one_time_admin_ticket_and_same_origin_requests(monkeypatch, tmp_path):
    class Upstream:
        def __init__(self, **kwargs):
            self.cookies = {}

        async def post(self, *args, **kwargs):
            self.cookies["sysauth_http"] = "private-upstream-session"
            return httpx.Response(302)

        async def request(self, method, url, **kwargs):
            return httpx.Response(200, text="OpenClash")

        async def aclose(self):
            pass

    async def active_admin(_user_id):
        return True

    monkeypatch.setattr(gateway, "_active_admin", active_admin)
    monkeypatch.setattr(gateway, "PASSWORD_FILE", tmp_path / "password")
    gateway.PASSWORD_FILE.write_text("generated-test-password")
    gateway.sessions.clear()
    gateway.used_tickets.clear()

    parent = "http://example.test:32280"
    origin = "http://example.test:32181"
    now = int(time.time())
    ticket = jwt.encode(
        {
            "sub": "1", "aud": EMBED_AUDIENCE, "iat": now, "exp": now + 60,
            "session_exp": now + 300, "parent_origin": parent, "jti": "one-use-ticket",
        },
        settings.secret_key,
        algorithm=JWT_ALGORITHM,
    )
    transport = httpx.ASGITransport(app=gateway.app)
    async with httpx.AsyncClient(transport=transport, base_url=origin) as client:
        page = "/cgi-bin/luci/admin/services/openclash/config-subscribe"
        assert (await client.get(page, headers={"Referer": origin + "/bootstrap"})).status_code == 401
        monkeypatch.setattr(gateway.httpx, "AsyncClient", Upstream)
        body = {"ticket": ticket, "parent_origin": parent}
        assert (await client.post("/session", json=body, headers={"Origin": origin})).status_code == 200
        assert (await client.post("/session", json=body, headers={"Origin": origin})).status_code == 401
        assert (await client.get(page, headers={"Referer": "http://attacker.test/"})).status_code == 403
        response = await client.get(page, headers={"Referer": origin + "/bootstrap"})
        assert response.status_code == 200
        assert response.headers["content-security-policy"] == f"frame-ancestors {parent}"
        unsupported = "/cgi-bin/luci/admin/services/openclash/switch_oc_setting"
        assert (await client.get(unsupported, headers={"Referer": origin + "/bootstrap"})).status_code == 501
        assert (await client.post("/logout", headers={"Origin": "http://attacker.test"})).status_code == 403
        assert (await client.get(page, headers={"Referer": origin + "/bootstrap"})).status_code == 200
        assert (await client.post("/logout", headers={"Origin": parent})).status_code == 200
        response = await client.post("/logout", headers={"Origin": parent})
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == parent
        assert (await client.get(page, headers={"Referer": origin + "/bootstrap"})).status_code == 401


@pytest.mark.asyncio
async def test_https_gateway_trusts_only_configured_reverse_proxy(monkeypatch, tmp_path):
    class Upstream:
        def __init__(self, **kwargs):
            self.cookies = {}

        async def post(self, *args, **kwargs):
            self.cookies["sysauth_http"] = "private-upstream-session"
            return httpx.Response(302)

        async def request(self, *args, **kwargs):
            return httpx.Response(200, text="OpenClash")

        async def aclose(self):
            pass

    async def active_admin(_user_id):
        return True

    monkeypatch.setattr(gateway, "_active_admin", active_admin)
    monkeypatch.setattr(gateway, "PASSWORD_FILE", tmp_path / "password")
    gateway.PASSWORD_FILE.write_text("generated-test-password")
    gateway.sessions.clear()
    gateway.used_tickets.clear()
    now = int(time.time())
    parent = "https://sp.example.test"
    origin = "https://openclash.example.test"
    ticket = jwt.encode(
        {
            "sub": "1", "aud": EMBED_AUDIENCE, "iat": now, "exp": now + 60,
            "session_exp": now + 300, "parent_origin": parent, "jti": "https-ticket",
        },
        settings.secret_key,
        algorithm=JWT_ALGORITHM,
    )
    app = ProxyHeadersMiddleware(gateway.app, trusted_hosts=["192.0.2.10"])
    client_class = httpx.AsyncClient
    transport = httpx.ASGITransport(app=app, client=("192.0.2.10", 54321))
    async with client_class(transport=transport, base_url="http://openclash.example.test") as client:
        monkeypatch.setattr(gateway.httpx, "AsyncClient", Upstream)
        headers = {"Origin": origin, "X-Forwarded-Proto": "https"}
        response = await client.post("/session", json={"ticket": ticket, "parent_origin": parent}, headers=headers)
        assert response.status_code == 200
        assert "Secure" in response.headers["set-cookie"]
        cookie = response.headers["set-cookie"].split(";", 1)[0]
        response = await client.get(
            "/cgi-bin/luci/admin/services/openclash/config-subscribe",
            headers={"Referer": origin + "/bootstrap", "X-Forwarded-Proto": "https", "Cookie": cookie},
        )
        assert response.status_code == 200
        assert response.headers["content-security-policy"] == f"frame-ancestors {parent}"

    transport = httpx.ASGITransport(app=app, client=("192.0.2.20", 54321))
    async with client_class(transport=transport, base_url="http://openclash.example.test") as client:
        response = await client.post("/session", json={"ticket": ticket, "parent_origin": parent}, headers=headers)
        assert response.status_code == 403
