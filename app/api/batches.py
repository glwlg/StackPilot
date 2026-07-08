from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.core.deps import get_current_user, require_admin
from app.models import User
from app.services.batch_service import (
    create_ops_batch,
    get_ops_batch,
    list_ops_batches,
    retry_failed_targets,
    serialize_batch,
)
from app.services.target_service import TargetScope

router = APIRouter(prefix="/batches", tags=["batches"], dependencies=[Depends(get_current_user)])


class BatchCreateRequest(BaseModel):
    target_scope: TargetScope
    operation_type: str = Field(..., min_length=1, max_length=80)
    params: dict[str, Any] = Field(default_factory=dict)
    concurrency: int = Field(default=3, ge=1, le=10)
    confirmed: bool = False


@router.get("")
async def batches(limit: int = Query(default=50, ge=1, le=200), session: AsyncSession = Depends(get_session)):
    return await list_ops_batches(session, limit=limit)


@router.get("/{batch_id}")
async def batch_detail(batch_id: int, session: AsyncSession = Depends(get_session)):
    batch = await get_ops_batch(session, batch_id)
    return await serialize_batch(session, batch)


@router.post("", status_code=status.HTTP_202_ACCEPTED, dependencies=[Depends(require_admin)])
async def create_batch(
    payload: BatchCreateRequest,
    session: AsyncSession = Depends(get_session),
    user: User = Depends(get_current_user),
):
    batch = await create_ops_batch(
        session,
        target_scope=payload.target_scope,
        operation_type=payload.operation_type,
        params=payload.params,
        concurrency=payload.concurrency,
        confirmed=payload.confirmed,
        created_by=user.email,
    )
    return await serialize_batch(session, batch)


@router.post("/{batch_id}/retry-failed", status_code=status.HTTP_202_ACCEPTED, dependencies=[Depends(require_admin)])
async def retry_failed(batch_id: int, session: AsyncSession = Depends(get_session)):
    batch = await retry_failed_targets(session, batch_id)
    return await serialize_batch(session, batch)
