"""DashScope chat helpers used by visual understanding and aggregation.

The configured model (`qwen3.8-flash`) is a multimodal model; DashScope exposes it
through `MultiModalConversation` even for text-only messages. `Generation` rejects
it with `url error`, so both text and vision calls use the same endpoint here.
"""

import json
import re
import time


class ModelError(RuntimeError):
    def __init__(self, message: str, retryable: bool) -> None:
        super().__init__(message)
        self.retryable = retryable


def content_text(content) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                text = item.get("text")
                if isinstance(text, str):
                    parts.append(text)
            elif isinstance(item, str):
                parts.append(item)
        return "".join(parts).strip()
    return str(content or "").strip()


def _status_code(response) -> int:
    try:
        return int(response.status_code)
    except (AttributeError, TypeError, ValueError):
        return 0


class DashScopeClient:
    """One key/model pair; safe to use from multiple threads."""

    def __init__(
        self,
        api_key: str,
        model: str,
        *,
        temperature: float = 0.0,
        max_retries: int = 3,
        backoff_ms: int = 1000,
        max_tokens: int | None = None,
    ) -> None:
        self._api_key = api_key
        self.model = model
        self.temperature = temperature
        self.max_retries = max(1, max_retries)
        self.backoff_seconds = max(0, backoff_ms) / 1000
        self.max_tokens = max_tokens

    def __repr__(self) -> str:
        return f"DashScopeClient(model={self.model!r}, key=<hidden>)"

    def _call_once(self, messages: list[dict], purpose: str, max_tokens: int | None = None) -> str:
        try:
            from dashscope import MultiModalConversation
        except ImportError as error:
            raise ModelError("缺少 dashscope，请先安装 requirements.txt", retryable=False) from error

        kwargs = dict(
            model=self.model,
            messages=messages,
            api_key=self._api_key,
            temperature=self.temperature,
            result_format="message",
        )
        limit = self.max_tokens if max_tokens is None else max_tokens
        if limit is not None:
            kwargs["max_tokens"] = limit
        try:
            response = MultiModalConversation.call(**kwargs)
        except Exception as error:  # Network/TLS/timeout: retry.
            raise ModelError(f"{purpose}失败：{error}", retryable=True) from error

        status = _status_code(response)
        if status != 200:
            retryable = status in (408, 429) or status >= 500
            message = getattr(response, "message", "")
            code = getattr(response, "code", "")
            raise ModelError(
                f"{purpose}失败：status={status} code={code} message={message}",
                retryable=retryable,
            )
        try:
            content = response.output.choices[0].message.content
        except (AttributeError, IndexError, TypeError) as error:
            raise ModelError(f"{purpose}失败：响应缺少 content", retryable=True) from error
        text = content_text(content)
        if not text:
            raise ModelError(f"{purpose}失败：模型返回空内容", retryable=True)
        return text

    def call_messages(
        self, messages: list[dict], purpose: str, *, max_tokens: int | None = None
    ) -> str:
        last_error = None
        for attempt in range(self.max_retries):
            try:
                return self._call_once(messages, purpose, max_tokens)
            except ModelError as error:
                last_error = error
                if not error.retryable or attempt + 1 >= self.max_retries:
                    raise
                time.sleep(self.backoff_seconds * (2**attempt))
        raise last_error or RuntimeError(f"{purpose}失败")

    def call_text(self, prompt: str, purpose: str, *, max_tokens: int | None = None) -> str:
        messages = [{"role": "user", "content": [{"type": "text", "text": prompt}]}]
        return self.call_messages(messages, purpose, max_tokens=max_tokens)

    def call_vision(self, image_uri: str, prompt: str, purpose: str) -> str:
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "image", "image": image_uri},
                    {"type": "text", "text": prompt},
                ],
            }
        ]
        return self.call_messages(messages, purpose)


def _clean_json_text(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def load_json_value(text: str):
    """Parse JSON, tolerating code fences and leading/trailing prose (object or array)."""
    cleaned = _clean_json_text(text)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    starts = [index for index in (cleaned.find("{"), cleaned.find("[")) if index >= 0]
    if not starts:
        return None
    try:
        payload, _ = json.JSONDecoder().raw_decode(cleaned[min(starts):])
    except json.JSONDecodeError:
        return None
    return payload


def load_json_object(text: str):
    payload = load_json_value(text)
    return payload if isinstance(payload, dict) else None