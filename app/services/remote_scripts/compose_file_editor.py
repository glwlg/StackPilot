"""Run on a target host; exchange one JSON request over stdin/stdout."""
import hashlib
import hmac
import json
import os
import secrets
import stat
import sys

MAX_BYTES = 4 * 1024 * 1024


def inspect(path):
    if not path.startswith("/") or os.path.normpath(path) != path or "\0" in path:
        raise ValueError("路径无效")
    metadata = os.lstat(path)
    if not stat.S_ISREG(metadata.st_mode):
        return {"editable": False, "reason": "文件不是普通文件"}
    if os.path.realpath(path) != path or metadata.st_nlink != 1:
        return {"editable": False, "reason": "符号链接或多重硬链接文件不能在此保存"}
    if metadata.st_size > MAX_BYTES:
        return {"editable": False, "reason": "文件超过 4 MB"}
    if os.listxattr(path):
        return {"editable": False, "reason": "文件包含扩展属性，不能在此保存"}
    if not os.access(path, os.W_OK) or not os.access(os.path.dirname(path), os.W_OK | os.X_OK):
        return {"editable": False, "reason": "目标文件或目录不可写"}
    return {"editable": True, "reason": ""}


def save(path, baseline, content, backup):
    info = inspect(path)
    if not info["editable"]:
        raise ValueError(info["reason"])
    raw_content = content.encode("utf-8")
    if len(raw_content) > MAX_BYTES:
        raise ValueError("文件超过 4 MB")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    temporary = ""
    try:
        metadata = os.fstat(fd)
        with os.fdopen(fd, "rb", closefd=False) as source:
            original = source.read(MAX_BYTES + 1)
        if len(original) > MAX_BYTES or not hmac.compare_digest(hashlib.sha256(original).hexdigest(), baseline):
            raise ValueError("文件已发生变化，请重新读取")
        backup_fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(backup_fd, "wb") as stream:
            stream.write(original)
            stream.flush()
            os.fsync(stream.fileno())
        temporary = os.path.join(os.path.dirname(path), "." + os.path.basename(path) + ".stackpilot-" + secrets.token_hex(8))
        target_fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(target_fd, "wb") as stream:
            os.fchmod(stream.fileno(), stat.S_IMODE(metadata.st_mode))
            os.fchown(stream.fileno(), metadata.st_uid, metadata.st_gid)
            stream.write(raw_content)
            stream.flush()
            os.fsync(stream.fileno())
        current = os.lstat(path)
        if not inspect(path)["editable"] or (current.st_dev, current.st_ino) != (metadata.st_dev, metadata.st_ino):
            raise ValueError("文件身份已发生变化，请重新读取")
        with open(path, "rb") as stream:
            if not hmac.compare_digest(hashlib.sha256(stream.read(MAX_BYTES + 1)).hexdigest(), baseline):
                raise ValueError("文件已发生变化，请重新读取")
        os.replace(temporary, path)
        temporary = ""
        return {"backup_path": backup, "content_sha256": hashlib.sha256(raw_content).hexdigest()}
    finally:
        os.close(fd)
        if temporary:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass


def main():
    try:
        request = json.load(sys.stdin)
        if request["action"] == "inspect":
            result = inspect(request["path"])
        elif request["action"] == "save":
            result = save(request["path"], request["baseline"], request["content"], request["backup"])
        else:
            raise ValueError("不支持的文件操作")
        print(json.dumps({"ok": True, "result": result}, ensure_ascii=False))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
