from __future__ import annotations

import asyncio
import time
from datetime import datetime
from typing import Any

from fastapi import HTTPException, status
from fastapi.encoders import jsonable_encoder
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.models import OpsBatch, OpsBatchTarget, Server, utcnow
from app.services.runner_service import RunnerService, command_risk_level
from app.services.target_service import TargetScope, resolve_target_scope
from app.services.vps_service import serialize_server


READONLY_BATCH_OPERATIONS = {"connectivity-check", "resource-check", "systemd-status", "broadcast-command"}


async def create_ops_batch(
    session: AsyncSession,
    *,
    target_scope: TargetScope | dict[str, Any] | str,
    operation_type: str,
    params: dict[str, Any] | None = None,
    concurrency: int = 3,
    created_by: str | None = None,
    confirmed: bool = False,
) -> OpsBatch:
    operation = operation_type.strip()
    if operation not in READONLY_BATCH_OPERATIONS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不支持的批量任务类型")
    payload = params or {}
    resolution = await resolve_target_scope(session, target_scope, allow_multi=True)
    risk_level = _batch_risk_level(operation, payload)
    waiting_confirmation = risk_level != "low" and not confirmed
    batch = OpsBatch(
        title=_batch_title(operation, payload),
        target_scope=resolution.scope.to_payload(),
        operation_type=operation,
        status="waiting_confirmation" if waiting_confirmation else "running",
        risk_level=risk_level,
        plan=_batch_plan(operation, payload, resolution.server_ids),
        confirmation=_batch_confirmation(operation, payload, resolution.servers) if waiting_confirmation else {},
        concurrency=max(1, min(int(concurrency or 3), 10)),
        created_by=created_by,
    )
    session.add(batch)
    await session.flush()
    targets = [
        OpsBatchTarget(
            batch_id=batch.id,
            server_id=server.id,
            status="waiting_confirmation" if waiting_confirmation else "queued",
            result={"server": jsonable_encoder(serialize_server(server))},
        )
        for server in resolution.servers
    ]
    for target in targets:
        session.add(target)
    await session.flush()
    if waiting_confirmation:
        await session.refresh(batch)
        return batch
    await _run_targets(session, batch, resolution.servers, targets, payload)
    await session.refresh(batch)
    return batch


async def retry_failed_targets(session: AsyncSession, batch_id: int) -> OpsBatch:
    batch = await get_ops_batch(session, batch_id)
    if batch.risk_level != "low":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="该任务需要重新确认后执行")
    targets = (
        await session.execute(select(OpsBatchTarget).where(OpsBatchTarget.batch_id == batch.id, OpsBatchTarget.status == "failed"))
    ).scalars().all()
    if not targets:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="没有失败目标可重试")
    servers = (await session.execute(select(Server).where(Server.id.in_([target.server_id for target in targets])))).scalars().all()
    payload = _params_from_plan(batch.plan)
    batch.status = "running"
    session.add(batch)
    await _run_targets(session, batch, list(servers), list(targets), payload)
    await session.refresh(batch)
    return batch


async def list_ops_batches(session: AsyncSession, *, limit: int = 50) -> list[dict[str, Any]]:
    batches = (await session.execute(select(OpsBatch).order_by(desc(OpsBatch.created_at), desc(OpsBatch.id)).limit(limit))).scalars().all()
    summaries = await _batch_summaries(session, [batch.id for batch in batches])
    return [
        await serialize_batch(session, batch, include_targets=False, summary=summaries.get(batch.id))
        for batch in batches
    ]


async def get_ops_batch(session: AsyncSession, batch_id: int) -> OpsBatch:
    batch = await session.get(OpsBatch, batch_id)
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="批量任务不存在")
    return batch


