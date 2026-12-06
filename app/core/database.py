from collections.abc import AsyncGenerator
import hashlib
import json
from sqlalchemy import Column, MetaData, Table, UniqueConstraint, event
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.schema import CreateTable

from app.core.config import settings


class Base(DeclarativeBase):
    pass


connect_args = {"check_same_thread": False, "timeout": 30} if settings.database_url.startswith("sqlite") else {}
engine = create_async_engine(settings.database_url, connect_args=connect_args, future=True)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


if settings.database_url.startswith("sqlite"):

    @event.listens_for(engine.sync_engine, "connect")
    def _configure_sqlite_connection(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.execute("PRAGMA temp_store=MEMORY")
        finally:
            cursor.close()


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
    backup_schedules = await _table_columns(conn, "backup_schedules")
    if backup_schedules and "resource_selection" not in backup_schedules:
        await conn.exec_driver_sql("ALTER TABLE backup_schedules ADD COLUMN resource_selection JSON")
    app_templates = await _table_columns(conn, "app_templates")
    if app_templates and "environment_fields" not in app_templates:
        await conn.exec_driver_sql("ALTER TABLE app_templates ADD COLUMN environment_fields JSON NOT NULL DEFAULT '[]'")
    if app_templates and "runtime_options" not in app_templates:
        await conn.exec_driver_sql("ALTER TABLE app_templates ADD COLUMN runtime_options JSON NOT NULL DEFAULT '{}'")
    if app_templates and "mounts" not in app_templates:
        await conn.exec_driver_sql("ALTER TABLE app_templates ADD COLUMN mounts JSON NOT NULL DEFAULT '[]'")
        await _migrate_legacy_app_mounts(conn)
    await _migrate_app_instance_target_uniqueness(conn)
    app_instances = await _table_columns(conn, "app_instances")
    if app_instances and "access_url" not in app_instances:
        await conn.exec_driver_sql("ALTER TABLE app_instances ADD COLUMN access_url VARCHAR(500)")
    await _ensure_sqlite_indexes(conn)


async def _ensure_sqlite_indexes(conn: AsyncConnection) -> None:
    index_statements = (
        ("ops_tasks", "CREATE INDEX IF NOT EXISTS ix_ops_tasks_server_id ON ops_tasks (server_id)"),
        ("ops_tasks", "CREATE INDEX IF NOT EXISTS ix_ops_tasks_batch_id ON ops_tasks (batch_id)"),
        ("ops_tasks", "CREATE INDEX IF NOT EXISTS ix_ops_tasks_created_at ON ops_tasks (created_at)"),
        ("backups", "CREATE INDEX IF NOT EXISTS ix_backups_server_id ON backups (server_id)"),
        ("backups", "CREATE INDEX IF NOT EXISTS ix_backups_created_at ON backups (created_at)"),
    )
    existing_tables: dict[str, set[str]] = {}
    for table_name, statement in index_statements:
        if table_name not in existing_tables:
            existing_tables[table_name] = await _table_columns(conn, table_name)
        if existing_tables[table_name]:
            await conn.exec_driver_sql(statement)


async def _migrate_legacy_app_mounts(conn: AsyncConnection) -> None:
    from app.services.app_mounts import migrate_legacy_options

    rows = (await conn.exec_driver_sql("SELECT id, runtime_options, mounts FROM app_templates")).all()
    for row_id, raw_options, raw_mounts in rows:
        options, mounts = migrate_legacy_options(json.loads(raw_options or "{}"), json.loads(raw_mounts or "[]"))
        await conn.exec_driver_sql(
            "UPDATE app_templates SET runtime_options = ?, mounts = ? WHERE id = ?",
            (json.dumps(options, ensure_ascii=False), json.dumps(mounts, ensure_ascii=False), row_id),
        )
    if not await _table_columns(conn, "app_catalog_sources"):
        return
    sources = (await conn.exec_driver_sql(
        "SELECT id, key, name, maintainer, version, templates FROM app_catalog_sources"
    )).all()
    for source_id, key, name, maintainer, version, raw_templates in sources:
        templates = json.loads(raw_templates or "[]")
        changed = False
        for template in templates:
            options = template.get("runtime_options") or {}
            if "docker_socket" not in options and "host_mnt" not in options:
                continue
            template["runtime_options"], template["mounts"] = migrate_legacy_options(
                options, template.get("mounts") or [],
            )
            changed = True
        if changed:
            source = {"key": key, "name": name, "maintainer": maintainer, "version": version, "templates": templates}
            content = json.dumps(source, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
            await conn.exec_driver_sql(
                "UPDATE app_catalog_sources SET templates = ?, digest = ? WHERE id = ?",
                (json.dumps(templates, ensure_ascii=False), hashlib.sha256(content).hexdigest(), source_id),
            )


async def _migrate_app_instance_target_uniqueness(conn: AsyncConnection) -> None:
    from app.models import AppInstance

    existing = await _table_columns(conn, "app_instances")
    if not existing:
        return
    indexes = (await conn.exec_driver_sql("PRAGMA index_list('app_instances')")).mappings().all()
    legacy = False
    for index in indexes:
        if not index["unique"]:
            continue
        name = str(index["name"])
        escaped = name.replace("'", "''")
        columns = [str(row["name"]) for row in (await conn.exec_driver_sql(f"PRAGMA index_info('{escaped}')")).mappings().all()]
        if columns == ["compose_project"]:
            if index["origin"] != "u":
                raise RuntimeError("应用实例存在自定义的全局项目唯一索引，无法自动迁移")
            legacy = True
    if not legacy:
        return
    expected = {column.name for column in AppInstance.__table__.columns}
    if not (existing <= expected):
        raise RuntimeError("应用实例表结构与预期不一致，无法自动迁移")
    definitions = (await conn.exec_driver_sql(
        "SELECT sql FROM sqlite_master WHERE tbl_name = 'app_instances' AND type IN ('index', 'trigger') AND sql IS NOT NULL"
    )).scalars().all()
    migration_columns = [column for column in AppInstance.__table__.columns if column.name in existing]
    new_table = Table(
        "stackpilot_app_instances_migration",
        MetaData(),
        *[
            Column(column.name, column.type, primary_key=column.primary_key, nullable=column.nullable)
            for column in migration_columns
        ],
        UniqueConstraint("server_id", "compose_project", name="uq_app_instance_target_project"),
    )
    create_sql = str(CreateTable(new_table).compile(dialect=conn.dialect))
    columns = ", ".join(f'"{column.name}"' for column in migration_columns)
    async with conn.begin_nested():
        await conn.exec_driver_sql(create_sql)
        await conn.exec_driver_sql(f'INSERT INTO "stackpilot_app_instances_migration" ({columns}) SELECT {columns} FROM "app_instances"')
        await conn.exec_driver_sql('DROP TABLE "app_instances"')
        await conn.exec_driver_sql('ALTER TABLE "stackpilot_app_instances_migration" RENAME TO "app_instances"')
        for definition in definitions:
            await conn.exec_driver_sql(definition)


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
