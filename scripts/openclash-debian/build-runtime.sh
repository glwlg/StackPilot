#!/usr/bin/env bash
set -euo pipefail

# Build the upstream LuCI/OpenClash runtime into an isolated, fixed prefix.
# An optional source cache must contain git repositories named after each component.
prefix=/opt/stackpilot-openclash/runtime
source_cache=${1:-}
build_dir=$(mktemp -d "${TMPDIR:-/var/tmp}/stackpilot-openclash-build.XXXXXXXX")
trap 'rm -rf "$build_dir"' EXIT

if [[ -e $prefix ]] && [[ -n $(ls -A "$prefix") ]]; then
  echo "Runtime directory is not empty: $prefix" >&2
  exit 1
fi
mkdir -p "$prefix"

fetch() {
  local name=$1 repository=$2 revision=$3
  mkdir -p "$build_dir/$name"
  if [[ -n $source_cache ]]; then
    git -C "$source_cache/$name" archive "$revision" | tar -x -C "$build_dir/$name"
  else
    curl --fail --location --silent --show-error --retry 2 \
      "https://codeload.github.com/$repository/tar.gz/$revision" |
      tar -xz --strip-components=1 -C "$build_dir/$name"
  fi
}

fetch libubox openwrt/libubox da2d205a5cf3e877c45a2eec488218cbaf452e7d
fetch uci openwrt/uci 74f6277aabffc943d026f406df57c22595134c42
fetch ubus openwrt/ubus db20eff5535fe3126c05dc0edc029caf0e82fe10
fetch libnl-tiny openwrt/libnl-tiny 40493a655d8caa2ccf5206dde1e733abe2920432
fetch ucode ucode-lang/ucode dfc64d41fd720163ac21d9feb9cb224d1a80fd75
fetch liblucihttp jow-/lucihttp 9b5b683fbb2bb0010aa031d620d0ab8105516757
fetch rpcd openwrt/rpcd 469d7852316ef692805396d8af744ec43604b842
fetch uhttpd openwrt/uhttpd ca796d7dec5697a2d1a7a42be79677f239b64282
fetch luci openwrt/luci 4172879f7116ce25b55ee4405847a572dab5af5d
fetch openclash vernesong/OpenClash e553e82e01c697aefbe1555261a503f425e00ccd

# The OpenWrt shell helpers are needed by upstream scripts. Fetch just these files.
base=https://raw.githubusercontent.com/openwrt/openwrt/c9c78ac1c71995b1b467c3c5fe99527dbfaf7d71
mkdir -p "$build_dir/openwrt/lib/config" "$build_dir/openwrt/lib/functions"
curl --fail --location --silent --show-error --retry 2 "$base/package/base-files/files/lib/functions.sh" \
  -o "$build_dir/openwrt/lib/functions.sh"
curl --fail --location --silent --show-error --retry 2 "$base/package/base-files/files/lib/functions/network.sh" \
  -o "$build_dir/openwrt/lib/functions/network.sh"
curl --fail --location --silent --show-error --retry 2 "$base/package/system/uci/files/lib/config/uci.sh" \
  -o "$build_dir/openwrt/lib/config/uci.sh"
curl --fail --location --silent --show-error --retry 2 "$base/package/system/procd/files/procd.sh" \
  -o "$build_dir/openwrt/lib/functions/procd.sh"

export LD_LIBRARY_PATH="$prefix/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
common=(
  -DCMAKE_INSTALL_PREFIX="$prefix"
  -DCMAKE_INSTALL_LIBDIR=lib
  -DCMAKE_PREFIX_PATH="$prefix"
  -DCMAKE_INSTALL_RPATH="$prefix/lib"
  -DCMAKE_C_FLAGS="-I$prefix/include"
  -DCMAKE_SHARED_LINKER_FLAGS="-L$prefix/lib -Wl,-rpath,$prefix/lib"
  -DCMAKE_MODULE_LINKER_FLAGS="-L$prefix/lib -Wl,-rpath,$prefix/lib"
  -DLUAPATH="$prefix/lib/lua/5.1"
  -DBUILD_EXAMPLES=OFF
  -DBUILD_TESTS=OFF
)

