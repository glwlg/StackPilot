from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.database import get_session
from app.core.deps import get_current_user
from app.services.monitor_service import container_stats_payload, monitoring_payload, remote_monitoring_payload
from app.services.network_monitor_service import NETWORK_PROBE_COMMAND, local_network_snapshot, remote_network_snapshot
from app.services.runner_service import RunnerService, is_local_server
from app.services.target_service import capabilities_for_servers, capability_status, resolve_target_context, resolve_target_scope

router = APIRouter(prefix="/monitoring", tags=["monitoring"], dependencies=[Depends(get_current_user)])


@router.get("")
async def monitoring(
    include_container_stats: bool = False,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    resolution, target = await _monitor_target(session, target_scope)
    if is_local_server(target):
        payload = await run_in_threadpool(monitoring_payload, include_container_stats=include_container_stats)
    else:
        runner = await RunnerService().runner_for(session, target)
        probe = await run_in_threadpool(runner.resource_probe)
        if probe.status != "success":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="当前目标监控采集失败，请检查 SSH 凭据、主机指纹和连接状态。",
            )
        payload = remote_monitoring_payload(probe)
    payload["target_context"] = await resolve_target_context(
        session,
        target_scope,
        required_capability="metrics",
        allow_multi=False,
        resolution=resolution,
    )
    return payload


@router.get("/container-stats")
async def container_stats(
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    _resolution, target = await _monitor_target(session, target_scope)
    if is_local_server(target):
        return await run_in_threadpool(container_stats_payload)
    return {"top_containers": [], "alerts": []}


@router.get("/network")
async def network_monitoring(
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    _resolution, target = await _monitor_target(session, target_scope)
    if is_local_server(target):
        return await run_in_threadpool(local_network_snapshot)

    runner = await RunnerService().runner_for(session, target)
    probe = await run_in_threadpool(runner.low_risk_command, NETWORK_PROBE_COMMAND, timeout=12, allow_composite=True)
    if probe.status != "success":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="网络指标采集失败，请检查 SSH 连接和目标服务器状态。")
    try:
        return remote_network_snapshot(probe.stdout)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="目标服务器返回了无效的网络指标。") from exc


async def _monitor_target(session: AsyncSession, target_scope: str):
    resolution = await resolve_target_scope(session, target_scope, allow_multi=False)
    target = resolution.servers[0]
    capabilities = await capabilities_for_servers(session, [target.id])
    if capability_status(capabilities.get(target.id, {}), "metrics") not in {"available", "ready"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="当前目标不支持监控指标，请切换具备监控能力的服务器或重新探测能力。",
        )
    return resolution, target