async def serialize_batch(
    session: AsyncSession,
    batch: OpsBatch,
    *,
    include_targets: bool = True,
    summary: dict[str, int] | None = None,
) -> dict[str, Any]:
    payload = {
        "id": batch.id,
        "title": batch.title,
        "target_scope": batch.target_scope,
        "operation_type": batch.operation_type,
        "status": batch.status,
        "risk_level": batch.risk_level,
        "plan": batch.plan,
        "confirmation": batch.confirmation,
        "concurrency": batch.concurrency,
        "created_by": batch.created_by,
        "created_at": batch.created_at,
        "updated_at": batch.updated_at,
        "targets": [],
        "summary": summary if summary is not None else await batch_summary(session, batch.id),
    }
    if include_targets:
        targets = (
            await session.execute(select(OpsBatchTarget).where(OpsBatchTarget.batch_id == batch.id).order_by(OpsBatchTarget.id))
        ).scalars().all()
        payload["targets"] = [serialize_batch_target(target) for target in targets]
    return payload


def _empty_batch_summary() -> dict[str, int]:
    return {
        "total": 0,
        "success": 0,
        "failed": 0,
        "waiting_confirmation": 0,
        "running": 0,
        "queued": 0,
    }


async def _batch_summaries(session: AsyncSession, batch_ids: list[int]) -> dict[int, dict[str, int]]:
    if not batch_ids:
        return {}
    rows = (
        await session.execute(
            select(OpsBatchTarget.batch_id, OpsBatchTarget.status, func.count(OpsBatchTarget.id))
            .where(OpsBatchTarget.batch_id.in_(batch_ids))
            .group_by(OpsBatchTarget.batch_id, OpsBatchTarget.status)
        )
    ).all()
    summaries = {batch_id: _empty_batch_summary() for batch_id in batch_ids}
    for batch_id, target_status, count in rows:
        bucket = summaries.setdefault(int(batch_id), _empty_batch_summary())
        qty = int(count or 0)
        bucket["total"] += qty
        if target_status != "total" and target_status in bucket:
            bucket[target_status] += qty
    return summaries


async def batch_summary(session: AsyncSession, batch_id: int) -> dict[str, int]:
    return (await _batch_summaries(session, [batch_id])).get(batch_id, _empty_batch_summary())


def serialize_batch_target(target: OpsBatchTarget) -> dict[str, Any]:
    return {
        "id": target.id,
        "batch_id": target.batch_id,
        "server_id": target.server_id,
        "status": target.status,
        "started_at": target.started_at,
        "finished_at": target.finished_at,
        "duration_ms": target.duration_ms,
        "stdout_summary": target.stdout_summary,
        "stderr_summary": target.stderr_summary,
        "exit_code": target.exit_code,
        "result": target.result,
        "created_at": target.created_at,
        "updated_at": target.updated_at,
    }


