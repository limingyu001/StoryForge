"""HTTP API for model settings: masking, saving, validation and probing."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from model_gateway import MockTransport
from model_gateway.transport import TransportResponse


@pytest.fixture
def settings_env(monkeypatch, tmp_path):
    """Point the gateway at a throwaway settings file and an in-memory transport."""

    from app.core.model_gateway_runtime import ensure_model_gateway, reset_model_gateway_for_tests
    from app.core.config import get_settings

    path = tmp_path / "model_settings.json"
    # Write an empty file first: this skips the one-time legacy migration so
    # the developer's real .env / api_keys.json never leaks into the test.
    path.write_text(json.dumps({"schema_version": 1, "purposes": {}}), encoding="utf-8")
    monkeypatch.setenv("MODEL_SETTINGS_FILE", str(path))
    get_settings.cache_clear()
    reset_model_gateway_for_tests()

    gateway = ensure_model_gateway()

    def handler(url, headers, payload):
        if "embeddings" in url:
            return {"data": [{"index": 0, "embedding": [0.1] * 1024}]}
        if payload.get("messages", [{}])[0].get("content") == "回复 OK":
            return {
                "model": payload["model"],
                "choices": [{"message": {"content": "OK"}, "finish_reason": "stop"}],
            }
        return {
            "model": payload.get("model", "m"),
            "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
        }

    gateway._transport = MockTransport(handler)
    yield path, gateway
    reset_model_gateway_for_tests()
    get_settings.cache_clear()


def test_get_returns_all_purposes_and_never_the_raw_key(settings_env, api_client) -> None:
    path, _gateway = settings_env
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "purposes": {
                    "director": {
                        "provider": "dashscope",
                        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
                        "model": "qwen3.8-flash",
                        "api_key": "sk-real-secret-abcd9999",
                        "params": {"temperature": 0.7},
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    response = api_client.get("/api/settings/models")
    assert response.status_code == 200, response.text
    body = response.json()
    assert "sk-real-secret-abcd9999" not in json.dumps(body)
    names = [item["purpose"] for item in body["purposes"]]
    assert names == ["director", "editor", "vision", "embedding", "asr", "tts"]
    director = next(item for item in body["purposes"] if item["purpose"] == "director")
    assert director["api_key_set"] is True
    assert director["api_key_masked"] == "sk-...9999"
    assert director["capability_known"] is True
    assert director["description"]


def test_put_saves_without_touching_key_and_masks(settings_env, api_client) -> None:
    path, _gateway = settings_env
    path.write_text(
        json.dumps({"purposes": {"vision": {"provider": "dashscope", "base_url": "https://a/v1",
                                             "model": "qwen3.8-flash", "api_key": "sk-old-key-1111"}}}),
        encoding="utf-8",
    )
    response = api_client.put(
        "/api/settings/models",
        json={"purposes": [{"purpose": "vision", "model": "qwen3.8-max", "params": {"temperature": 0}}]},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    vision = next(item for item in body["purposes"] if item["purpose"] == "vision")
    assert vision["model"] == "qwen3.8-max"
    assert vision["api_key_set"] is True
    assert "sk-old-key-1111" not in json.dumps(body)
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored["purposes"]["vision"]["api_key"] == "sk-old-key-1111"


def test_put_clear_api_key_marks_unconfigured(settings_env, api_client) -> None:
    path, _gateway = settings_env
    path.write_text(
        json.dumps({"purposes": {"tts": {"provider": "xiaomimimo", "base_url": "https://api.xiaomimimo.com/v1",
                                          "model": "mimo-v2.5-tts", "api_key": "sk-tts-key-2222"}}}),
        encoding="utf-8",
    )
    response = api_client.put(
        "/api/settings/models",
        json={"purposes": [{"purpose": "tts", "clear_api_key": True}]},
    )
    assert response.status_code == 200, response.text
    tts = next(item for item in response.json()["purposes"] if item["purpose"] == "tts")
    assert tts["api_key_set"] is False
    assert tts["api_key_masked"] is None


def test_put_rejects_embedding_dim_change(settings_env, api_client) -> None:
    _path, _gateway = settings_env
    response = api_client.put(
        "/api/settings/models",
        json={"purposes": [{"purpose": "embedding", "model": "text-embedding-3-small",
                             "params": {"embedding_dim": 1536}}]},
    )
    assert response.status_code == 422
    assert "1024" in response.text


def test_put_rejects_invalid_base_url(settings_env, api_client) -> None:
    _path, _gateway = settings_env
    response = api_client.put(
        "/api/settings/models",
        json={"purposes": [{"purpose": "editor", "model": "x", "base_url": "dashscope.aliyuncs.com/v1"}]},
    )
    assert response.status_code == 422


def test_test_endpoint_probes_with_draft_and_does_not_save(settings_env, api_client) -> None:
    path, _gateway = settings_env
    response = api_client.post(
        "/api/settings/models/test",
        json={
            "purpose": "director",
            "provider": "dashscope",
            "base_url": "https://dashscope.example/v1",
            "model": "qwen3.8-flash",
            "api_key": "sk-draft-key-3333",
            "params": {"max_output_tokens": 99999},
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["kind"] == "chat"
    assert body["echo_model"] == "qwen3.8-flash"
    # probing must not persist the draft
    assert json.loads(path.read_text(encoding="utf-8"))["purposes"] == {}
    assert any(item["field"] == "max_output_tokens" for item in body["clamped"])


def test_test_endpoint_reports_missing_key_without_network(settings_env, api_client) -> None:
    _path, _gateway = settings_env
    response = api_client.post(
        "/api/settings/models/test",
        json={"purpose": "asr", "provider": "xiaomimimo",
              "base_url": "https://api.xiaomimimo.com/v1", "model": "mimo-v2.5-asr"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["error"]["code"] == "MODEL_NOT_CONFIGURED"


def test_catalog_lists_presets(settings_env, api_client) -> None:
    response = api_client.get("/api/settings/models/catalog")
    assert response.status_code == 200
    body = response.json()
    ids = [item["id"] for item in body["providers"]]
    assert "dashscope" in ids and "openai" in ids and "xiaomimimo" in ids
    assert body["embedding_dim_locked"] == 1024
    assert body["unknown_capability"]["known"] is False


def test_capability_unknown_warning_is_returned(settings_env, api_client) -> None:
    path, _gateway = settings_env
    path.write_text(
        json.dumps({"purposes": {"editor": {"provider": "custom", "base_url": "https://x/v1",
                                             "model": "brand-new-model", "api_key": "sk-1234567890"}}}),
        encoding="utf-8",
    )
    body = api_client.get("/api/settings/models").json()
    editor = next(item for item in body["purposes"] if item["purpose"] == "editor")
    assert editor["capability_known"] is False
    assert any("保守默认" in warning for warning in editor["warnings"])
