"""MiMo TTS adapter: /chat/completions whose reply carries base64 audio."""

from __future__ import annotations

import base64
from typing import Any

from model_gateway.adapters.chat_openai import auth_headers, chat_url
from model_gateway.errors import ModelProtocolError


def build_payload(
    *,
    model: str,
    text: str,
    voice: str | None,
    style: str | None = None,
    audio_format: str = "wav",
) -> dict[str, Any]:
    """MiMo requires the spoken text in an assistant message."""

    messages: list[dict[str, str]] = []
    if style:
        messages.append({"role": "user", "content": style})
    messages.append({"role": "assistant", "content": text})
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "audio": {"format": audio_format or "wav", "voice": voice or "mimo_default"},
    }
    return payload


def parse_audio(payload: Any) -> bytes:
    if not isinstance(payload, dict):
        raise ModelProtocolError("TTS 响应不是 JSON 对象")
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        raise ModelProtocolError("TTS 响应缺少 choices")
    message = choices[0].get("message") if isinstance(choices[0], dict) else {}
    audio = (message or {}).get("audio") or {}
    data = audio.get("data") if isinstance(audio, dict) else None
    if not isinstance(data, str) or not data:
        raise ModelProtocolError("语音合成没有返回音频")
    try:
        return base64.b64decode(data)
    except (ValueError, TypeError) as exc:
        raise ModelProtocolError("语音合成返回的音频无法解码") from exc


__all__ = ["auth_headers", "build_payload", "chat_url", "parse_audio"]
