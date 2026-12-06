"""DERP admission keys, whitelist documents, and check interpretation.

DERP authorization only decides whether a device may use the relay. It does not
grant Tailnet access and must not rewrite ACL policy.
"""
from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import os
import re
import urllib.parse
from dataclasses import dataclass, field
from typing import Any

UNVERIFIABLE = "无法核对"
NOT_CONNECTED = "未接入"
NODEKEY_PREFIX = "nodekey:"
PRIVATE_FIELD_NAMES = {
    "private_key",
    "privatekey",
    "nodeprivate",
    "node_private",
    "privkey",
    "secret_key",
    "machineprivate",
    "machine_private",
}
KEY_LIST_FIELDS = ("keys", "allowed_keys", "allowedKeys", "public_keys", "publicKeys", "node_keys", "nodeKeys")
DEVICE_LIST_FIELDS = ("devices", "clients", "nodes")
NAME_FIELDS = ("name", "hostname", "device_name", "deviceName", "HostName")
KEY_FIELDS = ("public_key", "publicKey", "node_key", "nodeKey", "key", "PublicKey", "NodePublic")
IPV4_FIELDS = ("ipv4", "tailscale_ipv4", "IPv4")
IPV6_FIELDS = ("ipv6", "tailscale_ipv6", "IPv6")
LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}
UNIT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@:-]{0,80}\.service$")
WHITELIST_PATH_RE = re.compile(r"^/etc/derper-admission/[A-Za-z0-9][A-Za-z0-9._-]{0,80}\.json$")
DISCONNECT_WARNING = "会短暂重启整个 DERP 服务，当前经过这台中继的连接都会断开。"

RAINYUN_RELAY = {
    "host": os.environ.get("STACKPILOT_DERP_PRESET_HOST", ""),
    "ssh_port": int(os.environ.get("STACKPILOT_DERP_PRESET_SSH_PORT", "22") or "22"),
    "name": os.environ.get("STACKPILOT_DERP_PRESET_NAME", "Custom DERP"),
    "public_host": os.environ.get("STACKPILOT_DERP_PRESET_PUBLIC_HOST")
    or os.environ.get("STACKPILOT_DERP_PRESET_HOST", ""),
    "derp_port": int(os.environ.get("STACKPILOT_DERP_PRESET_DERP_PORT", "0") or "0"),
    "stun_port": int(os.environ.get("STACKPILOT_DERP_PRESET_STUN_PORT", "0") or "0"),
    "derper_unit": "derper.service",
    "admission_unit": "derper-admission.service",
    "whitelist_path": "/etc/derper-admission/allowed-keys.json",
    "expected_device_count": None,
}

TAILNET_ISOLATION = {
    "managed_separately": True,
    "derp_allows_access": False,
    "statements": [
        "家用设备可以互相访问",
        "家用设备可以访问 VPS",
        "VPS 不能主动访问家用设备",
    ],
}


class DerpConfigError(ValueError):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def _private_material(value: str) -> bool:
    lowered = value.lower()
    return "private key" in lowered or "privkey:" in lowered or "openssh private" in lowered


def _reject_private_fields(value: Any) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            normalized = str(key).replace("-", "_").lower()
            if normalized in PRIVATE_FIELD_NAMES:
                raise DerpConfigError("白名单包含私钥字段，已拒绝读取")
            _reject_private_fields(item)
    elif isinstance(value, list):
        for item in value:
            _reject_private_fields(item)
    elif isinstance(value, str) and _private_material(value):
        raise DerpConfigError("白名单包含私钥内容，已拒绝读取")


# Tailscale status and derper-admission both compare this text form.
# Base64 is accepted only as input; the admission file must stay lowercase hex.
ADMISSION_KEY_RE = re.compile(r"nodekey:[0-9a-f]{64}")