build() {
  local name=$1; shift
  echo "Building $name"
  cmake -S "$build_dir/$name" -B "$build_dir/build-$name" "${common[@]}" "$@" \
    >"$build_dir/$name.log" 2>&1 || { cat "$build_dir/$name.log" >&2; return 1; }
  cmake --build "$build_dir/build-$name" -j 4 >>"$build_dir/$name.log" 2>&1 \
    || { tail -80 "$build_dir/$name.log" >&2; return 1; }
  cmake --install "$build_dir/build-$name" >>"$build_dir/$name.log" 2>&1 \
    || { tail -80 "$build_dir/$name.log" >&2; return 1; }
}

build libubox
build uci
build ubus
build libnl-tiny
build ucode -DRTNL_SUPPORT=OFF -DNL80211_SUPPORT=OFF
build liblucihttp
build rpcd -DIWINFO_SUPPORT=OFF
build uhttpd -DTLS_SUPPORT=OFF

luci="$build_dir/luci"
make -C "$luci/modules/luci-base/src" -j4 compile po2lmo \
  CFLAGS="-O2 -I$prefix/include" FPIC=-fPIC \
  LDFLAGS="-L$prefix/lib -Wl,-rpath,$prefix/lib -lucode" LUCI_VERSION=debian LUCI_GITBRANCH=debian
make -C "$luci/modules/luci-lua-runtime/src" -j4 compile \
  CFLAGS="-O2 -I/usr/include/lua5.1" FPIC=-fPIC LDFLAGS=-llua5.1 \
  LUCI_VERSION=debian LUCI_GITBRANCH=debian
make -C "$luci/libs/luci-lib-nixio/src" -j4 compile \
  LUA_CFLAGS=-I/usr/include/lua5.1 FPIC=-fPIC NIXIO_LDFLAGS="-llua5.1 -lm -ldl -lcrypt -shared"
make -C "$luci/libs/luci-lib-ip/src" -j4 compile \
  LUA_CFLAGS=-I/usr/include/lua5.1 FPIC=-fPIC \
  IP_CFLAGS="-std=gnu99 -I$prefix/include/libnl-tiny" \
  IP_LDFLAGS="-llua5.1 -lm -L$prefix/lib -Wl,-rpath,$prefix/lib -lnl-tiny"

# Lua 5.1 has no lua_isinteger(); the json-c binding only uses it as a hint.
python3 - "$luci/libs/luci-lib-jsonc/src/jsonc.c" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
s = p.read_text()
needle = '#include <lua.h>'
assert s.count(needle) == 1
p.write_text(s.replace(needle, needle + '\n#if LUA_VERSION_NUM < 503\n#define lua_isinteger(L, index) 0\n#endif'))
PY
make -C "$luci/libs/luci-lib-jsonc/src" -j4 compile \
  LUA_CFLAGS=-I/usr/include/lua5.1 FPIC=-fPIC JSONC_LDFLAGS="-llua5.1 -lm -ljson-c"
mkdir -p "$prefix/lib/ucode/luci" "$prefix/lib/lua/5.1/luci/template"
cc -shared -fPIC -I"$prefix/include" -I/usr/include/lua5.1 \
  "$luci/contrib/package/ucode-mod-lua/src/lua.c" -L"$prefix/lib" \
  -Wl,-rpath,"$prefix/lib" -Wl,--no-as-needed -llua5.1 -lucode -o "$prefix/lib/ucode/lua.so"
cc -shared -fPIC -I"$prefix/include" "$luci/contrib/package/ucode-mod-html/src/html.c" \
  -L"$prefix/lib" -Wl,-rpath,"$prefix/lib" -lucode -o "$prefix/lib/ucode/html.so"
cp "$luci/modules/luci-base/src/core.so" "$prefix/lib/ucode/luci/"
cp "$luci/modules/luci-lua-runtime/src/parser.so" "$prefix/lib/lua/5.1/luci/template/"
cp "$luci/libs/luci-lib-nixio/src/nixio.so" "$prefix/lib/lua/5.1/"
cp "$luci/libs/luci-lib-ip/src/ip.so" "$prefix/lib/lua/5.1/luci/"
cp "$luci/libs/luci-lib-jsonc/src/jsonc.so" "$prefix/lib/lua/5.1/luci/"

python3 "$(dirname "$0")/stage-runtime.py" "$build_dir" "$prefix"
echo "Runtime built at $prefix"
