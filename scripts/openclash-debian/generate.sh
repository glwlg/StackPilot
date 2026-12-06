#!/usr/bin/busybox sh
set +e

runtime=/opt/stackpilot-openclash/runtime
share="$runtime/share/openclash"
export IPKG_INSTROOT=
. /lib/functions.sh
. "$share/init-functions.sh"

# Upstream configuration generation, without OpenWrt firewall or service setup.
overwrite_file
get_config
if [ -z "$RAW_CONFIG_FILE" ] || [ ! -f "$RAW_CONFIG_FILE" ]; then
  echo "Selected OpenClash configuration does not exist" >&2
  exit 1
fi
do_run_mode
core_type=Meta
config_check
if [ ! -s "$TMP_CONFIG_FILE" ]; then
  echo "Could not prepare OpenClash configuration" >&2
  exit 1
fi

"$share/yml_change.sh" \
 "$en_mode" "$da_password" "$cn_port" "$proxy_port" "$TMP_CONFIG_FILE" "$ipv6_enable" "$http_port" "$socks_port" \
 "$log_level" "$proxy_mode" "${en_mode_tun:-}" "$stack_type" "$dns_port" "$mixed_port" "$tproxy_port" "$ipv6_dns" \
 "$store_fakeip" "$enable_meta_sniffer" "$enable_geoip_dat" "$geodata_loader" "$enable_meta_sniffer_custom" \
 "$interface_name" "$enable_tcp_concurrent" "$core_type" "$append_default_dns" "$enable_meta_sniffer_pure_ip" \
 "$find_process_mode" "$fakeip_range" "$ipv6_mode" "$stack_type_v6" "$enable_unified_delay" \
 "$enable_respect_rules" "$custom_fakeip_filter_mode" "$iptables_compat" "$disable_quic_go_gso" "$cors_allow" \
 "$geo_custom_url" "$geoip_custom_url" "$geosite_custom_url" "$geoasn_custom_url" \
 "$lgbm_auto_update" "$lgbm_custom_url" "$lgbm_update_interval" "$smart_collect" "$smart_collect_size" \
 "$fakeip_range6" "$fake_ip_range6_enable" "$global_ua" || exit 1
"$share/yml_rules_change.sh" \
 "$enable_custom_clash_rules" "$TMP_CONFIG_FILE" "$enable_rule_proxy" "$router_self_proxy" "$lan_ip" "$enable_redirect_dns" "$en_mode" \
 "$auto_smart_switch" "$smart_collect" "$smart_collect_rate" "$smart_policy_priority" "$smart_enable_lgbm" "$smart_prefer_asn" "$smart_tolerance" || exit 1
if [ -f /tmp/yaml_openclash_overwrite_lines ]; then
 ruby -ryaml -rYAML -I "$share" -E UTF-8 -e 'YAML.overwrite_run(ARGV[0], ARGV[1])' \
  "$TMP_CONFIG_FILE" /tmp/yaml_openclash_overwrite_lines >> "$LOG_FILE" 2>&1 || exit 1
fi
if [ -f /etc/openclash/custom/openclash_custom_overwrite.sh ]; then
 /etc/openclash/custom/openclash_custom_overwrite.sh "$TMP_CONFIG_FILE" || exit 1
 if [ -f /tmp/yaml_openclash_custom_calls ]; then
  ruby -ryaml -rYAML -I "$share" -E UTF-8 -e 'YAML.overwrite_run_custom(ARGV[0])' \
   /tmp/yaml_openclash_custom_calls >> "$LOG_FILE" 2>&1 || exit 1
 fi
fi

# These settings are owned by the Debian TUN overlay rather than OpenWrt's
# firewall service. Read them after overwrite_file() has resolved modules.
STACKPILOT_OC_TUN_STACK="$(uci -q get 'openclash.@overwrite[0].stack_type' || uci -q get openclash.config.debian_tun_stack)"
STACKPILOT_OC_ROUTE_EXCLUDE="$(uci -q get openclash.config.debian_route_exclude || true)"
STACKPILOT_OC_GEO_AUTO="$(uci -q get openclash.config.debian_geo_auto_update)"
STACKPILOT_OC_GEO_INTERVAL="$(uci -q get openclash.config.debian_geo_update_interval)"
export STACKPILOT_OC_TUN_STACK STACKPILOT_OC_ROUTE_EXCLUDE STACKPILOT_OC_GEO_AUTO STACKPILOT_OC_GEO_INTERVAL
python3 - <<'PY' || exit 1
import json
import os
from pathlib import Path

settings = {
    "tun_stack": os.environ["STACKPILOT_OC_TUN_STACK"],
    "route_exclude": os.environ["STACKPILOT_OC_ROUTE_EXCLUDE"].split(),
    "geo_auto_update": os.environ["STACKPILOT_OC_GEO_AUTO"],
    "geo_update_interval": os.environ["STACKPILOT_OC_GEO_INTERVAL"],
}
Path("/etc/openclash/debian-settings.json").write_text(json.dumps(settings), encoding="utf-8")
PY

# Resolve provider paths relative to the private OpenClash data directory.
ruby -ryaml -rYAML -I "$share" -E UTF-8 -e '
  path = ARGV.fetch(0)
  value = YAML.load_file(path)
  { "proxy-providers" => "proxy_provider", "rule-providers" => "rule_provider" }.each do |type, prefix|
    next unless value[type].is_a?(Hash)
    value[type].each do |name, config|
      next unless config.is_a?(Hash)
      item = config["path"]
      if item && !item.to_s.start_with?("./#{prefix}/")
        config["path"] = File.join(".", prefix, File.basename(item.to_s))
      elsif (item.nil? || item.to_s.empty?) && config["type"].to_s == "http"
        config["path"] = File.join(".", prefix, name.to_s)
      end
    end
  end
  YAML.dump(value, path)
' "$TMP_CONFIG_FILE" >> "$LOG_FILE" 2>&1 || exit 1

cp "$TMP_CONFIG_FILE" /etc/openclash/debian-generated.yaml || exit 1
echo "Configuration generated"
