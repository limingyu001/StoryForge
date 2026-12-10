from __future__ import annotations

import json

from app.agents.editor.brief.application import apply_edit_proposal
from app.agents.editor.brief.contracts import (
    ActBrief,
    AddClip,
    Beat,
    EditProposal,
    StorylineBrief,
    TrimClip,
)
from app.agents.editor.orchestration.llm import LLMResult
from app.agents.editor.service import EditingAgentService
from app.editing.schema import item_timeline_duration_ms
from app.models.project import Project
from app.schemas.editing import TransactionOperation, TransactionRequest


def _brief(
    project_id: str,
    media_id: str,
    *,
    total_duration_ms: int | None = 4000,
    beats: list[Beat] | None = None,
    must_keep: list[str] | None = None,
    must_avoid: list[str] | None = None,
) -> StorylineBrief:
    return StorylineBrief(
        brief_id="brf_test",
        session_id="dsn_test",
        project_id=project_id,
        total_duration_ms=total_duration_ms,
        must_keep=list(must_keep or []),
        must_avoid=list(must_avoid or []),
        acts=[
            ActBrief(
                act_id="act_1",
                target_duration_ms=total_duration_ms or 4000,
                beats=beats
                or [
                    Beat(
                        beat_id="beat_1",
                        target_duration_ms=4000,
                        preferred_media_ids=[media_id],
                        locked_media_ids=[media_id],
                    )
                ],
            )
        ],
    )


def _proposal(
    project_id: str,
    *operations,
    base_editing_revision: int = 0,
    base_sequence_revision: int = 0,
) -> EditProposal:
    return EditProposal(
        proposal_id="prp_apply_test",
        brief_id="brf_test",
        session_id="dsn_test",
        project_id=project_id,
        base_editing_revision=base_editing_revision,
        base_sequence_revision=base_sequence_revision,
        summary="铺一段",
        operations=list(operations),
    )


def _clip(media_id: str, *, start: int = 0, out: int = 4000, beat: str = "beat_1") -> AddClip:
    return AddClip(
        media_id=media_id,
        source_in_ms=0,
        source_out_ms=out,
        timeline_start_ms=start,
        target_beat_id=beat,
    )


def _items(document):
    return [
        item
        for track in document.sequences[0].tracks
        for item in track.items
    ]


