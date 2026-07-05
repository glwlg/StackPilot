from pathlib import Path

import pytest
from fastapi import HTTPException

from app.services import system_terminal_service


def test_terminal_dimension_clamps_values():
    assert system_terminal_service.terminal_dimension("500", 120, 20, 240) == 240
    assert system_terminal_service.terminal_dimension("2", 120, 20, 240) == 20
    assert system_terminal_service.terminal_dimension("bad", 120, 20, 240) == 120


def test_system_shell_uses_configured_command(monkeypatch):
    monkeypatch.setattr(system_terminal_service.settings, "system_terminal_shell", "pwsh -NoLogo")

    assert system_terminal_service.system_shell_command() == ["pwsh", "-NoLogo"]


def test_windows_default_shell_disables_profile(monkeypatch):
    monkeypatch.setattr(system_terminal_service.os, "name", "nt")
    monkeypatch.setattr(system_terminal_service.settings, "system_terminal_shell", "")

    command = system_terminal_service.system_shell_command()

    assert command[:6] == ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-NoExit", "-Command"]
    assert "InputEncoding" in command[6]
    assert "OutputEncoding" in command[6]
    assert "UTF8" in command[6]


def test_windows_default_shell_label_hides_startup_command(monkeypatch):
    monkeypatch.setattr(system_terminal_service.os, "name", "nt")
    monkeypatch.setattr(system_terminal_service.settings, "system_terminal_shell", "")
    command = system_terminal_service.system_shell_command()

    assert system_terminal_service.system_shell_label(command) == "powershell.exe -NoLogo -NoProfile -NonInteractive"

    monkeypatch.setattr(system_terminal_service.settings, "system_terminal_shell", "pwsh -NoLogo")
    command = system_terminal_service.system_shell_command()

    assert system_terminal_service.system_shell_label(command) == "pwsh -NoLogo"


def test_posix_default_shell_prefers_zsh_then_bash_then_sh(monkeypatch):
    monkeypatch.setattr(system_terminal_service.os, "name", "posix")
    monkeypatch.setattr(system_terminal_service.settings, "system_terminal_shell", "")
    monkeypatch.setattr(system_terminal_service.shutil, "which", lambda name: "/usr/bin/zsh" if name == "zsh" else None)

    assert system_terminal_service.system_shell_command() == ["zsh"]

    monkeypatch.setattr(system_terminal_service.shutil, "which", lambda name: "/usr/bin/bash" if name == "bash" else None)

    assert system_terminal_service.system_shell_command() == ["bash"]

    monkeypatch.setattr(system_terminal_service.shutil, "which", lambda name: "/usr/bin/sh" if name == "sh" else None)

    assert system_terminal_service.system_shell_command() == ["sh"]


def test_system_terminal_cwd_rejects_missing_path(tmp_path):
    missing = tmp_path / "missing"

    with pytest.raises(HTTPException) as exc:
        system_terminal_service.system_terminal_cwd(str(missing))

    assert exc.value.status_code == 400


def test_system_terminal_cwd_accepts_existing_path(tmp_path):
    target = tmp_path / "work"
    target.mkdir()

    assert system_terminal_service.system_terminal_cwd(str(target)) == str(Path(target).resolve())


def test_windows_pipe_output_normalizes_bare_lf_command_echo():
    normalizer = system_terminal_service._WindowsPipeOutputNormalizer()

    output = normalizer.normalize(b'Write-Output "ok"\nok\r\n\r\nPS P:\\work> ')

    assert output == b'Write-Output "ok"\r\nok\r\n\r\nPS P:\\work> '


def test_windows_pipe_output_preserves_split_crlf():
    normalizer = system_terminal_service._WindowsPipeOutputNormalizer()

    first = normalizer.normalize(b"first\r")
    second = normalizer.normalize(b"\nsecond")

    assert first == b"first"
    assert second == b"\r\nsecond"


def test_windows_pipe_output_turns_lone_cr_into_new_line():
    normalizer = system_terminal_service._WindowsPipeOutputNormalizer()

    output = normalizer.normalize("中文输出可读\rPS P:\\work> ".encode())

    assert output.decode() == "中文输出可读\r\nPS P:\\work> "
