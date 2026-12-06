from __future__ import annotations

import errno
import io
import posixpath
import stat
import zipfile
from contextlib import contextmanager
from typing import BinaryIO, Iterator

import paramiko
from fastapi import HTTPException, status

from app.models import Server, ServerCredential
from app.services.runner_service import ensure_trusted_host_key
from app.services.ssh_client import load_private_key, open_pinned_ssh_client


class RemoteFileService:
    def __init__(self, server: Server, credential: ServerCredential, private_key: str) -> None:
        self.server = server
        self.credential = credential
        self.private_key = private_key

    def list_directory(self, relative_path: str = "") -> dict:
        with self._sftp() as sftp:
            target = _absolute_path(relative_path)
            attrs = _stat(sftp, target, missing_detail="目录不存在")
            if not stat.S_ISDIR(attrs.st_mode):
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="目标不是目录")
            entries = []
            try:
                children = sftp.listdir_attr(target)
            except OSError as exc:
                _raise_file_error(exc, "目录不可读取")
            for item in sorted(children, key=lambda attr: (not stat.S_ISDIR(attr.st_mode), attr.filename.lower())):
                child_path = posixpath.join(target, item.filename) if target != "/" else f"/{item.filename}"
                entries.append(_path_info_from_attr(child_path, item))
            return {"root": "/", "path": _relative_path(target), "entries": entries}

    def get_path_permissions(self, relative_path: str) -> dict:
        with self._sftp() as sftp:
            info = self._path_info(sftp, _absolute_path(relative_path), "路径不存在")
            info["owner_read"] = bool(info["mode"] & 0o400)
            info["owner_write"] = bool(info["mode"] & 0o200)
            info["owner_execute"] = bool(info["mode"] & 0o100)
            info["group_read"] = bool(info["mode"] & 0o040)
            info["group_write"] = bool(info["mode"] & 0o020)
            info["group_execute"] = bool(info["mode"] & 0o010)
            info["other_read"] = bool(info["mode"] & 0o004)
            info["other_write"] = bool(info["mode"] & 0o002)
            info["other_execute"] = bool(info["mode"] & 0o001)
            return info

    def chmod_path(self, relative_path: str, mode: str) -> dict:
        cleaned = mode.strip()
        if len(cleaned) not in {3, 4} or any(char not in "01234567" for char in cleaned):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="权限格式无效")
        with self._sftp() as sftp:
            target = _absolute_path(relative_path)
            _ensure_not_root(target)
            _stat(sftp, target, missing_detail="路径不存在")
            try:
                sftp.chmod(target, int(cleaned, 8))
            except OSError as exc:
                _raise_file_error(exc, "权限修改失败")
            return self._path_info(sftp, target, "路径不存在")

    def large_files(self, relative_path: str = "", limit: int = 50, min_size: int = 10 * 1024 * 1024) -> dict:
        with self._sftp() as sftp:
            root = _absolute_path(relative_path)
            attrs = _stat(sftp, root, missing_detail="目录不存在")
            if not stat.S_ISDIR(attrs.st_mode):
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目录不存在")
            rows = []
            for path, item in _walk(sftp, root, max_entries=max(1, min(limit * 20, 5000))):
                if stat.S_ISREG(item.st_mode) and int(item.st_size or 0) >= min_size:
                    rows.append(_path_info_from_attr(path, item))
            rows.sort(key=lambda item: item["size"], reverse=True)
            return {"path": _relative_path(root), "matches": rows[: max(1, min(limit, 500))]}

    def read_text_file(self, relative_path: str) -> dict:
        with self._sftp() as sftp:
            target = _absolute_path(relative_path)
            attrs = _stat(sftp, target, missing_detail="文件不存在")
            if not stat.S_ISREG(attrs.st_mode):
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="文件不存在")
            if int(attrs.st_size or 0) > 512 * 1024:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="文件超过 512 KB，不能直接编辑")
            try:
                with sftp.open(target, "rb") as remote_file:
                    content = remote_file.read().decode("utf-8")
            except UnicodeDecodeError as exc:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="文件不是 UTF-8 文本") from exc
            except OSError as exc:
                _raise_file_error(exc, "文件不可读取")
            return {"path": _relative_path(target), "content": content}

    def download_file(self, relative_path: str) -> tuple[str, bytes]:
        with self._sftp() as sftp:
            target = _absolute_path(relative_path)
            attrs = _stat(sftp, target, missing_detail="文件不存在")
            if not stat.S_ISREG(attrs.st_mode):
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="文件不存在")
            try:
                with sftp.open(target, "rb") as remote_file:
                    return posixpath.basename(target) or "download", remote_file.read()
            except OSError as exc:
                _raise_file_error(exc, "文件不可下载")

    def open_download_stream(
        self,
        relative_path: str,
        *,
        chunk_size: int = 65536,
    ) -> tuple[str, int | None, Iterator[bytes]]:
        client, sftp = self._open_sftp_connection()
        remote_file = None
        try:
            target = _absolute_path(relative_path)
            attrs = _stat(sftp, target, missing_detail="文件不存在")
            if not stat.S_ISREG(attrs.st_mode):
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="文件不存在")
            size = int(attrs.st_size) if attrs.st_size is not None else None
            try:
                remote_file = sftp.open(target, "rb")
            except OSError as exc:
                _raise_file_error(exc, "文件不可下载")
            filename = posixpath.basename(target) or "download"
        except BaseException:
            if remote_file is not None:
                try:
                    remote_file.close()
                except OSError:
                    pass
            try:
                sftp.close()
            except OSError:
                pass
            client.close()
            raise

        def iterator() -> Iterator[bytes]:
            try:
                while True:
                    chunk = remote_file.read(chunk_size)
                    if not chunk:
                        break
                    yield chunk
            finally:
                try:
                    remote_file.close()
                except OSError:
                    pass
                try:
                    sftp.close()
                except OSError:
                    pass
                client.close()

        return filename, size, iterator()

    def write_text_file(self, relative_path: str, content: str) -> dict:
        with self._sftp() as sftp:
            target = _absolute_path(relative_path)
            _mkdir_p(sftp, posixpath.dirname(target))
            try:
                with sftp.open(target, "wb") as remote_file:
                    remote_file.write(content.encode("utf-8"))
            except OSError as exc:
                _raise_file_error(exc, "文件保存失败")
            return {"path": _relative_path(target), "size": int(_stat(sftp, target, missing_detail="文件不存在").st_size or 0)}

    def create_directory(self, relative_path: str) -> dict:
        with self._sftp() as sftp:
            target = _absolute_path(relative_path)
            if _exists(sftp, target):
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="目录已存在")
            _mkdir_p(sftp, target)
            return self._path_info(sftp, target, "目录不存在")

    def upload_file(self, relative_path: str, filename: str, file_obj: BinaryIO) -> dict:
        if "/" in filename or "\\" in filename or not filename:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="文件名无效")
        with self._sftp() as sftp:
            directory = _absolute_path(relative_path)
            _mkdir_p(sftp, directory)
            target = posixpath.join(directory, filename) if directory != "/" else f"/{filename}"
            if _exists(sftp, target):
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="文件已存在")
            try:
                if hasattr(file_obj, "seek"):
                    file_obj.seek(0)
                sftp.putfo(file_obj, target)
            except OSError as exc:
                _raise_file_error(exc, "文件上传失败")
            return self._path_info(sftp, target, "文件不存在")

    def delete_path(self, relative_path: str) -> dict:
        with self._sftp() as sftp:
            target = _absolute_path(relative_path)
            _ensure_not_root(target)
            payload = self._path_info(sftp, target, "路径不存在")
            try:
                self._delete_path(sftp, target)
            except OSError as exc:
                _raise_file_error(exc, "删除失败")
            return {"deleted": True, "target": payload}

    def rename_path(self, relative_path: str, new_name: str) -> dict:
        if "/" in new_name or "\\" in new_name or not new_name.strip():
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="名称无效")
        with self._sftp() as sftp:
            target = _absolute_path(relative_path)
            _ensure_not_root(target)
            _stat(sftp, target, missing_detail="路径不存在")
            destination = posixpath.join(posixpath.dirname(target), new_name.strip())
            if _exists(sftp, destination):
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="目标已存在")
            try:
                sftp.rename(target, destination)
            except OSError as exc:
                _raise_file_error(exc, "重命名失败")
            return self._path_info(sftp, destination, "路径不存在")

    def move_path(self, relative_path: str, destination_dir: str) -> dict:
        with self._sftp() as sftp:
            target = _absolute_path(relative_path)
            _ensure_not_root(target)
            destination_root = _absolute_path(destination_dir)
            target_attrs = _stat(sftp, target, missing_detail="路径不存在")
            root_attrs = _stat(sftp, destination_root, missing_detail="目标目录不存在")
            if not stat.S_ISDIR(root_attrs.st_mode):
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标目录不存在")
            destination = posixpath.join(destination_root, posixpath.basename(target))
            if _exists(sftp, destination):
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="目标已存在")
            try:
                sftp.rename(target, destination)
            except OSError as exc:
                _raise_file_error(exc, "移动失败")
            return _path_info_from_attr(destination, target_attrs)

    def copy_path(self, relative_path: str, destination_dir: str) -> dict:
        with self._sftp() as sftp:
            target = _absolute_path(relative_path)
            _ensure_not_root(target)
            destination_root = _absolute_path(destination_dir)
            target_attrs = _stat(sftp, target, missing_detail="路径不存在")
            root_attrs = _stat(sftp, destination_root, missing_detail="目标目录不存在")
            if not stat.S_ISDIR(root_attrs.st_mode):
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标目录不存在")
            destination = posixpath.join(destination_root, posixpath.basename(target))
            if _exists(sftp, destination):
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="目标已存在")
            try:
                self._copy_path(sftp, target, destination, target_attrs)
            except OSError as exc:
                _raise_file_error(exc, "复制失败")
            return self._path_info(sftp, destination, "路径不存在")

    def search_paths(self, query: str, relative_path: str = "", limit: int = 100) -> dict:
        if not query.strip():
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="请输入搜索关键词")
        with self._sftp() as sftp:
            root = _absolute_path(relative_path)
            attrs = _stat(sftp, root, missing_detail="搜索目录不存在")
            if not stat.S_ISDIR(attrs.st_mode):
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="搜索目录不存在")
            needle = query.strip().lower()
            matches = []
            for path, item in _walk(sftp, root, max_entries=5000):
                if needle in posixpath.basename(path).lower():
                    matches.append(_path_info_from_attr(path, item))
                    if len(matches) >= max(1, min(limit, 500)):
                        break
            return {"query": query, "path": _relative_path(root), "matches": matches}

    def create_archive(self, relative_path: str) -> dict:
        with self._sftp() as sftp:
            target = _absolute_path(relative_path)
            _ensure_not_root(target)
            attrs = _stat(sftp, target, missing_detail="路径不存在")
            archive = posixpath.join(posixpath.dirname(target), f"{posixpath.basename(target)}.zip")
            if _exists(sftp, archive):
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="压缩包已存在")
            payload = io.BytesIO()
            with zipfile.ZipFile(payload, "w", compression=zipfile.ZIP_DEFLATED) as zip_file:
                self._zip_add_path(sftp, zip_file, target, attrs, posixpath.dirname(target))
            payload.seek(0)
            try:
                sftp.putfo(payload, archive)
            except OSError as exc:
                _raise_file_error(exc, "压缩失败")
            return self._path_info(sftp, archive, "压缩包不存在")

    def extract_archive(self, relative_path: str) -> dict:
        with self._sftp() as sftp:
            target = _absolute_path(relative_path)
            attrs = _stat(sftp, target, missing_detail="压缩包不存在")
            if not stat.S_ISREG(attrs.st_mode):
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="压缩包不存在")
            if not target.lower().endswith(".zip"):
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="仅支持 ZIP 压缩包")
            destination = target[:-4]
            if _exists(sftp, destination):
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="解压目录已存在")
            try:
                with sftp.open(target, "rb") as remote_file:
                    payload = io.BytesIO(remote_file.read())
            except OSError as exc:
                _raise_file_error(exc, "压缩包不可读取")
            _mkdir_p(sftp, destination)
            with zipfile.ZipFile(payload) as zip_file:
                for member in zip_file.infolist():
                    member_name = member.filename.replace("\\", "/")
                    if member_name.startswith("/") or ".." in member_name.split("/"):
                        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="压缩包包含非法路径")
                    member_path = posixpath.normpath(posixpath.join(destination, member_name))
                    if not member_path.startswith(destination.rstrip("/") + "/") and member_path != destination:
                        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="压缩包包含非法路径")
                    if member.is_dir():
                        _mkdir_p(sftp, member_path)
                    else:
                        _mkdir_p(sftp, posixpath.dirname(member_path))
                        with sftp.open(member_path, "wb") as remote_file:
                            remote_file.write(zip_file.read(member))
            return self._path_info(sftp, destination, "解压目录不存在")

    def _open_sftp_connection(self) -> tuple[paramiko.SSHClient, paramiko.SFTPClient]:
        ensure_trusted_host_key(self.credential)
        client: paramiko.SSHClient | None = None
        try:
            client = open_pinned_ssh_client(
                hostname=self.server.host,
                port=int(self.server.port or 22),
                username=self.credential.username or self.server.ssh_user or "root",
                private_key=self.private_key,
                expected_fingerprint=self.credential.host_key_fingerprint or "",
                timeout=12,
                key_loader=_load_private_key,
            )
            sftp = client.open_sftp()
        except HTTPException:
            if client is not None:
                client.close()
            raise
        except (paramiko.AuthenticationException, paramiko.SSHException, OSError) as exc:
            if client is not None:
                client.close()
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"远程文件连接失败：{exc}") from exc
        return client, sftp

    @contextmanager
    def _sftp(self) -> Iterator[paramiko.SFTPClient]:
        client, sftp = self._open_sftp_connection()
        try:
            yield sftp
        finally:
            try:
                sftp.close()
            except OSError:
                pass
            client.close()

    def _path_info(self, sftp: paramiko.SFTPClient, path: str, missing_detail: str) -> dict:
        return _path_info_from_attr(path, _stat(sftp, path, missing_detail=missing_detail))

    def _delete_path(self, sftp: paramiko.SFTPClient, path: str) -> None:
        attrs = _stat(sftp, path, missing_detail="路径不存在")
        if stat.S_ISDIR(attrs.st_mode):
            for item in sftp.listdir_attr(path):
                self._delete_path(sftp, posixpath.join(path, item.filename) if path != "/" else f"/{item.filename}")
            sftp.rmdir(path)
        else:
            sftp.remove(path)

    def _copy_path(self, sftp: paramiko.SFTPClient, source: str, destination: str, attrs: paramiko.SFTPAttributes) -> None:
        if stat.S_ISDIR(attrs.st_mode):
            sftp.mkdir(destination, attrs.st_mode & 0o777)
            for item in sftp.listdir_attr(source):
                child_source = posixpath.join(source, item.filename) if source != "/" else f"/{item.filename}"
                child_destination = posixpath.join(destination, item.filename)
                self._copy_path(sftp, child_source, child_destination, item)
            return
        with sftp.open(source, "rb") as source_file:
            with sftp.open(destination, "wb") as destination_file:
                while True:
                    chunk = source_file.read(1024 * 1024)
                    if not chunk:
                        break
                    destination_file.write(chunk)
        sftp.chmod(destination, attrs.st_mode & 0o777)

    def _zip_add_path(
        self,
        sftp: paramiko.SFTPClient,
        zip_file: zipfile.ZipFile,
        path: str,
        attrs: paramiko.SFTPAttributes,
        base_parent: str,
    ) -> None:
        entry_name = posixpath.relpath(path, base_parent).lstrip("./")
        if stat.S_ISDIR(attrs.st_mode):
            if entry_name:
                zip_file.writestr(entry_name.rstrip("/") + "/", b"")
            for item in sftp.listdir_attr(path):
                child = posixpath.join(path, item.filename) if path != "/" else f"/{item.filename}"
                self._zip_add_path(sftp, zip_file, child, item, base_parent)
            return
        with sftp.open(path, "rb") as remote_file:
            zip_file.writestr(entry_name or posixpath.basename(path), remote_file.read())


