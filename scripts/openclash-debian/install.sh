#!/usr/bin/env bash
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
  echo "Run as root" >&2
  exit 1
fi
if [[ $# -ne 5 ]]; then
  echo "Usage: install.sh IMPORT_DIRECTORY ROUTER_IP OLD_NODE_NAME NEW_NODE_NAME UPDATE_PROXY_GROUP" >&2
  exit 2
fi
import_dir=$(realpath "$1")
router_ip=$2
old_node=$3
new_node=$4
update_proxy_group=$5
repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
runtime=/opt/stackpilot-openclash/runtime
state=/var/lib/stackpilot-openclash
account=stackpilot-oc

for command in bwrap busybox ruby lua5.1 rsync python3 openssl systemctl; do
  command -v "$command" >/dev/null || { echo "Missing dependency: $command" >&2; exit 1; }
done
python3 -c 'import yaml'
test -f "$import_dir/etc/config/openclash"
test -d "$import_dir/etc/openclash/config"
test -x "$runtime/bin/debian-sandbox"
test -x /usr/local/bin/mihomo
test -f "$repo/.env"
test ! -e "$state" || { echo "State directory already exists: $state" >&2; exit 1; }
for unit in stackpilot-openclash-control stackpilot-openclash-ui stackpilot-openclash-gateway stackpilot-openclash-schedule; do
  test ! -e "/etc/systemd/system/$unit.service" || { echo "Service already exists: $unit" >&2; exit 1; }
done
test ! -e /etc/systemd/system/stackpilot-openclash-schedule.timer
python3 - <<'PY'
import socket
for port in (32181, 32182, 32183):
    with socket.socket() as probe:
        try:
            probe.bind(("0.0.0.0" if port == 32181 else "127.0.0.1", port))
        except OSError as exc:
            raise SystemExit(f"Port {port} is already in use: {exc}")
PY

if ! getent passwd "$account" >/dev/null; then
  useradd --system --user-group --home-dir /nonexistent --shell /usr/sbin/nologin "$account"
fi
group=$(id -gn "$account")
install -d -m 0750 -o root -g "$group" "$state"
install -d -m 0710 -o root -g "$group" "$state/jobs"
install -d -m 0700 -o "$account" -g "$group" "$state/etc" "$state/etc/config" "$state/etc/openclash" \
  "$state/etc/init.d" "$state/etc/luci-uploads" "$state/etc/crontabs" "$state/tmp" "$state/tmp/lock"

rsync -a --exclude='/core/' "$import_dir/etc/openclash/" "$state/etc/openclash/"
cp "$import_dir/etc/config/openclash" "$state/etc/config/openclash"
cp "$runtime/etc/config/luci" "$state/etc/config/luci"
install -d "$state/etc/openclash/core"
test ! -e "$state/etc/openclash/core/clash_meta"
ln -s /usr/local/bin/mihomo "$state/etc/openclash/core/clash_meta"
if [[ -L "$state/etc/openclash/clash" ]]; then
  test "$(readlink "$state/etc/openclash/clash")" = /etc/openclash/core/clash_meta
else
  test ! -e "$state/etc/openclash/clash"
  ln -s /etc/openclash/core/clash_meta "$state/etc/openclash/clash"
fi
install -m 0755 "$runtime/bin/debian-init-bridge" "$state/etc/init.d/openclash"

python3 "$repo/scripts/openclash-debian/prepare-overlay.py" \
  --source /etc/mihomo/generate-config.py --output "$state/debian-overlay.py" \
  --old-name "$old_node" --new-name "$new_node"
chmod 0600 "$state/debian-overlay.py"
python3 "$repo/scripts/openclash-debian/migrate-sniffer.py" \
  /etc/mihomo/config.yaml "$state/etc/openclash/custom/openclash_custom_sniffer.yaml"

python3 - "$state" <<'PY'
import os
import secrets
import subprocess
import sys
from pathlib import Path
state = Path(sys.argv[1])
password = secrets.token_urlsafe(32)
hashed = subprocess.run(
    ["openssl", "passwd", "-6", "-stdin"], input=password + "\n",
    text=True, capture_output=True, check=True,
).stdout.strip()
(state / "luci-password").write_text(password)
(state / "etc/config/rpcd").write_text(
    "config rpcd\n option timeout '86400'\n\nconfig login\n"
    " option username 'stackpilot'\n option password '" + hashed +
    "'\n list read '*'\n list write '*'\n"
)
for path in (state / "luci-password", state / "etc/config/rpcd"):
    os.chmod(path, 0o600)
PY

host_ip=$(ip -4 -o route get "$router_ip" | awk '{for(i=1;i<=NF;i++) if($i=="src") {print $(i+1); exit}}')
host_iface=$(ip -4 -o route get "$router_ip" | awk '{for(i=1;i<=NF;i++) if($i=="dev") {print $(i+1); exit}}')
test -n "$host_ip" && test -n "$host_iface"
hostname_value=$(hostname)
printf "config system\\n option hostname '%s'\\n" "$hostname_value" > "$state/etc/config/system"
printf "config interface 'lan'\\n option ipaddr '%s'\\n option device '%s'\\n" "$host_ip" "$host_iface" > "$state/etc/config/network"
printf "config dnsmasq 'main'\\n option domain 'lan'\\n" > "$state/etc/config/dhcp"
chown -R "$account:$group" "$state/etc" "$state/tmp" "$state/luci-password"
python3 "$repo/scripts/openclash-debian/create-transport.py" "$state" "$update_proxy_group" "$group"
if [[ -f $state/etc/openclash/custom/openclash_custom_overwrite.sh ]]; then
  chmod u+x "$state/etc/openclash/custom/openclash_custom_overwrite.sh"
fi
install -d -m 0750 -o root -g "$group" /run/stackpilot-openclash
ln -s /run/stackpilot-openclash "$state/control"
runuser -u "$account" -- /bin/bash "$runtime/bin/debian-sandbox" "$state" \
  /bin/sh -c 'uci set openclash.config.enable_meta_sniffer_custom=1; uci commit openclash'
runuser -u "$account" -- /usr/bin/python3 "$runtime/bin/debian-initialize-settings" \
  --state "$state" --active-config /etc/mihomo/config.yaml
chown -R root:root "$runtime"
chmod -R go-w "$runtime"

cat > /etc/systemd/system/stackpilot-openclash-control.service <<EOF
[Unit]
Description=StackPilot OpenClash service bridge
After=network.target

[Service]
Type=simple
ExecStart=/usr/bin/python3 $runtime/bin/debian-control
Restart=on-failure
RestartSec=3
UMask=0077

[Install]
WantedBy=multi-user.target
EOF

cat > /etc/systemd/system/stackpilot-openclash-ui.service <<EOF
[Unit]
Description=StackPilot isolated OpenClash LuCI
Requires=stackpilot-openclash-control.service
After=stackpilot-openclash-control.service network-online.target

[Service]
Type=simple
User=$account
Group=$group
ExecStart=/bin/bash $runtime/bin/debian-sandbox $state $runtime/share/openclash/debian-luci.sh
Restart=on-failure
RestartSec=3
UMask=0077

[Install]
WantedBy=multi-user.target
EOF

cat > /etc/systemd/system/stackpilot-openclash-gateway.service <<EOF
[Unit]
Description=StackPilot OpenClash browser gateway
Requires=stackpilot-openclash-ui.service
After=stackpilot-openclash-ui.service stackpilot.service

[Service]
Type=simple
WorkingDirectory=$repo
Environment=STACKPILOT_OPENCLASH_TRUSTED_PROXIES=127.0.0.1
EnvironmentFile=$repo/.env
ExecStart=$repo/.venv/bin/python -m uvicorn app.openclash_gateway:app --host 0.0.0.0 --port 32181 --no-access-log --forwarded-allow-ips \${STACKPILOT_OPENCLASH_TRUSTED_PROXIES}
Restart=on-failure
RestartSec=3
UMask=0077

[Install]
WantedBy=multi-user.target
EOF

cat > /etc/systemd/system/stackpilot-openclash-schedule.service <<EOF
[Unit]
Description=Update OpenClash subscriptions
Requires=stackpilot-openclash-control.service
After=network-online.target stackpilot-openclash-control.service

[Service]
Type=oneshot
User=$account
Group=$group
ExecStart=/usr/bin/python3 $runtime/bin/debian-schedule
UMask=0077
EOF

cat > /etc/systemd/system/stackpilot-openclash-schedule.timer <<'EOF'
[Unit]
Description=Check OpenClash subscription schedule

[Timer]
OnCalendar=*-*-* *:*:00
Persistent=true

[Install]
WantedBy=timers.target
EOF

systemctl daemon-reload
systemctl enable --now stackpilot-openclash-control.service stackpilot-openclash-ui.service stackpilot-openclash-gateway.service
printf '%s\n' 'OpenClash services installed. Subscription timer has not been activated.'