def normalize_public_key(value: str) -> str:
    text = str(value or "").strip()
    if not text or _private_material(text):
        raise DerpConfigError("只接受设备公钥，不能保存私钥")
    body = text[len(NODEKEY_PREFIX):] if text.lower().startswith(NODEKEY_PREFIX) else text
    body = "".join(body.split())
    if re.fullmatch(r"[0-9a-fA-F]{64}", body):
        raw = bytes.fromhex(body)
    else:
        padded = body + "=" * ((4 - len(body) % 4) % 4)
        try:
            raw = base64.b64decode(padded, altchars=b"-_", validate=True)
        except Exception as exc:
            raise DerpConfigError("公钥格式无效") from exc
    if len(raw) != 32:
        raise DerpConfigError("公钥长度无效")
    return NODEKEY_PREFIX + raw.hex()


def fingerprint_public_key(public_key: str) -> str:
    canonical = normalize_public_key(public_key)
    raw = bytes.fromhex(canonical.split(":", 1)[1])
    digest = hashlib.sha256(raw).digest()
    return "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")


def admission_document_keys(text: str) -> list[str]:
    """Keys as derper-admission reads them: a list of lowercase hex nodekeys."""
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise DerpConfigError("白名单不是有效 JSON，拒绝下发") from exc
    if not isinstance(payload, list) or not payload or not all(isinstance(item, dict) for item in payload):
        raise DerpConfigError("白名单不是准入服务接受的设备列表，拒绝下发")
    keys: list[str] = []
    for item in payload:
        key = item.get("public_key")
        if not isinstance(key, str) or ADMISSION_KEY_RE.fullmatch(key) is None:
            raise DerpConfigError("白名单公钥不是准入服务接受的十六进制，拒绝下发")
        keys.append(key)
    if len(set(keys)) != len(keys):
        raise DerpConfigError("白名单存在重复公钥，拒绝下发")
    return keys


def short_fingerprint(value: str) -> str:
    return value.removeprefix("SHA256:")[:12]


def validate_unit_name(unit: str) -> str:
    value = str(unit or "").strip()
    if not UNIT_RE.fullmatch(value):
        raise DerpConfigError("服务名称无效")
    return value


def validate_whitelist_path(path: str) -> str:
    value = str(path or "").strip()
    if not WHITELIST_PATH_RE.fullmatch(value) or ".." in value:
        raise DerpConfigError("白名单路径必须位于 /etc/derper-admission")
    return value


def clean_ip(value: str, version: int) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        address = ipaddress.ip_address(text.split("%", 1)[0])
    except ValueError as exc:
        raise DerpConfigError("设备地址不是有效 IP") from exc
    if address.version != version:
        raise DerpConfigError("设备地址类型不匹配")
    return str(address)


@dataclass
class WhitelistDevice:
    name: str
    public_key: str
    fingerprint: str
    ipv4: str = ""
    ipv6: str = ""
    tailscale_node_id: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def view(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "public_key": self.public_key,
            "fingerprint": self.fingerprint,
            "ipv4": self.ipv4,
            "ipv6": self.ipv6,
            "tailscale_node_id": self.tailscale_node_id,
        }


@dataclass
class ParsedWhitelist:
    format: str
    devices: list[WhitelistDevice]
    extras: dict[str, Any]
    digest: str


def _first(payload: dict[str, Any], names: tuple[str, ...]) -> Any:
    for name in names:
        if payload.get(name) not in (None, ""):
            return payload[name]
    return ""


def _split_addresses(values: Any, device: WhitelistDevice) -> None:
    if not isinstance(values, list):
        return
    for item in values:
        text = str(item).split("/", 1)[0].split("%", 1)[0]
        try:
            address = ipaddress.ip_address(text)
        except ValueError:
            continue
        if address.version == 4 and not device.ipv4:
            device.ipv4 = str(address)
        if address.version == 6 and not device.ipv6:
            device.ipv6 = str(address)


def _device_from_key(value: Any, name: str = "") -> WhitelistDevice:
    if not isinstance(value, str):
        raise DerpConfigError("公钥格式无效")
    public_key = normalize_public_key(value)
    digest = fingerprint_public_key(public_key)
    return WhitelistDevice(name=name or short_fingerprint(digest), public_key=public_key, fingerprint=digest)


