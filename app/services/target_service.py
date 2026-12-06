from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Server, ServerCapability
from app.services.vps_service import serialize_server


SUPPORTED_CAPABILITIES = ("ssh", "sudo", "systemd", "files", "metrics", "docker", "network_service")
SUPPORTED_TARGET_SCOPE_TYPES = ("server", "manual", "all-online")
UNSUPPORTED_TARGET_SCOPE_TYPES = ("group", "tags")


class TargetScope(BaseModel):
    type: str = Field(..., min_length=1, max_length=40)
    server_id: int | None = None
    server_ids: list[int] = Field(default_factory=list)
    group_id: int | None = None
    tags: str | None = None

    @field_validator("type")
    @classmethod
    def normalize_type(cls, value: str) -> str:
        return value.strip().lower()

    @field_validator("server_ids")
    @classmethod
    def clean_server_ids(cls, value: list[int]) -> list[int]:
        cleaned: list[int] = []
        for item in value:
            server_id = int(item)
            if server_id > 0 and server_id not in cleaned:
                cleaned.append(server_id)
        return cleaned

    def normalized(self) -> "TargetScope":
        if self.type == "server":
            if not self.server_id and self.server_ids:
                return self.model_copy(update={"server_id": self.server_ids[0], "server_ids": []})
            return self.model_copy(update={"server_ids": []})
        if self.type == "manual":
            ids = list(self.server_ids)
            if self.server_id and self.server_id not in ids:
                ids.insert(0, self.server_id)
            return self.model_copy(update={"server_id": None, "server_ids": ids})
        return self

    def to_payload(self) -> dict[str, Any]:
        scope = self.normalized()
        payload: dict[str, Any] = {"type": scope.type}
        if scope.type == "server":
            payload["server_id"] = scope.server_id
        elif scope.type == "manual":
            payload["server_ids"] = scope.server_ids
        elif scope.type == "group":
            payload["group_id"] = scope.group_id
        elif scope.type == "tags":
            payload["tags"] = scope.tags
        return payload


@dataclass(frozen=True)
class TargetResolution:
    scope: TargetScope
    servers: list[Server]

    @property
    def is_single(self) -> bool:
        return len(self.servers) == 1

    @property
    def server_ids(self) -> list[int]:
        return [server.id for server in self.servers]


def parse_target_scope(raw: str | dict[str, Any] | TargetScope | None = None, *, server_id: int | None = None) -> TargetScope:
    if server_id is not None:
        if server_id <= 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="目标服务器无效")
        return TargetScope(type="server", server_id=server_id)
    if isinstance(raw, TargetScope):
        return raw.normalized()
    if isinstance(raw, dict):
        return TargetScope.model_validate(raw).normalized()
    if raw is None or not str(raw).strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="请选择目标服务器")
    text = str(raw).strip()
    if text == "all-online":
        return TargetScope(type="all-online")
    if text.startswith("{"):
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="目标范围格式无效") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="目标范围格式无效")
        return TargetScope.model_validate(payload).normalized()
    if text.startswith("server:"):
        return TargetScope(type="server", server_id=_positive_int(text.split(":", 1)[1], "目标服务器无效"))
    if text.startswith("manual:"):
        raw_ids = [part.strip() for part in text.split(":", 1)[1].split(",")]
        server_ids = [_positive_int(part, "目标服务器无效") for part in raw_ids if part]
        return TargetScope(type="manual", server_ids=server_ids).normalized()
    if text.startswith("group:"):
        return TargetScope(type="group", group_id=_positive_int(text.split(":", 1)[1], "服务器分组不可用"))
    if text.startswith("tags:"):
        return TargetScope(type="tags", tags=text.split(":", 1)[1].strip())
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="目标范围格式无效")


