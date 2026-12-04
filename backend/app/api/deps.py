from functools import lru_cache

from app.agents.director.llm import default_llm
from app.core.config import get_settings
from app.services.director_service import DirectorService
from app.services.media_service import MediaService
from app.services.project_service import ProjectService
from app.storage.local import LocalStorageService


@lru_cache
def get_storage_service() -> LocalStorageService:
    settings = get_settings()
    return LocalStorageService(
        root=settings.storage_root,
        max_upload_size_bytes=settings.max_upload_size_bytes,
        allowed_extensions=settings.allowed_video_extension_set,
    )


@lru_cache
def get_project_service() -> ProjectService:
    return ProjectService(storage=get_storage_service())


@lru_cache
def get_media_service() -> MediaService:
    return MediaService(storage=get_storage_service())


@lru_cache
def get_director_service() -> DirectorService:
    return DirectorService(storage=get_storage_service(), llm=default_llm())