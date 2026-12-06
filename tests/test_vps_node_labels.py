import base64
import json
import subprocess
from pathlib import Path
from urllib.parse import quote, unquote

import pytest

from app.services import vps_service
from app.services.remote_scripts import rename_subscription_nodes as renamer
from app.services.remote_scripts.sing_box_plus import add_short_node_labels


def encode_vmess(data):
    return base64.b64encode(json.dumps(data, ensure_ascii=False).encode()).decode()


def decode_vmess(line):
    value = line.removeprefix("vmess://")
    return json.loads(base64.b64decode(value + "=" * (-len(value) % 4)))


@pytest.mark.parametrize(("name", "expected"), [
    ("🇺🇸US02-vless-reality-king", "🇺🇸US02-vr-443"),
    ("🇺🇸US02-vless-reality", "🇺🇸US02-vr"),
    ("🇺🇸US02-vless-reality-warp", "🇺🇸US02-vr-w"),
    ("JP-hysteria2", "JP-hy2"),
    ("JP-hysteria2-warp", "JP-hy2-w"),
    ("JP-hysteria2-obfs-warp", "JP-hy2-obfs-w"),
    ("JP-anytls", "JP-at"),
    ("JP-vmess-ws-warp", "JP-vm-w"),
    ("JP-tuic-v5", "JP-tuic"),
    ("JP-vr-443", "JP-vr-443"),
    ("JP-my-custom-node", "JP-my-custom-node"),
])
def test_short_label_preserves_region_and_is_idempotent(name, expected):
    assert renamer.short_label(name) == expected
    assert renamer.short_label(expected) == expected


@pytest.mark.parametrize("outer_encoded", [False, True])
def test_subscription_renaming_changes_only_display_names(outer_encoded):
    vmess = {
        "v": "2", "ps": "🇯🇵JP-vmess-ws", "add": "example.net",
        "port": "12345", "id": "some-id", "path": "/ws?x=1", "tls": "tls",
    }
    lines = [
        "vless://user@example.net:443?flow=vision&sni=site.example#"
        + quote("🇺🇸US02-vless-reality-king"),
        "hy2://password@example.net:1234?insecure=1#🇺🇸US02-hysteria2-warp",
        "vmess://" + encode_vmess(vmess),
        "anytls://password@example.net:5678?sni=example.net#🇺🇸US02-anytls",
        "vless://other@example.net:2000#custom-name",
    ]
    original = ("\r\n".join(lines) + "\r\n").encode()
    if outer_encoded:
        original = base64.b64encode(original) + b"\n"

    updated, changed, count = renamer.rename_content(original)
    decoded = base64.b64decode(updated) if outer_encoded else updated
    after = decoded.decode().splitlines()

    assert (changed, count) == (4, 5)
    assert [unquote(after[i].rsplit("#", 1)[1]) for i in (0, 1, 3, 4)] == [
        "🇺🇸US02-vr-443", "🇺🇸US02-hy2-w", "🇺🇸US02-at", "custom-name",
    ]
    for index in (0, 1, 3, 4):
        assert after[index].rsplit("#", 1)[0] == lines[index].rsplit("#", 1)[0]
    assert decode_vmess(after[2]) == {**vmess, "ps": "🇯🇵JP-vm"}
    assert renamer.rename_content(updated) == (updated, 0, 5)


@pytest.mark.parametrize("other_name", ["JP-vr", "JP-vless-reality"])
def test_conflicting_names_leave_original_untouched(tmp_path, other_name):
    path = tmp_path / "subscription"
    original = (
        "vless://a@example.net#JP-vless-reality\n"
        f"vless://b@example.net#{other_name}\n"
    ).encode()
    path.write_bytes(original)
    with pytest.raises(ValueError, match="重复节点名称"):
        renamer.rename_subscription(path, tmp_path / "backups")
    assert path.read_bytes() == original
    assert not (tmp_path / "backups").exists()


def test_invalid_vmess_never_changes_the_subscription(tmp_path):
    path = tmp_path / "subscription"
    original = b"vless://a@example.net#JP-vless-reality\nvmess://invalid-payload\n"
    path.write_bytes(original)
    with pytest.raises(ValueError, match="VMess 节点格式无效"):
        renamer.rename_subscription(path, tmp_path / "backups")
    assert path.read_bytes() == original
    assert not (tmp_path / "backups").exists()


def test_update_backs_up_content_and_preserves_file_mode(tmp_path):
    path = tmp_path / "subscription"
    original = b"vless://a@example.net#JP-vless-reality\n"
    path.write_bytes(original)
    path.chmod(0o644)
    result = renamer.rename_subscription(path, tmp_path / "backups")

    backup = Path(result["backup_path"])
    assert result["changed"] == result["node_count"] == 1
    assert path.read_bytes() == b"vless://a@example.net#JP-vr\n"
    assert path.stat().st_mode & 0o777 == 0o644
    assert backup.read_bytes() == original
    assert backup.stat().st_mode & 0o777 == 0o600
    assert backup.parent.stat().st_mode & 0o777 == 0o700


def test_concurrent_subscription_change_is_not_overwritten(tmp_path, monkeypatch):
    path = tmp_path / "subscription"
    original = b"vless://a@example.net#JP-vless-reality\n"
    concurrent = b"vless://b@example.net#new-node\n"
    path.write_bytes(original)
    read_bytes = Path.read_bytes
    calls = 0

    def read_with_concurrent_update(candidate):
        nonlocal calls
        if candidate == path:
            calls += 1
            if calls == 2:
                candidate.write_bytes(concurrent)
        return read_bytes(candidate)

    monkeypatch.setattr(Path, "read_bytes", read_with_concurrent_update)
    with pytest.raises(ValueError, match="已被其他操作修改"):
        renamer.rename_subscription(path, tmp_path / "backups")
    assert path.read_bytes() == concurrent
    assert not list(tmp_path.glob(".stackpilot-nodes-*"))


def test_configured_subscription_path(tmp_path):
    sb_dir = tmp_path / "sing-box"
    sub_dir = tmp_path / "www" / "sub"
    sb_dir.mkdir()
    sub_dir.mkdir(parents=True)
    (sb_dir / "env.conf").write_text("SUB_TOKEN='valid-token'\n")
    path = sub_dir / "valid-token"
    path.write_text("some subscription")
    assert renamer.subscription_path(sb_dir, tmp_path / "www") == path


def test_generated_shell_labels_match_the_subscription_migration():
    source = r'''#!/bin/bash
node_label(){ printf 'original-%s' "$1"; }
build_links(){ :; }
# ===== 入口 =====
menu
'''
    generated = add_short_node_labels(source)
    script = generated.rsplit("\n# ===== 入口 =====", 1)[0] + '''
REGION_TAG='🇺🇸US02'
for value in "$@"; do node_label "$value"; printf '\\n'; done
'''
    command = ["bash", "-s", "--", *renamer.NODE_LABELS.keys()]
    result = subprocess.run(command, input=script, text=True, capture_output=True, check=True)
    assert result.stdout.splitlines() == [
        f"🇺🇸US02-{name}" for name in renamer.NODE_LABELS.values()
    ]


def test_remote_operation_rejects_incomplete_update_results(monkeypatch):
    monkeypatch.setattr(vps_service, "_run_remote_shell", lambda *args, **kwargs: {
        "returncode": 0, "stdout": "changed=1\nnode_count=2\n", "stderr": "",
    })
    result = vps_service.run_sing_box_plus_shorten_node_names(object())
    assert result["status"] == "failed"
    assert "未返回完整" in result["error_tail"]
