from __future__ import annotations

import argparse
import asyncio
import logging
import sys


def _configure_stdio_logging() -> None:
    logging.basicConfig(
        stream=sys.stderr,
        level=logging.WARNING,
        format="%(levelname)s:%(name)s:%(message)s",
        force=True,
    )


async def _run_stdio() -> None:
    from app.core.database import init_db
    from app.mcp.server import mcp_server

    await init_db()
    await mcp_server.run_stdio_async()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="stackpilot-mcp",
        description="Run the StackPilot MCP server over stdio.",
    )
    parser.add_argument(
        "--transport",
        choices=["stdio"],
        default="stdio",
        help="Transport mode for CLI execution (default: stdio).",
    )
    parser.parse_args(argv)

    _configure_stdio_logging()
    asyncio.run(_run_stdio())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
