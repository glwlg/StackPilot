from __future__ import annotations

import base64
import asyncio
import copy
import hashlib
import io
import json
import re
import shlex
import subprocess
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
import paramiko
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models import OpsTask, Server, utcnow
from app.services.credential_service import get_server_credential, save_server_private_key, serialize_credential_status
from app.services.ssh_client import (
    PinnedHostKeyPolicy,
    compare_host_key,
    exec_command_output,
    host_key_fingerprint as _host_key_fingerprint,
    load_private_key,
    verify_connected_host_key,
)
from app.services.remote_scripts.sing_box_plus import (
    KING_SHELL, ScriptCompatibilityError, add_king_protocol, add_short_node_labels, add_snake_site,
)
from app.services.runner_service import is_local_server


SENSITIVE_KEY_PARTS = ("token", "password", "private_key", "secret", "credential")
BOOTSTRAP_STEP_LABELS = ["生成密钥", "密码连接", "写入公钥", "免密复验", "保存记录", "确认主机指纹", "安装脚本", "安装验证"]
PROTOCOL_ENV_FLAGS = {
    "vless": "ENABLE_VLESS_REALITY",
    "vlessking": "ENABLE_VLESS_KING",
    "hysteria2": "ENABLE_HYSTERIA2",
    "shadowsocks2022": "ENABLE_SS2022",
    "shadowsocks": "ENABLE_SS",
    "tuic": "ENABLE_TUIC",
    "anytls": "ENABLE_ANYTLS",
    "vmess": "ENABLE_VMESS_WS",
    "trojan": "ENABLE_TROJAN_REALITY",
}
NODE_URI_PATTERN = re.compile(r"(?i)\b(?:vless|trojan|hysteria2|hy2|vmess|ss|ssr|tuic|anytls)://[^\s\"'<>]+")
ALL_PROTOCOL_FLAGS = [
    "ENABLE_VLESS_KING",
    "ENABLE_VLESS_REALITY",
    "ENABLE_VLESS_GRPCR",
    "ENABLE_TROJAN_REALITY",
    "ENABLE_HYSTERIA2",
    "ENABLE_VMESS_WS",
    "ENABLE_HY2_OBFS",
    "ENABLE_SS2022",
    "ENABLE_SS",
    "ENABLE_TUIC",
    "ENABLE_ANYTLS",
]
SAFE_OPERATION_TYPES = {"health", "verify-subscription", "backup", "upload-script-lint"}
HIGH_RISK_OPERATION_TYPES = {
    "install",
    "reconfigure",
    "rotate-ports",
    "update-sni",
    "update-sing-box",
    "rotate-token",
    "restart-services",
}

VPS_OPERATION_DEFINITIONS: dict[str, dict[str, Any]] = {
    "health": {
        "title": "健康检查",
        "risk_level": "low",
        "description": "检查 SSH、系统资源、Sing-Box、Nginx、证书和公共订阅状态。",
        "steps": ["连接 VPS", "读取运行状态", "验证公共订阅", "汇总风险"],
    },
    "verify-subscription": {
        "title": "验证订阅",
        "risk_level": "low",
        "description": "按公开订阅入口拉取 artifact，检查节点数、节点地址和屏蔽域名引用。",
        "steps": ["读取订阅入口", "拉取公共订阅", "解码节点", "检查风险引用"],
    },
    "backup": {
        "title": "备份配置",
        "risk_level": "medium",
        "description": "在 VPS 上打包现有服务和入口配置。",
        "steps": ["连接 VPS", "收集配置文件", "生成备份包", "返回备份路径"],
    },
    "upload-script-lint": {
        "title": "脚本上传预检",
        "risk_level": "low",
        "description": "检查本地 Sing-Box-Plus 运维脚本是否可用，不上传、不改远端文件。",
        "steps": ["定位脚本", "检查命令入口", "检查清单结构"],
    },
    "update-website": {
        "title": "更新静态网站",
        "risk_level": "medium",
        "description": "更新内置静态网站，提供动态场景和贪吃蛇游戏。",
        "steps": ["检查网站", "备份首页", "更新游戏", "检查文件"],
    },
    "shorten-node-names": {
        "title": "更新节点名称",
        "risk_level": "medium",
        "description": "将订阅中的节点名称改为缩写。",
        "steps": ["检查订阅", "备份订阅", "更新名称"],
    },
    "install": {
        "title": "安装 Sing-Box-Plus",
        "risk_level": "high",
        "description": "安装核心服务、写入配置并启动入口服务。",
        "steps": ["预检环境", "备份现有配置", "上传脚本", "执行安装", "验证订阅"],
    },
    "reconfigure": {
        "title": "重新配置",
        "risk_level": "high",
        "description": "修改协议、端口、SNI 或入口配置。",
        "steps": ["预检当前配置", "备份配置", "写入新配置", "重载服务", "验证入口"],
    },
    "rotate-ports": {
        "title": "轮换端口",
        "risk_level": "high",
        "description": "替换代理入站端口并更新订阅 artifact。",
        "steps": ["检查端口", "备份配置", "更新端口", "重载服务", "验证订阅"],
    },
    "update-sni": {
        "title": "更新 SNI",
        "risk_level": "high",
        "description": "更新 Reality SNI、重载服务并验证配置与订阅。",
        "steps": ["检查 SNI", "备份配置", "更新配置", "重载服务", "验证配置和订阅"],
    },
    "update-sing-box": {
        "title": "更新 Sing-Box",
        "risk_level": "high",
        "description": "更新到最新稳定版，检查现有配置、备份程序并验证服务状态。",
        "steps": ["检查当前版本", "下载并校验", "验证现有配置", "备份程序和配置", "更新并重启", "验证运行状态"],
    },
    "rotate-token": {
        "title": "轮换订阅 Token",
        "risk_level": "high",
        "description": "替换订阅 token 并重新生成订阅入口。",
        "steps": ["生成新 token", "备份配置", "写入 token", "重载订阅服务", "验证新入口"],
    },
    "restart-services": {
        "title": "重启服务",
        "risk_level": "high",
        "description": "重启 Sing-Box 或 Nginx。",
        "steps": ["确认目标服务", "记录当前状态", "重启服务", "检查状态", "验证入口"],
    },
}


def serialize_server(server: Server) -> dict[str, Any]:
    scrub_server_secrets(server)
    certificate_status = "unchecked"
    if server.certificate_days is not None:
        if server.certificate_days <= 0:
            certificate_status = "failed"
        elif server.certificate_days <= 14:
            certificate_status = "warning"
        else:
            certificate_status = "available"
    subscription_url_masked = subscription_display_url(server)
    return {
        "id": server.id,
        "name": server.name,
        "host": server.host,
        "port": server.port,
        "auth_type": server.auth_type,
        "ssh_user": server.ssh_user,
        "provider": server.provider,
        "region": server.region,
        "environment": server.environment,
        "status": server.status,
        "ssh_status": server.ssh_status,
        "ssh_latency_ms": server.ssh_latency_ms,
        "sing_box_status": server.sing_box_status,
        "sing_box_version": server.sing_box_version,
        "nginx_status": server.nginx_status,
        "nginx_version": server.nginx_version,
        "certificate_days": server.certificate_days,
        "certificate_status": certificate_status,
        "load_15m": server.load_15m,
        "memory_percent": server.memory_percent,
        "disk_percent": server.disk_percent,
        "subscription_total": server.subscription_total,
        "subscription_healthy": server.subscription_healthy,
        "subscription_status": server.subscription_status,
        "public_endpoint": server.public_endpoint,
        "subscription_url": subscription_url_masked,
        "subscription_url_masked": subscription_url_masked,
        "subscription_domain": server.subscription_domain,
        "subscription_scheme": getattr(server, "subscription_scheme", None),
        "expected_node_host": getattr(server, "expected_node_host", None),
        "sni": server.sni,
        "rathole_endpoint": server.rathole_endpoint,
        "tunnel_mode": server.tunnel_mode,
        "notes": server.notes,
        "install_config": scrub_sensitive_payload(server.install_config or {}),
        "os": server.os,
        "arch": server.arch,
        "tags": server.tags,
        "last_checked_at": server.last_checked_at,
        "created_at": server.created_at,
        "updated_at": server.updated_at,
    }


class VpsBootstrapError(Exception):
    def __init__(self, message: str, *, steps: list[dict[str, Any]] | None = None, status_code: int = 409):
        self.message = message
        self.steps = steps or []
        self.status_code = status_code
        super().__init__(message)

    def detail(self) -> dict[str, Any]:
        return {"message": self.message, "steps": scrub_sensitive_payload(self.steps)}


class VpsSubscriptionUrlError(Exception):
    def __init__(self, message: str, *, status_code: int = 409):
        self.message = message
        self.status_code = status_code
        super().__init__(message)


async def bootstrap_vps_server(session: AsyncSession, payload: dict[str, Any]) -> dict[str, Any]:
    normalized = normalize_bootstrap_payload(payload)
    password = str(payload.get("password") or "")
    secrets = [password]
    remote_result = await asyncio.to_thread(_configure_vps_access_with_password, normalized, password)
    private_key = str(remote_result.pop("private_key", "") or "")
    host_key_fingerprint = str(remote_result.pop("host_key_fingerprint", "") or "")
    password = ""

    server = await find_bootstrap_server(
        session,
        host=normalized["host"],
        port=normalized["port"],
        ssh_user=normalized["ssh_user"],
    )
    created = server is None
    if server is None:
        server = Server(
            name=normalized["name"],
            host=normalized["host"],
            port=normalized["port"],
            auth_type="ssh-key",
            ssh_user=normalized["ssh_user"],
            provider=normalized["provider"],
            region=normalized["region"],
            environment=normalized["environment"],
            tags=normalized["tags"],
            install_config={},
        )
        session.add(server)

    _apply_bootstrap_server_metadata(server, normalized)
    probe_result = remote_result.get("probe_result")
    if isinstance(probe_result, dict):
        apply_probe_result(server, probe_result)
    scrub_server_secrets(server)
    await session.flush()
    await session.refresh(server)
    credential_status: dict[str, object] | None = None
    previous_credential = await get_server_credential(session, server.id, required=False)
    previous_fingerprint = (previous_credential.host_key_fingerprint or "") if previous_credential else ""
    if private_key:
        credential = await save_server_private_key(
            session,
            server,
            username=server.ssh_user,
            private_key=private_key,
            host_key_fingerprint=host_key_fingerprint or None,
            trust_host_key=False,
        )
        credential_status = serialize_credential_status(credential)

    steps = [*remote_result["steps"], _operation_step("保存记录", "done", "VPS 记录已创建" if created else "VPS 记录已更新")]
    host_key_probe = {
        "fingerprint": host_key_fingerprint,
        "previous_fingerprint": previous_fingerprint,
        "changed": bool(previous_fingerprint and previous_fingerprint != host_key_fingerprint),
    }
    status_value = "waiting_confirmation" if host_key_fingerprint and credential_status else "failed"
    risk_level = "high" if normalized["run_install"] else "medium"
    steps.append(
        _operation_step(
            "确认主机指纹",
            "waiting_confirmation" if status_value == "waiting_confirmation" else "failed",
            "请核对服务器主机指纹" if status_value == "waiting_confirmation" else "未获取到服务器主机指纹",
        )
    )
    if normalized["run_install"]:
        steps.extend(
            [
                _operation_step("安装脚本", "pending", "确认主机指纹后继续安装"),
                _operation_step("安装验证", "pending", "安装完成后验证"),
            ]
        )
    confirmations = [
        {
            "title": "确认 SSH 主机指纹",
            "message": f"请核对 {server.name} 的服务器主机指纹。",
            "status": "waiting_confirmation",
            "action": {"operation_type": "bootstrap_confirm_host_key", "server_id": server.id},
        }
    ] if status_value == "waiting_confirmation" else []

    plan_labels = BOOTSTRAP_STEP_LABELS if normalized["run_install"] else BOOTSTRAP_STEP_LABELS[:-2]
    plan = [_operation_step(label, "pending") for label in plan_labels]
    task = OpsTask(
        server_id=server.id,
        source="vps",
        title=f"一键接入 · {server.name}",
        task_type="vps_bootstrap",
        status=status_value,
        risk_level=risk_level,
        plan=plan,
        steps=scrub_known_secrets(steps, secrets),
        confirmations=scrub_known_secrets(confirmations, secrets),
        result=scrub_known_secrets(
            {
                "summary": _bootstrap_summary(status_value, normalized["run_install"]),
                "created": created,
                "host": normalized["host"],
                "port": normalized["port"],
                "ssh_user": normalized["ssh_user"],
                "key_fingerprint": remote_result["key"]["fingerprint"],
                "credential_status": credential_status,
                "host_key_probe": host_key_probe,
                "ssh_key_fingerprint": credential_status.get("fingerprint") if credential_status else None,
                "run_install": normalized["run_install"],
                "confirm_install": normalized["confirm_install"],
                "install_config": normalized["config"],
                "install": None,
                "next_step": _bootstrap_next_step(status_value, normalized["run_install"], normalized["confirm_install"]),
            },
            secrets,
        ),
    )
    session.add(task)
    await session.flush()
    await session.refresh(task)
    await session.refresh(server)

    response = {
        "status": status_value,
        "created": created,
        "server": serialize_server(server),
        "operation": serialize_bootstrap_operation(task),
        "steps": steps,
        "key": remote_result["key"],
        "credential_status": credential_status,
        "host_key_probe": host_key_probe,
        "install": None,
    }
    return scrub_known_secrets(response, secrets)


async def find_bootstrap_server(session: AsyncSession, *, host: str, port: int, ssh_user: str) -> Server | None:
    return (
        await session.execute(
            select(Server)
            .where(
                Server.host == host,
                Server.port == port,
                Server.ssh_user == ssh_user,
                Server.auth_type == "ssh-key",
            )
            .order_by(Server.id)
            .limit(1)
        )
    ).scalars().first()


def serialize_bootstrap_operation(task: OpsTask) -> dict[str, Any]:
    return {
        "id": task.id,
        "server_id": task.server_id,
        "title": task.title,
        "task_type": task.task_type,
        "status": task.status,
        "risk_level": task.risk_level,
        "plan": task.plan,
        "steps": task.steps,
        "confirmations": task.confirmations,
        "result": task.result,
        "created_at": task.created_at,
        "updated_at": task.updated_at,
    }


def normalize_bootstrap_payload(payload: dict[str, Any]) -> dict[str, Any]:
    name = str(payload.get("name") or "").strip()
    host = str(payload.get("host") or "").strip()
    ssh_user = str(payload.get("ssh_user") or "root").strip() or "root"
    if not name:
        raise VpsBootstrapError("VPS 名称不能为空", status_code=400)
    if not host:
        raise VpsBootstrapError("VPS IP 或主机名不能为空", status_code=400)
    port = int(payload.get("port") or 22)
    if port < 1 or port > 65535:
        raise VpsBootstrapError("SSH 端口必须在 1 到 65535 之间", status_code=400)
    password = str(payload.get("password") or "")
    if not password:
        raise VpsBootstrapError("一次性密码不能为空", status_code=400)
    config = clean_bootstrap_install_config(payload.get("config") if isinstance(payload.get("config"), dict) else {})
    if payload.get("run_install"):
        try:
            validate_king_config(config)
        except ValueError as exc:
            raise VpsBootstrapError(str(exc), status_code=400) from exc
    tags = _clean_bootstrap_tags(payload.get("tags") if isinstance(payload.get("tags"), list) else [])
    return {
        "name": name,
        "host": host,
        "port": port,
        "ssh_user": ssh_user,
        "provider": _empty_to_none(payload.get("provider")),
        "region": _empty_to_none(payload.get("region")),
        "environment": str(payload.get("environment") or "prod").strip() or "prod",
        "tags": tags,
        "config": config,
        "run_install": bool(payload.get("run_install")),
        "confirm_install": bool(payload.get("confirm_install")),
    }


