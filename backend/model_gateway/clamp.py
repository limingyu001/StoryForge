"""Pure parameter-clamping rules.

Every helper takes a requested value and a ModelCapability and returns the
value that is actually safe to send, plus zero or more ClampRecord entries.
Nothing here raises because of an out-of-range request: the gateway clamps
instead of failing. The single exception is when the prompt cannot fit at all
(ModelContextOverflowError is raised by the caller from the budget helper).
"""

from __future__ import annotations

from typing import Any

from model_gateway.types import ClampRecord, ModelCapability

MIN_OUTPUT_TOKENS = 64
OUTPUT_SAFETY_MARGIN = 256
CHAR_PER_TOKEN = 4


def estimate_input_tokens(messages: list[dict[str, Any]] | None) -> int:
    """Rough token estimate: ~4 chars per token plus a per-message overhead."""

    if not messages:
        return 0
    total_chars = 0
    for message in messages:
        content = message.get("content") if isinstance(message, dict) else message
        total_chars += len(_content_text(content))
    return int(total_chars / CHAR_PER_TOKEN) + 4 * len(messages)


def _content_text(content: Any) -> str:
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


def clamp_temperature(
    requested: float | None, capability: ModelCapability
) -> tuple[float | None, ClampRecord | None]:
    """Clamp temperature into the model's range; drop it when unsupported."""

    if requested is None:
        return None, None
    if not capability.temperature_supported:
        return None, ClampRecord(
            field="temperature",
            requested=requested,
            applied=None,
            reason="model_does_not_support_temperature",
        )
    low = capability.temperature_min
    high = capability.temperature_max
    value = float(requested)
    if value < low:
        return low, ClampRecord(
            field="temperature",
            requested=requested,
            applied=low,
            reason="below_model_min",
        )
    if value > high:
        return high, ClampRecord(
            field="temperature",
            requested=requested,
            applied=high,
            reason="above_model_max",
        )
    return value, None


def clamp_top_p(
    requested: float | None, capability: ModelCapability
) -> tuple[float | None, ClampRecord | None]:
    if requested is None:
        return None, None
    if not capability.top_p_supported:
        return None, ClampRecord(
            field="top_p",
            requested=requested,
            applied=None,
            reason="model_does_not_support_top_p",
        )
    value = max(0.01, min(1.0, float(requested)))
    if value == requested:
        return value, None
    return value, ClampRecord(
        field="top_p", requested=requested, applied=value, reason="out_of_range"
    )


def budget_for_output(
    capability: ModelCapability, input_tokens: int
) -> int:
    """How many output tokens are left after the prompt and safety margin."""

    return max(0, capability.context_window_tokens - int(input_tokens) - OUTPUT_SAFETY_MARGIN)


def assert_context_fits(capability: ModelCapability, input_tokens: int) -> None:
    """Raise ModelContextOverflowError when the prompt cannot fit at all.

    This is the only place where an over-limit request fails instead of being
    clamped: there is no output budget left to give.
    """

    from model_gateway.errors import ModelContextOverflowError

    budget = budget_for_output(capability, input_tokens)
    if budget < MIN_OUTPUT_TOKENS:
        raise ModelContextOverflowError(
            "输入超出该模型上下文长度："
            f"上下文 {capability.context_window_tokens} tokens，"
            f"估算输入 {input_tokens} tokens，"
            f"可用输出预算仅 {budget} tokens（至少需要 {MIN_OUTPUT_TOKENS}）。"
            "请缩短输入或换上下文更大的模型。",
            details={
                "context_window_tokens": capability.context_window_tokens,
                "estimated_input_tokens": input_tokens,
                "available_output_tokens": budget,
            },
        )


def clamp_max_output_tokens(
    requested: int | None,
    capability: ModelCapability,
    input_tokens: int = 0,
) -> tuple[int, list[ClampRecord]]:
    """Clamp max output tokens to the model cap, context budget and floor."""

    records: list[ClampRecord] = []
    value = int(requested) if requested is not None else int(capability.max_output_tokens)
    if value > capability.max_output_tokens:
        records.append(
            ClampRecord(
                field="max_output_tokens",
                requested=requested,
                applied=capability.max_output_tokens,
                reason="model_max_output",
            )
        )
        value = capability.max_output_tokens
    budget = budget_for_output(capability, input_tokens)
    if budget and value > budget:
        records.append(
            ClampRecord(
                field="max_output_tokens",
                requested=requested,
                applied=max(MIN_OUTPUT_TOKENS, budget),
                reason="context_window_budget",
            )
        )
        value = max(MIN_OUTPUT_TOKENS, budget)
    if value < MIN_OUTPUT_TOKENS:
        records.append(
            ClampRecord(
                field="max_output_tokens",
                requested=requested,
                applied=MIN_OUTPUT_TOKENS,
                reason="below_minimum",
            )
        )
        value = MIN_OUTPUT_TOKENS
    return value, records


