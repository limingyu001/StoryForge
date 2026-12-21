"""Embedding through the unified model gateway (in-memory transport)."""

from __future__ import annotations

import json

import pytest

from model_gateway import MockTransport
from model_gateway.transport import TransportResponse

EMBED_SETTINGS = {
    "schema_version": 1,
    "purposes": {
        "embedding": {
            "provider": "dashscope",
            "protocol": "dashscope_native",
            "base_url": "https://dashscope.aliyuncs.com",
            "api_key": "sk-embed-test-key",
            "model": "qwen3.7-text-embedding-flash",
            "params": {"embedding_dim": 1024, "batch_size": 16},
        }
    },
}


@pytest.fixture
def embedding_gateway(monkeypatch, tmp_path):
    """Gateway bound to a throwaway settings file and an in-memory transport."""

    from app.core.config import get_settings
    from app.core.model_gateway_runtime import (
        ensure_model_gateway,
        reset_model_gateway_for_tests,
    )
    from model_gateway import reset_gateway, reset_store

    path = tmp_path / "model_settings.json"
    path.write_text(json.dumps(EMBED_SETTINGS), encoding="utf-8")
    monkeypatch.setenv("MODEL_SETTINGS_FILE", str(path))
    get_settings.cache_clear()
    reset_model_gateway_for_tests()
    gateway = ensure_model_gateway()

    state = {"reply": lambda payload: None}
    transport = MockTransport(lambda url, headers, payload: state["reply"](payload))
    gateway._transport = transport
    try:
        yield path, gateway, transport, state
    finally:
        # Drop the process-wide binding AND the store/gateway singletons: other
        # test modules (e.g. test_editing_tts) must never see this temp file.
        reset_model_gateway_for_tests()
        reset_store()
        reset_gateway()
        get_settings.cache_clear()


def _write_settings(path, purposes: dict) -> None:
    path.write_text(
        json.dumps({"schema_version": 1, "purposes": purposes}, ensure_ascii=False),
        encoding="utf-8",
    )


def _provider(dim: int = 1024) -> "DashScopeEmbeddingProvider":
    from app.services.embedding_service import DashScopeEmbeddingProvider

    return DashScopeEmbeddingProvider(
        model="qwen3.7-text-embedding-flash",
        dim=dim,
        endpoint="https://dashscope.aliyuncs.com/api/v1/services/embeddings/text-embedding/text-embedding",
    )


def _native_reply(vector: list[float]):
    def build(payload):
        texts = payload["input"]["texts"]
        return {
            "output": {
                "embeddings": [
                    {"text_index": index, "embedding": vector}
                    for index in range(len(texts))
                ]
            }
        }

    return build


def _openai_reply(vector: list[float]):
    def build(payload):
        return {
            "data": [
                {"index": index, "embedding": vector}
                for index in range(len(payload["input"]))
            ]
        }

    return build


def test_dashscope_native_drops_text_type_after_400(embedding_gateway) -> None:
    _path, _gateway, transport, state = embedding_gateway
    vector = [0.2] * 1024
    # Snapshot each request body at call time: the gateway reuses and mutates
    # its own body dict for the retry, so the transport record cannot be used.
    seen: list[dict] = []

    def reply(payload):
        seen.append(json.loads(json.dumps(payload)))
        if "parameters" in payload:
            return TransportResponse(status_code=400, text="unknown parameter text_type")
        return _native_reply(vector)(payload)

    state["reply"] = reply
    vectors = _provider().embed(["hello", "world"], "document")

    assert len(vectors) == 2
    assert all(len(vector) == 1024 for vector in vectors)
    assert len(transport.calls) == 2
    first, second = seen[0], seen[1]
    assert transport.calls[0]["url"].endswith("/text-embedding/text-embedding")
    assert transport.calls[0]["headers"]["Authorization"] == "Bearer sk-embed-test-key"
    # First call carried text_type, the retry dropped the parameters block.
    assert first["parameters"]["text_type"] == "document"
    assert first["input"]["texts"] == ["hello", "world"]
    assert "parameters" not in second
    assert second["input"]["texts"] == ["hello", "world"]


