from __future__ import annotations

import pytest

from app.core.exceptions import EditingTrackLockedError
from app.editing.schema import TrackState
from app.models.project import Project
from app.schemas.editing import (
    AddItemRequest,
    AddMarkerRequest,
    UpdateItemRequest,
    UpdateMarkerRequest,
    UpdateTrackRequest,
)


def _call(service, session_factory, project_id, operation):
    with session_factory() as db:
        project = db.get(Project, project_id)
        return operation(db, project)


def _bootstrap(service, session_factory, project_id):
    with session_factory() as db:
        project = db.get(Project, project_id)
        loaded = service.ensure_document(db, project)
        document = loaded.document
        return (
            document.assets.items[0].id,
            document.sequences[0].id,
            document.sequences[0].tracks[0].id,
            document.sequences[0].revision,
        )


def test_marker_lifecycle(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    _, sequence_id, _, seq_rev = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    added = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_marker(
            db,
            project,
            sequence_id,
            AddMarkerRequest(
                time_ms=6000,
                name="第二个镜头",
                color="yellow",
                expected_revision=seq_rev,
            ),
        ),
    )
    marker_id = added.sequence.markers[0].id
    assert added.sequence.markers[0].time_ms == 6000

    updated = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.update_marker(
            db,
            project,
            sequence_id,
            marker_id,
            UpdateMarkerRequest(
                name="改名", color="red", expected_revision=seq_rev + 1
            ),
        ),
    )
    assert updated.sequence.markers[0].name == "改名"
    assert updated.sequence.markers[0].color == "red"

    removed = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.remove_marker(
            db,
            project,
            sequence_id,
            marker_id,
            expected_revision=seq_rev + 2,
            idempotency_key=None,
        ),
    )
    assert removed.sequence.markers == []


def test_track_state_and_lock_blocks_editing(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, video_track_id, seq_rev = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    added = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                asset_id=asset_id,
                source_out_ms=6000,
                link_audio=False,
                expected_revision=seq_rev,
            ),
        ),
    )
    item_id = added.created_item.id

    locked = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.update_track(
            db,
            project,
            sequence_id,
            video_track_id,
            UpdateTrackRequest(
                state=TrackState(locked=True, muted=True, hidden=True),
                expected_revision=seq_rev + 1,
            ),
        ),
    )
    track = locked.sequence.tracks[0]
    assert track.state.locked is True
    assert track.state.muted is True
    assert track.state.hidden is True

    with pytest.raises(EditingTrackLockedError):
        _call(
            editing_service,
            sqlite_factory,
            project_id,
            lambda db, project: editing_service.update_item(
                db,
                project,
                sequence_id,
                item_id,
                UpdateItemRequest(
                    timeline_start_ms=1000, expected_revision=seq_rev + 2
                ),
            ),
        )

    unlocked = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.update_track(
            db,
            project,
            sequence_id,
            video_track_id,
            UpdateTrackRequest(
                state=TrackState(),
                expected_revision=seq_rev + 2,
            ),
        ),
    )
    assert unlocked.sequence.tracks[0].state.locked is False

    moved = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.update_item(
            db,
            project,
            sequence_id,
            item_id,
            UpdateItemRequest(
                timeline_start_ms=1000, expected_revision=seq_rev + 3
            ),
        ),
    )
    assert moved.updated_items[0].timeline_start_ms == 1000