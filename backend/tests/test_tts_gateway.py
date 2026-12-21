"""TTSService through the unified model gateway (in-memory transport)."""

from __future__ import annotations

import base64
import io
import json
import wave
from types import SimpleNamespace

import pytest

from model_gateway import MockTransport
from model_gateway.transport import TransportResponse


def _wav_bytes(duration_ms: int = 1000, rate: int = 24000) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x00" * int(rate * duration_ms / 1000))
    return buffer.getvalue()


@pytest.fixture
def tts_gateway(monkeypatch, tmp_path):
    """Gateway bound to a throwaway settings file with an in-memory transport."""

    from app.core.config import get_settings
    from app.core.model_gateway_runtime import (
        ensure_model_gateway,
        reset_model_gateway_for_tests,
    )
    from model_gateway import reset_gateway, reset_store

    path = tmp_path / "model_settings.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "purposes": {
                    "tts": {
                        "provider": "xiaomimimo",
                        "base_url": "https://api.xiaomimimo.com/v1",
                        "api_key": "sk-tts-test-key",
                        "model": "mimo-v2.5-tts",
                        "params": {"voice": "mimo_default", "max_chars": 2000},
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("MODEL_SETTINGS_FILE", str(path))
    get_settings.cache_clear()
    reset_model_gateway_for_tests()
    gateway = ensure_model_gateway()

    state = {"reply": lambda payload: None}

    def handler(url, headers, payload):
        return state["reply"](payload)

    transport = MockTransport(handler)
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


def _audio_reply(wav: bytes):
    def build(payload):
        return {
            "model": payload.get("model", "mimo-v2.5-tts"),
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "audio": {"data": base64.b64encode(wav).decode()},
                    },
                    "finish_reason": "stop",
                }
            ],
        }

    return build


def _service(settings: SimpleNamespace, storage) -> "TTSService":
    from app.services.tts_service import TTSService

    return TTSService(settings=settings, storage=storage)


def test_tts_uses_gateway_api_key_header_audio_field_and_assistant_text(
    tts_gateway, storage
) -> None:
    _path, _gateway, transport, state = tts_gateway
    state["reply"] = _audio_reply(_wav_bytes(500))
    service = _service(
        SimpleNamespace(tts_model="mimo-v2.5-tts", tts_voice="mimo_default"),
        storage,
    )

    audio = service._request_wav(
        text="你好世界", voice="冰糖", style="轻快一点", key="", model="mimo-v2.5-tts"
    )
    assert audio[:4] == b"RIFF"

    call = transport.calls[0]
    assert call["url"] == "https://api.xiaomimimo.com/v1/chat/completions"
    # xiaomimimo uses the api-key header (not Authorization: Bearer).
    assert call["headers"]["api-key"] == "sk-tts-test-key"
    assert "Authorization" not in call["headers"]
    body = call["payload"]
    assert body["model"] == "mimo-v2.5-tts"
    assert body["audio"] == {"format": "wav", "voice": "冰糖"}
    roles = [message["role"] for message in body["messages"]]
    assert roles == ["user", "assistant"]
    assert body["messages"][0]["content"] == "轻快一点"
    assert body["messages"][-1]["content"] == "你好世界"


def test_tts_without_style_sends_text_only_in_assistant_message(
    tts_gateway, storage
) -> None:
    _path, _gateway, transport, state = tts_gateway
    state["reply"] = _audio_reply(_wav_bytes(200))
    service = _service(SimpleNamespace(tts_model="mimo-v2.5-tts"), storage)

    service._request_wav(text="只有文字", voice="mimo_default", style=None, key="", model="")

    body = transport.calls[0]["payload"]
    assert [message["role"] for message in body["messages"]] == ["assistant"]
    assert body["messages"][0]["content"] == "只有文字"


