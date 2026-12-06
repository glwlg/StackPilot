"""Adapt the configured Sing-Box-Plus script for StackPilot's site and Reality option."""

from __future__ import annotations

import base64
from pathlib import Path

from app.services.remote_scripts.rename_subscription_nodes import NODE_LABELS


class ScriptCompatibilityError(ValueError):
    pass


def _replace_once(source: str, old: str, new: str, label: str) -> str:
    if source.count(old) != 1:
        raise ScriptCompatibilityError(f"Sing-Box-Plus 脚本不兼容：未能识别{label}")
    return source.replace(old, new, 1)


def snake_site_shell() -> str:
    site_dir = Path(__file__).parent / "site"
    assets = {
        name: base64.b64encode((site_dir / name).read_bytes()).decode("ascii")
        for name in ("index.html", "framehouse.css", "scenes.js", "snake.html", "snake.css", "snake.js")
    }
    return f'''
stackpilot_add_snake(){{
  [[ -f "$WEB_ROOT/index.html" ]] || {{ echo "静态网站首页不存在" >&2; return 1; }}
  grep -q '<footer class="footer">' "$WEB_ROOT/index.html" || {{
    echo "未识别的静态网站首页，已停止更新" >&2; return 1;
  }}
  mkdir -p "$WEB_ROOT/assets"
  printf '%s' '{assets["snake.css"]}' | base64 -d > "$WEB_ROOT/assets/snake.css"
  printf '%s' '{assets["snake.js"]}' | base64 -d > "$WEB_ROOT/assets/snake.js"
  local fragment index_tmp
  fragment="$(mktemp "$WEB_ROOT/.snake.XXXXXX")"
  index_tmp="$(mktemp "$WEB_ROOT/.index.XXXXXX")"
  printf '%s' '{assets["snake.html"]}' | base64 -d > "$fragment"
  awk -v fragment="$fragment" '
    /<section class="snake-section" id="snake"/ {{ skip=1; next }}
    skip && /<\\/section>/ {{ skip=0; next }}
    skip {{ next }}
    /<link rel="stylesheet" href="\\/assets\\/snake.css">/ {{ next }}
    /<script defer src="\\/assets\\/snake.js"><\\/script>/ {{ next }}
    /<footer class="footer">/ {{ while ((getline line < fragment) > 0) print line; close(fragment); found=1 }}
    {{ print }}
    END {{ if (!found) exit 1 }}
  ' "$WEB_ROOT/index.html" > "$index_tmp" || {{ rm -f "$fragment" "$index_tmp"; return 1; }}
  chmod 0644 "$index_tmp"
  mv "$index_tmp" "$WEB_ROOT/index.html"
  rm -f "$fragment"
}}

stackpilot_install_site(){{
  mkdir -p "$WEB_ROOT/assets"
  local index_tmp
  index_tmp="$(mktemp "$WEB_ROOT/.framehouse.XXXXXX")"
  printf '%s' '{assets["index.html"]}' | base64 -d > "$index_tmp"
  printf '%s' '{assets["framehouse.css"]}' | base64 -d > "$WEB_ROOT/assets/framehouse.css"
  printf '%s' '{assets["scenes.js"]}' | base64 -d > "$WEB_ROOT/assets/scenes.js"
  chmod 0644 "$index_tmp" "$WEB_ROOT/assets/framehouse.css" "$WEB_ROOT/assets/scenes.js"
  mv "$index_tmp" "$WEB_ROOT/index.html"
  stackpilot_add_snake
}}
'''


def add_snake_site(source: str) -> str:
    source = _replace_once(source, "write_demo_site(){", "stackpilot_original_demo_site(){", "静态站点")
    wrapper = snake_site_shell() + '''
# StackPilot 静态站点
write_demo_site(){
  stackpilot_original_demo_site
  stackpilot_install_site
}
'''
    source = _replace_once(source, "  write_demo_site\n  write_nginx_config", "  write_demo_site || return 1\n  write_nginx_config", "网站安装")
    source = _replace_once(source, "  setup_web || true\n  write_config", "  setup_web\n  write_config", "网站安装结果")
    return _replace_once(source, "\n# ===== 入口 =====", "\n" + wrapper + "\n# ===== 入口 =====", "脚本入口")


