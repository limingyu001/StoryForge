from __future__ import annotations

import pytest

from app.core.exceptions import (
    EditingItemOverlapError,
    EditingRevisionConflictError,
    EditingSourceRangeError,
    EditingTimeRangeError,
    EditingValidationError,
)
from app.editing.schema import item_timeline_duration_ms, item_timeline_end_ms, sequence_duration_ms
from app.models.project import Project
from app.schemas.editing import AddClipRequest, SplitClipRequest, UpdateClipRequest


def _project(session_factory, project_id: str) -> Project:
    with session_factory() as db:
        project = db.get(Project, project_id)
        assert project is not None
        return project


def _bootstrap(service, session_factory, project_id: str) -> tuple[str, str, str]:
    with session_factory() as db:
        project = db.get(Project, project_id)
        loaded = service.ensure_document(db, project)
        document = loaded.document
        audio_track = next(
            track for track in document.sequences[0].tracks if track.type == "audio"
        )
        return (
            document.assets.items[0].id,
            document.sequences[0].id,
            audio_track.id,
        )


def _call(service, session_factory, project_id: str, operation):
    with session_factory() as db:
        project = db.get(Project, project_id)
        return operation(db, project)


def test_add_clip_appends_and_defaults_duration(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, audio_track_id = _bootstrap(
        editing_service, sqlite_factory, project_id
    )

    result = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_clip(
            db,
            project,
            sequence_id,
            AddClipRequest(asset_id=asset_id, expected_revision=1),
        ),
    )

    assert result.created_item is not None
    assert result.created_item.timeline_start_ms == 0
    assert result.created_item.source.in_ms == 0
    assert result.created_item.source.out_ms == 60000
    assert result.sequence.revision == 2
    assert result.document.meta.revision == 2
    assert result.created_item.id.startswith("itm_")

    second = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_clip(
            db,
            project,
            sequence_id,
            AddClipRequest(asset_id=asset_id, expected_revision=2),
        ),
    )
    assert second.created_item is not None
    assert second.created_item.timeline_start_ms == 60000


def test_overlapping_add_is_rejected(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, audio_track_id = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        loaded = editing_service.ensure_document(db, project)
        video_track_id = next(
            track.id
            for track in loaded.document.sequences[0].tracks
            if track.type == "video"
        )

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
                track_id=video_track_id,
                source_out_ms=10000,
                expected_revision=1,
            ),
        ),
    )

    with pytest.raises(EditingItemOverlapError):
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
                    track_id=video_track_id,
                    timeline_start_ms=5000,
                    source_out_ms=2000,
                    expected_revision=2,
                ),
            ),
        )


def test_only_video_track_accepts_items(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, audio_track_id = _bootstrap(
        editing_service, sqlite_factory, project_id
    )

    with pytest.raises(EditingValidationError):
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
                    track_id=audio_track_id,
                    expected_revision=1,
                ),
            ),
        )


