import json
import os
import subprocess
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from app.services import vps_service
from app.services.remote_scripts.sing_box_plus import KING_SHELL, add_king_protocol, snake_site_shell


@pytest.fixture
def upstream_source():
    return r'''#!/usr/bin/env bash
set -euo pipefail
SB_DIR="${SB_DIR:?}"
WEB_ROOT="${WEB_ROOT:?}"
BACKUP_DIR="$SB_DIR/backups"
ENABLE_VLESS_REALITY=${ENABLE_VLESS_REALITY:-true}
ENABLE_VLESS_GRPCR=false
ENABLE_TROJAN_REALITY=false
ENABLE_HYSTERIA2=false
ENABLE_VMESS_WS=false
ENABLE_HY2_OBFS=false
ENABLE_SS2022=false
ENABLE_SS=false
ENABLE_TUIC=false
ENABLE_ANYTLS=false
ENABLE_WARP=false
REALITY_SERVER=other.example.com
REALITY_SERVER_PORT=443
WEB_DOMAIN=subscription.example.com
UUID=11111111-1111-4111-8111-111111111111
REALITY_PRIV=private
REALITY_PUB=public
REALITY_SID=1234
PORT_VLESSR=20123
REGION_TAG=Test
flag_enabled(){ [[ "$1" == "true" ]]; }
load_env(){ :; }
save_env_line(){ :; }
save_env(){
    save_env_line ENABLE_VLESS_REALITY
}
ensure_any_protocol_enabled(){
  for v in ENABLE_VLESS_REALITY ENABLE_VLESS_GRPCR ENABLE_TROJAN_REALITY ENABLE_HYSTERIA2 ENABLE_VMESS_WS ENABLE_HY2_OBFS ENABLE_SS2022 ENABLE_SS ENABLE_TUIC ENABLE_ANYTLS; do :; done
}
write_nginx_rate_limit_conf(){ return 1; }
write_nginx_config(){
  local rate_limit_line listen443 listen443v6
  rate_limit_line=""
  if write_nginx_rate_limit_conf; then :; fi
}
write_config(){
  jq -n \
  --arg RS "$REALITY_SERVER" --argjson RSP "${REALITY_SERVER_PORT:-443}" --arg UID "$UUID" \
  --arg EVR "$ENABLE_VLESS_REALITY" --arg RPR "$REALITY_PRIV" --arg SID "$REALITY_SID" --argjson P1 "$PORT_VLESSR" \
  '
  def enabled($v): $v == "true";
  def inbound_vless_flow($port): {type:"vless", listen_port:$port, users:[{uuid:$UID, flow:"xtls-rprx-vision"}], tls:{enabled:true, server_name:$RS, reality:{enabled:true, handshake:{server:$RS,server_port:$RSP}, private_key:$RPR, short_id:[$SID]}}};
  def direct_inbounds:
    []
    + (if enabled($EVR) then [(inbound_vless_flow($P1) + {tag:"vless-reality"})] else [] end);
  {inbounds:direct_inbounds}
  ' > "$SB_DIR/config.json"
}
current_firewall_rules(){
  local rules=()
  if flag_enabled "$ENABLE_VLESS_REALITY"; then rules+=("${PORT_VLESSR}/tcp"); fi
  printf '%s\n' "${rules[@]}"
}
node_label(){ printf '%s-%s' "$REGION_TAG" "$1"; }
build_links(){
  local host=203.0.113.10 label
  LINKS_DIRECT=()
  if flag_enabled "$ENABLE_VLESS_REALITY"; then
    label="$(node_label vless-reality)"
    LINKS_DIRECT+=("vless://${UUID}@${host}:${PORT_VLESSR}?sni=${REALITY_SERVER}#${label}")
  fi
}
write_demo_site(){ :; }
setup_web(){
  write_demo_site
  write_nginx_config
}
deploy_native(){
  setup_web || true
  write_config
}
# ===== 入口 =====
menu
'''


def test_king_generates_separate_inbound_and_domain_subscription(tmp_path, upstream_source):
    script = add_king_protocol(upstream_source).rsplit("\n# ===== 入口 =====", 1)[0] + r'''
ENABLE_VLESS_KING=true
write_config
build_links
printf '%s\n' "${LINKS_DIRECT[@]}" > "$SB_DIR/links"
current_firewall_rules > "$SB_DIR/firewall"
'''
    root = tmp_path / "sb"
    root.mkdir()
    result = subprocess.run(["bash", "-s"], input=script, text=True, capture_output=True,
                            env={**os.environ, "SB_DIR": str(root), "WEB_ROOT": str(tmp_path / "site")})
    assert result.returncode == 0, result.stderr
    inbounds = json.loads((root / "config.json").read_text())["inbounds"]
    king, existing = inbounds
    assert king["tag"] == "vless-reality-king"
    assert king["listen_port"] == 443
    assert king["users"][0]["flow"] == "xtls-rprx-vision"
    assert king["tls"]["server_name"] == "subscription.example.com"
    assert king["tls"]["reality"]["handshake"] == {"server": "127.0.0.1", "server_port": 18443}
    assert existing["listen_port"] == 20123
    assert existing["tls"]["server_name"] == "other.example.com"
    links = (root / "links").read_text().splitlines()
    url = urlsplit(links[0])
    assert url.hostname == "subscription.example.com" and url.port == 443
    assert parse_qs(url.query)["sni"] == ["subscription.example.com"]
    assert parse_qs(url.query)["flow"] == ["xtls-rprx-vision"]
    assert "443/tcp" in (root / "firewall").read_text().splitlines()


