from __future__ import annotations

import pytest

from app.agents.editor.brief.candidate import (
    CandidateStore,
    build_candidate,
    make_proposal_checker,
    read_candidate_item,
    read_candidate_timeline,
)
from app.agents.editor.brief.compiler import (
    ProposalCompileError,
    compile_edit_proposal,
)
from app.agents.editor.brief.contracts import (
    AddClip,
    AddEffect,
    AddPip,
    AddText,
    AddTransition,
    Beat,
    EditProposal,
    MoveClip,
    ReplaceClipSource,
    SetAudio,
    SetFraming,
    SetSpeed,
    SplitClip,
    StorylineBrief,
    TrimClip,
    ActBrief,
)
from app.editing.schema import item_timeline_duration_ms
from app.models.project import Project
from app.schemas.editing import TransactionOperation, TransactionRequest


def _proposal(*operations, project_id: str = "project_" + "a" * 12) -> EditProposal:
    return EditProposal(
        proposal_id="prp_test",
        brief_id="brf_test",
        session_id="dsn_test",
        project_id=project_id,
        summary="test",
        operations=list(operations),
    )


def _brief(project_id: str, media_id: str) -> StorylineBrief:
    return StorylineBrief(
        brief_id="brf_test",
        session_id="dsn_test",
        project_id=project_id,
        acts=[
            ActBrief(
                act_id="act_1",
                target_duration_ms=9000,
                beats=[Beat(beat_id="beat_1", preferred_media_ids=[media_id])],
            )
        ],
    )


def _document(editing_service, db, project):
    return editing_service.ensure_document(db, project).document


def _video_track(document):
    return document.sequences[0].tracks[0]


def _asset_id(document, media_id: str) -> str:
    return next(
        asset.id
        for asset in document.assets.items
        if asset.source.media_id == media_id
    )


def _apply(editing_service, db, project, compiled):
    document = _document(editing_service, db, project)
    sequence = document.sequences[0]
    with editing_service.write_as("agent"):
        return editing_service.execute_transaction(
            db,
            project,
            TransactionRequest(
                operations=compiled.operations,
                sequence_id=sequence.id,
                expected_revision=sequence.revision,
            ),
        )


def _seed_clips(
    editing_service,
    db,
    project,
    media_id: str,
    *,
    starts_and_durations: list[tuple[int, int]],
    actor: str = "agent",
) -> list[str]:
    document = _document(editing_service, db, project)
    asset_id = _asset_id(document, media_id)
    track = _video_track(document)
    operations = [
        TransactionOperation(
            op="add_item",
            payload={
                "kind": "clip",
                "asset_id": asset_id,
                "track_id": track.id,
                "timeline_start_ms": start,
                "source_in_ms": 0,
                "source_out_ms": duration,
                "link_audio": False,
            },
        )
        for start, duration in starts_and_durations
    ]
    with editing_service.write_as(actor):
        editing_service.execute_transaction(
            db,
            project,
            TransactionRequest(
                operations=operations,
                sequence_id=document.sequences[0].id,
                expected_revision=document.sequences[0].revision,
            ),
        )
    refreshed = _document(editing_service, db, project)
    return [
        item.id
        for item in _video_track(refreshed).items
    ]


