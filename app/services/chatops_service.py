from __future__ import annotations

import re
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.services.docker_service import container_action, remove_container
from app.services.batch_service import create_ops_batch, serialize_batch
from app.services.runner_service import is_local_server
from app.services.task_service import step
from app.services.target_service import TargetScope, capabilities_for_servers, capability_status, resolve_target_scope


CHATOPS_DOCKER_TARGET_UNAVAILABLE = "当前目标不支持容器变更，请切换具备 Docker 能力的服务器或重新探测能力。"


async def run_chatops(session: AsyncSession, message: str, target_scope: TargetScope) -> dict:
    normalized = message.strip()
    resolution = await resolve_target_scope(session, target_scope, allow_multi=True)
    confirmation_payload = _high_risk_container_request(normalized)
    if confirmation_payload is not None:
        if len(resolution.servers) != 1:
            return _chatops_unavailable(
                normalized,
                "请选择单台 Docker 目标服务器后执行容器变更。",
                step("识别目标", "failed", f"{len(resolution.servers)} 台服务器"),
            )
        target = resolution.servers[0]
        capabilities = await capabilities_for_servers(session, [target.id])
        if not is_local_server(target) or capability_status(capabilities.get(target.id, {}), "docker") != "available":
            return _chatops_unavailable(
                normalized,
                CHATOPS_DOCKER_TARGET_UNAVAILABLE,
                step("检查目标", "failed", target.name),
            )
        action_payload = _chatops_action_payload(confirmation_payload, target_scope)
        if action_payload is None:
            return _chatops_unavailable(
                normalized,
                "请在当前目标的容器列表选择具体容器后执行该操作。",
                step("确认对象", "failed", "未指定容器"),
            )
        confirmations = [
            {
                "title": confirmation_payload["title"],
                "message": f"目标服务器：{target.name}",
                "status": "pending",
                "action": action_payload,
            }
        ]
        return {
            "answer": "已识别容器变更，请确认目标和容器后执行。",
            "confirmations": confirmations,
            "operation": {
                "status": "waiting_confirmation",
                "risk_level": "high",
                "steps": [
                    step("识别目标", "done", target.name),
                    step("确认影响", "waiting_confirmation", "等待管理员确认"),
                    step("执行操作", "pending", "确认后执行"),
                    step("验证结果", "pending", "执行后查看任务结果"),
                ],
            },
        }

    operation_type, params = _chatops_readonly_operation(normalized)
    batch = await create_ops_batch(
        session,
        target_scope=target_scope,
        operation_type=operation_type,
        params=params,
        concurrency=3,
        created_by="chatops",
    )
    batch_payload = await serialize_batch(session, batch)
    summary = batch_payload["summary"]
    answer = f"已为 {len(resolution.servers)} 台目标创建任务：{batch.title}。成功 {summary['success']} 台，失败 {summary['failed']} 台。"
    result = {
        "message": normalized,
        "answer": answer,
        "batch": batch_payload,
    }
    steps = [
        step("解析目标", "done", f"{len(resolution.servers)} 台服务器"),
        step("创建任务", "done", batch.title),
        step("汇总结果", "done", f"成功 {summary['success']} 台，失败 {summary['failed']} 台"),
    ]
    return {"operation": {"status": batch.status, "risk_level": batch.risk_level, "steps": steps}, **result}


async def approve_chatops_action(session: AsyncSession, action: dict[str, Any]) -> dict[str, Any]:
    await _ensure_chatops_docker_target(session, action)
    result = await run_in_threadpool(_run_chatops_action, action)
    return {
        "answer": "操作已执行，请刷新容器列表确认最新状态。",
        "result": result,
        "operation": {
            "status": "success",
            "risk_level": "high",
            "steps": [
                step("确认影响", "done", _chatops_action_detail(action)),
                step("执行操作", "done", _chatops_action_detail(action)),
                step("验证结果", "success", "操作请求已完成"),
            ],
        },
    }