def _device_from_object(payload: dict[str, Any]) -> WhitelistDevice:
    if not isinstance(payload, dict):
        raise DerpConfigError("设备记录格式无效")
    _reject_private_fields(payload)
    raw_key = _first(payload, KEY_FIELDS)
    if not isinstance(raw_key, str):
        raise DerpConfigError("设备记录缺少公钥")
    device = _device_from_key(raw_key, str(_first(payload, NAME_FIELDS) or "").strip())
    device.ipv4 = clean_ip(str(_first(payload, IPV4_FIELDS) or ""), 4)
    device.ipv6 = clean_ip(str(_first(payload, IPV6_FIELDS) or ""), 6)
    _split_addresses(payload.get("addresses") or payload.get("TailscaleIPs"), device)
    device.tailscale_node_id = str(payload.get("tailscale_node_id") or payload.get("node_id") or payload.get("nodeId") or "")
    consumed = set(NAME_FIELDS + KEY_FIELDS + IPV4_FIELDS + IPV6_FIELDS + ("addresses", "TailscaleIPs", "fingerprint", "tailscale_node_id", "node_id", "nodeId"))
    device.extra = {key: value for key, value in payload.items() if key not in consumed}
    return device


def _extract_devices(payload: Any) -> tuple[list[WhitelistDevice], str, dict[str, Any]]:
    if isinstance(payload, list):
        if not payload:
            raise DerpConfigError("白名单没有设备，不能当作有效基线")
        if all(isinstance(item, str) for item in payload):
            return [_device_from_key(item) for item in payload], "list-keys", {}
        if all(isinstance(item, dict) for item in payload):
            return [_device_from_object(item) for item in payload], "list-devices", {}
        raise DerpConfigError("白名单格式无法识别")
    if not isinstance(payload, dict) or not payload:
        raise DerpConfigError("白名单格式无法识别")
    for field_name in KEY_LIST_FIELDS:
        if field_name in payload:
            values = payload[field_name]
            if not isinstance(values, list) or not values:
                raise DerpConfigError("白名单没有设备，不能当作有效基线")
            devices = [_device_from_key(item) if isinstance(item, str) else _device_from_object(item) for item in values]
            extras = {key: value for key, value in payload.items() if key != field_name}
            return devices, f"object-keys:{field_name}", extras
    for field_name in DEVICE_LIST_FIELDS:
        if field_name in payload:
            values = payload[field_name]
            if not isinstance(values, list) or not values:
                raise DerpConfigError("白名单没有设备，不能当作有效基线")
            devices = [_device_from_object(item) if isinstance(item, dict) else _device_from_key(item) for item in values]
            extras = {key: value for key, value in payload.items() if key != field_name}
            return devices, f"object-devices:{field_name}", extras
    if all(isinstance(value, str) for value in payload.values()):
        return [_device_from_key(key, name=str(name)) for name, key in payload.items()], "object-map", {}
    raise DerpConfigError("白名单格式无法识别")


def _device_object(device: WhitelistDevice) -> dict[str, Any]:
    payload = dict(device.extra)
    payload["name"] = device.name
    payload["public_key"] = device.public_key
    payload["fingerprint"] = device.fingerprint
    if device.ipv4:
        payload["ipv4"] = device.ipv4
    if device.ipv6:
        payload["ipv6"] = device.ipv6
    if device.tailscale_node_id:
        payload["tailscale_node_id"] = device.tailscale_node_id
    _reject_private_fields(payload)
    return payload


