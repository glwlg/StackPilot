"""Import and review explicitly supplied application catalog manifests."""
from __future__ import annotations

import hashlib
import hmac
import json
import posixpath
import re
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models import AppCatalogSource, AppTemplateRecord, ComposeTemplateRecord
from app.services import app_market

KEY = re.compile(r'^[a-z0-9][a-z0-9-]{0,79}$')
ENV = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
TEMPLATE_FIELDS = app_market.REQUIRED_TEMPLATE_FIELDS | {
    'environment', 'environment_fields', 'runtime_options', 'mounts', 'maintainer', 'homepage', 'template_version', 'updated_at',
    'runtime', 'compose_content',
}


def _compose_template(item: dict[str, Any], index: int) -> dict[str, Any]:
    allowed = {
        'runtime', 'key', 'name', 'category', 'description', 'version', 'risk_level', 'capabilities',
        'install_enabled', 'environment_fields', 'compose_content', 'maintainer', 'homepage', 'template_version', 'updated_at',
    }
    if set(item) - allowed:
        raise HTTPException(status_code=400, detail=f'Compose 模板 {index + 1} 包含不支持的字段')
    normalized = dict(item)
    for field, maximum in (
        ('key', 80), ('name', 160), ('category', 80), ('description', 1000),
        ('version', 80), ('risk_level', 20), ('compose_content', 1024 * 1024),
    ):
        value = normalized.get(field)
        if not isinstance(value, str) or not value.strip() or len(value.encode('utf-8')) > maximum or '\0' in value:
            raise HTTPException(status_code=400, detail=f'Compose 模板 {index + 1} 的 {field} 无效')
        if field != 'compose_content':
            normalized[field] = value.strip()
    if not KEY.fullmatch(normalized['key']) or normalized['risk_level'] not in {'low', 'medium', 'high'}:
        raise HTTPException(status_code=400, detail=f'Compose 模板 {index + 1} 的标识或风险等级无效')
    if not isinstance(normalized.get('install_enabled'), bool):
        raise HTTPException(status_code=400, detail=f'Compose 模板 {index + 1} 的安装状态无效')
    capabilities = normalized.get('capabilities')
    if not isinstance(capabilities, list) or len(capabilities) > 50 or any(
        not isinstance(value, str) or not value.strip() or len(value) > 160 for value in capabilities
    ):
        raise HTTPException(status_code=400, detail=f'Compose 模板 {index + 1} 的功能标签无效')
    fields = normalized.get('environment_fields', [])
    if not isinstance(fields, list) or len(fields) > 100:
        raise HTTPException(status_code=400, detail=f'Compose 模板 {index + 1} 的变量表单无效')
    clean_fields = []
    for field in fields:
        if not isinstance(field, dict) or set(field) - {'key', 'label', 'type', 'required'}:
            raise HTTPException(status_code=400, detail=f'Compose 模板 {index + 1} 的变量表单无效')
        key, label = field.get('key'), field.get('label')
        if (not isinstance(key, str) or len(key) > 120 or not ENV.fullmatch(key)
                or not isinstance(label, str) or not label.strip() or len(label) > 160
                or field.get('type', 'text') not in {'text', 'password'}
                or not isinstance(field.get('required', False), bool)):
            raise HTTPException(status_code=400, detail=f'Compose 模板 {index + 1} 的变量表单无效')
        clean_fields.append({'key': key, 'label': label.strip(), 'type': field.get('type', 'text'), 'required': field.get('required', False)})
    if len({field['key'] for field in clean_fields}) != len(clean_fields):
        raise HTTPException(status_code=400, detail=f'Compose 模板 {index + 1} 的变量名称重复')
    for field in ('maintainer', 'homepage', 'template_version', 'updated_at'):
        if field in normalized and (not isinstance(normalized[field], str) or len(normalized[field]) > 1000):
            raise HTTPException(status_code=400, detail=f'Compose 模板 {index + 1} 的 {field} 无效')
    normalized.update(
        environment_fields=clean_fields, image='', default_port=0, container_port=0,
        volumes=[], runtime_options={},
    )
    return normalized


