from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import os
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.core.database import SessionLocal, init_db
from app.services import zoraxy_service


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Idempotently initialize Zoraxy connection and sync StackPilot app domain mappings.",
    )
    parser.add_argument(
        "--base-url",
        default="http://127.0.0.1:18000",
        help="Zoraxy management base URL (default: http://127.0.0.1:18000)",
    )
    parser.add_argument(
        "--username",
        default=os.environ.get("ZORAXY_USERNAME", "admin"),
        help="Zoraxy admin username (default: $ZORAXY_USERNAME or admin)",
    )
    parser.add_argument(
        "--password-env",
        default="ZORAXY_PASSWORD",
        help="Environment variable holding Zoraxy password (default: ZORAXY_PASSWORD)",
    )
    parser.add_argument(
        "--verify-tls",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Verify TLS certificates when connecting to Zoraxy (default: False)",
    )
    parser.add_argument(
        "--public-scheme",
        choices=("http", "https"),
        default="https",
        help="Default public URL scheme for matched domains (default: https)",
    )
    parser.add_argument(
        "--server-id",
        type=int,
        default=5,
        help="Target server_id for app domain mapping sync (default: 5)",
    )
    parser.add_argument(
        "--overwrite",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Overwrite existing AppInstance access_url / url values (default: False)",
    )
    return parser.parse_args(argv)


def _resolve_password(env_name: str) -> str:
    raw = os.environ.get(env_name, "")
    if raw:
        return raw
    if sys.stdin.isatty():
        return getpass.getpass("Zoraxy password: ")
    return ""


async def _run(args: argparse.Namespace) -> dict:
    await init_db()
    password = _resolve_password(args.password_env)

    async with SessionLocal() as session:
        existing = await zoraxy_service.get_zoraxy_connection(session)
        if existing is None and not password.strip():
            raise RuntimeError(
                f"Zoraxy password not found in env var {args.password_env} and stdin is not interactive"
            )

        record = await zoraxy_service.upsert_zoraxy_connection(
            session,
            name="Zoraxy",
            base_url=args.base_url,
            username=args.username,
            password=password or None,
            verify_tls=bool(args.verify_tls),
            public_scheme=args.public_scheme,
            test_connection=False,
        )
        test_result = await zoraxy_service.test_zoraxy_connection(session)
        if not test_result.get("ok"):
            await session.rollback()
            raise RuntimeError(str(test_result.get("message") or "Zoraxy connection test failed"))

        sync_result = await zoraxy_service.sync_app_domains(
            session,
            server_id=args.server_id,
            apply_mappings=True,
            overwrite=bool(args.overwrite),
        )
        await session.commit()

        return {
            "ok": True,
            "connection_id": record.id,
            "base_url": record.base_url,
            "username": record.username,
            "verify_tls": record.verify_tls,
            "public_scheme": record.public_scheme,
            "rule_count": test_result["rule_count"],
            "global_tls": test_result["global_tls"],
            "server_id": args.server_id,
            "matched_count": sync_result["matched_count"],
            "updated_count": sync_result["updated_count"],
            "mappings": sync_result["mappings"],
        }


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        summary = asyncio.run(_run(args))
    except Exception as exc:
        safe_detail = zoraxy_service.sanitize_error_message(
            getattr(exc, "detail", exc),
            secrets_to_redact=[os.environ.get(args.password_env, "")],
        )
        print(json.dumps({"ok": False, "error": safe_detail}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