def clamp_context_chars(
    configured_chars: int | None, capability: ModelCapability
) -> tuple[int, ClampRecord | None]:
    """Cap a char-based prompt budget by the model's context window."""

    budget = capability.input_char_budget(CHAR_PER_TOKEN)
    if configured_chars is None:
        return budget, None
    if int(configured_chars) > budget:
        return budget, ClampRecord(
            field="max_input_chars",
            requested=int(configured_chars),
            applied=budget,
            reason="context_window_budget",
        )
    return int(configured_chars), None


#: Preference order strongest -> weakest.
_JSON_PREFERENCE = ("json_schema", "json_object")


def resolve_json_mode(
    requested: str | None, capability: ModelCapability
) -> tuple[str | None, ClampRecord | None]:
    """Pick the strongest JSON mode the model claims to support.

    requested is one of None / "json_object" / "json_schema". When the model
    does not support the requested mode we degrade to the next one instead of
    failing the call. A runtime 400 still triggers another downgrade in the
    gateway (see gateway._chat_call_once).
    """

    supported = [mode for mode in _JSON_PREFERENCE if mode in capability.json_modes]
    if not requested:
        return None, None
    if requested in supported:
        return requested, None
    if not supported:
        return None, ClampRecord(
            field="response_format",
            requested=requested,
            applied=None,
            reason="model_does_not_support_json_mode",
        )
    chosen = supported[0]
    if chosen == requested:
        return chosen, None
    return chosen, ClampRecord(
        field="response_format",
        requested=requested,
        applied=chosen,
        reason="downgraded_to_supported_mode",
    )


def clamp_max_tokens_field(capability: ModelCapability) -> str:
    """The request field name to use for the output-token limit."""

    if capability.max_tokens_field == "max_completion_tokens":
        return "max_completion_tokens"
    return "max_tokens"


def plan_image_batches(
    total: int, capability: ModelCapability
) -> list[int]:
    """Split N images into request-sized batches (never exceeds the model cap)."""

    limit = max(1, int(capability.max_images_per_request or 1))
    remaining = max(0, int(total))
    batches: list[int] = []
    while remaining > 0:
        take = min(limit, remaining)
        batches.append(take)
        remaining -= take
    return batches


def clamp_image_edge(edge_px: int, capability: ModelCapability) -> tuple[int, ClampRecord | None]:
    limit = int(capability.image_max_edge_px or 0)
    if limit <= 0 or edge_px <= limit:
        return edge_px, None
    return limit, ClampRecord(
        field="image_max_edge_px",
        requested=edge_px,
        applied=limit,
        reason="image_max_edge",
    )


def clamp_embedding_batch(
    batch_size: int, capability: ModelCapability
) -> tuple[int, ClampRecord | None]:
    limit = max(1, int(capability.embedding_max_batch or 1))
    value = max(1, int(batch_size))
    if value <= limit:
        return value, None
    return limit, ClampRecord(
        field="batch_size",
        requested=value,
        applied=limit,
        reason="embedding_max_batch",
    )


def truncate_embedding_text(
    text: str, capability: ModelCapability
) -> tuple[str, bool]:
    """Cap one embedding input by its token limit (~4 chars per token)."""

    max_tokens = int(capability.embedding_max_input_tokens or 0)
    if max_tokens <= 0:
        return text, False
    max_chars = max_tokens * CHAR_PER_TOKEN
    if len(text) <= max_chars:
        return text, False
    return text[:max_chars], True


__all__ = [
    "CHAR_PER_TOKEN",
    "MIN_OUTPUT_TOKENS",
    "assert_context_fits",
    "budget_for_output",
    "clamp_context_chars",
    "clamp_embedding_batch",
    "clamp_image_edge",
    "clamp_max_output_tokens",
    "clamp_max_tokens_field",
    "clamp_temperature",
    "clamp_top_p",
    "estimate_input_tokens",
    "plan_image_batches",
    "resolve_json_mode",
    "truncate_embedding_text",
]
