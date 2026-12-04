from __future__ import annotations

import json

import pytest

from app.core.exceptions import EditingChangeFeedGapError, EditingRevisionConflictError
from app.models.project import Project
from app.schemas.editing import AddItemRequest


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
            document.meta.revision,
            document.sequences[0].revision,
        )


def test_change_feed_and_conflict_diff(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, meta_revision, seq_revision = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    _call(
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
                expected_revision=seq_revision,
                idempotency_key="add-01",
            ),
        ),
    )

    feed = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.get_changes(
            db, project, since_revision=meta_revision, limit=100
        ),
    )
    assert feed["current_revision"] == meta_revision + 1
    assert len(feed["changes"]) == 1
    change = feed["changes"][0]
    assert change["op"] == "add_item"
    assert change["ops"]

    with pytest.raises(EditingRevisionConflictError) as exc_info:
        _call(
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
                    expected_revision=seq_revision,
                    idempotency_key="add-stale",
                ),
            ),
        )
    assert exc_info.value.changed
    assert any(
        item.get("path", "").startswith("") for item in exc_info.value.changed
    )


def test_idempotency_ledger_replays_without_writing(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, meta_revision, seq_revision = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    request = AddItemRequest(
        asset_id=asset_id,
        source_out_ms=6000,
        link_audio=False,
        expected_revision=seq_revision,
        idempotency_key="same-key",
    )
    first = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db, project, sequence_id, request
        ),
    )
    ledger = json.loads(
        storage.editing_idempotency_path(project_id).read_text(encoding="utf-8")
    )
    assert "same-key" in ledger["entries"]

    replay = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.add_item(
            db, project, sequence_id, request
        ),
    )
    assert replay.idempotent_replay is True
    assert len(replay.sequence.tracks[0].items) == 1
    assert replay.document.meta.revision == first.document.meta.revision


def test_change_feed_gap_after_log_loss(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, meta_revision, seq_revision = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    _call(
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
                expected_revision=seq_revision,
            ),
        ),
    )
    storage.editing_changes_path(project_id).unlink()
    with pytest.raises(EditingChangeFeedGapError):
        _call(
            editing_service,
            sqlite_factory,
            project_id,
            lambda db, project: editing_service.get_changes(
                db, project, since_revision=meta_revision, limit=100
            ),
        )