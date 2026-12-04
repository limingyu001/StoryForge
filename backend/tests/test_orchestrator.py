"""End-to-end orchestrator behaviour: state machine, checkpoint, repair,
degradation, idempotency hash, cost ceiling, cancellation and HITL.
"""

from __future__ import annotations

import json
from pathlib import Path

from app.agents.director.contracts import DirectorInput
from app.agents.director.index_view import IndexView
from app.agents.director.llm import CallableLLM, StubLLM
from app.agents.director.orchestrator import (
    DirectorOrchestrator,
    compute_input_hash,
    run_director_job,
)
from app.agents.director.states import DirectorState
from app.agents.director.validator import validate_plan


def _events(result) -> list[tuple[str, str]]:
    return [(event["event"], event["to_state"]) for event in result.events]


def test_full_run_completes_with_legal_plan(sample_input, tmp_path):
    result = run_director_job(sample_input, editing_dir=tmp_path, llm=StubLLM())
    assert result.state is DirectorState.COMPLETED
    assert result.error_code is None
    assert result.degraded is False
    assert result.published is True
    assert result.plan is not None
    assert len(result.plan.shots) == 25
    assert result.plan.render_spec.total_duration_ms == 600_000
    report = validate_plan(
        result.plan, sample_input, IndexView.from_dict(sample_input.index)
    )
    assert report.ok
    assert (tmp_path / "director_plan.json").is_file()
    assert (tmp_path / "plan.v1.json").is_file()
    assert (tmp_path / "plan.latest.json").is_file()


def test_act_loop_emits_no_transition_events(sample_input, tmp_path):
    result = run_director_job(sample_input, editing_dir=tmp_path, llm=StubLLM())
    assert _events(result) == [
        ("START", "loading"),
        ("LOADED", "briefing"),
        ("BRIEF_READY", "planning"),
        ("STRUCTURE_READY", "scripting"),
        ("ALL_ACTS_DONE", "validating"),
        ("VALID", "completed"),
    ]
    # ACT_DONE is an internal loop: act checkpoints exist, events do not.
    assert sorted(p.stem for p in (tmp_path / "_checkpoint" / "acts").glob("*.json")) == [
        "act_1",
        "act_2",
        "act_3",
        "act_4",
        "act_5",
    ]


def test_repair_back_edge(sample_input, tmp_path):
    def responder(stage, prompt, ctx):
        if stage == "scripting":
            return json.dumps({"shots": []})  # triggers R01 / E010
        if stage == "repairing":
            return json.dumps({"shots": ctx["shots"]})
        return StubLLM().complete(stage=stage, prompt=prompt, context=ctx).text

    result = run_director_job(
        sample_input, editing_dir=tmp_path, llm=CallableLLM(responder)
    )
    assert result.state is DirectorState.COMPLETED
    assert result.repair_attempts == 1
    assert result.degraded is False
    assert ("INVALID", "repairing") in _events(result)
    assert ("REPAIRED", "validating") in _events(result)


def test_degrade_after_repair_budget_exhausted(sample_input, tmp_path):
    def always_bad(stage, prompt, ctx):
        if stage in ("scripting", "repairing"):
            return json.dumps({"shots": []})
        return StubLLM().complete(stage=stage, prompt=prompt, context=ctx).text

    result = run_director_job(
        sample_input, editing_dir=tmp_path, llm=CallableLLM(always_bad)
    )
    assert result.state is DirectorState.COMPLETED
    assert result.degraded is True
    assert result.error_code == "E301"
    assert result.repair_attempts == 2
    assert result.plan.status == "degraded"
    assert result.plan.degraded_reason
    assert ("INVALID", "completed") in _events(result)


def test_input_hash_is_stable_and_sensitive(sample_input):
    view = IndexView.from_dict(sample_input.index)
    first = compute_input_hash(sample_input, view)
    assert first == compute_input_hash(sample_input, view)

    different_intent = sample_input.model_copy(
        update={
            "intent": sample_input.intent.model_copy(
                update={"raw_text": "换成完全不同的需求"}
            )
        }
    )
    assert compute_input_hash(different_intent, view) != first

    changed_index = json.loads(json.dumps(sample_input.index))
    changed_index["generated_at_utc"] = "2026-12-05T00:00:00Z"
    assert compute_input_hash(sample_input, IndexView.from_dict(changed_index)) != first


def test_cost_ceiling_fails_fast(sample_input, tmp_path):
    inp = sample_input.model_copy(
        update={
            "constraints": sample_input.constraints.model_copy(
                update={"max_cost_usd": 0.001}
            )
        }
    )
    result = run_director_job(inp, editing_dir=tmp_path, llm=StubLLM())
    assert result.state is DirectorState.FAILED
    assert result.error_code == "E401"


