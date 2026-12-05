from __future__ import annotations

from app.agents.director.revision_contracts import (
    ApplyPolicy,
    DetailEditInstruction,
    InstructionConstraints,
    PlanBase,
    RevisionIntent,
    SelectionContext,
    parse_artifact,
)


def _intent() -> RevisionIntent:
    return RevisionIntent(
        raw_text="把开头字幕改口语一点",
        summary="改字幕",
        category="subtitle",
        scope="detail",
        targets=[],
        requested_operations=["update_subtitle"],
    )


def test_detail_constraints_force_structural_forbidden() -> None:
    constraints = InstructionConstraints(forbidden_changes=[])
    assert "add_remove_shots" in constraints.forbidden_changes
    assert "reorder_shots" in constraints.forbidden_changes
    assert "replace_source" in constraints.forbidden_changes


def test_detail_artifact_roundtrips_through_discriminated_union() -> None:
    instruction = DetailEditInstruction(
        instruction_id="ins_test",
        session_id="dsn_test",
        project_id="project_abc123def456",
        base=PlanBase(plan_job_id="job_test", plan_revision=1, editing_revision=2),
        intent=_intent(),
        targets=[],
        apply=ApplyPolicy(),
        human_summary="只改字幕",
    )
    parsed = parse_artifact(instruction.model_dump(mode="json"))
    assert isinstance(parsed, DetailEditInstruction)
    assert parsed.constraints.preserve_shot_list is True


def test_selection_context_defaults() -> None:
    selection = SelectionContext()
    assert selection.item_ids == []
    assert selection.time_range_ms is None