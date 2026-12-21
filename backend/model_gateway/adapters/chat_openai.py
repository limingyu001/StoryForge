"""OpenAI-compatible /chat/completions adapter (text + data-URI images)."""

from __future__ import annotations

from typing import Any

from model_gateway.errors import ModelProtocolError
from model_gateway.imaging import build_image_part


def chat_url(base_url: str) -> str:
    return f"{base_url.rstrip('/')}/chat/completions"


def auth_headers(api_key: str, auth_header: str = "bearer") -> dict[str, str]:
    if auth_header == "api-key":
        return {"api-key": api_key} if api_key else {}
    return {"Authorization": f"Bearer {api_key}"} if api_key else {}


def split_messages(messages: list[dict[str, Any]], extra_images: list[Any] | None = None):
    """Return (messages, extra_images). Images stay inline in message content."""

    return list(messages or []), list(extra_images or [])


def build_image_content(
    text: str,
    images: list[Any] | None,
    capability: Any,
) -> list[dict[str, Any]]:
    """Build the OpenAI content array: text + one image_url part per image."""

    content: list[dict[str, Any]] = []
    if text:
        content.append({"type": "text", "text": text})
    for source in images or []:
        content.append(
            build_image_part(
                source,
                max_edge_px=int(capability.image_max_edge_px or 0),
                max_bytes=int(capability.image_max_bytes or 0),
            )
        )
    return content


def build_body(
    *,
    model: str,
    messages: list[dict[str, Any]],
    temperature: float | None,
    top_p: float | None,
    max_output_tokens: int,
    max_tokens_field: str,
    response_format: dict[str, Any] | None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"model": model, "messages": messages}
    if temperature is not None:
        body["temperature"] = temperature
    if top_p is not None:
        body["top_p"] = top_p
    body[max_tokens_field] = int(max_output_tokens)
    if response_format:
        body["response_format"] = response_format
    if extra:
        body.update(extra)
    return body


def content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
            elif isinstance(item, str):
                parts.append(item)
        return "".join(parts)
    if content is None:
        return ""
    return str(content)


def parse_response(payload: Any, fallback_model: str) -> dict[str, Any]:
    """Return content/model/tokens/finish_reason from a chat completion body."""

    if not isinstance(payload, dict):
        raise ModelProtocolError("模型响应不是 JSON 对象")
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        raise ModelProtocolError("模型响应缺少 choices")
    first = choices[0] if isinstance(choices[0], dict) else {}
    message = first.get("message") or {}
    text = content_text(message.get("content")).strip()
    usage = payload.get("usage") or {}
    finish_reason = first.get("finish_reason")
    return {
        "content": text,
        "model": str(payload.get("model") or fallback_model),
        "tokens_in": int(usage.get("prompt_tokens") or 0),
        "tokens_out": int(usage.get("completion_tokens") or 0),
        "finish_reason": str(finish_reason) if finish_reason is not None else None,
        "raw": payload,
    }


__all__ = [
    "auth_headers",
    "build_body",
    "build_image_content",
    "chat_url",
    "content_text",
    "parse_response",
]
