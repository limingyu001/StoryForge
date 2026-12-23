"""Text-to-speech via Xiaomi MiMo (``mimo-v2.5-tts``) through the model gateway.

The editing workbench asks for a voice-over for a text item. We synthesize a
WAV, persist it as a normal project audio asset (so the existing media stream,
preview, timeline and renderer all work unchanged), and let the frontend place
an audio clip at the text item's start.

The HTTP call itself (endpoint resolution, ``api-key`` header, ``audio`` field,
retry and capability clamping) lives in ``model_gateway``; this module keeps
the business contract: text validation, WAV parsing, MediaFile persistence and
the error types that the API / agent routes already map (503 / 502 / 422).
"""

from __future__ import annotations

import io
import logging
import re
import wave
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.models.media_file import MediaFile
from app.models.project import Project
from app.storage.local import LocalStorageService
from app.services.vector_cache import invalidate_project
from model_gateway import ModelGatewayError, ModelNotConfiguredError, Purpose

logger = logging.getLogger(__name__)

DEFAULT_TTS_MODEL = "mimo-v2.5-tts"
DEFAULT_TTS_VOICE = "mimo_default"
FALLBACK_MAX_CHARS = 2000
#: Shown whenever the gateway reports the TTS purpose is not configured.
_NOT_CONFIGURED_MESSAGE = (
    "未配置「TTS」模型的 API Key：请在「设置 → 模型服务」填写后重试"
)


class TTSServiceError(Exception):
    """Upstream TTS failure; the route maps this to HTTP 502."""

    http_status = 502


class TTSNotConfiguredError(TTSServiceError):
    """No TTS key is available; the route maps this to HTTP 503."""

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


def _gateway_if_configured() -> Any | None:
    """Return the already-configured gateway, or None.

    Deliberately does NOT call ``ensure_model_gateway()``: reading the limit
    from the settings file must never trigger the first-start legacy migration
    (and in unit tests there is no configured store at all).
    """

    try:
        from model_gateway import get_gateway, get_store

        get_store()  # raises RuntimeError when no store was configured
        return get_gateway()
    except Exception:  # noqa: BLE001 - "not wired yet" is a normal state here
        return None


def _gateway_for_call() -> Any:
    """The gateway used for the real synthesis call (configures it if needed)."""

    from app.api.deps import get_model_gateway

    return get_model_gateway()


def _not_configured_message(error: ModelGatewayError | None = None) -> str:
    """Keep the settings-panel entry in the message the UI shows."""

    message = str(getattr(error, "message", "") or error or "").strip()
    if message and "设置 → 模型服务" in message:
        return message
    if message:
        return f"{_NOT_CONFIGURED_MESSAGE}（{message}）"
    return _NOT_CONFIGURED_MESSAGE


class TTSService:
    def __init__(self, *, settings: Any, storage: LocalStorageService) -> None:
        self.settings = settings
        self.storage = storage

    # --- gateway introspection (kept out of ``synthesize`` for mocking) ---

    def _describe_tts(self) -> dict[str, Any]:
        """``gateway.describe("tts")`` or ``{}`` when the gateway is unavailable."""

        gateway = _gateway_if_configured()
        if gateway is None:
            return {}
        try:
            payload = gateway.describe("tts")
        except Exception:  # noqa: BLE001 - introspection must never fail the call
            logger.debug("TTS gateway describe failed", exc_info=True)
            return {}
        return payload if isinstance(payload, dict) else {}

    @staticmethod
    def _max_chars(described: dict[str, Any], settings: Any) -> int:
        params = described.get("params")
        if isinstance(params, dict):
            value = params.get("max_chars")
            if value:
                try:
                    return max(1, int(value))
                except (TypeError, ValueError):
                    pass
        try:
            return max(1, int(getattr(settings, "tts_max_chars", FALLBACK_MAX_CHARS)))
        except (TypeError, ValueError):
            return FALLBACK_MAX_CHARS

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

        described = self._describe_tts()
        max_chars = self._max_chars(described, self.settings)
        if len(text) > max_chars:
            raise TTSValidationError(f"文字太长，单次最多 {max_chars} 个字")

        # Key check: the gateway store is the source of truth. The legacy
        # Settings value only keeps pre-migration call sites (and tests that
        # monkeypatch _request_wav with a SimpleNamespace settings object) able
        # to proceed; the real call always goes through the gateway.
        key = str(getattr(self.settings, "resolved_mimo_api_key", "") or "")
        gateway_ready = (
            described.get("configured") is True and described.get("api_key_set") is True
        )
        if not gateway_ready and not key:
            raise TTSNotConfiguredError(_NOT_CONFIGURED_MESSAGE)

        params = described.get("params")
        params = params if isinstance(params, dict) else {}
        model = str(
            described.get("model")
            or getattr(self.settings, "tts_model", "")
            or DEFAULT_TTS_MODEL
        )
        default_voice = str(
            params.get("voice")
            or getattr(self.settings, "tts_voice", "")
            or DEFAULT_TTS_VOICE
        )
        voice_id = (voice or default_voice).strip() or DEFAULT_TTS_VOICE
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
            invalidate_project(project.id)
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
        """Delegate one synthesis to the model gateway.

        ``key`` / ``model`` are kept for signature compatibility (tests
        monkeypatch this method and assert on them); the gateway resolves the
        real endpoint, key and model from storage/model_settings.json.
        """

        try:
            gateway = _gateway_for_call()
        except Exception as exc:  # noqa: BLE001
            logger.warning("TTS gateway is unavailable: %s", type(exc).__name__)
            raise TTSServiceError("语音合成服务未就绪，请稍后重试") from exc
        try:
            audio_bytes = gateway.synthesize(
                text=text,
                voice=voice,
                style=style,
                purpose=Purpose.TTS,
            )
        except ModelNotConfiguredError as exc:
            logger.info("TTS model is not configured: %s", exc.code)
            raise TTSNotConfiguredError(_not_configured_message(exc)) from exc
        except ModelGatewayError as exc:
            logger.warning("TTS gateway call failed: %s", exc.code)
            raise TTSServiceError(f"语音合成失败：{exc.message}") from exc
        if not audio_bytes:
            raise TTSServiceError("语音合成没有返回音频")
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