def clean_bootstrap_install_config(config: dict[str, Any]) -> dict[str, Any]:
    allowed = {
        "node_name",
        "region_label",
        "sni",
        "protocols",
        "warp_enabled",
        "web_entry",
        "subscription_domain",
        "subscription_scheme",
        "expected_node_host",
        "blocked_domains",
        "template",
    }
    cleaned = {key: value for key, value in dict(config).items() if key in allowed}
    protocols = cleaned.get("protocols")
    if isinstance(protocols, list):
        cleaned["protocols"] = [str(item)[:40] for item in protocols if str(item).strip()]
    elif protocols is not None:
        cleaned["protocols"] = [str(protocols)[:40]]
    blocked_domains = cleaned.get("blocked_domains")
    if isinstance(blocked_domains, list):
        cleaned["blocked_domains"] = [str(item)[:255] for item in blocked_domains if str(item).strip()]
    elif blocked_domains:
        cleaned["blocked_domains"] = [str(blocked_domains)[:255]]
    return scrub_sensitive_payload(cleaned)


def generate_bootstrap_keypair() -> dict[str, str]:
    key = paramiko.RSAKey.generate(bits=3072)
    private_buffer = io.StringIO()
    key.write_private_key(private_buffer)
    private_key = private_buffer.getvalue().strip()
    public_key = f"{key.get_name()} {key.get_base64()} stackpilot-vps"
    return {
        "public_key": public_key,
        "private_key": private_key,
        "public_key_path": "",
        "fingerprint": public_key_fingerprint(public_key),
    }


def public_key_fingerprint(public_key: str) -> str:
    parts = public_key.split()
    if len(parts) < 2:
        return "SHA256:unknown"
    try:
        blob = base64.b64decode(parts[1].encode("ascii") + b"=" * ((4 - len(parts[1]) % 4) % 4))
    except Exception:
        return "SHA256:unknown"
    return "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode("ascii").rstrip("=")


def _configure_vps_access_with_password(payload: dict[str, Any], password: str) -> dict[str, Any]:
    steps: list[dict[str, Any]] = []
    try:
        key = generate_bootstrap_keypair()
        private_key = key["private_key"]
        steps.append(_operation_step("生成密钥", "done", f"专用公钥已准备：{key['fingerprint']}"))
        client = _password_ssh_client(payload, password)
        host_key_fingerprint = _client_host_key_fingerprint(client)
        host_key = _client_host_key(client)
        steps.append(_operation_step("密码连接", "done", f"{payload['ssh_user']}@{payload['host']}:{payload['port']} 已连接"))
        try:
            write_result = _write_remote_authorized_key(client, key["public_key"])
            steps.append(_operation_step("写入公钥", "done", write_result))
        finally:
            client.close()
        probe = _probe_bootstrap_private_key(payload, private_key, host_key)
        if probe.get("status") != "available":
            steps.append(_operation_step("免密复验", "failed", str(probe.get("summary") or "免密 SSH 未通过")))
            raise VpsBootstrapError("免密 SSH 复验失败", steps=scrub_sensitive_payload(steps))
        steps.append(_operation_step("免密复验", "done", str(probe.get("summary") or "免密 SSH 已可用")))
        return {
            "steps": steps,
            "key": {"fingerprint": key["fingerprint"], "public_key_path": key["public_key_path"]},
            "private_key": private_key,
            "host_key_fingerprint": host_key_fingerprint,
            "probe_result": probe,
        }
    except VpsBootstrapError as exc:
        if not exc.steps:
            exc.steps = steps
        exc.steps = scrub_known_secrets(exc.steps, [password])
        exc.message = scrub_known_secrets(exc.message, [password])
        raise
    except Exception as exc:
        steps.append(_operation_step("密码连接", "failed", _bootstrap_exception_message(exc)))
        raise VpsBootstrapError("VPS 接入失败", steps=scrub_known_secrets(steps, [password])) from exc


def _password_ssh_client(payload: dict[str, Any], password: str) -> paramiko.SSHClient:
    client = paramiko.SSHClient()
    client.load_system_host_keys()
    client.set_missing_host_key_policy(_CollectHostKeyPolicy())
    try:
        client.connect(
            hostname=payload["host"],
            port=payload["port"],
            username=payload["ssh_user"],
            password=password,
            timeout=12,
            banner_timeout=12,
            auth_timeout=12,
            look_for_keys=False,
            allow_agent=False,
        )
    except paramiko.AuthenticationException as exc:
        raise VpsBootstrapError("SSH 密码认证失败", steps=[_operation_step("密码连接", "failed", "请检查一次性密码和 SSH 用户")]) from exc
    except (paramiko.SSHException, OSError) as exc:
        raise VpsBootstrapError("SSH 连接失败", steps=[_operation_step("密码连接", "failed", _bootstrap_exception_message(exc))]) from exc
    return client


class _CollectHostKeyPolicy(paramiko.MissingHostKeyPolicy):
    def missing_host_key(self, client: paramiko.SSHClient, hostname: str, key: paramiko.PKey) -> None:
        client.get_host_keys().add(hostname, key.get_name(), key)


def _write_remote_authorized_key(client: paramiko.SSHClient, public_key: str) -> str:
    quoted_key = shlex.quote(public_key)
    script = f"""
set -eu
KEY={quoted_key}
USER_NAME="$(id -un 2>/dev/null || true)"
HOME_DIR="$(getent passwd "$USER_NAME" 2>/dev/null | cut -d: -f6 || true)"
[ -n "$HOME_DIR" ] || HOME_DIR="${{HOME:-}}"
[ -n "$HOME_DIR" ] || HOME_DIR="$(pwd)"
SSH_DIR="$HOME_DIR/.ssh"
AUTH_KEYS="$SSH_DIR/authorized_keys"
mkdir -p "$SSH_DIR"
chmod 700 "$SSH_DIR"
touch "$AUTH_KEYS"
chmod 600 "$AUTH_KEYS"
if grep -qxF "$KEY" "$AUTH_KEYS" 2>/dev/null; then
  printf 'authorized_keys=present\\n'
else
  printf '%s\\n' "$KEY" >> "$AUTH_KEYS"
  printf 'authorized_keys=added\\n'
fi
"""
    exit_status, out, err = exec_command_output(client, script, timeout=20)
    if exit_status != 0:
        raise VpsBootstrapError(
            "写入 authorized_keys 失败",
            steps=[_operation_step("写入公钥", "failed", redact_text(err or out or f"远端命令退出 {exit_status}"))],
        )
    detail = _parse_detection_output(out).get("authorized_keys", "added")
    return "公钥已存在" if detail == "present" else "公钥已写入 authorized_keys"


def _client_host_key_fingerprint(client: paramiko.SSHClient) -> str:
    key = _client_host_key(client)
    return _host_key_fingerprint(key)


def _client_host_key(client: paramiko.SSHClient) -> paramiko.PKey | None:
    transport = client.get_transport()
    return transport.get_remote_server_key() if transport else None


def _probe_bootstrap_private_key(payload: dict[str, Any], private_key: str, host_key: paramiko.PKey | None) -> dict[str, Any]:
    started = time.perf_counter()
    client = paramiko.SSHClient()
    if host_key is not None:
        host = payload["host"] if int(payload["port"]) == 22 else f'[{payload["host"]}]:{payload["port"]}'
        client.get_host_keys().add(host, host_key.get_name(), host_key)
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    try:
        client.connect(
            hostname=payload["host"],
            port=payload["port"],
            username=payload["ssh_user"],
            pkey=load_private_key(private_key),
            timeout=12,
            banner_timeout=12,
            auth_timeout=12,
            look_for_keys=False,
            allow_agent=False,
        )
        exit_status, out, err = exec_command_output(client, "printf 'ok\\n'", timeout=10)
    except (paramiko.AuthenticationException, paramiko.SSHException, OSError, TimeoutError, ValueError) as exc:
        return {"status": "unavailable", "latency_ms": None, "summary": _bootstrap_exception_message(exc), "checked_at": utcnow(), "detected": {}}
    finally:
        client.close()
    latency = max(1, round((time.perf_counter() - started) * 1000))
    if exit_status != 0:
        return {
            "status": "unavailable",
            "latency_ms": latency,
            "summary": redact_text(err or out or f"远端命令退出 {exit_status}"),
            "checked_at": utcnow(),
            "detected": {},
        }
    return {"status": "available", "latency_ms": latency, "summary": f"免密 SSH 检查完成，耗时 {latency} ms", "checked_at": utcnow(), "detected": {}}


def run_sing_box_plus_install(server: Any, config: dict[str, Any]) -> dict[str, Any]:
    try:
        env = build_sing_box_plus_install_env(config, getattr(server, "name", "VPS"))
        source = resolve_sing_box_plus_script_path().read_text(encoding="utf-8")
        script = build_sing_box_plus_noninteractive_script(source, env)
    except (OSError, VpsBootstrapError, ValueError) as exc:
        return {
            "status": "failed",
            "steps": [
                _operation_step("安装脚本", "failed", str(exc)),
                _operation_step("安装验证", "pending", "安装未执行"),
            ],
        }
    encoded = base64.b64encode(script.encode("utf-8")).decode("ascii")
    remote_script = f"""
set -eu
if ! command -v iptables >/dev/null 2>&1; then
  if command -v apt-get >/dev/null 2>&1; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update
    apt-get install -y iptables
  elif command -v dnf >/dev/null 2>&1; then
    dnf install -y iptables
  elif command -v yum >/dev/null 2>&1; then
    yum install -y iptables
  else
    echo "未检测到 iptables，且当前系统不支持自动安装" >&2
    exit 1
  fi
fi
work_dir="/tmp/stackpilot-sing-box-plus"
script_path="$work_dir/sing-box-plus.sh"
mkdir -p "$work_dir"
printf '%s' {shlex.quote(encoded)} | base64 -d > "$script_path"
chmod 700 "$script_path"
bash "$script_path"
"""
    output = _run_remote_shell(server, remote_script, timeout=1800)
    steps: list[dict[str, Any]] = []
    if output["returncode"] != 0:
        error_tail = _tail_text(output["stderr"] or output["stdout"] or "远端安装失败")
        steps.append(_operation_step("安装脚本", "failed", error_tail))
        steps.append(_operation_step("安装验证", "pending", "安装未完成"))
        return {"status": "failed", "steps": steps, "error_tail": error_tail}
    steps.append(_operation_step("安装脚本", "done", "Sing-Box-Plus 安装脚本已执行"))
    probe = detect_server_state(server)
    probe_ok = probe.get("status") == "available"
    steps.append(_operation_step("安装验证", "done" if probe_ok else "failed", str(probe.get("summary") or "安装后检测完成")))
    return {"status": "success" if probe_ok else "failed", "steps": steps, "probe_result": probe}


def run_sing_box_plus_rotate_ports(server: Any) -> dict[str, Any]:
    steps: list[dict[str, Any]] = []
    backup = _run_remote_shell(server, _backup_script(), timeout=40)
    if backup["returncode"] != 0:
        error_tail = _tail_text(backup["stderr"] or backup["stdout"] or "远端备份失败")
        return {
            "status": "failed",
            "steps": [
                _operation_step("检查端口", "failed", error_tail),
                _operation_step("备份配置", "pending", "备份未执行"),
                _operation_step("更新端口", "pending", "端口未改动"),
                _operation_step("重载服务", "pending", "服务未重载"),
                _operation_step("验证订阅", "pending", "订阅未验证"),
            ],
            "error_tail": error_tail,
        }
    backup_path = _parse_detection_output(backup["stdout"]).get("backup_path", "")

    try:
        source = resolve_sing_box_plus_script_path().read_text(encoding="utf-8")
        script = build_sing_box_plus_rotate_ports_script(source)
    except (FileNotFoundError, VpsBootstrapError) as exc:
        error_tail = redact_text(str(exc))
        return {
            "status": "failed",
            "steps": [
                _operation_step("检查端口", "done", "免密 SSH 可用"),
                _operation_step("备份配置", "done", backup_path or "已生成远端备份"),
                _operation_step("更新端口", "failed", error_tail),
                _operation_step("重载服务", "pending", "服务未重载"),
                _operation_step("验证订阅", "pending", "订阅未验证"),
            ],
            "backup_path": backup_path,
            "error_tail": error_tail,
        }

    encoded = base64.b64encode(script.encode("utf-8")).decode("ascii")
    remote_script = f"""
set -eu
work_dir="/tmp/stackpilot-sing-box-plus"
script_path="$work_dir/sing-box-plus.sh"
mkdir -p "$work_dir"
printf '%s' {shlex.quote(encoded)} | base64 -d > "$script_path"
chmod 700 "$script_path"
bash "$script_path"
"""
    output = _run_remote_shell(server, remote_script, timeout=900)
    if output["returncode"] != 0:
        error_tail = _tail_text(output["stderr"] or output["stdout"] or "远端换端口失败")
        return {
            "status": "failed",
            "steps": [
                _operation_step("检查端口", "done", "免密 SSH 可用"),
                _operation_step("备份配置", "done", backup_path or "已生成远端备份"),
                _operation_step("更新端口", "failed", error_tail),
                _operation_step("重载服务", "pending", "服务未确认"),
                _operation_step("验证订阅", "pending", "订阅未验证"),
            ],
            "backup_path": backup_path,
            "error_tail": error_tail,
        }

    probe = detect_server_state(server)
    probe_ok = _probe_success(probe)
    probe_status = "done" if probe_ok else "failed" if probe.get("status") == "unavailable" else "warning"
    steps.extend(
        [
            _operation_step("检查端口", "done", "免密 SSH 可用"),
            _operation_step("备份配置", "done", backup_path or "已生成远端备份"),
            _operation_step("更新端口", "done", "Sing-Box-Plus 已重新分配端口"),
            _operation_step("重载服务", "done", "Sing-Box 已重载"),
            _operation_step("验证订阅", probe_status, _health_summary(probe)),
        ]
    )
    status_value = "success" if _operation_steps_ok(steps) else "failed" if any(item["status"] == "failed" for item in steps) else "warning"
    return {"status": status_value, "steps": steps, "backup_path": backup_path, "probe_result": probe}


