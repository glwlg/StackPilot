from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Plugin

BUILTIN_PLUGINS = [
    {
        "key": "subscription-manager",
        "name": "订阅入口检查",
        "version": "0.1.0",
        "status": "enabled",
        "permissions": ["network:check", "subscription:read", "subscription:write"],
        "ai_callable": False,
    },
    {
        "key": "ops-skill-runner",
        "name": "自定义运维 Skill",
        "version": "0.1.0",
        "status": "available",
        "permissions": ["task:create", "docker:read"],
        "ai_callable": True,
    },
]


async def ensure_builtin_plugins(session: AsyncSession) -> None:
    for payload in BUILTIN_PLUGINS:
        exists = await session.scalar(select(Plugin).where(Plugin.key == payload["key"]))
        if exists is None:
            session.add(Plugin(**payload))
        else:
            exists.name = payload["name"]
            exists.version = payload["version"]
            exists.permissions = payload["permissions"]
            exists.ai_callable = payload["ai_callable"]
            session.add(exists)
    await session.flush()
