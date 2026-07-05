from __future__ import annotations

from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.services.docker_service import container_action, list_containers, remove_container
from app.services.monitor_service import monitoring_payload
from app.services.task_service import step


async def run_chatops(session: AsyncSession, message: str) -> dict:
    _ = session
    normalized = message.strip()
    confirmation_payload = _high_risk_container_request(normalized)
    if confirmation_payload is not None:
        confirmations = [
            {
                "title": confirmation_payload["title"],
                "message": f"目标容器：{confirmation_payload['container_name']}",
                "status": "pending",
                "action": confirmation_payload["action"],
            }
        ]
        return {
            "answer": "已识别高风险容器操作，请确认影响范围后执行。",
            "confirmations": confirmations,
            "operation": {
                "status": "waiting_confirmation",
                "risk_level": "high",
                "steps": [
                    step("识别目标", "done", confirmation_payload["container_name"]),
                    step("确认影响", "waiting_confirmation", "等待管理员确认"),
                    step("执行操作", "pending", "确认后执行"),
                    step("验证结果", "pending", "执行后刷新容器状态"),
                ],
            },
        }

    plan = [
        step("读取服务器与 Docker 状态"),
        step("识别异常容器和资源压力"),
        step("生成检查结论"),
    ]
    _ = plan
    containers = list_containers(all_containers=True)
    monitoring = monitoring_payload()
    abnormal = [item for item in containers if item["status"] != "running" or item.get("health") == "unhealthy"]
    high_memory = [
        item
        for item in containers
        if (item.get("stats", {}).get("memory_percent") or 0) >= 75 and item["status"] == "running"
    ]
    summary_parts = [
        f"当前 Docker 容器 {len(containers)} 个，运行中 {sum(1 for item in containers if item['status'] == 'running')} 个。",
        f"CPU 使用率 {monitoring['system']['cpu_percent']}%，内存使用率 {monitoring['system']['memory']['percent']}%，磁盘使用率 {monitoring['system']['disk']['percent']}%。",
    ]
    if abnormal:
        summary_parts.append("需要关注的容器：" + "、".join(item["name"] for item in abnormal[:6]) + "。")
    if high_memory:
        summary_parts.append("内存占用较高：" + "、".join(item["name"] for item in high_memory[:6]) + "。")
    if not abnormal and not high_memory:
        summary_parts.append("未发现异常容器或明显资源压力。")

    steps = [
        step("读取服务器与 Docker 状态", "done", "已获取系统指标和容器列表"),
        step("识别异常容器和资源压力", "done", f"异常 {len(abnormal)} 个，高内存 {len(high_memory)} 个"),
        step("生成检查结论", "done", "已生成"),
    ]
    result = {
        "message": normalized,
        "answer": "\n".join(summary_parts),
        "abnormal_containers": abnormal,
        "high_memory_containers": high_memory,
        "monitoring": monitoring,
    }
    return {"operation": {"status": "success", "risk_level": "low", "steps": steps}, **result}


async def approve_chatops_action(action: dict[str, Any]) -> dict[str, Any]:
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
    containers = list_containers(all_containers=True)
    target = None
    for item in containers:
        name = str(item["name"])
        image = str(item["image"])
        if name.lower() in lowered or any(part and part in lowered for part in name.lower().split("-")) or image.lower() in lowered:
            target = item
            break
    if target is None:
        return None
    if action == "remove":
        action_payload = {"type": "remove_container", "container_id": target["id"], "container_name": target["name"], "force": target["status"] == "running"}
    else:
        action_payload = {"type": "container_action", "container_id": target["id"], "container_name": target["name"], "action": action}
    return {"title": title, "container_name": target["name"], "action": action_payload}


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
