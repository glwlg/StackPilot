from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import APIRouter, Depends, HTTPException, Query, status
from starlette.concurrency import run_in_threadpool

from app.core.database import get_session
from app.core.deps import get_current_user
from app.models import AppInstance, Server, User
from app.services.docker_service import docker_summary
from app.services.monitor_service import monitoring_payload, remote_monitoring_payload
from app.services.runner_service import RunnerService, is_local_server
from app.services.target_service import capabilities_for_servers, capability_status, resolve_target_context, resolve_target_scope

router = APIRouter(prefix="/overview", tags=["overview"], dependencies=[Depends(get_current_user)])


@router.get("")
async def overview(
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
    _user: User = Depends(get_current_user),
):
    resolution = await resolve_target_scope(session, target_scope, allow_multi=True)
    servers = resolution.servers
    apps = (
        await session.execute(
            select(AppInstance)
            .where(AppInstance.server_id.in_(resolution.server_ids))
            .order_by(desc(AppInstance.created_at))
            .limit(6)
        )
    ).scalars().all()
    monitoring, docker = await _overview_runtime_payload(session, resolution.servers)
    payload = {
        "metrics": {
            "servers": len(servers),
            "containers": docker["containers"],
            "running_containers": docker["containers_running"],
            "apps": len(apps),
            "alerts": len(monitoring["alerts"]),
        },
        "server": monitoring["system"],
        "docker": docker,
        "alerts": monitoring["alerts"],
        "recent_apps": [serialize_app(app) for app in apps],
        "servers_list": [
            {
                "id": server.id,
                "name": server.name,
                "host": server.host,
                "port": server.port,
                "auth_type": server.auth_type,
                "tags": server.tags,
                "os": monitoring["system"]["os"] if server.host == "localhost" else server.os,
                "arch": monitoring["system"]["arch"] if server.host == "localhost" else server.arch,
            }
            for server in servers
        ],
        "target_context": await resolve_target_context(session, target_scope),
    }
    return payload


async def _overview_runtime_payload(session: AsyncSession, servers: list[Server]) -> tuple[dict[str, Any], dict[str, Any]]:
    empty_docker = {"containers": 0, "containers_running": 0, "images": 0, "volumes": 0, "networks": 0}
    if len(servers) != 1:
        return _aggregate_monitoring_payload(servers), empty_docker
    target = servers[0]
    if is_local_server(target):
        monitoring = await run_in_threadpool(monitoring_payload, include_container_stats=False)
        docker = await run_in_threadpool(docker_summary)
        return monitoring, docker
    capabilities = await capabilities_for_servers(session, [target.id])
    if capability_status(capabilities.get(target.id, {}), "metrics") not in {"available", "ready"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="当前目标不支持总览指标，请切换具备监控能力的服务器或重新探测能力。",
        )
    runner = await RunnerService().runner_for(session, target)
    probe = await run_in_threadpool(runner.resource_probe)
    if probe.status != "success":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="当前目标总览采集失败，请检查 SSH 凭据、主机指纹和连接状态。",
        )
    return remote_monitoring_payload(probe), empty_docker


def _aggregate_monitoring_payload(servers: list[Server]) -> dict[str, Any]:
    alerts = [
        {
            "level": "warning",
            "title": f"{server.name} 连接异常",
            "message": f"当前状态：{server.ssh_status or server.status}",
        }
        for server in servers
        if (server.status not in {"online"} and server.ssh_status not in {"available"})
    ][:10]
    memory_values = [int(server.memory_percent) for server in servers if server.memory_percent is not None]
    disk_values = [int(server.disk_percent) for server in servers if server.disk_percent is not None]
    memory_percent = round(sum(memory_values) / len(memory_values)) if memory_values else 0
    disk_percent = round(sum(disk_values) / len(disk_values)) if disk_values else 0
    return {
        "system": {
            "hostname": f"{len(servers)} 台服务器",
            "os": "多目标",
            "arch": "",
            "cpu_percent": 0,
            "cpu_count": 0,
            "load": [0, 0, 0],
            "memory": {"total": 0, "used": 0, "percent": memory_percent},
            "disk": {"total": 0, "used": 0, "percent": disk_percent},
            "network": {"bytes_sent": 0, "bytes_recv": 0},
            "boot_time": None,
        },
        "alerts": alerts,
    }
def serialize_app(app: AppInstance) -> dict:
    return {
        "id": app.id,
        "app_key": app.app_key,
        "name": app.name,
        "status": app.status,
        "url": app.url,
        "compose_project": app.compose_project,
        "host_port": app.host_port,
    }
