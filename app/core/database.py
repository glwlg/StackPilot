from collections.abc import AsyncGenerator
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.core.config import settings


class Base(DeclarativeBase):
    pass


connect_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
engine = create_async_engine(settings.database_url, connect_args=connect_args, future=True)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    async with SessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def init_db() -> None:
    from app import models  # noqa: F401

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        if settings.database_url.startswith("sqlite"):
            await _ensure_sqlite_schema(conn)


async def _ensure_sqlite_schema(conn: AsyncConnection) -> None:
    subscriptions = await _table_columns(conn, "subscriptions")
    if subscriptions and "check_result" not in subscriptions:
        await conn.exec_driver_sql("ALTER TABLE subscriptions ADD COLUMN check_result JSON NOT NULL DEFAULT '{}'")
    servers = await _table_columns(conn, "servers")
    if servers:
        server_columns = {
            "ssh_user": "VARCHAR(80) NOT NULL DEFAULT 'root'",
            "provider": "VARCHAR(80)",
            "region": "VARCHAR(120)",
            "environment": "VARCHAR(40) NOT NULL DEFAULT 'prod'",
            "status": "VARCHAR(40) NOT NULL DEFAULT 'unchecked'",
            "ssh_status": "VARCHAR(40) NOT NULL DEFAULT 'unchecked'",
            "ssh_latency_ms": "INTEGER",
            "sing_box_status": "VARCHAR(40) NOT NULL DEFAULT 'unknown'",
            "sing_box_version": "VARCHAR(80)",
            "nginx_status": "VARCHAR(40) NOT NULL DEFAULT 'unknown'",
            "nginx_version": "VARCHAR(80)",
            "certificate_days": "INTEGER",
            "load_15m": "VARCHAR(40)",
            "memory_percent": "INTEGER",
            "disk_percent": "INTEGER",
            "subscription_total": "INTEGER NOT NULL DEFAULT 0",
            "subscription_healthy": "INTEGER NOT NULL DEFAULT 0",
            "subscription_status": "VARCHAR(40) NOT NULL DEFAULT 'unchecked'",
            "public_endpoint": "VARCHAR(500)",
            "subscription_url": "VARCHAR(1000)",
            "subscription_domain": "VARCHAR(255)",
            "subscription_scheme": "VARCHAR(20)",
            "expected_node_host": "VARCHAR(255)",
            "sni": "VARCHAR(255)",
            "rathole_endpoint": "VARCHAR(255)",
            "tunnel_mode": "VARCHAR(80)",
            "notes": "TEXT",
            "install_config": "JSON NOT NULL DEFAULT '{}'",
            "last_checked_at": "DATETIME",
        }
        for column_name, column_type in server_columns.items():
            if column_name not in servers:
                await conn.exec_driver_sql(f"ALTER TABLE servers ADD COLUMN {column_name} {column_type}")
        await _backfill_sqlite_network_profiles(conn)
    ops_tasks = await _table_columns(conn, "ops_tasks")
    if ops_tasks and "batch_id" not in ops_tasks:
        await conn.exec_driver_sql("ALTER TABLE ops_tasks ADD COLUMN batch_id INTEGER")


async def _table_columns(conn: AsyncConnection, table_name: str) -> set[str]:
    rows = (await conn.exec_driver_sql(f"PRAGMA table_info({table_name})")).mappings().all()
    return {str(row["name"]) for row in rows}


async def _backfill_sqlite_network_profiles(conn: AsyncConnection) -> None:
    profiles = await _table_columns(conn, "server_network_profiles")
    if not profiles:
        return
    await conn.exec_driver_sql(
        """
        INSERT OR IGNORE INTO server_network_profiles (
            server_id,
            sing_box_status,
            sing_box_version,
            nginx_status,
            nginx_version,
            certificate_days,
            public_endpoint,
            subscription_url,
            subscription_domain,
            subscription_scheme,
            expected_node_host,
            sni,
            rathole_endpoint,
            tunnel_mode,
            detected_config,
            updated_at
        )
        SELECT
            id,
            COALESCE(sing_box_status, 'unknown'),
            sing_box_version,
            COALESCE(nginx_status, 'unknown'),
            nginx_version,
            certificate_days,
            public_endpoint,
            subscription_url,
            subscription_domain,
            subscription_scheme,
            expected_node_host,
            sni,
            rathole_endpoint,
            tunnel_mode,
            '{}',
            COALESCE(updated_at, CURRENT_TIMESTAMP)
        FROM servers
        """
    )
