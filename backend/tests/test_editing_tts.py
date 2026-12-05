"""TTS endpoint: MiMo audio becomes a project media asset and editing asset."""

from __future__ import annotations

import io
import wave
from types import SimpleNamespace

import pytest

from app.models.media_file import MediaFile
from app.models.project import Project
from app.services.tts_service import TTSService, TTSNotConfiguredError


def _wav_bytes(duration_ms: int = 1000, rate: int = 24000) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x00" * int(rate * duration_ms / 1000))
    return buffer.getvalue()


def _fake_settings(**overrides):
    values = {
        "tts_model": "mimo-v2.5-tts",
        "tts_voice": "mimo_default",
        "tts_timeout_seconds": 30,
        "tts_max_chars": 2000,
        "resolved_mimo_api_key": "test-key",
        "resolved_mimo_base_url": "https://example.invalid/v1",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_tts_creates_media_and_editing_asset(
    api_client, project_media, storage, sqlite_factory, monkeypatch
) -> None:
    project_id, _ = project_media
    payload = _wav_bytes(1200)

    def fake_request(self, *, text, voice, style, key, model):
        assert text == "你好，这是一段配音测试。"
        assert voice == "冰糖"
        assert style == "轻快一点"
        assert key == "test-key"
        assert model == "mimo-v2.5-tts"
        return payload

    monkeypatch.setattr(TTSService, "_request_wav", fake_request)

    response = api_client.post(
        f"/api/projects/{project_id}/editing/tts",
        json={
            "text": "你好，这是一段配音测试。",
            "voice": "冰糖",
            "style": "轻快一点",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["duration_ms"] == 1200
    assert body["voice"] == "冰糖"
    assert body["model"] == "mimo-v2.5-tts"
    assert body["file_name"].startswith("配音-")

    with sqlite_factory() as db:
        media = db.get(MediaFile, body["media_id"])
        assert media is not None
        assert media.file_type == "audio"
        assert media.file_path.startswith("assets/audio/")
    assert (storage.project_dir(project_id) / media.file_path).is_file()

    editing = api_client.get(f"/api/projects/{project_id}/editing")
    assert editing.status_code == 200
    assets = editing.json()["assets"]
    generated = next(
        asset for asset in assets if asset["media_id"] == body["media_id"]
    )
    assert generated["type"] == "audio"
    # The editing bootstrap may probe the file with ffprobe; either result is
    # valid for this asset (the TTS response already carries the WAV duration).
    assert generated["duration_ms"] in (None, 1200)


def test_tts_without_mimo_key_is_rejected(
    sqlite_factory, project_media, storage
) -> None:
    project_id, _ = project_media
    service = TTSService(
        settings=_fake_settings(resolved_mimo_api_key=""),
        storage=storage,
    )
    with sqlite_factory() as db:
        project_row = db.get(Project, project_id)
        with pytest.raises(TTSNotConfiguredError):
            service.synthesize(
                db,
                project_row,
                text="你好",
                voice="冰糖",
            )