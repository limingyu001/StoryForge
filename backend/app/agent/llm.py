"""Gateway-backed chat client for the director and editor agent loops.

The agent still asks for exactly one strict JSON decision per model call
instead of native tool calling: that keeps the protocol portable across
providers and makes malformed output easy to repair. Everything about *how*
the request is sent - base URL, API key, model name, parameter clamping,
``response_format`` degradation, ``enable_thinking`` and retries - now lives in
``model_gateway``; this module only binds a purpose (director / editor) and
maps gateway failures onto the agent error types the loops understand.

Model configuration comes from ``storage/model_settings.json`` (the settings
panel). ``LLMClient.chat(model=...)`` is kept for signature compatibility and
ignored; ``LLMResponse.model`` reports the model the upstream actually used.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from model_gateway import (
    ModelGatewayError,
    ModelNotConfiguredError,
    Purpose,
    normalize_purpose,
    purpose_label,
    resolve as resolve_endpoint,
)

from app.agent.errors import AgentConfigError, AgentLLMError
from app.agent.protocol import decision_response_format

#: Product defaults mirror model_gateway.resolve.DEFAULT_PARAMS. They are used
#: only when the gateway cannot describe a purpose (unit tests that wire a bare
#: SimpleNamespace and never configure a settings file).
_DEFAULT_TEMPERATURE = {
    Purpose.DIRECTOR.value: 0.7,
    Purpose.EDITOR.value: 0.2,
}
_DEFAULT_MAX_TOKENS = 4096
_DEFAULT_TIMEOUT_SECONDS = 120.0
_DEFAULT_MAX_INPUT_CHARS = 160_000

#: response_format strings that mean "no structured output at all".
_OFF_MODES = {"", "none", "off", "text", "plain"}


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


@dataclass(frozen=True)
class AgentLLMParams:
    """Effective model, sampling parameters and prompt budget for one purpose."""

    purpose: str = Purpose.DIRECTOR.value
    model: str = ""
    temperature: float = 0.7
    max_tokens: int = _DEFAULT_MAX_TOKENS
    timeout: float = _DEFAULT_TIMEOUT_SECONDS
    max_input_chars: int = _DEFAULT_MAX_INPUT_CHARS


# --- gateway access --------------------------------------------------------


def get_agent_gateway() -> Any:
    """Return the configured process-wide gateway.

    Imported lazily because ``app.api.deps`` imports the agent orchestrator,
    so a module-level import would be circular. ``ensure_model_gateway()``
    binds the store to ``Settings.model_settings_file`` on first use and runs
    the one-time legacy migration.
    """

    from app.api.deps import get_model_gateway

    return get_model_gateway()


def _current_gateway() -> Any | None:
    """The gateway already wired for this process, or ``None``.

    Introspection must not trigger the legacy migration or create an HTTP
    client as a side effect, so this only reads an already-configured store.
    """

    try:
        from model_gateway import get_gateway

        return get_gateway()
    except Exception:  # noqa: BLE001 - store not configured yet / import issue
        return None


# --- error mapping ---------------------------------------------------------


def _config_error(
    purpose: str, message: str = "", *, reason: str | None = None
) -> AgentConfigError:
    """Map "this purpose has no usable model" onto the agent config error."""

    label = purpose_label(purpose)
    text = str(message or "").strip() or f"未配置「{label}」模型"
    if "模型服务" not in text:
        text = f"{text}；请在「设置 → 模型服务」填写「{label}」模型配置后重试"
    details: dict[str, Any] = {"purpose": purpose}
    if reason:
        details["reason"] = reason
    return AgentConfigError(text, http_status=503, details=details)


def _llm_error(purpose: str, exc: ModelGatewayError) -> AgentLLMError:
    """Map a gateway call failure onto the agent LLM error."""

    details: dict[str, Any] = {"purpose": purpose, "gateway_code": exc.code}
    if exc.details:
        details["gateway_details"] = dict(exc.details)
    return AgentLLMError(str(exc.message or exc), details=details)


# --- response format -------------------------------------------------------


def _split_response_format(
    value: Any,
) -> tuple[str | None, dict[str, Any] | None]:
    """Return ``(gateway response_format mode, schema)`` for one call.

    Callers pass either a full OpenAI-style response_format dict (the agent
    protocol helpers return ``{"type": "json_schema", "json_schema": {...}}``)
    or a bare mode string. ``None`` keeps the historical loop default: the
    strict ``agent_decision`` JSON schema. Pass ``""`` / ``"none"`` for plain
    text.
    """

    if isinstance(value, dict):
        mode = str(value.get("type") or "").strip().lower() or "json_schema"
        return mode, value
    if isinstance(value, str):
        mode = value.strip().lower()
        if mode in _OFF_MODES:
            return None, None
        return mode, None
    schema = decision_response_format()
    return str(schema.get("type") or "json_schema"), schema


# --- client ----------------------------------------------------------------


class GatewayLLMClient:
    """``LLMClient`` that delegates one bound purpose to the model gateway."""

    def __init__(
        self,
        purpose: Purpose | str = Purpose.DIRECTOR,
        *,
        gateway: Any = None,
    ) -> None:
        self.purpose = normalize_purpose(purpose)
        self._gateway = gateway

    @property
    def gateway(self) -> Any:
        return self._gateway if self._gateway is not None else get_agent_gateway()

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
        mode, schema = _split_response_format(response_format)
        purpose = self.purpose
        try:
            result = self.gateway.chat(
                purpose,
                messages=messages,
                temperature=temperature,
                max_output_tokens=max_tokens,
                timeout=timeout,
                response_format=mode,
                schema=schema,
            )
        except ModelNotConfiguredError as exc:
            reason = str((exc.details or {}).get("reason") or "") or None
            raise _config_error(purpose, exc.message, reason=reason) from exc
        except ModelGatewayError as exc:
            # ModelAuthError / ModelUpstreamError / ModelTimeoutError /
            # ModelProtocolError / capability + context errors.
            raise _llm_error(purpose, exc) from exc
        return LLMResponse(
            content=result.content,
            model=str(result.model or model or ""),
            tokens_in=int(result.tokens_in or 0),
            tokens_out=int(result.tokens_out or 0),
            finish_reason=result.finish_reason,
            raw=result.raw if isinstance(result.raw, dict) else {},
        )


#: Backwards-compatible alias for the pre-gateway client name.
OpenAICompatibleClient = GatewayLLMClient


# --- introspection ---------------------------------------------------------


def _number(value: Any, fallback: float) -> float:
    if value is None:
        return fallback
    try:
        return float(value)
    except (TypeError, ValueError):
        return fallback


def describe_agent_llm(
    purpose: Purpose | str = Purpose.DIRECTOR, settings: Any = None
) -> AgentLLMParams:
    """Resolved model, sampling params and prompt budget for one purpose.

    Reads the gateway (``storage/model_settings.json``). Never raises: when the
    purpose is not configured, or no gateway is wired yet, product defaults
    are returned so the loops still start and the real error surfaces on the
    model call itself.
    """

    name = normalize_purpose(purpose)
    default_temperature = _DEFAULT_TEMPERATURE.get(name, 0.7)
    temperature = default_temperature
    max_tokens = _DEFAULT_MAX_TOKENS
    timeout = _DEFAULT_TIMEOUT_SECONDS
    max_input_chars = _DEFAULT_MAX_INPUT_CHARS
    model = ""

    gateway = _current_gateway()
    if gateway is not None:
        try:
            info = gateway.describe(name) or {}
        except Exception:  # noqa: BLE001 - never break loop construction
            info = {}
        model = str(info.get("model") or "")
        params = info.get("params") if isinstance(info.get("params"), dict) else {}
        temperature = _number(params.get("temperature"), default_temperature)
        resolved_max = int(_number(params.get("max_output_tokens"), max_tokens))
        max_tokens = resolved_max if resolved_max > 0 else max_tokens
        resolved_timeout = _number(params.get("timeout_seconds"), timeout)
        timeout = resolved_timeout if resolved_timeout > 0 else timeout
        try:
            budget = int(gateway.capabilities(name).input_char_budget())
        except Exception:  # noqa: BLE001 - unconfigured purpose
            budget = 0
        if budget > 0:
            max_input_chars = budget

    # Settings.agent_max_input_chars is retired, but when a caller still
    # carries it we honour the tighter of the two: prompt sizes do not silently
    # grow past the old 160k cap and never exceed the model's context budget.
    configured_chars = getattr(settings, "agent_max_input_chars", None)
    if isinstance(configured_chars, (int, float)) and int(configured_chars) > 0:
        max_input_chars = min(max_input_chars, int(configured_chars))

    return AgentLLMParams(
        purpose=name,
        model=model,
        temperature=temperature,
        max_tokens=max_tokens,
        timeout=timeout,
        max_input_chars=max_input_chars,
    )


def ensure_agent_llm_ready(*purposes: Purpose | str) -> None:
    """Raise ``AgentConfigError`` unless every purpose resolves to a model.

    Replaces the old ``Settings.resolved_agent_api_key`` check: the gateway's
    settings file is the only source of truth for base URL / key / model.
    """

    names = [
        normalize_purpose(item)
        for item in (purposes or (Purpose.DIRECTOR.value, Purpose.EDITOR.value))
    ]
    gateway = get_agent_gateway()
    for name in names:
        try:
            info = gateway.describe(name) or {}
        except Exception as exc:  # noqa: BLE001
            raise _config_error(name, str(exc)) from exc
        if info.get("configured"):
            continue
        message = ""
        reason: str | None = None
        store = getattr(gateway, "store", None)
        if store is not None:
            # resolve() again only to get the precise "what is missing" text.
            try:
                resolve_endpoint(name, store)
            except ModelNotConfiguredError as exc:
                message = exc.message
                reason = str((exc.details or {}).get("reason") or "") or None
            except ModelGatewayError as exc:
                message = exc.message
        raise _config_error(name, message, reason=reason)


def build_llm_client(
    settings: Any = None, purpose: Purpose | str = Purpose.DIRECTOR
) -> LLMClient:
    """Bind an ``LLMClient`` to one agent purpose (director / editor).

    ``settings`` is accepted only so existing ``build_llm_client(settings)``
    call sites keep working; no model field is read from it. Model, base URL,
    API key and sampling parameters all come from ``storage/model_settings.json``.
    """

    return GatewayLLMClient(purpose)


__all__ = [
    "AgentLLMParams",
    "GatewayLLMClient",
    "LLMClient",
    "LLMResponse",
    "OpenAICompatibleClient",
    "build_llm_client",
    "describe_agent_llm",
    "ensure_agent_llm_ready",
    "get_agent_gateway",
]