def _decode(text: str) -> dict[str, Any]:
    if len(text.encode('utf-8')) > 2 * 1024 * 1024:
        raise HTTPException(status_code=400, detail='应用源清单不能超过 2 MB')
    try:
        raw = json.loads(text)
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail='应用源清单不是有效的 JSON') from exc
    if not isinstance(raw, dict) or raw.get('schema_version') != 1 or not isinstance(raw.get('source'), dict):
        raise HTTPException(status_code=400, detail='应用源清单格式或版本无效')
    source = raw['source']
    key, name = str(source.get('key') or '').strip(), str(source.get('name') or '').strip()
    maintainer, version = str(source.get('maintainer') or '').strip(), str(source.get('version') or '').strip()
    if not KEY.fullmatch(key) or key in {'builtin', 'custom'} or not name or len(name) > 160:
        raise HTTPException(status_code=400, detail='应用源标识或名称无效')
    if len(maintainer) > 160 or len(version) > 80:
        raise HTTPException(status_code=400, detail='应用源维护者或版本过长')
    templates = raw.get('templates')
    if not isinstance(templates, list) or not 1 <= len(templates) <= 200:
        raise HTTPException(status_code=400, detail='应用源需要包含 1 至 200 个模板')
    result = []
    for index, item in enumerate(templates):
        if not isinstance(item, dict) or set(item) - TEMPLATE_FIELDS:
            raise HTTPException(status_code=400, detail=f'模板 {index + 1} 包含不支持的字段')
        if item.get('runtime') == 'compose':
            result.append(_compose_template(item, index))
            continue
        if item.get('runtime', 'docker') != 'docker' or 'compose_content' in item:
            raise HTTPException(status_code=400, detail=f'模板 {index + 1} 的运行方式无效')
        try:
            normalized = app_market._normalize_source_template(item, Path('应用源清单'), index)
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not KEY.fullmatch(normalized['key']):
            raise HTTPException(status_code=400, detail=f'模板 {index + 1} 的标识无效')
        if type(normalized['default_port']) is not int or type(normalized['container_port']) is not int:
            raise HTTPException(status_code=400, detail=f'模板 {normalized["key"]} 的端口无效')
        for field, maximum in (('name', 160), ('category', 80), ('description', 1000), ('image', 240), ('version', 80)):
            if len(normalized[field]) > maximum:
                raise HTTPException(status_code=400, detail=f'模板 {normalized["key"]} 的 {field} 过长')
        if any(char.isspace() for char in normalized['image']):
            raise HTTPException(status_code=400, detail=f'模板 {normalized["key"]} 的镜像无效')
        if len(normalized['capabilities']) > 50 or len(normalized['volumes']) > 30:
            raise HTTPException(status_code=400, detail=f'模板 {normalized["key"]} 的资源数量超出限制')
        destinations = normalized['volumes']
        if len(set(destinations)) != len(destinations) or any(
            not item.startswith('/') or '\0' in item or posixpath.normpath(item) != item or item == '/'
            for item in destinations
        ):
            raise HTTPException(status_code=400, detail=f'模板 {normalized["key"]} 的挂载目录无效')
        environment = normalized.get('environment') or {}
        if len(environment) > 100 or any(not ENV.fullmatch(key) or len(value) > 10000 or '\0' in value for key, value in environment.items()):
            raise HTTPException(status_code=400, detail=f'模板 {normalized["key"]} 的环境变量无效')
        fields = normalized.get('environment_fields') or []
        keys = [field['key'] for field in fields]
        if len(keys) > 100 or len(set(keys)) != len(keys) or any(not ENV.fullmatch(key) for key in keys):
            raise HTTPException(status_code=400, detail=f'模板 {normalized["key"]} 的变量表单无效')
        if any(field.get('type', 'text') not in {'text', 'password'} or not isinstance(field.get('required', False), bool) for field in fields):
            raise HTTPException(status_code=400, detail=f'模板 {normalized["key"]} 的变量表单类型无效')
        options = normalized.get('runtime_options') or {}
        if not isinstance(options, dict):
            raise HTTPException(status_code=400, detail=f'模板 {normalized["key"]} 的运行选项无效')
        app_market._validate_runtime_options(options)
        for field in ('maintainer', 'homepage', 'template_version', 'updated_at'):
            if field in normalized and (not isinstance(normalized[field], str) or len(normalized[field]) > 1000):
                raise HTTPException(status_code=400, detail=f'模板 {normalized["key"]} 的 {field} 无效')
        result.append(normalized)
    keys = [item['key'] for item in result]
    if len(set(keys)) != len(keys):
        raise HTTPException(status_code=409, detail='应用源内有重复的模板标识')
    return {'key': key, 'name': name, 'maintainer': maintainer, 'version': version, 'templates': result}