def build_sing_box_plus_install_env(config: dict[str, Any], name: str) -> dict[str, str]:
    validate_king_config(config)
    protocols = _selected_protocols(config.get("protocols"))
    selected_flags = {PROTOCOL_ENV_FLAGS[item] for item in protocols if item in PROTOCOL_ENV_FLAGS}
    if not selected_flags:
        selected_flags = {"ENABLE_VLESS_REALITY"}
    web_entry = str(config.get("web_entry") or "built-in")
    web_domain = "" if web_entry == "disabled" else str(config.get("subscription_domain") or "").strip()
    if "vlessking" in protocols:
        web_domain = normalize_reality_sni(web_domain)
    env = {flag: "false" for flag in ALL_PROTOCOL_FLAGS}
    for flag in selected_flags:
        env[flag] = "true"
    env.update(
        {
            "REALITY_SERVER": str(config.get("sni") or "www.tesla.com").strip() or "www.tesla.com",
            "REGION_TAG": str(config.get("region_label") or name).strip() or name,
            "WEB_DOMAIN": web_domain,
            "ENABLE_WARP": "true" if _truthy_config(config.get("warp_enabled")) else "false",
        }
    )
    return env


def validate_king_config(config: dict[str, Any]) -> None:
    if "vlessking" not in _selected_protocols(config.get("protocols")):
        return
    if str(config.get("web_entry") or "built-in") == "disabled":
        raise ValueError("VR 443 需要启用 Web 入口并填写订阅域名")
    try:
        normalize_reality_sni(config.get("subscription_domain"))
    except ValueError as exc:
        raise ValueError("VR 443 需要有效的订阅域名，不能包含协议、端口或路径") from exc
    if str(config.get("subscription_scheme") or "").strip().lower() == "http":
        raise ValueError("VR 443 需要使用 HTTPS 订阅")


def _adapt_sing_box_plus_script(source: str, *, required: bool = False, site: bool = False) -> tuple[str, bool]:
    # Minimal test scripts and other non-installation scripts do not contain the upstream generator.
    if "write_config(){" not in source and not required:
        return source, False
    try:
        adapted = add_short_node_labels(add_king_protocol(source))
        if site:
            adapted = add_snake_site(adapted)
        return adapted, True
    except ScriptCompatibilityError as exc:
        raise VpsBootstrapError(str(exc)) from exc


def build_sing_box_plus_noninteractive_script(source: str, env: dict[str, str]) -> str:
    normalized = source.replace("\r\n", "\n").replace("\r", "\n")
    normalized, adapted = _adapt_sing_box_plus_script(
        normalized, required=env.get("ENABLE_VLESS_KING") == "true", site=True,
    )
    protocol_lines = [f"export {flag}=false" for flag in ALL_PROTOCOL_FLAGS]
    protocol_lines.extend(f"export {flag}=true" for flag in ALL_PROTOCOL_FLAGS if env.get(flag) == "true")
    other_lines = [
        f"export REALITY_SERVER={shlex.quote(env['REALITY_SERVER'])}",
        f"export REGION_TAG={shlex.quote(env['REGION_TAG'])}",
        f"export WEB_DOMAIN={shlex.quote(env['WEB_DOMAIN'])}",
        f"export ENABLE_WARP={shlex.quote(env['ENABLE_WARP'])}",
    ]
    entry = "\n".join(
        [
            "# ===== StackPilot 非交互入口 =====",
            "load_env || true",
            *protocol_lines,
            *other_lines,
            *([KING_SHELL, "stackpilot_king_preflight"] if adapted else []),
            "ensure_any_protocol_enabled",
            "save_env || true",
            *(['if flag_enabled "$ENABLE_VLESS_KING"; then stackpilot_king_deploy; else deploy_native; fi']
              if adapted else ["deploy_native"]),
        ]
    )
    rewritten = re.sub(r"\n# ===== 入口 =====\s*\nmenu\s*$", "\n" + entry + "\n", normalized)
    if rewritten == normalized:
        raise VpsBootstrapError("Sing-Box-Plus 脚本入口未匹配，已停止安装")
    return rewritten


def build_sing_box_plus_rotate_ports_script(source: str) -> str:
    normalized = source.replace("\r\n", "\n").replace("\r", "\n")
    normalized, adapted = _adapt_sing_box_plus_script(normalized)
    entry = "\n".join(
        [
            "# ===== StackPilot 非交互入口 =====",
            *([] if adapted else [
                'if grep -q "^ENABLE_VLESS_KING=true$" "${SB_DIR:-/opt/sing-box}/env.conf" 2>/dev/null; then',
                '  echo "当前脚本不支持 VR 443，已停止轮换端口" >&2; exit 1',
                "fi",
            ]),
            "if ensure_installed_or_hint; then",
            "  rotate_ports",
            "else",
            "  exit 1",
            "fi",
        ]
    )
    rewritten = re.sub(r"\n# ===== 入口 =====\s*\nmenu\s*$", "\n" + entry + "\n", normalized)
    if rewritten == normalized:
        raise VpsBootstrapError("Sing-Box-Plus 脚本入口未匹配，已停止换端口")
    if "rotate_ports" not in normalized:
        raise VpsBootstrapError("Sing-Box-Plus 脚本缺少 rotate_ports")
    return rewritten


def build_sing_box_plus_update_website_script(source: str) -> str:
    normalized = source.replace("\r\n", "\n").replace("\r", "\n")
    try:
        normalized = add_snake_site(normalized)
    except ScriptCompatibilityError as exc:
        raise VpsBootstrapError(str(exc)) from exc
    entry = r'''
# ===== StackPilot 网站更新入口 =====
load_env || true
[[ -n "${WEB_DOMAIN:-}" && -f "$WEB_ROOT/index.html" ]] || {
  echo "未找到已配置的静态网站" >&2; exit 1;
}
grep -Eq '<title>(Nova Grid|Framehouse)' "$WEB_ROOT/index.html" || {
  echo "未识别的静态网站首页，已停止更新" >&2; exit 1;
}
mkdir -p "$BACKUP_DIR"
backup_dir="$(mktemp -d "$BACKUP_DIR/website.XXXXXXXX")"
cp -a "$WEB_ROOT/index.html" "$backup_dir/index.html"
for asset in snake.css snake.js framehouse.css scenes.js; do
  [[ ! -f "$WEB_ROOT/assets/$asset" ]] || cp -a "$WEB_ROOT/assets/$asset" "$backup_dir/$asset"
done
stackpilot_install_site
grep -q 'id="snake-canvas"' "$WEB_ROOT/index.html"
[[ -s "$WEB_ROOT/assets/snake.css" && -s "$WEB_ROOT/assets/snake.js" && -s "$WEB_ROOT/assets/scenes.js" ]]
printf 'website_backup=%s\n' "$backup_dir"
'''
    rewritten, count = re.subn(r"\n# ===== 入口 =====\s*\nmenu\s*$", lambda _: "\n" + entry, normalized)
    if count != 1:
        raise VpsBootstrapError("Sing-Box-Plus 脚本入口未匹配，已停止更新网站")
    return rewritten


def run_sing_box_plus_update_website(server: Any) -> dict[str, Any]:
    try:
        source = resolve_sing_box_plus_script_path().read_text(encoding="utf-8")
        script = build_sing_box_plus_update_website_script(source)
    except (OSError, VpsBootstrapError) as exc:
        return {"status": "failed", "steps": [_operation_step("检查网站", "failed", str(exc))], "error_tail": str(exc)}
    encoded = base64.b64encode(script.encode()).decode("ascii")
    remote_script = f"""
set -eu
work_dir="$(mktemp -d /tmp/stackpilot-website.XXXXXX)"
trap 'rm -rf "$work_dir"' EXIT
printf '%s' {shlex.quote(encoded)} | base64 -d > "$work_dir/update-website.sh"
bash "$work_dir/update-website.sh"
"""
    output = _run_remote_shell(server, remote_script, timeout=120)
    if output["returncode"] != 0:
        error = _tail_text(output["stderr"] or output["stdout"] or "更新网站失败")
        return {"status": "failed", "steps": [_operation_step("更新网站", "failed", error)], "error_tail": error}
    backup_path = _parse_detection_output(output["stdout"]).get("website_backup", "")
    return {
        "status": "success",
        "steps": [
            _operation_step("检查网站", "done", "已找到内置静态网站"),
            _operation_step("备份首页", "done", backup_path),
            _operation_step("更新游戏", "done", "动态场景和贪吃蛇游戏已添加"),
            _operation_step("检查文件", "done", "首页和游戏文件已就绪"),
        ],
        "backup_path": backup_path,
    }


def run_sing_box_plus_shorten_node_names(server: Any) -> dict[str, Any]:
    try:
        source = (Path(__file__).parent / "remote_scripts" / "rename_subscription_nodes.py").read_text(encoding="utf-8")
    except OSError as exc:
        error = _tail_text(str(exc))
        return {"status": "failed", "steps": [_operation_step("检查订阅", "failed", error)], "error_tail": error}
    remote_script = f"""set -eu
if [ "$(id -u)" -eq 0 ]; then
  stackpilot_python=python3
elif sudo -n true 2>/dev/null; then
  stackpilot_python="sudo -n python3"
else
  echo "更新订阅需要 root 或免密 sudo 权限" >&2
  exit 1
fi
$stackpilot_python - <<'STACKPILOT_NODE_NAMES'
{source}
STACKPILOT_NODE_NAMES
"""
    output = _run_remote_shell(server, remote_script, timeout=60)
    if output["returncode"] != 0:
        error = _tail_text(output["stderr"] or output["stdout"] or "更新节点名称失败")
        return {"status": "failed", "steps": [_operation_step("更新名称", "failed", error)], "error_tail": error}
    result = _parse_detection_output(output["stdout"])
    changed = _int_or_none(result.get("changed"))
    count = _int_or_none(result.get("node_count"))
    backup = result.get("backup_path", "")
    if changed is None or count is None or count < 1 or changed < 0 or changed > count or (changed and not backup):
        error = "远端未返回完整的节点更新结果，请检查订阅"
        return {"status": "failed", "steps": [_operation_step("更新名称", "failed", error)], "error_tail": error}
    return {
        "status": "success",
        "steps": [
            _operation_step("检查订阅", "done", f"共 {count} 个节点"),
            _operation_step("备份订阅", "done", backup if changed else "无需更新已识别的名称"),
            _operation_step("更新名称", "done", f"已更新 {changed} 个节点名称"),
        ],
        "backup_path": backup,
        "changed": changed,
        "node_count": count,
    }


def normalize_reality_sni(value: Any) -> str:
    sni = str(value or "").strip().lower().rstrip(".")
    labels = sni.split(".")
    if len(sni) > 253 or len(labels) < 2 or any(
        not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels
    ):
        raise ValueError("SNI 必须是有效域名，不能包含协议、端口或路径")
    return sni


def build_sing_box_plus_update_sni_script(source: str, sni: str) -> str:
    sni = normalize_reality_sni(sni)
    normalized = source.replace("\r\n", "\n").replace("\r", "\n")
    normalized, adapted = _adapt_sing_box_plus_script(normalized)
    # Edit only Reality fields so custom inbounds, ports and credentials survive.
    entry = r'''
# ===== StackPilot SNI 更新入口 =====
load_env
ensure_installed_or_hint || exit 1
load_creds || exit 1
load_ports || exit 1
printf 'stackpilot_stage=update-config\n'
jq -e 'any(.inbounds[]?; .tls.reality.enabled == true and .tag != "vless-reality-king")' "$CONF_JSON" >/dev/null || {
  echo '当前服务器没有启用 Reality 可修改 SNI 的入站；VR 443 使用订阅域名' >&2
  exit 1
}
tmp="$(mktemp "${CONF_JSON}.sni.XXXXXX")"
trap 'rm -f "$tmp"' EXIT
jq --arg sni __SNI__ '
  .inbounds |= map(
    if .tls.reality.enabled == true and .tag != "vless-reality-king"
    then .tls.server_name = $sni | .tls.reality.handshake.server = $sni
    else . end
  )
' "$CONF_JSON" > "$tmp"
"$BIN_PATH" check -c "$tmp"
mv "$tmp" "$CONF_JSON"
REALITY_SERVER=__SNI__
save_env
printf 'stackpilot_stage=reload\n'
restart_singbox_safe
printf 'stackpilot_stage=subscription\n'
build_links 4
write_subscription_current
'''
    entry = entry.replace("__SNI__", shlex.quote(sni))
    if not adapted:
        entry = entry.replace(
            "load_env\n", 'load_env\nif [[ "${ENABLE_VLESS_KING:-false}" == "true" ]]; then\n'
            '  echo "当前脚本不支持 VR 443，已停止更新 SNI" >&2; exit 1\nfi\n', 1,
        )
    rewritten, count = re.subn(r"\n# ===== 入口 =====\s*\nmenu\s*$", lambda _: "\n" + entry, normalized)
    if count != 1:
        raise VpsBootstrapError("Sing-Box-Plus 脚本入口未匹配，已停止更新 SNI")
    return rewritten


def run_sing_box_plus_update_sni(server: Any, sni: str) -> dict[str, Any]:
    sni = normalize_reality_sni(sni)
    steps = [_operation_step(label) for label in VPS_OPERATION_DEFINITIONS["update-sni"]["steps"]]
    try:
        source = resolve_sing_box_plus_script_path().read_text(encoding="utf-8")
        script = build_sing_box_plus_update_sni_script(source, sni)
    except (OSError, VpsBootstrapError) as exc:
        steps[0] = _operation_step("检查 SNI", "failed", str(exc))
        return {"status": "failed", "steps": steps, "error_tail": str(exc)}
    steps[0] = _operation_step("检查 SNI", "done", sni)
    backup = _run_remote_shell(server, _backup_script(), timeout=40)
    if backup["returncode"] != 0:
        error = _tail_text(backup["stderr"] or backup["stdout"] or "远端备份失败")
        steps[1] = _operation_step("备份配置", "failed", error)
        return {"status": "failed", "steps": steps, "error_tail": error}
    backup_path = _parse_detection_output(backup["stdout"]).get("backup_path", "")
    steps[1] = _operation_step("备份配置", "done", backup_path)
    encoded = base64.b64encode(script.encode()).decode("ascii")
    remote_script = f"""
set -eu
work_dir="$(mktemp -d /tmp/stackpilot-sni.XXXXXX)"
trap 'rm -rf "$work_dir"' EXIT
printf '%s' {shlex.quote(encoded)} | base64 -d > "$work_dir/update-sni.sh"
bash "$work_dir/update-sni.sh"
"""
    output = _run_remote_shell(server, remote_script, timeout=120)
    if output["returncode"] != 0:
        error = _tail_text(output["stderr"] or output["stdout"] or "更新 SNI 失败")
        stage = _parse_detection_output(output["stdout"]).get("stackpilot_stage", "update-config")
        index = {"update-config": 2, "reload": 3, "subscription": 4}.get(stage, 2)
        for completed in range(2, index):
            steps[completed] = _operation_step(steps[completed]["label"], "done", "已完成")
        steps[index] = _operation_step(steps[index]["label"], "failed", error)
        return {"status": "failed", "steps": steps, "backup_path": backup_path, "error_tail": error}
    probe = detect_server_state(server)
    detected = probe.get("detected") or {}
    verified = _probe_success(probe) and detected.get("sni") == sni and detected.get("sing_box_status") == "running"
    steps[2] = _operation_step("更新配置", "done", sni)
    steps[3] = _operation_step("重载服务", "done", "Sing-Box 已重载")
    steps[4] = _operation_step("验证配置和订阅", "done" if verified else "failed", _health_summary(probe))
    return {
        "status": "success" if verified else "failed", "steps": steps, "backup_path": backup_path,
        "probe_result": probe,
    }


