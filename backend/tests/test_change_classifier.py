from __future__ import annotations

from app.agents.director.change_classifier import classify_change
from app.agents.director.revision_contracts import EditTarget, RevisionIntent
from revision_helpers import FakeLLM, make_context, make_plan


def _intent(shot_key: str, operations: list[str]) -> RevisionIntent:
    if "update_subtitle" in operations:
        category = "subtitle"
    elif "retime_shots" in operations:
        category = "pacing"
    else:
        category = "structure"
    return RevisionIntent(
        raw_text="测试",
        summary="测试",
        category=category,
        scope="unclear",
        requested_operations=operations,
    )


def test_structural_operations_override_detail_model_answer(
    sample_input, tmp_path
) -> None:
    plan = make_plan(sample_input, tmp_path)
    context = make_context(sample_input, plan)
    intent = _intent(plan.shots[0].shot_key, ["remove_shots"])
    intent.targets = [EditTarget(type="shot", shot_key=plan.shots[0].shot_key)]
    llm = FakeLLM(
        {"change_classify": {"scope": "detail", "rationale": "model says detail"}}
    )

    decision = classify_change(intent, context, llm)

    assert decision.scope == "framework"


def test_detail_operations_downgrade_framework_model_answer(
    sample_input, tmp_path
) -> None:
    plan = make_plan(sample_input, tmp_path)
    context = make_context(sample_input, plan)
    from app.agents.director.revision_contracts import EditTarget

    intent = _intent(plan.shots[0].shot_key, ["update_subtitle"])
    intent.targets = [EditTarget(type="shot", shot_key=plan.shots[0].shot_key)]
    llm = FakeLLM(
        {"change_classify": {"scope": "framework", "rationale": "model says framework"}}
    )

    decision = classify_change(intent, context, llm)

    assert decision.scope == "detail"


def test_mixed_operations_become_mixed(sample_input, tmp_path) -> None:
    plan = make_plan(sample_input, tmp_path)
    context = make_context(sample_input, plan)
    from app.agents.director.revision_contracts import EditTarget

    intent = _intent(plan.shots[0].shot_key, ["remove_shots", "update_subtitle"])
    intent.targets = [EditTarget(type="shot", shot_key=plan.shots[0].shot_key)]
    llm = FakeLLM({"change_classify": {"scope": "detail"}})

    decision = classify_change(intent, context, llm)

    assert decision.scope == "mixed"


def test_unclear_intent_requires_clarification(sample_input, tmp_path) -> None:
    plan = make_plan(sample_input, tmp_path)
    context = make_context(sample_input, plan)
    intent = RevisionIntent(
        raw_text="改一下开头",
        summary="改一下开头",
        category="other",
        scope="unclear",
        needs_clarification=True,
        clarification_question="你想改什么？",
    )
    llm = FakeLLM()

    decision = classify_change(intent, context, llm)

    assert decision.scope == "unclear"
    assert decision.requires_clarification is True
    assert decision.question