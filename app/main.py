import os
import asyncio
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api import auth, backups, batches, bootstrap, derp, docker, files, marketplace, monitoring, openclash, overview, plugins, system, tasks, targets, vps, zoraxy
from app.api import settings as settings_api
from app.core.config import settings
from app.core.database import SessionLocal, init_db
from app.mcp.http import mcp_http_runtime, register_mcp_routes
from app.services import docker_service
from app.services.plugin_service import ensure_builtin_plugins
from app.services.backup_service import run_backup_scheduler
from app.services.derp_service import run_derp_scheduler
from app.services.server_asset_service import ensure_control_plane_server

API_PREFIX = "/api"
API_CACHE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "Pragma": "no-cache",
    "Expires": "0",
}
SENSITIVE_VALIDATION_KEY_PARTS = ("password", "secret", "token", "credential", "private_key", "api_key", "environment", "variable_updates", "manifest", "compose_content")


@asynccontextmanager
async def lifespan(application: FastAPI):
    await init_db()
    async with SessionLocal() as session:
        await ensure_control_plane_server(session)
        await ensure_builtin_plugins(session)
        await session.commit()
    application.state.backup_scheduler_stop = asyncio.Event()
    application.state.backup_scheduler_task = asyncio.create_task(
        run_backup_scheduler(application.state.backup_scheduler_stop)
    )
    application.state.derp_scheduler_stop = asyncio.Event()
    application.state.derp_scheduler_task = asyncio.create_task(
        run_derp_scheduler(application.state.derp_scheduler_stop)
    )
    try:
        async with mcp_http_runtime.lifespan():
            yield
    finally:
        for stop_name, task_name in (
            ("backup_scheduler_stop", "backup_scheduler_task"),
            ("derp_scheduler_stop", "derp_scheduler_task"),
        ):
            stop_event = getattr(application.state, stop_name, None)
            task = getattr(application.state, task_name, None)
            if stop_event is not None:
                stop_event.set()
            if task is not None:
                with suppress(asyncio.CancelledError):
                    await task
        close_docker = getattr(docker_service, "close_local_docker_client", None)
        if callable(close_docker):
            close_docker()


app = FastAPI(title=settings.app_name, version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def set_api_cache_headers(response: Response) -> None:
    for header, value in API_CACHE_HEADERS.items():
        response.headers[header] = value


def _is_sensitive_validation_key(value: object) -> bool:
    lowered = str(value).lower()
    normalized = "".join(char for char in lowered if char.isalnum())
    return any(part in lowered or part.replace("_", "") in normalized for part in SENSITIVE_VALIDATION_KEY_PARTS)


def _redact_validation_input(value: object) -> object:
    if isinstance(value, dict):
        return {
            key: "<redacted>" if _is_sensitive_validation_key(key) else _redact_validation_input(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact_validation_input(item) for item in value]
    return value


def sanitize_validation_errors(errors: list[dict[str, object]]) -> list[dict[str, object]]:
    sanitized: list[dict[str, object]] = []
    for error in errors:
        item = dict(error)
        loc = item.get("loc")
        loc_parts = loc if isinstance(loc, (list, tuple)) else []
        if "input" in item:
            if any(_is_sensitive_validation_key(part) for part in loc_parts):
                item["input"] = "<redacted>"
            else:
                item["input"] = _redact_validation_input(item["input"])
        sanitized.append(item)
    return sanitized


@app.exception_handler(RequestValidationError)
async def request_validation_exception_handler(request: Request, exc: RequestValidationError):
    _ = request
    return JSONResponse(
        status_code=getattr(status, "HTTP_422_UNPROCESSABLE_CONTENT", 422),
        content=jsonable_encoder({"detail": sanitize_validation_errors(exc.errors())}),
    )


@app.middleware("http")
async def prevent_api_response_caching(request: Request, call_next):
    response = await call_next(request)
    if request.url.path == API_PREFIX or request.url.path.startswith(f"{API_PREFIX}/"):
        set_api_cache_headers(response)
    return response


app.include_router(bootstrap.router, prefix=API_PREFIX)
app.include_router(auth.router, prefix=API_PREFIX)
app.include_router(overview.router, prefix=API_PREFIX)
app.include_router(vps.router, prefix=API_PREFIX)
app.include_router(targets.router, prefix=API_PREFIX)
app.include_router(batches.router, prefix=API_PREFIX)
app.include_router(tasks.router, prefix=API_PREFIX)
app.include_router(docker.router, prefix=API_PREFIX)
app.include_router(docker.websocket_router, prefix=API_PREFIX)
app.include_router(system.websocket_router, prefix=API_PREFIX)
app.include_router(marketplace.router, prefix=API_PREFIX)
app.include_router(monitoring.router, prefix=API_PREFIX)
app.include_router(files.router, prefix=API_PREFIX)
app.include_router(backups.router, prefix=API_PREFIX)
app.include_router(plugins.router, prefix=API_PREFIX)
app.include_router(settings_api.router, prefix=API_PREFIX)
app.include_router(openclash.router, prefix=API_PREFIX)
app.include_router(derp.router, prefix=API_PREFIX)
app.include_router(zoraxy.router, prefix=API_PREFIX)
register_mcp_routes(app)


@app.get("/api/health")
async def health():
    return {"status": "ok", "app": settings.app_name}


@app.api_route(
    "/api/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    include_in_schema=False,
)
async def api_not_found(path: str):
    _ = path
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="接口不存在")


FRONTEND_DIR = Path(os.getenv("STACKPILOT_FRONTEND_DIR", "app/static/dist"))
if FRONTEND_DIR.exists():
    app.mount("/assets", StaticFiles(directory=FRONTEND_DIR / "assets"), name="assets")


@app.get("/{path:path}", include_in_schema=False)
async def spa_entry(path: str = ""):
    index_file = FRONTEND_DIR / "index.html"
    target = FRONTEND_DIR / path
    if target.is_file() and target.resolve().is_relative_to(FRONTEND_DIR.resolve()):
        return FileResponse(target)
    if index_file.exists():
        return FileResponse(index_file, headers=API_CACHE_HEADERS)
    return {"status": "frontend-not-built"}
