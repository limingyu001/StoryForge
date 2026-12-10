from __future__ import annotations

import json

from app.agents.editor.brief.budget import BriefBudget
from app.agents.editor.brief.contracts import (
    ActBrief,
    Beat,
    StorylineBrief,
)
from app.agents.editor.brief.planner import (
    BriefPlanner,
    ClipPlanResponse,
    PlannedClip,
    build_beat_candidates,
    plan_to_operations,
    validate_clip_plan,
)
from app.agents.editor.orchestration.llm import LLMResult
from app.models.analysis import AnalysisChunk
from app.models.project import Project


class _RepairingLLM:
    def __init__(self, first: dict, second: dict | None = None) -> None:
        self.first = first
        self.second = second
        self.calls = 0

    def complete(self, *, stage: str, prompt: str, context: dict) -> LLMResult:
        self.calls += 1
        payload = self.first if self.calls == 1 else self.second
        if payload is None:
            payload = {"action": "clip_plan", "clips": []}
        text = json.dumps(payload, ensure_ascii=False)
        return LLMResult(text=text, tokens_in=100, tokens_out=100)


def _brief(project_id: str, media_id: str) -> StorylineBrief:
    return StorylineBrief(
        brief_id="brf_planner",
        session_id="dsn_planner",
        project_id=project_id,
        total_duration_ms=3000,
        acts=[
            ActBrief(
                act_id="act_1",
                target_duration_ms=3000,
                beats=[
                    Beat(
                        beat_id="beat_1",
                        purpose="山林果实",
                        target_duration_ms=3000,
                        preferred_media_ids=[media_id],
                    )
                ],
            )
        ],
    )


def _seed_chunks(sqlite_factory, analysis_run: str, media_id: str) -> None:
    with sqlite_factory() as db:
        db.add_all(
            [
                AnalysisChunk(
                    run_id=analysis_run,
                    project_id="project_" + "a" * 12,
                    media_id=media_id,
                    chunk_key="moment_1",
                    kind="moment",
                    ref="/key_moments/0",
                    text="青褐色果实从树枝上被摘下，山林环境清晰",
                    text_sha256="1" * 64,
                    chunk_metadata={"tags": ["果实"]},
                    is_active=True,
                    start_ms=1000,
                    end_ms=4000,
                ),
                AnalysisChunk(
                    run_id=analysis_run,
                    project_id="project_" + "a" * 12,
                    media_id=media_id,
                    chunk_key="scene_2",
                    kind="scene",
                    ref="/scenes/0",
                    text="远处山雾与天空",
                    text_sha256="2" * 64,
                    chunk_metadata={},
                    is_active=True,
                    start_ms=10_000,
                    end_ms=13_000,
                ),
            ]
        )
        db.commit()


