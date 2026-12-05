"""Text-to-speech via Xiaomi MiMo (``mimo-v2.5-tts``).

The editing workbench asks for a voice-over for a text item. We synthesize a
WAV, persist it as a normal project audio asset (so the existing media stream,
preview, timeline and renderer all work unchanged), and let the frontend place
an audio clip at the text item's start.
"""

from __future__ import annotations

import base64
import io
import logging
import re
import wave
from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.models.media_file import MediaFile
from app.models.project import Project
from app.storage.local import LocalStorageService

logger = logging.getLogger(__name__)


class TTSServiceError(Exception):
    """Upstream TTS failure; the route maps this to HTTP 502."""

    http_status = 502


class TTSNotConfiguredError(TTSServiceError):
    """No MiMo key is available; the route maps this to HTTP 503."""

    http_status = 503


class TTSValidationError(TTSServiceError):
    """Caller supplied text is outside the TTS limits (HTTP 422)."""

    http_status = 422


@dataclass(frozen=True)
class TTSResult:
    media_id: str
    file_name: str
    duration_ms: int
    size_bytes: int
    voice: str
    model: str


class TTSService:
    def __init__(self, *, settings: Any, storage: LocalStorageService) -> None:
        self.settings = settings
        self.storage = storage

    def synthesize(
        self,
        db: Session,
        project: Project,
        *,
        text: str,
        voice: str | None = None,
        style: str | None = None,
    ) -> TTSResult:
        text = text.strip()
        if not text:
            raise TTSValidationError("要朗读的文字不能为空")
        max_chars = int(getattr(self.settings, "tts_max_chars", 2000))
        if len(text) > max_chars:
            raise TTSValidationError(f"文字太长，单次最多 {max_chars} 个字")

        key = str(getattr(self.settings, "resolved_mimo_api_key", "") or "")
        if not key:
            raise TTSNotConfiguredError(
                "未配置 MiMo API key，请检查 analysis_engine/api_keys.json 的 mimo.api_key"
            )

        model = str(getattr(self.settings, "tts_model", "mimo-v2.5-tts"))
        voice_id = (voice or str(getattr(self.settings, "tts_voice", "mimo_default"))).strip()
        voice_id = voice_id or "mimo_default"
        style_text = style.strip() if style else None

        audio_bytes = self._request_wav(
            text=text,
            voice=voice_id,
            style=style_text,
            key=key,
            model=model,
        )
        duration_ms = _wav_duration_ms(audio_bytes)

        snippet = re.sub(r"\s+", " ", text).strip()[:20] or "配音"
        stored = self.storage.save_generated_audio(
            project.id,
            audio_bytes,
            file_name=f"配音-{snippet}.wav",
        )

        media = MediaFile(
            project_id=project.id,
            file_name=stored.file_name,
            file_path=stored.relative_path,
            file_type="audio",
            file_size=stored.size,
        )
        try:
            db.add(media)
            db.commit()
            db.refresh(media)
        except Exception:
            db.rollback()
            self.storage.remove_relative_file(project.id, stored.relative_path)
            logger.exception("Failed to persist generated TTS media")
            raise

        return TTSResult(
            media_id=media.id,
            file_name=media.file_name,
            duration_ms=duration_ms,
            size_bytes=stored.size,
            voice=voice_id,
            model=model,
        )

    def _request_wav(
        self,
        *,
        text: str,
        voice: str,
        style: str | None,
        key: str,
        model: str,
    ) -> bytes:
        messages: list[dict[str, str]] = []
        if style:
            messages.append({"role": "user", "content": style})
        # MiMo requires the target text to be in the assistant message.
        messages.append({"role": "assistant", "content": text})
        payload = {
            "model": model,
            "messages": messages,
            "audio": {"format": "wav", "voice": voice},
        }
        base_url = str(
            getattr(self.settings, "resolved_mimo_base_url", "")
            or "https://api.xiaomimimo.com/v1"
        ).rstrip("/")
        timeout = int(getattr(self.settings, "tts_timeout_seconds", 120))
        try:
            with httpx.Client(timeout=timeout) as client:
                response = client.post(
                    f"{base_url}/chat/completions",
                    json=payload,
                    headers={"api-key": key, "Content-Type": "application/json"},
                )
        except httpx.HTTPError as exc:
            logger.warning("MiMo TTS request failed: %s", type(exc).__name__)
            raise TTSServiceError("语音合成服务连接失败，请稍后重试") from exc

        if response.status_code != 200:
            logger.warning("MiMo TTS returned HTTP %s", response.status_code)
            raise TTSServiceError(
                f"语音合成失败（HTTP {response.status_code}），请稍后重试"
            )

        try:
            data = response.json()
            audio_data = data["choices"][0]["message"]["audio"]["data"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            logger.warning("MiMo TTS returned an unexpected payload")
            raise TTSServiceError("语音合成返回格式不符合预期") from exc
        if not isinstance(audio_data, str) or not audio_data:
            raise TTSServiceError("语音合成没有返回音频")
        try:
            audio_bytes = base64.b64decode(audio_data)
        except (ValueError, TypeError) as exc:
            raise TTSServiceError("语音合成返回的音频无法解码") from exc
        return audio_bytes


def _wav_duration_ms(audio_bytes: bytes) -> int:
    if len(audio_bytes) < 12 or audio_bytes[:4] != b"RIFF" or audio_bytes[8:12] != b"WAVE":
        raise TTSServiceError("语音合成返回的不是 WAV 音频")
    try:
        with wave.open(io.BytesIO(audio_bytes), "rb") as handle:
            frames = handle.getnframes()
            rate = handle.getframerate()
    except (wave.Error, EOFError, OSError) as exc:
        raise TTSServiceError("语音合成返回的 WAV 无法解析") from exc
    if rate <= 0 or frames <= 0:
        raise TTSServiceError("语音合成返回的音频是空的")
    return max(1, int(round(frames / rate * 1000)))


__all__ = [
    "TTSResult",
    "TTSService",
    "TTSServiceError",
    "TTSNotConfiguredError",
    "TTSValidationError",
]