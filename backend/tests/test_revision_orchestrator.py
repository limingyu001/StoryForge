from __future__ import annotations

import re

from app.agents.director.revision_orchestrator import (
    DirectorRevisionOrchestrator,
)
from app.agents.director.revision_contracts import (
    DetailEditInstruction,
    StoryboardRevision,
)
from revision_helpers import (
    FakeLLM,
    detail_instruction_payload,
    detail_intent_payload,
    framework_intent_payload,
    make_context,
    make_editing_view,
    make_plan,
)


def _act_shots(plan, act_id: str) -> list[dict]:
    return [
        shot.model_dump(mode="json")
        for shot in plan.shots
        if shot.act_id == act_id
    ]


def test_detail_turn_returns_instruction_without_shot_list(
    sample_input, tmp_path
) -> None:
    plan = make_plan(sample_input, tmp_path)
    context = make_context(sample_input, plan)
    shot_key = plan.shots[0].shot_key
    llm = FakeLLM(
        {
            "revision_intent": detail_intent_payload(shot_key=shot_key),
            "change_classify": {"scope": "detail"},
            "detail_instruction": detail_instruction_payload(shot_key=shot_key),
        }
    )

    turn = DirectorRevisionOrchestrator(llm).handle_message(
        "把开头字幕改口语一点", None, context
    )

    assert turn.result.artifacts
    artifact = turn.result.artifacts[0]
    assert isinstance(artifact, DetailEditInstruction)
    assert artifact.constraints.preserve_shot_list is True
    assert turn.plan is None
    assert "不改镜头列表" in turn.result.message
    # The model echoed a placeholder id; it must never become a DB primary key.
    assert artifact.instruction_id != "ins_test"
    assert re.fullmatch(r"ins_[0-9a-f]{12}", artifact.instruction_id)


def test_framework_turn_returns_revised_shot_list(
    sample_input, tmp_path
) -> None:
    plan = make_plan(sample_input, tmp_path)
    context = make_context(sample_input, plan)
    act_id = "act_2"
    act = next(item for item in plan.story.acts if item.act_id == act_id)
    shots = _act_shots(plan, act_id)
    shots[0]["purpose"] = "重写后的镜头"
    llm = FakeLLM(
        {
            "revision_intent": framework_intent_payload(act_id=act_id),
            "change_classify": {"scope": "framework"},
            "story_revision": {
                "act": act.model_dump(mode="json"),
                "shots": shots,
            },
        }
    )

    turn = DirectorRevisionOrchestrator(llm).handle_message(
        "把这一幕换掉", None, context
    )

    assert turn.result.artifacts
    artifact = turn.result.artifacts[0]
    assert isinstance(artifact, StoryboardRevision)
    assert artifact.affected_shot_keys
    assert turn.plan is not None
    assert turn.plan.plan_revision == plan.plan_revision + 1
    assert "改变镜头列表" in turn.result.message


def test_apply_current_plan_creates_a_first_cut_artifact(
    sample_input, tmp_path
) -> None:
    plan = make_plan(sample_input, tmp_path)
    editing = make_editing_view(plan, bind_first_shot=False)
    context = make_context(sample_input, plan, editing=editing)
    payload = {
        "raw_text": "按现在的故事线开始剪辑",
        "summary": "按当前故事线执行剪辑",
        "category": "structure",
        "scope": "framework",
        "targets": [],
        "desired_outcome": {"description": "生成或应用现有时间线"},
        "requested_operations": [
            "apply_current_plan",
            "start_editing",
            "generate_timeline",
        ],
        "needs_clarification": False,
        "confidence": 0.9,
    }
    llm = FakeLLM({"revision_intent": payload})

    turn = DirectorRevisionOrchestrator(llm).handle_message(
        "按现在的故事线开始剪辑", None, context
    )

    assert turn.result.needs_clarification is False
    assert turn.result.status == "awaiting_apply"
    assert llm.calls == ["revision_intent"]
    artifact = turn.result.artifacts[0]
    assert isinstance(artifact, StoryboardRevision)
    assert artifact.plan_revision == plan.plan_revision
    assert len(artifact.shots) == len(plan.shots)
    assert artifact.apply.confirm_required is False
    assert "首剪" in artifact.human_summary


def test_structure_intent_is_never_routed_to_detail(
    sample_input, tmp_path
) -> None:
    plan = make_plan(sample_input, tmp_path)
    context = make_context(sample_input, plan)
    act_id = "act_2"
    act = next(item for item in plan.story.acts if item.act_id == act_id)
    shots = _act_shots(plan, act_id)
    payload = framework_intent_payload(act_id=act_id)
    # No explicit structural operation: the guard must use the category.
    payload["requested_operations"] = []
    llm = FakeLLM(
        {
            "revision_intent": payload,
            "change_classify": {"scope": "detail"},
            "story_revision": {
                "act": act.model_dump(mode="json"),
                "shots": shots,
            },
        }
    )

    turn = DirectorRevisionOrchestrator(llm).handle_message(
        "按现在的故事线开始剪辑", None, context
    )

    assert turn.result.needs_clarification is False
    assert turn.result.artifacts
    assert isinstance(turn.result.artifacts[0], StoryboardRevision)


def test_clarification_does_not_call_more_stages(
    sample_input, tmp_path
) -> None:
    plan = make_plan(sample_input, tmp_path)
    context = make_context(sample_input, plan)
    payload = detail_intent_payload(shot_key=plan.shots[0].shot_key)
    payload["needs_clarification"] = True
    payload["clarification_question"] = "你想改哪一段？"
    llm = FakeLLM({"revision_intent": payload})

    turn = DirectorRevisionOrchestrator(llm).handle_message(
        "改一下", None, context
    )

    assert turn.result.needs_clarification is True
    assert turn.result.artifacts == []
    assert llm.calls == ["revision_intent"]


def test_mixed_turn_returns_two_artifacts(sample_input, tmp_path) -> None:
    plan = make_plan(sample_input, tmp_path)
    context = make_context(sample_input, plan)
    act_id = "act_2"
    act = next(item for item in plan.story.acts if item.act_id == act_id)
    shots = _act_shots(plan, act_id)
    detail_shot_key = next(
        shot.shot_key for shot in plan.shots if shot.act_id == "act_1"
    )
    payload = framework_intent_payload(act_id=act_id)
    payload["scope"] = "mixed"
    payload["category"] = "subtitle"
    payload["requested_operations"] = ["replace_shots", "update_subtitle"]
    payload["targets"] = [
        {"type": "act", "scope": "framework", "act_id": act_id},
        {"type": "shot", "scope": "detail", "shot_key": detail_shot_key},
    ]
    llm = FakeLLM(
        {
            "revision_intent": payload,
            "change_classify": {"scope": "mixed"},
            "story_revision": {
                "act": act.model_dump(mode="json"),
                "shots": shots,
            },
            "detail_instruction": detail_instruction_payload(
                shot_key=detail_shot_key
            ),
        }
    )

    turn = DirectorRevisionOrchestrator(llm).handle_message(
        "换掉第二幕，同时改开头字幕", None, context
    )

    kinds = {artifact.kind for artifact in turn.result.artifacts}
    assert kinds == {"storyboard_revision", "detail_edit"}
    assert turn.plan is not None