def _load_private_key(private_key: str) -> paramiko.PKey:
    return load_private_key(
        private_key,
        error_factory=lambda _errors: HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="SSH 私钥无法用于远程文件连接",
        ),
    )


def _absolute_path(path: str) -> str:
    text = str(path or "").strip().replace("\\", "/")
    if not text or text == "/":
        return "/"
    return posixpath.normpath(text if text.startswith("/") else f"/{text}")


def _relative_path(path: str) -> str:
    normalized = _absolute_path(path)
    return "" if normalized == "/" else normalized.lstrip("/")


def _ensure_not_root(path: str) -> None:
    if _absolute_path(path) == "/":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不能对服务器文件根目录执行该操作")


def _path_info_from_attr(path: str, attrs: paramiko.SFTPAttributes) -> dict:
    mode = int(attrs.st_mode or 0)
    return {
        "name": posixpath.basename(path) or "/",
        "path": _relative_path(path),
        "type": "directory" if stat.S_ISDIR(mode) else "file",
        "size": int(attrs.st_size or 0),
        "updated_at": attrs.st_mtime,
        "mode": mode & 0o777,
        "mode_text": stat.filemode(mode),
    }


def _stat(sftp: paramiko.SFTPClient, path: str, *, missing_detail: str) -> paramiko.SFTPAttributes:
    try:
        return sftp.stat(path)
    except OSError as exc:
        _raise_file_error(exc, missing_detail)


