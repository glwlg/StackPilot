"""File-level backup operations executed on an SSH target."""
import hashlib
import json
import os
import posixpath
import re
import shutil
import stat
import sys
import tempfile
import zipfile
import zlib

CHUNK = 1024 * 1024
MAX_FILES = 100000


def within(path, parent):
    return path == parent or path.startswith(parent.rstrip("/") + "/")


def mount_points():
    points = []
    with open("/proc/self/mountinfo", encoding="utf-8") as stream:
        for line in stream:
            fields = line.split()
            if len(fields) < 5:
                raise ValueError("无法读取系统挂载信息")
            points.append(os.path.realpath(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), fields[4])))
    return points


def open_root(path, expected=None):
    if not isinstance(path, str) or not path.startswith("/") or path == "/" or "\0" in path or posixpath.normpath(path) != path:
        raise ValueError("数据目录路径无效")
    if any(within(point, path) for point in mount_points()):
        raise ValueError("数据目录本身或其内部包含系统挂载点")
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in path.strip("/").split("/"):
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        info = os.fstat(fd)
        identity = [info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode)]
        if expected is not None and identity != expected:
            raise ValueError("数据目录身份已变化")
        return fd, identity
    except BaseException:
        os.close(fd)
        raise


def check_root(source):
    fd, identity = open_root(source["path"], source.get("identity"))
    os.close(fd)
    return identity


def relative_parts(relative):
    if not isinstance(relative, str) or not relative or relative.startswith("/") or "\\" in relative or "\0" in relative:
        raise ValueError("备份文件路径无效")
    parts = relative.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError("备份文件路径无效")
    if len(parts) > 128:
        raise ValueError("备份路径层级过深")
    return parts


def validate_destination(root_fd, relative):
    parts = relative_parts(relative)
    fd = os.dup(root_fd)
    try:
        for index, part in enumerate(parts):
            try:
                info = os.stat(part, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                return
            last = index == len(parts) - 1
            if last:
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ValueError("恢复目标不是独立普通文件：" + relative)
            else:
                if not stat.S_ISDIR(info.st_mode):
                    raise ValueError("恢复路径包含符号链接或非目录：" + relative)
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd)
                fd = child
    finally:
        os.close(fd)