async def resolve_target_scope(
    session: AsyncSession,
    raw: str | dict[str, Any] | TargetScope | None = None,
    *,
    server_id: int | None = None,
    allow_multi: bool = True,
) -> TargetResolution:
    scope = parse_target_scope(raw, server_id=server_id).normalized()
    if scope.type in UNSUPPORTED_TARGET_SCOPE_TYPES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="该目标范围不可用，请选择单台服务器、手动范围或全部在线服务器")
    if scope.type not in SUPPORTED_TARGET_SCOPE_TYPES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不支持的目标范围")

    if scope.type == "server":
        if not scope.server_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="请选择目标服务器")
        server = await session.get(Server, scope.server_id)
        if server is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标服务器不存在")
        servers = [server]
    elif scope.type == "manual":
        if not scope.server_ids:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="请选择目标服务器")
        rows = (
            await session.execute(select(Server).where(Server.id.in_(scope.server_ids)).order_by(Server.name, Server.id))
        ).scalars().all()
        found = {server.id for server in rows}
        missing = [server_id for server_id in scope.server_ids if server_id not in found]
        if missing:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"目标服务器不存在：{', '.join(map(str, missing))}")
        servers = list(rows)
    else:
        servers = (
            await session.execute(
                select(Server)
                .where((Server.status == "online") | (Server.ssh_status == "available"))
                .order_by(Server.name, Server.id)
            )
        ).scalars().all()
        if not servers:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="没有在线目标服务器")

    if not allow_multi and len(servers) != 1:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="该操作需要单台目标服务器")
    return TargetResolution(scope=scope, servers=servers)


async def resolve_target_context(
    session: AsyncSession,
    raw: str | dict[str, Any] | TargetScope | None,
    *,
    required_capability: str | None = None,
    allow_multi: bool = True,
    resolution: TargetResolution | None = None,
) -> dict[str, Any]:
    resolved = resolution or await resolve_target_scope(session, raw, allow_multi=allow_multi)
    capabilities = await capabilities_for_servers(session, resolved.server_ids)
    missing = []
    if required_capability:
        missing = [
            server
            for server in resolved.servers
            if capability_status(capabilities.get(server.id, {}), required_capability) not in {"available", "ready"}
        ]
    return {
        "scope": resolved.scope.to_payload(),
        "mode": "single" if resolved.is_single else "multi",
        "servers": [serialize_server(server) for server in resolved.servers],
        "capabilities": {
            str(server_id): [serialize_capability(item) for item in sorted(rows.values(), key=lambda row: row.key)]
            for server_id, rows in capabilities.items()
        },
        "required_capability": required_capability,
        "missing_capabilities": [serialize_server(server) for server in missing],
        "available": not missing,
    }


async def capabilities_for_servers(session: AsyncSession, server_ids: list[int]) -> dict[int, dict[str, ServerCapability]]:
    if not server_ids:
        return {}
    rows = (
        await session.execute(select(ServerCapability).where(ServerCapability.server_id.in_(server_ids)))
    ).scalars().all()
    result: dict[int, dict[str, ServerCapability]] = {server_id: {} for server_id in server_ids}
    for row in rows:
        result.setdefault(row.server_id, {})[row.key] = row
    return result


def capability_status(capabilities: dict[str, ServerCapability], key: str) -> str:
    capability = capabilities.get(key)
    if capability is None:
        return "unknown"
    return capability.status


def serialize_capability(row: ServerCapability) -> dict[str, Any]:
    return {
        "id": row.id,
        "server_id": row.server_id,
        "key": row.key,
        "status": row.status,
        "version": row.version,
        "detail": row.detail,
        "last_checked_at": row.last_checked_at,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def target_scope_to_query(scope: TargetScope | dict[str, Any] | None) -> str:
    parsed = parse_target_scope(scope)
    if parsed.type == "server":
        return f"server:{parsed.server_id}"
    if parsed.type == "manual":
        return "manual:" + ",".join(str(item) for item in parsed.server_ids)
    if parsed.type == "all-online":
        return "all-online"
    if parsed.type == "group":
        return f"group:{parsed.group_id}"
    if parsed.type == "tags":
        return f"tags:{parsed.tags or ''}"
    return parsed.type


def _positive_int(raw: str, message: str) -> int:
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=message) from exc
    if value <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=message)
    return value
