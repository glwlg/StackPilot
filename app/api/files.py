from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.core.deps import get_current_user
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
async def files(path: str = ""):
    return list_directory(path)


@router.get("/read")
async def read_file(path: str):
    return read_text_file(path)


@router.get("/permissions")
async def permissions(path: str):
    return get_path_permissions(path)


@router.post("/permissions")
async def chmod(payload: ChmodRequest):
    return chmod_path(payload.path, payload.mode)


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
async def large(path: str = "", min_size: int = 10485760, limit: int = 50):
    return large_files(path, limit, min_size)


@router.get("/download")
async def download_file(path: str):
    target = resolve_workspace_path(path)
    if not target.exists() or not target.is_file():
        from fastapi import HTTPException, status

        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="文件不存在")
    return FileResponse(target, filename=target.name)


@router.put("/write")
async def write_file(payload: WriteFileRequest):
    return write_text_file(payload.path, payload.content)


@router.post("/directories")
async def create_dir(payload: PathRequest):
    return create_directory(payload.path)


@router.post("/upload")
async def upload(path: str = "", file: UploadFile | None = None):
    if file is None:
        from fastapi import HTTPException, status

        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="请选择文件")
    return upload_file(path, file.filename or "", file.file)


@router.delete("")
async def delete_file(payload: PathRequest):
    return delete_path(payload.path)


@router.post("/rename")
async def rename_file(payload: RenameRequest):
    return rename_path(payload.path, payload.new_name)


@router.post("/move")
async def move_file(payload: TransferRequest):
    return move_path(payload.path, payload.destination)


@router.post("/copy")
async def copy_file(payload: TransferRequest):
    return copy_path(payload.path, payload.destination)


@router.get("/search")
async def search_files(q: str, path: str = "", limit: int = 100):
    return search_paths(q, path, limit)


@router.post("/archive")
async def archive_file(payload: PathRequest):
    return create_archive(payload.path)


@router.post("/extract")
async def extract_file(payload: PathRequest):
    return extract_archive(payload.path)