def render_whitelist(fmt: str, devices: list[WhitelistDevice], extras: dict[str, Any] | None = None) -> str:
    preserved = dict(extras or {})
    _reject_private_fields(preserved)
    if not fmt:
        raise DerpConfigError("尚未读取白名单格式，拒绝下发")
    if not devices:
        raise DerpConfigError("拒绝用空白白名单覆盖现有授权")
    normalized: list[WhitelistDevice] = []
    seen: set[str] = set()
    for device in devices:
        public_key = normalize_public_key(device.public_key)
        if public_key in seen:
            raise DerpConfigError("白名单存在重复公钥")
        seen.add(public_key)
        normalized.append(
            WhitelistDevice(
                name=device.name or short_fingerprint(fingerprint_public_key(public_key)),
                public_key=public_key,
                fingerprint=fingerprint_public_key(public_key),
                ipv4=clean_ip(device.ipv4, 4),
                ipv6=clean_ip(device.ipv6, 6),
                tailscale_node_id=device.tailscale_node_id,
                extra=dict(device.extra),
            )
        )
    if fmt == "list-keys":
        payload: Any = [device.public_key for device in normalized]
    elif fmt == "list-devices":
        payload = [_device_object(device) for device in normalized]
    elif fmt.startswith("object-keys:"):
        payload = {**preserved, fmt.split(":", 1)[1]: [device.public_key for device in normalized]}
    elif fmt.startswith("object-devices:"):
        payload = {**preserved, fmt.split(":", 1)[1]: [_device_object(device) for device in normalized]}
    elif fmt == "object-map":
        payload = {device.name: device.public_key for device in normalized}
        if len(payload) != len(normalized):
            raise DerpConfigError("设备名称重复，无法按原格式写回")
    else:
        raise DerpConfigError("尚未读取白名单格式，拒绝下发")
    _reject_private_fields(payload)
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def parse_whitelist(text: str) -> ParsedWhitelist:
    if text is None or not str(text).strip():
        raise DerpConfigError("白名单文件为空，不能当作有效基线")
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise DerpConfigError("白名单不是有效 JSON") from exc
    _reject_private_fields(payload)
    devices, fmt, extras = _extract_devices(payload)
    _reject_private_fields(extras)
    rendered = render_whitelist(fmt, devices, extras)
    digest = hashlib.sha256(rendered.encode("utf-8")).hexdigest()
    parsed_again = json.loads(rendered)
    checked, _, _ = _extract_devices(parsed_again)
    if [device.public_key for device in checked] != [device.public_key for device in devices]:
        raise DerpConfigError("白名单无法按原格式安全写回")
    return ParsedWhitelist(format=fmt, devices=devices, extras=extras, digest=digest)


def assert_plan_safe(steps: list[dict[str, Any]]) -> None:
    blob = json.dumps(steps, ensure_ascii=False).lower()
    for token in ("systemctl disable", "systemctl stop", "fail-open=true", "verify-client-url-fail-open=true", "acl.hujson", "policy.hujson"):
        if token in blob:
            raise DerpConfigError("下发计划包含关闭校验或修改 Tailnet 访问权限的操作")


def build_deploy_plan(path: str, device_count: int, disconnect_now: bool, unit: str) -> list[dict[str, str]]:
    steps = [
        {"label": "校验白名单", "detail": f"{device_count} 台已授权设备，只包含公钥"},
        {"label": "备份现有文件", "detail": path},
        {"label": "原子替换", "detail": "确认摘要后替换，失败时不关闭准入"},
        {"label": "回读核对", "detail": "比对公钥和文件摘要"},
    ]
    if disconnect_now:
        steps.append({"label": "重启 DERP 服务", "detail": f"短暂重启 {unit}。{DISCONNECT_WARNING}"})
    assert_plan_safe(steps)
    return steps


def hostname_key(value: str) -> str:
    text = str(value or "").strip().lower().rstrip(".")
    if text.endswith(".ts.net"):
        text = text.split(".", 1)[0]
    return text


@dataclass
class TailscaleNode:
    node_id: str
    name: str
    public_key: str
    ipv4: str = ""
    ipv6: str = ""


def _match_node(device: WhitelistDevice, nodes: list[TailscaleNode], used: set[int], device_key: str) -> TailscaleNode | None:
    if device.tailscale_node_id:
        hits = [node for node in nodes if node.node_id == device.tailscale_node_id and id(node) not in used]
        if len(hits) == 1:
            return hits[0]
    key_hits = [node for node in nodes if normalize_public_key(node.public_key) == device_key and id(node) not in used]
    if len(key_hits) == 1:
        return key_hits[0]
    name = hostname_key(device.name)
    if name:
        name_hits = [node for node in nodes if hostname_key(node.name) == name and id(node) not in used]
        if len(name_hits) == 1:
            return name_hits[0]
    return None


