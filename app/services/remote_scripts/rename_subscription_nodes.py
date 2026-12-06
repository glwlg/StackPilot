"""Rename subscription display labels without changing connection parameters."""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
import shlex
import sys
import tempfile
from collections import Counter
from pathlib import Path
from urllib.parse import quote, unquote


NODE_LABELS = {
    "vless-reality-king": "vr-443",
    "vless-reality": "vr",
    "vless-reality-warp": "vr-w",
    "vless-grpc-reality": "vr-grpc",
    "vless-grpc-reality-warp": "vr-grpc-w",
    "vless-grpcr": "vr-grpc",
    "vless-grpcr-warp": "vr-grpc-w",
    "trojan-reality": "tr",
    "trojan-reality-warp": "tr-w",
    "hysteria2": "hy2",
    "hysteria2-warp": "hy2-w",
    "hysteria2-obfs": "hy2-obfs",
    "hysteria2-obfs-warp": "hy2-obfs-w",
    "hysteria2-pinnedPeerCertSha256": "hy2-pin",
    "hysteria2-warp-pinnedPeerCertSha256": "hy2-w-pin",
    "vmess-ws": "vm",
    "vmess-ws-warp": "vm-w",
    "ss2022": "ss22",
    "ss2022-warp": "ss22-w",
    "ss-warp": "ss-w",
    "tuic-v5": "tuic",
    "tuic-v5-warp": "tuic-w",
    "anytls": "at",
    "anytls-warp": "at-w",
    "hy2-warp": "hy2-w",
    "hy2-obfs-warp": "hy2-obfs-w",
}
_SUFFIXES = sorted(NODE_LABELS, key=len, reverse=True)


def short_label(value: str) -> str:
    for old in _SUFFIXES:
        if value.lower() == old.lower():
            return NODE_LABELS[old]
        suffix = "-" + old
        if value.lower().endswith(suffix.lower()):
            return value[:-len(old)] + NODE_LABELS[old]
    return value


def _decode_base64(value: str) -> bytes:
    text = re.sub(r"\s+", "", value)
    return base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)


def _vmess_data(encoded: str) -> dict:
    try:
        data = json.loads(_decode_base64(encoded))
    except (ValueError, UnicodeDecodeError, binascii.Error):
        raise ValueError("VMess 节点格式无效，已停止更新") from None
    if not isinstance(data, dict) or not isinstance(data.get("ps"), str):
        raise ValueError("VMess 节点缺少名称，已停止更新")
    return data


def _node_name(line: str) -> str | None:
    if line.startswith("vmess://"):
        return _vmess_data(line[len("vmess://"):])["ps"]
    if "#" in line:
        return unquote(line.rsplit("#", 1)[1])
    return None


def rename_line(line: str) -> tuple[str, bool]:
    if line.startswith("vmess://"):
        encoded = line[len("vmess://"):]
        data = _vmess_data(encoded)
        old = data["ps"]
        data["ps"] = short_label(old)
        if data["ps"] == old:
            return line, False
        payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
        encoded_new = base64.urlsafe_b64encode(payload) if ("-" in encoded or "_" in encoded) else base64.b64encode(payload)
        if not encoded.endswith("="):
            encoded_new = encoded_new.rstrip(b"=")
        return "vmess://" + encoded_new.decode("ascii"), True
    if "#" not in line:
        return line, False
    prefix, fragment = line.rsplit("#", 1)
    old = unquote(fragment)
    new = short_label(old)
    if old == new:
        return line, False
    return prefix + "#" + quote(new, safe="-._~"), True