def test_synthesize_goes_through_gateway_and_persists_media(
    tts_gateway, storage, sqlite_factory, project_media
) -> None:
    from app.models.media_file import MediaFile
    from app.models.project import Project

    _path, _gateway, transport, state = tts_gateway
    state["reply"] = _audio_reply(_wav_bytes(1200))
    project_id, _ = project_media
    service = _service(
        SimpleNamespace(
            tts_model="mimo-v2.5-tts",
            tts_voice="mimo_default",
            tts_max_chars=2000,
            resolved_mimo_api_key="",
            resolved_mimo_base_url="https://example.invalid/v1",
        ),
        storage,
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        result = service.synthesize(
            db, project, text="你好，这是一段配音测试。", voice="冰糖", style="轻快一点"
        )
        media = db.get(MediaFile, result.media_id)
        assert media is not None and media.file_type == "audio"
    assert result.duration_ms == 1200
    assert result.model == "mimo-v2.5-tts"
    assert result.voice == "冰糖"
    assert len(transport.calls) == 1


def test_tts_not_configured_maps_to_not_configured_error(
    tts_gateway, storage
) -> None:
    from app.services.tts_service import TTSNotConfiguredError

    path, _gateway, _transport, _state = tts_gateway
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["purposes"]["tts"]["api_key"] = ""
    path.write_text(json.dumps(payload), encoding="utf-8")

    service = _service(
        SimpleNamespace(
            tts_model="mimo-v2.5-tts",
            tts_voice="mimo_default",
            tts_max_chars=2000,
            resolved_mimo_api_key="",
        ),
        storage,
    )
    with pytest.raises(TTSNotConfiguredError) as caught:
        service._request_wav(text="你好", voice="mimo_default", style=None, key="", model="")
    assert "设置 → 模型服务" in str(caught.value)
    assert caught.value.http_status == 503

    # The pre-flight key gate in synthesize() produces the same contract.
    with pytest.raises(TTSNotConfiguredError) as gate_caught:
        service.synthesize(
            None, SimpleNamespace(id="project_" + "a" * 12), text="你好"
        )
    assert "设置 → 模型服务" in str(gate_caught.value)


def test_tts_upstream_error_maps_to_service_error(tts_gateway, storage) -> None:
    from app.services.tts_service import TTSServiceError

    _path, _gateway, _transport, state = tts_gateway
    state["reply"] = lambda payload: TransportResponse(
        status_code=500, text="upstream exploded"
    )
    service = _service(SimpleNamespace(tts_model="mimo-v2.5-tts"), storage)
    with pytest.raises(TTSServiceError) as caught:
        service._request_wav(text="你好", voice="mimo_default", style=None, key="", model="")
    assert not isinstance(caught.value, type(None))
    assert caught.value.http_status == 502
    # The API key must never leak into the error message.
    assert "sk-tts-test-key" not in str(caught.value)


def test_tts_auth_failure_maps_to_service_error(tts_gateway, storage) -> None:
    from app.services.tts_service import TTSServiceError

    _path, _gateway, _transport, state = tts_gateway
    state["reply"] = lambda payload: TransportResponse(status_code=401, text="bad key")
    service = _service(SimpleNamespace(tts_model="mimo-v2.5-tts"), storage)
    with pytest.raises(TTSServiceError):
        service._request_wav(text="你好", voice="mimo_default", style=None, key="", model="")


def test_tts_text_limit_comes_from_gateway_params(tts_gateway, storage) -> None:
    from app.services.tts_service import TTSValidationError

    path, _gateway, _transport, _state = tts_gateway
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["purposes"]["tts"]["params"]["max_chars"] = 5
    path.write_text(json.dumps(payload), encoding="utf-8")

    service = _service(
        SimpleNamespace(
            tts_model="mimo-v2.5-tts",
            tts_voice="mimo_default",
            tts_max_chars=2000,
            resolved_mimo_api_key="sk-legacy",
        ),
        storage,
    )
    with pytest.raises(TTSValidationError) as caught:
        service.synthesize(
            None, SimpleNamespace(id="project_" + "a" * 12), text="这段文字超过五个字"
        )
    assert "5" in str(caught.value)
    assert caught.value.http_status == 422
