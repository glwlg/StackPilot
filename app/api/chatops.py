from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import APIRouter, Depends

from app.core.database import get_session
from app.core.deps import get_current_user, require_admin
from app.services.target_service import TargetScope
from app.services.chatops_service import approve_chatops_action, run_chatops

router = APIRouter(prefix="/chatops", tags=["chatops"], dependencies=[Depends(get_current_user)])


class ChatOpsRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)
    target_scope: TargetScope


class ChatOpsApprovalRequest(BaseModel):
    action: dict[str, Any]


@router.post("/messages")
async def create_message(payload: ChatOpsRequest, session: AsyncSession = Depends(get_session)):
    return await run_chatops(session, payload.message, payload.target_scope)


@router.post("/confirmations/approve", dependencies=[Depends(require_admin)])
async def approve_confirmation(payload: ChatOpsApprovalRequest, session: AsyncSession = Depends(get_session)):
    return await approve_chatops_action(session, payload.action)
