"""MiMo ASR adapter: /chat/completions with an input_audio part."""

from __future__ import annotations

import base64
from typing import Any

from model_gateway.adapters.chat_openai import auth_headers, chat_url
from model_gateway.errors import ModelProtocolError


def build_payload(
    *,
    model: str,
    audio: bytes,
    language: str | None,
    payload_style: str = "data_uri",
    mime: str = "audio/wav",
) -> dict[str, Any]:
    encoded = base64.b64encode(audio).decode("ascii")
    if payload_style == "raw_base64":
        audio_part: dict[str, Any] = {"data": encoded, "format": "wav"}
    else:
        audio_part = {"data": f"data:{mime};base64,{encoded}"}
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "user", "content": [{"type": "input_audio", "input_audio": audio_part}]}
        ],
    }
    if language:
        payload["asr_options"] = {"language": language}
    return payload


def parse_transcript(payload: Any) -> str:
    if not isinstance(payload, dict):
        raise ModelProtocolError("ASR 响应不是 JSON 对象")
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        raise ModelProtocolError("ASR 响应缺少 choices")
    message = choices[0].get("message") if isinstance(choices[0], dict) else {}
    content = (message or {}).get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
            elif isinstance(item, str):
                parts.append(item)
        return "".join(parts).strip()
    if content is None:
        return ""
    return str(content).strip()


__all__ = ["auth_headers", "build_payload", "chat_url", "parse_transcript"]
