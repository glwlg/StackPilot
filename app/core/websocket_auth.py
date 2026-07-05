from fastapi import HTTPException, WebSocket, status
from sqlalchemy import select

from app.core.database import SessionLocal
from app.core.security import decode_access_token
from app.models import User


async def authenticate_websocket_admin(websocket: WebSocket) -> User | None:
    token = websocket.query_params.get("token") or ""
    if not token:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return None
    try:
        payload = decode_access_token(token)
        user_id = int(payload["sub"])
    except (HTTPException, KeyError, TypeError, ValueError):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return None
    async with SessionLocal() as session:
        result = await session.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        if user is None or not user.is_active or user.role != "admin":
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return None
        return user
