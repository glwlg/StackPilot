import asyncio
import json
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit
from uuid import uuid4

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials

from app.core.config import settings
from app.core.deps import bearer_scheme, require_admin
from app.core.security import JWT_ALGORITHM, decode_access_token
from app.models import User

router = APIRouter(prefix="/openclash", tags=["openclash"])
EMBED_AUDIENCE = "stackpilot-openclash-embed"
CONTROL_SOCKET = "/run/stackpilot-openclash/control.sock"
CONTROL_RESPONSE_LIMIT = 1024 * 1024


def gateway_origin_for_parent(parent_origin: str) -> str:
    parent = urlsplit(parent_origin)
    if parent.scheme == "https":
        configured = settings.openclash_https_gateway_origin
        if not configured:
            raise HTTPException(status_code=503, detail="OpenClash HTTPS 网关未配置")
        gateway = urlsplit(configured)
        if (
            gateway.scheme != "https"
            or not gateway.hostname
            or gateway.username
            or gateway.password
            or gateway.path
            or gateway.query
            or gateway.fragment
            or configured == parent_origin
        ):
            raise HTTPException(status_code=503, detail="OpenClash HTTPS 网关配置无效")
        return configured

    host = parent.hostname
    if not host:
        raise HTTPException(status_code=400, detail="无法验证页面来源")
    if ":" in host:
        host = f"[{host}]"
    gateway = f"http://{host}:32181"
    if gateway == parent_origin:
        raise HTTPException(status_code=503, detail="OpenClash 网关必须使用独立地址")
    return gateway


async def control_request(action: str) -> dict:
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_unix_connection(CONTROL_SOCKET, limit=CONTROL_RESPONSE_LIMIT + 1), timeout=3
        )
        try:
            writer.write((json.dumps({"action": action}) + "\n").encode())
            await writer.drain()
            raw = await asyncio.wait_for(reader.readline(), timeout=1200)
            if not raw or len(raw) > CONTROL_RESPONSE_LIMIT:
                raise ValueError("invalid control response")
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("invalid control response")
            return data
        finally:
            writer.close()
            await writer.wait_closed()
    except (OSError, TimeoutError, ValueError, json.JSONDecodeError):
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="OpenClash 服务不可用") from None


@router.get("/status")
async def get_openclash_status(_user: User = Depends(require_admin)):
    return await control_request("status")


@router.post("/apply")
async def apply_openclash_config(_user: User = Depends(require_admin)):
    result = await control_request("apply")
    if not result.get("ok"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=result.get("message") or "配置应用失败")
    return result


@router.get("/overwrite-scripts")
async def get_openclash_overwrite_scripts(response: Response, _user: User = Depends(require_admin)):
    result = await control_request("overwrite-scripts")
    if not result.get("ok"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=result.get("message") or "读取覆写脚本失败")
    response.headers["Cache-Control"] = "no-store"
    return {"scripts": result["scripts"]}


@router.post("/embed-ticket")
async def create_embed_ticket(
    request: Request,
    user: User = Depends(require_admin),
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
):
    origin = request.headers.get("origin", "")
    parsed = urlsplit(origin)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.path
        or parsed.query
        or parsed.fragment
        or parsed.username
        or parsed.password
        or parsed.netloc != request.headers.get("host")
    ):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="无法验证页面来源")
    gateway_origin = gateway_origin_for_parent(origin)

    access_claims = decode_access_token(credentials.credentials)
    now = datetime.now(UTC)
    session_exp = int(access_claims["exp"])
    ticket_exp = min(session_exp, int((now + timedelta(seconds=60)).timestamp()))
    ticket = jwt.encode(
        {
            "sub": str(user.id),
            "aud": EMBED_AUDIENCE,
            "iat": int(now.timestamp()),
            "exp": ticket_exp,
            "session_exp": session_exp,
            "parent_origin": origin,
            "jti": uuid4().hex,
        },
        settings.secret_key,
        algorithm=JWT_ALGORITHM,
    )
    return {"ticket": ticket, "gateway_origin": gateway_origin}
