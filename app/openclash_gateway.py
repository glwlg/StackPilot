"""A separate browser origin for the private Debian OpenClash runtime."""

import asyncio
from contextlib import asynccontextmanager
import os
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import jwt
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from sqlalchemy import select

from app.api.openclash import EMBED_AUDIENCE
from app.core.config import settings
from app.core.database import SessionLocal
from app.core.security import JWT_ALGORITHM
from app.models import User

PASSWORD_FILE = Path(os.environ.get("STACKPILOT_OPENCLASH_STATE_DIR", "/var/lib/stackpilot-openclash")) / "luci-password"
UPSTREAM = "http://127.0.0.1:32182"
COOKIE_NAME = "stackpilot_openclash_session"
UNSUPPORTED_ACTIONS = {
    "reload_firewall", "restore", "restore_backup", "remove_all_core", "opupdate",
    "coreupdate", "core_download", "one_key_update", "switch_run_mode",
    "switch_mode", "switch_oc_setting",
}
BOOTSTRAP = """<!doctype html>
<meta charset="utf-8">
<title>OpenClash</title>
<p id="message">正在连接 OpenClash…</p>
<script>
const parentOrigin = (() => { try { return new URL(document.referrer).origin } catch { return '' } })();
if (window.parent !== window && parentOrigin) {
  window.addEventListener('message', async event => {
    if (event.source !== window.parent || event.origin !== parentOrigin ||
        event.data?.type !== 'stackpilot-openclash-ticket') return;
    try {
      const response = await fetch('/session', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin', body: JSON.stringify({ ticket: event.data.ticket, parent_origin: event.origin })
      });
      if (!response.ok) throw new Error('OpenClash 连接失败，请刷新页面重试');
      window.parent.postMessage({ type: 'stackpilot-openclash-connected' }, parentOrigin);
      location.replace('/cgi-bin/luci/admin/services/openclash/config-subscribe');
    } catch (error) {
      document.getElementById('message').textContent = error.message;
      window.parent.postMessage({ type: 'stackpilot-openclash-error', message: error.message }, parentOrigin);
    }
  }, { once: true });
  window.parent.postMessage({ type: 'stackpilot-openclash-ready' }, parentOrigin);
} else {
  document.getElementById('message').textContent = '请从 StackPilot 打开 OpenClash';
}
</script>"""


@dataclass
class GatewaySession:
    user_id: int
    expires_at: int
    parent_origin: str
    client: httpx.AsyncClient


@asynccontextmanager
async def lifespan(_application: FastAPI):
    try:
        yield
    finally:
        await close_sessions()


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
sessions: dict[str, GatewaySession] = {}
used_tickets: dict[str, int] = {}
session_lock = asyncio.Lock()


def _gateway_origin(request: Request) -> str:
    return f"{request.url.scheme}://{request.headers.get('host', '')}"


def _safe_origin(value: str) -> bool:
    parsed = urlsplit(value)
    return (
        parsed.scheme in {"http", "https"}
        and bool(parsed.hostname)
        and not parsed.username
        and not parsed.password
        and not parsed.path
        and not parsed.query
        and not parsed.fragment
    )


async def _active_admin(user_id: int) -> bool:
    async with SessionLocal() as db:
        result = await db.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        return bool(user and user.is_active and user.role == "admin")


def _request_is_from_gateway(request: Request) -> bool:
    fetch_site = request.headers.get("sec-fetch-site", "")
    origin = request.headers.get("origin")
    referer = request.headers.get("referer", "")
    gateway_origin = _gateway_origin(request)
    if origin:
        return origin == gateway_origin and fetch_site in {"", "same-origin"}
    if fetch_site:
        return fetch_site == "same-origin"
    parsed = urlsplit(referer)
    return f"{parsed.scheme}://{parsed.netloc}" == gateway_origin


async def _get_session(request: Request) -> GatewaySession:
    key = request.cookies.get(COOKIE_NAME, "")
    async with session_lock:
        session = sessions.get(key)
    if not session:
        raise HTTPException(status_code=401, detail="OpenClash 会话已失效")
    if session.expires_at <= time.time() or not await _active_admin(session.user_id):
        async with session_lock:
            sessions.pop(key, None)
        await session.client.aclose()
        raise HTTPException(status_code=401, detail="OpenClash 会话已失效")
    return session


async def close_sessions():
    async with session_lock:
        clients = [session.client for session in sessions.values()]
        sessions.clear()
    await asyncio.gather(*(client.aclose() for client in clients))


@app.get("/bootstrap")
async def bootstrap():
    return HTMLResponse(
        BOOTSTRAP,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer-when-downgrade"},
    )


