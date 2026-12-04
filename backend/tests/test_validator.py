"""One test per deterministic rule R01-R14."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.agents.director.contracts import SubtitleCue
from app.agents.director.index_view import IndexView
from app.agents.director.llm import StubLLM
from app.agents.director.orchestrator import run_director_job
from app.agents.director.states import DirectorState
from app.agents.director.validator import (
    issues_for_prompt,
    normalize_plan,
    parse_plan,
    validate_plan,
)


def _legal_plan(inp, tmp_path: Path):
    result = run_director_job(inp, editing_dir=tmp_path, llm=StubLLM())
    assert result.state is DirectorState.COMPLETED, result.error_message
    assert result.plan is not None
    return result.plan


def _codes(report) -> set[str]:
    return {issue.code for issue in report.issues}


def test_legal_plan_has_zero_issues(sample_input, tmp_path):
    plan = _legal_plan(sample_input, tmp_path)
    report = validate_plan(plan, sample_input, IndexView.from_dict(sample_input.index))
    assert report.ok, [(i.rule, i.code, i.message) for i in report.errors]


def test_r01_parse_failure_is_e010():
    plan, report = parse_plan("{not json")
    assert plan is None
    assert _codes(report) == {"E010"}


def test_r01_empty_shots(sample_input, tmp_path):
    plan = _legal_plan(sample_input, tmp_path).model_copy(deep=True)
    plan.shots = []
    report = validate_plan(plan, sample_input, IndexView.from_dict(sample_input.index))
    assert "E010" in _codes(report)


def test_r02_out_of_source_bounds(sample_input, tmp_path):
    plan = _legal_plan(sample_input, tmp_path).model_copy(deep=True)
    shot = plan.shots[0]
    shot.source.out_ms = 999_999_999
    report = validate_plan(plan, sample_input, IndexView.from_dict(sample_input.index))
    assert "E011" in _codes(report)


def test_r03_shot_too_short(sample_input, tmp_path):
    plan = _legal_plan(sample_input, tmp_path).model_copy(deep=True)
    shot = plan.shots[0]
    shot.source.out_ms = shot.source.in_ms + 500
    report = validate_plan(plan, sample_input, IndexView.from_dict(sample_input.index))
    assert "E012" in _codes(report)


def test_r04_shot_id_gap(sample_input, tmp_path):
    plan = _legal_plan(sample_input, tmp_path).model_copy(deep=True)
    plan.shots[1].shot_id = "shot_9999"
    report = validate_plan(plan, sample_input, IndexView.from_dict(sample_input.index))
    assert "E013" in _codes(report)


def test_r05_unknown_evidence_id(sample_input, tmp_path):
    plan = _legal_plan(sample_input, tmp_path).model_copy(deep=True)
    plan.shots[0].evidence_refs.scene_ids = ["scene_9999"]
    report = validate_plan(plan, sample_input, IndexView.from_dict(sample_input.index))
    assert "E014" in _codes(report)


def test_r05_empty_evidence_refs(sample_input, tmp_path):
    plan = _legal_plan(sample_input, tmp_path).model_copy(deep=True)
    plan.shots[0].evidence_refs.scene_ids = []
    report = validate_plan(plan, sample_input, IndexView.from_dict(sample_input.index))
    assert "E014" in _codes(report)


def test_r06_nonlinear_requires_montage(sample_input, tmp_path):
    plan = _legal_plan(sample_input, tmp_path).model_copy(deep=True)
    first = plan.shots[0]
    last = plan.shots[-1]
    last.source.media_id = first.source.media_id
    last.source.in_ms = 0
    last.source.out_ms = first.source.out_ms
    report = validate_plan(plan, sample_input, IndexView.from_dict(sample_input.index))
    assert "E015" in _codes(report)
    # Declaring montage makes the same non-linear ordering legal.
    plan.story.structure = "montage"
    assert "E015" not in {
        issue.code
        for issue in validate_plan(
            plan, sample_input, IndexView.from_dict(sample_input.index)
        ).issues
    }


def test_r07_duration_deviation(sample_input, tmp_path):
    plan = _legal_plan(sample_input, tmp_path).model_copy(deep=True)
    plan.shots = plan.shots[: len(plan.shots) // 2]
    report = validate_plan(plan, sample_input, IndexView.from_dict(sample_input.index))
    assert "E016" in _codes(report)


def test_r08_subtitle_too_long(sample_input, tmp_path):
    plan = _legal_plan(sample_input, tmp_path).model_copy(deep=True)
    plan.text_plan.subtitles.append(
        SubtitleCue(
            text="这是一条明显超过二十四字上限的超级长字幕用来触发校验规则",
            shot_id=plan.shots[0].shot_id,
            in_offset_ms=0,
            out_offset_ms=-500,
        )
    )
    report = validate_plan(plan, sample_input, IndexView.from_dict(sample_input.index))
    assert "E017" in _codes(report)


def test_r09_undefined_music_cue(sample_input, tmp_path):
    plan = _legal_plan(sample_input, tmp_path).model_copy(deep=True)
    plan.shots[0].audio.music_cue_id = "cue_missing"
    report = validate_plan(plan, sample_input, IndexView.from_dict(sample_input.index))
    assert "E018" in _codes(report)


def test_r09_native_only_must_have_no_cues(sample_input, tmp_path):
    plan = _legal_plan(sample_input, tmp_path).model_copy(deep=True)
    plan.audio_plan.mode = "native_only"
    report = validate_plan(plan, sample_input, IndexView.from_dict(sample_input.index))
    assert "E018" in _codes(report)


def test_r10_cut_cannot_have_transition(sample_input, tmp_path):
    plan = _legal_plan(sample_input, tmp_path).model_copy(deep=True)
    plan.shots[0].transition_ms = 300
    report = validate_plan(plan, sample_input, IndexView.from_dict(sample_input.index))
    assert "E019" in _codes(report)


def test_r11_too_many_shots(sample_input, tmp_path):
    plan = _legal_plan(sample_input, tmp_path).model_copy(deep=True)
    strict = sample_input.model_copy(
        update={"constraints": sample_input.constraints.model_copy(update={"max_shots": 1})}
    )
    report = validate_plan(plan, strict, IndexView.from_dict(sample_input.index))
    assert "E020" in _codes(report)


def test_r12_overlap_is_warning_only(sample_input, tmp_path):
    plan = _legal_plan(sample_input, tmp_path).model_copy(deep=True)
    first = plan.shots[0]
    plan.shots[1].source.media_id = first.source.media_id
    plan.shots[1].source.in_ms = first.source.in_ms
    plan.shots[1].source.out_ms = first.source.out_ms
    report = validate_plan(plan, sample_input, IndexView.from_dict(sample_input.index))
    assert "E021" in {issue.code for issue in report.warnings}
    assert "E021" not in {issue.code for issue in report.errors}


def test_r13_evidence_owner_mismatch(sample_input, tmp_path):
    plan = _legal_plan(sample_input, tmp_path).model_copy(deep=True)
    shot = plan.shots[0]
    # scene_0001 belongs to media_01 in the fixture.
    shot.evidence_refs.scene_ids = ["scene_0001"]
    shot.source.media_id = "media_03"
    report = validate_plan(plan, sample_input, IndexView.from_dict(sample_input.index))
    assert "E022" in _codes(report)


def test_r14_cue_out_of_timeline_is_warning(sample_input, tmp_path):
    plan = _legal_plan(sample_input, tmp_path).model_copy(deep=True)
    plan.audio_plan.music_cues[0].out_ms = plan.render_spec.total_duration_ms + 10_000
    report = validate_plan(plan, sample_input, IndexView.from_dict(sample_input.index))
    assert "E023" in {issue.code for issue in report.warnings}


def test_normalize_plan_writes_back_calculated_duration(sample_input, tmp_path):
    plan = _legal_plan(sample_input, tmp_path).model_copy(deep=True)
    plan.render_spec.total_duration_ms = 123
    normalised = normalize_plan(plan, IndexView.from_dict(sample_input.index))
    assert normalised.render_spec.total_duration_ms == 600_000
    assert normalised.self_check.coverage > 0


def test_issues_for_prompt_is_deterministic():
    plan, report = parse_plan("{}")
    assert plan is None
    text = issues_for_prompt(report)
    assert text == issues_for_prompt(report)
    assert "R01/E010" in text
