from __future__ import annotations

import os
import shutil
import stat
import tempfile
import zipfile
from pathlib import Path
from typing import BinaryIO, Iterator

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models import FileFavorite

_VIRTUAL_DIR_NAMES = frozenset({"proc", "sys", "dev", "run"})
_MAX_SCAN_ENTRIES = 100_000
_MAX_EXTRACT_ENTRIES = 50_000
_MAX_EXTRACT_BYTES = 2 * 1024 * 1024 * 1024


def _server_root() -> Path:
    raw_root = settings.host_root_dir.strip() or os.path.abspath(os.sep)
    root = Path(raw_root).resolve()
    if not root.exists() or not root.is_dir():
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="服务器文件根目录不可用")
    return root


def resolve_workspace_path(relative_path: str = "") -> Path:
    root = _server_root()
    target = (root / relative_path.strip("/\\")).resolve()
    if target != root and root not in target.parents:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="路径超出服务器文件根目录")
    return target


def _ensure_not_workspace_root(target: Path) -> None:
    if target == _server_root():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不能对服务器文件根目录执行该操作")


def _relative_path(target: Path) -> str:
    relative = target.relative_to(_server_root())
    return "" if str(relative) == "." else str(relative).replace("\\", "/")


def list_directory(relative_path: str = "") -> dict:
    target = resolve_workspace_path(relative_path)
    if not target.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目录不存在")
    if not target.is_dir():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="目标不是目录")
    entries = []
    for item in sorted(target.iterdir(), key=lambda path: (not path.is_dir(), path.name.lower())):
        try:
            item_stat = item.stat()
        except OSError:
            continue
        entries.append(
            {
                "name": item.name,
                "path": _relative_path(item),
                "type": "directory" if item.is_dir() else "file",
                "size": item_stat.st_size,
                "updated_at": item_stat.st_mtime,
            }
        )
    return {"root": "/", "path": _relative_path(target), "entries": entries}


def path_info(target: Path) -> dict:
    stat = target.stat()
    return {
        "name": target.name,
        "path": _relative_path(target),
        "type": "directory" if target.is_dir() else "file",
        "size": stat.st_size,
        "updated_at": stat.st_mtime,
        "mode": stat.st_mode & 0o777,
        "mode_text": stat.filemode if hasattr(stat, "filemode") else _mode_text(stat.st_mode),
    }


def get_path_permissions(relative_path: str) -> dict:
    target = resolve_workspace_path(relative_path)
    if not target.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="路径不存在")
    info = path_info(target)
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


def chmod_path(relative_path: str, mode: str) -> dict:
    target = resolve_workspace_path(relative_path)
    _ensure_not_workspace_root(target)
    if not target.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="路径不存在")
    cleaned = mode.strip()
    if len(cleaned) not in {3, 4} or any(char not in "01234567" for char in cleaned):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="权限格式无效")
    target.chmod(int(cleaned, 8))
    return get_path_permissions(relative_path)


async def list_favorites(session: AsyncSession) -> list[dict]:
    rows = (await session.execute(select(FileFavorite).order_by(FileFavorite.name))).scalars().all()
    return [{"id": row.id, "name": row.name, "path": row.path, "created_at": row.created_at} for row in rows]


async def add_favorite(session: AsyncSession, relative_path: str, name: str = "") -> dict:
    target = resolve_workspace_path(relative_path)
    if not target.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="路径不存在")
    path = _relative_path(target)
    existing = await session.scalar(select(FileFavorite).where(FileFavorite.path == path))
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="收藏已存在")
    favorite = FileFavorite(path=path, name=name.strip() or target.name or "服务器根目录")
    session.add(favorite)
    await session.flush()
    await session.refresh(favorite)
    return {"id": favorite.id, "name": favorite.name, "path": favorite.path, "created_at": favorite.created_at}


async def delete_favorite(session: AsyncSession, favorite_id: int) -> dict:
    favorite = await session.get(FileFavorite, favorite_id)
    if favorite is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="收藏不存在")
    await session.delete(favorite)
    return {"id": favorite_id, "deleted": True}


def _iter_walk_paths(root: Path, *, files_only: bool = False, max_entries: int = _MAX_SCAN_ENTRIES) -> Iterator[Path]:
    seen = 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        if os.name != "nt":
            dirnames[:] = [
                name
                for name in dirnames
                if not (name in _VIRTUAL_DIR_NAMES and (current == Path("/") or os.path.ismount(current / name)))
            ]
        if not files_only:
            for name in dirnames:
                if seen >= max_entries:
                    return
                seen += 1
                yield current / name
        for name in filenames:
            if seen >= max_entries:
                return
            seen += 1
            yield current / name


def large_files(relative_path: str = "", limit: int = 50, min_size: int = 10 * 1024 * 1024) -> dict:
    root = resolve_workspace_path(relative_path)
    if not root.exists() or not root.is_dir():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目录不存在")
    rows = []
    for item in _iter_walk_paths(root, files_only=True):
        try:
            if not item.is_file():
                continue
            size = item.stat().st_size
            if size >= min_size:
                rows.append(path_info(item))
        except OSError:
            continue
    rows.sort(key=lambda item: item["size"], reverse=True)
    return {"path": _relative_path(root), "matches": rows[: max(1, min(limit, 500))]}


def read_text_file(relative_path: str) -> dict:
    target = resolve_workspace_path(relative_path)
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="文件不存在")
    if target.stat().st_size > 512 * 1024:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="文件超过 512 KB，不能直接编辑")
    try:
        content = target.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="文件不是 UTF-8 文本") from exc
    return {"path": _relative_path(target), "content": content}


