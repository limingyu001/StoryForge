"""One-time migration of the legacy model configuration.

Runs once at startup when storage/model_settings.json does not exist. Sources:
  * backend/.env (through the existing Settings object)
  * analysis_engine/api_keys.json (dashscope / mimo keys + mimo base_url)
  * analysis_engine/config.json (visual / aggregation / speech model fields)

After the migration the runtime never reads those sources for model config
again: the JSON is the single source of truth. The legacy files stay on disk
untouched so a rollback remains possible.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from model_gateway import catalog
from model_gateway.purposes import PURPOSE_ORDER
from model_gateway.settings_store import (
    SCHEMA_VERSION,
    ModelSettingsStore,
    empty_asset_library,
    empty_settings,
    normalize_base_url,
)

logger = logging.getLogger(__name__)

_PLACEHOLDER = "REPLACE_ME"
_DEFAULT_MIMO_BASE = catalog.XIAOMIMIMO_BASE


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _read_json(path: Path | None) -> dict[str, Any]:
    if path is None or not Path(path).is_file():
        return {}
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _clean(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip()
    return "" if text == _PLACEHOLDER else text


def _legacy_keys(api_keys_file: Path | None) -> dict[str, Any]:
    payload = _read_json(api_keys_file)
    dashscope = payload.get("dashscope")
    mimo = payload.get("mimo")
    return {
        "dashscope_key": _clean(dashscope.get("api_key")) if isinstance(dashscope, dict) else "",
        "mimo_key": _clean(mimo.get("api_key")) if isinstance(mimo, dict) else "",
        "mimo_base_url": _clean(mimo.get("base_url")) if isinstance(mimo, dict) else "",
    }


def _legacy_engine_config(config_file: Path | None) -> dict[str, Any]:
    return _read_json(config_file)


def _settings_get(settings: Any, name: str, default: Any = "") -> Any:
    if settings is None:
        return default
    value = getattr(settings, name, default)
    if callable(value):
        try:
            return value()
        except Exception:  # noqa: BLE001
            return default
    return value


def build_legacy_settings(
    *,
    settings: Any = None,
    api_keys_file: Path | str | None = None,
    engine_config_file: Path | str | None = None,
) -> dict[str, Any]:
    """Build the initial model_settings.json payload from legacy sources."""

    keys = _legacy_keys(Path(api_keys_file) if api_keys_file else None)
    engine = _legacy_engine_config(Path(engine_config_file) if engine_config_file else None)
    visual_cfg = engine.get("visual") if isinstance(engine.get("visual"), dict) else {}
    aggregation_cfg = (
        engine.get("aggregation") if isinstance(engine.get("aggregation"), dict) else {}
    )
    speech_cfg = engine.get("speech") if isinstance(engine.get("speech"), dict) else {}

    agent_base_url = normalize_base_url(_settings_get(settings, "agent_base_url", ""))
    dashscope_compatible = agent_base_url or catalog.DASHSCOPE_COMPATIBLE
    agent_key = _clean(_settings_get(settings, "resolved_agent_api_key", "")) or keys["dashscope_key"]
    agent_timeout = int(_settings_get(settings, "agent_llm_timeout_seconds", 120) or 120)
    agent_max_tokens = int(_settings_get(settings, "agent_max_output_tokens", 4096) or 4096)

    director_model = _clean(_settings_get(settings, "agent_director_model", "")) or "qwen3.8-flash"
    editor_model = _clean(_settings_get(settings, "agent_editor_model", "")) or director_model
    director_temp = float(_settings_get(settings, "agent_director_temperature", 0.7) or 0.7)
    editor_temp = float(_settings_get(settings, "agent_editor_temperature", 0.2) or 0.2)

    vision_model = (
        _clean(visual_cfg.get("dashscope_model"))
        or _clean(aggregation_cfg.get("model"))
        or "qwen3.8-flash"
    )
    vision_temp = visual_cfg.get("model_temperature", 0)
    aggregation_max_tokens = int(aggregation_cfg.get("max_tokens", 8192) or 8192)
    vision_retries = int(visual_cfg.get("model_max_retries", 3) or 3)

    embedding_provider = str(_settings_get(settings, "embedding_provider", "dashscope") or "dashscope").lower()
    embedding_base_url = (
        normalize_base_url(_settings_get(settings, "embedding_base_url", ""))
        or catalog.DASHSCOPE_NATIVE_BEIJING
    )
    embedding_key = _clean(_settings_get(settings, "embedding_api_key", "")) or keys["dashscope_key"]
    embedding_dim = int(_settings_get(settings, "embedding_dim", 1024) or 1024)

    mimo_base_url = (
        normalize_base_url(_settings_get(settings, "mimo_base_url", ""))
        or normalize_base_url(keys["mimo_base_url"])
        or _DEFAULT_MIMO_BASE
    )
    mimo_key = _clean(_settings_get(settings, "resolved_mimo_api_key", "")) or keys["mimo_key"]

    asr_model = _clean(speech_cfg.get("model")) or "mimo-v2.5-asr"
    asr_language = _clean(speech_cfg.get("language")) or "auto"
    asr_style = _clean(speech_cfg.get("payload_style")) or "data_uri"
    asr_max_bytes = int(speech_cfg.get("max_base64_bytes", 9_500_000) or 9_500_000)
    asr_timeout = int(speech_cfg.get("timeout_s", 120) or 120)
    asr_retries = int(speech_cfg.get("max_retries", 3) or 3)
    asr_concurrency = int(speech_cfg.get("concurrency", 3) or 3)

    updated = _now_iso()
    payload = empty_settings()
    payload["schema_version"] = SCHEMA_VERSION
    payload["legacy_migrated_at"] = updated
    payload["legacy_sources"] = [
        "backend/.env",
        "analysis_engine/api_keys.json",
        "analysis_engine/config.json",
    ]
    payload["purposes"] = {
        "director": {
            "provider": "dashscope",
            "base_url": dashscope_compatible,
            "api_key": agent_key,
            "model": director_model,
            "custom_model": False,
            "params": {
                "temperature": director_temp,
                "max_output_tokens": agent_max_tokens,
                "timeout_seconds": agent_timeout,
                "max_retries": 2,
            },
            "capability_overrides": None,
            "updated_at": updated,
        },
        "editor": {
            "provider": "dashscope",
            "base_url": dashscope_compatible,
            "api_key": agent_key,
            "model": editor_model,
            "custom_model": False,
            "params": {
                "temperature": editor_temp,
                "max_output_tokens": agent_max_tokens,
                "timeout_seconds": agent_timeout,
                "max_retries": 2,
            },
            "capability_overrides": None,
            "updated_at": updated,
        },
        "vision": {
            "provider": "dashscope",
            "base_url": dashscope_compatible,
            "api_key": keys["dashscope_key"] or agent_key,
            "model": vision_model,
            "custom_model": False,
            "params": {
                "temperature": float(vision_temp or 0),
                "max_output_tokens": aggregation_max_tokens,
                "timeout_seconds": int(aggregation_cfg.get("single_max_ms", 180000) or 180000) // 1000 or 120,
                "max_retries": vision_retries,
                "model_retry_backoff_ms": int(visual_cfg.get("model_retry_backoff_ms", 1000) or 1000),
                "describe_concurrency": int(visual_cfg.get("describe_concurrency", 4) or 4),
                "segment_concurrency": int(visual_cfg.get("segment_concurrency", 3) or 3),
                "describe_batch_size": int(visual_cfg.get("describe_batch_size", 4) or 4),
                "describe_layout": _clean(visual_cfg.get("describe_layout")) or "separate",
                "enable_model_frame_compression": bool(
                    visual_cfg.get("enable_model_frame_compression", True)
                ),
                "model_frame_max_width": int(visual_cfg.get("model_frame_max_width", 960) or 960),
                "model_frame_jpeg_quality": int(visual_cfg.get("model_frame_jpeg_quality", 4) or 4),
                "enable_near_duplicate_filter": bool(
                    visual_cfg.get("enable_near_duplicate_filter", True)
                ),
            },
            "capability_overrides": None,
            "updated_at": updated,
        },
        "embedding": {
            "provider": embedding_provider,
            "protocol": "dashscope_native" if embedding_provider != "fake" else "openai",
            "base_url": embedding_base_url,
            "api_key": embedding_key,
            "model": _clean(_settings_get(settings, "embedding_model", "")) or "qwen3.7-text-embedding-flash",
            "custom_model": False,
            "params": {
                "embedding_dim": embedding_dim,
                "batch_size": int(_settings_get(settings, "embedding_batch_size", 16) or 16),
                "timeout_seconds": 60,
                "max_retries": 3,
                "region": _clean(_settings_get(settings, "embedding_region", "")) or "beijing",
                "instruct": _clean(_settings_get(settings, "embedding_instruct", "")),
            },
            "capability_overrides": None,
            "updated_at": updated,
        },
        "asr": {
            "provider": "xiaomimimo",
            "base_url": mimo_base_url,
            "api_key": mimo_key,
            "model": asr_model,
            "custom_model": False,
            "params": {
                "language": asr_language,
                "timeout_seconds": asr_timeout,
                "max_retries": asr_retries,
                "concurrency": asr_concurrency,
                "max_base64_bytes": asr_max_bytes,
                "payload_style": asr_style,
            },
            "capability_overrides": None,
            "updated_at": updated,
        },
        "tts": {
            "provider": "xiaomimimo",
            "base_url": mimo_base_url,
            "api_key": mimo_key,
            "model": _clean(_settings_get(settings, "tts_model", "")) or "mimo-v2.5-tts",
            "custom_model": False,
            "params": {
                "voice": _clean(_settings_get(settings, "tts_voice", "")) or "mimo_default",
                "timeout_seconds": int(_settings_get(settings, "tts_timeout_seconds", 120) or 120),
                "max_chars": int(_settings_get(settings, "tts_max_chars", 2000) or 2000),
                "max_retries": 1,
            },
            "capability_overrides": None,
            "updated_at": updated,
        },
    }
    for entry in payload["purposes"].values():
        if isinstance(entry, dict):
            configured = any(
                str(entry.get(key) or "").strip()
                for key in ("api_key", "model", "base_url")
            )
            entry["source"] = "env_migration" if configured else "none"
    return payload


def build_default_settings() -> dict[str, Any]:
    """Default schema-v2 settings for a fresh data directory.

    Presets the DashScope/MiMo default base URLs and models for all six
    purposes with empty API keys. It never reads .env, api_keys.json or
    analysis_engine/config.json, so developer credentials are never copied.
    """
    payload = build_legacy_settings()
    payload["schema_version"] = SCHEMA_VERSION
    payload["legacy_migrated_at"] = None
    payload["legacy_sources"] = []
    for entry in payload["purposes"].values():
        if isinstance(entry, dict):
            entry["api_key"] = ""
            entry["source"] = "settings"
    payload["asset_library"] = empty_asset_library()
    return payload


def migrate_legacy_model_settings(
    store: ModelSettingsStore,
    *,
    settings: Any = None,
    api_keys_file: Path | str | None = None,
    engine_config_file: Path | str | None = None,
) -> bool:
    """Write model_settings.json from legacy sources if it does not exist yet.

    Returns True when a migration was performed, False when the file already
    exists (idempotent).
    """

    if store.exists():
        return False
    payload = build_legacy_settings(
        settings=settings,
        api_keys_file=api_keys_file,
        engine_config_file=engine_config_file,
    )
    store.write_atomic(payload)
    configured = [
        name for name in PURPOSE_ORDER if str(payload["purposes"].get(name, {}).get("api_key") or "").strip()
    ]
    logger.info(
        "model settings migrated from legacy sources to %s (configured purposes: %s)",
        store.path,
        ", ".join(configured) or "none",
    )
    return True


__all__ = [
    "build_default_settings",
    "build_legacy_settings",
    "migrate_legacy_model_settings",
]