def test_move_trim_split_delete(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, audio_track_id = _bootstrap(
        editing_service, sqlite_factory, project_id
    )

    first = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_clip(
            db,
            project,
            sequence_id,
            AddClipRequest(
                asset_id=asset_id, source_out_ms=10000, expected_revision=1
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
                source_in_ms=10000,
                source_out_ms=20000,
                expected_revision=2,
            ),
        ),
    )
    assert first.created_item is not None and second.created_item is not None
    first_id = first.created_item.id
    second_id = second.created_item.id

    # Move the second clip to the right.
    moved = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.update_clip(
            db,
            project,
            sequence_id,
            second_id,
            UpdateClipRequest(timeline_start_ms=30000, expected_revision=3),
        ),
    )
    assert moved.updated_items[0].timeline_start_ms == 30000
    assert sequence_duration_ms(moved.sequence) == 40000

    # Moving back onto the first clip overlaps.
    with pytest.raises(EditingItemOverlapError):
        _call(
            editing_service,
            sqlite_factory,
            project_id,
            lambda db, project: editing_service.update_clip(
                db,
                project,
                sequence_id,
                second_id,
                UpdateClipRequest(timeline_start_ms=5000, expected_revision=4),
            ),
        )

    # Left trim keeps the right edge fixed when both fields are provided.
    trimmed = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.update_clip(
            db,
            project,
            sequence_id,
            first_id,
            UpdateClipRequest(
                timeline_start_ms=1000, source_in_ms=1000, expected_revision=4
            ),
        ),
    )
    left = trimmed.updated_items[0]
    assert left.timeline_start_ms == 1000
    assert item_timeline_duration_ms(left) == 9000
    assert item_timeline_end_ms(left) == 10000

    # Right trim beyond the known asset duration is rejected.
    with pytest.raises(EditingSourceRangeError):
        _call(
            editing_service,
            sqlite_factory,
            project_id,
            lambda db, project: editing_service.update_clip(
                db,
                project,
                sequence_id,
                first_id,
                UpdateClipRequest(source_out_ms=70000, expected_revision=5),
            ),
        )

    # Split the first clip at 5000ms.
    split = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.split_clip(
            db,
            project,
            sequence_id,
            first_id,
            SplitClipRequest(at_ms=5000, expected_revision=5),
        ),
    )
    assert split.created_item is not None
    right = split.created_item
    assert right.id != first_id
    assert right.timeline_start_ms == 5000
    assert right.source.in_ms == 5000
    assert right.source.out_ms == 10000
    left_after = split.updated_items[0]
    assert left_after.source.out_ms == 5000
    assert (
        item_timeline_duration_ms(left_after) + item_timeline_duration_ms(right)
        == 9000
    )

    # Delete leaves a gap; later clips do not move.
    deleted = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.delete_clip(
            db,
            project,
            sequence_id,
            first_id,
            expected_revision=6,
            idempotency_key=None,
        ),
    )
    assert deleted.deleted_item_id == first_id
    video_track = next(
        track for track in deleted.sequence.tracks if track.type == "video"
    )
    assert [item.id for item in video_track.items] == [right.id, second_id]
    assert sequence_duration_ms(deleted.sequence) == 40000


def test_split_point_must_be_inside(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, audio_track_id = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    added = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_clip(
            db,
            project,
            sequence_id,
            AddClipRequest(
                asset_id=asset_id, source_out_ms=10000, expected_revision=1
            ),
        ),
    )
    assert added.created_item is not None

    with pytest.raises(EditingTimeRangeError):
        _call(
            editing_service,
            sqlite_factory,
            project_id,
            lambda db, project: editing_service.split_clip(
                db,
                project,
                sequence_id,
                added.created_item.id,
                SplitClipRequest(at_ms=0, expected_revision=2),
            ),
        )


def test_recovery_and_mutation_use_single_revision_bump(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, _ = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_clip(
            db,
            project,
            sequence_id,
            AddClipRequest(asset_id=asset_id, expected_revision=1),
        ),
    )

    # First write produced a good .bak at revision 1; corrupt the main file.
    main = storage.editing_document_path(project_id)
    main.write_text("{ corrupt", encoding="utf-8")

    result = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_clip(
            db,
            project,
            sequence_id,
            AddClipRequest(asset_id=asset_id, expected_revision=2),
        ),
    )

    assert result.recovered_from == "backup"
    assert result.document.meta.revision == 2
    assert result.document.assets.revision == 2
    assert result.sequence.revision == 2
    # The backup predates the corrupt write, so only this operation survives.
    assert len(result.sequence.tracks[0].items) == 1

    # The single write is readable and the backup is still the good revision 1.
    restored, recovered_from = editing_service.store.read_or_recover(project_id)
    assert recovered_from is None
    assert restored.meta.revision == 2
    backup = editing_service.store._read_one(
        storage.editing_backup_path(project_id), project_id
    )
    assert backup is not None
    assert backup.meta.revision == 1


def test_revision_conflict_and_idempotent_replay(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, audio_track_id = _bootstrap(
        editing_service, sqlite_factory, project_id
    )

    request = AddClipRequest(
        asset_id=asset_id,
        expected_revision=1,
        idempotency_key="ui-add-01",
    )
    first = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_clip(
            db, project, sequence_id, request
        ),
    )
    assert first.created_item is not None

    # Same key + stale revision replays instead of raising a conflict.
    replay = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_clip(
            db, project, sequence_id, request
        ),
    )
    assert replay.idempotent_replay is True
    assert replay.created_item is None
    assert len(replay.sequence.tracks[0].items) == 1
    assert replay.document.meta.revision == 2

    # A new key with a stale revision is a real conflict.
    with pytest.raises(EditingRevisionConflictError):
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
                    expected_revision=1,
                    idempotency_key="ui-add-02",
                ),
            ),
        )