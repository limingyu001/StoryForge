"""Settings store, one-time legacy migration and no-fallback resolution."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from model_gateway import (
    ModelNotConfiguredError,
    ModelSettingsStore,
    build_legacy_settings,
    describe_all,
    migrate_legacy_model_settings,
    resolve,
)
from model_gateway.settings_store import normalize_base_url


def _legacy_files(tmp_path):
    api_keys = tmp_path / "api_keys.json"
    api_keys.write_text(
        json.dumps(
            {
                "dashscope": {"api_key": "sk-dash-legacy-key"},
                "mimo": {"api_key": "sk-mimo-legacy-key", "base_url": "https://api.xiaomimimo.com/v1"},
            }
        ),
        encoding="utf-8",
    )
    engine_config = tmp_path / "config.json"
    engine_config.write_text(
        json.dumps(
            {
                "visual": {
                    "dashscope_model": "qwen3.8-flash",
                    "model_temperature": 0,
                    "model_max_retries": 3,
                    "model_retry_backoff_ms": 1000,
                    "describe_concurrency": 4,
                    "segment_concurrency": 3,
                    "describe_batch_size": 4,
                    "describe_layout": "separate",
                    "model_frame_max_width": 960,
                    "model_frame_jpeg_quality": 4,
                },
                "speech": {
                    "endpoint": "https://api.xiaomimimo.com/v1/chat/completions",
                    "model": "mimo-v2.5-asr",
                    "language": "auto",
                    "payload_style": "data_uri",
                    "timeout_s": 120,
                    "max_retries": 3,
                    "concurrency": 3,
                    "max_base64_bytes": 9500000,
                },
                "aggregation": {"model": "qwen3.8-flash", "temperature": 0.2, "max_tokens": 8192},
            }
        ),
        encoding="utf-8",
    )
    settings = SimpleNamespace(
        agent_base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        agent_director_model="qwen3.8-flash",
        agent_editor_model="qwen3.8-flash",
        agent_director_temperature=0.7,
        agent_editor_temperature=0.2,
        agent_llm_timeout_seconds=120,
        agent_max_output_tokens=4096,
        resolved_agent_api_key="",
        embedding_provider="dashscope",
        embedding_base_url="",
        embedding_model="qwen3.7-text-embedding-flash",
        embedding_dim=1024,
        embedding_batch_size=16,
        embedding_region="beijing",
        embedding_instruct="",
        embedding_api_key="",
        mimo_base_url="",
        resolved_mimo_api_key="",
        tts_model="mimo-v2.5-tts",
        tts_voice="mimo_default",
        tts_timeout_seconds=120,
        tts_max_chars=2000,
    )
    return settings, api_keys, engine_config


def test_first_start_migration_maps_every_purpose(tmp_path) -> None:
    settings, api_keys, engine_config = _legacy_files(tmp_path)
    store = ModelSettingsStore(tmp_path / "storage" / "model_settings.json")

    migrated = migrate_legacy_model_settings(
        store, settings=settings, api_keys_file=api_keys, engine_config_file=engine_config
    )
    assert migrated is True
    payload = store.load()
    purposes = payload["purposes"]

    assert payload["legacy_migrated_at"]
    assert purposes["director"]["api_key"] == "sk-dash-legacy-key"
    assert purposes["director"]["params"]["temperature"] == 0.7
    assert purposes["editor"]["params"]["temperature"] == 0.2
    assert purposes["vision"]["model"] == "qwen3.8-flash"
    assert purposes["vision"]["params"]["model_frame_max_width"] == 960
    assert purposes["vision"]["params"]["max_output_tokens"] == 8192
    assert purposes["embedding"]["api_key"] == "sk-dash-legacy-key"
    assert purposes["embedding"]["params"]["embedding_dim"] == 1024
    assert purposes["embedding"]["protocol"] == "dashscope_native"
    assert purposes["asr"]["base_url"] == "https://api.xiaomimimo.com/v1"
    assert purposes["asr"]["model"] == "mimo-v2.5-asr"
    assert purposes["asr"]["api_key"] == "sk-mimo-legacy-key"
    assert purposes["tts"]["model"] == "mimo-v2.5-tts"
    # speech.endpoint is retired: the URL is derived from base_url + /chat/completions
    assert "endpoint" not in purposes["asr"]["params"]
    assert purposes["asr"]["base_url"].rstrip("/") + "/chat/completions" == (
        "https://api.xiaomimimo.com/v1/chat/completions"
    )


def test_migration_is_idempotent_and_preserves_existing_file(tmp_path) -> None:
    settings, api_keys, engine_config = _legacy_files(tmp_path)
    store = ModelSettingsStore(tmp_path / "model_settings.json")
    assert migrate_legacy_model_settings(
        store, settings=settings, api_keys_file=api_keys, engine_config_file=engine_config
    )
    store.save_purpose("director", {"provider": "openai", "base_url": "https://x/v1", "model": "gpt-4o", "api_key": ""})
    again = migrate_legacy_model_settings(
        store, settings=settings, api_keys_file=api_keys, engine_config_file=engine_config
    )
    assert again is False
    assert store.purpose("director")["provider"] == "openai"


def test_placeholder_keys_are_treated_as_empty(tmp_path) -> None:
    api_keys = tmp_path / "api_keys.json"
    api_keys.write_text(
        json.dumps({"dashscope": {"api_key": "REPLACE_ME"}, "mimo": {"api_key": "REPLACE_ME"}}),
        encoding="utf-8",
    )
    payload = build_legacy_settings(api_keys_file=api_keys)
    assert payload["purposes"]["director"]["api_key"] == ""
    assert payload["purposes"]["tts"]["api_key"] == ""


def test_after_migration_legacy_sources_are_never_read(tmp_path) -> None:
    """Deleting api_keys.json must not affect resolution: JSON is the only source."""

    settings, api_keys, engine_config = _legacy_files(tmp_path)
    store = ModelSettingsStore(tmp_path / "model_settings.json")
    migrate_legacy_model_settings(
        store, settings=settings, api_keys_file=api_keys, engine_config_file=engine_config
    )
    api_keys.unlink()
    engine_config.unlink()
    endpoint = resolve("director", store)
    assert endpoint.base_url == "https://dashscope.aliyuncs.com/compatible-mode/v1"
    assert endpoint.api_key == "sk-dash-legacy-key"
    assert endpoint.capability.known is True


def test_cleared_key_is_unconfigured_and_never_falls_back(tmp_path) -> None:
    settings, api_keys, engine_config = _legacy_files(tmp_path)
    store = ModelSettingsStore(tmp_path / "model_settings.json")
    migrate_legacy_model_settings(
        store, settings=settings, api_keys_file=api_keys, engine_config_file=engine_config
    )
    entry = store.purpose("director")
    entry["api_key"] = ""
    store.save_purpose("director", entry)
    with pytest.raises(ModelNotConfiguredError) as error:
        resolve("director", store)
    assert "导演" in error.value.message
    # The legacy files still exist, yet nothing falls back to them.
    assert api_keys.is_file()


def test_hot_reload_picks_up_changes(tmp_path) -> None:
    store = ModelSettingsStore(tmp_path / "model_settings.json")
    store.write_atomic(
        {"purposes": {"director": {"provider": "dashscope", "base_url": "https://a/v1", "model": "m1", "api_key": "k1"}}}
    )
    assert resolve("director", store).model == "m1"
    store.replace_purposes(
        {"director": {"provider": "dashscope", "base_url": "https://a/v1", "model": "m2", "api_key": "k1"}}
    )
    assert resolve("director", store).model == "m2"


def test_describe_all_masks_keys(tmp_path) -> None:
    store = ModelSettingsStore(tmp_path / "model_settings.json")
    store.write_atomic(
        {"purposes": {"tts": {"provider": "xiaomimimo", "base_url": "https://api.xiaomimimo.com/v1",
                              "model": "mimo-v2.5-tts", "api_key": "sk-supersecret-abcdef1234"}}}
    )
    payload = describe_all(store)
    raw = json.dumps(payload, ensure_ascii=False)
    assert "sk-supersecret-abcdef1234" not in raw
    tts = next(item for item in payload["purposes"] if item["purpose"] == "tts")
    assert tts["api_key_set"] is True
    assert tts["api_key_masked"] == "sk-...1234"


def test_normalize_base_url_strips_trailing_slash() -> None:
    assert normalize_base_url(" https://x/v1/ ") == "https://x/v1"
    assert normalize_base_url(None) == ""
