import hmac
import logging
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse

from app.api.deps import (
    get_analysis_service,
    get_asset_catalog,
    get_asset_importer,
    get_asset_library_client,
)
from app.api.routes import (
    agent,
    analysis,
    editing,
    editing_effects,
    editing_library,
    editing_recordings,
    editing_renders,
    editing_storyboard,
    editing_subtitles,
    editing_tts,
    editing_versions,
    editing_workspace,
    health,
    model_settings,
    projects,
    settings_asset_library,
    system,
)
from app.agent.errors import AgentError
from app.asset_library.routes import router as asset_library_router
from app.core.config import get_settings
from app.core.data_layout import ensure_data_layout
from app.core.exceptions import (
    AnalysisConflictError,
    AnalysisNotFoundError,
    AssetLibraryError,
    EditingError,
    MediaNotFoundError,
    ProjectNotFoundError,
    StorageError,
    UnsupportedMediaTypeError,
    UploadTooLargeError,
)
from app.db.init_db import init_db
from app.services.analysis_engine import AnalysisEngineError
from app.core.startup_check import run_startup_self_check
from app.services.embedding_service import EmbeddingError
from model_gateway.errors import ModelGatewayError

logger = logging.getLogger(__name__)
settings = get_settings()

logging.basicConfig(
    level=logging.DEBUG if settings.debug else logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Fail fast at startup if the data directory or database is unusable.
    ensure_data_layout(settings)
    if settings.auto_create_tables:
        init_db()
    # Model settings live in storage/model_settings.json. On the very first
    # start the legacy .env / api_keys.json / config.json values are migrated
    # once; afterwards the JSON is the only source of truth.
    from app.core.model_gateway_runtime import ensure_model_gateway

    ensure_model_gateway(settings)
    # The asset library base URL / Agent Key also live in model_settings.json.
    # On the first start (valid JSON, no migration marker) the legacy .env
    # values are copied once; afterwards the JSON is the only source. A corrupt
    # file or a failed migration never blocks startup and never falls back to
    # .env at runtime.
    try:
        from app.asset_library.settings import migrate_legacy_asset_library
        from model_gateway import get_store

        migrate_legacy_asset_library(get_store(), settings)
    except Exception:  # noqa: BLE001 - never block startup on migration
        logger.exception("Legacy asset library settings migration failed")
    # A reload/restart kills in-process agent threads and loses drafts. Close
    # any turn left in running/queued so the workbench does not poll forever.
    try:
        from app.agent.store import AgentStore
        from app.db.session import SessionLocal

        with SessionLocal() as db:
            recovered = AgentStore().recover_interrupted(db)
        if recovered:
            logger.warning("Interrupted agent turns: %s", recovered)
    except Exception:
        logger.exception("Could not recover interrupted agent turns")
    # Mark interrupted runs failed and re-enqueue queued ones.
    get_analysis_service().recover_on_startup()
    run_startup_self_check(settings)
    logger.info("Data dir: %s", settings.data_dir)
    logger.info("Storage root: %s", settings.storage_root)
    yield
    # A closed ThreadPoolExecutor cannot be reused. Clearing the dependency
    # cache keeps repeated app lifespans (mainly the test suite) working.
    from app.api.deps import get_media_proxy_service, get_turn_orchestrator

    if get_turn_orchestrator.cache_info().currsize:
        get_turn_orchestrator().shutdown()
    get_turn_orchestrator.cache_clear()
    if get_media_proxy_service.cache_info().currsize:
        get_media_proxy_service().shutdown()
    get_media_proxy_service.cache_clear()
    get_asset_importer.cache_clear()
    get_asset_catalog.cache_clear()
    get_asset_library_client.cache_clear()
    get_analysis_service().shutdown()


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description="StoryForge AI 智能自动剪辑系统的 Web 工作台后端。",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(ProjectNotFoundError)
async def project_not_found_handler(request: Request, exc: ProjectNotFoundError) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_404_NOT_FOUND,
        content={"detail": str(exc)},
    )


@app.exception_handler(MediaNotFoundError)
async def media_not_found_handler(request: Request, exc: MediaNotFoundError) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_404_NOT_FOUND,
        content={"detail": str(exc)},
    )


@app.exception_handler(UnsupportedMediaTypeError)
async def unsupported_media_handler(
    request: Request, exc: UnsupportedMediaTypeError
) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
        content={"detail": str(exc)},
    )