async def _run_targets(
    session: AsyncSession,
    batch: OpsBatch,
    servers: list[Server],
    targets: list[OpsBatchTarget],
    params: dict[str, Any],
) -> None:
    server_map = {server.id: server for server in servers}
    runner_service = RunnerService()
    prepared: list[tuple[OpsBatchTarget, Server, Any]] = []
    for target in targets:
        server = server_map.get(target.server_id) or await session.get(Server, target.server_id)
        if server is None:
            target.status = "failed"
            target.stderr_summary = "目标服务器不存在"
            target.finished_at = utcnow()
            session.add(target)
            continue
        try:
            runner = await runner_service.runner_for(session, server)
        except HTTPException as exc:
            target.status = "failed"
            target.stderr_summary = str(exc.detail)
            target.result = {"server": jsonable_encoder(serialize_server(server)), "detail": {"error": exc.detail}}
            target.finished_at = utcnow()
            session.add(target)
            continue
        except Exception as exc:
            target.status = "failed"
            target.stderr_summary = str(exc)
            target.result = {"server": jsonable_encoder(serialize_server(server)), "detail": {"error": str(exc)}}
            target.finished_at = utcnow()
            session.add(target)
            continue
        target.status = "running"
        target.started_at = utcnow()
        session.add(target)
        prepared.append((target, server, runner))

    await session.flush()

    semaphore = asyncio.Semaphore(max(1, int(batch.concurrency or 3)))

    async def execute_prepared(
        item: tuple[OpsBatchTarget, Server, Any],
    ) -> tuple[OpsBatchTarget, Server, datetime, datetime, int, Any, BaseException | None]:
        target, server, runner = item
        async with semaphore:
            started_at = utcnow()
            started = time.perf_counter()
            try:
                result = await run_in_threadpool(_execute_batch_operation, runner, batch.operation_type, params)
                error: BaseException | None = None
            except Exception as exc:
                result = None
                error = exc
            finished_at = utcnow()
            duration_ms = max(1, round((time.perf_counter() - started) * 1000))
            return target, server, started_at, finished_at, duration_ms, result, error

    outcomes = await asyncio.gather(*(execute_prepared(item) for item in prepared)) if prepared else []
    for target, server, started_at, finished_at, duration_ms, result, error in outcomes:
        target.started_at = started_at
        target.finished_at = finished_at
        target.duration_ms = duration_ms
        if error is None:
            payload = result.to_payload()
            target.status = "success" if payload["status"] == "success" else "failed"
            target.exit_code = payload["exit_code"]
            target.stdout_summary = payload["stdout_summary"]
            target.stderr_summary = payload["stderr_summary"]
            target.result = {"server": jsonable_encoder(serialize_server(server)), "detail": payload["detail"]}
        elif isinstance(error, HTTPException):
            target.status = "failed"
            target.stderr_summary = str(error.detail)
            target.result = {"server": jsonable_encoder(serialize_server(server)), "detail": {"error": error.detail}}
        else:
            target.status = "failed"
            target.stderr_summary = str(error)
            target.result = {"server": jsonable_encoder(serialize_server(server)), "detail": {"error": str(error)}}
        session.add(target)

    statuses = [target.status for target in targets]
    if statuses and all(item == "success" for item in statuses):
        batch.status = "success"
    elif any(item == "success" for item in statuses):
        batch.status = "partial_success"
    else:
        batch.status = "failed"
    session.add(batch)
    await session.flush()


def _execute_batch_operation(runner, operation_type: str, params: dict[str, Any]):
    if operation_type == "connectivity-check":
        return runner.connection_probe()
    if operation_type == "resource-check":
        return runner.resource_probe()
    if operation_type == "systemd-status":
        return runner.systemd_status(str(params.get("service") or "ssh"))
    if operation_type == "broadcast-command":
        return runner.low_risk_command(str(params.get("command") or ""), timeout=20)
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不支持的批量任务类型")


def _batch_risk_level(operation_type: str, params: dict[str, Any]) -> str:
    if operation_type == "broadcast-command":
        return command_risk_level(str(params.get("command") or ""))
    if operation_type == "systemd-status":
        return "low"
    return "low"


def _batch_title(operation_type: str, params: dict[str, Any]) -> str:
    if operation_type == "connectivity-check":
        return "批量连通性检查"
    if operation_type == "resource-check":
        return "批量资源检查"
    if operation_type == "systemd-status":
        return f"批量查看服务：{params.get('service') or 'ssh'}"
    if operation_type == "broadcast-command":
        return "广播命令"
    return operation_type


def _batch_plan(operation_type: str, params: dict[str, Any], server_ids: list[int]) -> list[dict[str, Any]]:
    return [
        {"label": "解析目标", "status": "done", "detail": f"{len(server_ids)} 台服务器"},
        {"label": "预检风险", "status": "done", "detail": _batch_risk_level(operation_type, params)},
        {"label": "执行任务", "status": "pending", "detail": json_safe_params(params)},
        {"label": "汇总结果", "status": "pending", "detail": "逐目标结果矩阵"},
    ]


def _batch_confirmation(operation_type: str, params: dict[str, Any], servers: list[Server]) -> dict[str, Any]:
    return {
        "operation_type": operation_type,
        "risk_level": _batch_risk_level(operation_type, params),
        "params": json_safe_params(params),
        "servers": [{"id": server.id, "name": server.name, "host": server.host} for server in servers],
    }


def json_safe_params(params: dict[str, Any]) -> dict[str, Any]:
    return {str(key): value for key, value in params.items() if isinstance(value, (str, int, float, bool, type(None)))}


def _params_from_plan(plan: list[dict[str, Any]]) -> dict[str, Any]:
    for item in plan:
        detail = item.get("detail")
        if isinstance(detail, dict):
            return detail
    return {}
