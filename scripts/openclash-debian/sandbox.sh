#!/usr/bin/env bash
set -euo pipefail

state=${1:?state directory required}
shift
if [[ $# -eq 0 ]]; then
  echo "A command is required" >&2
  exit 2
fi
state=$(realpath "$state")
runtime=/opt/stackpilot-openclash/runtime
if [[ $(readlink -f /bin/sh) != /usr/bin/dash ]]; then
  echo "This runtime requires Debian's default dash /bin/sh" >&2
  exit 1
fi
for entry in etc/config etc/openclash etc/init.d etc/luci-uploads etc/crontabs tmp control; do
  test -d "$state/$entry" || { echo "Missing sandbox directory: $entry" >&2; exit 1; }
done

exec bwrap \
  --unshare-user --uid 0 --gid 0 --unshare-pid --unshare-ipc --unshare-uts \
  --new-session --die-with-parent --cap-drop ALL \
  --ro-bind / / \
  --overlay-src /usr/bin --tmp-overlay /usr/bin \
  --ro-bind /usr/bin/busybox /usr/bin/dash \
  --overlay-src /usr/share --tmp-overlay /usr/share \
  --ro-bind "$runtime/share/openclash" /usr/share/openclash \
  --ro-bind "$runtime/share/libubox" /usr/share/libubox \
  --overlay-src /usr/lib --tmp-overlay /usr/lib \
  --ro-bind "$runtime/share/openwrt/lib/functions.sh" /lib/functions.sh \
  --ro-bind "$runtime/share/openwrt/lib/functions" /lib/functions \
  --ro-bind "$runtime/share/openwrt/lib/config" /lib/config \
  --tmpfs /etc \
  --ro-bind /etc/resolv.conf /etc/resolv.conf \
  --ro-bind /etc/hosts /etc/hosts \
  --ro-bind /etc/nsswitch.conf /etc/nsswitch.conf \
  --ro-bind /etc/alternatives /etc/alternatives \
  --ro-bind /etc/ssl /etc/ssl \
  --ro-bind /etc/localtime /etc/localtime \
  --bind "$state/etc/config" /etc/config \
  --bind "$state/etc/openclash" /etc/openclash \
  --bind "$state/etc/init.d" /etc/init.d \
  --bind "$state/etc/luci-uploads" /etc/luci-uploads \
  --bind "$state/etc/crontabs" /etc/crontabs \
  --bind "$state/tmp" /tmp \
  --tmpfs /var --symlink /run /var/run --dir /var/lock --dir /var/state \
  --tmpfs /run --ro-bind "$state/control" /run/stackpilot-openclash --proc /proc --dev /dev \
  --tmpfs /home --tmpfs /root \
  --clearenv \
  --setenv PATH "$runtime/bin:$runtime/sbin:/usr/sbin:/usr/bin:/sbin:/bin" \
  --setenv LD_LIBRARY_PATH "$runtime/lib" \
  --setenv LUA_PATH "$runtime/lib/lua/5.1/?.lua;$runtime/lib/lua/5.1/?/init.lua;;" \
  --setenv LUA_CPATH "$runtime/lib/lua/5.1/?.so;$runtime/lib/lua/5.1/?/?.so;;" \
  --setenv LANG C.UTF-8 \
  --setenv HOME /tmp \
  --setenv initscript /etc/init.d/openclash \
  --chdir /tmp \
  -- "$@"