def _digest(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
    return hashlib.sha256(encoded).hexdigest()


async def inspect(session: AsyncSession, text: str) -> tuple[dict[str, Any], dict[str, Any], AppCatalogSource | None]:
    source = _decode(text)
    records = (await session.execute(select(AppCatalogSource))).scalars().all()
    custom = (await session.execute(select(AppTemplateRecord.key))).scalars().all()
    custom_compose = (await session.execute(select(ComposeTemplateRecord.key))).scalars().all()
    existing = next((row for row in records if row.key == source['key']), None)
    occupied = {item['key'] for item in app_market.APP_TEMPLATES} | set(custom) | set(custom_compose)
    for row in records:
        if row.key != source['key']:
            occupied.update(item['key'] for item in row.templates)
    conflicts = sorted({item['key'] for item in source['templates']} & occupied)
    if conflicts:
        raise HTTPException(status_code=409, detail=f'模板标识已存在：{"、".join(conflicts[:10])}')
    old = {item['key']: item for item in existing.templates} if existing else {}
    new = {item['key']: item for item in source['templates']}
    content_digest = _digest(source)
    previous_digest = existing.digest if existing else ''
    revision = hmac.new(settings.secret_key.encode(), f'{content_digest}:{previous_digest}'.encode(), hashlib.sha256).hexdigest()
    result = {
        'key': source['key'], 'name': source['name'], 'maintainer': source['maintainer'], 'version': source['version'],
        'revision': revision, 'updating': existing is not None, 'template_count': len(new),
        'added': sorted(set(new) - set(old)), 'removed': sorted(set(old) - set(new)),
        'changed': sorted(key for key in set(old) & set(new) if _digest(old[key]) != _digest(new[key])),
        'templates': [
            {'key': item['key'], 'name': item['name'], 'image': item['image'], 'version': item['version'],
             'risk_level': item['risk_level'], 'runtime': item.get('runtime', 'docker'),
             'compose_content': item.get('compose_content') if item.get('runtime') == 'compose' else None,
             'runtime_options': item.get('runtime_options') or {}, 'mounts': item.get('mounts') or []}
            for item in source['templates']
        ],
    }
    return source, result, existing


async def save(session: AsyncSession, text: str, revision: str) -> AppCatalogSource:
    source, result, existing = await inspect(session, text)
    if not hmac.compare_digest(result['revision'], revision):
        raise HTTPException(status_code=409, detail='应用源已变化，请重新检查')
    row = existing or AppCatalogSource(key=source['key'])
    row.name = source['name']
    row.maintainer = source['maintainer']
    row.version = source['version']
    row.templates = source['templates']
    row.digest = _digest(source)
    session.add(row)
    await session.flush()
    await session.refresh(row)
    return row
