"""Inspect and remove explicitly selected paths on an SSH target."""
import hashlib
import json
import os
import posixpath
import re
import shutil
import stat
import sys


def within(path, parent):
    return path == parent or path.startswith(parent.rstrip("/") + "/")


def mounts():
    result = []
    with open("/proc/self/mountinfo", encoding="utf-8") as stream:
        for line in stream:
            fields = line.split()
            if len(fields) < 5:
                raise ValueError("无法读取系统挂载信息")
            result.append(os.path.realpath(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), fields[4])))
    return result


def fingerprint(path, metadata, server_id):
    value = [path, path, metadata.st_dev, metadata.st_ino, stat.S_IFMT(metadata.st_mode), server_id]
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def inspect(path, protected, points, server_id):
    item = {"path": path, "kind": "unknown", "removable": False, "reason": "", "fingerprint": "", "_resolved": ""}
    try:
        if not path.startswith("/") or "\0" in path or posixpath.normpath(path) != path:
            raise ValueError("挂载路径不是规范的绝对路径")
        resolved = os.path.realpath(path)
        metadata = os.lstat(path)
        os.stat(path)
        item["_resolved"] = resolved
        roots = {"/", "/bin", "/boot", "/data", "/etc", "/home", "/lib", "/lib64", "/media",
                 "/mnt", "/opt", "/root", "/run", "/sbin", "/srv", "/tmp", "/usr", "/var"}
        if path in roots or any(within(path, p) or within(p, path) or within(resolved, p) or within(p, resolved) for p in protected):
            item["reason"] = "系统或 Docker 存储路径不可删除"
        elif resolved != path:
            item["reason"] = "挂载路径包含符号链接，不能删除"
        elif not stat.S_ISDIR(metadata.st_mode) and not stat.S_ISREG(metadata.st_mode):
            item["reason"] = "只能删除普通文件或目录"
        elif stat.S_ISREG(metadata.st_mode) and metadata.st_nlink != 1:
            item["reason"] = "多重硬链接文件不能删除"
        elif any(within(point, path) for point in points):
            item["reason"] = "路径本身或其内部包含系统挂载点"
        elif not os.access(os.path.dirname(path), os.W_OK | os.X_OK) or (
            stat.S_ISDIR(metadata.st_mode) and not os.access(path, os.R_OK | os.W_OK | os.X_OK)
        ):
            item["reason"] = "无权读取或删除此路径"
        elif stat.S_ISDIR(metadata.st_mode) and not shutil.rmtree.avoids_symlink_attacks:
            item["reason"] = "目标系统不支持安全删除目录"
        else:
            item.update(kind="directory" if stat.S_ISDIR(metadata.st_mode) else "file", removable=True,
                        fingerprint=fingerprint(path, metadata, server_id))
    except FileNotFoundError:
        item["reason"] = "路径不存在"
    except PermissionError:
        item["reason"] = "无权访问此路径"
    except (OSError, ValueError) as exc:
        item["reason"] = "无法检查路径：" + str(exc)
    return item


def remove(item, protected, server_id):
    path = item["path"]
    current = inspect(path, protected, mounts(), server_id)
    if not current["removable"] or current["fingerprint"] != item["fingerprint"]:
        raise ValueError("路径已变化或不可删除：" + (current["reason"] or path))
    parts = path.strip("/").split("/")
    directory = os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        metadata = os.stat(parts[-1], dir_fd=directory, follow_symlinks=False)
        if fingerprint(path, metadata, server_id) != item["fingerprint"]:
            raise ValueError("路径身份已发生变化")
        if any(within(point, path) for point in mounts()):
            raise ValueError("路径本身或其内部包含系统挂载点")
        if stat.S_ISDIR(metadata.st_mode):
            shutil.rmtree(parts[-1], dir_fd=directory)
        elif stat.S_ISREG(metadata.st_mode) and metadata.st_nlink == 1:
            os.unlink(parts[-1], dir_fd=directory)
        else:
            raise ValueError("路径不是可删除的独立普通文件或目录")
    finally:
        os.close(directory)


def main():
    try:
        request = json.load(sys.stdin)
        docker_root = request["docker_root"]
        if not isinstance(docker_root, str) or not docker_root.startswith("/") or posixpath.normpath(docker_root) != docker_root:
            raise ValueError("Docker 存储路径无效")
        protected = ["/proc", "/sys", "/dev", "/run", "/var/run", "/etc", "/usr", "/boot",
                     "/var/lib/docker", docker_root, os.path.realpath(docker_root)]
        if request["action"] == "inspect":
            points = mounts()
            result = [inspect(path, protected, points, request["server_id"]) for path in request["paths"]]
        elif request["action"] == "remove":
            remove(request["item"], protected, request["server_id"])
            result = True
        else:
            raise ValueError("不支持的存储操作")
        print(json.dumps({"ok": True, "result": result}, ensure_ascii=False))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