def compare_inventory(
    authorized: list[WhitelistDevice],
    nodes: list[TailscaleNode] | None,
    *,
    source_ok: bool,
    source_error: str = "",
    suppressed: set[tuple[str, str]] | None = None,
    known_public_keys: set[str] | None = None,
) -> dict[str, Any]:
    if not source_ok or nodes is None:
        return {
            "status": UNVERIFIABLE,
            "treat_as_normal": False,
            "changes": [],
            "metadata": [],
            "detail": source_error or "无法获取 Tailscale 设备数据",
        }
    ignored: set[tuple[str, str]] = set()
    for kind, key in suppressed or set():
        try:
            ignored.add((kind, normalize_public_key(key)))
        except DerpConfigError:
            ignored.add((kind, key))
    known: set[str] = set()
    for key in known_public_keys or set():
        try:
            known.add(normalize_public_key(key))
        except DerpConfigError:
            known.add(key)
    changes: list[dict[str, Any]] = []
    metadata: list[dict[str, Any]] = []
    used: set[int] = set()
    for device in authorized:
        device_key = normalize_public_key(device.public_key)
        match = _match_node(device, nodes, used, device_key)
        if match is None:
            item = {
                "kind": "device_removed",
                "title": f"{device.name} 已不在设备数据源中",
                "match_key": device_key,
                "before": {**device.view(), "public_key": device_key},
                "after": {},
            }
            if ("device_removed", device_key) not in ignored:
                changes.append(item)
            continue
        used.add(id(match))
        match_key = normalize_public_key(match.public_key)
        if match_key == device_key:
            updated = {
                "public_key": device_key,
                "name": match.name or device.name,
                "ipv4": match.ipv4 or device.ipv4,
                "ipv6": match.ipv6 or device.ipv6,
                "tailscale_node_id": match.node_id or device.tailscale_node_id,
            }
            if any(updated[key] != getattr(device, key) for key in ("name", "ipv4", "ipv6", "tailscale_node_id")):
                metadata.append(updated)
            continue
        same_node = bool(device.tailscale_node_id and match.node_id and device.tailscale_node_id == match.node_id)
        kind = "key_rotation" if same_node or not (device.tailscale_node_id and match.node_id) else "relogin"
        title = f"{device.name} 的公钥已变化" if kind == "key_rotation" else f"{device.name} 重新登录后公钥已变化"
        if (kind, device_key) in ignored:
            continue
        changes.append(
            {
                "kind": kind,
                "title": title,
                "match_key": device_key,
                "before": {**device.view(), "public_key": device_key},
                "after": {
                    "name": match.name or device.name,
                    "public_key": match_key,
                    "fingerprint": fingerprint_public_key(match_key),
                    "ipv4": match.ipv4,
                    "ipv6": match.ipv6,
                    "tailscale_node_id": match.node_id,
                },
            }
        )
    for node in nodes:
        if id(node) in used:
            continue
        node_key = normalize_public_key(node.public_key)
        if node_key in known or ("unknown_device", node_key) in ignored:
            continue
        changes.append(
            {
                "kind": "unknown_device",
                "title": f"{node.name or short_fingerprint(fingerprint_public_key(node_key))} 尚未授权使用中继",
                "match_key": node_key,
                "before": {},
                "after": {
                    "name": node.name or short_fingerprint(fingerprint_public_key(node_key)),
                    "public_key": node_key,
                    "fingerprint": fingerprint_public_key(node_key),
                    "ipv4": node.ipv4,
                    "ipv6": node.ipv6,
                    "tailscale_node_id": node.node_id,
                },
            }
        )
    status = "pending" if changes else "normal"
    detail = f"{len(changes)} 项公钥变更等待确认" if changes else "已核对，公钥没有变化"
    return {"status": status, "treat_as_normal": status == "normal", "changes": changes, "metadata": metadata, "detail": detail}


