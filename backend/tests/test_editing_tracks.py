from __future__ import annotations

import pytest

from app.core.exceptions import (
    EditingItemOverlapError,
    EditingTrackLockedError,
    EditingValidationError,
)
from app.models.project import Project
from app.schemas.editing import (
    AddClipRequest,
    AddItemRequest,
    AddTrackRequest,
    MoveToTrackRequest,
    UpdateTrackRequest,
)

from test_editing_service import _call


def _bootstrap(service, session_factory, project_id: str) -> tuple[str, str]:
    with session_factory() as db:
        project = db.get(Project, project_id)
        loaded = service.ensure_document(db, project)
        return loaded.document.assets.items[0].id, loaded.document.sequences[0].id


def _tracks(service, session_factory, project_id: str):
    with session_factory() as db:
        project = db.get(Project, project_id)
        loaded = service.ensure_document(db, project)
        return loaded.document.sequences[0].tracks


def test_add_tracks_keeps_type_order_and_names(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    _, sequence_id = _bootstrap(editing_service, sqlite_factory, project_id)

    _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_track(
            db,
            project,
            sequence_id,
            AddTrackRequest(type="video", expected_revision=1),
        ),
    )
    _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_track(
            db,
            project,
            sequence_id,
            AddTrackRequest(type="audio", expected_revision=2),
        ),
    )
    _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_track(
            db,
            project,
            sequence_id,
            AddTrackRequest(type="subtitle", expected_revision=3),
        ),
    )

    tracks = _tracks(editing_service, sqlite_factory, project_id)
    assert [track.type for track in tracks] == [
        "video",
        "video",
        "audio",
        "audio",
        "subtitle",
        "subtitle",
    ]
    assert [track.name for track in tracks] == ["V1", "V2", "A1", "A2", "S1", "S2"]
    assert [track.index for track in tracks if track.type == "video"] == [0, 1]


def test_overlapping_video_auto_creates_track(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id = _bootstrap(editing_service, sqlite_factory, project_id)

    _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_clip(
            db,
            project,
            sequence_id,
            AddClipRequest(
                asset_id=asset_id,
                link_audio=False,
                source_out_ms=5000,
                expected_revision=1,
            ),
        ),
    )
    second = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_clip(
            db,
            project,
            sequence_id,
            AddClipRequest(
                asset_id=asset_id,
                link_audio=False,
                timeline_start_ms=1000,
                source_out_ms=3000,
                expected_revision=2,
            ),
        ),
    )
    tracks = _tracks(editing_service, sqlite_factory, project_id)
    video_tracks = [track for track in tracks if track.type == "video"]
    assert len(video_tracks) == 2
    assert any(
        item.id == second.created_item.id for item in video_tracks[1].items
    )


def test_overlapping_text_auto_creates_subtitle_track(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    _, sequence_id = _bootstrap(editing_service, sqlite_factory, project_id)

    _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                kind="text",
                content="第一条",
                duration_ms=3000,
                expected_revision=1,
            ),
        ),
    )
    second = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                kind="text",
                content="第二条",
                timeline_start_ms=0,
                duration_ms=3000,
                expected_revision=2,
            ),
        ),
    )
    tracks = _tracks(editing_service, sqlite_factory, project_id)
    subtitle_tracks = [track for track in tracks if track.type == "subtitle"]
    assert len(subtitle_tracks) == 2
    assert any(
        item.id == second.created_item.id for item in subtitle_tracks[1].items
    )


def test_delete_empty_track_and_reject_non_empty_or_last(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id = _bootstrap(editing_service, sqlite_factory, project_id)
    _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_track(
            db,
            project,
            sequence_id,
            AddTrackRequest(type="video", expected_revision=1),
        ),
    )
    tracks = _tracks(editing_service, sqlite_factory, project_id)
    extra = next(track for track in tracks if track.type == "video" and track.index == 1)
    _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.delete_track(
            db,
            project,
            sequence_id,
            extra.id,
            expected_revision=2,
            idempotency_key=None,
        ),
    )
    tracks = _tracks(editing_service, sqlite_factory, project_id)
    assert [track.index for track in tracks if track.type == "video"] == [0]

    # Last track of a type cannot be removed.
    with pytest.raises(EditingValidationError):
        _call(
            editing_service,
            sqlite_factory,
            project_id,
            lambda db, project: editing_service.delete_track(
                db,
                project,
                sequence_id,
                next(track.id for track in tracks if track.type == "video"),
                expected_revision=3,
                idempotency_key=None,
            ),
        )


