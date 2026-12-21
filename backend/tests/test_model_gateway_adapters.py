"""Gateway adapters and clamping behaviour against an in-memory transport."""

from __future__ import annotations

import json

import pytest

from model_gateway import Gateway, MockTransport, ModelSettingsStore
from model_gateway.errors import ModelAuthError, ModelNotConfiguredError
from model_gateway.purposes import Purpose
from model_gateway.transport import TransportResponse


def _store(tmp_path, purposes: dict) -> ModelSettingsStore:
    store = ModelSettingsStore(tmp_path / "model_settings.json")
    store.write_atomic({"schema_version": 1, "purposes": purposes})
    return store


def _chat_reply(content: str = '{"action":"done"}', model: str = "test-model") -> dict:
    return {
        "model": model,
        "choices": [
            {"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }


def _capture(response_factory):
    """Transport that records requests and returns responses in order."""

    calls = []

    def handler(url, headers, payload):
        calls.append({"url": url, "headers": headers, "payload": payload})
        return response_factory(len(calls), payload)

    return MockTransport(handler), calls


def test_director_chat_sends_bearer_and_clamps_max_tokens(tmp_path) -> None:
    store = _store(
        tmp_path,
        {
            "director": {
                "provider": "dashscope",
                "base_url": "https://dashscope.example/v1",
                "api_key": "sk-test-key-12345678",
                "model": "qwen3.8-flash",
                "params": {"temperature": 0.7, "max_output_tokens": 99999},
            }
        },
    )
    transport, calls = _capture(lambda n, payload: _chat_reply())
    gateway = Gateway(store, transport)

    result = gateway.chat(
        Purpose.DIRECTOR,
        messages=[{"role": "user", "content": "hi"}],
        temperature=5.0,
        max_output_tokens=99999,
    )

    assert result.content == '{"action":"done"}'
    call = calls[0]
    assert call["url"] == "https://dashscope.example/v1/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer sk-test-key-12345678"
    body = call["payload"]
    assert body["model"] == "qwen3.8-flash"
    assert body["max_tokens"] == 8192  # clamped to the model cap
    assert body["temperature"] == 2.0  # clamped to the model range
    assert body["enable_thinking"] is False
    reasons = {record.reason for record in result.clamped}
    assert "model_max_output" in reasons and "above_model_max" in reasons


def test_json_schema_degrades_to_json_object_on_400(tmp_path) -> None:
    store = _store(
        tmp_path,
        {
            "director": {
                "provider": "dashscope",
                "base_url": "https://dashscope.example/v1",
                "api_key": "sk-1234567890",
                "model": "qwen3.8-flash",
            }
        },
    )

    def handler(url, headers, payload):
        fmt = payload.get("response_format")
        if fmt and fmt.get("type") == "json_schema":
            return TransportResponse(status_code=400, text=json.dumps({"error": "json_schema unsupported"}))
        return TransportResponse(status_code=200, text=json.dumps(_chat_reply()))

    transport = MockTransport(handler)
    gateway = Gateway(store, transport)

    result = gateway.chat(
        Purpose.DIRECTOR,
        messages=[{"role": "user", "content": "hi"}],
        response_format="json_schema",
        schema={"type": "json_schema", "json_schema": {"name": "d", "schema": {}}},
    )
    assert result.content
    assert transport.calls[0]["payload"]["response_format"]["type"] == "json_schema"
    assert transport.calls[1]["payload"]["response_format"]["type"] == "json_object"


def test_vision_sends_base64_data_uri(tmp_path) -> None:
    store = _store(
        tmp_path,
        {
            "vision": {
                "provider": "dashscope",
                "base_url": "https://dashscope.example/v1",
                "api_key": "sk-1234567890",
                "model": "qwen3.8-flash",
            }
        },
    )
    image = tmp_path / "frame.jpg"
    image.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 64)
    transport, calls = _capture(lambda n, payload: _chat_reply("a frame"))

    gateway = Gateway(store, transport)
    result = gateway.vision(images=[image], prompt="describe")

    assert result.content == "a frame"
    content = calls[0]["payload"]["messages"][0]["content"]
    image_parts = [part for part in content if part.get("type") == "image_url"]
    assert len(image_parts) == 1
    url = image_parts[0]["image_url"]["url"]
    assert url.startswith("data:image/jpeg;base64,")
    assert "file://" not in json.dumps(calls[0]["payload"])


def test_vision_labeled_batch_keeps_order_and_encodes_every_image(tmp_path) -> None:
    from model_gateway.vision_messages import vision_messages

    store = _store(
        tmp_path,
        {
            "vision": {
                "provider": "dashscope",
                "base_url": "https://dashscope.example/v1",
                "api_key": "sk-1234567890",
                "model": "qwen3.8-flash",
            }
        },
    )
    first = tmp_path / "a.jpg"
    second = tmp_path / "b.jpg"
    first.write_bytes(b"\xff\xd8\xff\xe0" + b"1" * 32)
    second.write_bytes(b"\xff\xd8\xff\xe0" + b"2" * 32)
    transport, calls = _capture(lambda n, payload: _chat_reply("ok"))
    gateway = Gateway(store, transport)

    messages = vision_messages(
        [
            ("text", "帧 f1："),
            ("image", first),
            ("text", "帧 f2："),
            ("image", second),
        ]
    )
    gateway.chat(Purpose.VISION, messages=messages)

    content = calls[0]["payload"]["messages"][0]["content"]
    kinds = [part["type"] for part in content]
    assert kinds == ["text", "image_url", "text", "image_url"]
    assert content[0]["text"] == "帧 f1："


def test_unknown_model_capability_is_warned_and_used(tmp_path) -> None:
    store = _store(
        tmp_path,
        {
            "director": {
                "provider": "custom",
                "base_url": "https://gateway.example/v1",
                "api_key": "sk-1234567890",
                "model": "brand-new-model",
                "params": {"temperature": 1.5},
            }
        },
    )
    transport, calls = _capture(lambda n, payload: _chat_reply())
    gateway = Gateway(store, transport)
    result = gateway.chat(Purpose.DIRECTOR, messages=[{"role": "user", "content": "hi"}])

    assert result.meta and any("未知" in warning for warning in result.meta.warnings)
    assert calls[0]["payload"]["temperature"] == 1.0  # conservative default max
    assert calls[0]["payload"]["max_tokens"] == 4096


def test_missing_key_is_explicit_error(tmp_path) -> None:
    store = _store(
        tmp_path,
        {
            "director": {
                "provider": "dashscope",
                "base_url": "https://dashscope.example/v1",
                "api_key": "",
                "model": "qwen3.8-flash",
            }
        },
    )
    gateway = Gateway(store, MockTransport(lambda *_: _chat_reply()))
    with pytest.raises(ModelNotConfiguredError) as error:
        gateway.chat(Purpose.DIRECTOR, messages=[{"role": "user", "content": "x"}])
    assert "API Key" in error.value.message
    assert "导演" in error.value.message


def test_auth_failure_is_classified(tmp_path) -> None:
    store = _store(
        tmp_path,
        {
            "director": {
                "provider": "dashscope",
                "base_url": "https://dashscope.example/v1",
                "api_key": "sk-1234567890",
                "model": "qwen3.8-flash",
            }
        },
    )
    transport = MockTransport(lambda *_: TransportResponse(status_code=401, text="bad key"))
    gateway = Gateway(store, transport)
    with pytest.raises(ModelAuthError):
        gateway.chat(Purpose.DIRECTOR, messages=[{"role": "user", "content": "x"}])


def test_embedding_openai_protocol_and_dimension_error(tmp_path) -> None:
    store = _store(
        tmp_path,
        {
            "embedding": {
                "provider": "openai",
                "protocol": "openai",
                "base_url": "https://api.example/v1",
                "api_key": "sk-1234567890",
                "model": "text-embedding-3-small",
                "params": {"embedding_dim": 1024, "batch_size": 2},
            }
        },
    )
    vector = [0.1] * 1024
    transport, calls = _capture(
        lambda n, payload: {
            "data": [
                {"index": index, "embedding": vector}
                for index in range(len(payload["input"]))
            ]
        }
    )
    gateway = Gateway(store, transport)
    result = gateway.embed(texts=["a", "b", "c"])
    assert result.dim == 1024
    assert len(result.vectors) == 3
    assert calls[0]["url"].endswith("/embeddings")
    assert calls[0]["payload"]["input"] == ["a", "b"]
    assert "dimensions" in calls[0]["payload"]  # text-embedding-3 supports it

    from model_gateway.errors import EmbeddingDimMismatchError

    wrong = MockTransport(lambda *_: {"data": [{"index": 0, "embedding": [0.1, 0.2]}]})
    with pytest.raises(EmbeddingDimMismatchError):
        Gateway(store, wrong).embed(texts=["a"])


def test_dashscope_native_embedding_drops_text_type_on_400(tmp_path) -> None:
    store = _store(
        tmp_path,
        {
            "embedding": {
                "provider": "dashscope",
                "protocol": "dashscope_native",
                "base_url": "https://dashscope.example",
                "api_key": "sk-1234567890",
                "model": "qwen3.7-text-embedding-flash",
                "params": {"embedding_dim": 1024},
            }
        },
    )
    vector = [0.2] * 1024

    def handler(url, headers, payload):
        if "parameters" in payload:
            return TransportResponse(status_code=400, text="unknown parameter text_type")
        return TransportResponse(
            status_code=200,
            text=json.dumps(
                {"output": {"embeddings": [{"text_index": 0, "embedding": vector}]}}
            ),
        )

    transport = MockTransport(handler)
    result = Gateway(store, transport).embed(texts=["hello"], text_type="document")
    assert result.dim == 1024
    assert "text-embedding" in transport.calls[0]["url"]


def test_asr_payload_style_fallback(tmp_path) -> None:
    store = _store(
        tmp_path,
        {
            "asr": {
                "provider": "xiaomimimo",
                "base_url": "https://api.xiaomimimo.com/v1",
                "api_key": "sk-1234567890",
                "model": "mimo-v2.5-asr",
                "params": {"payload_style": "data_uri"},
            }
        },
    )

    def handler(url, headers, payload):
        data = payload["messages"][0]["content"][0]["input_audio"]["data"]
        if data.startswith("data:audio"):
            return TransportResponse(status_code=400, text="unsupported audio format")
        return TransportResponse(
            status_code=200,
            text=json.dumps(_chat_reply("你好世界")),
        )

    transport = MockTransport(handler)
    text = Gateway(store, transport).transcribe(audio=b"RIFF....")
    assert text == "你好世界"
    assert transport.calls[0]["headers"]["api-key"] == "sk-1234567890"


def test_tts_sends_audio_field_and_decodes_wav(tmp_path) -> None:
    store = _store(
        tmp_path,
        {
            "tts": {
                "provider": "xiaomimimo",
                "base_url": "https://api.xiaomimimo.com/v1",
                "api_key": "sk-1234567890",
                "model": "mimo-v2.5-tts",
            }
        },
    )
    import base64

    wav = b"RIFF" + b"\x00" * 60
    transport, calls = _capture(
        lambda n, payload: _chat_reply("")
        | {"choices": [{"message": {"audio": {"data": base64.b64encode(wav).decode()}}}]}
    )
    audio = Gateway(store, transport).synthesize(text="你好", voice="冰糖")
    assert audio == wav
    body = calls[0]["payload"]
    assert body["audio"]["voice"] == "冰糖"
    assert body["messages"][-1]["role"] == "assistant"
    assert body["messages"][-1]["content"] == "你好"
