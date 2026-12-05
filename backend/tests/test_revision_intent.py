from __future__ import annotations

from app.agents.director.intent_parser import parse_revision_intent
from app.agents.director.revision_contracts import SelectionContext
from revision_helpers import (
    FakeLLM,
    detail_intent_payload,
    make_context,
    make_plan,
)


def test_intent_parser_keeps_valid_targets(sample_input, tmp_path) -> None:
    plan = make_plan(sample_input, tmp_path)
    context = make_context(sample_input, plan)
    shot_key = plan.shots[0].shot_key
    llm = FakeLLM({"revision_intent": detail_intent_payload(shot_key=shot_key)})

    intent = parse_revision_intent("把开头字幕改口语一点", context, llm)

    assert intent.needs_clarification is False
    assert intent.targets[0].shot_key == shot_key
    assert intent.category == "subtitle"


def test_intent_parser_drops_fabricated_targets_and_asks(
    sample_input, tmp_path
) -> None:
    plan = make_plan(sample_input, tmp_path)
    context = make_context(sample_input, plan)
    llm = FakeLLM(
        {"revision_intent": detail_intent_payload(shot_key="shk_does_not_exist")}
    )

    intent = parse_revision_intent("改一下这个镜头", context, llm)

    assert intent.targets == []
    assert intent.needs_clarification is True
    assert intent.clarification_question


def test_intent_parser_survives_invalid_json(sample_input, tmp_path) -> None:
    plan = make_plan(sample_input, tmp_path)
    context = make_context(sample_input, plan)
    llm = FakeLLM({"revision_intent": "not json"})

    intent = parse_revision_intent("改一下", context, llm)

    assert intent.needs_clarification is True
    assert intent.raw_text == "改一下"


def test_selection_is_used_when_targets_are_empty(sample_input, tmp_path) -> None:
    plan = make_plan(sample_input, tmp_path)
    context = make_context(sample_input, plan)
    context.selection = SelectionContext(item_ids=[context.editing.items[0].item_id])
    payload = detail_intent_payload(shot_key="ignored")
    payload["targets"] = []
    llm = FakeLLM({"revision_intent": payload})

    intent = parse_revision_intent("改这里", context, llm)
    resolved = context.resolve_targets(intent)

    assert intent.needs_clarification is False
    assert resolved
    assert resolved[0].shot_keys == [plan.shots[0].shot_key]