def test_candidates_rank_and_exclude_used_ranges(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    _seed_chunks(sqlite_factory, analysis_run, media_id)
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document = editing_service.ensure_document(db, project).document
        beat = _brief(project_id, media_id).acts[0].beats[0]
        candidates = build_beat_candidates(
            db,
            project_id=project_id,
            document=document,
            beat=beat,
        )
        assert candidates
        assert candidates[0]["segment_id"]
        assert candidates[0]["start_ms"] == 1000
        assert "果实" in candidates[0]["description"]

        filtered = build_beat_candidates(
            db,
            project_id=project_id,
            document=document,
            beat=beat,
            exclude_ranges=[(media_id, 0, 5000)],
        )
        # The fully-covered moment/scene candidates are removed; a window
        # with only partial shared context may remain.
        assert all(
            c.get("segment_id") != candidates[0]["segment_id"]
            for c in filtered
        )


def test_validate_plan_requires_every_beat_and_known_candidate() -> None:
    project_id = "project_" + "a" * 12
    brief = _brief(project_id, "media_" + "b" * 12)
    candidates = {
        "beat_1": [
            {
                "segment_id": "seg_run_abc:scene_1",
                "media_id": "media_" + "b" * 12,
                "start_ms": 0,
                "end_ms": 3000,
            }
        ]
    }
    plan = ClipPlanResponse(
        clips=[
            PlannedClip(
                beat_id="beat_1",
                segment_id="seg_not_a_candidate",
            )
        ]
    )
    issues = validate_clip_plan(plan, brief, candidates)
    assert any("不在候选" in issue for issue in issues)

    missing = ClipPlanResponse(clips=[])
    issues = validate_clip_plan(missing, brief, candidates)
    assert any("beat_1" in issue for issue in issues)


def test_short_beat_and_partial_overlap_are_allowed() -> None:
    project_id = "project_" + "a" * 12
    media_id = "media_" + "b" * 12
    brief = StorylineBrief(
        brief_id="brf_overlap",
        session_id="dsn_overlap",
        project_id=project_id,
        total_duration_ms=5000,
        acts=[
            ActBrief(
                act_id="act_1",
                target_duration_ms=5000,
                beats=[
                    Beat(
                        beat_id="beat_1",
                        target_duration_ms=2500,
                        preferred_media_ids=[media_id],
                    ),
                    Beat(
                        beat_id="beat_2",
                        target_duration_ms=2500,
                        preferred_media_ids=[media_id],
                    ),
                ],
            )
        ],
    )
    candidate = {
        "segment_id": None,
        "media_id": media_id,
        "start_ms": 0,
        "end_ms": 5000,
        "kind": "asset",
        "description": "video.mp4",
    }
    candidates = {"beat_1": [candidate], "beat_2": [candidate]}
    # A 1s insert for a 2.5s beat is allowed, and a 25% shared context is not
    # a duplicate. Neither should block the plan.
    plan = ClipPlanResponse(
        clips=[
            PlannedClip(
                beat_id="beat_1",
                media_id=media_id,
                source_in_ms=0,
                source_out_ms=1000,
            ),
            PlannedClip(
                beat_id="beat_2",
                media_id=media_id,
                source_in_ms=1500,
                source_out_ms=3500,
            ),
        ]
    )
    assert validate_clip_plan(plan, brief, candidates) == []

    near_duplicate = ClipPlanResponse(
        clips=[
            PlannedClip(
                beat_id="beat_1",
                media_id=media_id,
                source_in_ms=0,
                source_out_ms=2000,
            ),
            PlannedClip(
                beat_id="beat_2",
                media_id=media_id,
                source_in_ms=0,
                source_out_ms=1800,
            ),
        ]
    )
    issues = validate_clip_plan(near_duplicate, brief, candidates)
    assert any("几乎相同" in issue for issue in issues)


def test_planner_repairs_once_and_expands_to_operations() -> None:
    project_id = "project_" + "a" * 12
    media_id = "media_" + "b" * 12
    brief = _brief(project_id, media_id)
    candidates = {
        "beat_1": [
            {
                "segment_id": None,
                "media_id": media_id,
                "start_ms": 0,
                "end_ms": 3000,
                "kind": "asset",
                "description": "video.mp4",
            }
        ]
    }
    invalid = {
        "action": "clip_plan",
        "clips": [
            {
                "beat_id": "beat_1",
                "segment_id": "seg_hallucinated",
            }
        ],
    }
    valid = {
        "action": "clip_plan",
        "summary": "选第一段",
        "clips": [
            {
                "beat_id": "beat_1",
                "media_id": media_id,
                "source_in_ms": 0,
                "source_out_ms": 3000,
            }
        ],
        "texts": [],
    }
    llm = _RepairingLLM(invalid, valid)
    planner = BriefPlanner(
        llm,
        budget=BriefBudget(
            max_llm_calls=3,
            max_tool_calls=0,
            max_searches=0,
            max_total_tokens=60_000,
        ),
    )
    result = planner.plan_stage(brief, candidates)
    assert result.ok is True
    assert result.attempts == 2
    assert llm.calls == 2
    assert result.errors
    operations = plan_to_operations(result.plan)
    assert len(operations) == 1
    assert operations[0].target_beat_id == "beat_1"
    assert operations[0].media_id == media_id