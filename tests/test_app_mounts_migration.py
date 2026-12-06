import hashlib
import json

import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.database import _ensure_sqlite_schema


@pytest.mark.asyncio
async def test_legacy_template_and_source_mount_switches_migrate_once():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as conn:
            await conn.exec_driver_sql(
                "CREATE TABLE app_templates (id INTEGER PRIMARY KEY, environment_fields JSON NOT NULL, runtime_options JSON NOT NULL)"
            )
            await conn.exec_driver_sql(
                "CREATE TABLE app_catalog_sources (id INTEGER PRIMARY KEY, key TEXT, name TEXT, maintainer TEXT, "
                "version TEXT, templates JSON, digest TEXT)"
            )
            options = {"host_pid": True, "docker_socket": True, "host_mnt": True, "host_network": False}
            await conn.exec_driver_sql(
                "INSERT INTO app_templates VALUES (?, ?, ?)", (1, "[]", json.dumps(options)),
            )
            templates = [{"key": "external", "runtime_options": options}]
            await conn.exec_driver_sql(
                "INSERT INTO app_catalog_sources VALUES (?, ?, ?, ?, ?, ?, ?)",
                (1, "external", "External", "Maintainer", "1", json.dumps(templates), "old"),
            )
            await _ensure_sqlite_schema(conn)
            await _ensure_sqlite_schema(conn)
            row = (await conn.exec_driver_sql("SELECT runtime_options, mounts FROM app_templates WHERE id = 1")).one()
            assert json.loads(row[0]) == {"host_pid": True, "host_network": False}
            mounts = json.loads(row[1])
            assert [item["source"] for item in mounts] == ["/var/run/docker.sock", "/mnt"]
            assert all(item["read_only"] for item in mounts)

            source_row = (await conn.exec_driver_sql("SELECT templates, digest FROM app_catalog_sources")).one()
            migrated = json.loads(source_row[0])
            assert migrated[0]["runtime_options"] == {"host_pid": True, "host_network": False}
            assert migrated[0]["mounts"] == mounts
            source = {"key": "external", "name": "External", "maintainer": "Maintainer", "version": "1", "templates": migrated}
            encoded = json.dumps(source, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
            assert source_row[1] == hashlib.sha256(encoded).hexdigest()
    finally:
        await engine.dispose()
