from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import APIRouter, Depends
from starlette.concurrency import run_in_threadpool

from app.core.database import get_session
from app.core.deps import get_current_user
from app.models import AppInstance, Server, User
from app.services.docker_service import docker_summary
from app.services.monitor_service import monitoring_payload

router = APIRouter(prefix="/overview", tags=["overview"], dependencies=[Depends(get_current_user)])


@router.get("")
async def overview(session: AsyncSession = Depends(get_session), _user: User = Depends(get_current_user)):
    servers = (await session.execute(select(Server).order_by(Server.id))).scalars().all()
    apps = (await session.execute(select(AppInstance).order_by(desc(AppInstance.created_at)).limit(6))).scalars().all()
    monitoring = await run_in_threadpool(monitoring_payload, include_container_stats=False)
    docker = await run_in_threadpool(docker_summary)
    return {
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
