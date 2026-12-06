#!/bin/sh

auth=/etc/openclash/.stackpilot-update-auth
if [ ! -f "$auth" ]; then
  echo "订阅更新入口认证文件不存在" >&2
  return 1
fi
user=$(sed -n '1p' "$auth")
password=$(sed -n '2p' "$auth")
[ -n "$user" ] && [ -n "$password" ] || { echo "订阅更新入口认证配置无效" >&2; return 1; }
case "$user$password" in
  *[!A-Za-z0-9_-]*) echo "订阅更新入口认证配置无效" >&2; return 1 ;;
esac
http_proxy="http://$user:$password@127.0.0.1:32183"
https_proxy="$http_proxy"
no_proxy="localhost,127.0.0.1,::1,192.168.0.0/16,10.0.0.0/8,172.16.0.0/12"
export http_proxy https_proxy no_proxy