def rename_content(content: bytes) -> tuple[bytes, int, int]:
    try:
        text = content.decode("utf-8")
        encoded = not any(line.strip().startswith(("vless://", "vmess://", "hy2://", "hysteria2://", "trojan://", "tuic://", "anytls://", "ss://", "ssr://")) for line in text.splitlines())
        decoded = _decode_base64(text).decode("utf-8") if encoded else text
    except (ValueError, UnicodeDecodeError, binascii.Error):
        raise ValueError("订阅内容格式无效，已停止更新") from None
    output: list[str] = []
    changed = 0
    node_count = 0
    names_before: Counter = Counter()
    names_after: Counter = Counter()
    for line in decoded.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        ending = line[len(body):]
        if "://" in body and not body.lstrip().startswith("#"):
            node_count += 1
            old_name = _node_name(body)
            updated, modified = rename_line(body)
            new_name = _node_name(updated)
            if old_name is not None:
                names_before[old_name.casefold()] += 1
            if new_name is not None:
                names_after[new_name.casefold()] += 1
            changed += int(modified)
            output.append(updated + ending)
        else:
            output.append(line)
    if not node_count:
        raise ValueError("订阅中没有节点，已停止更新")
    if any(count > 1 and count > names_before[name] for name, count in names_after.items()):
        raise ValueError("缩写后会出现重复节点名称，已停止更新")
    if not changed:
        return content, 0, node_count
    updated_content = "".join(output).encode("utf-8")
    if encoded:
        updated_content = base64.b64encode(updated_content)
        if text.endswith("\n"):
            updated_content += b"\n"
    return updated_content, changed, node_count


def read_env(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    result: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)$", line)
        if not match:
            continue
        try:
            values = shlex.split(match.group(2))
        except ValueError:
            raise ValueError("订阅配置格式无效，已停止更新") from None
        if len(values) > 1:
            raise ValueError("订阅配置格式无效，已停止更新")
        result[match.group(1)] = values[0] if values else ""
    return result


def subscription_path(sb_dir: Path, web_root: Path) -> Path:
    main = read_env(sb_dir / "env.conf")
    sub = read_env(sb_dir / "subserver.env")
    if sub.get("SUB_FILE"):
        candidate = Path(sub["SUB_FILE"])
    else:
        token = sub.get("SUB_TOKEN") or main.get("SUB_TOKEN") or ""
        if not re.fullmatch(r"[A-Za-z0-9_-]+", token):
            raise ValueError("未找到有效的订阅文件")
        candidate = web_root / "sub" / token
    if not candidate.is_absolute() or candidate.is_symlink() or not candidate.is_file():
        raise ValueError("未找到可更新的订阅文件")
    return candidate


def rename_subscription(path: Path, backup_root: Path) -> dict[str, object]:
    original = path.read_bytes()
    if len(original) > 4 * 1024 * 1024:
        raise ValueError("订阅文件过大，已停止更新")
    updated, changed, node_count = rename_content(original)
    if not changed:
        return {"changed": 0, "node_count": node_count, "backup_path": ""}
    backup_root.mkdir(parents=True, exist_ok=True)
    backup_dir = Path(tempfile.mkdtemp(prefix="node-labels-", dir=backup_root))
    backup_path = backup_dir / "subscription"
    backup_path.write_bytes(original)
    os.chmod(backup_path, 0o600)
    fd, temporary = tempfile.mkstemp(prefix=".stackpilot-nodes-", dir=path.parent)
    temp = Path(temporary)
    try:
        stat = path.stat()
        with os.fdopen(fd, "wb") as handle:
            handle.write(updated)
            handle.flush()
            os.fsync(handle.fileno())
            os.fchmod(handle.fileno(), stat.st_mode & 0o777)
            os.fchown(handle.fileno(), stat.st_uid, stat.st_gid)
        if path.read_bytes() != original:
            raise ValueError("订阅文件已被其他操作修改，已停止更新")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
    return {"changed": changed, "node_count": node_count, "backup_path": str(backup_path)}


def main() -> None:
    sb_dir = Path("/opt/sing-box")
    try:
        result = rename_subscription(subscription_path(sb_dir, Path("/var/www/sing-box-plus")), sb_dir / "backups")
    except (OSError, ValueError) as exc:
        print(f"更新节点名称失败：{exc}", file=sys.stderr)
        raise SystemExit(1) from None
    for key, value in result.items():
        print(f"{key}={value}")


if __name__ == "__main__":
    main()