def _addresses_from_status(payload: dict[str, Any]) -> tuple[str, str]:
    ipv4 = ""
    ipv6 = ""
    values = payload.get("TailscaleIPs") or payload.get("addresses") or []
    if isinstance(values, list):
        for item in values:
            text = str(item).split("/", 1)[0]
            try:
                address = ipaddress.ip_address(text)
            except ValueError:
                continue
            if address.version == 4 and not ipv4:
                ipv4 = str(address)
            if address.version == 6 and not ipv6:
                ipv6 = str(address)
    return ipv4, ipv6


def _node_from_status(payload: dict[str, Any]) -> TailscaleNode | None:
    raw_key = payload.get("PublicKey") or payload.get("NodeKey") or payload.get("nodeKey") or ""
    if not isinstance(raw_key, str) or not raw_key:
        return None
    public_key = normalize_public_key(raw_key)
    ipv4, ipv6 = _addresses_from_status(payload)
    name = str(payload.get("HostName") or payload.get("DNSName") or payload.get("hostname") or payload.get("name") or "")
    node_id = str(payload.get("ID") or payload.get("StableNodeID") or payload.get("nodeId") or payload.get("id") or "")
    return TailscaleNode(node_id=node_id, name=name, public_key=public_key, ipv4=ipv4, ipv6=ipv6)


def parse_tailscale_status(text: str) -> list[TailscaleNode]:
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise DerpConfigError("设备数据不是有效 JSON") from exc
    if not isinstance(payload, dict):
        raise DerpConfigError("设备数据格式无效")
    items: list[dict[str, Any]] = []
    self_node = payload.get("Self")
    if isinstance(self_node, dict):
        items.append(self_node)
    peers = payload.get("Peer")
    if isinstance(peers, dict):
        items.extend(item for item in peers.values() if isinstance(item, dict))
    elif isinstance(peers, list):
        items.extend(item for item in peers if isinstance(item, dict))
    nodes = [node for item in items if (node := _node_from_status(item)) is not None]
    if not nodes:
        raise DerpConfigError("设备数据里没有公钥，不能当作核对成功")
    return nodes


def parse_tailscale_api_devices(payload: Any) -> list[TailscaleNode]:
    devices = payload.get("devices") if isinstance(payload, dict) else payload
    if not isinstance(devices, list):
        raise DerpConfigError("设备数据格式无效")
    nodes: list[TailscaleNode] = []
    for item in devices:
        if not isinstance(item, dict):
            continue
        node = _node_from_status(item)
        if node is not None:
            if not node.name:
                node.name = str(item.get("hostname") or item.get("name") or "")
            nodes.append(node)
    if not nodes:
        raise DerpConfigError("设备数据里没有公钥，不能当作核对成功")
    return nodes


def _flag(name: str) -> str:
    # derper uses Go's single-dash flags. Two dashes still match older units.
    return rf"(?:^|[\s;])-{{1,2}}{name}"


def _flag_value(combined: str, name: str) -> str | None:
    # The value boundary stops `-verify-client-url` from consuming `-verify-client-url-fail-open`.
    match = re.search(rf"{_flag(name)}(?:=|\s+)(\S+)", combined)
    if match is None:
        return None
    return match.group(1).strip("\"'`;,")


def parse_service_config(*texts: str) -> dict[str, Any]:
    combined = "\n".join(texts)
    fail_open: bool | None = None
    fail_open_value = _flag_value(combined, "verify-client-url-fail-open")
    if "VERIFY_CLIENT_URL_FAIL_OPEN=false" in combined or fail_open_value == "false":
        fail_open = False
    if "VERIFY_CLIENT_URL_FAIL_OPEN=true" in combined or fail_open_value == "true":
        fail_open = True
    verify_url = _flag_value(combined, "verify-client-url")
    if verify_url is None:
        env_match = re.search(r"(?:^|[\s;=])VERIFY_CLIENT_URL=(\S+)", combined)
        verify_url = env_match.group(1).strip("\"'`;,") if env_match else None
    verify_clients: bool | None = None
    verify_clients_value = _flag_value(combined, "verify-clients")
    if verify_clients_value == "false":
        verify_clients = False
    elif verify_clients_value == "true" or re.search(rf"{_flag('verify-clients')}(?=\s|$)", combined):
        verify_clients = True
    return {
        "verify_client_url": verify_url,
        "fail_open": fail_open,
        "verify_clients": verify_clients,
    }


