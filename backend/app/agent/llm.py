"""OpenAI-compatible chat client for the director and editor loops.

The agent uses one strict JSON decision per model call instead of native tool
calling. This keeps the protocol portable across providers (DashScope,
OpenAI-compatible gateways, local vLLM) and makes malformed output easy to
repair. Provider-native tool calling can be layered on later without changing
the loops.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import certifi
import httpx

from app.agent.errors import AgentConfigError, AgentLLMError
from app.agent.protocol import decision_response_format
from app.core.config import Settings

_CLIENT_LOCK = threading.Lock()
_SHARED_CLIENT: httpx.Client | None = None


def _shared_client() -> httpx.Client:
    """One HTTP client for all agent calls.

    Creating an ``httpx.Client`` per call is surprisingly expensive on
    Windows: proxy discovery / the system certificate store can stall for
    minutes. Use a bundled CA file, skip environment proxies, and reuse the
    connection pool. Per-request timeouts are still passed to ``post``.
    """

    global _SHARED_CLIENT
    with _CLIENT_LOCK:
        if _SHARED_CLIENT is None:
            _SHARED_CLIENT = httpx.Client(
                verify=certifi.where(),
                trust_env=False,
                timeout=httpx.Timeout(120.0, connect=10.0),
                limits=httpx.Limits(
                    max_connections=20,
                    max_keepalive_connections=10,
                ),
            )
        return _SHARED_CLIENT


@dataclass
class LLMResponse:
    content: str
    model: str
    tokens_in: int = 0
    tokens_out: int = 0
    finish_reason: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


class LLMClient(Protocol):
    def chat(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        temperature: float,
        max_tokens: int,
        timeout: float,
        response_format: dict[str, Any] | None = None,
    ) -> LLMResponse: ...


class OpenAICompatibleClient:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def _config(self) -> tuple[str, str]:
        key = self.settings.resolved_agent_api_key
        if not key:
            raise AgentConfigError(
                "未配置 agent_api_key，且 analysis_engine/api_keys.json "
                "中没有 dashscope.api_key"
            )
        return self.settings.agent_chat_endpoint, key

    def chat(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        temperature: float,
        max_tokens: int,
        timeout: float,
        response_format: dict[str, Any] | None = None,
    ) -> LLMResponse:
        endpoint, api_key = self._config()
        body: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if self.settings.agent_enable_thinking is False:
            # DashScope/Qwen accepts this through extra_body; other
            # OpenAI-compatible servers ignore unknown top-level fields.
            body["enable_thinking"] = False
        modes: list[str] = (
            ["json_schema", "json_object"]
            if self.settings.agent_json_mode
            else []
        )
        transport_retried = False
        last_error: Exception | None = None
        for attempt in range(4):
            request_body = dict(body)
            if modes:
                if modes[0] == "json_schema":
                    request_body["response_format"] = (
                        response_format or decision_response_format()
                    )
                else:
                    request_body["response_format"] = {"type": "json_object"}
            try:
                response = _shared_client().post(
                    endpoint,
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json=request_body,
                    timeout=timeout,
                )
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = exc
                if not transport_retried:
                    transport_retried = True
                    time.sleep(1.0)
                    continue
                break
            if response.status_code >= 400:
                if modes and response.status_code in {400, 422}:
                    # Provider does not support json_schema / json_object.
                    # Degrade through the supported modes before giving up.
                    modes.pop(0)
                    continue
                raise AgentLLMError(
                    f"模型服务返回 {response.status_code}："
                    f"{response.text[:500]}"
                )
            try:
                payload = response.json()
            except ValueError as exc:
                raise AgentLLMError(
                    f"模型返回的不是合法 JSON：{exc}"
                ) from exc
            return _parse_response(payload, model)
        raise AgentLLMError(f"模型服务不可用：{last_error}")


def _parse_response(payload: dict[str, Any], fallback_model: str) -> LLMResponse:
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        raise AgentLLMError("模型响应缺少 choices")
    message = choices[0].get("message") or {}
    content = message.get("content")
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
            elif isinstance(item, str):
                parts.append(item)
        content = "".join(parts)
    if not isinstance(content, str) or not content.strip():
        raise AgentLLMError("模型返回了空内容")
    usage = payload.get("usage") or {}
    finish_reason = choices[0].get("finish_reason")
    return LLMResponse(
        content=content.strip(),
        model=str(payload.get("model") or fallback_model),
        tokens_in=int(usage.get("prompt_tokens") or 0),
        tokens_out=int(usage.get("completion_tokens") or 0),
        finish_reason=(
            str(finish_reason) if finish_reason is not None else None
        ),
        raw=payload,
    )


def build_llm_client(settings: Settings) -> LLMClient:
    return OpenAICompatibleClient(settings)