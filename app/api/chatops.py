from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import APIRouter, Depends

from app.core.database import get_session
from app.core.deps import get_current_user, require_admin
from app.services.chatops_service import approve_chatops_action, run_chatops

router = APIRouter(prefix="/chatops", tags=["chatops"], dependencies=[Depends(get_current_user)])


class ChatOpsRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)


class ChatOpsApprovalRequest(BaseModel):
    action: dict[str, Any]


@router.post("/messages")
async def create_message(payload: ChatOpsRequest, session: AsyncSession = Depends(get_session)):
    return await run_chatops(session, payload.message)


@router.post("/confirmations/approve", dependencies=[Depends(require_admin)])
async def approve_confirmation(payload: ChatOpsApprovalRequest):
    return await approve_chatops_action(payload.action)
