"""Validate and use a target host's Docker registry configuration."""
import json
import os
import posixpath
import re
import stat
import subprocess
import sys
from urllib.parse import urlsplit


def registry_for(image):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/@-]{0,239}", image):
        raise ValueError("镜像名称无效")
    first = image.split("/", 1)[0]
    if "/" not in image or not ("." in first or ":" in first or first == "localhost"):
        return "docker.io"
    return first.lower()


def registry_name(value):
    url = value if "://" in value else "//" + value
    host = urlsplit(url).netloc.lower()
    if host in {"docker.io", "index.docker.io", "registry-1.docker.io"}:
        return "docker.io"
    return host


def check(directory, image):
    if not directory.startswith("/") or "\0" in directory or posixpath.normpath(directory) != directory:
        raise ValueError("Docker 认证目录必须是规范的绝对路径")
    if os.path.realpath(directory) != directory or not os.path.isdir(directory):
        raise ValueError("Docker 认证目录不可访问或包含符号链接")
    path = posixpath.join(directory, "config.json")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > 4 * 1024 * 1024:
            raise ValueError("Docker 认证配置不是普通文件或超过大小限制")
        config = json.load(stream)
    if not isinstance(config, dict):
        raise ValueError("Docker 认证配置无效")
    if config.get("credsStore") or config.get("credHelpers"):
        raise ValueError("暂不支持凭据助手，请选择包含直接认证信息的 Docker 配置")
    auths = config.get("auths")
    if not isinstance(auths, dict):
        raise ValueError("Docker 认证配置没有仓库认证信息")
    registry = registry_for(image)
    found = any(
        isinstance(key, str) and isinstance(value, dict) and registry_name(key) == registry
        and any(isinstance(value.get(field), str) and value[field] for field in ("auth", "identitytoken", "registrytoken"))
        for key, value in auths.items()
    )
    if not found:
        raise ValueError("Docker 认证配置中没有该镜像仓库的直接认证信息")


def main():
    try:
        request = json.load(sys.stdin)
        directory, image = request["directory"], request["image"]
        check(directory, image)
        if request["action"] == "pull":
            environment = {
                "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
                "HOME": "/nonexistent",
                "DOCKER_CONFIG": directory,
            }
            result = subprocess.run(
                ["docker", "image", "pull", image], env=environment, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=600, check=False,
            )
            if result.returncode:
                raise ValueError("镜像拉取失败，请检查仓库地址、认证信息和目标机网络")
        elif request["action"] != "check":
            raise ValueError("不支持的镜像操作")
        print(json.dumps({"ok": True}))
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        exc = sys.exc_info()[1]
        error = str(exc) if isinstance(exc, ValueError) else "无法读取认证配置或执行镜像拉取"
        print(json.dumps({"ok": False, "error": error}, ensure_ascii=False))


if __name__ == "__main__":
    main()
