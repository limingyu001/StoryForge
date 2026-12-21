"""Gateway-backed model client used by visual understanding and aggregation.

Model name, endpoint, API key and per-model parameters now live in
`storage/model_settings.json` and are resolved by `backend/model_gateway`
(see `model_gateway.bootstrap.bootstrap_gateway`, called from `main.py`).
This module keeps the historical `DashScopeClient` facade so the visual and
aggregation branches keep their call shapes; the constructor's `api_key`,
`model` and `backoff_ms` arguments are accepted for compatibility only.

`model_gateway` is imported lazily: the engine can still be imported in
offline modes (e.g. `python -S main.py --demo`) where the gateway root is not
on `sys.path`.
"""

import json
import re
from pathlib import Path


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


# --- gateway plumbing (lazy imports) ---------------------------------------


def get_model_gateway():
    """Return the process-wide gateway (bootstrapped by main.py).

    A gateway whose store was never bound is reported as
    ModelNotConfiguredError so every caller fails the same way a missing key
    does. A missing model_gateway package is a broken --gateway-root.
    """

    try:
        from model_gateway.gateway import get_gateway
    except ImportError as error:  # noqa: TRY003 - operator-facing message
        raise RuntimeError(
            "找不到 model_gateway 包：请用 --gateway-root 指定包含 model_gateway 的目录（通常是 backend/）"
        ) from error
    try:
        return get_gateway()
    except RuntimeError as error:
        from model_gateway.errors import ModelNotConfiguredError

        raise ModelNotConfiguredError(
            "模型配置尚未加载：请通过 main.py --model-settings 指定 storage/model_settings.json"
        ) from error


def is_model_not_configured(error: BaseException) -> bool:
    """True when the gateway reported a missing model / base URL / API key."""

    try:
        from model_gateway.errors import ModelNotConfiguredError
    except ImportError:
        return False
    return isinstance(error, ModelNotConfiguredError)


def is_model_gateway_error(error: BaseException) -> bool:
    try:
        from model_gateway.errors import ModelGatewayError
    except ImportError:
        return False
    return isinstance(error, ModelGatewayError)


def describe_purpose(purpose: str) -> dict | None:
    """Gateway `describe(purpose)`; None when the gateway is unavailable.

    A gateway that was never bootstrapped (unit tests, offline helpers) makes
    get_model_gateway() raise; callers then fall back to their deprecated
    config defaults instead of failing.
    """

    try:
        info = get_model_gateway().describe(purpose)
    except Exception:  # noqa: BLE001 - gateway absent or store not bound
        return None
    return info if isinstance(info, dict) else None


def resolved_model(purpose: str, fallback: str = "") -> str:
    """Effective model name for a purpose; the deprecated config value is the fallback.

    Used for cache fingerprints: changing the model in the settings panel must
    invalidate cached descriptions, and a test/offline run without a bootstrapped
    gateway must keep using the historical config value.
    """

    info = describe_purpose(purpose)
    if isinstance(info, dict) and info.get("configured"):
        model = info.get("model")
        if isinstance(model, str) and model.strip():
            return model.strip()
    return fallback


def ensure_models_configured(*purposes: str) -> None:
    """Fail fast when a purpose has no API key / model / base URL configured.

    `ModelNotConfiguredError` propagates (the caller decides how to report
    it). A gateway that was never bootstrapped is treated as "unknown" and
    skipped so pure-local modes and unit tests keep working.
    """

    try:
        gateway = get_model_gateway()
    except Exception:  # noqa: BLE001 - gateway absent or store not bound
        return
    for purpose in purposes:
        gateway.capabilities(purpose)


def _image_source(image_uri):
    """Accept Path/bytes, `file://` URI or a plain path string."""

    if isinstance(image_uri, (Path, bytes, bytearray)):
        return image_uri
    text = str(image_uri).strip()
    if text.startswith("file://"):
        from urllib.request import url2pathname

        return Path(url2pathname(text[7:]))
    if text.startswith(("data:", "http://", "https://")):
        return text
    return Path(text)


class DashScopeClient:
    """Gateway-backed chat client; safe to use from multiple threads.

    The gateway resolves the vision purpose (model, base URL, key, params).
    `purpose` strings passed to the call helpers are kept for log/error text
    only; every call is `Purpose.VISION` because one model serves frame
    description, segment summaries and the cross-modal aggregation.
    """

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
        # api_key / model / backoff_ms: deprecated, ignored. The key never
        # leaves storage/model_settings.json and is resolved inside the gateway.
        self._api_key = ""
        self.model = model
        self.temperature = temperature
        self.max_retries = max(1, max_retries)
        self.backoff_seconds = max(0, backoff_ms) / 1000
        self.max_tokens = max_tokens

    def __repr__(self) -> str:
        return f"DashScopeClient(model={self.model!r}, gateway=<model_settings>)"

    def _chat(self, messages: list[dict], purpose: str, max_tokens: int | None = None) -> str:
        from model_gateway.purposes import Purpose

        limit = self.max_tokens if max_tokens is None else max_tokens
        try:
            result = get_model_gateway().chat(
                Purpose.VISION,
                messages=messages,
                temperature=self.temperature,
                max_output_tokens=limit,
                max_retries=self.max_retries,
            )
        except Exception as error:  # noqa: BLE001 - translated below
            if is_model_not_configured(error):
                # Hard failure: a missing model/key must never degrade into a
                # silent fallback result; callers (aggregation, visual) must stop.
                raise
            if is_model_gateway_error(error):
                raise ModelError(
                    f"{purpose}失败：{error}",
                    retryable=bool(getattr(error, "retryable", False)),
                ) from error
            raise
        text = content_text(result.content)
        if not text:
            raise ModelError(f"{purpose}失败：模型返回空内容", retryable=True)
        return text

    def call_messages(
        self, messages: list[dict], purpose: str, *, max_tokens: int | None = None
    ) -> str:
        return self._chat(messages, purpose, max_tokens)

    def call_text(self, prompt: str, purpose: str, *, max_tokens: int | None = None) -> str:
        messages = [{"role": "user", "content": prompt}]
        return self._chat(messages, purpose, max_tokens)

    def call_vision(self, image_uri, prompt: str, purpose: str) -> str:
        from model_gateway.imaging import build_content

        source = _image_source(image_uri)
        messages = [
            {
                "role": "user",
                "content": build_content([("image", source), ("text", prompt)]),
            }
        ]
        return self._chat(messages, purpose)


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
