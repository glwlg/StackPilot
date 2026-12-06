from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import McpApiToken, utcnow
from app.services.credential_service import decrypt_secret, encrypt_secret

MCP_TOKEN_PREFIX = "sp_mcp_"


def generate_raw_mcp_token() -> str:
    return f"{MCP_TOKEN_PREFIX}{secrets.token_urlsafe(32)}"


def hash_mcp_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def mask_token_parts(prefix: str, suffix: str) -> str:
    return f"{prefix}••••••••{suffix}"


def serialize_mcp_token(record: McpApiToken, *, raw_token: str | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": record.id,
        "name": record.name,
        "masked_token": mask_token_parts(record.token_prefix, record.token_suffix),
        "is_active": bool(record.is_active),
        "last_used_at": record.last_used_at.isoformat() if record.last_used_at else None,
        "created_at": record.created_at.isoformat() if record.created_at else None,
        "updated_at": record.updated_at.isoformat() if record.updated_at else None,
    }
    if raw_token is not None:
        payload["token"] = raw_token
    return payload


async def list_mcp_tokens(session: AsyncSession) -> list[McpApiToken]:
    rows = await session.scalars(select(McpApiToken).order_by(McpApiToken.created_at.desc(), McpApiToken.id.desc()))
    return list(rows)


async def create_mcp_token(
    session: AsyncSession,
    *,
    name: str = "默认 MCP 令牌",
    created_by: int | None = None,
) -> tuple[McpApiToken, str]:
    clean_name = name.strip() or "默认 MCP 令牌"
    if len(clean_name) > 120:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="令牌名称不能超过 120 个字符")
    raw = generate_raw_mcp_token()
    record = McpApiToken(
        name=clean_name,
        token_prefix=raw[:13],
        token_suffix=raw[-4:],
        token_hash=hash_mcp_token(raw),
        encrypted_token=encrypt_secret(raw),
        is_active=True,
        created_by=created_by,
    )
    session.add(record)
    await session.flush()
    await session.refresh(record)
    return record, raw


async def reveal_mcp_token(session: AsyncSession, token_id: int) -> tuple[McpApiToken, str]:
    record = await session.get(McpApiToken, token_id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="MCP 令牌不存在")
    return record, decrypt_secret(record.encrypted_token)


async def rotate_mcp_token(session: AsyncSession, token_id: int) -> tuple[McpApiToken, str]:
    record = await session.get(McpApiToken, token_id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="MCP 令牌不存在")
    raw = generate_raw_mcp_token()
    record.token_prefix = raw[:13]
    record.token_suffix = raw[-4:]
    record.token_hash = hash_mcp_token(raw)
    record.encrypted_token = encrypt_secret(raw)
    record.is_active = True
    record.updated_at = utcnow()
    session.add(record)
    await session.flush()
    await session.refresh(record)
    return record, raw


async def delete_mcp_token(session: AsyncSession, token_id: int) -> None:
    record = await session.get(McpApiToken, token_id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="MCP 令牌不存在")
    await session.delete(record)
    await session.flush()


async def authenticate_db_mcp_token(session: AsyncSession, raw_token: str) -> McpApiToken | None:
    if not raw_token.startswith(MCP_TOKEN_PREFIX):
        return None
    digest = hash_mcp_token(raw_token)
    record = await session.scalar(
        select(McpApiToken).where(McpApiToken.token_hash == digest, McpApiToken.is_active.is_(True))
    )
    if record is None:
        return None
    try:
        stored_raw = decrypt_secret(record.encrypted_token)
    except HTTPException:
        return None
    if not hmac.compare_digest(stored_raw.encode("utf-8"), raw_token.encode("utf-8")):
        return None
    record.last_used_at = utcnow()
    session.add(record)
    await session.commit()
    return record
