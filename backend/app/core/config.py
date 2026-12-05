import json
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
    asset_library_dir: Path = PROJECT_ROOT / "storage" / "asset_library"
    max_upload_size_mb: int = Field(default=2048, ge=1, le=20480)
    allowed_video_extensions: str = ".mp4,.mov,.avi,.mkv,.webm,.m4v"
    allowed_audio_extensions: str = ".mp3,.wav,.m4a,.aac,.flac,.ogg"

    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # --- Analysis engine (subprocess, never imported into FastAPI) ---
    analysis_engine_root: Path = Path("./analysis_engine")
    analysis_python: Path = Path("./analysis_engine/.venv/Scripts/python.exe")
    analysis_config: Path = Path("./analysis_engine/config.json")
    analysis_api_keys_file: Path = Path("./analysis_engine/api_keys.json")
    analysis_timeout_seconds: int = Field(default=1800, ge=30)
    analysis_max_concurrency: int = Field(default=1, ge=1, le=4)
    analysis_keep_runs: int = Field(default=2, ge=1, le=20)
    analysis_auto_start: bool = False

    # --- Rendering / media tooling ---
    ffmpeg_bin: str = "ffmpeg"
    ffprobe_bin: str = "ffprobe"

    # --- Editing workspace (P0: local project.json, single sequence) ---
    editing_lock_timeout_seconds: int = Field(default=5, ge=1, le=60)
    editing_max_document_mb: int = Field(default=32, ge=1, le=256)
    editing_default_fps: int = Field(default=30, ge=1, le=240)
    editing_default_width: int = Field(default=1920, ge=1)
    editing_default_height: int = Field(default=1080, ge=1)
    editing_default_sample_rate: int = Field(default=48000, ge=1)
    editing_default_color_space: str = "sdr_rec709"
    editing_default_language: str = "zh-CN"

    # --- Director agent ---
    # ``stub`` keeps the offline deterministic director used by the test suite;
    # ``openai`` talks to any OpenAI-compatible chat-completions endpoint.
    director_llm_backend: str = "openai"
    director_llm_base_url: str = (
        "https://dashscope.aliyuncs.com/compatible-mode/v1"
    )
    director_llm_model: str = "qwen3.8-flash"
    # Empty means: reuse ``analysis_api_keys_file -> dashscope.api_key``.
    director_llm_api_key: str = ""
    director_llm_timeout_seconds: int = Field(default=120, ge=10)
    director_llm_max_tokens: int = Field(default=8192, ge=256)
    director_llm_cost_per_1k_tokens: float = Field(default=0.002, ge=0)
    director_max_workers: int = Field(default=2, ge=1, le=8)

    # --- Director conversation revisions ---
    director_conversation_context_messages: int = Field(default=12, ge=1, le=50)
    director_conversation_max_affected_shots: int = Field(default=40, ge=1)
    director_detail_auto_apply_max_shots: int = Field(default=5, ge=1)
    director_conversation_timeout_seconds: int = Field(default=120, ge=10)
    # ``stub`` keeps the editing agent offline until the real implementation
    # exists. ``internal`` / ``http`` are reserved for later phases.
    editing_agent_backend: str = "stub"
    editing_agent_base_url: str = ""
    editing_agent_timeout_seconds: int = Field(default=120, ge=10)

    # --- Text-to-speech (Xiaomi MiMo) ---
    tts_model: str = "mimo-v2.5-tts"
    tts_voice: str = "mimo_default"
    tts_timeout_seconds: int = Field(default=120, ge=10)
    tts_max_chars: int = Field(default=2000, ge=1)
    # Empty means: reuse ``analysis_api_keys_file -> mimo.api_key``.
    mimo_api_key: str = ""
    # Empty means: reuse ``analysis_api_keys_file -> mimo.base_url``.
    mimo_base_url: str = ""

    # --- Embedding / vector storage ---
    vector_backend: str = "pgvector"
    embedding_provider: str = "dashscope"
    embedding_model: str = "qwen3.7-text-embedding-flash"
    embedding_dim: int = Field(default=1024, ge=1)
    embedding_batch_size: int = Field(default=16, ge=1, le=128)
    embedding_region: str = "beijing"
    # Empty means the default DashScope text-embedding endpoint for the region.
    embedding_base_url: str = ""
    embedding_api_key: str = ""
    embedding_instruct: str = ""
    embed_max_frame_chunks_per_run: int = Field(default=2000, ge=0)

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

    @field_validator(
        "analysis_engine_root",
        "analysis_python",
        "analysis_config",
        "analysis_api_keys_file",
        mode="after",
    )
    @classmethod
    def resolve_backend_path(cls, value: Path) -> Path:
        if not value.is_absolute():
            return (BACKEND_DIR / value).resolve()
        return value.resolve()

    def _analysis_api_keys(self) -> dict:
        try:
            payload = json.loads(
                self.analysis_api_keys_file.read_text(encoding="utf-8")
            )
        except (OSError, ValueError):
            return {}
        return payload if isinstance(payload, dict) else {}

    @property
    def resolved_director_llm_api_key(self) -> str:
        """Explicit env wins; otherwise reuse the analysis DashScope key.

        The key is only ever handed to the configured model endpoint. It is
        never logged or written into a response.
        """

        if self.director_llm_api_key.strip():
            return self.director_llm_api_key.strip()
        dashscope = self._analysis_api_keys().get("dashscope")
        if not isinstance(dashscope, dict):
            return ""
        key = dashscope.get("api_key")
        return key.strip() if isinstance(key, str) else ""

    @property
    def resolved_mimo_api_key(self) -> str:
        """Explicit env wins; otherwise reuse ``mimo.api_key``."""

        if self.mimo_api_key.strip():
            return self.mimo_api_key.strip()
        mimo = self._analysis_api_keys().get("mimo")
        if not isinstance(mimo, dict):
            return ""
        key = mimo.get("api_key")
        return key.strip() if isinstance(key, str) else ""

    @property
    def resolved_mimo_base_url(self) -> str:
        if self.mimo_base_url.strip():
            return self.mimo_base_url.strip().rstrip("/")
        mimo = self._analysis_api_keys().get("mimo")
        if isinstance(mimo, dict):
            base = mimo.get("base_url")
            if isinstance(base, str) and base.strip():
                return base.strip().rstrip("/")
        return "https://api.xiaomimimo.com/v1"

    @property
    def embedding_endpoint(self) -> str:
        if self.embedding_base_url.strip():
            return self.embedding_base_url.strip()
        if "international" in self.embedding_region.lower():
            return (
                "https://dashscope-intl.aliyuncs.com/api/v1/services/"
                "embeddings/text-embedding/text-embedding"
            )
        return (
            "https://dashscope.aliyuncs.com/api/v1/services/"
            "embeddings/text-embedding/text-embedding"
        )

    @property
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def max_upload_size_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024

    @property
    def editing_max_document_bytes(self) -> int:
        return self.editing_max_document_mb * 1024 * 1024

    @property
    def allowed_video_extension_set(self) -> set[str]:
        extensions: set[str] = set()
        for raw in self.allowed_video_extensions.split(","):
            extension = raw.strip().lower()
            if not extension:
                continue
            extensions.add(extension if extension.startswith(".") else f".{extension}")
        return extensions

    @property
    def allowed_audio_extension_set(self) -> set[str]:
        extensions: set[str] = set()
        for raw in self.allowed_audio_extensions.split(","):
            extension = raw.strip().lower()
            if not extension:
                continue
            extensions.add(extension if extension.startswith(".") else f".{extension}")
        return extensions


@lru_cache
def get_settings() -> Settings:
    return Settings()