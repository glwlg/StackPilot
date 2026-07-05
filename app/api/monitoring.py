from fastapi import APIRouter, Depends
from starlette.concurrency import run_in_threadpool

from app.core.deps import get_current_user
from app.services.monitor_service import monitoring_payload

router = APIRouter(prefix="/monitoring", tags=["monitoring"], dependencies=[Depends(get_current_user)])


@router.get("")
async def monitoring(include_container_stats: bool = False):
    return await run_in_threadpool(monitoring_payload, include_container_stats=include_container_stats)
