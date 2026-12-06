import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import marketplace
from app.core.database import Base
from app.models import AppInstance
from app.services import app_catalog_sources, app_market, compose_template, managed_compose


def template_payload():
    return {
        "key": "compose-test", "name": "Compose Test", "category": "自定义", "description": "多服务应用",
        "version": "1", "risk_level": "medium", "capabilities": ["多服务"],
        "environment_fields": [
            {"key": "APP_SECRET", "label": "密钥", "type": "password", "required": True},
            {"key": "WEB_PORT", "label": "端口", "type": "text", "required": True},
        ],
        "compose_content": "services:\n  web:\n    image: nginx:stable-alpine\n",
    }


@pytest.mark.asyncio
async def test_compose_template_round_trip_and_source_visibility():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions() as session:
            created = await marketplace.create_compose_template(marketplace.ComposeTemplateRequest(**template_payload()), session)
            assert created["runtime"] == "compose"
            assert "compose_content" not in created
            listed = next(item for item in await marketplace.apps(session) if item["key"] == "compose-test")
            assert "compose_content" not in listed
            detail = await marketplace.app_detail("compose-test", session)
            assert "compose_content" not in detail
            source = await marketplace.compose_template_source("compose-test", session)
            assert source["compose_content"] == template_payload()["compose_content"]
            changed = template_payload() | {"description": "更新后的应用"}
            updated = await marketplace.update_compose_template(
                "compose-test", marketplace.ComposeTemplateUpdateRequest(**changed, revision=created["template_revision"]), session,
            )
            assert updated["description"] == "更新后的应用"
            with pytest.raises(HTTPException, match="模板已变化"):
                await marketplace.update_compose_template(
                    "compose-test", marketplace.ComposeTemplateUpdateRequest(**changed, revision=created["template_revision"]), session,
                )
            with pytest.raises(HTTPException, match="应用模板已存在"):
                await marketplace.create_compose_template(marketplace.ComposeTemplateRequest(**template_payload()), session)
            await marketplace.delete_template("compose-test", session)
            await session.flush()
            with pytest.raises(HTTPException, match="应用模板不存在"):
                await app_market.get_template(session, "compose-test")
    finally:
        await engine.dispose()


def test_external_compose_source_validation_and_private_content():
    item = template_payload() | {"runtime": "compose", "install_enabled": True}
    source = {"schema_version": 1, "source": {"key": "community", "name": "Community"}, "templates": [item]}
    result = app_catalog_sources._decode(json.dumps(source))
    assert result["templates"][0]["runtime"] == "compose"
    assert result["templates"][0]["compose_content"] == item["compose_content"]
    item["environment_fields"].append(dict(item["environment_fields"][0]))
    with pytest.raises(HTTPException, match="变量名称重复"):
        app_catalog_sources._decode(json.dumps(source))


@pytest.mark.asyncio
async def test_template_preview_install_rechecks_and_keeps_private_files(tmp_path, monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(compose_template.settings, "managed_apps_dir", str(tmp_path))
    monkeypatch.setattr(compose_template, "assert_project_unused", lambda _: None)
    calls = []

    async def local_target(*_args):
        return SimpleNamespace(id=1)

    def fake_preview(project, context):
        source = Path(context["files"][0]).read_bytes()
        env_path = Path(context["env_files"][0])
        env = env_path.read_bytes()
        assert os.stat(env_path).st_mode & 0o777 == 0o600
        revision = hashlib.sha256(project.encode() + source + env).hexdigest()
        return {
            "project": project, "context": context, "revision": revision, "runtime_revision": "a" * 64,
            "services": [{"name": "web", "image": "nginx", "ports": [], "mounts": []}],
            "volumes": [], "networks": [], "builds": [], "containers": [],
        }

    def fake_action(instance, action, revision, runtime_revision):
        assert action == "up" and revision == instance.config["compose_revision"]
        assert runtime_revision == "a" * 64
        calls.append(instance.compose_project)
        return {"action": action}

    monkeypatch.setattr(marketplace, "_compose_install_target", local_target)
    monkeypatch.setattr(managed_compose, "preview", fake_preview)
    monkeypatch.setattr(managed_compose, "action", fake_action)
    try:
        async with sessions() as session:
            created = await marketplace.create_compose_template(marketplace.ComposeTemplateRequest(**template_payload()), session)
            await session.commit()
            values = {
                "target_scope": {"type": "server", "server_id": 1},
                "app_key": "compose-test", "template_revision": created["template_revision"],
                "environment": {"APP_SECRET": "private-$-value", "WEB_PORT": "32555"}, "profiles": [],
            }
            preview = await marketplace.preview_compose_template_install(marketplace.ComposeTemplatePreviewRequest(**values), session)
            assert not list(tmp_path.iterdir())
            assert "private-$-value" not in json.dumps(preview)
            request = values | {
                "name": "Example", "project": preview["project"],
                "revision": preview["revision"], "runtime_revision": preview["runtime_revision"],
            }
            changed = request | {"environment": {"APP_SECRET": "different-private-value", "WEB_PORT": "32555"}}
            with pytest.raises(HTTPException, match="配置已变化"):
                await marketplace.install_compose_template(marketplace.ComposeTemplateInstallRequest(**changed), session)
            assert not list(tmp_path.iterdir())
            installed = await marketplace.install_compose_template(marketplace.ComposeTemplateInstallRequest(**request), session)
            assert installed["status"] == "running" and len(calls) == 1
            instance = await session.scalar(select(AppInstance).where(AppInstance.id == installed["instance_id"]))
            assert instance.app_key == "compose-test"
            assert "private-$-value" not in json.dumps(instance.config)
            assert (tmp_path / preview["project"] / "stackpilot.env").is_file()
            assert os.stat(tmp_path / preview["project"] / "stackpilot.env").st_mode & 0o777 == 0o600
    finally:
        await engine.dispose()


def test_compose_preview_rejects_secret_in_resource_name():
    preview = {"services": [{"image": "registry.example/private-secret"}], "volumes": [], "networks": [], "builds": []}
    with pytest.raises(HTTPException, match="密文变量不能"):
        compose_template.check_preview_secrets(preview, ["private-secret"])
