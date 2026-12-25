from functools import lru_cache

from app.asset_library.catalog import AssetCatalog
from app.asset_library.client import AssetLibraryClient
from app.asset_library.importer import AssetImporter
from app.core.config import get_settings
from app.db.session import SessionLocal
from app.editing.service import EditingService
from app.rendering.service import RenderService
from app.services.analysis_engine import AnalysisEngineRunner
from app.services.analysis_ingest import AnalysisIngestService
from app.services.analysis_service import AnalysisService
from app.services.embedding_service import create_embedding_service
from app.services.media_proxy_service import MediaProxyService
from app.services.media_service import MediaService
from app.services.project_service import ProjectService
from app.services.retrieval_service import RetrievalService
from app.services.recording_service import RecordingService
from app.services.tts_service import TTSService
from app.services.timeline_subtitles import TimelineSubtitleService
from app.storage.local import LocalStorageService


@lru_cache
def get_storage_service() -> LocalStorageService:
    settings = get_settings()
    return LocalStorageService(
        root=settings.storage_root,
        max_upload_size_bytes=settings.max_upload_size_bytes,
        allowed_extensions=settings.allowed_video_extension_set,
        audio_extensions=settings.allowed_audio_extension_set,
        image_extensions=settings.allowed_image_extension_set,
    )


@lru_cache
def get_media_proxy_service() -> MediaProxyService:
    return MediaProxyService(storage=get_storage_service(), config=get_settings())


@lru_cache
def get_render_service() -> RenderService:
    settings = get_settings()
    return RenderService(storage=get_storage_service(), config=settings)


@lru_cache
def get_project_service() -> ProjectService:
    return ProjectService(
        storage=get_storage_service(),
        analysis_service=get_analysis_service(),
    )


@lru_cache
def get_media_service() -> MediaService:
    return MediaService(storage=get_storage_service())


@lru_cache
def get_asset_library_client() -> AssetLibraryClient:
    return AssetLibraryClient(get_settings())


@lru_cache
def get_asset_catalog() -> AssetCatalog:
    return AssetCatalog(
        client=get_asset_library_client(),
        settings=get_settings(),
        session_factory=SessionLocal,
    )


@lru_cache
def get_asset_importer() -> AssetImporter:
    return AssetImporter(
        catalog=get_asset_catalog(),
        client=get_asset_library_client(),
        storage=get_storage_service(),
        editing_service=get_editing_service(),
        settings=get_settings(),
        proxy_service=get_media_proxy_service(),
    )


def clear_asset_library_caches() -> None:
    """Drop cached asset library client/catalog/importer after settings change.

    The client and catalog read the runtime config on every call, so this only
    clears the cached object graph; clearing it guarantees the next request
    builds a fresh client with the new base URL / Agent Key immediately.
    """

    get_asset_importer.cache_clear()
    get_asset_catalog.cache_clear()
    get_asset_library_client.cache_clear()


@lru_cache
def get_tts_service() -> TTSService:
    settings = get_settings()
    return TTSService(settings=settings, storage=get_storage_service())


@lru_cache
def get_recording_service() -> RecordingService:
    settings = get_settings()
    return RecordingService(settings=settings, storage=get_storage_service())


@lru_cache
def get_editing_service() -> EditingService:
    settings = get_settings()
    return EditingService(
        storage=get_storage_service(),
        config=settings,
        lock_timeout_seconds=settings.editing_lock_timeout_seconds,
        max_document_bytes=settings.editing_max_document_bytes,
    )


@lru_cache
def get_timeline_subtitle_service() -> TimelineSubtitleService:
    return TimelineSubtitleService(get_storage_service(), get_settings())


@lru_cache
def get_embedding_service():
    settings = get_settings()
    return create_embedding_service(settings, SessionLocal)


@lru_cache
def get_ingest_service() -> AnalysisIngestService:
    settings = get_settings()
    return AnalysisIngestService(
        embedding_service=get_embedding_service(),
        max_frame_chunks=settings.embed_max_frame_chunks_per_run,
    )


@lru_cache
def get_analysis_service() -> AnalysisService:
    settings = get_settings()
    runner = AnalysisEngineRunner(settings=settings, storage=get_storage_service())
    return AnalysisService(
        settings=settings,
        storage=get_storage_service(),
        runner=runner,
        ingest_service=get_ingest_service(),
        session_factory=SessionLocal,
    )


@lru_cache
def get_retrieval_service() -> RetrievalService:
    return RetrievalService(embedding_service=get_embedding_service())


def get_model_settings_store():
    """The process-wide model settings store (never cached: reads are cheap
    and a changed mtime must be picked up immediately)."""

    from app.core.model_gateway_runtime import ensure_model_gateway

    ensure_model_gateway()
    from model_gateway import get_store

    return get_store()


def get_model_gateway():
    """The unified model gateway (shared httpx client inside FastAPI)."""

    from app.core.model_gateway_runtime import ensure_model_gateway

    return ensure_model_gateway()


@lru_cache
def get_agent_store():
    from app.agent.store import AgentStore

    return AgentStore()


@lru_cache
def get_turn_orchestrator():
    from app.agent.orchestrator import TurnOrchestrator

    settings = get_settings()
    return TurnOrchestrator(
        settings=settings,
        editing_service=get_editing_service(),
        analysis_service=get_analysis_service(),
        retrieval_service=get_retrieval_service(),
        asset_importer=get_asset_importer(),
        tts_service=get_tts_service(),
        timeline_subtitle_service=TimelineSubtitleService(get_storage_service(), settings),
        session_factory=SessionLocal,
        store=get_agent_store(),
    )
