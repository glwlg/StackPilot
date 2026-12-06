#!/usr/bin/env bash
set -euo pipefail
runtime=/opt/stackpilot-openclash/runtime
socket=/run/ubus/ubus.sock
mkdir -p /run/ubus /run/rpcd/sessions /tmp/lock /tmp/luci-sessions

"$runtime/sbin/ubusd" -s "$socket" -A "$runtime/share/acl.d" &
ubusd_pid=$!
for _ in {1..50}; do
  [[ -S $socket ]] && break
  kill -0 "$ubusd_pid"
  sleep 0.1
done
[[ -S $socket ]] || { echo "ubus did not start" >&2; exit 1; }
"$runtime/sbin/rpcd" -s "$socket" &
rpcd_pid=$!
trap 'kill "$rpcd_pid" "$ubusd_pid" 2>/dev/null || true' EXIT

"$runtime/bin/uhttpd" -f -t 1800 -T 1800 -p 127.0.0.1:32182 \
  -h "$runtime/www" \
  -o /cgi-bin/luci -O "$runtime/share/ucode/luci/uhttpd.uc" \
  -u /ubus -U "$socket" &
httpd_pid=$!
wait -n "$ubusd_pid" "$rpcd_pid" "$httpd_pid"
result=$?
kill "$httpd_pid" 2>/dev/null || true
exit "$result"
