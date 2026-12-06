from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import hmac

from fastapi import FastAPI, HTTPException, status
from fastapi.responses import JSONResponse
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken
from mcp.server.mcpserver import MCPServer
from mcp.server.sse import SseServerTransport
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from sqlalchemy import select
from starlette.datastructures import Headers
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.security import decode_access_token
from app.mcp.server import mcp_server
from app.mcp.tokens import MCP_TOKEN_PREFIX, authenticate_db_mcp_token
from app.models import User

MCP_TRANSPORT_SECURITY = TransportSecuritySettings(enable_dns_rebinding_protection=False)


def _unauthorized_response(detail: str = "请先登录") -> JSONResponse:
    return JSONResponse(
        {"detail": detail},
        status_code=status.HTTP_401_UNAUTHORIZED,
        headers={"WWW-Authenticate": "Bearer"},
    )


def _forbidden_response(detail: str = "需要管理员权限") -> JSONResponse:
    return JSONResponse(
        {"detail": detail},
        status_code=status.HTTP_403_FORBIDDEN,
    )


class McpBearerAuthMiddleware:
    """ASGI Bearer authentication gate for StackPilot MCP HTTP and SSE endpoints."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        auth_header = headers.get("authorization")
        if not auth_header:
            await _unauthorized_response()(scope, receive, send)
            return

        parts = auth_header.strip().split(" ", 1)
        if len(parts) != 2 or parts[0].lower() != "bearer":
            await _unauthorized_response()(scope, receive, send)
            return

        token = parts[1].strip()
        if not token:
            await _unauthorized_response()(scope, receive, send)
            return

        configured_token = str(getattr(settings, "mcp_token", "") or "")
        if configured_token and hmac.compare_digest(
            token.encode("utf-8"),
            configured_token.encode("utf-8"),
        ):
            principal = AuthenticatedUser(
                AccessToken(
                    token="redacted",
                    client_id="mcp-token",
                    scopes=["admin"],
                    subject="mcp-token",
                )
            )
            scoped = dict(scope)
            scoped["user"] = principal
            await self.app(scoped, receive, send)
            return

        if token.startswith(MCP_TOKEN_PREFIX):
            async with SessionLocal() as session:
                db_token = await authenticate_db_mcp_token(session, token)
            if db_token is None:
                await _unauthorized_response("MCP 令牌无效或已吊销")(scope, receive, send)
                return
            principal = AuthenticatedUser(
                AccessToken(
                    token="redacted",
                    client_id=f"mcp-token:{db_token.id}",
                    scopes=["admin"],
                    subject=f"mcp-token:{db_token.id}",
                )
            )
            scoped = dict(scope)
            scoped["user"] = principal
            await self.app(scoped, receive, send)
            return

        try:
            payload = decode_access_token(token)
            user_id = int(payload["sub"])
        except (HTTPException, KeyError, TypeError, ValueError):
            await _unauthorized_response()(scope, receive, send)
            return

        async with SessionLocal() as session:
            user = await session.scalar(select(User).where(User.id == user_id))

        if user is None or not user.is_active:
            await _unauthorized_response("用户不存在或已停用")(scope, receive, send)
            return

        if user.role != "admin":
            await _forbidden_response()(scope, receive, send)
            return

        principal = AuthenticatedUser(
            AccessToken(
                token="redacted",
                client_id=f"user:{user.id}",
                scopes=["admin"],
                subject=str(user.id),
            )
        )
        scoped = dict(scope)
        scoped["user"] = principal
        await self.app(scoped, receive, send)


class McpHttpRuntime:
    """Manages StreamableHTTP and SSE MCP transports mounted into FastAPI."""

    def __init__(self, server: MCPServer) -> None:
        self.mcp = server
        self._session_manager: StreamableHTTPSessionManager | None = None
        self.sse_transport = SseServerTransport(
            "/mcp/messages/",
            security_settings=MCP_TRANSPORT_SECURITY,
        )

    @asynccontextmanager
    async def lifespan(self) -> AsyncIterator[None]:
        manager = StreamableHTTPSessionManager(
            app=self.mcp._lowlevel_server,
            security_settings=MCP_TRANSPORT_SECURITY,
        )
        async with manager.run():
            self._session_manager = manager
            try:
                yield
            finally:
                self._session_manager = None

    async def handle_streamable_http(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self._session_manager is not None:
            await self._session_manager.handle_request(scope, receive, send)
            return
        # Fallback for ASGI test transports invoked without entering FastAPI lifespan.
        stateless_manager = StreamableHTTPSessionManager(
            app=self.mcp._lowlevel_server,
            stateless=True,
            security_settings=MCP_TRANSPORT_SECURITY,
        )
        async with stateless_manager.run():
            await stateless_manager.handle_request(scope, receive, send)

    async def handle_sse(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            async with self.sse_transport.connect_sse(scope, receive, send) as streams:
                await self.mcp._lowlevel_server.run(
                    streams[0],
                    streams[1],
                    self.mcp._lowlevel_server.create_initialization_options(),
                )
        except ValueError:
            # connect_sse already wrote the HTTP validation error response before raising.
            return

    async def handle_sse_messages(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self.sse_transport.handle_post_message(scope, receive, send)


mcp_http_runtime = McpHttpRuntime(mcp_server)


def register_mcp_routes(application: FastAPI) -> None:
    streamable_handler = McpBearerAuthMiddleware(mcp_http_runtime.handle_streamable_http)
    sse_handler = McpBearerAuthMiddleware(mcp_http_runtime.handle_sse)
    sse_messages_handler = McpBearerAuthMiddleware(mcp_http_runtime.handle_sse_messages)

    application.router.routes.extend(
        [
            Route(
                "/mcp",
                endpoint=streamable_handler,
                methods=["GET", "POST", "DELETE"],
                include_in_schema=False,
            ),
            Route(
                "/mcp/",
                endpoint=streamable_handler,
                methods=["GET", "POST", "DELETE"],
                include_in_schema=False,
            ),
            Route(
                "/mcp/sse",
                endpoint=sse_handler,
                methods=["GET"],
                include_in_schema=False,
            ),
            Route(
                "/mcp/messages/",
                endpoint=sse_messages_handler,
                methods=["POST"],
                include_in_schema=False,
            ),
            Route(
                "/mcp/messages",
                endpoint=sse_messages_handler,
                methods=["POST"],
                include_in_schema=False,
            ),
        ]
    )
