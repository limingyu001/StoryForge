from __future__ import annotations

from app.agents.director.instruction import (
    compose_detail_instruction,
    should_confirm,
    validate_instruction,
)
from app.agents.director.intent_parser import parse_revision_intent
from app.agents.director.revision_contracts import EditTarget
from app.agents.editor.contracts import EditingAgentCapabilities
from revision_helpers import (
    FakeLLM,
    detail_instruction_payload,
    detail_intent_payload,
    make_context,
    make_plan,
)


def test_compose_detail_instruction_keeps_shot_list(
    sample_input, tmp_path
) -> None:
    plan = make_plan(sample_input, tmp_path)
    context = make_context(sample_input, plan)
    shot_key = plan.shots[0].shot_key
    llm = FakeLLM(
        {
            "revision_intent": detail_intent_payload(shot_key=shot_key),
            "detail_instruction": detail_instruction_payload(shot_key=shot_key),
        }
    )
    intent = parse_revision_intent("把开头字幕改口语一点", context, llm)

    instruction = compose_detail_instruction(intent, context, llm)

    assert instruction.kind == "detail_edit"
    assert instruction.constraints.preserve_shot_list is True
    assert "add_remove_shots" in instruction.constraints.forbidden_changes
    checks = {item.check for item in instruction.acceptance}
    assert "shot_list_unchanged" in checks
    assert instruction.session_id == context.session_id

    report = validate_instruction(instruction, context, context.capabilities)
    assert report.ok
    # The bound item was created by the user, so this needs confirmation.
    assert should_confirm(instruction, context) is True


def test_unsupported_category_is_rejected(sample_input, tmp_path) -> None:
    plan = make_plan(sample_input, tmp_path)
    shot_key = plan.shots[0].shot_key
    capabilities = EditingAgentCapabilities(
        supported_detail_categories=["text_overlay"],
        limits={},
    )
    context = make_context(
        sample_input, plan, capabilities=capabilities
    )
    llm = FakeLLM(
        {
            "revision_intent": detail_intent_payload(shot_key=shot_key),
            "detail_instruction": detail_instruction_payload(shot_key=shot_key),
        }
    )
    intent = parse_revision_intent("把开头字幕改口语一点", context, llm)
    instruction = compose_detail_instruction(intent, context, llm)

    report = validate_instruction(instruction, context, capabilities)

    assert report.ok is False
    assert "E702" in report.error_codes()


def test_missing_target_is_rejected(sample_input, tmp_path) -> None:
    plan = make_plan(sample_input, tmp_path)
    context = make_context(sample_input, plan)
    llm = FakeLLM(
        {
            "revision_intent": detail_intent_payload(shot_key=plan.shots[0].shot_key),
            "detail_instruction": detail_instruction_payload(
                shot_key=plan.shots[0].shot_key
            ),
        }
    )
    intent = parse_revision_intent("改字幕", context, llm)
    instruction = compose_detail_instruction(intent, context, llm)

    tampered = instruction.model_copy(deep=True)
    tampered.targets = [EditTarget(type="shot", shot_key="shk_missing")]
    report = validate_instruction(tampered, context)

    assert "E701" in report.error_codes()