from __future__ import annotations

import pytest

from app.core.exceptions import (
    EditingLinkedGroupInvalidError,
    EditingValidationError,
)
from app.models.project import Project
from app.schemas.editing import (
    AddItemRequest,
    AddMarkerRequest,
    LinkGroupRequest,
    SplitClipRequest,
    TransactionOperation,
    TransactionRequest,
    UpdateItemRequest,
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
            document.assets.items[-1].id,
            document.sequences[0].revision,
        )


def test_link_audio_move_trim_unlink(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, _, seq_rev = _bootstrap(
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
                expected_revision=seq_rev,
            ),
        ),
    )
    assert len(added.created_items) == 2
    group = added.sequence.linked_groups[0]
    video_id = group.item_ids[0]
    audio_id = group.item_ids[1]
    assert added.sequence.revision == seq_rev + 1

    moved = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.update_item(
            db,
            project,
            sequence_id,
            video_id,
            UpdateItemRequest(
                timeline_start_ms=1000, expected_revision=seq_rev + 1
            ),
        ),
    )
    audio = next(
        track for track in moved.sequence.tracks if track.type == "audio"
    ).items[0]
    video = next(
        track for track in moved.sequence.tracks if track.type == "video"
    ).items[0]
    assert video.timeline_start_ms == 1000
    assert audio.timeline_start_ms == 1000

    trimmed = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.update_item(
            db,
            project,
            sequence_id,
            video_id,
            UpdateItemRequest(
                timeline_start_ms=1500,
                source_in_ms=500,
                source_out_ms=6000,
                expected_revision=seq_rev + 2,
            ),
        ),
    )
    audio = next(
        track for track in trimmed.sequence.tracks if track.type == "audio"
    ).items[0]
    assert audio.timeline_start_ms == 1500
    assert audio.source.in_ms == 500
    assert audio.source.out_ms == 6000

    unlinked = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.unlink_group(
            db,
            project,
            sequence_id,
            group.id,
            expected_revision=seq_rev + 3,
            idempotency_key=None,
        ),
    )
    assert unlinked.sequence.linked_groups == []
    audio = next(
        track for track in unlinked.sequence.tracks if track.type == "audio"
    ).items[0]
    assert audio.linked_group_id is None

    audio_moved = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.update_item(
            db,
            project,
            sequence_id,
            audio_id,
            UpdateItemRequest(
                timeline_start_ms=3000, expected_revision=seq_rev + 4
            ),
        ),
    )
    video = next(
        track for track in audio_moved.sequence.tracks if track.type == "video"
    ).items[0]
    audio = next(
        track for track in audio_moved.sequence.tracks if track.type == "audio"
    ).items[0]
    assert video.timeline_start_ms == 1500
    assert audio.timeline_start_ms == 3000


def test_linked_split_and_delete_keeps_groups_balanced(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, _, seq_rev = _bootstrap(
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
                expected_revision=seq_rev,
            ),
        ),
    )
    video_id = added.created_items[0].id

    split = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.split_item(
            db,
            project,
            sequence_id,
            video_id,
            SplitClipRequest(at_ms=3000, linked=True, expected_revision=seq_rev + 1),
        ),
    )
    assert len(split.created_items) == 2
    assert len(split.updated_items) == 2
    assert len(split.sequence.linked_groups) == 2
    assert all(len(group.item_ids) == 2 for group in split.sequence.linked_groups)
    right_video = next(
        item for item in split.created_items if item.shot_id is not None or item.id == split.created_item.id
    )
    assert len(
        [
            item
            for track in split.sequence.tracks
            if track.type == "video"
            for item in track.items
        ]
    ) == 2

    deleted = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.delete_item(
            db,
            project,
            sequence_id,
            right_video.id,
            expected_revision=seq_rev + 2,
            idempotency_key=None,
            mode="lift",
            ripple_scope="linked",
        ),
    )
    assert len(deleted.deleted_item_ids) == 2
    assert len(deleted.sequence.linked_groups) == 1


def test_ripple_delete_moves_later_clips_but_not_markers(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, _, seq_rev = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    first = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                asset_id=asset_id,
                source_out_ms=5000,
                link_audio=False,
                expected_revision=seq_rev,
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
                asset_id=asset_id,
                source_in_ms=5000,
                source_out_ms=10000,
                link_audio=False,
                expected_revision=seq_rev + 1,
            ),
        ),
    )
    _call(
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
                expected_revision=seq_rev + 2,
            ),
        ),
    )
    deleted = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.delete_item(
            db,
            project,
            sequence_id,
            first.created_item.id,
            expected_revision=seq_rev + 3,
            idempotency_key=None,
            mode="ripple",
            ripple_scope="track",
        ),
    )
    remaining = next(
        track for track in deleted.sequence.tracks if track.type == "video"
    ).items
    assert remaining[0].id == second.created_item.id
    assert remaining[0].timeline_start_ms == 0
    assert deleted.sequence.markers[0].time_ms == 6000


