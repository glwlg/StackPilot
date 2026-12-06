from dataclasses import dataclass
from urllib.parse import quote

from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse, Response, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.database import get_session
from app.core.deps import get_current_user
from app.models import Server
from app.services.credential_service import get_server_credential, read_server_private_key
from app.services.runner_service import is_local_server
from app.services.remote_file_service import RemoteFileService
from app.services.target_service import resolve_target_scope
from app.services.file_service import (
    add_favorite,
    chmod_path,
    copy_path,
    create_archive,
    create_directory,
    delete_favorite,
    delete_path,
    extract_archive,
    get_path_permissions,
    large_files,
    list_directory,
    list_favorites,
    move_path,
    read_text_file,
    rename_path,
    resolve_workspace_path,
    search_paths,
    upload_file,
    write_text_file,
)

router = APIRouter(prefix="/files", tags=["files"], dependencies=[Depends(get_current_user)])
FILES_TARGET_UNAVAILABLE = "当前目标不支持文件管理，请切换具备文件能力的服务器或重新探测能力。"


@dataclass(frozen=True)
class FileTarget:
    server: Server
    remote: RemoteFileService | None = None

    @property
    def is_local(self) -> bool:
        return self.remote is None


class WriteFileRequest(BaseModel):
    path: str = Field(..., max_length=500)
    content: str = Field(..., max_length=524288)


class PathRequest(BaseModel):
    path: str = Field(..., max_length=500)


class RenameRequest(BaseModel):
    path: str = Field(..., max_length=500)
    new_name: str = Field(..., min_length=1, max_length=160)


class TransferRequest(BaseModel):
    path: str = Field(..., max_length=500)
    destination: str = Field(default="", max_length=500)


class ChmodRequest(BaseModel):
    path: str = Field(..., max_length=500)
    mode: str = Field(..., min_length=3, max_length=4)


class FavoriteRequest(BaseModel):
    path: str = Field(..., max_length=500)
    name: str = Field(default="", max_length=160)