@app.post("/session")
async def establish_session(request: Request):
    if not _request_is_from_gateway(request):
        raise HTTPException(status_code=403, detail="无法验证请求来源")
    try:
        body = await request.json()
        claims = jwt.decode(
            body["ticket"],
            settings.secret_key,
            algorithms=[JWT_ALGORITHM],
            audience=EMBED_AUDIENCE,
            options={"require": ["sub", "exp", "iat", "jti", "parent_origin", "session_exp"]},
        )
        parent_origin = body["parent_origin"]
        user_id = int(claims["sub"])
        expires_at = int(claims["session_exp"])
        ticket_id = str(claims["jti"])
        if (
            claims["parent_origin"] != parent_origin
            or not _safe_origin(parent_origin)
            or expires_at <= time.time()
            or not await _active_admin(user_id)
        ):
            raise ValueError("invalid session")
    except (jwt.InvalidTokenError, KeyError, TypeError, ValueError):
        raise HTTPException(status_code=401, detail="OpenClash 登录已失效") from None

    async with session_lock:
        now = int(time.time())
        for key in [key for key, expiry in used_tickets.items() if expiry <= now]:
            del used_tickets[key]
        if ticket_id in used_tickets:
            raise HTTPException(status_code=401, detail="OpenClash 登录已失效")
        expired = [sessions.pop(key).client for key in list(sessions) if sessions[key].expires_at <= now]
        used_tickets[ticket_id] = int(claims["exp"])
    await asyncio.gather(*(client.aclose() for client in expired))

    client = httpx.AsyncClient(base_url=UPSTREAM, timeout=1800.0, follow_redirects=False, trust_env=False)
    try:
        password = PASSWORD_FILE.read_text().strip()
        login = await client.post(
            "/cgi-bin/luci/admin/services/openclash/config-subscribe",
            data={"luci_username": "stackpilot", "luci_password": password},
        )
        if login.status_code != 302 or not client.cookies.get("sysauth_http"):
            raise RuntimeError("OpenClash authentication failed")
    except (OSError, httpx.HTTPError, RuntimeError):
        await client.aclose()
        raise HTTPException(status_code=503, detail="OpenClash 服务不可用") from None

    key = secrets.token_urlsafe(32)
    async with session_lock:
        sessions[key] = GatewaySession(user_id, expires_at, parent_origin, client)
    response = JSONResponse({"status": "ok"}, headers={"Cache-Control": "no-store"})
    response.set_cookie(
        COOKIE_NAME,
        key,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="strict",
        path="/",
        max_age=max(0, expires_at - int(time.time())),
    )
    return response


@app.post("/logout")
async def logout(request: Request):
    origin = request.headers.get("origin", "")
    if not _safe_origin(origin):
        raise HTTPException(status_code=403, detail="无法验证请求来源")
    key = request.cookies.get(COOKIE_NAME, "")
    try:
        session = await _get_session(request)
    except HTTPException as exc:
        if exc.status_code != 401:
            raise
    else:
        if origin != session.parent_origin:
            raise HTTPException(status_code=403, detail="无法验证请求来源")
        async with session_lock:
            sessions.pop(key, None)
        await session.client.aclose()
    response = JSONResponse({"status": "ok"}, headers={"Access-Control-Allow-Origin": origin, "Access-Control-Allow-Credentials": "true"})
    response.delete_cookie(COOKIE_NAME, path="/")
    return response


@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def proxy(request: Request, path: str):
    if not _request_is_from_gateway(request):
        raise HTTPException(status_code=403, detail="无法验证请求来源")
    session = await _get_session(request)
    if not (path.startswith("cgi-bin/luci/") or path.startswith("luci-static/") or path in {"ubus", "ubus/"}):
        raise HTTPException(status_code=404, detail="页面不存在")
    if path.startswith("cgi-bin/luci/admin/services/openclash/") and path.rsplit("/", 1)[-1] in UNSUPPORTED_ACTIONS:
        raise HTTPException(status_code=501, detail="此操作不支持 Debian")
    headers = {
        key: value
        for key, value in request.headers.items()
        if key.lower() in {"accept", "accept-language", "content-type", "x-requested-with", "host"}
    }
    target = "/" + path
    if request.url.query:
        target += "?" + request.url.query
    try:
        upstream = await session.client.request(request.method, target, content=await request.body(), headers=headers)
    except httpx.HTTPError:
        raise HTTPException(status_code=503, detail="OpenClash 服务不可用") from None
    response_headers = {
        key: value
        for key, value in upstream.headers.items()
        if key.lower() in {"content-type", "content-disposition", "location"}
    }
    response_headers.update(
        {
            "Cache-Control": "no-store",
            "Content-Security-Policy": f"frame-ancestors {session.parent_origin}",
            "Referrer-Policy": "same-origin",
            "X-Content-Type-Options": "nosniff",
        }
    )
    return Response(content=upstream.content, status_code=upstream.status_code, headers=response_headers)
