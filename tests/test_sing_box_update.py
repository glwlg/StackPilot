import io
import os
import subprocess
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import vps as vps_api
from app.core.database import Base
from app.models import Server
from app.services import vps_service
from app.services.remote_scripts import update_sing_box as updater


@pytest.fixture
def update_environment(tmp_path, monkeypatch):
    binary = tmp_path / "sing-box"
    binary.write_text("old binary")
    binary.chmod(0o755)
    config = tmp_path / "config.json"
    config.write_text('{"inbounds":[]}')
    service = {
        "pid": 123,
        "binary": binary,
        "arguments": [str(binary), "run", "-c", str(config)],
        "cwd": tmp_path,
        "environment": {"PATH": os.environ["PATH"], "CHECK_FAIL": "0"},
        "version": "1.13.7",
    }
    release = {"version": "1.14.4"}
    calls = []
    real_command = updater.command

    def running():
        return {**service, "version": release["version"]} if calls else service

    def download(_, directory):
        candidate = directory / "sing-box"
        candidate.write_text(
            '#!/bin/sh\n'
            'if [ "$1" = "check" ] && [ "$CHECK_FAIL" = "0" ] && [ -f "$3" ]; then exit 0; fi\n'
            'echo "invalid existing configuration" >&2\n'
            'exit 1\n'
        )
        candidate.chmod(0o755)
        return candidate

    def command(args, **kwargs):
        if args[0] == "systemctl":
            calls.append(args[1])
            return subprocess.CompletedProcess(args, 0, "", "")
        return real_command(args, **kwargs)

    monkeypatch.setattr(updater, "BACKUP_ROOT", tmp_path / "backups")
    monkeypatch.setattr(updater, "running_service", running)
    monkeypatch.setattr(updater, "service_pid", lambda: service["pid"])
    monkeypatch.setattr(updater, "current_architecture", lambda: "amd64")
    monkeypatch.setattr(updater, "latest_release", lambda _: release)
    monkeypatch.setattr(updater, "download_binary", download)
    monkeypatch.setattr(updater, "command", command)
    monkeypatch.setattr(updater.time, "sleep", lambda _: None)
    return service, release, calls, config


def test_update_preserves_config_and_backs_up_previous_binary(update_environment, capsys):
    service, _, calls, config = update_environment
    updater.update()

    assert calls == ["restart", "is-active"]
    assert service["binary"].read_text().startswith("#!/bin/sh")
    assert config.read_text() == '{"inbounds":[]}'
    backups = list(updater.BACKUP_ROOT.iterdir())
    assert len(backups) == 1
    assert (backups[0] / "sing-box").read_text() == "old binary"
    with tarfile.open(backups[0] / "config.tar.gz") as archive:
        assert archive.extractfile("config-0/config.json").read() == b'{"inbounds":[]}'
    output = capsys.readouterr().out
    assert "update_status=updated" in output
    assert f"backup_path={backups[0]}" in output


def test_incompatible_config_never_replaces_binary_or_restarts(update_environment):
    service, _, calls, config = update_environment
    service["environment"]["CHECK_FAIL"] = "1"

    with pytest.raises(RuntimeError, match="未替换程序"):
        updater.update()

    assert service["binary"].read_text() == "old binary"
    assert config.read_text() == '{"inbounds":[]}'
    assert calls == []
    assert not updater.BACKUP_ROOT.exists()


def test_restart_failure_keeps_a_backup_of_the_original_binary(update_environment, monkeypatch, capsys):
    service, _, _, _ = update_environment
    real_command = updater.command

    def command(args, **kwargs):
        if args[:2] == ["systemctl", "restart"]:
            raise RuntimeError("restart failed")
        return real_command(args, **kwargs)

    monkeypatch.setattr(updater, "command", command)
    with pytest.raises(RuntimeError, match="restart failed"):
        updater.update()

    backup = next(updater.BACKUP_ROOT.iterdir())
    assert (backup / "sing-box").read_text() == "old binary"
    assert service["binary"].read_text().startswith("#!/bin/sh")
    assert f"backup_path={backup}" in capsys.readouterr().out


def test_latest_version_does_not_download_or_restart(update_environment, monkeypatch, capsys):
    service, release, calls, _ = update_environment
    service["version"] = release["version"]
    monkeypatch.setattr(updater, "download_binary", lambda *_: pytest.fail("unexpected download"))

    updater.update()

    assert "update_status=already_latest" in capsys.readouterr().out
    assert calls == []
    assert service["binary"].read_text() == "old binary"


def test_newer_installed_version_is_not_downgraded(update_environment, monkeypatch):
    service, _, calls, _ = update_environment
    service["version"] = "1.15.0-alpha.1"
    monkeypatch.setattr(updater, "download_binary", lambda *_: pytest.fail("unexpected download"))

    with pytest.raises(RuntimeError, match="避免降级"):
        updater.update()
    assert calls == []
    assert service["binary"].read_text() == "old binary"