def test_apply_proposal_writes_once_and_passes_acceptance(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        result = apply_edit_proposal(
            editing_service=editing_service,
            db=db,
            project=project,
            brief=_brief(project_id, media_id, must_keep=[media_id]),
            proposal=_proposal(project_id, _clip(media_id)),
        )
        assert result.status == "applied", result.issues
        assert result.created_item_ids
        assert result.acceptance["valid"] is True
        assert result.acceptance["beat_coverage"]["beat_1"]["covered"] is True
        assert result.acceptance["duration_delta_ms"] == 0
        assert result.undo_performed is False
        document = editing_service.ensure_document(db, project).document
        # One write: sequence revision moved by exactly one.
        assert document.sequences[0].revision == 2
        assert len(_items(document)) >= 2  # video + linked audio


def test_failed_duration_acceptance_undoes(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        result = apply_edit_proposal(
            editing_service=editing_service,
            db=db,
            project=project,
            brief=_brief(project_id, media_id, total_duration_ms=9000),
            proposal=_proposal(project_id, _clip(media_id, out=4000)),
        )
        assert result.status == "rejected", result.payload()
        assert result.undo_performed is True
        assert any("总时长" in issue for issue in result.issues)
        document = editing_service.ensure_document(db, project).document
        assert _items(document) == []


def test_must_avoid_present_fails_and_undoes(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        result = apply_edit_proposal(
            editing_service=editing_service,
            db=db,
            project=project,
            brief=_brief(
                project_id,
                media_id,
                must_avoid=[media_id],
                must_keep=[media_id],
            ),
            proposal=_proposal(project_id, _clip(media_id)),
        )
        assert result.status == "rejected", result.payload()
        assert result.acceptance["must_avoid_present"] == [media_id]
        assert result.undo_performed is True
        assert _items(editing_service.ensure_document(db, project).document) == []


def test_missing_beat_coverage_fails(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    beats = [
        Beat(beat_id="beat_1", target_duration_ms=2000),
        Beat(beat_id="beat_2", target_duration_ms=2000),
    ]
    brief = _brief(
        project_id, media_id, total_duration_ms=None, beats=beats
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        result = apply_edit_proposal(
            editing_service=editing_service,
            db=db,
            project=project,
            brief=brief,
            proposal=_proposal(project_id, _clip(media_id, out=2000)),
        )
        assert result.status == "rejected", result.payload()
        assert any("beat_2" in issue for issue in result.issues)
        assert result.undo_performed is True


def test_baseline_conflict_does_not_write(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        result = apply_edit_proposal(
            editing_service=editing_service,
            db=db,
            project=project,
            brief=_brief(project_id, media_id),
            proposal=_proposal(
                project_id,
                _clip(media_id),
                base_editing_revision=999,
            ),
        )
        assert result.status == "conflict"
        assert result.undo_performed is False
        assert _items(editing_service.ensure_document(db, project).document) == []


def test_user_edit_conflict_does_not_write(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document = editing_service.ensure_document(db, project).document
        asset_id = next(
            asset.id
            for asset in document.assets.items
            if asset.source.media_id == media_id
        )
        track = document.sequences[0].tracks[0]
        editing_service.execute_transaction(
            db,
            project,
            TransactionRequest(
                operations=[
                    TransactionOperation(
                        op="add_item",
                        payload={
                            "kind": "clip",
                            "asset_id": asset_id,
                            "track_id": track.id,
                            "timeline_start_ms": 0,
                            "source_in_ms": 0,
                            "source_out_ms": 4000,
                            "link_audio": False,
                        },
                    )
                ],
                sequence_id=document.sequences[0].id,
                expected_revision=document.sequences[0].revision,
            ),
        )
        refreshed = editing_service.ensure_document(db, project).document
        user_item = refreshed.sequences[0].tracks[0].items[0]
        result = apply_edit_proposal(
            editing_service=editing_service,
            db=db,
            project=project,
            brief=_brief(project_id, media_id),
            proposal=_proposal(
                project_id,
                TrimClip(item_id=user_item.id, source_out_ms=1000),
            ),
        )
        assert result.status == "conflict", result.payload()
        after = editing_service.ensure_document(db, project).document
        assert item_timeline_duration_ms(
            after.sequences[0].tracks[0].items[0]
        ) == 4000


def test_idempotent_replay_does_not_duplicate(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        proposal = _proposal(project_id, _clip(media_id))
        first = apply_edit_proposal(
            editing_service=editing_service,
            db=db,
            project=project,
            brief=_brief(project_id, media_id),
            proposal=proposal,
        )
        assert first.status == "applied", first.issues
        count = len(_items(editing_service.ensure_document(db, project).document))

        second = apply_edit_proposal(
            editing_service=editing_service,
            db=db,
            project=project,
            brief=_brief(project_id, media_id),
            proposal=proposal,
        )
        assert second.status == "applied"
        assert second.idempotent_replay is True
        assert (
            len(_items(editing_service.ensure_document(db, project).document))
            == count
        )


def test_retry_after_failed_acceptance_can_apply(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        proposal = _proposal(project_id, _clip(media_id, out=4000))
        failed = apply_edit_proposal(
            editing_service=editing_service,
            db=db,
            project=project,
            brief=_brief(project_id, media_id, total_duration_ms=9000),
            proposal=proposal,
        )
        assert failed.status == "rejected"
        assert failed.undo_performed is True

        # The same proposal id may be retried after the failed apply was
        # rolled back; it must write instead of replaying a dead result.
        retried = apply_edit_proposal(
            editing_service=editing_service,
            db=db,
            project=project,
            brief=_brief(project_id, media_id, total_duration_ms=4000),
            proposal=proposal,
        )
        assert retried.status == "applied", retried.payload()
        assert retried.idempotent_replay is False
        assert _items(editing_service.ensure_document(db, project).document)


def test_dry_run_writes_nothing(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        result = apply_edit_proposal(
            editing_service=editing_service,
            db=db,
            project=project,
            brief=_brief(project_id, media_id),
            proposal=_proposal(project_id, _clip(media_id)),
            dry_run=True,
        )
        assert result.status == "dry_run"
        assert result.candidate_id
        assert _items(editing_service.ensure_document(db, project).document) == []


class _StagedLLM:
    """One proposal per staged act, using each beat's target duration."""

    def __init__(self, media_id: str) -> None:
        self.media_id = media_id
        self.cursor = 0
        self.calls = 0
        self.stage_beats: list[list[str]] = []

    def complete(self, *, stage: str, prompt: str, context: dict) -> LLMResult:
        self.calls += 1
        brief = context.get("brief") or {}
        candidates = context.get("candidates") or {}
        beats = [
            beat
            for act in brief.get("acts", [])
            for beat in act.get("beats", [])
        ]
        self.stage_beats.append([beat["beat_id"] for beat in beats])
        clips = []
        for position, beat in enumerate(beats):
            options = candidates.get(beat["beat_id"]) or []
            if not options:
                continue
            # Pick a different candidate per beat so the planner's overlap
            # check is exercised realistically.
            option = options[position % len(options)]
            clips.append(
                {
                    "beat_id": beat["beat_id"],
                    "segment_id": option.get("segment_id"),
                    "media_id": option.get("media_id"),
                    "source_in_ms": option.get("start_ms"),
                    "source_out_ms": option.get("end_ms"),
                    "reason": "first candidate",
                }
            )
        text = json.dumps(
            {
                "action": "clip_plan",
                "summary": "分阶段剪辑",
                "clips": clips,
                "texts": [],
            },
            ensure_ascii=False,
        )
        return LLMResult(text=text, tokens_in=100, tokens_out=100)


class _OneShotLLM:
    def __init__(self, payload: dict) -> None:
        self.payload = payload
        self.calls = 0

    def complete(self, *, stage: str, prompt: str, context: dict) -> LLMResult:
        self.calls += 1
        text = json.dumps(self.payload, ensure_ascii=False)
        return LLMResult(text=text, tokens_in=10, tokens_out=10)


def test_long_build_is_generated_in_stages_and_applied_once(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    beats_1 = [
        Beat(
            beat_id=f"act_1_beat_{i}",
            purpose=f"步骤 {i}",
            target_duration_ms=1000,
        )
        for i in range(1, 5)
    ]
    beats_2 = [
        Beat(
            beat_id=f"act_2_beat_{i}",
            purpose=f"收尾 {i}",
            target_duration_ms=1000,
        )
        for i in range(1, 5)
    ]
    brief = StorylineBrief(
        brief_id="brf_staged",
        session_id="dsn_staged",
        project_id=project_id,
        total_duration_ms=8000,
        acts=[
            ActBrief(
                act_id="act_1",
                purpose="步骤",
                target_duration_ms=4000,
                beats=beats_1,
            ),
            ActBrief(
                act_id="act_2",
                purpose="收尾",
                target_duration_ms=4000,
                beats=beats_2,
            ),
        ],
    )
    llm = _StagedLLM(media_id)
    service = EditingAgentService(
        editing_service=editing_service,
        session_factory=sqlite_factory,
        llm=llm,
        brief_stage_threshold=6,
        brief_stage_max_beats=4,
    )
    with sqlite_factory() as db:
        proposed = service.propose_brief(brief)
        assert proposed["ok"] is True, proposed
        result = proposed["result"]
        assert len(result["stages"]) == 2
        assert llm.calls == 2
        assert llm.stage_beats == [
            [f"act_1_beat_{i}" for i in range(1, 5)],
            [f"act_2_beat_{i}" for i in range(1, 5)],
        ]
        proposal = EditProposal.model_validate(result["proposal"])
        assert len(proposal.operations) == 8
        assert result["proposal_check"]["ok"] is True

        applied = service.apply_brief(proposal, brief=brief)
        assert applied["ok"] is True, applied
        assert applied["result"]["status"] == "applied"
        document = editing_service.ensure_document(
            db, db.get(Project, project_id)
        ).document
        video_items = [
            item
            for track in document.sequences[0].tracks
            if track.type == "video"
            for item in track.items
        ]
        assert len(video_items) == 8
        assert document.sequences[0].revision == 2


def test_service_propose_then_apply(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    payload = {
        "action": "clip_plan",
        "summary": "铺一段",
        "clips": [
            {
                "beat_id": "beat_1",
                "media_id": media_id,
                "source_in_ms": 0,
                "source_out_ms": 4000,
            }
        ],
        "texts": [],
    }
    service = EditingAgentService(
        editing_service=editing_service,
        session_factory=sqlite_factory,
        # Exercise the production path: no separate brief_llm, the shared
        # editing LLM is reused.
        llm=_OneShotLLM(payload),
        brief_llm=None,
    )
    brief = _brief(project_id, media_id)
    proposed = service.propose_brief(brief)
    assert proposed["ok"] is True, proposed
    proposal_payload = proposed["result"]["proposal"]
    assert proposal_payload is not None
    assert proposed["result"]["proposal_check"]["ok"] is True

    proposal = EditProposal.model_validate(proposal_payload)
    applied = service.apply_brief(proposal, brief=brief)
    assert applied["ok"] is True, applied
    assert applied["result"]["status"] == "applied"
    with sqlite_factory() as db:
        document = editing_service.ensure_document(
            db, db.get(Project, project_id)
        ).document
        assert _items(document)