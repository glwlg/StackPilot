from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import APIRouter, Depends, HTTPException, status

from app.core.database import get_session
from app.core.security import create_access_token, hash_password
from app.models import Server, User

router = APIRouter(prefix="/bootstrap", tags=["bootstrap"])


class BootstrapRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=320)
    display_name: str = Field(default="管理员", min_length=1, max_length=120)
    password: str = Field(..., min_length=8, max_length=128)


async def _user_count(session: AsyncSession) -> int:
    return int(await session.scalar(select(func.count(User.id))) or 0)


@router.get("/status")
async def bootstrap_status(session: AsyncSession = Depends(get_session)):
    count = await _user_count(session)
    return {"initialized": count > 0}


@router.post("")
async def bootstrap(payload: BootstrapRequest, session: AsyncSession = Depends(get_session)):
    if await _user_count(session) > 0:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="系统已初始化")
    user = User(
        email=payload.email.lower().strip(),
        display_name=payload.display_name.strip(),
        hashed_password=hash_password(payload.password),
        role="admin",
        is_active=True,
    )
    session.add(user)
    session.add(Server(name="本机服务器", host="localhost", port=22, auth_type="local-docker-socket", tags=["prod"]))
    await session.flush()
    token = create_access_token(str(user.id), {"role": user.role})
    return {"access_token": token, "token_type": "bearer", "user": serialize_user(user)}


def serialize_user(user: User) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "display_name": user.display_name,
        "role": user.role,
        "is_active": user.is_active,
    }