def _exists(sftp: paramiko.SFTPClient, path: str) -> bool:
    try:
        sftp.stat(path)
        return True
    except OSError as exc:
        if _is_missing(exc):
            return False
        _raise_file_error(exc, "路径不可访问")


def _mkdir_p(sftp: paramiko.SFTPClient, path: str) -> None:
    target = _absolute_path(path)
    if target == "/" or _exists(sftp, target):
        return
    parents = []
    current = target
    while current and current != "/" and not _exists(sftp, current):
        parents.append(current)
        current = posixpath.dirname(current)
    for item in reversed(parents):
        try:
            sftp.mkdir(item)
        except OSError as exc:
            if not _exists(sftp, item):
                _raise_file_error(exc, "目录创建失败")


def _walk(sftp: paramiko.SFTPClient, root: str, *, max_entries: int) -> Iterator[tuple[str, paramiko.SFTPAttributes]]:
    stack = [root]
    seen = 0
    while stack and seen < max_entries:
        current = stack.pop()
        try:
            children = sftp.listdir_attr(current)
        except OSError:
            continue
        for item in children:
            path = posixpath.join(current, item.filename) if current != "/" else f"/{item.filename}"
            seen += 1
            yield path, item
            mode = int(item.st_mode or 0)
            if stat.S_ISDIR(mode) and not stat.S_ISLNK(mode):
                stack.append(path)
            if seen >= max_entries:
                break


def _raise_file_error(exc: OSError, detail: str, *, not_found: bool = False) -> None:
    if not_found or _is_missing(exc):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail) from exc
    if getattr(exc, "errno", None) in {errno.EACCES, errno.EPERM}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail) from exc
    raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"{detail}：{exc}") from exc


def _is_missing(exc: OSError) -> bool:
    return getattr(exc, "errno", None) == errno.ENOENT or "No such file" in str(exc)
