from datetime import datetime
from types import SimpleNamespace

import pytest

from app.api.backups import delete_missing_backup_record, serialize_backup


def _backup(path: str, *, status: str = "available", target_type: str = "sqlite"):
    return SimpleNamespace(
        id=7,
        target_type=target_type,
        target_id="stackpilot",
        name="demo backup",
        path=path,
        size=128,
        status=status,
        created_at=datetime(2026, 7, 4, 8, 0, 0),
    )


def test_serialize_backup_marks_missing_file_unrestorable(tmp_path):
    row = _backup(str(tmp_path / "missing.db"))

    payload = serialize_backup(row)

    assert payload["status"] == "missing"
    assert payload["record_status"] == "available"
    assert payload["status_label"] == "文件缺失/不可恢复"
    assert payload["file_exists"] is False
    assert payload["restorable"] is False
    assert payload["can_download"] is False
    assert payload["can_preview"] is False
    assert "重新创建备份" in payload["next_step"]


def test_serialize_backup_keeps_existing_file_available(tmp_path):
    backup_file = tmp_path / "stackpilot.db"
    backup_file.write_text("ok", encoding="utf-8")

    payload = serialize_backup(_backup(str(backup_file)))

    assert payload["status"] == "available"
    assert payload["status_label"] == "可恢复"
    assert payload["file_exists"] is True
    assert payload["restorable"] is True
    assert payload["can_download"] is True
    assert payload["can_preview"] is True


@pytest.mark.anyio
async def test_delete_missing_backup_record_rejects_existing_file(tmp_path):
    backup_file = tmp_path / "stackpilot.db"
    backup_file.write_text("ok", encoding="utf-8")
    row = _backup(str(backup_file))
    deleted = []

    class FakeSession:
        async def get(self, model, row_id):
            return row

        async def delete(self, item):
            deleted.append(item)

    with pytest.raises(Exception) as exc:
        await delete_missing_backup_record(7, FakeSession())

    assert getattr(exc.value, "status_code", None) == 409
    assert deleted == []


@pytest.mark.anyio
async def test_delete_missing_backup_record_removes_stale_record(tmp_path):
    row = _backup(str(tmp_path / "missing.db"))
    deleted = []

    class FakeSession:
        async def get(self, model, row_id):
            return row

        async def delete(self, item):
            deleted.append(item)

    result = await delete_missing_backup_record(7, FakeSession())

    assert result == {"id": 7, "deleted": True}
    assert deleted == [row]
