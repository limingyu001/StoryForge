"""Contract models and the pure state-transition table."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.agents.director.contracts import (
    Constraints,
    DirectorInput,
    DirectorPlan,
    EvidenceRefs,
    Shot,
    Source,
)
from app.agents.director.states import (
    DirectorEvent,
    DirectorState,
    IllegalTransitionError,
    StateTrace,
    TransitionContext,
    resolve,
)


def test_input_defaults_match_long_form_spec(sample_index):
    inp = DirectorInput(
        job_id="job_1", project_id="project_abc123def456", index=sample_index
    )
    assert inp.schema_version == "1.0"
    assert inp.intent.target_duration_ms == 600_000
    assert inp.intent.aspect_ratio == "16:9"
    assert inp.policy.narrative_preset == "chronological"
    assert inp.constraints.min_shot_ms == 2_000
    assert inp.constraints.max_shot_ms == 30_000
    assert inp.constraints.max_shots == 150
    assert inp.constraints.target_acts == 5
    assert inp.constraints.max_subtitle_chars == 24
    assert inp.policy.hitl is False


def test_input_rejects_unknown_top_level_key(sample_index):
    with pytest.raises(ValidationError):
        DirectorInput(
            job_id="job_1",
            project_id="project_abc123def456",
            index=sample_index,
            unexpected="x",  # type: ignore[call-arg]
        )


def test_constraints_validate_coherence():
    with pytest.raises(ValidationError):
        Constraints(min_shot_ms=40_000, max_shot_ms=30_000)
    with pytest.raises(ValidationError):
        Constraints(target_acts=0)


def test_shot_screen_duration_uses_speed():
    shot = Shot(
        shot_id="shot_0001",
        act_id="act_1",
        source=Source(media_id="m", in_ms=0, out_ms=10_000),
        role="build",
        purpose="",
        evidence_refs=EvidenceRefs(scene_ids=["s"]),
        speed=2.0,
    )
    assert shot.source_ms == 10_000
    assert shot.screen_ms == 5_000


def test_source_requires_in_before_out():
    with pytest.raises(ValidationError):
        Source(media_id="m", in_ms=100, out_ms=100)


def test_degraded_plan_requires_reason():
    with pytest.raises(ValidationError):
        DirectorPlan(
            job_id="job_1",
            project_id="project_abc123def456",
            status="degraded",
            degraded_reason=None,
            brief={},
            story={},
        )


@pytest.mark.parametrize(
    ("state", "event", "ctx", "expected"),
    [
        (DirectorState.QUEUED, DirectorEvent.START, TransitionContext(), DirectorState.LOADING),
        (DirectorState.LOADING, DirectorEvent.LOADED, TransitionContext(), DirectorState.BRIEFING),
        (
            DirectorState.LOADING,
            DirectorEvent.SOURCE_TOO_SHORT,
            TransitionContext(short_source_action="fail_fast"),
            DirectorState.FAILED,
        ),
        (
            DirectorState.LOADING,
            DirectorEvent.SOURCE_TOO_SHORT,
            TransitionContext(short_source_action="clamp_to_source"),
            DirectorState.BRIEFING,
        ),
        (
            DirectorState.VALIDATING,
            DirectorEvent.VALID,
            TransitionContext(hitl=True),
            DirectorState.AWAITING_REVIEW,
        ),
        (
            DirectorState.VALIDATING,
            DirectorEvent.VALID,
            TransitionContext(hitl=False),
            DirectorState.COMPLETED,
        ),
        (
            DirectorState.VALIDATING,
            DirectorEvent.INVALID,
            TransitionContext(repair=0),
            DirectorState.REPAIRING,
        ),
        (
            DirectorState.VALIDATING,
            DirectorEvent.INVALID,
            TransitionContext(repair=2),
            DirectorState.COMPLETED,
        ),
        (
            DirectorState.REPAIRING,
            DirectorEvent.REPAIRED,
            TransitionContext(),
            DirectorState.VALIDATING,
        ),
        (
            DirectorState.AWAITING_REVIEW,
            DirectorEvent.REJECTED,
            TransitionContext(revision=1),
            DirectorState.PLANNING,
        ),
        (
            DirectorState.AWAITING_REVIEW,
            DirectorEvent.REJECTED,
            TransitionContext(revision=2),
            DirectorState.FAILED,
        ),
        (DirectorState.SCRIPTING, DirectorEvent.CANCEL, TransitionContext(), DirectorState.CANCELLED),
        (DirectorState.PLANNING, DirectorEvent.TIMEOUT, TransitionContext(), DirectorState.FAILED),
        (DirectorState.SCRIPTING, DirectorEvent.ACT_DONE, TransitionContext(), DirectorState.SCRIPTING),
    ],
)
def test_transition_table(state, event, ctx, expected):
    assert resolve(state, event, ctx).target == expected


def test_illegal_transition_raises():
    with pytest.raises(IllegalTransitionError):
        resolve(DirectorState.QUEUED, DirectorEvent.VALID)


def test_act_done_loop_is_not_recorded_as_event():
    trace = StateTrace()
    transition = resolve(DirectorState.SCRIPTING, DirectorEvent.ACT_DONE)
    trace.append(DirectorState.SCRIPTING, transition)
    assert trace.entries == []
    assert trace.next_seq == 1

    public = resolve(DirectorState.SCRIPTING, DirectorEvent.ALL_ACTS_DONE)
    trace.append(DirectorState.SCRIPTING, public)
    assert len(trace.entries) == 1
    assert trace.entries[0].to_state is DirectorState.VALIDATING
