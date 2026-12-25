import json
import os
from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core import paths

# backend/app/core/config.py -> backend/
BACKEND_DIR = Path(__file__).resolve().parents[2]
PROJECT_ROOT = BACKEND_DIR.parent


class Settings(BaseSettings):
    """Runtime configuration from environment variables and defaults.

    ``backend/.env`` is no longer read: desktop runs inject STORYFORGE_DATA_DIR
    (and other paths) as environment variables, and a fresh data directory
    never inherits developer credentials.
    """

    model_config = SettingsConfigDict(
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "StoryForge API"
    app_version: str = "0.1.0"
    debug: bool = False
    api_prefix: str = "/api"

    # Read-only program resources (contains frontend/dist, seed templates).
    app_home: Path = PROJECT_ROOT
    # Writable user data directory; resolved from STORYFORGE_DATA_DIR >
    # app-config.json data_dir > %LOCALAPPDATA%/StoryForge when not set.
    data_dir: Path = PROJECT_ROOT / "storage"
    log_dir: Path | None = None
    crash_dir: Path | None = None
    backups_dir: Path | None = None
    frontend_dist_dir: Path | None = None

    # SQLite database derived from data_dir unless DATABASE_URL is explicit.
    database_url: str = (
        f"sqlite+pysqlite:///{(PROJECT_ROOT / 'storage' / 'storyforge.db').as_posix()}"
    )
    auto_create_tables: bool = True

    storage_root: Path = PROJECT_ROOT / "storage" / "projects"
    asset_library_dir: Path = PROJECT_ROOT / "storage" / "asset_library"
    # --- Online asset library (server-side only) ---
    # LEGACY (first-start migration only): the base URL and AI Agent read-only
    # key live in storage/model_settings.json and are edited in the settings
    # panel. The two fields below are read exactly once by
    # app.asset_library.settings.migrate_legacy_asset_library and never again;
    # they stay declared so an existing backend/.env still parses.
    # Deployment options below (TLS/Host/timeout/cache) still come from .env.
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
    # Feature flag: allow image media to enter the analysis queue.
    # Enabled by default; set ENABLE_IMAGE_ANALYSIS=false to disable.
    enable_image_analysis: bool = True

    # --- Rendering / media tooling ---
    ffmpeg_bin: str = "ffmpeg"
    ffprobe_bin: str = "ffprobe"
    # resvg CLI used to rasterize SVG art-text templates for export.
    resvg_bin: str = "resvg"
    resvg_timeout_seconds: float = Field(default=20.0, ge=1)
    # Write render_stats.json next to output.mp4 with per-stage timings.
    render_stats_enabled: bool = False
    # Encoder overrides for benchmarking; defaults match the render contract.
    render_video_encoder: str = "libx264"
    render_video_preset: str = "veryfast"
    # Browser preview proxy (preview/timeline/thumbnails only; analysis and
    # export always use the original source file).
    media_proxy_enabled: bool = True
    media_proxy_max_workers: int = Field(default=1, ge=1, le=4)
    media_proxy_max_long_edge: int = Field(default=1280, ge=160, le=4096)
    media_proxy_max_bitrate_kbps: int = Field(default=3000, ge=200, le=20000)
    media_proxy_min_bitrate_kbps: int = Field(default=600, ge=100, le=5000)
    media_proxy_audio_bitrate_kbps: int = Field(default=128, ge=32, le=512)
    media_proxy_gop_seconds: float = Field(default=1.0, ge=0.25, le=10.0)

    # --- Unified model settings (single source of truth) ---------------
    # Runtime model configuration lives ONLY in storage/model_settings.json.
    # .env / api_keys.json / analysis_engine/config.json are read once by the
    # first-start migration (model_gateway.legacy_migrate) and never again.
    model_settings_file: Path = PROJECT_ROOT / "storage" / "model_settings.json"

    # --- Editing workspace (P0: local project.json, single sequence) ---
    editing_lock_timeout_seconds: int = Field(default=5, ge=1, le=60)
    editing_max_document_mb: int = Field(default=32, ge=1, le=256)
    # Server-side agent drafts are in-process only. A draft that is not touched
    # for this long is dropped; the formal document is never affected.
    editing_draft_ttl_seconds: int = Field(default=1800, ge=60, le=86400)
    editing_default_fps: int = Field(default=30, ge=1, le=240)
    editing_default_width: int = Field(default=1920, ge=1)
    editing_default_height: int = Field(default=1080, ge=1)
    editing_default_sample_rate: int = Field(default=48000, ge=1)
    editing_default_color_space: str = "sdr_rec709"
    editing_default_language: str = "zh-CN"
    # Optional fallback font used by the export renderer when a text style
    # does not reference a project font and the legacy family map misses.
    editing_default_font_path: str = ""
    # --- Voice recordings saved from the editing workbench ----------------
    # The browser encodes recordings as 48 kHz 16-bit PCM WAV. These caps
    # bound upload size and duration on the server.
    max_recording_duration_ms: int = Field(default=600_000, ge=1)
    max_recording_bytes: int = Field(default=100 * 1024 * 1024, ge=1)

    # --- Director / editor agents ---------------------------------------
    # The agent loop uses an OpenAI-compatible chat-completions endpoint and a
    # strict JSON decision protocol (tool / emit / ask / report / done).
    agent_enabled: bool = True
    # LEGACY (first-start migration only): the runtime model configuration is
    # storage/model_settings.json. The fields below are read exactly once by
    # model_gateway.legacy_migrate on the first start and never again; they
    # stay declared so an existing backend/.env still parses.
    agent_base_url: str = (
        "https://dashscope.aliyuncs.com/compatible-mode/v1"
    )
    agent_api_key: str = ""
    agent_director_model: str = "qwen3.8-flash"
    agent_editor_model: str = "qwen3.8-flash"
    agent_director_temperature: float = Field(default=0.7, ge=0, le=2)
    agent_editor_temperature: float = Field(default=0.2, ge=0, le=2)
    agent_max_output_tokens: int = Field(default=4096, ge=256, le=32768)
    agent_llm_timeout_seconds: int = Field(default=120, ge=10, le=600)
    # One online-library import may fan out into several font/component
    # downloads. The upstream bandwidth is deliberately small, so keep this
    # generous: it is only a last-resort circuit breaker, not a normal
    # timeout. The UI already shows ``agent.tool.started`` while it waits.
    agent_asset_import_timeout_seconds: float = Field(
        default=1800.0, ge=60, le=7200
    )
    # LEGACY: thinking / JSON mode are decided per model capability in
    # model_gateway.catalog now (see ModelCapability.thinking_switch/json_modes).
    agent_enable_thinking: bool = False
    # Ask OpenAI-compatible providers for a JSON object where supported. The
    # loop still parses/repairs, because JSON mode guarantees syntax, not the
    # decision schema, and a max_tokens cut can still truncate the object.
    agent_json_mode: bool = True
    agent_prompt_version: str = "phase4-v1"
    # Step budgets from the design doc (7.7). Storyboard is the default path;
    # shotsList needs more probe calls, instruction is a short call.
    agent_director_storyboard_steps: int = Field(default=12, ge=1, le=64)
    agent_director_shots_steps: int = Field(default=1000, ge=1, le=2000)
    agent_director_instruction_steps: int = Field(
        default=1000, ge=1, le=2000
    )
    agent_editor_instruction_steps: int = Field(
        default=1000, ge=1, le=2000
    )
    agent_turn_planner_enabled: bool = True
    # LEGACY: the planner uses the director purpose/model from the settings
    # panel; agent_turn_planner_model is retired (kept so old .env parses).
    agent_turn_planner_model: str | None = None
    agent_turn_planner_max_tokens: int = Field(default=800, ge=100, le=4000)
    agent_director_repair_steps: int = Field(default=2, ge=0, le=8)
    # Editing a long storyboard needs many read/write tool calls. 40 was too
    # low in practice; keep a high safety ceiling instead of a tight budget.
    agent_editor_stage_steps: int = Field(default=400, ge=1, le=2000)
    agent_editor_repair_rounds: int = Field(default=2, ge=0, le=5)
    agent_timeline_page_size: int = Field(default=80, ge=1, le=200)
    # Keep a small window of tool messages; older turns are summarized.
    agent_history_messages: int = Field(default=32, ge=2, le=100)
    # LEGACY: prompt size is derived from the model's context window via
    # ModelCapability.input_char_budget(). When a value is still set here the
    # effective budget is min(model budget, this value).
    agent_max_input_chars: int = Field(
        default=160_000, ge=20_000, le=800_000
    )
    # Optional model pricing, in USD per 1M tokens. Leave at 0 when the
    # deployment uses a flat-rate or self-hosted model; cost_usd stays 0.
    agent_cost_input_per_1m_tokens: float = Field(default=0.0, ge=0)
    agent_cost_output_per_1m_tokens: float = Field(default=0.0, ge=0)
    # Tests set this to run a turn inline; production always runs background.
    agent_run_inline: bool = False
    agent_event_poll_seconds: float = Field(default=0.4, ge=0.05, le=5)

    # --- Text-to-speech (Xiaomi MiMo) -----------------------------------
    # LEGACY (first-start migration only): the TTS purpose is configured in
    # storage/model_settings.json (settings panel). These fields only seed the
    # one-time migration.
    tts_model: str = "mimo-v2.5-tts"
    tts_voice: str = "mimo_default"
    tts_timeout_seconds: int = Field(default=120, ge=10)
    tts_max_chars: int = Field(default=2000, ge=1)
    mimo_api_key: str = ""
    mimo_base_url: str = ""

    # --- Embedding / vector storage -------------------------------------
    # LEGACY (first-start migration only): the embedding purpose is configured
    # in storage/model_settings.json. embedding_dim stays fixed at 1024 (the
    # vector column stores 1024 float32 values as BLOB bytes).
    vector_backend: str = "numpy"
    embedding_provider: str = "dashscope"
    embedding_model: str = "qwen3.7-text-embedding-flash"
    embedding_dim: int = Field(default=1024, ge=1)
    embedding_batch_size: int = Field(default=16, ge=1, le=128)
    embedding_region: str = "beijing"
    embedding_base_url: str = ""
    embedding_api_key: str = ""
    embedding_instruct: str = ""
    embed_max_frame_chunks_per_run: int = Field(default=2000, ge=0)
    # Per-project normalized float32 matrix cache for NumPy retrieval.
    # LRU keeps only the current project by default; changes invalidate it.
    vector_cache_max_projects: int = Field(default=1, ge=1, le=8)
    # Above this many active embedded chunks the retrieval streams batches
    # instead of building/residing a full matrix.
    vector_cache_chunk_threshold: int = Field(default=30000, ge=1)
    vector_cache_batch_size: int = Field(default=5000, ge=1, le=10000)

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

    @field_validator("model_settings_file", mode="after")
    @classmethod
    def resolve_model_settings_file(cls, value: Path) -> Path:
        if not value.is_absolute():
            return (BACKEND_DIR / value).resolve()
        return value.resolve()

    @field_validator("analysis_python", mode="after")
    @classmethod
    def analysis_interpreter_path(cls, value: Path) -> Path:
        # Resolving the venv symlink would launch the base interpreter instead.
        if value.is_absolute():
            return value
        return BACKEND_DIR / value

    @field_validator(
        "analysis_engine_root",
        "analysis_config",
        "analysis_api_keys_file",
        mode="after",
    )
    @classmethod
    def resolve_backend_path(cls, value: Path) -> Path:
        if not value.is_absolute():
            return (BACKEND_DIR / value).resolve()
        return value.resolve()

    @model_validator(mode="after")
    def apply_data_layout(self) -> "Settings":
        """Derive every writable path from data_dir unless explicitly overridden."""
        explicit_fields = set(self.model_fields_set)
        env_keys = {key.upper() for key in os.environ}

        def explicit(name: str) -> bool:
            return name in explicit_fields or name.upper() in env_keys

        app_home = self.app_home.expanduser()
        if not app_home.is_absolute():
            app_home = PROJECT_ROOT / app_home
        self.app_home = app_home.resolve()

        if "data_dir" in explicit_fields:
            data_dir = self.data_dir.expanduser()
            if not data_dir.is_absolute():
                raise ValueError("data_dir 必须是绝对路径")
            self.data_dir = data_dir.resolve()
        else:
            self.data_dir = paths.resolve_data_dir()

        if not explicit("storage_root"):
            self.storage_root = self.data_dir / "projects"
        if not explicit("asset_library_dir"):
            self.asset_library_dir = self.data_dir / "asset_library"
        if not explicit("asset_library_cache_dir"):
            self.asset_library_cache_dir = self.data_dir / "asset_library_cache"
        if not explicit("model_settings_file"):
            self.model_settings_file = self.data_dir / "model_settings.json"
        if not explicit("database_url"):
            self.database_url = (
                f"sqlite+pysqlite:///{(self.data_dir / 'storyforge.db').as_posix()}"
            )

        def resolve_under_data(value: Path | None, name: str) -> Path:
            if value is None:
                return self.data_dir / name
            candidate = Path(value).expanduser()
            if not candidate.is_absolute():
                candidate = self.data_dir / candidate
            return candidate.resolve()

        self.log_dir = resolve_under_data(self.log_dir, "logs")
        self.crash_dir = resolve_under_data(self.crash_dir, "crash")
        self.backups_dir = resolve_under_data(self.backups_dir, "backups")
        if self.frontend_dist_dir is None:
            self.frontend_dist_dir = (self.app_home / "frontend" / "dist").resolve()
        else:
            candidate = Path(self.frontend_dist_dir).expanduser()
            if not candidate.is_absolute():
                candidate = self.app_home / candidate
            self.frontend_dist_dir = candidate.resolve()
        return self

    def _analysis_api_keys(self) -> dict:
        """LEGACY: read analysis_engine/api_keys.json for the one-time migration.

        Runtime model configuration lives in storage/model_settings.json; this
        helper is only used by the legacy_* properties below, which
        model_gateway.legacy_migrate reads on the first start.
        """
        try:
            payload = json.loads(
                self.analysis_api_keys_file.read_text(encoding="utf-8")
            )
        except (OSError, ValueError):
            return {}
        return payload if isinstance(payload, dict) else {}

    @property
    def resolved_agent_api_key(self) -> str:
        """LEGACY (first-start migration only).

        Explicit agent key wins; otherwise reuse ``dashscope.api_key``.
        Runtime code must resolve the purpose through model_gateway instead.
        """

        if self.agent_api_key.strip():
            return self.agent_api_key.strip()
        dashscope = self._analysis_api_keys().get("dashscope")
        if not isinstance(dashscope, dict):
            return ""
        key = dashscope.get("api_key")
        return key.strip() if isinstance(key, str) else ""

    @property
    def agent_chat_endpoint(self) -> str:
        """LEGACY: kept for the migration/debug scripts; the gateway builds URLs."""

        return f"{self.agent_base_url.rstrip('/')}/chat/completions"

    @property
    def resolved_mimo_api_key(self) -> str:
        """LEGACY (first-start migration only): explicit env wins, else mimo.api_key."""

        if self.mimo_api_key.strip():
            return self.mimo_api_key.strip()
        mimo = self._analysis_api_keys().get("mimo")
        if not isinstance(mimo, dict):
            return ""
        key = mimo.get("api_key")
        return key.strip() if isinstance(key, str) else ""

    @property
    def resolved_mimo_base_url(self) -> str:
        """LEGACY (first-start migration only)."""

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
        """LEGACY (first-start migration only)."""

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