def files(directory, prefix="", depth=0):
    if depth > 128:
        raise ValueError("数据目录层级过深")
    with os.scandir(directory) as stream:
        entries = sorted(stream, key=lambda entry: entry.name)
    for entry in entries:
        relative = prefix + entry.name
        relative_parts(relative)
        info = entry.stat(follow_symlinks=False)
        if stat.S_ISLNK(info.st_mode):
            continue
        if stat.S_ISDIR(info.st_mode):
            child = os.open(entry.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            try:
                current = os.fstat(child)
                if (info.st_dev, info.st_ino) != (current.st_dev, current.st_ino):
                    raise ValueError("数据目录在读取时发生变化：" + relative)
                yield from files(child, relative + "/", depth + 1)
            finally:
                os.close(child)
        elif stat.S_ISREG(info.st_mode):
            if info.st_nlink != 1:
                raise ValueError("数据包含多重硬链接文件：" + relative)
            fd = os.open(entry.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            try:
                current = os.fstat(fd)
                if (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns) != (
                    current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns
                ) or not stat.S_ISREG(current.st_mode) or current.st_nlink != 1:
                    raise ValueError("数据文件在读取时发生变化：" + relative)
                yield relative, fd, current
            finally:
                os.close(fd)


def unchanged(fd, original, relative):
    current = os.fstat(fd)
    if (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns, current.st_nlink) != (
        original.st_dev, original.st_ino, original.st_size, original.st_mtime_ns, 1
    ):
        raise ValueError("数据文件在读取时发生变化：" + relative)


def scan(sources, destinations):
    result = []
    count = 0
    for source, names in zip(sources, destinations):
        root, _ = open_root(source["path"], source["identity"])
        try:
            for name in names:
                validate_destination(root, name)
            current = []
            for relative, fd, info in files(root):
                count += 1
                if count > MAX_FILES:
                    raise ValueError("数据文件数量超过限制")
                crc = 0
                while True:
                    chunk = os.read(fd, CHUNK)
                    if not chunk:
                        break
                    crc = zlib.crc32(chunk, crc)
                unchanged(fd, info, relative)
                current.append([relative, info.st_size, crc & 0xffffffff, info.st_mtime_ns])
            check_root(source)
            result.append(sorted(current))
        finally:
            os.close(root)
    return result


def signature(rows):
    return hashlib.sha256(json.dumps(rows, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def export(sources, metadata):
    count = 0
    with zipfile.ZipFile(sys.stdout.buffer, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
        archive.writestr("metadata.json", json.dumps(metadata, ensure_ascii=False, indent=2))
        for index, source in enumerate(sources):
            root, _ = open_root(source["path"], source["identity"])
            try:
                for relative, fd, info in files(root):
                    count += 1
                    if count > MAX_FILES:
                        raise ValueError("数据文件数量超过限制")
                    with archive.open("resources/%d/%s" % (index, relative), "w", force_zip64=True) as target:
                        while True:
                            chunk = os.read(fd, CHUNK)
                            if not chunk:
                                break
                            target.write(chunk)
                    unchanged(fd, info, relative)
                check_root(source)
            finally:
                os.close(root)


def write_file(root, relative, archive, entry):
    parts = relative_parts(relative)
    directory = os.dup(root)
    try:
        for part in parts[:-1]:
            try:
                os.mkdir(part, dir_fd=directory)
            except FileExistsError:
                pass
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(parts[-1], os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o666, dir_fd=directory)
        with os.fdopen(fd, "wb") as target:
            info = os.fstat(target.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("恢复目标不是独立普通文件：" + relative)
            os.ftruncate(target.fileno(), 0)
            with archive.open(entry) as source:
                shutil.copyfileobj(source, target, CHUNK)
    finally:
        os.close(directory)


def restore(sources, expected_signature, expected_archive):
    with tempfile.TemporaryFile() as temporary:
        digest = hashlib.sha256()
        while True:
            chunk = sys.stdin.buffer.read(CHUNK)
            if not chunk:
                break
            digest.update(chunk)
            temporary.write(chunk)
        if digest.hexdigest() != expected_archive:
            raise ValueError("备份文件已变化，请重新预览")
        temporary.seek(0)
        with zipfile.ZipFile(temporary) as archive:
            entries = [[] for _ in sources]
            seen = set()
            for entry in archive.infolist():
                if entry.filename == "metadata.json":
                    continue
                if entry.is_dir():
                    raise ValueError("备份包含不支持的目录记录")
                mode = (entry.external_attr >> 16) & 0o170000
                if mode not in (0, stat.S_IFREG):
                    raise ValueError("备份包含非普通文件")
                matched = False
                for index in range(len(sources)):
                    prefix = "resources/%d/" % index
                    if entry.filename.startswith(prefix):
                        relative = entry.filename[len(prefix):]
                        relative_parts(relative)
                        key = (index, relative)
                        if key in seen:
                            raise ValueError("备份包含重复路径：" + relative)
                        seen.add(key)
                        entries[index].append((relative, entry))
                        matched = True
                        break
                if not matched or len(seen) > MAX_FILES:
                    raise ValueError("备份包含无效路径或文件数量超过限制")
            names = [[relative for relative, _ in group] for group in entries]
            current = scan(sources, names)
            if signature(current) != expected_signature:
                raise ValueError("恢复目标已变化，请重新预览")
            for source, group in zip(sources, entries):
                root, _ = open_root(source["path"], source["identity"])
                try:
                    for relative, entry in group:
                        check_root(source)
                        write_file(root, relative, archive, entry)
                finally:
                    os.close(root)


def main():
    try:
        request = json.loads(sys.stdin.buffer.readline(64 * 1024 * 1024))
        action = request["action"]
        if action == "inspect":
            result = []
            for source in request["sources"]:
                try:
                    result.append({"identity": check_root(source), "error": ""})
                except (OSError, ValueError) as exc:
                    result.append({"identity": None, "error": str(exc)})
        elif action == "scan":
            if len(request["sources"]) != len(request["destinations"]):
                raise ValueError("备份目录清单无效")
            result = scan(request["sources"], request["destinations"])
        elif action == "export":
            export(request["sources"], request["metadata"])
            return
        elif action == "restore":
            restore(request["sources"], request["signature"], request["archive_sha256"])
            result = True
        else:
            raise ValueError("不支持的备份操作")
        print(json.dumps({"ok": True, "result": result}, ensure_ascii=False))
    except (OSError, ValueError, KeyError, TypeError, EOFError, zipfile.BadZipFile, zipfile.LargeZipFile) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
