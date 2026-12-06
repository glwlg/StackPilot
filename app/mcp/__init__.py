from __future__ import annotations

from typing import Any

__all__ = [
    "McpBearerAuthMiddleware",
    "McpHttpRuntime",
    "create_mcp_server",
    "mcp_http_runtime",
    "mcp_server",
    "register_mcp_routes",
]


def __getattr__(name: str) -> Any:
    if name in {"create_mcp_server", "mcp_server"}:
        from app.mcp import server

        return getattr(server, name)
    if name in {"McpBearerAuthMiddleware", "McpHttpRuntime", "mcp_http_runtime", "register_mcp_routes"}:
        from app.mcp import http

        return getattr(http, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