def _sing_box_update_script() -> str:
    path = Path(__file__).parent / "remote_scripts" / "update_sing_box.py"
    source = path.read_text(encoding="utf-8")
    return f"""set -eu
if [ "$(id -u)" -eq 0 ]; then
  stackpilot_update_command=python3
else
  stackpilot_update_command="sudo -n python3"
fi
$stackpilot_update_command - <<'STACKPILOT_SING_BOX_UPDATE'
{source}
STACKPILOT_SING_BOX_UPDATE
"""


def run_sing_box_update(server: Any) -> dict[str, Any]:
    labels = VPS_OPERATION_DEFINITIONS["update-sing-box"]["steps"]
    steps = [_operation_step(label) for label in labels]
    try:
        script = _sing_box_update_script()
    except OSError as exc:
        error = _tail_text(str(exc))
        steps[0] = _operation_step(labels[0], "failed", error)
        return {"status": "failed", "steps": steps, "error_tail": error}

    output = _run_remote_shell(server, script, timeout=600)
    parsed = _parse_detection_output(output["stdout"])
    stages = {"check": 0, "download": 1, "validate": 2, "backup": 3, "install": 4, "verify": 5}
    previous = str(parsed.get("previous_version") or "")
    target = str(parsed.get("target_version") or "")
    backup_path = str(parsed.get("backup_path") or "")
    if output["returncode"] != 0:
        index = stages.get(str(parsed.get("stackpilot_stage")), 0)
        for completed in range(index):
            steps[completed] = _operation_step(labels[completed], "done")
        error = _tail_text(output["stderr"] or output["stdout"] or "更新失败")
        steps[index] = _operation_step(labels[index], "failed", error)
        return {"status": "failed", "steps": steps, "backup_path": backup_path, "error_tail": error}

    update_status = str(parsed.get("update_status") or "")
    if update_status not in {"already_latest", "updated"} or not previous or not target:
        error = "远端未返回完整更新结果，请检查服务状态"
        steps[-1] = _operation_step(labels[-1], "failed", error)
        return {"status": "failed", "steps": steps, "backup_path": backup_path, "error_tail": error}

    if update_status == "already_latest":
        steps[0] = _operation_step(labels[0], "done", f"当前已是最新稳定版 {target}")
        for index in range(1, len(steps)):
            steps[index] = _operation_step(labels[index], "skipped", "当前版本无需更新")
    else:
        details = [
            f"{previous} → {target}",
            "已校验官方发行包 SHA-256",
            "新版本已通过现有配置检查",
            backup_path,
            "已更新程序并重启服务",
            f"服务运行中，版本 {target}",
        ]
        steps = [_operation_step(label, "done", detail) for label, detail in zip(labels, details)]

    probe = detect_server_state(server)
    detected = probe.get("detected") or {}
    probe_ok = probe.get("status") == "available" and detected.get("sing_box_status") == "running"
    if probe_ok:
        probe = copy.deepcopy(probe)
        detected = probe.setdefault("detected", {})
        detected["sing_box_version"] = f"sing-box version {target}"
    else:
        steps[-1] = _operation_step(labels[-1], "warning", "远端状态复查未通过，请检查服务")
    return {
        "status": "success" if probe_ok else "warning",
        "steps": steps,
        "backup_path": backup_path,
        "previous_version": previous,
        "target_version": target,
        "update_status": update_status,
        "probe_result": probe,
    }


def resolve_sing_box_plus_script_path(path: str | None = None) -> Path:
    raw_path = (path or settings.sing_box_plus_script_path or "").strip()
    if raw_path:
        resolved = Path(raw_path).expanduser()
        if resolved.exists():
            return resolved
        raise FileNotFoundError(f"Sing-Box-Plus 安装脚本不存在：{resolved}")
    inventory_raw_path = settings.sing_box_plus_inventory_path.strip()
    if inventory_raw_path:
        inventory_path = resolve_sing_box_inventory_path(inventory_raw_path)
        candidate = inventory_path.parent.parent / "sing-box-plus.sh"
        if candidate.exists():
            return candidate
    raise FileNotFoundError("未配置 Sing-Box-Plus 安装脚本路径")


def server_runtime_snapshot(server: Server) -> SimpleNamespace:
    return SimpleNamespace(
        id=server.id,
        name=server.name,
        host=server.host,
        port=server.port,
        auth_type=server.auth_type,
        ssh_user=server.ssh_user,
        provider=server.provider,
        region=server.region,
        environment=server.environment,
        status=server.status,
        ssh_status=server.ssh_status,
        ssh_latency_ms=server.ssh_latency_ms,
        sing_box_status=server.sing_box_status,
        sing_box_version=server.sing_box_version,
        nginx_status=server.nginx_status,
        nginx_version=server.nginx_version,
        certificate_days=server.certificate_days,
        load_15m=server.load_15m,
        memory_percent=server.memory_percent,
        disk_percent=server.disk_percent,
        subscription_total=server.subscription_total,
        subscription_healthy=server.subscription_healthy,
        subscription_status=server.subscription_status,
        public_endpoint=server.public_endpoint,
        subscription_url=server.subscription_url,
        subscription_domain=server.subscription_domain,
        subscription_scheme=server.subscription_scheme,
        expected_node_host=server.expected_node_host,
        sni=server.sni,
        rathole_endpoint=server.rathole_endpoint,
        tunnel_mode=server.tunnel_mode,
        notes=server.notes,
        install_config=dict(server.install_config or {}),
        os=server.os,
        arch=server.arch,
        tags=list(server.tags or []),
        last_checked_at=server.last_checked_at,
        created_at=server.created_at,
        updated_at=server.updated_at,
    )


def _apply_bootstrap_server_metadata(server: Server, payload: dict[str, Any]) -> None:
    server.name = payload["name"]
    server.host = payload["host"]
    server.port = payload["port"]
    server.auth_type = "ssh-key"
    server.ssh_user = payload["ssh_user"]
    server.provider = payload["provider"]
    server.region = payload["region"]
    server.environment = payload["environment"]
    server.tags = payload["tags"]
    config = copy.deepcopy(server.install_config or {})
    config.update(payload["config"])
    config["bootstrap"] = {
        "method": "password-to-ssh-key",
        "auth_type": "ssh-key",
        "last_access_at": utcnow().isoformat(),
    }
    if payload["config"].get("subscription_domain"):
        server.subscription_domain = str(payload["config"]["subscription_domain"])
    if payload["config"].get("subscription_scheme"):
        server.subscription_scheme = str(payload["config"]["subscription_scheme"])
    expected_node_host = _bootstrap_expected_node_host(payload)
    if payload["config"].get("expected_node_host"):
        server.expected_node_host = expected_node_host
    elif _bootstrap_uses_domain_entry(payload) or not server.expected_node_host:
        server.expected_node_host = expected_node_host
    if payload["config"].get("sni"):
        server.sni = str(payload["config"]["sni"])
    if server.expected_node_host:
        config["expected_node_host"] = server.expected_node_host
    server.install_config = scrub_sensitive_payload(config)


def _runtime_payload(payload: dict[str, Any]) -> dict[str, Any]:
    config = payload.get("config") or {}
    return {
        "id": 0,
        "name": payload["name"],
        "host": payload["host"],
        "port": payload["port"],
        "auth_type": "ssh-key",
        "ssh_user": payload["ssh_user"],
        "subscription_domain": config.get("subscription_domain"),
        "subscription_scheme": config.get("subscription_scheme"),
        "expected_node_host": _bootstrap_expected_node_host(payload),
        "sni": config.get("sni"),
        "install_config": config,
    }


def _bootstrap_expected_node_host(payload: dict[str, Any]) -> str:
    config = payload.get("config") if isinstance(payload.get("config"), dict) else {}
    explicit = str(config.get("expected_node_host") or "").strip()
    if explicit:
        return explicit
    if _selected_protocols(config.get("protocols")) == ["vlessking"]:
        return str(config.get("subscription_domain") or "").strip()
    # 节点地址默认使用服务器 IP，订阅域名只作为订阅入口，避免域名被针对时节点全部失效
    return str(payload.get("host") or "").strip()


def _bootstrap_uses_domain_entry(payload: dict[str, Any]) -> bool:
    config = payload.get("config") if isinstance(payload.get("config"), dict) else {}
    subscription_domain = str(config.get("subscription_domain") or "").strip()
    web_entry = str(config.get("web_entry") or "disabled").strip()
    return bool(subscription_domain and web_entry != "disabled")


def scrub_known_secrets(value: Any, secrets: list[str] | tuple[str, ...]) -> Any:
    cleaned = scrub_sensitive_payload(value)
    active = [secret for secret in secrets if isinstance(secret, str) and secret]

    def scrub_item(item: Any) -> Any:
        if isinstance(item, dict):
            return {key: scrub_item(val) for key, val in item.items()}
        if isinstance(item, list):
            return [scrub_item(val) for val in item]
        if isinstance(item, str):
            text = item
            for secret in active:
                text = text.replace(secret, "<redacted>")
            return text
        return item

    return scrub_item(cleaned)


def _bootstrap_summary(status_value: str, run_install: bool) -> str:
    if status_value == "success" and run_install:
        return "免密 SSH 已配置，Sing-Box-Plus 已完成安装验证"
    if status_value == "success":
        return "免密 SSH 已配置，VPS 记录已保存"
    if status_value == "waiting_confirmation":
        return "免密 SSH 已配置，等待确认主机指纹"
    return "VPS 接入流程未完成"


def _bootstrap_next_step(status_value: str, run_install: bool, confirm_install: bool) -> str:
    if status_value == "success" and run_install:
        return "查看 VPS 运行状态和订阅入口。"
    if status_value == "success":
        return "需要部署节点时再开启安装。"
    if status_value == "waiting_confirmation":
        return "核对并确认主机指纹后继续安装。" if run_install and confirm_install else "核对并确认主机指纹。"
    return "查看失败步骤，修复后重新接入。"


def _empty_to_none(value: Any) -> str | None:
    text = str(value or "").strip()
    return text or None


