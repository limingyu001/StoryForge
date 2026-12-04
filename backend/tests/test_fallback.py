"""Deterministic fallback (docs 2.4)."""

from __future__ import annotations

from app.agents.director.fallback import build_fallback_plan
from app.agents.director.index_view import IndexView
from app.agents.director.validator import normalize_plan, validate_plan


def test_fallback_plan_is_explicitly_degraded_and_legal(sample_input):
    view = IndexView.from_dict(sample_input.index)
    plan = normalize_plan(
        build_fallback_plan(sample_input, view, input_hash="abc"), view
    )

    assert plan.status == "degraded"
    assert plan.degraded_reason
    assert "由规则兜底生成" in plan.self_check.warnings[0]
    assert plan.audio_plan.mode == "native_only"
    assert plan.audio_plan.music_cues == []
    assert plan.text_plan.subtitles == []
    assert all(shot.subtitle is None for shot in plan.shots)
    assert all(shot.evidence_refs.scene_ids for shot in plan.shots)
    assert plan.provenance.model == "fallback"
    assert plan.provenance.input_hash == "abc"

    report = validate_plan(plan, sample_input, view)
    assert report.ok, [(i.rule, i.code, i.message) for i in report.errors]


def test_fallback_respects_max_shots(sample_input):
    strict = sample_input.model_copy(
        update={
            "constraints": sample_input.constraints.model_copy(
                update={"max_shots": 8}
            )
        }
    )
    plan = build_fallback_plan(strict, IndexView.from_dict(sample_input.index))
    assert len(plan.shots) <= 8


def test_fallback_with_no_scenes_warns(sample_input):
    empty = sample_input.model_copy(
        update={"index": {"media": [{"media_id": "m1", "duration_ms": 1000}]}}
    )
    plan = build_fallback_plan(empty, IndexView.from_dict(empty.index))
    assert plan.shots == []
    assert any("没有可用的场景片段" in warning for warning in plan.self_check.warnings)


def test_fallback_clamp_to_source_records_warning(sample_input):
    short = sample_input.model_copy(
        update={
            "index": {
                "media": [{"media_id": "m1", "duration_ms": 60_000}],
                "scenes": [
                    {
                        "scene_id": "scene_0001",
                        "media_id": "m1",
                        "start_ms": 0,
                        "end_ms": 60_000,
                    }
                ],
            },
            "policy": sample_input.policy.model_copy(
                update={"short_source_action": "clamp_to_source"}
            ),
        }
    )
    view = IndexView.from_dict(short.index)
    plan = build_fallback_plan(short, view)
    assert plan.shots
    assert any("clamp_to_source" in w for w in plan.self_check.warnings)