def test_compile_add_clips_with_transition_and_beat_coverage(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document = _document(editing_service, db, project)
        proposal = _proposal(
            AddClip(
                media_id=media_id,
                source_in_ms=0,
                source_out_ms=3000,
                target_beat_id="beat_1",
            ),
            AddClip(
                media_id=media_id,
                source_in_ms=3000,
                source_out_ms=6000,
                timeline_start_ms=3000,
                transition_in="cross_dissolve",
            ),
        )
        compiled = compile_edit_proposal(proposal, document=document)
        assert [op.op for op in compiled.operations] == [
            "add_item",
            "add_item",
            "add_transition",
        ]
        assert compiled.created_count == 2
        assert "beat_1" in compiled.beat_windows
        assert compiled.beat_windows["beat_1"][0]["start_ms"] == 0

        _apply(editing_service, db, project, compiled)
        after = _document(editing_service, db, project)
        sequence = after.sequences[0]
        video_items = [
            item for item in _video_track(after).items
        ]
        assert len(video_items) == 2
        assert item_timeline_duration_ms(video_items[1]) == 3000
        # link_audio created A/V pairs for both clips.
        assert len(sequence.linked_groups) >= 1
        assert len(sequence.transitions) == 1
        assert sequence.transitions[0].type == "cross_dissolve"


def test_compile_add_clip_creates_missing_video_track(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document = _document(editing_service, db, project)
        compiled = compile_edit_proposal(
            _proposal(
                AddClip(
                    media_id=media_id,
                    source_in_ms=0,
                    source_out_ms=1000,
                    target_track="v2",
                )
            ),
            document=document,
        )
        assert compiled.operations[0].op == "add_track"
        assert compiled.operations[0].local_id == "track_v2"
        assert compiled.operations[1].payload["track_id"] == "track_v2"
        _apply(editing_service, db, project, compiled)
        after = _document(editing_service, db, project)
        video_tracks = [
            track for track in after.sequences[0].tracks if track.type == "video"
        ]
        assert len(video_tracks) == 2
        assert len(video_tracks[1].items) == 1


def test_trim_with_ripple_shifts_downstream_both_ways(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        ids = _seed_clips(
            editing_service,
            db,
            project,
            media_id,
            starts_and_durations=[(0, 2000), (2000, 2000), (4000, 2000)],
        )
        document = _document(editing_service, db, project)
        shrink = compile_edit_proposal(
            _proposal(TrimClip(item_id=ids[0], source_out_ms=1000, ripple=True)),
            document=document,
        )
        assert [op.payload.get("timeline_start_ms") for op in shrink.operations] == [
            None,
            1000,
            3000,
        ]
        _apply(editing_service, db, project, shrink)
        after = _document(editing_service, db, project)
        starts = [item.timeline_start_ms for item in _video_track(after).items]
        assert starts == [0, 1000, 3000]

        # Extending must move the farthest item first, then the nearer one.
        extend = compile_edit_proposal(
            _proposal(TrimClip(item_id=ids[0], source_out_ms=3000, ripple=True)),
            document=after,
        )
        shifts = [
            op.payload.get("timeline_start_ms")
            for op in extend.operations
            if op.op == "update_item"
        ]
        assert shifts == [5000, 3000, None]
        assert extend.operations[-1].payload.get("source_out_ms") == 3000
        _apply(editing_service, db, project, extend)
        final = _document(editing_service, db, project)
        assert [item.timeline_start_ms for item in _video_track(final).items] == [
            0,
            3000,
            5000,
        ]


def test_set_speed_ripples(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        ids = _seed_clips(
            editing_service,
            db,
            project,
            media_id,
            starts_and_durations=[(0, 4000), (4000, 2000)],
        )
        document = _document(editing_service, db, project)
        compiled = compile_edit_proposal(
            _proposal(SetSpeed(item_id=ids[0], speed=2.0, ripple=True)),
            document=document,
        )
        _apply(editing_service, db, project, compiled)
        after = _document(editing_service, db, project)
        items = _video_track(after).items
        assert items[0].speed == 2.0
        assert item_timeline_duration_ms(items[0]) == 2000
        assert items[1].timeline_start_ms == 2000


def test_add_text_uses_beat_window(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document = _document(editing_service, db, project)
        compiled = compile_edit_proposal(
            _proposal(
                AddClip(
                    media_id=media_id,
                    source_in_ms=0,
                    source_out_ms=3000,
                    target_beat_id="beat_1",
                ),
                AddText(
                    content="今晚收摊",
                    target_beat_id="beat_1",
                    position="top",
                ),
            ),
            document=document,
        )
        _apply(editing_service, db, project, compiled)
        after = _document(editing_service, db, project)
        text_track = next(
            track
            for track in after.sequences[0].tracks
            if track.type == "subtitle"
        )
        assert len(text_track.items) == 1
        text = text_track.items[0]
        assert text.text.content == "今晚收摊"
        assert text.timeline_start_ms == 0
        assert text.text.style.position.y_pct == 18.0


def test_add_text_before_beat_is_known_is_rejected(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document = _document(editing_service, db, project)
        with pytest.raises(ProposalCompileError) as error:
            compile_edit_proposal(
                _proposal(
                    AddText(content="先写字", target_beat_id="beat_1"),
                    AddClip(
                        media_id=media_id,
                        source_in_ms=0,
                        source_out_ms=3000,
                        target_beat_id="beat_1",
                    ),
                ),
                document=document,
            )
        assert error.value.outcome == "needs_clarification"


def test_effect_transition_and_framing(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        ids = _seed_clips(
            editing_service,
            db,
            project,
            media_id,
            starts_and_durations=[(0, 2000), (2000, 2000)],
        )
        document = _document(editing_service, db, project)
        compiled = compile_edit_proposal(
            _proposal(
                AddEffect(item_id=ids[0], effect_type="warm_film", strength=0.6),
                AddTransition(
                    from_item_id=ids[0],
                    to_item_id=ids[1],
                    transition_type="cross_dissolve",
                    duration_hint="short",
                ),
                SetFraming(item_id=ids[1], mode="kenburns", scale=1.2),
            ),
            document=document,
        )
        _apply(editing_service, db, project, compiled)
        after = _document(editing_service, db, project)
        sequence = after.sequences[0]
        items = _video_track(after).items
        assert any(effect.type == "warm_film" for effect in items[0].effects)
        assert sequence.transitions[0].type == "cross_dissolve"
        assert "scale" in items[1].transform.keyframes


def test_set_audio_targets_linked_audio(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document = _document(editing_service, db, project)
        compiled = compile_edit_proposal(
            _proposal(
                AddClip(
                    media_id=media_id,
                    source_in_ms=0,
                    source_out_ms=2000,
                )
            ),
            document=document,
        )
        _apply(editing_service, db, project, compiled)
        after = _document(editing_service, db, project)
        video_item = _video_track(after).items[0]
        audio_item_id = next(
            item_id
            for group in after.sequences[0].linked_groups
            if video_item.id in group.item_ids
            for item_id in group.item_ids
            if item_id != video_item.id
        )
        compiled = compile_edit_proposal(
            _proposal(SetAudio(item_id=video_item.id, gain_db=-6.0)),
            document=after,
        )
        audio_ops = [
            op for op in compiled.operations if op.item_id == audio_item_id
        ]
        assert audio_ops
        _apply(editing_service, db, project, compiled)
        final = _document(editing_service, db, project)
        audio_track = next(
            track
            for track in final.sequences[0].tracks
            if track.type == "audio"
        )
        assert any(
            effect.type == "audio_gain" for effect in audio_track.items[0].effects
        )


def test_duck_audio_needs_speech_intervals(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document = _document(editing_service, db, project)
        compiled = compile_edit_proposal(
            _proposal(
                AddClip(
                    media_id=media_id,
                    source_in_ms=0,
                    source_out_ms=3000,
                )
            ),
            document=document,
        )
        _apply(editing_service, db, project, compiled)
        after = _document(editing_service, db, project)
        video_item = _video_track(after).items[0]
        with pytest.raises(ProposalCompileError) as error:
            compile_edit_proposal(
                _proposal(
                    SetAudio(
                        item_id=video_item.id,
                        duck={"amount_db": -10.0},
                    )
                ),
                document=after,
            )
        assert error.value.outcome == "unsupported"


def test_replace_source_same_asset_and_media_change(
    sqlite_factory, project_media, second_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        ids = _seed_clips(
            editing_service,
            db,
            project,
            media_id,
            starts_and_durations=[(0, 2000)],
        )
        document = _document(editing_service, db, project)
        compiled = compile_edit_proposal(
            _proposal(
                ReplaceClipSource(
                    item_id=ids[0],
                    media_id=media_id,
                    source_in_ms=1000,
                    source_out_ms=2000,
                )
            ),
            document=document,
        )
        assert compiled.operations[0].payload["source_in_ms"] == 1000

        with pytest.raises(ProposalCompileError) as error:
            compile_edit_proposal(
                _proposal(
                    ReplaceClipSource(
                        item_id=ids[0],
                        media_id=second_media,
                        source_in_ms=0,
                        source_out_ms=1000,
                    )
                ),
                document=document,
            )
        assert error.value.outcome == "unsupported"


def test_add_pip_is_unsupported(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        ids = _seed_clips(
            editing_service,
            db,
            project,
            media_id,
            starts_and_durations=[(0, 2000)],
        )
        document = _document(editing_service, db, project)
        with pytest.raises(ProposalCompileError) as error:
            compile_edit_proposal(
                _proposal(AddPip(item_id=ids[0], source_segment_id="seg_x")),
                document=document,
            )
        assert error.value.outcome == "unsupported"
        assert "video_pip_render" in error.value.missing_capabilities


def test_user_edits_are_protected(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        ids = _seed_clips(
            editing_service,
            db,
            project,
            media_id,
            starts_and_durations=[(0, 2000)],
            actor="user",
        )
        document = _document(editing_service, db, project)
        with pytest.raises(ProposalCompileError) as error:
            compile_edit_proposal(
                _proposal(TrimClip(item_id=ids[0], source_out_ms=1000)),
                document=document,
            )
        assert error.value.outcome == "conflict"


def test_move_and_split(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        ids = _seed_clips(
            editing_service,
            db,
            project,
            media_id,
            starts_and_durations=[(0, 4000)],
        )
        document = _document(editing_service, db, project)
        compiled = compile_edit_proposal(
            _proposal(
                SplitClip(item_id=ids[0], at_ms=2000),
                MoveClip(item_id=ids[0], timeline_start_ms=0),
            ),
            document=document,
        )
        assert [op.op for op in compiled.operations] == [
            "split_item",
            "update_item",
        ]
        _apply(editing_service, db, project, compiled)
        after = _document(editing_service, db, project)
        assert len(_video_track(after).items) == 2


def test_candidate_dry_run_and_read(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    store = CandidateStore()
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        proposal = _proposal(
            AddClip(
                media_id=media_id,
                source_in_ms=0,
                source_out_ms=3000,
                target_beat_id="beat_1",
            )
        )
        checker = make_proposal_checker(
            editing_service=editing_service,
            db=db,
            project=project,
            store=store,
        )
        check = checker(proposal, [])
        assert check.ok is True, check.issues
        assert check.candidate_id
        timeline = read_candidate_timeline(
            check.candidate_id, store=store
        )
        assert timeline is not None
        assert timeline["total"] >= 1
        item_id = timeline["tracks"][0]["items"][0]["id"]
        detail = read_candidate_item(
            check.candidate_id, item_id, store=store
        )
        assert detail is not None
        assert detail["track_type"] == "video"
        # The real document was not written.
        assert _video_track(_document(editing_service, db, project)).items == []


def test_candidate_rejects_overlap(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        proposal = _proposal(
            AddClip(
                media_id=media_id,
                source_in_ms=0,
                source_out_ms=3000,
                timeline_start_ms=0,
            ),
            AddClip(
                media_id=media_id,
                source_in_ms=0,
                source_out_ms=3000,
                timeline_start_ms=1000,
            ),
        )
        checker = make_proposal_checker(
            editing_service=editing_service,
            db=db,
            project=project,
            store=CandidateStore(),
        )
        check = checker(proposal, [])
        assert check.ok is False
        assert check.issues
        assert check.candidate_id is None