def test_openai_protocol_sends_input_list_and_dimensions(embedding_gateway) -> None:
    path, _gateway, transport, state = embedding_gateway
    _write_settings(
        path,
        {
            "embedding": {
                "provider": "openai",
                "protocol": "openai",
                "base_url": "https://api.openai.com/v1",
                "api_key": "sk-openai-embed",
                "model": "text-embedding-3-small",
                "params": {"embedding_dim": 1024, "batch_size": 16},
            }
        },
    )
    state["reply"] = _openai_reply([0.1] * 1024)

    vectors = _provider().embed(["a", "b"], "query")

    assert len(vectors) == 2
    call = transport.calls[0]
    assert call["url"] == "https://api.openai.com/v1/embeddings"
    assert call["headers"]["Authorization"] == "Bearer sk-openai-embed"
    assert call["payload"]["input"] == ["a", "b"]
    assert call["payload"]["dimensions"] == 1024
    assert call["payload"]["model"] == "text-embedding-3-small"


def test_dimension_mismatch_is_reported_as_embedding_error(embedding_gateway) -> None:
    from app.services.embedding_service import EmbeddingError

    _path, _gateway, _transport, state = embedding_gateway
    state["reply"] = _native_reply([0.1, 0.2])  # 2 dims instead of 1024

    with pytest.raises(EmbeddingError) as caught:
        _provider().embed(["维度错误"], "document")
    message = str(caught.value)
    assert "维度不符" in message
    assert "1024" in message
    # The gateway's migration hint is preserved for the settings panel.
    assert "1024" in message


def test_missing_key_message_points_at_the_settings_panel(embedding_gateway) -> None:
    from app.services.embedding_service import EmbeddingError

    path, _gateway, _transport, _state = embedding_gateway
    entry = dict(EMBED_SETTINGS["purposes"]["embedding"])
    entry["api_key"] = ""
    _write_settings(path, {"embedding": entry})

    with pytest.raises(EmbeddingError) as caught:
        _provider().embed(["缺少 key"], "document")
    message = str(caught.value)
    assert "向量" in message
    assert "设置 → 模型服务" in message
    assert "sk-embed-test-key" not in message


def test_upstream_failure_is_reported_as_embedding_error(embedding_gateway) -> None:
    from app.services.embedding_service import EmbeddingError

    _path, _gateway, _transport, state = embedding_gateway
    # 500 is retried by the gateway; a 400 that is not the text_type fallback
    # surfaces immediately. Use 401 to keep the test fast and deterministic.
    state["reply"] = lambda payload: TransportResponse(status_code=401, text="bad key")

    with pytest.raises(EmbeddingError) as caught:
        _provider().embed(["失败"], "document")
    assert "Embedding 请求失败" in str(caught.value)


def test_embedding_service_uses_gateway_provider(embedding_gateway, sqlite_factory) -> None:
    from app.core.config import get_settings
    from app.services.embedding_service import create_embedding_service

    _path, _gateway, _transport, state = embedding_gateway
    vector = [0.3] * 1024
    state["reply"] = _native_reply(vector)

    settings = get_settings()
    service = create_embedding_service(settings, sqlite_factory)
    assert service.model == "qwen3.7-text-embedding-flash"
    assert service.dim == 1024

    result = service.embed_texts(["缓存维度"])
    assert result.api_calls == 1
    assert result.dim == 1024
    assert len(result.vectors[0]) == 1024
    # Normalised by the service (and the provider).
    assert abs(sum(value * value for value in result.vectors[0]) - 1.0) < 1e-6


def test_fake_provider_is_kept(embedding_gateway, sqlite_factory, tmp_path) -> None:
    from app.core.config import Settings
    from app.services.embedding_service import (
        FakeEmbeddingProvider,
        create_embedding_service,
    )

    settings = Settings(
        database_url="sqlite://",
        storage_root=tmp_path / "storage",
        embedding_provider="fake",
        embedding_dim=1024,
    )
    service = create_embedding_service(settings, sqlite_factory)
    assert isinstance(service.provider, FakeEmbeddingProvider)
    assert service.dim == 1024