def _chatops_unavailable(message: str, answer: str, failed_step: dict[str, Any]) -> dict[str, Any]:
    return {
        "message": message,
        "answer": answer,
        "operation": {
            "status": "unavailable",
            "risk_level": "high",
            "steps": [
                failed_step,
                step("执行操作", "pending", "等待可用目标"),
                step("验证结果", "pending", "执行后查看任务结果"),
            ],
        },
    }


def _high_risk_container_request(message: str) -> dict | None:
    lowered = message.lower()
    action = ""
    title = ""
    if "删除" in message and "容器" in message:
        action = "remove"
        title = "删除容器"
    elif ("重启" in message or "restart" in lowered) and "容器" in message:
        action = "restart"
        title = "重启容器"
    elif ("停止" in message or "stop" in lowered) and "容器" in message:
        action = "stop"
        title = "停止容器"
    if not action:
        return None
    return {"title": title, "operation": action, "container_ref": _container_ref_from_message(message)}


def _chatops_action_payload(confirmation: dict[str, Any], target_scope: TargetScope) -> dict[str, Any] | None:
    container_ref = str(confirmation.get("container_ref") or "").strip()
    if not container_ref:
        return None
    operation = str(confirmation.get("operation") or "")
    if operation == "remove":
        return {
            "type": "remove_container",
            "target_scope": target_scope.to_payload(),
            "container_id": container_ref,
            "container_name": container_ref,
            "force": False,
        }
    return {
        "type": "container_action",
        "target_scope": target_scope.to_payload(),
        "container_id": container_ref,
        "container_name": container_ref,
        "action": operation,
    }


def _container_ref_from_message(message: str) -> str:
    patterns = (
        r"(?:删除|移除|重启|停止)\s*容器\s*([A-Za-z0-9][A-Za-z0-9_.:-]{0,127})",
        r"\b(?:restart|stop|remove|delete)\s+(?:container\s+)?([A-Za-z0-9][A-Za-z0-9_.:-]{0,127})\b",
    )
    for pattern in patterns:
        match = re.search(pattern, message, re.IGNORECASE)
        if not match:
            continue
        value = match.group(1).strip()
        if value.lower() not in {"all", "container", "containers"} and value not in {"所有", "全部"}:
            return value
    return ""


async def _ensure_chatops_docker_target(session: AsyncSession, action: dict[str, Any]) -> None:
    target_scope = action.get("target_scope")
    if not target_scope:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="请从当前目标重新发起确认")
    resolution = await resolve_target_scope(session, target_scope, allow_multi=False)
    target = resolution.servers[0]
    capabilities = await capabilities_for_servers(session, [target.id])
    if not is_local_server(target) or capability_status(capabilities.get(target.id, {}), "docker") != "available":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=CHATOPS_DOCKER_TARGET_UNAVAILABLE)


def _run_chatops_action(action: dict[str, Any]) -> dict[str, Any]:
    action_type = str(action.get("type") or "")
    if action_type == "container_action":
        container_id = str(action.get("container_id") or "")
        operation = str(action.get("action") or "")
        if operation not in {"start", "stop", "restart"}:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不支持的容器操作")
        return container_action(container_id, operation)
    if action_type == "remove_container":
        container_id = str(action.get("container_id") or "")
        return remove_container(container_id, bool(action.get("force")))
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不支持的确认操作")


def _chatops_action_detail(action: dict[str, Any]) -> str:
    return " ".join(
        part
        for part in (
            str(action.get("container_name") or action.get("container_id") or ""),
            str(action.get("action") or action.get("type") or ""),
        )
        if part
    )


def _chatops_readonly_operation(message: str) -> tuple[str, dict[str, Any]]:
    lowered = message.lower()
    if "systemd" in lowered or "服务" in message or "nginx" in lowered or "ssh" in lowered:
        service = "nginx" if "nginx" in lowered else "ssh"
        return "systemd-status", {"service": service}
    if "连通" in message or "连接" in message or "ssh" in lowered:
        return "connectivity-check", {}
    return "resource-check", {}