def _truthy_config(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() not in {"", "0", "false", "no", "off", "disabled"}


def _clean_bootstrap_tags(values: list[Any]) -> list[str]:
    cleaned: list[str] = []
    for tag in values:
        value = str(tag).strip()
        if value and value not in cleaned:
            cleaned.append(value[:40])
    return cleaned


def _selected_protocols(value: Any) -> list[str]:
    values = value if isinstance(value, list) else [value] if value else []
    normalized: list[str] = []
    for item in values:
        key = re.sub(r"[^a-z0-9]", "", str(item).lower())
        if key in {"vlessking", "king"} or str(item).strip() == "王者方案":
            normalized.append("vlessking")
        elif key in {"vless", "vlessreality"}:
            normalized.append("vless")
        elif key in {"hysteria2", "hy2"}:
            normalized.append("hysteria2")
        elif key in {"ss2022", "shadowsocks2022"}:
            normalized.append("shadowsocks2022")
        elif key in {"shadowsocks", "ss"}:
            normalized.append("shadowsocks")
        elif key in {"tuic", "tuicv5"}:
            normalized.append("tuic")
        elif key in {"anytls"}:
            normalized.append("anytls")
        elif key in {"vmess", "vmessws"}:
            normalized.append("vmess")
        elif key in {"trojan", "trojanreality"}:
            normalized.append("trojan")
    return _unique(normalized) or ["vless"]


def _tail_text(value: str, *, lines: int = 24, limit: int = 4000) -> str:
    text = redact_text(value).strip()
    if not text:
        return ""
    tailed = "\n".join(text.splitlines()[-lines:])
    return tailed[-limit:]


def _bootstrap_exception_message(exc: Exception) -> str:
    message = str(exc).strip()
    if isinstance(exc, paramiko.AuthenticationException):
        return "请检查一次性密码和 SSH 用户"
    if not message:
        return exc.__class__.__name__
    return redact_text(message)


def _remote_network_service_unavailable(message: str) -> dict[str, Any]:
    return {
        "status": "unavailable",
        "latency_ms": None,
        "summary": message,
        "checked_at": utcnow(),
        "detected": {},
    }


class _RemoteShellError(Exception):
    pass


def detect_server_state(server: Server) -> dict[str, Any]:
    started = time.perf_counter()
    result = _run_remote_shell_capture(server, _detection_script(), timeout=15, action="网络服务状态检查")

    latency = max(1, round((time.perf_counter() - started) * 1000))
    stdout = result["stdout"]
    stderr = result["stderr"]
    if result["returncode"] != 0:
        message = redact_text((stderr or stdout or "ssh exited with non-zero status").strip().splitlines()[-1])
        return {
            "status": "unavailable",
            "latency_ms": latency,
            "summary": f"免密 SSH 登录失败：{message}",
            "checked_at": utcnow(),
            "detected": {},
        }

    detected = _parse_detection_output(stdout)
    _enrich_public_subscription(server, detected)
    detected = scrub_sensitive_payload(detected)
    return {
        "status": "available",
        "latency_ms": latency,
        "summary": f"免密 SSH 检查完成，耗时 {latency} ms",
        "checked_at": utcnow(),
        "detected": detected,
    }


def _ssh_command(server: Server) -> list[str]:
    command = [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=6",
        "-o",
        "StrictHostKeyChecking=yes",
        "-p",
        str(server.port),
        f"{server.ssh_user}@{server.host}",
        _remote_shell_command(server),
    ]
    run_as_user = settings.vps_ssh_run_as_user.strip()
    if not run_as_user:
        return command
    return ["sudo", "-n", "-H", "-u", run_as_user, *command]


def _remote_shell_env(server: Server) -> dict[str, str]:
    return {
        "CERT_DOMAIN": str(getattr(server, "subscription_domain", None) or ""),
        "TARGET_HOST": str(getattr(server, "host", "") or ""),
        "SUBSCRIPTION_SCHEME": str(getattr(server, "subscription_scheme", None) or ""),
        "SUBSCRIPTION_HOST": str(getattr(server, "subscription_domain", None) or ""),
        "EXPECTED_NODE_HOST": str(getattr(server, "expected_node_host", None) or ""),
        "BLOCKED_DOMAINS": ",".join(_blocked_domains(server)),
    }


def _remote_shell_command(server: Server) -> str:
    env_prefix = " ".join(f"{key}={shlex.quote(value)}" for key, value in _remote_shell_env(server).items())
    return f"{env_prefix} sh -s"


def _run_ssh_script(server: Server, script: str, *, timeout: int, action: str) -> dict[str, Any]:
    blocked = _remote_shell_unavailable_message(server, action)
    if blocked:
        return {"returncode": 1, "stdout": "", "stderr": blocked}
    client = paramiko.SSHClient()
    expected_fingerprint = _embedded_host_key_fingerprint(server)
    client.set_missing_host_key_policy(_PinnedRemoteHostKeyPolicy(expected_fingerprint))
    connected = False
    try:
        client.connect(
            hostname=str(getattr(server, "host", "")),
            port=int(getattr(server, "port", 22) or 22),
            username=_embedded_ssh_username(server),
            pkey=_load_ssh_private_key(_embedded_private_key(server)),
            timeout=min(max(timeout, 1), 15),
            banner_timeout=min(max(timeout, 1), 15),
            auth_timeout=min(max(timeout, 1), 15),
            look_for_keys=False,
            allow_agent=False,
        )
        _verify_remote_host_key(client, expected_fingerprint)
        connected = True
        exit_status, out, err = exec_command_output(
            client,
            _remote_shell_command(server),
            timeout=timeout,
            stdin_data=script.replace("\r\n", "\n").replace("\r", "\n"),
        )
    except _RemoteShellError as exc:
        return {"returncode": 1, "stdout": "", "stderr": redact_text(str(exc))}
    except paramiko.AuthenticationException:
        return {"returncode": 1, "stdout": "", "stderr": "SSH 认证失败，请检查 SSH 用户和目标服务器 authorized_keys。"}
    except (paramiko.SSHException, OSError, TimeoutError, ValueError) as exc:
        detail = str(exc).strip() or exc.__class__.__name__
        if not connected and ("SSH protocol banner" in detail or "No existing session" in detail):
            detail = (
                "SSH 握手失败，尚未执行远端命令。"
                "请检查 SSH 端口、代理路由或服务器连接限制。原始错误：" + detail
            )
        return {"returncode": 1, "stdout": "", "stderr": redact_text(detail)}
    finally:
        client.close()
    return {"returncode": exit_status, "stdout": out, "stderr": redact_text(err)}


def _remote_shell_unavailable_message(server: Server, action: str) -> str:
    credential_status = str(getattr(server, "credential_status", "") or "").strip()
    host_key_status = str(
        getattr(server, "credential_host_key_status", None)
        or getattr(server, "host_key_status", None)
        or ""
    ).strip()
    if credential_status in {"", "missing"} and not _embedded_private_key(server):
        return f"请先保存 SSH 私钥并确认主机指纹后再执行{action}。"
    if host_key_status != "trusted":
        return f"请先确认 SSH 主机指纹后再执行{action}。"
    if not _embedded_host_key_fingerprint(server):
        return f"缺少 SSH 主机指纹，请重新检测并确认后再执行{action}。"
    if not _embedded_private_key(server):
        return f"SSH 私钥未加载，请重新保存凭据后再执行{action}。"
    return ""


def _embedded_private_key(server: Server) -> str:
    return str(getattr(server, "execution_private_key", "") or getattr(server, "private_key", "") or "").strip()


def _embedded_ssh_username(server: Server) -> str:
    return str(getattr(server, "credential_username", "") or getattr(server, "ssh_user", "") or "root").strip() or "root"


def _embedded_host_key_fingerprint(server: Server) -> str:
    return str(
        getattr(server, "credential_host_key_fingerprint", None)
        or getattr(server, "host_key_fingerprint", None)
        or ""
    ).strip()


def _load_ssh_private_key(private_key: str) -> paramiko.PKey:
    return load_private_key(
        private_key,
        error_factory=lambda _errors: _RemoteShellError("SSH 私钥无法用于连接目标服务器"),
    )


class _PinnedRemoteHostKeyPolicy(PinnedHostKeyPolicy):
    def __init__(self, expected_fingerprint: str) -> None:
        super().__init__(expected_fingerprint, error_factory=_RemoteShellError)


def _verify_remote_host_key(client: paramiko.SSHClient, expected_fingerprint: str) -> None:
    verify_connected_host_key(client, expected_fingerprint, error_factory=_RemoteShellError)


def _compare_remote_host_key(key: paramiko.PKey | None, expected_fingerprint: str) -> None:
    compare_host_key(key, expected_fingerprint, error_factory=_RemoteShellError)


def apply_probe_result(server: Server, result: dict[str, Any]) -> None:
    server.ssh_status = result.get("status") or "unavailable"
    server.ssh_latency_ms = result.get("latency_ms")
    server.status = "online" if result.get("status") == "available" else "offline"
    server.last_checked_at = _datetime_or_utcnow(result.get("checked_at"))
    detected = result.get("detected") or {}
    if detected.get("os"):
        server.os = detected["os"]
    if detected.get("arch"):
        server.arch = detected["arch"]
    if detected.get("load_15m"):
        server.load_15m = detected["load_15m"]
    server.memory_percent = _int_or_none(detected.get("memory_percent"))
    server.disk_percent = _int_or_none(detected.get("disk_percent"))
    if detected.get("sing_box_status"):
        server.sing_box_status = detected["sing_box_status"]
    if detected.get("sing_box_version"):
        server.sing_box_version = detected["sing_box_version"]
    if detected.get("nginx_status"):
        server.nginx_status = detected["nginx_status"]
    if detected.get("nginx_version"):
        server.nginx_version = detected["nginx_version"]
    certificate_days = _int_or_none(detected.get("certificate_days"))
    if certificate_days is not None:
        server.certificate_days = certificate_days
    if detected.get("subscription_domain"):
        server.subscription_domain = detected["subscription_domain"]
    if detected.get("subscription_scheme"):
        server.subscription_scheme = detected["subscription_scheme"]
    if detected.get("expected_node_host"):
        server.expected_node_host = detected["expected_node_host"]
    if detected.get("public_endpoint"):
        server.public_endpoint = detected["public_endpoint"]
    server.subscription_url = None
    if detected.get("sni"):
        server.sni = detected["sni"]
    subscription_total = _int_or_none(detected.get("subscription_total"))
    if subscription_total is not None:
        server.subscription_total = subscription_total
    subscription_healthy = _int_or_none(detected.get("subscription_healthy"))
    if subscription_healthy is not None:
        server.subscription_healthy = subscription_healthy
    if detected.get("subscription_status"):
        server.subscription_status = detected["subscription_status"]
    _merge_detected_config(server, result)
    scrub_server_secrets(server)


def _merge_detected_config(server: Server, result: dict[str, Any]) -> None:
    detected = result.get("detected") or {}
    nodes = _json_list(detected.get("detected_nodes_json"))
    protocols = [str(item) for item in _json_list(detected.get("detected_protocols_json")) if str(item).strip()]
    detected_config: dict[str, Any] = {}
    if nodes:
        detected_config["nodes"] = nodes
    if protocols:
        detected_config["protocols"] = protocols
    for key in (
        "subscription_url_masked",
        "subscription_domain",
        "subscription_scheme",
        "expected_node_host",
        "public_endpoint",
        "public_subscription",
        "sni",
    ):
        if detected.get(key):
            detected_config[key] = detected[key]
    if not detected_config:
        return
    checked_at = result.get("checked_at")
    if isinstance(checked_at, datetime):
        detected_config["checked_at"] = checked_at.isoformat()
    config = copy.deepcopy(server.install_config or {})
    previous = config.get("detected")
    if isinstance(previous, dict):
        previous.update(detected_config)
        config["detected"] = previous
    else:
        config["detected"] = detected_config
    server.install_config = scrub_sensitive_payload(config)


def build_install_plan(server: Server, config: dict[str, Any]) -> dict[str, Any]:
    validate_king_config(config)
    protocols = [str(item) for item in config.get("protocols", []) if str(item).strip()]
    risk_items: list[dict[str, str]] = []
    if server.ssh_status != "available":
        risk_items.append({"level": "medium", "message": "SSH 端口未完成可达性验证"})
    if not config.get("subscription_domain") and not server.subscription_domain:
        risk_items.append({"level": "medium", "message": "订阅域名未配置"})
    if not config.get("sni") and not server.sni:
        risk_items.append({"level": "low", "message": "SNI 未配置"})
    if "Hysteria2" in protocols:
        risk_items.append({"level": "medium", "message": "HY2 需要确认 UDP 入站策略"})
    if "vlessking" in _selected_protocols(protocols):
        risk_items.append({"level": "medium", "message": "VR 443 使用 TCP 443，订阅域名须直连本机并开放 80/443 端口"})

    risk_level = "low"
    if any(item["level"] == "high" for item in risk_items):
        risk_level = "high"
    elif any(item["level"] == "medium" for item in risk_items):
        risk_level = "medium"

    ssh_ready = server.ssh_status == "available"
    steps = [
        {
            "name": "检测系统环境",
            "status": "done" if ssh_ready else "pending",
            "detail": "检查发行版、系统架构、网络连通和安装依赖",
            "confidence": 95 if ssh_ready else 72,
        },
        {
            "name": "备份现有配置",
            "status": "pending",
            "detail": "保存现有服务和入口配置",
            "confidence": 94,
        },
        {
            "name": "上传脚本与资源",
            "status": "pending",
            "detail": "准备 Sing-Box-Plus 安装脚本、模板和运行目录",
            "confidence": 94,
        },
        {
            "name": "安装或更新服务",
            "status": "pending",
            "detail": "安装核心服务、写入配置并注册 systemd 托管",
            "confidence": 92,
        },
        {
            "name": "验证订阅与入口",
            "status": "pending",
            "detail": "拉取公共订阅、解码节点并检查入口风险",
            "confidence": 93,
        },
    ]
    return {
        "server_id": server.id,
        "server_name": server.name,
        "risk_level": risk_level,
        "risk_items": risk_items,
        "configured": _configured_count(config),
        "required": 7,
        "steps": steps,
        "summary": "变更任务已准备",
    }


def prepare_vps_operation(server: Server, operation_type: str, *, confirm: bool = False, config: dict[str, Any] | None = None) -> dict[str, Any]:
    operation_type = operation_type.strip()
    definition = VPS_OPERATION_DEFINITIONS.get(operation_type)
    if definition is None:
        raise ValueError("不支持的 VPS 操作")
    plan = [_operation_step(label) for label in definition["steps"]]
    if operation_type in HIGH_RISK_OPERATION_TYPES:
        if confirm and operation_type in {"install", "rotate-ports", "update-sni", "update-sing-box"}:
            return execute_vps_operation(server, operation_type, config=config or {}, definition=definition, plan=plan)
        return {
            "title": f"{definition['title']} · {server.name}",
            "task_type": f"vps_{operation_type}",
            "operation_type": operation_type,
            "status": "planned" if confirm else "waiting_confirmation",
            "risk_level": definition["risk_level"],
            "plan": plan,
            "steps": [],
            "confirmations": [] if confirm else [_operation_confirmation(server, operation_type, definition)],
            "result": {
                "next_step": "确认风险后由执行器处理；当前任务未改动 VPS。",
                "confirmed": confirm,
                "operation": operation_type,
                "config": scrub_sensitive_payload(config or {}),
            },
        }
    return execute_vps_operation(server, operation_type, config=config or {}, definition=definition, plan=plan)


def execute_vps_operation(
    server: Server,
    operation_type: str,
    *,
    config: dict[str, Any],
    definition: dict[str, Any],
    plan: list[dict[str, Any]],
) -> dict[str, Any]:
    if operation_type in {"health", "verify-subscription"}:
        probe = detect_server_state(server)
        detected = probe.get("detected") or {}
        public_subscription = detected.get("public_subscription") if isinstance(detected.get("public_subscription"), dict) else {}
        steps = [_operation_step("连接 VPS", "done" if probe.get("status") == "available" else "failed", probe.get("summary", ""))]
        if operation_type == "health":
            steps.append(_operation_step(
                "读取运行状态",
                "done" if probe.get("status") == "available" else "pending",
                "已读取服务和系统状态" if probe.get("status") == "available" else "未能读取服务状态",
            ))
        sub_status = str(public_subscription.get("status") or detected.get("subscription_status") or "unchecked")
        steps.append(
            _operation_step(
                "验证公共订阅",
                "done" if sub_status == "available" else "failed" if sub_status == "failed" else "warning",
                _subscription_result_detail(public_subscription),
            )
        )
        if operation_type == "health":
            steps.append(_operation_step("汇总风险", "done" if _probe_success(probe) else "warning", _health_summary(probe)))
        status_value = "success" if _operation_steps_ok(steps) else "failed" if any(item["status"] == "failed" for item in steps) else "warning"
        return {
            "title": f"{definition['title']} · {server.name}",
            "task_type": f"vps_{operation_type}",
            "operation_type": operation_type,
            "status": status_value,
            "risk_level": definition["risk_level"],
            "plan": [{**item, "status": "done" if status_value == "success" else item["status"]} for item in plan],
            "steps": steps,
            "confirmations": [],
            "result": scrub_sensitive_payload(
                {
                    "summary": _health_summary(probe),
                    "probe_result": probe,
                    "next_step": "" if status_value == "success" else "查看失败步骤，修复入口或远端服务后重新执行检查。",
                }
            ),
        }
    if operation_type == "backup":
        steps = [_operation_step("连接 VPS", "pending")]
        output = _run_remote_shell(server, _backup_script(), timeout=40)
        if output["returncode"] != 0:
            steps[0] = _operation_step("连接 VPS", "failed", output["stderr"] or output["stdout"])
            return _failed_operation(server, operation_type, definition, plan, steps, output["stderr"] or output["stdout"])
        backup_path = _parse_detection_output(output["stdout"]).get("backup_path", "")
        steps = [
            _operation_step("连接 VPS", "done", "免密 SSH 可用"),
            _operation_step("收集配置文件", "done", "已收集可读配置"),
            _operation_step("生成备份包", "done", backup_path or "已生成备份包"),
            _operation_step("返回备份路径", "done", backup_path or "远端未返回路径"),
        ]
        return {
            "title": f"{definition['title']} · {server.name}",
            "task_type": f"vps_{operation_type}",
            "operation_type": operation_type,
            "status": "success",
            "risk_level": definition["risk_level"],
            "plan": [{**item, "status": "done"} for item in plan],
            "steps": steps,
            "confirmations": [],
            "result": {"backup_path": backup_path, "next_step": "需要恢复时先下载或核对该备份包。"},
        }
    if operation_type == "upload-script-lint":
        lint = lint_sing_box_plus_script()
        steps = [
            _operation_step("定位脚本", "done" if lint["script_exists"] else "failed", lint["script_path"]),
            _operation_step("检查命令入口", "done" if lint["commands_ok"] else "failed", lint["commands_detail"]),
            _operation_step("检查清单结构", "done" if lint["inventory_ok"] else "warning", lint["inventory_detail"]),
        ]
        status_value = "success" if _operation_steps_ok(steps) else "failed" if any(item["status"] == "failed" for item in steps) else "warning"
        return {
            "title": f"{definition['title']} · {server.name}",
            "task_type": f"vps_{operation_type}",
            "operation_type": operation_type,
            "status": status_value,
            "risk_level": definition["risk_level"],
            "plan": [{**item, "status": "done" if status_value == "success" else item["status"]} for item in plan],
            "steps": steps,
            "confirmations": [],
            "result": {**lint, "next_step": "" if status_value == "success" else "修复本地脚本或清单路径后重新预检。"},
        }
    if operation_type == "update-website":
        updated = run_sing_box_plus_update_website(server)
        status_value = str(updated.get("status") or "failed")
        return {
            "title": f"{definition['title']} · {server.name}",
            "task_type": f"vps_{operation_type}",
            "operation_type": operation_type,
            "status": status_value,
            "risk_level": definition["risk_level"],
            "plan": [{**item, "status": "done" if status_value == "success" else item["status"]} for item in plan],
            "steps": updated["steps"],
            "confirmations": [],
            "result": {
                "backup_path": updated.get("backup_path", ""),
                "error": updated.get("error_tail", ""),
                "next_step": "" if status_value == "success" else "查看失败步骤后重试。",
            },
        }
    if operation_type == "shorten-node-names":
        updated = run_sing_box_plus_shorten_node_names(server)
        status_value = str(updated.get("status") or "failed")
        return {
            "title": f"{definition['title']} · {server.name}",
            "task_type": f"vps_{operation_type}",
            "operation_type": operation_type,
            "status": status_value,
            "risk_level": definition["risk_level"],
            "plan": [{**item, "status": "done" if status_value == "success" else item["status"]} for item in plan],
            "steps": updated["steps"],
            "confirmations": [],
            "result": {
                "backup_path": updated.get("backup_path", ""),
                "changed": updated.get("changed", 0),
                "node_count": updated.get("node_count", 0),
                "error": updated.get("error_tail", ""),
                "next_step": "在客户端更新订阅。" if status_value == "success" else "查看失败步骤后重试。",
            },
        }
    if operation_type == "install":
        active_config = copy.deepcopy(config or getattr(server, "install_config", None) or {})
        if not active_config:
            raise ValueError("安装任务缺少安装配置")
        installed = run_sing_box_plus_install(server, active_config)
        status_value = str(installed.get("status") or "failed")
        steps = installed.get("steps") if isinstance(installed.get("steps"), list) else []
        if not steps:
            detail = str(installed.get("error_tail") or "远端安装未返回步骤")
            steps = [_operation_step("执行安装", "failed", detail)]
        next_step = ""
        if status_value != "success":
            next_step = "查看失败步骤，修复远端脚本或服务后重新执行安装。"
        return {
            "title": f"{definition['title']} · {server.name}",
            "task_type": f"vps_{operation_type}",
            "operation_type": operation_type,
            "status": status_value,
            "risk_level": definition["risk_level"],
            "plan": [{**item, "status": "done" if status_value == "success" else item["status"]} for item in plan],
            "steps": steps,
            "confirmations": [],
            "result": scrub_sensitive_payload(
                {
                    "summary": _health_summary(installed["probe_result"]) if isinstance(installed.get("probe_result"), dict) else installed.get("error_tail", ""),
                    "probe_result": installed.get("probe_result"),
                    "next_step": next_step,
                }
            ),
        }
    if operation_type == "rotate-ports":
        rotated = run_sing_box_plus_rotate_ports(server)
        status_value = str(rotated.get("status") or "failed")
        steps = rotated.get("steps") if isinstance(rotated.get("steps"), list) else []
        next_step = ""
        if status_value == "warning":
            next_step = "端口已更换；检查云防火墙和订阅验证结果。"
        elif status_value != "success":
            next_step = "查看失败步骤，修复远端脚本或服务后重新执行。"
        return {
            "title": f"{definition['title']} · {server.name}",
            "task_type": f"vps_{operation_type}",
            "operation_type": operation_type,
            "status": status_value,
            "risk_level": definition["risk_level"],
            "plan": [{**item, "status": "done" if status_value == "success" else item["status"]} for item in plan],
            "steps": steps,
            "confirmations": [],
            "result": scrub_sensitive_payload(
                {
                    "summary": _health_summary(rotated["probe_result"]) if isinstance(rotated.get("probe_result"), dict) else rotated.get("error_tail", ""),
                    "backup_path": rotated.get("backup_path", ""),
                    "probe_result": rotated.get("probe_result"),
                    "next_step": next_step,
                }
            ),
        }
    if operation_type == "update-sni":
        updated = run_sing_box_plus_update_sni(server, normalize_reality_sni(config.get("sni")))
        status_value = updated["status"]
        return {
            "title": f"{definition['title']} · {server.name}",
            "task_type": f"vps_{operation_type}", "operation_type": operation_type,
            "status": status_value, "risk_level": definition["risk_level"],
            "plan": plan, "steps": updated["steps"], "confirmations": [],
            "result": scrub_sensitive_payload({
                "backup_path": updated.get("backup_path", ""),
                "probe_result": updated.get("probe_result"),
                "error": updated.get("error_tail", ""),
                "next_step": "" if status_value == "success" else "查看失败步骤后重新执行更新 SNI。",
            }),
        }
    if operation_type == "update-sing-box":
        updated = run_sing_box_update(server)
        status_value = str(updated.get("status") or "failed")
        if status_value == "failed":
            next_step = "查看失败步骤和备份路径，确认服务状态后再操作。"
        elif status_value == "warning":
            next_step = "版本已检查，但远端状态复查未通过，请检查服务。"
        else:
            next_step = ""
        return {
            "title": f"{definition['title']} · {server.name}",
            "task_type": f"vps_{operation_type}",
            "operation_type": operation_type,
            "status": status_value,
            "risk_level": definition["risk_level"],
            "plan": [{**item, "status": "done" if status_value == "success" else item["status"]} for item in plan],
            "steps": updated["steps"],
            "confirmations": [],
            "result": scrub_sensitive_payload({
                "backup_path": updated.get("backup_path", ""),
                "previous_version": updated.get("previous_version", ""),
                "target_version": updated.get("target_version", ""),
                "update_status": updated.get("update_status", ""),
                "probe_result": updated.get("probe_result"),
                "error": updated.get("error_tail", ""),
                "next_step": next_step,
            }),
        }
    raise ValueError("不支持的 VPS 操作")


def read_sing_box_inventory(path: str | None = None) -> dict[str, Any]:
    inventory_path = resolve_sing_box_inventory_path(path)
    try:
        raw = json.loads(inventory_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"Sing-Box-Plus 清单不存在：{inventory_path}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"Sing-Box-Plus 清单不是有效 JSON：{exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError("Sing-Box-Plus 清单根节点必须是对象")
    defaults = raw.get("defaults") if isinstance(raw.get("defaults"), dict) else {}
    servers = raw.get("servers")
    if not isinstance(servers, list):
        raise ValueError("Sing-Box-Plus 清单缺少 servers 数组")
    blocked_defaults = _string_list(defaults.get("blockedDomains"))
    sanitized_servers = [_sanitize_inventory_server(item, defaults, blocked_defaults) for item in servers if isinstance(item, dict)]
    return {
        "path": str(inventory_path),
        "defaults": {
            "ssh_user": str(defaults.get("sshUser") or "root"),
            "blocked_domains": blocked_defaults,
        },
        "servers": sanitized_servers,
    }


def resolve_sing_box_inventory_path(path: str | None = None) -> Path:
    raw_path = (path or settings.sing_box_plus_inventory_path or "").strip()
    if raw_path:
        return Path(raw_path).expanduser()
    candidate = Path.cwd().parent.parent / "Sing-Box-Plus" / "ops" / "servers.local.json"
    if candidate.exists():
        return candidate
    raise FileNotFoundError("未配置 Sing-Box-Plus 清单路径")


def _read_sing_box_inventory_document(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"Sing-Box-Plus 清单不存在：{path}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"Sing-Box-Plus 清单不是有效 JSON：{exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError("Sing-Box-Plus 清单根节点必须是对象")
    servers = raw.get("servers")
    if not isinstance(servers, list):
        raise ValueError("Sing-Box-Plus 清单缺少 servers 数组")
    return raw


def _write_sing_box_inventory_document(path: Path, raw: dict[str, Any]) -> None:
    text = json.dumps(raw, ensure_ascii=False, indent=2) + "\n"
    path.write_text(text, encoding="utf-8")


def build_inventory_diff(stackpilot_servers: list[Server], inventory: dict[str, Any]) -> dict[str, Any]:
    stackpilot_servers = inventory_managed_servers(stackpilot_servers)
    by_name = {str(server.name).lower(): server for server in stackpilot_servers}
    by_host = {str(server.host): server for server in stackpilot_servers}
    matched_ids: set[int] = set()
    rows: list[dict[str, Any]] = []
    missing = drift = matched = 0
    for item in inventory["servers"]:
        server = by_name.get(item["name"].lower()) or by_host.get(item["host"])
        if server is None:
            missing += 1
            rows.append({"status": "missing_in_stackpilot", "inventory": item, "stackpilot": None, "diffs": []})
            continue
        matched_ids.add(server.id)
        diffs = _inventory_diffs(server, item)
        if diffs:
            drift += 1
            row_status = "drift"
        else:
            matched += 1
            row_status = "matched"
        rows.append({"status": row_status, "inventory": item, "stackpilot": _inventory_stackpilot_summary(server), "diffs": diffs})
    extra = 0
    for server in stackpilot_servers:
        if server.id not in matched_ids:
            extra += 1
            rows.append({"status": "missing_in_inventory", "inventory": None, "stackpilot": _inventory_stackpilot_summary(server), "diffs": []})
    return {
        "inventory_path": inventory["path"],
        "summary": {
            "inventory_total": len(inventory["servers"]),
            "stackpilot_total": len(stackpilot_servers),
            "matched": matched,
            "missing_in_stackpilot": missing,
            "drift": drift,
            "missing_in_inventory": extra,
        },
        "rows": rows,
    }


async def sync_sing_box_inventory(
    session: AsyncSession,
    *,
    names: list[str] | None = None,
    path: str | None = None,
) -> dict[str, Any]:
    inventory_path = resolve_sing_box_inventory_path(path)
    inventory = read_sing_box_inventory(path)
    raw_inventory = _read_sing_box_inventory_document(inventory_path)
    selected_names = {name.strip().lower() for name in (names or []) if name.strip()}
    servers = inventory_managed_servers((await session.execute(select(Server))).scalars().all())
    by_name = {str(server.name).lower(): server for server in servers}
    by_host = {str(server.host): server for server in servers}
    created = 0
    updated = 0
    exported = 0
    skipped = 0
    for item in inventory["servers"]:
        if selected_names and item["name"].lower() not in selected_names:
            skipped += 1
            continue
        server = by_name.get(item["name"].lower()) or by_host.get(item["host"])
        if server is None:
            server = Server(
                name=item["name"],
                host=item["host"],
                port=item["ssh_port"],
                auth_type="ssh-key",
                ssh_user=item["ssh_user"],
                provider="Sing-Box-Plus",
                region=item["region"],
                environment="prod",
                subscription_domain=item["subscription_host"],
                subscription_scheme=item["subscription_scheme"],
                expected_node_host=item["expected_node_host"],
                notes=item["notes"],
                tags=["sing-box-plus"],
                install_config={},
            )
            session.add(server)
            created += 1
        else:
            updated += 1
        _apply_inventory_server(server, item)
        scrub_server_secrets(server)
    await session.flush()
    refreshed = inventory_managed_servers((await session.execute(select(Server))).scalars().all())
    exported = _append_stackpilot_servers_to_inventory(raw_inventory, refreshed, inventory, selected_names=selected_names)
    if exported:
        _write_sing_box_inventory_document(inventory_path, raw_inventory)
        inventory = read_sing_box_inventory(str(inventory_path))
    return {
        "created": created,
        "updated": updated,
        "exported": exported,
        "skipped": skipped,
        "diff": build_inventory_diff(refreshed, inventory),
    }


def inventory_managed_servers(servers: list[Server]) -> list[Server]:
    return [server for server in servers if not is_deployment_host(server)]


def is_deployment_host(server: Server) -> bool:
    return is_local_server(server) or str(getattr(server, "auth_type", "") or "") == "local-docker-socket"


def _node_endpoint_host(uri: str) -> str:
    try:
        return (urlsplit(uri).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def verify_public_subscription(
    url: str,
    *,
    expected_node_host: str = "",
    blocked_domains: list[str] | None = None,
    timeout: float = 20.0,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    masked_url = mask_subscription_url(url)
    blocked = [item for item in (blocked_domains or []) if item]

    def run(active_client: httpx.Client) -> dict[str, Any]:
        try:
            response = active_client.get(url, timeout=timeout)
        except httpx.HTTPError as exc:
            return {
                "status": "failed",
                "http_status": None,
                "node_count": 0,
                "expected_node_host": expected_node_host,
                "expected_refs": 0,
                "blocked_refs": [],
                "url": masked_url,
                "error": redact_text(str(exc)),
                "probes": _probe_public_origin(active_client, url, timeout),
            }
        probes = _probe_public_origin(active_client, url, timeout)
        if response.status_code != 200:
            return {
                "status": "failed",
                "http_status": response.status_code,
                "node_count": 0,
                "expected_node_host": expected_node_host,
                "expected_refs": 0,
                "blocked_refs": [],
                "url": masked_url,
                "error": f"HTTP {response.status_code}",
                "probes": probes,
            }
        try:
            lines = decode_subscription_artifact(response.text)
        except ValueError as exc:
            return {
                "status": "failed",
                "http_status": response.status_code,
                "node_count": 0,
                "expected_node_host": expected_node_host,
                "expected_refs": 0,
                "blocked_refs": [],
                "url": masked_url,
                "error": str(exc),
                "probes": probes,
            }
        endpoint_hosts = [_node_endpoint_host(line) for line in lines]
        expected_host = expected_node_host.lower().rstrip(".")
        expected_refs = endpoint_hosts.count(expected_host) if expected_host else 0
        blocked_refs = []
        for domain in blocked:
            normalized = domain.lower().rstrip(".")
            count = sum(host == normalized or host.endswith(f".{normalized}") for host in endpoint_hosts)
            if count:
                blocked_refs.append({"value": domain, "count": count})
        status_value = "available"
        error = ""
        if expected_node_host and expected_refs <= 0:
            status_value = "warning"
            error = "订阅节点未引用预期地址"
        if blocked_refs:
            status_value = "warning"
            error = "订阅节点包含屏蔽域名引用"
        return {
            "status": status_value,
            "http_status": response.status_code,
            "node_count": len(lines),
            "expected_node_host": expected_node_host,
            "expected_refs": expected_refs,
            "blocked_refs": blocked_refs,
            "url": masked_url,
            "error": error,
            "probes": probes,
        }

    if client is not None:
        return run(client)
    with httpx.Client(follow_redirects=True) as active_client:
        return run(active_client)


def decode_subscription_artifact(content: str | bytes) -> list[str]:
    text = content.decode("utf-8", "ignore") if isinstance(content, bytes) else str(content)
    text = text.strip()
    if not text:
        raise ValueError("订阅内容为空")
    if "://" in text:
        decoded = text
    else:
        compact = "".join(text.split())
        try:
            compact += "=" * ((4 - len(compact) % 4) % 4)
            decoded = base64.b64decode(compact, validate=False).decode("utf-8", "ignore")
        except Exception as exc:
            raise ValueError("订阅内容不是有效 base64") from exc
    lines = [line.strip() for line in decoded.splitlines() if "://" in line and not line.lstrip().startswith("#")]
    if not lines:
        raise ValueError("订阅内容没有节点")
    return lines


def mask_subscription_url(url: str | None) -> str | None:
    if not url:
        return None
    value = str(url).strip()
    if not value:
        return None
    try:
        parts = urlsplit(value)
    except ValueError:
        return redact_text(value)
    path_parts = parts.path.split("/")
    for index, item in enumerate(path_parts[:-1]):
        if item == "sub" and path_parts[index + 1]:
            path_parts[index + 1] = "<redacted>"
    query = urlencode([(key, "<redacted>" if _is_sensitive_key(key) else val) for key, val in parse_qsl(parts.query, keep_blank_values=True)])
    masked = urlunsplit((parts.scheme, parts.netloc, "/".join(path_parts), query, parts.fragment))
    return redact_text(masked)


def redact_text(value: str) -> str:
    redacted = NODE_URI_PATTERN.sub("<node-uri-redacted>", str(value))
    redacted = re.sub(r"(?i)(/sub/)[^/?#\s]+", r"\1<redacted>", redacted)
    redacted = re.sub(r"(?i)(token=)[^&#\s]+", r"\1<redacted>", redacted)
    redacted = re.sub(r"(?i)(SUB_TOKEN=)[^\s]+", r"\1<redacted>", redacted)
    return redacted


def scrub_sensitive_payload(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for key, item in value.items():
            key_text = str(key)
            if key_text == "credential_status":
                cleaned[key_text] = scrub_sensitive_payload(item)
                continue
            if key_text in {"subscription_url_private", "subscription_token_private"} or _is_sensitive_key(key_text):
                continue
            if key_text == "subscription_url" and isinstance(item, str):
                cleaned[key_text] = mask_subscription_url(item)
            else:
                cleaned[key_text] = scrub_sensitive_payload(item)
        return cleaned
    if isinstance(value, list):
        return [scrub_sensitive_payload(item) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


def scrub_server_secrets(server: Server) -> None:
    if getattr(server, "subscription_url", None):
        server.subscription_url = None
    if getattr(server, "install_config", None):
        server.install_config = scrub_sensitive_payload(server.install_config)


def subscription_display_url(server: Server) -> str | None:
    legacy = mask_subscription_url(getattr(server, "subscription_url", None))
    if legacy:
        return legacy
    detected = (getattr(server, "install_config", None) or {}).get("detected")
    if isinstance(detected, dict) and detected.get("subscription_url_masked"):
        return str(detected["subscription_url_masked"])
    scheme = getattr(server, "subscription_scheme", None) or "https"
    domain = getattr(server, "subscription_domain", None)
    if domain:
        return f"{scheme}://{domain}/sub/<redacted>"
    return None


def resolve_vps_subscription_url(server: Server) -> dict[str, str]:
    errors: list[str] = []
    try:
        remote_env = _read_remote_subscription_env(server)
        remote = _subscription_url_from_env_payload(server, remote_env)
        if remote:
            return remote
    except VpsSubscriptionUrlError as exc:
        errors.append(exc.message)

    legacy = _subscription_url_response(getattr(server, "subscription_url", None), "server")
    if legacy:
        return legacy

    detected = (getattr(server, "install_config", None) or {}).get("detected")
    if isinstance(detected, dict):
        for key in ("subscription_url_private", "subscription_url"):
            from_detected = _subscription_url_response(detected.get(key), f"detected:{key}")
            if from_detected:
                return from_detected
        detected_env = {
            "domain": detected.get("subscription_domain"),
            "scheme": detected.get("subscription_scheme"),
            "token": detected.get("subscription_token_private"),
            "source": "detected",
        }
        from_detected_env = _subscription_url_from_env_payload(server, detected_env)
        if from_detected_env:
            return from_detected_env

    inventory = _subscription_url_from_inventory(server)
    if inventory:
        return inventory

    detail = "未取得完整订阅 token"
    if errors:
        detail = f"{detail}；{errors[0]}"
    raise VpsSubscriptionUrlError(detail)


def _subscription_url_response(url: Any, source: str) -> dict[str, str] | None:
    value = str(url or "").strip()
    if not value or "<redacted>" in value:
        return None
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return None
    path_parts = [item for item in parts.path.split("/") if item]
    if len(path_parts) < 2 or path_parts[-2] != "sub" or not path_parts[-1] or path_parts[-1] == "<redacted>":
        return None
    masked = mask_subscription_url(value)
    if not masked or masked == value:
        return None
    return {"url": value, "masked_url": masked, "source": redact_text(source)}


def _subscription_url_from_env_payload(server: Server, payload: dict[str, Any]) -> dict[str, str] | None:
    token = str(payload.get("token") or payload.get("subscription_token") or "").strip()
    if not token or "<redacted>" in token:
        return None
    domain = str(payload.get("domain") or payload.get("subscription_domain") or getattr(server, "subscription_domain", "") or "").strip()
    if not domain:
        return None
    scheme = str(payload.get("scheme") or payload.get("subscription_scheme") or getattr(server, "subscription_scheme", "") or "").strip().lower()
    if scheme not in {"http", "https"}:
        scheme = "http" if domain == getattr(server, "host", "") else "https"
    url = f"{scheme}://{domain}/sub/{token}"
    return _subscription_url_response(url, str(payload.get("source") or "remote"))


def _read_remote_subscription_env(server: Server) -> dict[str, str]:
    output = _run_remote_shell_capture(server, _subscription_env_script(), timeout=15, action="订阅配置读取")
    if output["returncode"] != 0:
        error_tail = _tail_text(output["stderr"] or output["stdout"] or "远端读取订阅配置失败")
        raise VpsSubscriptionUrlError(f"远端读取订阅配置失败：{error_tail}")
    payload = _parse_detection_output(output["stdout"])
    payload.setdefault("source", "remote:/opt/sing-box")
    return payload


def _subscription_url_from_inventory(server: Server) -> dict[str, str] | None:
    try:
        inventory_path = resolve_sing_box_inventory_path()
        raw = json.loads(inventory_path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError, json.JSONDecodeError, PermissionError):
        return None
    servers = raw.get("servers") if isinstance(raw, dict) else None
    if not isinstance(servers, list):
        return None
    server_name = str(getattr(server, "name", "") or "").strip().lower()
    server_host = str(getattr(server, "host", "") or "").strip()
    for item in servers:
        if not isinstance(item, dict):
            continue
        item_name = str(item.get("name") or "").strip().lower()
        item_host = str(item.get("ip") or item.get("host") or "").strip()
        if item_name != server_name and item_host != server_host:
            continue
        url = item.get("subscriptionUrl") or item.get("subscription_url")
        response = _subscription_url_response(url, f"inventory:{inventory_path.name}")
        if response:
            return response
    return None


def _run_remote_shell_capture(server: Server, script: str, *, timeout: int, action: str = "网络服务维护") -> dict[str, Any]:
    encoded = script.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")
    if not is_local_server(server):
        return _run_ssh_script(server, script, timeout=timeout, action=action)
    try:
        result = subprocess.run(["sh", "-s"], input=encoded, capture_output=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"returncode": 1, "stdout": "", "stderr": redact_text(str(exc))}
    return {
        "returncode": result.returncode,
        "stdout": _decode_output(result.stdout),
        "stderr": redact_text(_decode_output(result.stderr)),
    }


def lint_sing_box_plus_script() -> dict[str, Any]:
    try:
        inventory_path = resolve_sing_box_inventory_path()
        ops_dir = inventory_path.parent
    except FileNotFoundError:
        ops_dir = Path.cwd().parent.parent / "Sing-Box-Plus" / "ops"
        inventory_path = ops_dir / "servers.local.json"
    script_path = ops_dir / "vpsctl.ps1"
    script_exists = script_path.exists()
    content = script_path.read_text(encoding="utf-8", errors="ignore") if script_exists else ""
    required_commands = ["status", "check-sub", "health", "backup", "upload-script"]
    missing_commands = [item for item in required_commands if item not in content]
    inventory_ok = False
    inventory_detail = str(inventory_path)
    if inventory_path.exists():
        try:
            inventory = read_sing_box_inventory(str(inventory_path))
            inventory_ok = len(inventory["servers"]) > 0
            inventory_detail = f"{len(inventory['servers'])} 台服务器"
        except (FileNotFoundError, ValueError) as exc:
            inventory_detail = str(exc)
    return {
        "script_path": str(script_path),
        "script_exists": script_exists,
        "commands_ok": script_exists and not missing_commands,
        "commands_detail": "命令完整" if script_exists and not missing_commands else f"缺少：{', '.join(missing_commands) or '脚本不存在'}",
        "inventory_ok": inventory_ok,
        "inventory_detail": inventory_detail,
    }


def _configured_count(config: dict[str, Any]) -> int:
    keys = ["node_name", "region_label", "sni", "protocols", "warp_enabled", "web_entry", "subscription_domain"]
    count = 0
    for key in keys:
        value = config.get(key)
        if isinstance(value, list):
            count += 1 if value else 0
        elif value not in (None, ""):
            count += 1
    return count


def _parse_detection_output(output: str) -> dict[str, Any]:
    detected: dict[str, Any] = {}
    for line in output.splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if key:
            detected[key] = value
    return detected


def _enrich_public_subscription(server: Server, detected: dict[str, Any]) -> None:
    private_url = str(detected.pop("subscription_url_private", "") or getattr(server, "subscription_url", "") or "")
    if not private_url:
        return
    expected = str(detected.get("expected_node_host") or getattr(server, "expected_node_host", "") or "")
    blocked = _blocked_domains(server, detected)
    verification = verify_public_subscription(private_url, expected_node_host=expected, blocked_domains=blocked)
    detected["public_subscription"] = verification
    detected["subscription_status"] = verification["status"]
    detected["subscription_total"] = str(verification["node_count"])
    detected["subscription_healthy"] = str(verification["node_count"] if verification["status"] == "available" else 0)
    detected["subscription_url_masked"] = verification["url"]


def _probe_public_origin(client: httpx.Client, subscription_url: str, timeout: float) -> dict[str, Any]:
    parts = urlsplit(subscription_url)
    origin = urlunsplit((parts.scheme, parts.netloc, "", "", ""))
    probes: dict[str, Any] = {}
    for label, path in {"robots_txt": "/robots.txt", "sub_test": "/sub/test", "proxy_test": "/proxy/test"}.items():
        try:
            response = client.get(f"{origin}{path}", timeout=min(timeout, 5.0))
            probes[label] = response.status_code
        except httpx.HTTPError as exc:
            probes[label] = redact_text(str(exc))
    return probes


def _int_or_none(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(float(str(value)))
    except ValueError:
        return None


def _datetime_or_utcnow(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return utcnow()
    return utcnow()


def _json_list(value: Any) -> list[Any]:
    if not value:
        return []
    if isinstance(value, list):
        return value
    try:
        decoded = json.loads(str(value))
    except json.JSONDecodeError:
        return []
    return decoded if isinstance(decoded, list) else []


def _decode_output(value: bytes | str) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return value


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    return any(part in lowered for part in SENSITIVE_KEY_PARTS)


def _blocked_domains(server: Server, detected: dict[str, Any] | None = None) -> list[str]:
    values: list[str] = []
    config = getattr(server, "install_config", None) or {}
    values.extend(_string_list(config.get("blocked_domains")))
    if isinstance(detected, dict):
        values.extend(_string_list(detected.get("blocked_domains")))
    return _unique(values)


def _string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return [str(value).strip()] if str(value).strip() else []


def _unique(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            result.append(value)
    return result


def _operation_step(label: str, status: str = "pending", detail: str = "") -> dict[str, Any]:
    return {"label": label, "status": status, "detail": redact_text(detail)}


def _operation_confirmation(server: Server, operation_type: str, definition: dict[str, Any]) -> dict[str, Any]:
    return {
        "title": definition["title"],
        "message": f"目标服务器：{server.name}；操作会改动远端服务或入口配置。",
        "status": "waiting_confirmation",
        "action": {"operation_type": operation_type, "server_id": server.id},
    }


def _operation_steps_ok(steps: list[dict[str, Any]]) -> bool:
    return bool(steps) and all(item.get("status") == "done" for item in steps)


def _probe_success(probe: dict[str, Any]) -> bool:
    detected = probe.get("detected") or {}
    public_subscription = detected.get("public_subscription") if isinstance(detected.get("public_subscription"), dict) else {}
    return probe.get("status") == "available" and str(public_subscription.get("status") or detected.get("subscription_status") or "") in {
        "",
        "available",
        "unchecked",
    }


def _health_summary(probe: dict[str, Any]) -> str:
    detected = probe.get("detected") or {}
    public_subscription = detected.get("public_subscription") if isinstance(detected.get("public_subscription"), dict) else {}
    node_count = public_subscription.get("node_count") or detected.get("subscription_total") or 0
    sub_status = public_subscription.get("status") or detected.get("subscription_status") or "unchecked"
    return f"SSH {probe.get('status')}；订阅 {sub_status}；节点 {node_count}"


def _subscription_result_detail(public_subscription: dict[str, Any]) -> str:
    if not public_subscription:
        return "未取得公共订阅结果"
    blocked = public_subscription.get("blocked_refs") or []
    blocked_text = "无屏蔽引用" if not blocked else "屏蔽引用 " + ", ".join(f"{item['value']}={item['count']}" for item in blocked)
    return (
        f"HTTP {public_subscription.get('http_status') or '--'}；"
        f"节点 {public_subscription.get('node_count', 0)}；"
        f"预期引用 {public_subscription.get('expected_refs', 0)}；{blocked_text}"
    )


def _failed_operation(
    server: Server,
    operation_type: str,
    definition: dict[str, Any],
    plan: list[dict[str, Any]],
    steps: list[dict[str, Any]],
    error: str,
) -> dict[str, Any]:
    return {
        "title": f"{definition['title']} · {server.name}",
        "task_type": f"vps_{operation_type}",
        "operation_type": operation_type,
        "status": "failed",
        "risk_level": definition["risk_level"],
        "plan": plan,
        "steps": steps,
        "confirmations": [],
        "result": {"error": redact_text(error), "next_step": "按失败步骤修复后重新执行。"},
    }


def _run_remote_shell(server: Server, script: str, *, timeout: int) -> dict[str, Any]:
    output = _run_remote_shell_capture(server, script, timeout=timeout, action="网络服务维护")
    return {
        "returncode": output["returncode"],
        "stdout": redact_text(output["stdout"]),
        "stderr": redact_text(output["stderr"]),
    }


def _subscription_env_script() -> str:
    return r'''
set -u

read_env_value() {
  file="$1"
  key_name="$2"
  [ -r "$file" ] || return 0
  awk -F= -v key_name="$key_name" '
    {
      key=$1
      sub(/^[ \t]*export[ \t]+/, "", key)
      gsub(/^[ \t]+|[ \t]+$/, "", key)
      if (key == key_name) {
        value=$0
        sub(/^[^=]*=/, "", value)
        gsub(/^[ \t]+|[ \t]+$/, "", value)
        sub(/^"/, "", value)
        sub(/"$/, "", value)
        print value
        exit
      }
    }
  ' "$file"
}

sub_env="/opt/sing-box/subserver.env"
main_env="/opt/sing-box/env.conf"

token="$(read_env_value "$sub_env" SUB_TOKEN)"
token_source="$sub_env"
if [ -z "$token" ]; then
  token="$(read_env_value "$main_env" SUB_TOKEN)"
  token_source="$main_env"
fi

domain="$(read_env_value "$sub_env" SUB_DOMAIN)"
domain_source="$sub_env"
if [ -z "$domain" ]; then
  domain="$(read_env_value "$main_env" WEB_DOMAIN)"
  domain_source="$main_env"
fi
if [ -z "$domain" ]; then
  domain="$(read_env_value "$main_env" SUB_DOMAIN)"
  domain_source="$main_env"
fi

scheme="$(read_env_value "$sub_env" SUBSCRIPTION_SCHEME)"
if [ -z "$scheme" ]; then
  scheme="$(read_env_value "$main_env" SUBSCRIPTION_SCHEME)"
fi
if [ -z "$scheme" ]; then
  scheme="$(read_env_value "$main_env" SUB_SCHEME)"
fi

[ -n "$domain" ] && printf 'domain=%s\n' "$domain"
[ -n "$scheme" ] && printf 'scheme=%s\n' "$scheme"
[ -n "$token" ] && printf 'token=%s\n' "$token"
printf 'source=remote:%s+%s\n' "$domain_source" "$token_source"
'''


def _backup_script() -> str:
    return r'''
set -eu
stamp="$(date +%Y%m%d-%H%M%S)"
root="/root/stackpilot-backups"
work="$root/work-$stamp"
archive="$root/stackpilot-config-$stamp.tar.gz"
mkdir -p "$work"
for item in /opt/sing-box /etc/nginx/conf.d /etc/rathole /etc/systemd/system/sing-box.service /etc/systemd/system/cloudflared.service; do
  if [ -e "$item" ]; then
    base="$(basename "$item")"
    cp -a "$item" "$work/$base" 2>/dev/null || true
  fi
done
tar -czf "$archive" -C "$work" . >/dev/null 2>&1
rm -rf "$work"
printf 'backup_path=%s\n' "$archive"
'''


def _sanitize_inventory_server(item: dict[str, Any], defaults: dict[str, Any], blocked_defaults: list[str]) -> dict[str, Any]:
    name = str(item.get("name") or item.get("host") or item.get("ip") or "").strip()
    host = str(item.get("ip") or item.get("host") or "").strip()
    if not name or not host:
        raise ValueError("Sing-Box-Plus 清单服务器缺少 name 或 ip")
    blocked = _unique([*blocked_defaults, *_string_list(item.get("blockedDomains"))])
    return {
        "name": name,
        "host": host,
        "ssh_user": str(item.get("sshUser") or defaults.get("sshUser") or "root"),
        "ssh_port": int(item.get("sshPort") or item.get("port") or 22),
        "region": str(item.get("region") or ""),
        "expected_node_host": str(item.get("expectedNodeHost") or host),
        "subscription_scheme": str(item.get("subscriptionScheme") or ""),
        "subscription_host": str(item.get("subscriptionHost") or ""),
        "notes": str(item.get("notes") or ""),
        "blocked_domains": blocked,
        "has_subscription_url": bool(item.get("subscriptionUrl")),
    }


def _inventory_stackpilot_summary(server: Server) -> dict[str, Any]:
    return {
        "id": server.id,
        "name": server.name,
        "host": server.host,
        "region": server.region,
        "subscription_scheme": getattr(server, "subscription_scheme", None) or "",
        "subscription_host": server.subscription_domain or "",
        "expected_node_host": getattr(server, "expected_node_host", None) or "",
    }


def _inventory_diffs(server: Server, item: dict[str, Any]) -> list[dict[str, str]]:
    checks = [
        ("host", server.host, item["host"]),
        ("region", server.region or "", item["region"]),
        ("subscription_scheme", getattr(server, "subscription_scheme", None) or "", item["subscription_scheme"]),
        ("subscription_host", server.subscription_domain or "", item["subscription_host"]),
        ("expected_node_host", getattr(server, "expected_node_host", None) or "", item["expected_node_host"]),
    ]
    return [
        {"field": field, "stackpilot": str(left or ""), "inventory": str(right or "")}
        for field, left, right in checks
        if str(left or "") != str(right or "")
    ]


def _append_stackpilot_servers_to_inventory(
    raw_inventory: dict[str, Any],
    servers: list[Server],
    inventory: dict[str, Any],
    *,
    selected_names: set[str],
) -> int:
    raw_servers = raw_inventory.get("servers")
    if not isinstance(raw_servers, list):
        raise ValueError("Sing-Box-Plus 清单缺少 servers 数组")
    inventory_names = {str(item["name"]).lower() for item in inventory["servers"]}
    inventory_hosts = {str(item["host"]) for item in inventory["servers"]}
    exported = 0
    for server in servers:
        if is_deployment_host(server):
            continue
        name = str(server.name or "").strip()
        host = str(server.host or "").strip()
        if not name or not host:
            continue
        if selected_names and name.lower() not in selected_names:
            continue
        if name.lower() in inventory_names or host in inventory_hosts:
            continue
        raw_servers.append(_inventory_entry_from_stackpilot(server, inventory.get("defaults", {})))
        inventory_names.add(name.lower())
        inventory_hosts.add(host)
        exported += 1
    return exported


def _inventory_entry_from_stackpilot(server: Server, defaults: dict[str, Any]) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "name": str(server.name).strip(),
        "ip": str(server.host).strip(),
    }
    if getattr(server, "port", 22) != 22:
        entry["sshPort"] = int(server.port)
    default_user = str(defaults.get("ssh_user") or "root")
    if str(getattr(server, "ssh_user", "") or "root") != default_user:
        entry["sshUser"] = str(server.ssh_user)
    if getattr(server, "region", None):
        entry["region"] = str(server.region)
    expected_host = str(getattr(server, "expected_node_host", None) or server.host).strip()
    if expected_host:
        entry["expectedNodeHost"] = expected_host
    subscription_scheme = str(getattr(server, "subscription_scheme", None) or "").strip()
    if subscription_scheme:
        entry["subscriptionScheme"] = subscription_scheme
    subscription_host = str(getattr(server, "subscription_domain", None) or "").strip()
    if subscription_host:
        entry["subscriptionHost"] = subscription_host
    notes = str(getattr(server, "notes", None) or "").strip()
    entry["notes"] = notes or "StackPilot 自动同步"
    blocked_domains = _server_blocked_domains(server)
    if blocked_domains:
        entry["blockedDomains"] = blocked_domains
    return entry


def _server_blocked_domains(server: Server) -> list[str]:
    config = getattr(server, "install_config", None) or {}
    if not isinstance(config, dict):
        return []
    blocked = config.get("blocked_domains")
    if not isinstance(blocked, list):
        return []
    return _unique([str(item).strip() for item in blocked if str(item).strip()])


def _apply_inventory_server(server: Server, item: dict[str, Any]) -> None:
    server.name = item["name"]
    server.host = item["host"]
    server.port = item["ssh_port"]
    server.auth_type = "ssh-key"
    server.ssh_user = item["ssh_user"]
    server.provider = server.provider or "Sing-Box-Plus"
    server.region = item["region"] or server.region
    server.subscription_domain = item["subscription_host"] or server.subscription_domain
    server.subscription_scheme = item["subscription_scheme"] or server.subscription_scheme
    server.expected_node_host = item["expected_node_host"] or server.expected_node_host
    if item["notes"]:
        server.notes = item["notes"]
    tags = list(server.tags or [])
    if "sing-box-plus" not in tags:
        tags.append("sing-box-plus")
    server.tags = tags
    config = dict(server.install_config or {})
    config["inventory"] = {
        "source": "sing-box-plus",
        "name": item["name"],
        "blocked_domains": item["blocked_domains"],
        "has_subscription_url": item["has_subscription_url"],
    }
    config["blocked_domains"] = item["blocked_domains"]
    server.install_config = scrub_sensitive_payload(config)


def _detection_script() -> str:
    return r'''
servicestate() {
  svc="$1"
  proc="$2"
  if command -v systemctl >/dev/null 2>&1; then
    state="$(systemctl is-active "$svc" 2>/dev/null || true)"
    case "$state" in
      active) echo "running"; return ;;
      failed) echo "failed"; return ;;
      inactive|deactivating) echo "disabled"; return ;;
    esac
  fi
  if command -v pgrep >/dev/null 2>&1 && pgrep -x "$proc" >/dev/null 2>&1; then
    echo "running"
  else
    echo "unknown"
  fi
}

if [ -r /etc/os-release ]; then
  . /etc/os-release
  os_value="${PRETTY_NAME:-$NAME}"
else
  os_value="$(uname -s 2>/dev/null || true)"
fi
printf 'os=%s\n' "$os_value"
printf 'arch=%s\n' "$(uname -m 2>/dev/null || true)"
printf 'load_15m=%s\n' "$(awk '{print $3}' /proc/loadavg 2>/dev/null || true)"
printf 'memory_percent=%s\n' "$(awk '/MemTotal/ {t=$2} /MemAvailable/ {a=$2} END { if (t > 0) printf "%.0f", (t-a)*100/t }' /proc/meminfo 2>/dev/null || true)"
printf 'disk_percent=%s\n' "$(df -P / 2>/dev/null | awk 'NR==2 {gsub("%", "", $5); print $5}' || true)"
printf 'sing_box_status=%s\n' "$(servicestate sing-box sing-box)"
sing_box_version="$(sing-box version 2>/dev/null | head -n 1 || true)"
printf 'sing_box_version=%s\n' "$sing_box_version"
printf 'nginx_status=%s\n' "$(servicestate nginx nginx)"
nginx_version="$(nginx -v 2>&1 | head -n 1 | sed 's#nginx version: ##' || true)"
printf 'nginx_version=%s\n' "$nginx_version"
if command -v python3 >/dev/null 2>&1; then
python3 - <<'PY'
import base64
import json
import os
import pathlib
import re
import socket
import ssl
from datetime import datetime, timezone


def emit(key, value):
    if value not in (None, ""):
        print(f"{key}={value}")


def read_env(path):
    values = {}
    file_path = pathlib.Path(path)
    if not file_path.exists():
        return values
    for raw_line in file_path.read_text(errors="ignore").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip("\"'")
    return values


def decode_subscription(raw):
    text = raw.decode("utf-8", "ignore").strip()
    if "://" in text:
        return text
    compact = "".join(text.split())
    if not compact:
        return ""
    try:
        compact += "=" * ((4 - len(compact) % 4) % 4)
        decoded = base64.b64decode(compact, validate=False).decode("utf-8", "ignore").strip()
    except Exception:
        return text
    return decoded if "://" in decoded else text


def subscription_count(path):
    if not path:
        return 0
    file_path = pathlib.Path(path)
    if not file_path.exists():
        return 0
    decoded = decode_subscription(file_path.read_bytes())
    return len([line for line in decoded.splitlines() if "://" in line and not line.lstrip().startswith("#")])


def protocol_label(inbound_type):
    return {
        "vless": "VLESS",
        "vmess": "VMess",
        "trojan": "Trojan",
        "hysteria2": "Hysteria2",
        "shadowsocks": "Shadowsocks",
        "tuic": "TUIC",
        "anytls": "AnyTLS",
    }.get(str(inbound_type), str(inbound_type))


def config_summary():
    config_path = pathlib.Path("/opt/sing-box/config.json")
    if not config_path.exists():
        return [], [], []
    try:
        data = json.loads(config_path.read_text(errors="ignore"))
    except Exception:
        return [], [], []
    nodes = []
    protocols = []
    sni_candidates = []
    for inbound in data.get("inbounds") or []:
        if not isinstance(inbound, dict):
            continue
        inbound_type = inbound.get("type")
        tag = inbound.get("tag")
        port = inbound.get("listen_port")
        if not inbound_type or not tag or not port:
            continue
        tls = inbound.get("tls") if isinstance(inbound.get("tls"), dict) else {}
        reality = tls.get("reality") if isinstance(tls.get("reality"), dict) else {}
        handshake = reality.get("handshake") if isinstance(reality.get("handshake"), dict) else {}
        sni = tls.get("server_name") or handshake.get("server")
        if sni:
            sni_candidates.append(str(sni))
        label = "VLESS King" if tag == "vless-reality-king" else protocol_label(inbound_type)
        if label not in protocols:
            protocols.append(label)
        nodes.append({
            "tag": str(tag),
            "type": label,
            "port": int(port),
            "sni": str(sni) if sni else "",
            "warp": str(tag).endswith("-warp"),
        })
    return nodes, protocols, sni_candidates


def certificate_days(domain):
    if not domain:
        return None
    try:
        context = ssl.create_default_context()
        with socket.create_connection((domain, 443), timeout=6) as sock:
            with context.wrap_socket(sock, server_hostname=domain) as wrapped:
                cert = wrapped.getpeercert()
        expires = datetime.strptime(cert["notAfter"], "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
        return int((expires - datetime.now(timezone.utc)).total_seconds() // 86400)
    except Exception:
        return None



def mask_url(url):
    return re.sub(r"(?i)(/sub/)[^/?#\s]+", r"\1<redacted>", url)


sub_env = read_env("/opt/sing-box/subserver.env")
main_env = read_env("/opt/sing-box/env.conf")
target_host = os.environ.get("TARGET_HOST", "")
inventory_host = os.environ.get("SUBSCRIPTION_HOST", "").strip()
inventory_scheme = os.environ.get("SUBSCRIPTION_SCHEME", "").strip()
expected_node_host = os.environ.get("EXPECTED_NODE_HOST", "").strip() or target_host
blocked_domains = os.environ.get("BLOCKED_DOMAINS", "").strip()
domain = inventory_host or sub_env.get("SUB_DOMAIN") or main_env.get("WEB_DOMAIN") or main_env.get("SUB_DOMAIN") or ""
token = sub_env.get("SUB_TOKEN") or main_env.get("SUB_TOKEN", "")
sub_file = sub_env.get("SUB_FILE", "")
scheme = inventory_scheme
if not scheme:
    scheme = "http" if domain and domain == target_host else "https"
if domain:
    emit("subscription_domain", domain)
    emit("subscription_scheme", scheme)
    emit("expected_node_host", expected_node_host)
    emit("public_endpoint", f"{scheme}://{domain}")
if blocked_domains:
    emit("blocked_domains", blocked_domains)
if domain and token:
    private_url = f"{scheme}://{domain}/sub/{token}"
    emit("subscription_url_private", private_url)
    emit("subscription_url_masked", mask_url(private_url))
total = subscription_count(sub_file)
if domain or token or sub_file:
    emit("subscription_total", total)
    emit("subscription_healthy", total if total > 0 else 0)
    emit("subscription_status", "available" if total > 0 else "warning")

nodes, protocols, sni_candidates = config_summary()
if nodes:
    emit("detected_nodes_json", json.dumps(nodes, separators=(",", ":")))
if protocols:
    emit("detected_protocols_json", json.dumps(protocols, separators=(",", ":")))
sni = main_env.get("REALITY_SERVER") or next((item for item in sni_candidates if item), "")
emit("sni", sni)

days = certificate_days(domain)
if days is not None:
    emit("certificate_days", days)
PY
fi
if [ -n "$CERT_DOMAIN" ] && command -v openssl >/dev/null 2>&1; then
  end_date="$(echo | timeout 8 openssl s_client -servername "$CERT_DOMAIN" -connect "$CERT_DOMAIN:443" 2>/dev/null | openssl x509 -noout -enddate 2>/dev/null | cut -d= -f2- || true)"
  if [ -n "$end_date" ]; then
    end_ts="$(date -d "$end_date" +%s 2>/dev/null || true)"
    now_ts="$(date +%s 2>/dev/null || true)"
    if [ -n "$end_ts" ] && [ -n "$now_ts" ]; then
      printf 'certificate_days=%s\n' "$(( (end_ts - now_ts) / 86400 ))"
    fi
  fi
fi
'''