def test_move_item_to_other_track(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id = _bootstrap(editing_service, sqlite_factory, project_id)
    added = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_clip(
            db,
            project,
            sequence_id,
            AddClipRequest(
                asset_id=asset_id,
                link_audio=False,
                source_out_ms=3000,
                expected_revision=1,
            ),
        ),
    )
    _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_track(
            db,
            project,
            sequence_id,
            AddTrackRequest(type="video", expected_revision=2),
        ),
    )
    tracks = _tracks(editing_service, sqlite_factory, project_id)
    target = next(track for track in tracks if track.type == "video" and track.index == 1)
    _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.move_item_to_track(
            db,
            project,
            sequence_id,
            added.created_item.id,
            MoveToTrackRequest(track_id=target.id, expected_revision=3),
        ),
    )
    tracks = _tracks(editing_service, sqlite_factory, project_id)
    source = next(track for track in tracks if track.type == "video" and track.index == 0)
    moved = next(track for track in tracks if track.type == "video" and track.index == 1)
    assert all(item.id != added.created_item.id for item in source.items)
    assert any(item.id == added.created_item.id for item in moved.items)

def test_linked_move_checks_partner_before_changing_tracks(
    sqlite_factory, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id = _bootstrap(editing_service, sqlite_factory, project_id)
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        added = editing_service.add_item(
            db, project, sequence_id,
            AddItemRequest(asset_id=asset_id, source_out_ms=3000, expected_revision=1),
        )
        video, audio = added.created_items
        first_audio = next(t for t in added.sequence.tracks if t.type == "audio")
        editing_service.add_item(
            db, project, sequence_id,
            AddItemRequest(asset_id=asset_id, source_out_ms=3000, expected_revision=2),
        )
        tracks = editing_service.add_track(
            db, project, sequence_id, AddTrackRequest(type="video", expected_revision=3)
        ).sequence.tracks
        target = next(t for t in tracks if t.type == "video" and t.index == 1)

        def move(start, revision):
            return editing_service.move_item_to_track(
                db, project, sequence_id, video.id,
                MoveToTrackRequest(
                    track_id=target.id, timeline_start_ms=start, expected_revision=revision
                ),
            )

        with pytest.raises(EditingItemOverlapError):
            move(3000, 4)
        moved = move(7000, 4)
        assert {i.id: i.timeline_start_ms for i in moved.updated_items} == {
            video.id: 7000, audio.id: 7000,
        }
        editing_service.update_track(
            db, project, sequence_id, first_audio.id,
            UpdateTrackRequest(state={"locked": True}, expected_revision=5),
        )
        with pytest.raises(EditingTrackLockedError):
            move(8000, 6)
        sequence = editing_service.ensure_document(db, project).document.sequences[0]
        assert sequence.revision == 6
        video_track = next(t for t in sequence.tracks if t.id == target.id)
        assert video_track.items[0].timeline_start_ms == 7000


def test_move_linked_audio_to_another_audio_track(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id = _bootstrap(editing_service, sqlite_factory, project_id)
    _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_clip(
            db,
            project,
            sequence_id,
            AddClipRequest(
                asset_id=asset_id,
                link_audio=True,
                source_out_ms=3000,
                expected_revision=1,
            ),
        ),
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        loaded = editing_service.ensure_document(db, project)
        tracks = loaded.document.sequences[0].tracks
        audio_track = next(track for track in tracks if track.type == "audio")
        audio_item_id = audio_track.items[0].id

    _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_track(
            db,
            project,
            sequence_id,
            AddTrackRequest(type="audio", expected_revision=2),
        ),
    )
    target = next(
        track
        for track in _tracks(editing_service, sqlite_factory, project_id)
        if track.type == "audio" and track.index == 1
    )
    moved = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.move_item_to_track(
            db,
            project,
            sequence_id,
            audio_item_id,
            MoveToTrackRequest(track_id=target.id, expected_revision=3),
        ),
    )
    assert moved.updated_items[0].id == audio_item_id
    target_items = {
        item.id
        for track in _tracks(editing_service, sqlite_factory, project_id)
        if track.id == target.id
        for item in track.items
    }
    assert audio_item_id in target_items