@app.exception_handler(UploadTooLargeError)
async def upload_too_large_handler(request: Request, exc: UploadTooLargeError) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
        content={"detail": str(exc)},
    )


@app.exception_handler(StorageError)
async def storage_error_handler(request: Request, exc: StorageError) -> JSONResponse:
    logger.exception("Unhandled storage error", exc_info=exc)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "存储服务异常，请稍后重试"},
    )


@app.exception_handler(AnalysisNotFoundError)
async def analysis_not_found_handler(
    request: Request, exc: AnalysisNotFoundError
) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_404_NOT_FOUND,
        content={"detail": str(exc)},
    )


@app.exception_handler(AnalysisConflictError)
async def analysis_conflict_handler(
    request: Request, exc: AnalysisConflictError
) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={"detail": str(exc)},
    )


@app.exception_handler(EmbeddingError)
async def embedding_error_handler(request: Request, exc: EmbeddingError) -> JSONResponse:
    logger.warning("Embedding service error: %s", exc)
    return JSONResponse(
        status_code=status.HTTP_502_BAD_GATEWAY,
        content={"detail": "向量化服务不可用，请稍后重试"},
    )


@app.exception_handler(AnalysisEngineError)
async def analysis_engine_error_handler(
    request: Request, exc: AnalysisEngineError
) -> JSONResponse:
    logger.warning("Analysis engine error: %s", exc)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "分析引擎调用失败"},
    )


@app.exception_handler(EditingError)
async def editing_error_handler(request: Request, exc: EditingError) -> JSONResponse:
    if exc.http_status >= 500:
        logger.error("Editing error: %s", exc)
    else:
        logger.info("Editing request rejected: %s", exc)
    return JSONResponse(status_code=exc.http_status, content={"detail": exc.to_detail()})


@app.exception_handler(AgentError)
async def agent_error_handler(request: Request, exc: AgentError) -> JSONResponse:
    if exc.http_status >= 500:
        logger.warning("Agent error: %s", exc)
    return JSONResponse(
        status_code=exc.http_status,
        content={"detail": exc.to_detail()},
    )


@app.exception_handler(ModelGatewayError)
async def model_gateway_error_handler(
    request: Request, exc: ModelGatewayError
) -> JSONResponse:
    if exc.http_status >= 500:
        logger.warning("Model gateway error: %s", exc.message)
    return JSONResponse(
        status_code=exc.http_status,
        content={"detail": exc.to_detail()},
    )


@app.exception_handler(AssetLibraryError)
async def asset_library_error_handler(
    request: Request, exc: AssetLibraryError
) -> JSONResponse:
    if exc.http_status >= 500:
        logger.warning("Asset library error: %s", exc)
    return JSONResponse(
        status_code=exc.http_status,
        content={"detail": exc.to_detail()},
    )


app.include_router(health.router, prefix=settings.api_prefix)
app.include_router(projects.router, prefix=settings.api_prefix)
app.include_router(asset_library_router, prefix=settings.api_prefix)
app.include_router(editing_library.router, prefix=settings.api_prefix)
app.include_router(editing.router, prefix=settings.api_prefix)
app.include_router(editing_effects.router, prefix=settings.api_prefix)
app.include_router(editing_renders.router, prefix=settings.api_prefix)
app.include_router(editing_storyboard.router, prefix=settings.api_prefix)
app.include_router(editing_subtitles.router, prefix=settings.api_prefix)
app.include_router(editing_tts.router, prefix=settings.api_prefix)
app.include_router(editing_recordings.router, prefix=settings.api_prefix)
app.include_router(editing_versions.router, prefix=settings.api_prefix)
app.include_router(editing_workspace.router, prefix=settings.api_prefix)
app.include_router(agent.router, prefix=settings.api_prefix)
app.include_router(analysis.router, prefix=settings.api_prefix)
app.include_router(model_settings.router, prefix=settings.api_prefix)
app.include_router(settings_asset_library.router, prefix=settings.api_prefix)
app.include_router(system.router, prefix=settings.api_prefix)


INDEX_CACHE_CONTROL = "no-cache, no-store, must-revalidate"
IMMUTABLE_CACHE_CONTROL = "public, max-age=31536000, immutable"
_API_RESERVED_SEGMENTS = {"api", "docs", "redoc", "openapi.json"}
_HASHED_ASSET_NAME = re.compile(r"-[A-Za-z0-9_-]{8,}\.[A-Za-z0-9]+$")


