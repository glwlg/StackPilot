from fastapi import HTTPException
import pytest

from app.services import file_service


def test_delete_rejects_server_root(tmp_path, monkeypatch):
    monkeypatch.setattr(file_service.settings, "host_root_dir", str(tmp_path))

    with pytest.raises(HTTPException) as exc:
        file_service.delete_path("")

    assert exc.value.status_code == 400
    assert tmp_path.exists()


def test_list_directory_reads_server_root(tmp_path, monkeypatch):
    (tmp_path / "etc").mkdir()
    (tmp_path / "var").mkdir()
    monkeypatch.setattr(file_service.settings, "host_root_dir", str(tmp_path))

    payload = file_service.list_directory("")

    assert payload["root"] == "/"
    assert payload["path"] == ""
    assert [entry["path"] for entry in payload["entries"]] == ["etc", "var"]


def test_absolute_request_stays_inside_server_root(tmp_path, monkeypatch):
    target = tmp_path / "home" / "opsuser"
    target.mkdir(parents=True)
    monkeypatch.setattr(file_service.settings, "host_root_dir", str(tmp_path))

    assert file_service.resolve_workspace_path("/home/opsuser") == target.resolve()
