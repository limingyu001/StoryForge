from functools import lru_cache

from app.agents.director.llm import build_director_llm
from app.agents.editor.brief.budget import BriefBudget
from app.agents.editor.orchestration.budget import RunBudget
from app.agents.editor.orchestration.llm import build_editing_agent_llm
from app.agents.editor.service import EditingAgentService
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
from app.services.director_conversation_service import (
    DirectorConversationService,
)
from app.services.director_service import DirectorService
from app.services.embedding_service import create_embedding_service
from app.services.media_service import MediaService
from app.services.project_service import ProjectService
from app.services.retrieval_service import RetrievalService
from app.services.tts_service import TTSService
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
def get_render_service() -> RenderService:
    settings = get_settings()
    return RenderService(storage=get_storage_service(), config=settings)


@lru_cache
def get_project_service() -> ProjectService:
    return ProjectService(storage=get_storage_service())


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
    )


@lru_cache
def get_asset_importer() -> AssetImporter:
    return AssetImporter(
        catalog=get_asset_catalog(),
        client=get_asset_library_client(),
        storage=get_storage_service(),
        editing_service=get_editing_service(),
        settings=get_settings(),
    )


@lru_cache
def get_director_service() -> DirectorService:
    settings = get_settings()
    return DirectorService(
        storage=get_storage_service(),
        llm=build_director_llm(settings),
        session_factory=SessionLocal,
        max_workers=settings.director_max_workers,
    )


@lru_cache
def get_tts_service() -> TTSService:
    settings = get_settings()
    return TTSService(settings=settings, storage=get_storage_service())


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
def get_editing_agent() -> EditingAgentService:
    """Return the editing-agent implementation.

    v1 executes deterministic detail instructions; storyboard revisions remain
    unsupported until the agent orchestration layer exists.
    """

    settings = get_settings()
    return EditingAgentService(
        editing_service=get_editing_service(),
        render_service=get_render_service(),
        session_factory=SessionLocal,
        llm=build_editing_agent_llm(settings),
        max_llm_attempts=settings.editing_agent_max_llm_attempts,
        budget=RunBudget(
            max_llm_calls=settings.editing_agent_max_llm_attempts,
            max_tool_calls=settings.editing_agent_max_tool_calls,
            max_total_tokens=settings.editing_agent_max_total_tokens,
            max_cost_usd=settings.editing_agent_max_cost_usd,
            max_affected_items=settings.editing_agent_max_affected_items,
            max_operations=settings.editing_agent_max_operations,
        ),
        max_repair_attempts=settings.editing_agent_max_repair_attempts,
        max_transaction_retries=(
            settings.editing_agent_max_transaction_retries
        ),
        max_affected_shots=settings.editing_agent_max_affected_shots,
        retrieval_service=get_retrieval_service(),
        asset_catalog=get_asset_catalog(),
        brief_budget=BriefBudget(
            max_llm_calls=settings.editing_agent_brief_max_llm_calls,
            max_tool_calls=settings.editing_agent_brief_max_tool_calls,
            max_searches=settings.editing_agent_brief_max_searches,
            max_candidate_attempts=(
                settings.editing_agent_brief_max_candidate_attempts
            ),
            max_wall_clock_ms=(
                settings.editing_agent_brief_max_wall_clock_seconds * 1000
            ),
            max_total_tokens=settings.editing_agent_max_total_tokens,
            max_cost_usd=settings.editing_agent_max_cost_usd,
            max_operations=settings.editing_agent_max_operations,
            max_affected_items=settings.editing_agent_max_affected_items,
        ),
        brief_total_wall_clock_seconds=(
            settings.editing_agent_brief_total_wall_clock_seconds
        ),
    )


@lru_cache
def get_director_conversation_service() -> DirectorConversationService:
    settings = get_settings()
    return DirectorConversationService(
        storage=get_storage_service(),
        editing_service=get_editing_service(),
        llm=build_director_llm(settings),
        editing_agent=get_editing_agent(),
        context_messages=settings.director_conversation_context_messages,
        editing_mode=settings.editing_mode,
    )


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