@pytest.mark.parametrize("config", [
    {"protocols": ["VLESS King"], "web_entry": "disabled", "subscription_domain": "sub.example.com"},
    {"protocols": ["VLESS King"], "web_entry": "built-in", "subscription_domain": ""},
    {"protocols": ["VLESS King"], "web_entry": "built-in", "subscription_domain": "https://sub.example.com"},
    {"protocols": ["VLESS King"], "web_entry": "built-in", "subscription_domain": "sub.example.com", "subscription_scheme": "http"},
])
def test_king_rejects_invalid_configuration_before_remote_execution(monkeypatch, config):
    monkeypatch.setattr(vps_service, "_run_remote_shell", lambda *args, **kwargs: pytest.fail("must not connect"))
    result = vps_service.run_sing_box_plus_install(object(), config)
    assert result["status"] == "failed"
    assert "VR 443" in result["steps"][0]["detail"]


def test_king_install_script_has_real_preflight_and_correct_flags(upstream_source):
    env = vps_service.build_sing_box_plus_install_env({
        "protocols": ["VLESS King", "Hysteria2"],
        "subscription_domain": "sub.example.com", "web_entry": "built-in",
    }, "server")
    assert env["ENABLE_VLESS_KING"] == "true"
    assert env["ENABLE_VLESS_REALITY"] == "false"
    assert env["ENABLE_HYSTERIA2"] == "true"
    script = vps_service.build_sing_box_plus_noninteractive_script(upstream_source, env)
    assert script.index("stackpilot_king_preflight\nensure_any_protocol_enabled") < script.index("\nsave_env || true")
    assert subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True).returncode == 0


@pytest.mark.parametrize(
    ("dns", "listeners", "message"),
    [
        ("203.0.113.2", "", "必须直接解析到本服务器"),
        ("203.0.113.1", 'LISTEN 0 128 0.0.0.0:443 0.0.0.0:* users:(("other",pid=42,fd=3))', "端口被其他服务占用"),
    ],
)
def test_king_preflight_blocks_wrong_dns_and_port_conflict(dns, listeners, message):
    shell = r'''
flag_enabled(){ [[ "$1" == "true" ]]; }
err(){ printf '%s\n' "$*" >&2; }
getent(){ printf '%s STREAM\n' "$TEST_DNS"; }
curl(){ printf '203.0.113.1'; }
ss(){ printf '%s\n' "$TEST_LISTENERS"; }
systemctl(){ printf '0\n'; }
ENABLE_VLESS_KING=true
WEB_DOMAIN=sub.example.com
SYSTEMD_SERVICE=sing-box.service
''' + KING_SHELL + "\nstackpilot_king_preflight\n"
    result = subprocess.run(["bash", "-s"], input=shell, text=True, capture_output=True,
                            env={**os.environ, "TEST_DNS": dns, "TEST_LISTENERS": listeners})
    assert result.returncode != 0
    assert message in result.stderr


def test_static_site_update_is_repeatable_and_preserves_subscription(tmp_path, upstream_source):
    site, sb = tmp_path / "site", tmp_path / "sb"
    (site / "sub").mkdir(parents=True)
    sb.mkdir()
    (site / "index.html").write_text('<title>Nova Grid</title><footer class="footer">Footer</footer>')
    subscription = site / "sub" / "private"
    subscription.write_text("existing subscription")
    script = vps_service.build_sing_box_plus_update_website_script(upstream_source)
    env = {**os.environ, "SB_DIR": str(sb), "WEB_ROOT": str(site)}
    for _ in range(2):
        result = subprocess.run(["bash", "-s"], input=script, text=True, capture_output=True, env=env)
        assert result.returncode == 0, result.stderr
    homepage = (site / "index.html").read_text()
    assert homepage.count('id="snake-canvas"') == 1
    assert homepage.count('id="scene-canvas"') == 1
    assert subscription.read_text() == "existing subscription"
    scenes = (site / "assets" / "scenes.js").read_text()
    assert "requestAnimationFrame" in scenes
    assert "fetch(" not in scenes
    assert len(list((sb / "backups").iterdir())) == 2


def test_static_site_update_rejects_unknown_site_without_overwriting(tmp_path, upstream_source):
    site, sb = tmp_path / "site", tmp_path / "sb"
    site.mkdir()
    sb.mkdir()
    original = "<title>Custom website</title><footer>Custom content</footer>"
    (site / "index.html").write_text(original)
    result = subprocess.run(
        ["bash", "-s"], input=vps_service.build_sing_box_plus_update_website_script(upstream_source),
        text=True, capture_output=True, env={**os.environ, "SB_DIR": str(sb), "WEB_ROOT": str(site)},
    )
    assert result.returncode != 0
    assert "未识别的静态网站首页" in result.stderr
    assert (site / "index.html").read_text() == original


def test_scenes_are_local_and_assets_are_small():
    site = Path(__file__).parents[1] / "app/services/remote_scripts/site"
    assert sum(path.stat().st_size for path in site.iterdir() if path.is_file()) < 30000
    assert "stackpilot_prepare_media" not in snake_site_shell()
    assert "https://" not in (site / "index.html").read_text()