def add_king_protocol(source: str) -> str:
    source = _replace_once(
        source, "ENABLE_VLESS_REALITY=${ENABLE_VLESS_REALITY:-true}",
        "ENABLE_VLESS_KING=${ENABLE_VLESS_KING:-false}\nENABLE_VLESS_REALITY=${ENABLE_VLESS_REALITY:-true}",
        "协议开关",
    )
    source = _replace_once(
        source, "for v in ENABLE_VLESS_REALITY ENABLE_VLESS_GRPCR ENABLE_TROJAN_REALITY",
        "for v in ENABLE_VLESS_KING ENABLE_VLESS_REALITY ENABLE_VLESS_GRPCR ENABLE_TROJAN_REALITY",
        "协议检查",
    )
    source = _replace_once(
        source, "    save_env_line ENABLE_VLESS_REALITY",
        "    save_env_line ENABLE_VLESS_KING\n    save_env_line ENABLE_VLESS_REALITY",
        "协议保存",
    )
    source = _replace_once(
        source, '  rate_limit_line=""\n  if write_nginx_rate_limit_conf; then',
        '''  if flag_enabled "$ENABLE_VLESS_KING"; then
    listen443="listen 127.0.0.1:18443 ssl;"
    listen443v6=""
  fi

  rate_limit_line=""
  if write_nginx_rate_limit_conf; then''',
        "Nginx TLS 监听",
    )
    source = _replace_once(
        source, '  --arg RS "$REALITY_SERVER" --argjson RSP "${REALITY_SERVER_PORT:-443}" --arg UID "$UUID" \\',
        '  --arg KING "$ENABLE_VLESS_KING" --arg KING_DOMAIN "$WEB_DOMAIN" \\\n'
        '  --arg RS "$REALITY_SERVER" --argjson RSP "${REALITY_SERVER_PORT:-443}" --arg UID "$UUID" \\',
        "配置参数",
    )
    source = _replace_once(
        source, '    + (if enabled($EVR) then [(inbound_vless_flow($P1) + {tag:"vless-reality"})] else [] end)',
        '''    + (if enabled($KING) then [(inbound_vless_flow(443) + {
        tag:"vless-reality-king",
        tls:{enabled:true, server_name:$KING_DOMAIN, reality:{enabled:true,
          handshake:{server:"127.0.0.1", server_port:18443}, private_key:$RPR, short_id:[$SID]}}
      })] else [] end)
    + (if enabled($EVR) then [(inbound_vless_flow($P1) + {tag:"vless-reality"})] else [] end)''',
        "VLESS 入站",
    )
    source = _replace_once(
        source, '  if flag_enabled "$ENABLE_VLESS_REALITY"; then rules+=("${PORT_VLESSR}/tcp"); fi',
        '  if flag_enabled "$ENABLE_VLESS_KING"; then rules+=("443/tcp"); fi\n'
        '  if flag_enabled "$ENABLE_VLESS_REALITY"; then rules+=("${PORT_VLESSR}/tcp"); fi',
        "防火墙",
    )
    source = _replace_once(
        source, '  if flag_enabled "$ENABLE_VLESS_REALITY"; then\n    label="$(node_label vless-reality)"',
        '''  if flag_enabled "$ENABLE_VLESS_KING"; then
    label="$(node_label vless-reality-king)"
    LINKS_DIRECT+=("vless://${UUID}@${WEB_DOMAIN}:443?encryption=none&flow=xtls-rprx-vision&security=reality&sni=${WEB_DOMAIN}&fp=chrome&pbk=${REALITY_PUB}&sid=${REALITY_SID}&type=tcp#${label}")
  fi
  if flag_enabled "$ENABLE_VLESS_REALITY"; then
    label="$(node_label vless-reality)"''',
        "订阅链接",
    )
    return source


def _short_node_labels_shell() -> str:
    cases = "\n".join(f'    {old}) name="{new}" ;;' for old, new in NODE_LABELS.items())
    return r'''
node_label(){
  local name="$1"
  case "$name" in
__CASES__
  esac
  if [[ -n "${REGION_TAG:-}" ]]; then printf '%s-%s' "$REGION_TAG" "$name"; else printf '%s' "$name"; fi
}
'''.replace("__CASES__", cases)


def add_short_node_labels(source: str) -> str:
    if "node_label(){" not in source or "build_links(){" not in source:
        raise ScriptCompatibilityError("Sing-Box-Plus 脚本不兼容：未能识别节点名称")
    return _replace_once(source, "\n# ===== 入口 =====", "\n" + _short_node_labels_shell() + "\n# ===== 入口 =====", "脚本入口")