def test_lift_delete_leaves_gap(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, _, seq_rev = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    first = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                asset_id=asset_id,
                source_out_ms=5000,
                link_audio=False,
                expected_revision=seq_rev,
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
                asset_id=asset_id,
                source_in_ms=5000,
                source_out_ms=10000,
                link_audio=False,
                expected_revision=seq_rev + 1,
            ),
        ),
    )
    deleted = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.delete_item(
            db,
            project,
            sequence_id,
            first.created_item.id,
            expected_revision=seq_rev + 2,
            idempotency_key=None,
            mode="lift",
        ),
    )
    remaining = next(
        track for track in deleted.sequence.tracks if track.type == "video"
    ).items
    assert remaining[0].id == second.created_item.id
    assert remaining[0].timeline_start_ms == 5000


def test_link_group_rejects_different_assets(
    sqlite_factory,
    storage,
    project_media,
    second_media,
    analysis_run,
    editing_service,
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, second_asset_id, seq_rev = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    first = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db,
            project,
            sequence_id,
            AddItemRequest(
                asset_id=asset_id,
                source_out_ms=5000,
                expected_revision=seq_rev,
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
                asset_id=second_asset_id,
                source_in_ms=0,
                source_out_ms=5000,
                timeline_start_ms=5000,
                expected_revision=seq_rev + 1,
            ),
        ),
    )
    first_group = first.sequence.linked_groups[0]
    second_group = second.sequence.linked_groups[-1]
    _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.unlink_group(
            db,
            project,
            sequence_id,
            first_group.id,
            expected_revision=seq_rev + 2,
            idempotency_key=None,
        ),
    )
    _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.unlink_group(
            db,
            project,
            sequence_id,
            second_group.id,
            expected_revision=seq_rev + 3,
            idempotency_key=None,
        ),
    )
    with pytest.raises(EditingLinkedGroupInvalidError):
        _call(
            editing_service,
            sqlite_factory,
            project_id,
            lambda db, project: editing_service.link_group(
                db,
                project,
                sequence_id,
                LinkGroupRequest(
                    item_ids=[first_group.item_ids[0], second_group.item_ids[1]],
                    expected_revision=seq_rev + 4,
                ),
            ),
        )


def _two_linked_clips(editing_service, sqlite_factory, project_id):
    asset_id, sequence_id, _, seq_rev = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    first = _call(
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
                expected_revision=seq_rev,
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
                asset_id=asset_id,
                timeline_start_ms=6000,
                source_in_ms=6000,
                source_out_ms=9000,
                expected_revision=seq_rev + 1,
            ),
        ),
    )
    return sequence_id, second.sequence, seq_rev + 2


def _items_by_track(sequence, track_type):
    return next(
        track.items for track in sequence.tracks if track.type == track_type
    )


def test_update_item_ripple_shifts_linked_tracks(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    sequence_id, sequence, revision = _two_linked_clips(
        editing_service, sqlite_factory, project_id
    )
    video_first = _items_by_track(sequence, "video")[0]

    updated = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.update_item(
            db,
            project,
            sequence_id,
            video_first.id,
            UpdateItemRequest(
                source_out_ms=6250,
                ripple=True,
                expected_revision=revision,
            ),
        ),
    )
    video_items = _items_by_track(updated.sequence, "video")
    audio_items = _items_by_track(updated.sequence, "audio")
    assert [item.timeline_start_ms for item in video_items] == [0, 6250]
    assert [item.timeline_start_ms for item in audio_items] == [0, 6250]
    assert video_items[0].source.out_ms == 6250
    assert audio_items[0].source.out_ms == 6250
    assert audio_items[1].source.in_ms == 6000
    assert audio_items[1].source.out_ms == 9000


def test_linked_batch_overlap_reports_primary_track(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    sequence_id, sequence, revision = _two_linked_clips(
        editing_service, sqlite_factory, project_id
    )
    video_items = _items_by_track(sequence, "video")
    first_video, second_video = video_items[0], video_items[1]

    with pytest.raises(EditingValidationError) as excinfo:
        _call(
            editing_service,
            sqlite_factory,
            project_id,
            lambda db, project: editing_service.execute_transaction(
                db,
                project,
                TransactionRequest(
                    operations=[
                        TransactionOperation(
                            op="update_item",
                            item_id=first_video.id,
                            payload={"source_out_ms": 6250},
                        ),
                        TransactionOperation(
                            op="update_item",
                            item_id=second_video.id,
                            payload={"source_out_ms": 8750},
                        ),
                    ],
                    expected_revision=revision,
                ),
            ),
        )
    issues = "\n".join(excinfo.value.issues)
    # The batch ends in an overlap on the edited (video) track; the error must
    # name the video items the caller asked about, not only the linked twins.
    assert first_video.id in issues
    assert second_video.id in issues