def _static_cache_control(relative: Path) -> str:
    if "assets" in relative.parts or _HASHED_ASSET_NAME.search(relative.name):
        return IMMUTABLE_CACHE_CONTROL
    return "no-cache"


_TOKEN_COOKIE = "storyforge_token"


def _configured_api_token() -> str:
    return os.environ.get("STORYFORGE_API_TOKEN", "").strip()


def _token_matches(candidate: str | None) -> bool:
    configured = _configured_api_token()
    if not configured or not candidate:
        return False
    return hmac.compare_digest(str(candidate), configured)


def _token_bootstrap_response(request: Request):
    if (
        _configured_api_token()
        and request.method == "GET"
        and request.url.path == "/"
        and "token" in request.query_params
    ):
        if not _token_matches(request.query_params.get("token")):
            return JSONResponse({"detail": "Unauthorized"}, status_code=401)
        response = RedirectResponse(url="/", status_code=302)
        response.set_cookie(
            _TOKEN_COOKIE,
            _configured_api_token(),
            httponly=True,
            samesite="strict",
            path="/",
        )
        return response
    return None


@app.middleware("http")
async def api_token_guard(request: Request, call_next):
    """When STORYFORGE_API_TOKEN is set (packaged Electron), protect /api/*.

    The first page load exchanges ?token=<token> for an HttpOnly SameSite=Strict
    cookie; API clients/Electron health checks may send X-StoryForge-Token.
    """
    token = _configured_api_token()
    if not token:
        return await call_next(request)
    path = request.url.path
    if request.method == "GET" and path == "/" and "token" in request.query_params:
        if not _token_matches(request.query_params.get("token")):
            return JSONResponse({"detail": "Unauthorized"}, status_code=401)
        response = RedirectResponse(url="/", status_code=302)
        response.set_cookie(
            _TOKEN_COOKIE,
            token,
            httponly=True,
            samesite="strict",
            path="/",
        )
        return response
    api_prefix = get_settings().api_prefix.rstrip("/") or "/api"
    if path == api_prefix or path.startswith(api_prefix + "/"):
        header_token = request.headers.get("x-storyforge-token")
        cookie_token = request.cookies.get(_TOKEN_COOKIE)
        if _token_matches(header_token) or _token_matches(cookie_token):
            return await call_next(request)
        return JSONResponse({"detail": "Unauthorized"}, status_code=401)
    return await call_next(request)


def _is_reserved_path(path: str) -> bool:
    current = get_settings()
    api_prefix = current.api_prefix.rstrip("/") or "/api"
    if path == api_prefix or path.startswith(api_prefix + "/"):
        return True
    first = path.strip("/").split("/", 1)[0] if path.strip("/") else ""
    return first in _API_RESERVED_SEGMENTS


@app.middleware("http")
async def spa_fallback(request: Request, call_next):
    """Serve frontend/dist (with SPA fallback) for non-API GET/HEAD requests.

    A middleware (instead of a catch-all route) keeps FastAPI's normal routing
    semantics for unknown /api paths (404) and wrong methods (405).
    """
    bootstrap = _token_bootstrap_response(request)
    if bootstrap is not None:
        return bootstrap
    path = request.url.path
    if request.method not in ("GET", "HEAD") or _is_reserved_path(path):
        return await call_next(request)

    current = get_settings()
    dist = Path(current.frontend_dist_dir).resolve()
    relative_path = path.lstrip("/")
    segments = [segment for segment in relative_path.split("/") if segment]
    if not dist.is_dir():
        if not segments:
            return JSONResponse(
                {
                    "name": current.app_name,
                    "version": current.app_version,
                    "docs": "/docs",
                }
            )
        return await call_next(request)

    if segments:
        candidate = (dist / relative_path).resolve()
        try:
            relative = candidate.relative_to(dist)
        except ValueError:
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        if candidate.is_file():
            return FileResponse(
                candidate,
                headers={"Cache-Control": _static_cache_control(relative)},
            )

    index = dist / "index.html"
    if index.is_file():
        return FileResponse(
            index,
            media_type="text/html; charset=utf-8",
            headers={
                "Cache-Control": INDEX_CACHE_CONTROL,
                "Pragma": "no-cache",
                "Expires": "0",
            },
        )
    return await call_next(request)