def _port_of(address: str) -> int | None:
    if address.startswith("["):
        end = address.find("]")
        if end == -1 or len(address) <= end + 2 or address[end + 1] != ":":
            return None
        number = address[end + 2 :]
    else:
        number = address.rsplit(":", 1)[-1]
    return int(number) if number.isdigit() else None


def _host_of(address: str) -> str:
    if address.startswith("["):
        end = address.find("]")
        return address[1:end] if end > 1 else address
    host, separator, _port = address.rpartition(":")
    return host if separator else address


def observed_listen_addresses(unit_text: str, verify_url: str | None, ss_text: str | None) -> list[str] | None:
    ports: set[int] = set()
    configured: list[str] = []
    for match in re.finditer(r"(?:--addr|-addr|ADMIT_LISTEN|LISTEN_ADDR)(?:=|\s+)(\[[^\]]+\]:\d+|[^\s:]+:\d+|:\d+)", unit_text):
        address = match.group(1).strip("\"'")
        port = _port_of(address if ":" in address else f"{address}:0")
        if port:
            ports.add(port)
        if address.startswith(":") or address.endswith(f":{port}") and _host_of(address) == "":
            continue
        if _host_of(address):
            configured.append(address)
    if verify_url:
        parsed = urllib.parse.urlparse(verify_url)
        if parsed.port:
            ports.add(parsed.port)
    if ss_text is None:
        return None
    found: list[str] = []
    for line in ss_text.splitlines():
        if not line.strip() or line.lower().startswith("state"):
            continue
        for token in line.split():
            port = _port_of(token)
            if port is None:
                continue
            process_match = "admission" in line.lower()
            # Once the verify URL names a port, only that socket is admission.
            # A process named admission on another port, or derper's `-a` port, is not it.
            if ports:
                if port not in ports:
                    continue
            elif not process_match:
                continue
            if token.startswith("*") or token.startswith("0.0.0.0") or token.startswith("[::]"):
                found.append(token)
            elif _host_of(token):
                found.append(token)
            break
    if not found and configured and ss_text.strip() == "":
        return None
    return found


def evaluate_security(
    *,
    admission_active: bool | None,
    listen_addresses: list[str] | None,
    fail_open: bool | None,
    whitelist_valid: bool | None,
    reject_test: str | None,
) -> dict[str, Any]:
    checks: list[dict[str, str]] = []
    if listen_addresses is None:
        listen_status, listen_detail = "unknown", "无法确认准入服务的监听地址"
    elif not listen_addresses:
        listen_status, listen_detail = "unknown", "没有读到准入服务的监听地址"
    elif all(_host_of(item) in LOOPBACK_HOSTS for item in listen_addresses):
        listen_status, listen_detail = "pass", "准入服务只监听本机"
    else:
        listen_status, listen_detail = "fail", "准入服务监听了非本机地址"
    checks.append({"key": "loopback", "label": "仅监听本机", "status": listen_status, "detail": listen_detail})

    if admission_active is False:
        closed_status, closed_detail = "fail", "准入服务没有在运行，不能确认失败连接会被拒绝"
    elif admission_active is not True:
        closed_status, closed_detail = "unknown", "无法确认准入服务是否在运行"
    elif fail_open is True:
        closed_status, closed_detail = "fail", "准入服务不可达时会放行连接"
    elif fail_open is False and reject_test == "pass":
        closed_status, closed_detail = "pass", "随机公钥被拒绝，且准入不可达时不会放行"
    elif reject_test == "fail":
        closed_status, closed_detail = "fail", "随机公钥没有被拒绝"
    elif fail_open is False:
        closed_status, closed_detail = "unknown", "已配置失败拒绝，但还没有完成随机公钥测试"
    else:
        closed_status, closed_detail = "unknown", "没有确认校验失败时会拒绝连接"
    checks.append({"key": "fail_closed", "label": "校验失败拒绝连接", "status": closed_status, "detail": closed_detail})

    if whitelist_valid is True:
        whitelist_status, whitelist_detail = "pass", "白名单可以解析，且只包含公钥"
    elif whitelist_valid is False:
        whitelist_status, whitelist_detail = "fail", "白名单无效"
    else:
        whitelist_status, whitelist_detail = "unknown", "还没有读到白名单"
    checks.append({"key": "whitelist", "label": "白名单有效", "status": whitelist_status, "detail": whitelist_detail})

    if any(item["status"] == "fail" for item in checks):
        identity = "failed"
    elif all(item["status"] == "pass" for item in checks) and reject_test == "pass":
        identity = "normal"
    else:
        identity = "unverified"
    detail = "；".join(item["detail"] for item in checks)
    return {"checks": checks, "identity_status": identity, "detail": detail}