@router.get("")
async def files(
    path: str = "",
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    target = await _resolve_file_target(session, target_scope)
    if target.is_local:
        return await run_in_threadpool(list_directory, path)
    return await run_in_threadpool(target.remote.list_directory, path)


@router.get("/read")
async def read_file(path: str, target_scope: str = Query(..., min_length=1, max_length=2000), session: AsyncSession = Depends(get_session)):
    target = await _resolve_file_target(session, target_scope)
    if target.is_local:
        return await run_in_threadpool(read_text_file, path)
    return await run_in_threadpool(target.remote.read_text_file, path)


@router.get("/permissions")
async def permissions(
    path: str,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    target = await _resolve_file_target(session, target_scope)
    if target.is_local:
        return await run_in_threadpool(get_path_permissions, path)
    return await run_in_threadpool(target.remote.get_path_permissions, path)


@router.post("/permissions")
async def chmod(
    payload: ChmodRequest,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    target = await _resolve_file_target(session, target_scope)
    if target.is_local:
        return await run_in_threadpool(chmod_path, payload.path, payload.mode)
    return await run_in_threadpool(target.remote.chmod_path, payload.path, payload.mode)


@router.get("/favorites")
async def favorites(session: AsyncSession = Depends(get_session)):
    return await list_favorites(session)


@router.post("/favorites")
async def create_favorite(payload: FavoriteRequest, session: AsyncSession = Depends(get_session)):
    return await add_favorite(session, payload.path, payload.name)


@router.delete("/favorites/{favorite_id}")
async def remove_favorite(favorite_id: int, session: AsyncSession = Depends(get_session)):
    return await delete_favorite(session, favorite_id)


@router.get("/large")
async def large(
    path: str = "",
    min_size: int = 10485760,
    limit: int = 50,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    target = await _resolve_file_target(session, target_scope)
    if target.is_local:
        return await run_in_threadpool(large_files, path, limit, min_size)
    return await run_in_threadpool(target.remote.large_files, path, limit, min_size)


def _local_download_path(path: str):
    target = resolve_workspace_path(path)
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="文件不存在")
    return target


@router.get("/download")
async def download_file(
    path: str,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    file_target = await _resolve_file_target(session, target_scope)
    if file_target.is_local:
        target = await run_in_threadpool(_local_download_path, path)
        return FileResponse(target, filename=target.name)
    if hasattr(file_target.remote, "open_download_stream"):
        filename, size, stream = await run_in_threadpool(file_target.remote.open_download_stream, path)
        headers = {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"}
        if size is not None:
            headers["Content-Length"] = str(size)
        return StreamingResponse(stream, media_type="application/octet-stream", headers=headers)
    filename, content = await run_in_threadpool(file_target.remote.download_file, path)
    return Response(
        content,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


@router.put("/write")
async def write_file(payload: WriteFileRequest, target_scope: str = Query(..., min_length=1, max_length=2000), session: AsyncSession = Depends(get_session)):
    target = await _resolve_file_target(session, target_scope)
    if target.is_local:
        return await run_in_threadpool(write_text_file, payload.path, payload.content)
    return await run_in_threadpool(target.remote.write_text_file, payload.path, payload.content)


@router.post("/directories")
async def create_dir(
    payload: PathRequest,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    target = await _resolve_file_target(session, target_scope)
    if target.is_local:
        return await run_in_threadpool(create_directory, payload.path)
    return await run_in_threadpool(target.remote.create_directory, payload.path)


@router.post("/upload")
async def upload(path: str = "", file: UploadFile | None = None, target_scope: str = Query(..., min_length=1, max_length=2000), session: AsyncSession = Depends(get_session)):
    target = await _resolve_file_target(session, target_scope)
    if file is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="请选择文件")
    if target.is_local:
        return await run_in_threadpool(upload_file, path, file.filename or "", file.file)
    return await run_in_threadpool(target.remote.upload_file, path, file.filename or "", file.file)


async def _resolve_file_target(session: AsyncSession, target_scope: str) -> FileTarget:
    resolution = await resolve_target_scope(session, target_scope, allow_multi=False)
    target = resolution.servers[0]
    if is_local_server(target):
        return FileTarget(server=target)
    credential = await get_server_credential(session, target.id)
    assert credential is not None
    private_key = await read_server_private_key(session, target.id)
    return FileTarget(server=target, remote=RemoteFileService(target, credential, private_key))


@router.delete("")
async def delete_file(
    payload: PathRequest,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    target = await _resolve_file_target(session, target_scope)
    if target.is_local:
        return await run_in_threadpool(delete_path, payload.path)
    return await run_in_threadpool(target.remote.delete_path, payload.path)


@router.post("/rename")
async def rename_file(
    payload: RenameRequest,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    target = await _resolve_file_target(session, target_scope)
    if target.is_local:
        return await run_in_threadpool(rename_path, payload.path, payload.new_name)
    return await run_in_threadpool(target.remote.rename_path, payload.path, payload.new_name)


@router.post("/move")
async def move_file(
    payload: TransferRequest,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    target = await _resolve_file_target(session, target_scope)
    if target.is_local:
        return await run_in_threadpool(move_path, payload.path, payload.destination)
    return await run_in_threadpool(target.remote.move_path, payload.path, payload.destination)


@router.post("/copy")
async def copy_file(
    payload: TransferRequest,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    target = await _resolve_file_target(session, target_scope)
    if target.is_local:
        return await run_in_threadpool(copy_path, payload.path, payload.destination)
    return await run_in_threadpool(target.remote.copy_path, payload.path, payload.destination)


@router.get("/search")
async def search_files(
    q: str,
    path: str = "",
    limit: int = 100,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    target = await _resolve_file_target(session, target_scope)
    if target.is_local:
        return await run_in_threadpool(search_paths, q, path, limit)
    return await run_in_threadpool(target.remote.search_paths, q, path, limit)


@router.post("/archive")
async def archive_file(
    payload: PathRequest,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    target = await _resolve_file_target(session, target_scope)
    if target.is_local:
        return await run_in_threadpool(create_archive, payload.path)
    return await run_in_threadpool(target.remote.create_archive, payload.path)


@router.post("/extract")
async def extract_file(
    payload: PathRequest,
    target_scope: str = Query(..., min_length=1, max_length=2000),
    session: AsyncSession = Depends(get_session),
):
    target = await _resolve_file_target(session, target_scope)
    if target.is_local:
        return await run_in_threadpool(extract_archive, payload.path)
    return await run_in_threadpool(target.remote.extract_archive, payload.path)
