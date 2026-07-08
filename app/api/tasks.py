from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.core.deps import get_current_user
from app.models import OpsTask
from app.services.batch_service import get_ops_batch, list_ops_batches, serialize_batch

router = APIRouter(prefix="/tasks", tags=["tasks"], dependencies=[Depends(get_current_user)])


@router.get("")
async def tasks(limit: int = Query(default=50, ge=1, le=200), session: AsyncSession = Depends(get_session)):
    task_rows = (
        await session.execute(select(OpsTask).order_by(desc(OpsTask.created_at), desc(OpsTask.id)).limit(limit))
    ).scalars().all()
    return {
        "batches": await list_ops_batches(session, limit=limit),
        "tasks": [serialize_task(row) for row in task_rows],
    }


@router.get("/batches/{batch_id}")
async def task_batch_detail(batch_id: int, session: AsyncSession = Depends(get_session)):
    batch = await get_ops_batch(session, batch_id)
    return await serialize_batch(session, batch)


def serialize_task(task: OpsTask) -> dict:
    return {
        "id": task.id,
        "server_id": task.server_id,
        "batch_id": task.batch_id,
        "source": task.source,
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
