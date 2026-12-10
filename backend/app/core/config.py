import json
from functools import lru_cache
from pathlib import Path
from typing import Literal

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
    # --- Online asset library (server-side only) ---
    # ``asset_library_base_url`` is the full API root, e.g.
    # ``https://host/storyforge/api/v1``. The agent key is never exposed to the
    # browser or written into project documents.
    asset_library_base_url: str = ""
    asset_library_agent_key: str = ""
    asset_library_verify_tls: bool = True
    asset_library_host_header: str = ""
    asset_library_timeout_seconds: float = Field(default=20.0, ge=1)
    asset_library_cache_ttl_seconds: int = Field(default=300, ge=0)
    asset_library_max_bytes: int = Field(
        default=200 * 1024 * 1024, ge=1
    )
    asset_library_cache_dir: Path = (
        PROJECT_ROOT / "storage" / "asset_library_cache"
    )
    max_upload_size_mb: int = Field(default=2048, ge=1, le=20480)
    allowed_video_extensions: str = ".mp4,.mov,.avi,.mkv,.webm,.m4v"
    allowed_audio_extensions: str = ".mp3,.wav,.m4a,.aac,.flac,.ogg"
    allowed_image_extensions: str = ".png,.jpg,.jpeg,.webp,.gif,.svg"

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
    # resvg CLI used to rasterize SVG art-text templates for export.
    resvg_bin: str = "resvg"
    resvg_timeout_seconds: float = Field(default=20.0, ge=1)

    # --- Editing workspace (P0: local project.json, single sequence) ---
    editing_lock_timeout_seconds: int = Field(default=5, ge=1, le=60)
    editing_max_document_mb: int = Field(default=32, ge=1, le=256)
    editing_default_fps: int = Field(default=30, ge=1, le=240)
    editing_default_width: int = Field(default=1920, ge=1)
    editing_default_height: int = Field(default=1080, ge=1)
    editing_default_sample_rate: int = Field(default=48000, ge=1)
    editing_default_color_space: str = "sdr_rec709"
    editing_default_language: str = "zh-CN"
    # Optional fallback font used by the export renderer when a text style
    # does not reference a project font and the legacy family map misses.
    editing_default_font_path: str = ""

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
    # ``legacy_plan`` keeps the director's exact shot list + orchestration path.
    # ``brief`` routes new projects through StorylineBrief + the agentic
    # editor. Legacy stays the default until brief mode passes evaluation.
    editing_mode: Literal["legacy_plan", "brief"] = "legacy_plan"
    # ``stub`` keeps the editing agent offline until the real implementation
    # exists. ``internal`` / ``http`` are reserved for later phases.
    editing_agent_backend: str = "stub"
    editing_agent_base_url: str = ""
    editing_agent_timeout_seconds: int = Field(default=120, ge=10)
    # Empty model/API key fall back to the director LLM configuration.
    editing_agent_model: str = ""
    # Qwen3-style hybrid models may think by default; the bounded planner is a
    # single structured decision, so thinking only burns output tokens.
    editing_agent_enable_thinking: bool = False
    editing_agent_llm_api_key: str = ""
    editing_agent_max_tokens: int = Field(default=4096, ge=256)
    editing_agent_cost_per_1k_tokens: float = Field(default=0.002, ge=0)
    editing_agent_max_llm_attempts: int = Field(default=2, ge=1, le=5)
    # Per-turn RunBudget. The context builder alone can use ~30 reads for a
    # 20-target turn, so the tool ceiling is intentionally above the design's
    # original 12.
    editing_agent_max_tool_calls: int = Field(default=60, ge=1)
    # Brief mode generates a long build in per-act stages; each stage gets a
    # fresh budget. 60k tokens / $0.60 covers one act with several reads.
    editing_agent_max_total_tokens: int = Field(default=60_000, ge=0)
    editing_agent_max_cost_usd: float = Field(default=0.60, ge=0)
    editing_agent_max_operations: int = Field(default=200, ge=1)
    editing_agent_max_affected_items: int = Field(default=150, ge=1)
    editing_agent_max_affected_shots: int = Field(default=150, ge=1)
    editing_agent_max_repair_attempts: int = Field(default=1, ge=0, le=5)
    editing_agent_max_transaction_retries: int = Field(default=1, ge=0, le=5)
    # Brief-mode (agentic editor) per-turn limits.
    editing_agent_brief_max_llm_calls: int = Field(default=10, ge=1, le=30)
    editing_agent_brief_max_tool_calls: int = Field(default=40, ge=1)
    editing_agent_brief_max_searches: int = Field(default=10, ge=0)
    editing_agent_brief_max_candidate_attempts: int = Field(default=3, ge=0)
    editing_agent_brief_max_wall_clock_seconds: int = Field(default=180, ge=10)
    # Total cap for a staged build across all acts; keep it below the client
    # confirm timeout.
    editing_agent_brief_total_wall_clock_seconds: int = Field(
        default=540, ge=30
    )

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
        "asset_library_dir", "asset_library_cache_dir", mode="after"
    )
    @classmethod
    def resolve_asset_library_path(cls, value: Path) -> Path:
        if not value.is_absolute():
            return (BACKEND_DIR / value).resolve()
        return value.resolve()

    @field_validator("asset_library_base_url", mode="after")
    @classmethod
    def normalize_asset_library_base_url(cls, value: str) -> str:
        return value.strip().rstrip("/")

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
    def resolved_editing_agent_api_key(self) -> str:
        """Explicit key wins; otherwise reuse the director's resolved key."""

        if self.editing_agent_llm_api_key.strip():
            return self.editing_agent_llm_api_key.strip()
        return self.resolved_director_llm_api_key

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
    def resolved_editing_default_font_path(self) -> Path | None:
        raw = self.editing_default_font_path.strip()
        if not raw:
            return None
        path = Path(raw)
        if not path.is_absolute():
            path = BACKEND_DIR / path
        return path.resolve()

    @property
    def resolved_resvg_bin(self) -> str:
        raw = self.resvg_bin.strip() or "resvg"
        candidate = Path(raw)
        if not candidate.is_absolute():
            local = BACKEND_DIR / candidate
            if local.is_file():
                return str(local)
        return raw

    @property
    def asset_library_configured(self) -> bool:
        return bool(
            self.asset_library_base_url.strip()
            and self.asset_library_agent_key.strip()
        )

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

    @property
    def allowed_image_extension_set(self) -> set[str]:
        extensions: set[str] = set()
        for raw in self.allowed_image_extensions.split(","):
            extension = raw.strip().lower()
            if not extension:
                continue
            extensions.add(extension if extension.startswith(".") else f".{extension}")
        return extensions


@lru_cache
def get_settings() -> Settings:
    return Settings()