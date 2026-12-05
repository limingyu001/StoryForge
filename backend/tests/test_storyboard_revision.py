from __future__ import annotations

from app.agents.director.revision_contracts import (
    ChangeDecision,
    EditTarget,
    RevisionIntent,
)
from app.agents.director.storyboard_revision import (
    plan_storyboard_revision,
)
from revision_helpers import FakeLLM, make_context, make_plan


def _framework_intent(act_id: str) -> RevisionIntent:
    return RevisionIntent(
        raw_text="把这一幕换掉",
        summary="重规划这一幕",
        category="structure",
        scope="framework",
        targets=[EditTarget(type="act", act_id=act_id)],
        requested_operations=["replace_shots"],
    )


def test_storyboard_revision_preserves_unaffected_shot_keys(
    sample_input, tmp_path
) -> None:
    plan = make_plan(sample_input, tmp_path)
    context = make_context(sample_input, plan)
    affected = "act_2"
    act = next(item for item in plan.story.acts if item.act_id == affected)
    old_shots = [
        shot.model_dump(mode="json")
        for shot in plan.shots
        if shot.act_id == affected
    ]
    new_shots = [dict(item) for item in old_shots]
    new_shots[0]["purpose"] = "修订后的开场"

    llm = FakeLLM(
        {
            "story_revision": {
                "act": act.model_dump(mode="json"),
                "shots": new_shots,
            }
        }
    )
    decision = ChangeDecision(
        scope="framework",
        affected_act_ids=[affected],
        affected_shot_keys=[shot["shot_key"] for shot in old_shots],
    )

    result = plan_storyboard_revision(
        _framework_intent(affected), decision, context, llm
    )

    assert result is not None
    new_plan = result.plan
    assert new_plan.plan_revision == plan.plan_revision + 1
    assert new_plan.parent_plan_revision == plan.plan_revision

    old_act1_keys = {
        shot.shot_key for shot in plan.shots if shot.act_id == "act_1"
    }
    new_act1_keys = {
        shot.shot_key for shot in new_plan.shots if shot.act_id == "act_1"
    }
    assert new_act1_keys == old_act1_keys

    revised = next(
        shot for shot in new_plan.shots if shot.act_id == affected
    )
    assert revised.purpose == "修订后的开场"
    assert result.artifact.affected_shot_keys
    assert result.artifact.intent.raw_text == "把这一幕换掉"
    assert result.plan.story.acts


def test_storyboard_revision_without_valid_target_returns_none(
    sample_input, tmp_path
) -> None:
    plan = make_plan(sample_input, tmp_path)
    context = make_context(sample_input, plan)
    decision = ChangeDecision(scope="framework")
    intent = RevisionIntent(
        raw_text="改一下",
        summary="改一下",
        category="structure",
        scope="framework",
        targets=[],
    )

    result = plan_storyboard_revision(intent, decision, context, FakeLLM())

    assert result is None