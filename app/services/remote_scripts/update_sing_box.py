"""Update the running systemd-managed sing-box using an official stable release."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path


RELEASE_URL = "https://api.github.com/repos/SagerNet/sing-box/releases/latest"
BACKUP_ROOT = Path("/root/stackpilot-backups")
LOCK_PATH = Path("/run/lock/stackpilot-sing-box-update.lock")
MAX_ARCHIVE_SIZE = 128 * 1024 * 1024
ARCHITECTURES = {
    "x86_64": "amd64",
    "amd64": "amd64",
    "aarch64": "arm64",
    "arm64": "arm64",
    "armv7l": "armv7",
    "armv7": "armv7",
    "i386": "386",
    "i686": "386",
}


def emit(key: str, value: str) -> None:
    print(f"{key}={value}", flush=True)


def command(args: list[str], *, timeout: int = 30, **kwargs: object) -> subprocess.CompletedProcess:
    result = subprocess.run(args, text=True, capture_output=True, timeout=timeout, **kwargs)
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout or f"命令失败：{args[0]}").strip())
    return result


def service_pid() -> int:
    output = command(["systemctl", "show", "sing-box.service", "--property=MainPID", "--value"]).stdout.strip()
    if not output.isdigit() or int(output) <= 0:
        raise RuntimeError("sing-box.service 未运行，无法确认正在使用的程序和配置")
    return int(output)


def running_service() -> dict:
    command(["systemctl", "is-active", "--quiet", "sing-box.service"])
    pid = service_pid()
    proc = Path("/proc") / str(pid)
    binary = (proc / "exe").resolve(strict=True)
    arguments = [os.fsdecode(item) for item in (proc / "cmdline").read_bytes().split(b"\0") if item]
    if not arguments or arguments.count("run") != 1 or not binary.is_file():
        raise RuntimeError("无法识别正在运行的 sing-box 命令")
    cwd = (proc / "cwd").resolve(strict=True)
    environment = {}
    for item in (proc / "environ").read_bytes().split(b"\0"):
        if b"=" in item:
            key, value = item.split(b"=", 1)
            environment[os.fsdecode(key)] = os.fsdecode(value)
    version_output = command([str(proc / "exe"), "version"]).stdout.splitlines()
    match = re.fullmatch(r"sing-box version (\S+)", version_output[0] if version_output else "")
    if not match:
        raise RuntimeError("无法识别正在运行的 sing-box 版本")
    return {
        "pid": pid,
        "binary": binary,
        "arguments": arguments,
        "cwd": cwd,
        "environment": environment,
        "version": match.group(1),
    }


def current_architecture() -> str:
    architecture = ARCHITECTURES.get(os.uname().machine.lower())
    if not architecture:
        raise RuntimeError(f"不支持服务器架构：{os.uname().machine}")
    return architecture


def latest_release(architecture: str) -> dict:
    request = urllib.request.Request(RELEASE_URL, headers={"User-Agent": "StackPilot", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(request, timeout=45) as response:
        release = json.load(response)
    tag = str(release.get("tag_name") or "")
    if release.get("prerelease") or release.get("draft") or not re.fullmatch(r"v\d+\.\d+\.\d+", tag):
        raise RuntimeError("GitHub 未返回有效的 sing-box 稳定版")
    version = tag[1:]
    asset_name = f"sing-box-{version}-linux-{architecture}.tar.gz"
    assets = [asset for asset in release.get("assets", []) if asset.get("name") == asset_name]
    if len(assets) != 1:
        raise RuntimeError(f"最新版本没有匹配架构的发行包：{architecture}")
    asset = assets[0]
    digest = str(asset.get("digest") or "")
    url = str(asset.get("browser_download_url") or "")
    parsed = urllib.parse.urlsplit(url)
    expected_path = f"/SagerNet/sing-box/releases/download/{tag}/{asset_name}"
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest) or parsed.scheme != "https" or parsed.netloc != "github.com" or parsed.path != expected_path:
        raise RuntimeError("发行包地址或 SHA-256 校验值无效")
    return {"version": version, "name": asset_name, "url": url, "sha256": digest[7:]}


def download_binary(release: dict, directory: Path) -> Path:
    archive = directory / "release.tar.gz"
    request = urllib.request.Request(release["url"], headers={"User-Agent": "StackPilot"})
    digest = hashlib.sha256()
    total = 0
    with urllib.request.urlopen(request, timeout=45) as response, archive.open("wb") as output:
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_ARCHIVE_SIZE:
                raise RuntimeError("发行包过大")
            digest.update(chunk)
            output.write(chunk)
    if digest.hexdigest() != release["sha256"]:
        raise RuntimeError("发行包 SHA-256 校验失败")
    expected = release["name"][:-7] + "/sing-box"
    binary = directory / "sing-box"
    with tarfile.open(archive, "r:gz") as package:
        member = package.getmember(expected)
        if not member.isfile() or member.size > MAX_ARCHIVE_SIZE:
            raise RuntimeError("发行包中的 sing-box 程序无效")
        source = package.extractfile(member)
        if source is None:
            raise RuntimeError("无法读取发行包中的 sing-box 程序")
        with source, binary.open("wb") as output:
            shutil.copyfileobj(source, output)
    binary.chmod(0o755)
    output = command([str(binary), "version"]).stdout.splitlines()
    if not output or output[0] != f"sing-box version {release['version']}":
        raise RuntimeError("下载的程序版本与发行版本不一致")
    return binary


def config_paths(service: dict) -> list[Path]:
    args = service["arguments"]
    paths = []
    index = 1
    while index < len(args):
        argument = args[index]
        value = ""
        if argument in {"-c", "--config", "-C", "--config-directory"}:
            index += 1
            if index >= len(args):
                raise RuntimeError("sing-box 配置路径参数不完整")
            value = args[index]
        elif argument.startswith("--config=") or argument.startswith("--config-directory="):
            value = argument.split("=", 1)[1]
        elif argument.startswith("-c") or argument.startswith("-C"):
            value = argument[2:]
        if value:
            path = Path(value)
            paths.append((path if path.is_absolute() else service["cwd"] / path).resolve(strict=True))
        index += 1
    if not paths:
        paths.append((service["cwd"] / "config.json").resolve(strict=True))
    return paths


def validate_configuration(binary: Path, service: dict) -> None:
    args = [str(binary), *service["arguments"][1:]]
    args[args.index("run")] = "check"
    try:
        command(args, timeout=60, cwd=str(service["cwd"]), env=service["environment"])
    except (RuntimeError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"新版本无法通过现有配置检查，未替换程序：{exc}") from exc


def backup_service(service: dict, paths: list[Path]) -> Path:
    BACKUP_ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = Path(tempfile.mkdtemp(prefix=f"sing-box-update-{stamp}-", dir=str(BACKUP_ROOT)))
    backup.chmod(0o700)
    shutil.copy2(service["binary"], backup / "sing-box")
    with tarfile.open(backup / "config.tar.gz", "w:gz") as archive:
        for index, path in enumerate(paths):
            archive.add(path, arcname=f"config-{index}/{path.name}")
    return backup


def install_binary(candidate: Path, destination: Path) -> None:
    original = destination.stat()
    fd, temporary = tempfile.mkstemp(prefix=".stackpilot-sing-box-", dir=str(destination.parent))
    try:
        with os.fdopen(fd, "wb") as target, candidate.open("rb") as source:
            shutil.copyfileobj(source, target)
            target.flush()
            os.fsync(target.fileno())
        os.chown(temporary, original.st_uid, original.st_gid)
        os.chmod(temporary, original.st_mode & 0o7777)
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def update() -> None:
    emit("stackpilot_stage", "check")
    service = running_service()
    release = latest_release(current_architecture())
    emit("previous_version", service["version"])
    emit("target_version", release["version"])
    current = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:[-+].+)?", service["version"])
    if not current:
        raise RuntimeError("无法比较当前版本，请检查 sing-box 版本号")
    installed = tuple(map(int, current.groups()))
    target = tuple(map(int, release["version"].split(".")))
    if installed > target:
        raise RuntimeError("当前版本高于最新稳定版，已停止更新，避免降级")
    if service["version"] == release["version"]:
        emit("update_status", "already_latest")
        return

    with tempfile.TemporaryDirectory(prefix="stackpilot-sing-box-update-") as work:
        emit("stackpilot_stage", "download")
        candidate = download_binary(release, Path(work))
        emit("stackpilot_stage", "validate")
        validate_configuration(candidate, service)
        paths = config_paths(service)
        if service_pid() != service["pid"]:
            raise RuntimeError("检查期间 sing-box 服务发生变化，请重新执行")
        emit("stackpilot_stage", "backup")
        backup = backup_service(service, paths)
        emit("backup_path", str(backup))
        if service_pid() != service["pid"]:
            raise RuntimeError("备份期间 sing-box 服务发生变化，请重新执行")
        emit("stackpilot_stage", "install")
        install_binary(candidate, service["binary"])
        command(["systemctl", "restart", "sing-box.service"], timeout=90)
        emit("stackpilot_stage", "verify")
        time.sleep(1)
        command(["systemctl", "is-active", "--quiet", "sing-box.service"])
        running = running_service()
        if running["version"] != release["version"] or running["binary"] != service["binary"]:
            raise RuntimeError("服务运行的程序或版本与更新目标不一致")
        emit("update_status", "updated")


def main() -> int:
    try:
        if os.geteuid() != 0:
            raise RuntimeError("更新 sing-box 需要 root 或免密 sudo 权限")
        LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOCK_PATH.open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            update()
        return 0
    except (Exception, KeyboardInterrupt) as exc:
        print(f"更新失败：{exc}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
