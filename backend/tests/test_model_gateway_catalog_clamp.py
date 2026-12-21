"""model_gateway: catalog, clamp, settings store, migration, adapters, gateway."""

from __future__ import annotations

import json

import pytest

from model_gateway import catalog, clamp
from model_gateway.types import ModelCapability


def test_known_models_are_recognised() -> None:
    cap = catalog.lookup("dashscope", "qwen3.8-flash")
    assert cap.known is True
    assert cap.max_output_tokens == 8192
    assert cap.context_window_tokens == 131072
    assert "data_uri" in cap.vision_input
    assert cap.thinking_switch == "enable_thinking"


def test_unknown_model_uses_conservative_default() -> None:
    cap = catalog.lookup("dashscope", "some-new-model")
    assert cap.known is False
    assert cap.context_window_tokens == 32768
    assert cap.max_output_tokens == 4096
    assert cap.temperature_max == 1.0
    assert cap.json_modes == ("json_object",)
    assert cap.tool_calling is False
    assert cap.vision_input == ("data_uri",)


def test_embedding_models_declare_1024() -> None:
    cap = catalog.lookup("dashscope", "qwen3.7-text-embedding-flash")
    assert cap.embedding_dim == 1024
    assert cap.embedding_text_type is True
    assert cap.embedding_style == "dashscope_native"


def test_reasoning_models_drop_temperature_and_use_completion_tokens() -> None:
    cap = catalog.lookup("openai", "o4-mini")
    assert cap.temperature_supported is False
    assert cap.max_tokens_field == "max_completion_tokens"


def test_overrides_apply() -> None:
    cap = catalog.lookup("custom", "whatever")
    overridden = catalog.apply_overrides(cap, {"context_window_tokens": 64000, "known": True})
    assert overridden.context_window_tokens == 64000
    assert overridden.known is True


def test_max_output_tokens_is_clamped_not_rejected() -> None:
    cap = ModelCapability(max_output_tokens=4096, context_window_tokens=32768)
    value, records = clamp.clamp_max_output_tokens(99999, cap, input_tokens=0)
    assert value == 4096
    assert records and records[0].reason == "model_max_output"


def test_max_output_tokens_respects_context_budget() -> None:
    cap = ModelCapability(max_output_tokens=8192, context_window_tokens=8000)
    value, records = clamp.clamp_max_output_tokens(4000, cap, input_tokens=7000)
    assert value == 744  # 8000 - 7000 - 256 safety margin
    assert any(item.reason == "context_window_budget" for item in records)


def test_budget_below_minimum_raises_overflow() -> None:
    from model_gateway import clamp as clamp_mod
    from model_gateway.errors import ModelContextOverflowError

    cap = ModelCapability(max_output_tokens=8192, context_window_tokens=8000)
    with pytest.raises(ModelContextOverflowError):
        clamp_mod.assert_context_fits(cap, input_tokens=7900)


def test_temperature_is_clamped_and_removed_when_unsupported() -> None:
    cap = ModelCapability(temperature_supported=True, temperature_min=0.01, temperature_max=1.0)
    value, record = clamp.clamp_temperature(0.0, cap)
    assert value == 0.01 and record and record.reason == "below_model_min"

    value, record = clamp.clamp_temperature(1.7, cap)
    assert value == 1.0 and record and record.reason == "above_model_max"

    bare = ModelCapability(temperature_supported=False)
    value, record = clamp.clamp_temperature(0.7, bare)
    assert value is None and record and record.reason == "model_does_not_support_temperature"

    value, record = clamp.clamp_temperature(0.5, cap)
    assert value == 0.5 and record is None


def test_json_mode_degrades_to_supported_mode() -> None:
    cap = ModelCapability(json_modes=("json_object",))
    chosen, record = clamp.resolve_json_mode("json_schema", cap)
    assert chosen == "json_object"
    assert record and record.reason == "downgraded_to_supported_mode"

    none_cap = ModelCapability(json_modes=())
    chosen, record = clamp.resolve_json_mode("json_object", none_cap)
    assert chosen is None and record and record.reason == "model_does_not_support_json_mode"


def test_image_batches_respect_model_limit() -> None:
    cap = ModelCapability(max_images_per_request=4)
    assert clamp.plan_image_batches(10, cap) == [4, 4, 2]


def test_embedding_batch_and_truncation() -> None:
    cap = ModelCapability(embedding_max_batch=10, embedding_max_input_tokens=16)
    size, record = clamp.clamp_embedding_batch(32, cap)
    assert size == 10 and record and record.reason == "embedding_max_batch"
    text, truncated = clamp.truncate_embedding_text("x" * 100, cap)
    assert truncated is True and len(text) == 64
