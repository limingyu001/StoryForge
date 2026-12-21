"""The Gateway facade: one entry point per model kind.

Business code declares a purpose plus business parameters; the gateway resolves
the endpoint from storage/model_settings.json, clamps parameters to the model's
capability, dispatches to the right adapter and applies timeout/retry policy.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from model_gateway import catalog, clamp
from model_gateway.adapters import asr_mimo, chat_openai, embeddings as embedding_adapters, tts_mimo
from model_gateway.errors import (
    ModelAuthError,
    ModelCapabilityError,
    ModelContextOverflowError,
    ModelGatewayError,
    ModelNotConfiguredError,
    ModelProtocolError,
    ModelTimeoutError,
    ModelUpstreamError,
)
from model_gateway.purposes import (
    PURPOSE_KINDS,
    Purpose,
    normalize_purpose,
    purpose_kind,
)
from model_gateway.resolve import resolve
from model_gateway.settings_store import ModelSettingsStore, get_store
from model_gateway.transport import (
    StdlibTransport,
    Transport,
    TransportError,
    TransportResponse,
    TransportTimeout,
)
from model_gateway.types import (
    CallMeta,
    ChatResult,
    ClampRecord,
    EmbedResult,
    ProbeResult,
    ResolvedEndpoint,
)

logger = logging.getLogger(__name__)

RETRYABLE_STATUS = {408, 409, 425, 429}
DEFAULT_CONNECT_TIMEOUT = 10.0


@dataclass
class _Degradation:
    """Runtime memory of features a model rejected with 400/422."""

    flags: set[str] = field(default_factory=set)


class Gateway:
    def __init__(
        self,
        store: ModelSettingsStore,
        transport: Transport | None = None,
        *,
        sleep: Any = time.sleep,
    ) -> None:
        self._store = store
        self._transport: Transport = transport or StdlibTransport()
        self._sleep = sleep
        self._degraded: dict[tuple[str, str], _Degradation] = {}
        self._lock = threading.Lock()

    # --- plumbing ------------------------------------------------------

    @property
    def store(self) -> ModelSettingsStore:
        return self._store

    def clear_runtime_state(self) -> None:
        with self._lock:
            self._degraded.clear()

    def _degradation(self, base_url: str, model: str) -> _Degradation:
        key = (base_url, model)
        with self._lock:
            state = self._degraded.get(key)
            if state is None:
                state = _Degradation()
                self._degraded[key] = state
            return state

    def _post(
        self,
        endpoint: ResolvedEndpoint,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any],
        *,
        timeout: float,
        max_retries: int,
        base_backoff: float = 1.0,
    ) -> TransportResponse:
        attempts = max(0, int(max_retries)) + 1
        last_error: Exception | None = None
        for attempt in range(1, attempts + 1):
            try:
                response = self._transport.post_json(
                    url,
                    headers=headers,
                    payload=payload,
                    timeout=float(timeout or 120),
                    connect_timeout=DEFAULT_CONNECT_TIMEOUT,
                )
            except TransportTimeout as error:
                last_error = ModelTimeoutError(f"模型服务超时：{error}")
            except TransportError as error:
                last_error = ModelUpstreamError(f"模型服务连接失败：{error}")
            else:
                if response.status_code < 400:
                    return response
                if response.status_code in (401, 403):
                    raise ModelAuthError(
                        "API Key 无效或已过期，请检查「设置 → 模型服务」",
                        details={"status": response.status_code},
                    )
                if (
                    response.status_code in RETRYABLE_STATUS
                    or response.status_code >= 500
                ):
                    last_error = ModelUpstreamError(
                        _upstream_message(response, endpoint), details={"status": response.status_code}
                    )
                else:
                    raise ModelUpstreamError(
                        _upstream_message(response, endpoint), details={"status": response.status_code}
                    )
            if attempt < attempts:
                self._sleep(_retry_delay(attempt, base_backoff, None))
        assert isinstance(last_error, Exception)
        raise last_error

    # --- chat ----------------------------------------------------------

    def chat(
        self,
        purpose: str | Purpose,
        *,
        messages: list[dict[str, Any]],
        images: list[Any] | None = None,
        temperature: float | None = None,
        top_p: float | None = None,
        max_output_tokens: int | None = None,
        timeout: float | None = None,
        max_retries: int | None = None,
        response_format: str | dict[str, Any] | None = None,
        schema: dict[str, Any] | None = None,
        draft: dict[str, Any] | None = None,
        extra_body: dict[str, Any] | None = None,
    ) -> ChatResult:
        name = normalize_purpose(purpose)
        endpoint = resolve(name, self._store, draft=draft)
        return self._chat_call(
            endpoint,
            messages=messages,
            images=images,
            temperature=temperature,
            top_p=top_p,
            max_output_tokens=max_output_tokens,
            timeout=timeout,
            max_retries=max_retries,
            response_format=response_format,
            schema=schema,
            extra_body=extra_body,
        )

    def vision(
        self,
        *,
        images: list[Any],
        prompt: str,
        purpose: str | Purpose = Purpose.VISION,
        temperature: float | None = None,
        max_output_tokens: int | None = None,
        timeout: float | None = None,
        max_retries: int | None = None,
        draft: dict[str, Any] | None = None,
    ) -> ChatResult:
        name = normalize_purpose(purpose)
        endpoint = resolve(name, self._store, draft=draft)
        if not endpoint.capability.vision_input:
            raise ModelCapabilityError(
                "当前配置的模型不支持图片输入；请为「视觉」用途选择支持视觉的模型。",
                details={"purpose": name, "model": endpoint.model},
            )
        messages = [{"role": "user", "content": prompt}]
        return self._chat_call(
            endpoint,
            messages=messages,
            images=list(images or []),
            temperature=temperature,
            top_p=None,
            max_output_tokens=max_output_tokens,
            timeout=timeout,
            max_retries=max_retries,
            response_format=None,
            schema=None,
            extra_body=None,
        )

    def _chat_call(
        self,
        endpoint: ResolvedEndpoint,
        *,
        messages: list[dict[str, Any]],
        images: list[Any] | None,
        temperature: float | None,
        top_p: float | None,
        max_output_tokens: int | None,
        timeout: float | None,
        max_retries: int | None,
        response_format: str | dict[str, Any] | None,
        schema: dict[str, Any] | None,
        extra_body: dict[str, Any] | None,
    ) -> ChatResult:
        params = endpoint.params
        capability = endpoint.capability
        records: list[ClampRecord] = []
        warnings: list[str] = list(endpoint.warnings)
        started = time.monotonic()

        requested_temperature = temperature if temperature is not None else params.get("temperature")
        applied_temperature, record = clamp.clamp_temperature(requested_temperature, capability)
        if record:
            records.append(record)
        applied_top_p, record = clamp.clamp_top_p(top_p, capability)
        if record:
            records.append(record)

        input_tokens = clamp.estimate_input_tokens(messages)
        clamp.assert_context_fits(capability, input_tokens)
        requested_max = (
            max_output_tokens
            if max_output_tokens is not None
            else params.get("max_output_tokens")
        )
        applied_max, max_records = clamp.clamp_max_output_tokens(
            requested_max, capability, input_tokens
        )
        records.extend(max_records)

        requested_mode: str | None
        if isinstance(response_format, dict):
            requested_mode = str(response_format.get("type") or "json_object")
        else:
            requested_mode = response_format
        json_mode, record = clamp.resolve_json_mode(requested_mode, capability)
        if record:
            records.append(record)

        # Build message content (inline images as data URIs).
        prepared = [dict(message) for message in messages]
        if images:
            limit = int(capability.max_images_per_request or 1)
            if len(images) > limit:
                warnings.append(
                    f"本次请求 {len(images)} 张图片，超过该模型单次上限 {limit}；"
                    "请分批调用（视觉批量已按上限分桶）。"
                )
            for index, message in enumerate(prepared):
                if message.get("role") == "user":
                    prepared[index] = {
                        **message,
                        "content": chat_openai.build_image_content(
                            _strip_content(message.get("content")), images, capability
                        ),
                    }
                    images = []
                    break
            if images:
                prepared.append(
                    {
                        "role": "user",
                        "content": chat_openai.build_image_content("", images, capability),
                    }
                )

        state = self._degradation(endpoint.base_url, endpoint.model)
        if "no_temperature" in state.flags:
            if applied_temperature is not None:
                records.append(
                    ClampRecord(
                        field="temperature",
                        requested=requested_temperature,
                        applied=None,
                        reason="provider_rejected_temperature",
                    )
                )
            applied_temperature = None

        timeout_seconds = float(timeout or params.get("timeout_seconds") or 120)
        retries = params.get("max_retries", 2) if max_retries is None else max_retries

        extra: dict[str, Any] = dict(extra_body or {})
        if (
            capability.thinking_switch == "enable_thinking"
            and "no_thinking" not in state.flags
        ):
            extra.setdefault("enable_thinking", False)

        modes: list[str] = []
        if json_mode:
            modes.append(json_mode)
            if json_mode == "json_schema":
                modes.append("json_object")
            modes.append("__none__")

        attempts = 0
        last_error: ModelGatewayError | None = None
        while True:
            chosen = modes[0] if modes else None
            if "no_json" in state.flags and chosen not in (None, "__none__"):
                chosen = "__none__"
            body_format: dict[str, Any] | None = None
            if chosen == "json_schema":
                body_format = schema or {"type": "json_object"}
                if isinstance(response_format, dict) and response_format.get("type") == "json_schema":
                    body_format = response_format
            elif chosen == "json_object":
                body_format = {"type": "json_object"}
            elif chosen == "__none__":
                body_format = None

            body = chat_openai.build_body(
                model=endpoint.model,
                messages=prepared,
                temperature=applied_temperature,
                top_p=applied_top_p,
                max_output_tokens=applied_max,
                max_tokens_field=clamp.clamp_max_tokens_field(capability),
                response_format=body_format,
                extra=extra,
            )
            headers = chat_openai.auth_headers(endpoint.api_key, capability.auth_header)
            attempts += 1
            try:
                response = self._post(
                    endpoint,
                    chat_openai.chat_url(endpoint.base_url),
                    headers,
                    body,
                    timeout=timeout_seconds,
                    max_retries=max(0, int(retries) - 1),
                )
            except ModelAuthError:
                raise
            except ModelUpstreamError as error:
                status = int((error.details or {}).get("status") or 0)
                text = str(error.message).lower()
                if status in (400, 422) and modes and len(modes) > 1:
                    dropped = modes.pop(0)
                    if dropped == "json_schema":
                        state.flags.add("no_json_schema")
                    if "temperature" in text and applied_temperature is not None:
                        state.flags.add("no_temperature")
                        applied_temperature = None
                        records.append(
                            ClampRecord(
                                field="temperature",
                                requested=requested_temperature,
                                applied=None,
                                reason="provider_rejected_temperature",
                            )
                        )
                    if any(token in text for token in ("think", "reasoning")) and extra:
                        extra.pop("enable_thinking", None)
                        state.flags.add("no_thinking")
                    if dropped == "json_object" and len(modes) == 1:
                        state.flags.add("no_json")
                    continue
                if status in (400, 422) and any(
                    token in text for token in ("enable_thinking", "thinking", "reasoning_effort")
                ) and extra:
                    extra.pop("enable_thinking", None)
                    state.flags.add("no_thinking")
                    attempts += 1
                    continue
                last_error = error
                break
            try:
                payload = response.json()
            except ValueError as exc:
                raise ModelProtocolError(f"模型返回的不是合法 JSON：{exc}") from exc
            parsed = chat_openai.parse_response(payload, endpoint.model)
            if not parsed["content"]:
                raise ModelProtocolError("模型返回了空内容")
            elapsed = int((time.monotonic() - started) * 1000)
            meta = CallMeta(
                purpose=endpoint.purpose,
                provider=endpoint.provider,
                model=endpoint.model,
                base_url=endpoint.base_url,
                elapsed_ms=elapsed,
                attempts=attempts,
                clamped=records,
                warnings=warnings,
            )
            return ChatResult(
                content=parsed["content"],
                model=parsed["model"],
                tokens_in=parsed["tokens_in"],
                tokens_out=parsed["tokens_out"],
                finish_reason=parsed["finish_reason"],
                clamped=records,
                raw=parsed["raw"],
                meta=meta,
            )
        raise last_error or ModelUpstreamError("模型调用失败")

    # --- embeddings ----------------------------------------------------

    def embed(
        self,
        *,
        texts: list[str],
        purpose: str | Purpose = Purpose.EMBEDDING,
        text_type: str = "document",
        draft: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> EmbedResult:
        name = normalize_purpose(purpose)
        endpoint = resolve(name, self._store, draft=draft)
        params = endpoint.params
        capability = endpoint.capability
        records: list[ClampRecord] = []
        dim = int(params.get("embedding_dim") or 1024)
        started = time.monotonic()

        batch_cap, record = clamp.clamp_embedding_batch(
            int(params.get("batch_size") or 16), capability
        )
        if record:
            records.append(record)

        prepared: list[str] = []
        truncated: list[int] = []
        for index, text in enumerate(texts):
            value, was_truncated = clamp.truncate_embedding_text(str(text), capability)
            prepared.append(value)
            if was_truncated:
                truncated.append(index)

        state = self._degradation(endpoint.base_url, endpoint.model)
        headers = chat_openai.auth_headers(endpoint.api_key, capability.auth_header)
        timeout_seconds = float(timeout or params.get("timeout_seconds") or 60)
        retries = int(params.get("max_retries") or 3)

        if endpoint.protocol == "dashscope_native":
            url = embedding_adapters.dashscope_native_url(
                endpoint.base_url, params.get("region")
            )
            use_text_type = capability.embedding_text_type and "no_text_type" not in state.flags
            body = embedding_adapters.build_native_body(
                endpoint.model,
                prepared,
                text_type=text_type if use_text_type else None,
                instruct=str(params.get("instruct") or "") or None,
            )
            parser = embedding_adapters.parse_native
        else:
            url = embedding_adapters.openai_url(endpoint.base_url)
            body = embedding_adapters.build_openai_body(
                endpoint.model,
                prepared,
                dimensions=dim if capability.embedding_dimensions_param else None,
            )
            parser = embedding_adapters.parse_openai

        vectors: list[list[float]] = []
        api_calls = 0
        for start in range(0, len(prepared), batch_cap):
            chunk = prepared[start : start + batch_cap]
            local_body = dict(body)
            if endpoint.protocol == "dashscope_native":
                local_body["input"] = {"texts": chunk}
            else:
                local_body["input"] = chunk
            try:
                response = self._post(
                    endpoint, url, headers, local_body,
                    timeout=timeout_seconds, max_retries=max(0, retries - 1),
                )
            except ModelUpstreamError as error:
                status = int((error.details or {}).get("status") or 0)
                if status == 400 and endpoint.protocol == "dashscope_native" and "no_text_type" not in state.flags:
                    state.flags.add("no_text_type")
                    local_body.pop("parameters", None)
                    if use_text_type:
                        use_text_type = False
                    response = self._post(
                        endpoint, url, headers, local_body,
                        timeout=timeout_seconds, max_retries=max(0, retries - 1),
                    )
                else:
                    raise
            api_calls += 1
            try:
                payload = response.json()
            except ValueError as exc:
                raise ModelProtocolError(f"Embedding 返回的不是合法 JSON：{exc}") from exc
            vectors.extend(parser(payload, len(chunk), dim))

        elapsed = int((time.monotonic() - started) * 1000)
        meta = CallMeta(
            purpose=name,
            provider=endpoint.provider,
            model=endpoint.model,
            base_url=endpoint.base_url,
            elapsed_ms=elapsed,
            attempts=api_calls,
            clamped=records,
            warnings=list(endpoint.warnings),
        )
        return EmbedResult(
            vectors=vectors,
            model=endpoint.model,
            dim=dim,
            api_calls=api_calls,
            truncated=truncated,
            clamped=records,
            meta=meta,
        )

    # --- ASR -----------------------------------------------------------

    def transcribe(
        self,
        *,
        audio: bytes,
        mime: str = "audio/wav",
        language: str | None = None,
        purpose: str | Purpose = Purpose.ASR,
        draft: dict[str, Any] | None = None,
    ) -> str:
        name = normalize_purpose(purpose)
        endpoint = resolve(name, self._store, draft=draft)
        params = endpoint.params
        capability = endpoint.capability
        timeout_seconds = float(params.get("timeout_seconds") or 120)
        retries = int(params.get("max_retries") or 3)
        max_bytes = int(params.get("max_base64_bytes") or 9_500_000)
        style = str(params.get("payload_style") or "data_uri")
        language_value = language or params.get("language") or "auto"
        headers = chat_openai.auth_headers(endpoint.api_key, capability.auth_header)
        url = chat_openai.chat_url(endpoint.base_url)
        state = self._degradation(endpoint.base_url, endpoint.model)

        def _call(payload_style: str) -> str:
            payload = asr_mimo.build_payload(
                model=endpoint.model,
                audio=audio,
                language=language_value,
                payload_style=payload_style,
                mime=mime,
            )
            size = len(payload["messages"][0]["content"][0]["input_audio"].get("data", ""))
            if size > max_bytes:
                raise ModelGatewayError(
                    f"ASR 请求体超过大小上限（{size} > {max_bytes} 字节）",
                    code="ASR_PAYLOAD_TOO_LARGE",
                    http_status=413,
                )
            response = self._post(
                endpoint, url, headers, payload,
                timeout=timeout_seconds, max_retries=max(0, retries - 1),
            )
            try:
                data = response.json()
            except ValueError as exc:
                raise ModelProtocolError(f"ASR 返回的不是合法 JSON：{exc}") from exc
            return asr_mimo.parse_transcript(data)

        try:
            return _call(style)
        except ModelUpstreamError as error:
            text = str(error.message).lower()
            if (
                style == "data_uri"
                and "no_payload_fallback" not in state.flags
                and any(token in text for token in ("format", "data", "url", "audio"))
            ):
                state.flags.add("no_payload_fallback")
                logger.info("ASR data_uri payload rejected; retrying with raw_base64")
                return _call("raw_base64")
            raise

    # --- TTS -----------------------------------------------------------

    def synthesize(
        self,
        *,
        text: str,
        voice: str | None = None,
        style: str | None = None,
        purpose: str | Purpose = Purpose.TTS,
        draft: dict[str, Any] | None = None,
        audio_format: str | None = None,
    ) -> bytes:
        name = normalize_purpose(purpose)
        endpoint = resolve(name, self._store, draft=draft)
        params = endpoint.params
        capability = endpoint.capability
        timeout_seconds = float(params.get("timeout_seconds") or 120)
        retries = int(params.get("max_retries") or 1)
        max_chars = int(params.get("max_chars") or 2000)
        if len(text) > max_chars:
            raise ModelGatewayError(
                f"文字太长，单次最多 {max_chars} 个字",
                code="TTS_TEXT_TOO_LONG",
                http_status=422,
            )
        payload = tts_mimo.build_payload(
            model=endpoint.model,
            text=text,
            voice=voice or params.get("voice"),
            style=style,
            audio_format=audio_format or capability.tts_audio_style or "wav",
        )
        headers = chat_openai.auth_headers(endpoint.api_key, capability.auth_header)
        response = self._post(
            endpoint,
            chat_openai.chat_url(endpoint.base_url),
            headers,
            payload,
            timeout=timeout_seconds,
            max_retries=max(0, retries - 1),
        )
        try:
            data = response.json()
        except ValueError as exc:
            raise ModelProtocolError(f"TTS 返回的不是合法 JSON：{exc}") from exc
        return tts_mimo.parse_audio(data)

    # --- introspection and probing -------------------------------------

    def capabilities(self, purpose: str | Purpose) -> Any:
        endpoint = resolve(normalize_purpose(purpose), self._store)
        return endpoint.capability

    def describe(self, purpose: str | Purpose) -> dict[str, Any]:
        try:
            endpoint = resolve(normalize_purpose(purpose), self._store)
        except ModelNotConfiguredError:
            return {"purpose": normalize_purpose(purpose), "configured": False}
        payload = endpoint.describe()
        payload["configured"] = True
        return payload

    def test_connection(
        self,
        purpose: str | Purpose,
        draft: dict[str, Any] | None = None,
    ) -> ProbeResult:
        name = normalize_purpose(purpose)
        kind = PURPOSE_KINDS[name]
        started = time.monotonic()
        try:
            endpoint = resolve(name, self._store, draft=draft)
        except ModelGatewayError as error:
            return ProbeResult(
                ok=False,
                kind=kind,
                elapsed_ms=int((time.monotonic() - started) * 1000),
                message=error.message,
                error=error.to_detail(),
            )
        capability = endpoint.capability
        try:
            if kind == "chat":
                result = self._chat_call(
                    endpoint,
                    messages=[{"role": "user", "content": "回复 OK"}],
                    images=None,
                    temperature=0,
                    top_p=None,
                    max_output_tokens=16,
                    timeout=None,
                    max_retries=1,
                    response_format=None,
                    schema=None,
                    extra_body=None,
                )
                return ProbeResult(
                    ok=True,
                    kind=kind,
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                    echo_model=result.model,
                    capability=capability.to_dict(),
                    capability_known=capability.known,
                    clamped=[item.to_dict() for item in result.clamped],
                    message="连接成功",
                )
            if kind == "embedding":
                result = self.embed(texts=["ping"], draft=draft, timeout=None)
                ok = result.dim == int(endpoint.params.get("embedding_dim") or 1024)
                return ProbeResult(
                    ok=ok,
                    kind=kind,
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                    echo_model=result.model,
                    capability=capability.to_dict(),
                    capability_known=capability.known,
                    clamped=[item.to_dict() for item in result.clamped],
                    message="连接成功" if ok else f"返回维度 {result.dim} 与配置不符",
                )
            if kind == "asr":
                text = self.transcribe(
                    audio=_probe_wav(), mime="audio/wav", draft=draft,
                )
                return ProbeResult(
                    ok=True,
                    kind=kind,
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                    echo_model=endpoint.model,
                    capability=capability.to_dict(),
                    capability_known=capability.known,
                    message=f"连接成功（识别结果：{text[:40]}）",
                )
            if kind == "tts":
                audio = self.synthesize(text="测试", draft=draft)
                return ProbeResult(
                    ok=True,
                    kind=kind,
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                    echo_model=endpoint.model,
                    capability=capability.to_dict(),
                    capability_known=capability.known,
                    message=f"连接成功（返回音频 {len(audio)} 字节）",
                )
        except ModelGatewayError as error:
            return ProbeResult(
                ok=False,
                kind=kind,
                elapsed_ms=int((time.monotonic() - started) * 1000),
                capability=capability.to_dict(),
                capability_known=capability.known,
                message=error.message,
                error=error.to_detail(),
            )
        return ProbeResult(ok=False, kind=kind, message="未知用途")


def _strip_content(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
            elif isinstance(item, str):
                parts.append(item)
        return "".join(parts)
    if content is None:
        return ""
    return str(content)


def _upstream_message(response: TransportResponse, endpoint: ResolvedEndpoint) -> str:
    text = (response.text or "")[:500]
    if endpoint.api_key:
        text = text.replace(endpoint.api_key, "[redacted]")
    return f"模型服务返回 {response.status_code}：{text}"


def _retry_delay(attempt: int, base_backoff: float, retry_after: str | None) -> float:
    if retry_after:
        try:
            return min(30.0, max(0.2, float(retry_after)))
        except (TypeError, ValueError):
            pass
    return min(30.0, max(0.2, base_backoff * (2 ** (attempt - 1))))


def _probe_wav(duration_ms: int = 400, rate: int = 16000) -> bytes:
    import io
    import wave

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x00" * int(rate * duration_ms / 1000))
    return buffer.getvalue()


_GATEWAY: Gateway | None = None
_GATEWAY_LOCK = threading.Lock()


def configure_gateway(gateway: Gateway) -> Gateway:
    global _GATEWAY
    with _GATEWAY_LOCK:
        _GATEWAY = gateway
        return gateway


def get_gateway() -> Gateway:
    global _GATEWAY
    with _GATEWAY_LOCK:
        if _GATEWAY is not None:
            return _GATEWAY
    return Gateway(get_store())


def reset_gateway() -> None:
    global _GATEWAY
    with _GATEWAY_LOCK:
        _GATEWAY = None


__all__ = ["Gateway", "configure_gateway", "get_gateway", "reset_gateway"]
