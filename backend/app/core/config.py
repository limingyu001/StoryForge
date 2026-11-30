from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/app/core/config.py -> backend/
BACKEND_DIR = Path(__file__).resolve().parents[2]
PROJECT_ROOT = BACKEND_DIR.parent


class Settings(BaseSettings):
    """Runtime configuration, loaded from environment variables and backend/.env."""

    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "StoryForge API"
    app_version: str = "0.1.0"
    debug: bool = False
    api_prefix: str = "/api"

    # Required: database credentials must never be committed to the repository.
    database_url: str
    auto_create_tables: bool = True

    storage_root: Path = PROJECT_ROOT / "storage" / "projects"
    max_upload_size_mb: int = Field(default=2048, ge=1, le=20480)
    allowed_video_extensions: str = ".mp4,.mov,.avi,.mkv,.webm,.m4v"

    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    @field_validator("api_prefix")
    @classmethod
    def normalize_api_prefix(cls, value: str) -> str:
        value = value.strip()
        if not value.startswith("/"):
            value = f"/{value}"
        return value.rstrip("/")

    @field_validator("storage_root", mode="after")
    @classmethod
    def resolve_storage_root(cls, value: Path) -> Path:
        # Relative paths in .env are resolved from backend/, not from the
        # process working directory, so startup behaves consistently.
        if not value.is_absolute():
            return (BACKEND_DIR / value).resolve()
        return value.resolve()

    @property
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def max_upload_size_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024

    @property
    def allowed_video_extension_set(self) -> set[str]:
        extensions: set[str] = set()
        for raw in self.allowed_video_extensions.split(","):
            extension = raw.strip().lower()
            if not extension:
                continue
            extensions.add(extension if extension.startswith(".") else f".{extension}")
        return extensions


@lru_cache
def get_settings() -> Settings:
    return Settings()