import json
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.models import AppInstance
from app.services import compose_environment


@pytest.fixture
def environment_file(tmp_path, monkeypatch):
    path = tmp_path / 'app.env'
    path.write_text('# keep comment\nexport APP_NAME=demo # app comment\nAPI_TOKEN=private-value\nREMOVE_ME=old\n')
    monkeypatch.setattr(compose_environment.settings, 'host_root_dir', '/')
    monkeypatch.setattr(compose_environment.settings, 'compose_host_write_enabled', True)
    monkeypatch.setattr(compose_environment.settings, 'backup_dir', str(tmp_path / 'backups'))
    instance = AppInstance(
        id=4, compose_project='stackpilot-compose-1234567890abcdef1234',
        config={'runtime': 'compose', 'management': 'managed', 'compose_context': {'files': [], 'env_files': [str(path)]}},
    )
    return instance, path, tmp_path


def test_environment_edit_preserves_comments_masks_values_and_checks_drift(environment_file):
    instance, path, tmp_path = environment_file
    original = path.read_text()
    info = compose_environment.read(instance, str(path))
    assert [item['key'] for item in info['variables']] == ['APP_NAME', 'API_TOKEN', 'REMOVE_ME']
    assert 'private-value' not in json.dumps(info)
    updates = {'APP_NAME': 'new $HOME', 'API_TOKEN': r'back\slash', 'NEW_VALUE': "quote'✓"}
    plan = compose_environment.preview(instance, str(path), info['revision'], updates, ['REMOVE_ME'])
    assert [(item['key'], item['action']) for item in plan['changes']] == [
        ('APP_NAME', '修改'), ('API_TOKEN', '修改'), ('REMOVE_ME', '删除'), ('NEW_VALUE', '新增'),
    ]
    assert 'private-value' not in json.dumps(plan)
    path.write_text(original + '# changed\n')
    with pytest.raises(HTTPException, match='环境文件已变化'):
        compose_environment.save(instance, str(path), info['revision'], updates, ['REMOVE_ME'])
    path.write_text(original)
    result = compose_environment.save(instance, str(path), info['revision'], updates, ['REMOVE_ME'])
    assert result['changed']
    content = path.read_text()
    assert content.startswith('# keep comment\nexport APP_NAME="new \\$HOME" # app comment\n')
    assert 'REMOVE_ME=' not in content
    assert 'NEW_VALUE="quote\'✓"' in content
    backups = list((tmp_path / 'backups' / 'compose-env').iterdir())
    assert len(backups) == 1 and backups[0].read_text() == original
    assert backups[0].stat().st_mode & 0o777 == 0o600


def test_environment_editor_rejects_ambiguous_or_unowned_files(environment_file, tmp_path):
    instance, path, _ = environment_file
    path.write_text('DUP=one\nDUP=two\n')
    with pytest.raises(HTTPException, match='多个定义'):
        compose_environment.read(instance, str(path))
    path.write_text("MULTI='first\nsecond'\n")
    with pytest.raises(HTTPException, match='多行或无效引号'):
        compose_environment.read(instance, str(path))
    with pytest.raises(HTTPException, match='不属于'):
        compose_environment.read(instance, str(tmp_path / 'other.env'))


def test_environment_editor_rejects_links_and_control_characters(environment_file):
    instance, path, _ = environment_file
    hardlink = path.with_name('hardlink.env')
    hardlink.hardlink_to(path)
    info = compose_environment.read(instance, str(path))
    assert not info['editable']
    hardlink.unlink()
    info = compose_environment.read(instance, str(path))
    with pytest.raises(HTTPException, match='不支持的字符'):
        compose_environment.preview(instance, str(path), info['revision'], {'API_TOKEN': 'line\nbreak'}, [])