def test_bad_release_checksum_is_rejected_before_extraction(tmp_path, monkeypatch):
    monkeypatch.setattr(updater.urllib.request, "urlopen", lambda *args, **kwargs: io.BytesIO(b"bad archive"))
    release = {"name": "sing-box-1.14.4-linux-amd64.tar.gz", "url": "https://example.test/file", "sha256": "0" * 64}
    with pytest.raises(RuntimeError, match="SHA-256 校验失败"):
        updater.download_binary(release, tmp_path)
    assert not (tmp_path / "sing-box").exists()


def test_update_requires_confirmation(monkeypatch):
    monkeypatch.setattr(vps_service, "run_sing_box_update", lambda _: pytest.fail("unexpected update"))
    result = vps_service.prepare_vps_operation(SimpleNamespace(name="server", id=1), "update-sing-box")
    assert result["status"] == "waiting_confirmation"


def test_remote_update_script_is_valid_shell():
    result = subprocess.run(["sh", "-n"], input=vps_service._sing_box_update_script(), text=True, capture_output=True)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("removed", ["deploy-rdp-suite", "deploy-derp"])
def test_removed_operations_are_unavailable(removed):
    with pytest.raises(ValueError, match="不支持"):
        vps_service.prepare_vps_operation(SimpleNamespace(name="server", id=1), removed, confirm=True)


def test_failed_update_reports_precise_stage_and_backup(monkeypatch):
    monkeypatch.setattr(vps_service, "_sing_box_update_script", lambda: "remote script")
    monkeypatch.setattr(vps_service, "_run_remote_shell", lambda *args, **kwargs: {
        "returncode": 1,
        "stdout": "stackpilot_stage=install\nbackup_path=/root/backups/example\n",
        "stderr": "restart failed",
    })
    result = vps_service.run_sing_box_update(SimpleNamespace())
    assert result["status"] == "failed"
    assert result["backup_path"] == "/root/backups/example"
    assert [step["status"] for step in result["steps"]] == ["done", "done", "done", "done", "failed", "pending"]


def test_latest_version_reports_skipped_steps(monkeypatch):
    monkeypatch.setattr(vps_service, "_sing_box_update_script", lambda: "remote script")
    monkeypatch.setattr(vps_service, "_run_remote_shell", lambda *args, **kwargs: {
        "returncode": 0,
        "stdout": "previous_version=1.14.4\ntarget_version=1.14.4\nupdate_status=already_latest\n",
        "stderr": "",
    })
    monkeypatch.setattr(vps_service, "detect_server_state", lambda _: {
        "status": "available", "detected": {"sing_box_status": "running"},
    })
    result = vps_service.run_sing_box_update(SimpleNamespace())
    assert result["status"] == "success"
    assert [step["status"] for step in result["steps"]] == ["done", "skipped", "skipped", "skipped", "skipped", "skipped"]
    assert result["probe_result"]["detected"]["sing_box_version"] == "sing-box version 1.14.4"


def test_update_does_not_mark_a_stopped_service_as_running(monkeypatch):
    monkeypatch.setattr(vps_service, "_sing_box_update_script", lambda: "remote script")
    monkeypatch.setattr(vps_service, "_run_remote_shell", lambda *args, **kwargs: {
        "returncode": 0,
        "stdout": "previous_version=1.14.4\ntarget_version=1.14.4\nupdate_status=already_latest\n",
        "stderr": "",
    })
    monkeypatch.setattr(vps_service, "detect_server_state", lambda _: {
        "status": "available", "detected": {"sing_box_status": "failed"},
    })
    result = vps_service.run_sing_box_update(SimpleNamespace())
    assert result["status"] == "warning"
    assert result["probe_result"]["detected"]["sing_box_status"] == "failed"
    assert result["steps"][-1]["status"] == "warning"


@pytest.mark.asyncio
async def test_update_api_records_verified_version(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    monkeypatch.setattr(vps_service, "run_sing_box_update", lambda _: {
        "status": "success",
        "steps": [{"label": "验证运行状态", "status": "done", "detail": "服务运行中"}],
        "target_version": "1.14.4",
        "probe_result": {
            "status": "available",
            "detected": {"sing_box_version": "sing-box version 1.14.4", "sing_box_status": "running"},
        },
    })

    async def no_probe(*args):
        return []

    monkeypatch.setattr(vps_api, "probe_server_capabilities", no_probe)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            server = Server(name="test", host="192.0.2.1", auth_type="ssh-key", sing_box_version="sing-box version 1.13.7")
            session.add(server)
            await session.commit()
            response = await vps_api.create_server_operation(
                server.id, vps_api.VpsOperationRequest(operation_type="update-sing-box", confirm=True), session,
            )
            await session.commit()
            await session.refresh(server)
            assert response["operation"]["status"] == "success"
            assert server.sing_box_version == "sing-box version 1.14.4"
    finally:
        await engine.dispose()