KING_SHELL = r'''
stackpilot_king_preflight(){
  flag_enabled "$ENABLE_VLESS_KING" || return 0
  [[ -n "$WEB_DOMAIN" ]] || { err "VR 443 需要订阅域名"; return 1; }
  command -v getent >/dev/null && command -v ss >/dev/null && command -v curl >/dev/null || {
    err "VR 443 预检需要 getent、ss 和 curl"; return 1;
  }
  local resolved public4 public6 addr listeners line pid nginx_pid singbox_pid
  resolved="$(getent ahosts "$WEB_DOMAIN" | awk '{print $1}' | sort -u || true)"
  [[ -n "$resolved" ]] || { err "订阅域名无法解析"; return 1; }
  public4=""
  public6=""
  if printf '%s\n' "$resolved" | grep -qv ':'; then
    public4="$(curl -4 -fsS --max-time 8 https://api.ipify.org)" || {
      err "无法确认服务器公网 IPv4 地址"; return 1;
    }
  fi
  if printf '%s\n' "$resolved" | grep -q ':'; then
    public6="$(curl -6 -fsS --max-time 8 https://api64.ipify.org)" || {
      err "订阅域名包含 IPv6，但无法确认服务器公网 IPv6 地址"; return 1;
    }
  fi
  while IFS= read -r addr; do
    [[ "$addr" == "$public4" || ( -n "$public6" && "$addr" == "$public6" ) ]] || {
      err "订阅域名必须直接解析到本服务器，不能使用 CDN 代理或其他服务器"; return 1;
    }
  done <<< "$resolved"
  listeners="$(ss -H -ltnp '( sport = :80 or sport = :443 or sport = :18443 )')"
  nginx_pid="$(systemctl show nginx -p MainPID --value 2>/dev/null || true)"
  singbox_pid="$(systemctl show "$SYSTEMD_SERVICE" -p MainPID --value 2>/dev/null || true)"
  while IFS= read -r line; do
    [[ -n "$line" ]] || continue
    if [[ "$line" == *'("nginx",'* && "$nginx_pid" =~ ^[1-9][0-9]*$ &&
          "$line" == *"pid=$nginx_pid,"* ]]; then
      continue
    fi
    if [[ "$line" == *'("sing-box",'* && "$singbox_pid" =~ ^[1-9][0-9]*$ &&
          "$line" == *"pid=$singbox_pid,"* && "$line" =~ :443[[:space:]] &&
          -f "$CONF_JSON" ]] && grep -Eq '"tag"[[:space:]]*:[[:space:]]*"vless-reality-king"' "$CONF_JSON"; then
      continue
    fi
    err "80、443 或 18443 端口被其他服务占用，请先处理端口冲突"
    return 1
  done <<< "$listeners"
  if command -v nginx >/dev/null && [[ "$listeners" == *'("nginx",'* ]]; then
    nginx -T 2>/dev/null | awk '
      /^# configuration file / { file=$4; sub(/:$/, "", file) }
      /^[[:space:]]*listen[[:space:]]/ && $0 ~ /(^|[^0-9])(443|18443)([^0-9]|$)/ &&
          file !~ /\/sing-box-plus\.conf$/ { conflict=1 }
      END { exit conflict ? 1 : 0 }
    ' || { err "Nginx 中已有其他站点使用 443 或 18443 端口"; return 1; }
  fi
}

stackpilot_king_deploy(){
  install_deps
  install_singbox
  setup_web
  local cert="/etc/letsencrypt/live/${WEB_DOMAIN}/fullchain.pem"
  local key="/etc/letsencrypt/live/${WEB_DOMAIN}/privkey.pem"
  [[ -s "$cert" && -s "$key" ]] || {
    err "订阅域名证书申请失败，请检查 DNS 和 80 端口"; return 1;
  }
  openssl x509 -in "$cert" -noout -checkhost "$WEB_DOMAIN" -checkend 86400 >/dev/null || {
    err "订阅域名证书不匹配或即将过期"; return 1;
  }
  nginx -t >/dev/null
  systemctl is-active --quiet nginx || { err "Nginx 未运行"; return 1; }
  curl -fsS --noproxy '*' --max-time 10 --resolve "${WEB_DOMAIN}:18443:127.0.0.1" \
    "https://${WEB_DOMAIN}:18443/" -o /dev/null || {
    err "本地 HTTPS 站点不可用，请检查证书和 Nginx"; return 1;
  }
  write_config
  "$BIN_PATH" check -c "$CONF_JSON"
  write_systemd
  systemctl restart "$SYSTEMD_SERVICE"
  systemctl is-active --quiet "$SYSTEMD_SERVICE"
  open_firewall
  write_subscription
  curl -fsS --noproxy '*' --max-time 10 --resolve "${WEB_DOMAIN}:443:127.0.0.1" \
    "https://${WEB_DOMAIN}/sub/${SUB_TOKEN}" -o /dev/null || {
    err "443 HTTPS 订阅验证失败"; return 1;
  }
  echo "VR 443、HTTPS 站点和订阅验证通过"
}
'''