def test_dry_run_stops_at_validating(sample_input, tmp_path):
    inp = sample_input.model_copy(
        update={"policy": sample_input.policy.model_copy(update={"dry_run": True})}
    )
    result = run_director_job(inp, editing_dir=tmp_path, llm=StubLLM())
    assert result.state is DirectorState.VALIDATING
    assert result.published is False
    assert not (tmp_path / "plan.latest.json").exists()
    assert result.plan is not None


def test_cooperative_cancel(sample_input, tmp_path):
    calls = {"n": 0}

    def cancel_check() -> bool:
        calls["n"] += 1
        return calls["n"] >= 2

    result = run_director_job(
        sample_input,
        editing_dir=tmp_path,
        llm=StubLLM(),
        cancel_check=cancel_check,
    )
    assert result.state is DirectorState.CANCELLED
    assert result.published is False
    assert ("CANCEL", "cancelled") in _events(result)


def test_checkpoint_resume_skips_completed_acts(sample_input, tmp_path):
    run_director_job(sample_input, editing_dir=tmp_path, llm=StubLLM())
    second_llm = StubLLM()
    result = run_director_job(
        sample_input, editing_dir=tmp_path, llm=second_llm
    )
    assert result.state is DirectorState.COMPLETED
    assert "scripting" not in second_llm.calls
    assert any("复用幕级 checkpoint" in w for w in result.warnings)


def test_short_source_fail_fast(sample_input, tmp_path):
    short_index = {
        "media": [{"media_id": "m1", "duration_ms": 100_000}],
        "scenes": [
            {"scene_id": "s1", "media_id": "m1", "start_ms": 0, "end_ms": 100_000}
        ],
    }
    inp = sample_input.model_copy(update={"index": short_index})
    result = run_director_job(inp, editing_dir=tmp_path, llm=StubLLM())
    assert result.state is DirectorState.FAILED
    assert result.error_code == "E102"


def test_clamp_to_source_reduces_target(sample_input, tmp_path):
    short_index = {
        "media": [{"media_id": "m1", "duration_ms": 100_000}],
        "scenes": [
            {"scene_id": "s1", "media_id": "m1", "start_ms": 0, "end_ms": 100_000}
        ],
    }
    inp = sample_input.model_copy(
        update={
            "index": short_index,
            "policy": sample_input.policy.model_copy(
                update={"short_source_action": "clamp_to_source"}
            ),
        }
    )
    result = run_director_job(inp, editing_dir=tmp_path, llm=StubLLM())
    assert result.state is DirectorState.COMPLETED
    assert any("clamp_to_source" in w for w in result.warnings)
    assert result.plan.render_spec.total_duration_ms < 600_000


def test_truncated_index_produces_warning(sample_input, tmp_path):
    index = json.loads(json.dumps(sample_input.index))
    index["truncated"] = True
    inp = sample_input.model_copy(update={"index": index})
    result = run_director_job(inp, editing_dir=tmp_path, llm=StubLLM())
    assert result.state is DirectorState.COMPLETED
    assert any("truncated" in w for w in result.warnings)


def test_hitl_review_approve_and_reject(sample_input, tmp_path):
    inp = sample_input.model_copy(
        update={"policy": sample_input.policy.model_copy(update={"hitl": True})}
    )
    pending = run_director_job(inp, editing_dir=tmp_path, llm=StubLLM())
    assert pending.state is DirectorState.AWAITING_REVIEW
    assert (tmp_path / "plan.pending.json").is_file()

    approved = run_director_job(
        inp,
        editing_dir=tmp_path,
        llm=StubLLM(),
        start_state=DirectorState.AWAITING_REVIEW,
        start_seq=pending.trace[-1].seq,
        existing_plan=pending.plan,
        review_action="approve",
    )
    assert approved.state is DirectorState.COMPLETED
    assert ("APPROVED", "completed") in _events(approved)

    rejected = run_director_job(
        inp,
        editing_dir=tmp_path,
        llm=StubLLM(),
        start_state=DirectorState.AWAITING_REVIEW,
        start_seq=approved.trace[-1].seq,
        existing_plan=approved.plan,
        review_action="reject",
        feedback="节奏再慢一点",
    )
    assert rejected.state is DirectorState.AWAITING_REVIEW
    assert rejected.revision_count == 1
    assert ("REJECTED", "planning") in _events(rejected)
