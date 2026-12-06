import asyncio
import base64
import binascii
import re
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import APIRouter, Depends, HTTPException, status

from app.core.database import get_session
from app.core.deps import get_current_user, require_admin
from app.models import Plugin, Subscription, utcnow

router = APIRouter(prefix="/plugins", tags=["plugins"], dependencies=[Depends(get_current_user)])


class SubscriptionRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    url: str = Field(..., min_length=4, max_length=4000)


class SubscriptionUpdateRequest(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=120)
    url: str | None = Field(None, min_length=4, max_length=4000)


class PluginStatusRequest(BaseModel):
    status: str = Field(..., pattern="^(enabled|disabled|available)$")


@router.get("")
async def plugins(session: AsyncSession = Depends(get_session)):
    rows = (await session.execute(select(Plugin).order_by(Plugin.key))).scalars().all()
    return [
        {
            "id": row.id,
            "key": row.key,
            "name": row.name,
            "version": row.version,
            "status": row.status,
            "permissions": row.permissions,
            "ai_callable": row.ai_callable,
            "updated_at": row.updated_at,
        }
        for row in rows
    ]


@router.patch("/{plugin_id}", dependencies=[Depends(require_admin)])
async def update_plugin(plugin_id: int, payload: PluginStatusRequest, session: AsyncSession = Depends(get_session)):
    plugin = await session.get(Plugin, plugin_id)
    if plugin is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="插件不存在")
    plugin.status = payload.status
    session.add(plugin)
    await session.flush()
    await session.refresh(plugin)
    return {
        "id": plugin.id,
        "key": plugin.key,
        "name": plugin.name,
        "version": plugin.version,
        "status": plugin.status,
        "permissions": plugin.permissions,
        "ai_callable": plugin.ai_callable,
        "updated_at": plugin.updated_at,
    }


@router.get("/subscriptions")
async def subscriptions(session: AsyncSession = Depends(get_session)):
    rows = (await session.execute(select(Subscription).order_by(desc(Subscription.created_at)))).scalars().all()
    return [serialize_subscription(row) for row in rows]


@router.post("/subscriptions", dependencies=[Depends(require_admin)])
async def add_subscription(payload: SubscriptionRequest, session: AsyncSession = Depends(get_session)):
    item = Subscription(name=payload.name, url=payload.url)
    session.add(item)
    await session.flush()
    await session.refresh(item)
    return serialize_subscription(item)


@router.patch("/subscriptions/{subscription_id}", dependencies=[Depends(require_admin)])
async def update_subscription(
    subscription_id: int,
    payload: SubscriptionUpdateRequest,
    session: AsyncSession = Depends(get_session),
):
    item = await session.get(Subscription, subscription_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="入口不存在")
    if payload.name is not None:
        item.name = payload.name
    if payload.url is not None:
        item.url = payload.url
        item.status = "unchecked"
        item.node_count = 0
        item.check_result = {}
        item.last_checked_at = None
    session.add(item)
    await session.flush()
    await session.refresh(item)
    return serialize_subscription(item)


@router.delete("/subscriptions/{subscription_id}", dependencies=[Depends(require_admin)])
async def delete_subscription(subscription_id: int, session: AsyncSession = Depends(get_session)):
    item = await session.get(Subscription, subscription_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="入口不存在")
    await session.delete(item)
    await session.flush()
    return {"id": subscription_id, "deleted": True}


@router.post("/subscriptions/{subscription_id}/check")
async def check_subscription(subscription_id: int, session: AsyncSession = Depends(get_session)):
    item = await session.get(Subscription, subscription_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="入口不存在")
    item.status = "checking"
    session.add(item)
    await session.flush()
    try:
        check_result = await _check_subscription(item.url)
        item.status = "available" if check_result["http_status"] < 400 and check_result["node_count"] > 0 else "unavailable"
        item.node_count = int(check_result["node_count"])
        item.check_result = check_result
    except httpx.HTTPError as exc:
        item.status = "unavailable"
        item.node_count = 0
        item.check_result = {"summary": "入口检查失败", "error": str(exc)}
    item.last_checked_at = utcnow()
    session.add(item)
    await session.flush()
    await session.refresh(item)
    return serialize_subscription(item)


def serialize_subscription(item: Subscription) -> dict:
    check_result = item.check_result or {}
    return {
        "id": item.id,
        "name": item.name,
        "url": item.url,
        "status": item.status,
        "node_count": item.node_count,
        "check_result": check_result,
        "last_checked_at": item.last_checked_at,
        "created_at": item.created_at,
        "updated_at": item.updated_at,
    }


async def _check_subscription(url: str) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
        response = await client.get(url)
        text = response.text
        node_count = _count_subscription_nodes(text)
        origin_result = await _check_origin(client, url)
    return {
        "summary": _subscription_summary(response.status_code, node_count),
        "http_status": response.status_code,
        "content_type": response.headers.get("content-type", ""),
        "response_bytes": len(response.content),
        "node_count": node_count,
        "origin": origin_result,
    }


async def _check_origin(client: httpx.AsyncClient, subscription_url: str) -> dict[str, Any]:
    parsed = urlparse(subscription_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return {"status": "unchecked", "summary": "入口地址不是 HTTP"}
    origin = f"{parsed.scheme}://{parsed.netloc}"
    checks: dict[str, Any] = {"origin": origin}

    async def probe_path(path: str) -> dict[str, Any]:
        try:
            response = await client.get(urljoin(origin, path))
            return {"status_code": response.status_code, "bytes": len(response.content)}
        except httpx.HTTPError as exc:
            return {"error": str(exc)}

    probe_targets = (("home", "/"), ("robots", "/robots.txt"), ("sub_probe", "/sub/test"), ("proxy_probe", "/proxy/test"))
    results = await asyncio.gather(*(probe_path(path) for _key, path in probe_targets))
    for (key, _path), result in zip(probe_targets, results):
        checks[key] = result
    sensitive_paths_hidden = all(
        checks.get(key, {}).get("status_code") == 404 for key in ("sub_probe", "proxy_probe")
    )
    home_status = checks.get("home", {}).get("status_code")
    checks["status"] = "ok" if home_status and home_status < 500 and sensitive_paths_hidden else "warning"
    checks["summary"] = "伪装入口正常，敏感探测路径未暴露" if checks["status"] == "ok" else "入口或敏感路径需要复查"
    return checks


def _subscription_summary(http_status: int, node_count: int) -> str:
    if http_status >= 400:
        return f"HTTP {http_status}"
    if node_count <= 0:
        return f"HTTP {http_status}，未解析到节点"
    return f"HTTP {http_status}，解析到 {node_count} 个节点"


def _count_subscription_nodes(raw_text: str) -> int:
    texts = [raw_text]
    compact = re.sub(r"\s+", "", raw_text)
    if compact and re.fullmatch(r"[A-Za-z0-9+/=_-]+", compact):
        padded = compact + "=" * (-len(compact) % 4)
        try:
            texts.append(base64.urlsafe_b64decode(padded.encode()).decode("utf-8", errors="ignore"))
        except (ValueError, binascii.Error):
            pass
    protocol_pattern = re.compile(r"(?im)^(?:ss|ssr|vmess|vless|trojan|hysteria2|hy2|tuic|anytls)://")
    for text in texts:
        count = len(protocol_pattern.findall(text))
        if count:
            return count
    clash_nodes = re.findall(r"(?m)^\s*-\s*name\s*:", raw_text)
    if clash_nodes:
        return len(clash_nodes)
    server_lines = re.findall(r"(?m)^\s*server\s*:", raw_text)
    return len(server_lines)