def write_text_file(relative_path: str, content: str) -> dict:
    target = resolve_workspace_path(relative_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    existing_mode: int | None = None
    if target.exists():
        try:
            existing_mode = target.stat().st_mode & 0o777
        except OSError:
            existing_mode = None
    fd, raw_tmp = tempfile.mkstemp(prefix=".stackpilot-write-", dir=target.parent)
    tmp_path = Path(raw_tmp)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        if existing_mode is not None and os.name != "nt":
            os.chmod(tmp_path, existing_mode)
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return {"path": _relative_path(target), "size": target.stat().st_size}


def create_directory(relative_path: str) -> dict:
    target = resolve_workspace_path(relative_path)
    if target.exists():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="目录已存在")
    target.mkdir(parents=True)
    return path_info(target)


def upload_file(relative_path: str, filename: str, file_obj: BinaryIO) -> dict:
    directory = resolve_workspace_path(relative_path)
    directory.mkdir(parents=True, exist_ok=True)
    if "/" in filename or "\\" in filename or not filename:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="文件名无效")
    target = resolve_workspace_path(str(Path(relative_path) / filename))
    if target.exists():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="文件已存在")
    with target.open("wb") as output:
        shutil.copyfileobj(file_obj, output)
    return path_info(target)


def delete_path(relative_path: str) -> dict:
    target = resolve_workspace_path(relative_path)
    _ensure_not_workspace_root(target)
    if not target.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="路径不存在")
    payload = path_info(target)
    if target.is_dir():
        shutil.rmtree(target)
    else:
        target.unlink()
    return {"deleted": True, "target": payload}


def rename_path(relative_path: str, new_name: str) -> dict:
    if "/" in new_name or "\\" in new_name or not new_name.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="名称无效")
    target = resolve_workspace_path(relative_path)
    _ensure_not_workspace_root(target)
    if not target.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="路径不存在")
    destination = resolve_workspace_path(str(Path(relative_path).parent / new_name.strip()))
    if destination.exists():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="目标已存在")
    target.rename(destination)
    return path_info(destination)


def move_path(relative_path: str, destination_dir: str) -> dict:
    target = resolve_workspace_path(relative_path)
    _ensure_not_workspace_root(target)
    destination_root = resolve_workspace_path(destination_dir)
    if not target.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="路径不存在")
    if not destination_root.exists() or not destination_root.is_dir():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标目录不存在")
    destination = resolve_workspace_path(str(Path(destination_dir) / target.name))
    if destination.exists():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="目标已存在")
    shutil.move(str(target), str(destination))
    return path_info(destination)


def copy_path(relative_path: str, destination_dir: str) -> dict:
    target = resolve_workspace_path(relative_path)
    _ensure_not_workspace_root(target)
    destination_root = resolve_workspace_path(destination_dir)
    if not target.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="路径不存在")
    if not destination_root.exists() or not destination_root.is_dir():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标目录不存在")
    destination = resolve_workspace_path(str(Path(destination_dir) / target.name))
    if destination.exists():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="目标已存在")
    if target.is_dir():
        shutil.copytree(target, destination)
    else:
        shutil.copy2(target, destination)
    return path_info(destination)


def search_paths(query: str, relative_path: str = "", limit: int = 100) -> dict:
    if not query.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="请输入搜索关键词")
    root = resolve_workspace_path(relative_path)
    if not root.exists() or not root.is_dir():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="搜索目录不存在")
    matches = []
    needle = query.strip().lower()
    capped = max(1, min(limit, 500))
    for item in _iter_walk_paths(root):
        if len(matches) >= capped:
            break
        if needle in item.name.lower():
            try:
                matches.append(path_info(item))
            except OSError:
                continue
    return {"query": query, "path": _relative_path(root), "matches": matches}


def create_archive(relative_path: str) -> dict:
    target = resolve_workspace_path(relative_path)
    _ensure_not_workspace_root(target)
    if not target.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="路径不存在")
    archive = resolve_workspace_path(str(Path(relative_path).with_name(f"{target.name}.zip")))
    if archive.exists():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="压缩包已存在")
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zip_file:
        if target.is_dir():
            for item in target.rglob("*"):
                zip_file.write(item, item.relative_to(target.parent))
        else:
            zip_file.write(target, target.name)
    return path_info(archive)


def extract_archive(relative_path: str) -> dict:
    target = resolve_workspace_path(relative_path)
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="压缩包不存在")
    if target.suffix.lower() != ".zip":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="仅支持 ZIP 压缩包")
    destination = resolve_workspace_path(str(Path(relative_path).with_suffix("")))
    if destination.exists():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="解压目录已存在")
    resolved_destination = destination.resolve()
    with zipfile.ZipFile(target) as zip_file:
        infos = zip_file.infolist()
        if len(infos) > _MAX_EXTRACT_ENTRIES:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="压缩包包含过多文件，无法直接解压")
        total_size = 0
        for member in infos:
            total_size += max(0, int(member.file_size or 0))
            if total_size > _MAX_EXTRACT_BYTES:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="压缩包解压体积过大，无法直接解压")
            member_path = (resolved_destination / member.filename).resolve()
            if resolved_destination != member_path and resolved_destination not in member_path.parents:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="压缩包包含非法路径")
        destination.mkdir(parents=True)
        zip_file.extractall(destination)
    return path_info(destination)


def _mode_text(mode: int) -> str:
    return stat.filemode(mode)