def interpret_admission(status_code: int | None, body: str, *, expect: str) -> dict[str, Any]:
    if status_code is None:
        return {"status": "untested", "passed": False, "detail": "无法连接准入服务"}
    allowed: bool | None = None
    text = (body or "").strip()
    if text:
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict):
            if "Allow" in payload:
                allowed = bool(payload["Allow"])
            elif "allow" in payload:
                allowed = bool(payload["allow"])
    if allowed is None:
        return {"status": "fail", "passed": False, "detail": "准入服务没有返回允许或拒绝", "status_code": status_code}
    passed = (allowed is False) if expect == "reject" else (allowed is True)
    if expect == "reject":
        detail = "随机公钥被拒绝" if passed else "随机公钥被放行"
    else:
        detail = "已授权公钥被接受" if passed else "已授权公钥被拒绝"
    return {"status": "pass" if passed else "fail", "passed": passed, "allowed": allowed, "detail": detail, "status_code": status_code}


def interpret_netcheck(output: str, public_host: str, region_id: int | None) -> dict[str, Any]:
    text = (output or "").strip()
    if not text:
        return {"status": "untested", "detail": "没有拿到授权设备的中继测试结果"}
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        payload = None
    if isinstance(payload, dict) and region_id is not None:
        latencies = payload.get("RegionLatency") or payload.get("RegionV4Latency") or {}
        if isinstance(latencies, dict):
            value = latencies.get(str(region_id), latencies.get(region_id))
            if isinstance(value, (int, float)) and value > 0:
                return {"status": "normal", "detail": f"授权设备测到区域 {region_id}，延迟 {round(float(value) * 1000)} ms"}
    if public_host and public_host in text and re.search(rf"{re.escape(public_host)}.{{0,80}}\d+(?:\.\d+)?\s*ms", text, re.I):
        return {"status": "normal", "detail": "授权设备的 netcheck 测到了这台中继"}
    return {"status": "unknown", "detail": "测试结果里没有这台中继，不能视为中继通信正常"}


def port_indicator(derp_tcp: bool | None, stun_udp: bool | None) -> dict[str, Any]:
    if derp_tcp is True and stun_udp is True:
        status, detail = "reachable", "DERP 和 STUN 端口都可达"
    elif derp_tcp is False and stun_udp is False:
        status, detail = "unreachable", "DERP 和 STUN 端口都不可达"
    elif derp_tcp is None and stun_udp is None:
        status, detail = "unknown", "还没有检查端口"
    else:
        parts = []
        parts.append("DERP 端口可达" if derp_tcp else "DERP 端口不可达" if derp_tcp is False else "DERP 端口未检查")
        parts.append("STUN 端口可达" if stun_udp else "STUN 端口不可达" if stun_udp is False else "STUN 端口未检查")
        status, detail = "partial", "，".join(parts)
    return {"status": status, "derp_tcp": derp_tcp, "stun_udp": stun_udp, "detail": detail}


def redact_admission_log(text: str) -> str:
    redacted = re.sub(r"privkey:[0-9A-Za-z+/=_-]+", "[私钥已隐藏]", text or "")
    redacted = re.sub(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
        "[私钥已隐藏]",
        redacted,
        flags=re.S,
    )
    return redacted


def raw_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
