from __future__ import annotations

import pytest

from app.core.exceptions import EditingNotFoundError, EditingSnapshotCorruptError
from app.models.project import Project
from app.schemas.editing import (
    AddItemRequest,
    CreateCheckpointRequest,
    CreateVersionRequest,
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
            document.meta.revision,
            document.sequences[0].revision,
        )


def test_create_list_restore_and_delete_version(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, meta_revision, seq_revision = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    first = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.create_version(
            db,
            project,
            CreateVersionRequest(name="粗剪 v1", description="空时间线"),
        ),
    )
    first_version_id = first["version"]["id"]
    assert first["revision"] == meta_revision
    assert first["index_revision"] >= 2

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
                expected_revision=seq_revision,
            ),
        ),
    )
    second = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.create_version(
            db,
            project,
            CreateVersionRequest(name="粗剪 v2"),
        ),
    )

    versions = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.list_versions(project),
    )
    assert [version["name"] for version in versions] == ["粗剪 v1", "粗剪 v2"]

    workspace = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.save_workspace(
            project_id, "desktop_test", {"playhead": {"time_ms": 1000}}
        ),
    )
    assert workspace["state"]["playhead"]["time_ms"] == 1000

    restored = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.restore_version(
            db, project, first_version_id
        ),
    )
    assert restored["revision"] > added.document.meta.revision
    assert restored["restored_from"]["type"] == "version"

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        loaded = editing_service.ensure_document(db, project)
    restored_sequence = loaded.document.sequences[0]
    assert restored_sequence.tracks[0].items == []
    assert restored_sequence.revision > added.sequence.revision
    assert storage.editing_workspace_path(project_id, "desktop_test").is_file()

    deleted = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.delete_version(
            project, second["version"]["id"]
        ),
    )
    assert deleted["deleted"] is True
    with pytest.raises(EditingNotFoundError):
        _call(
            editing_service,
            sqlite_factory,
            project_id,
            lambda db, project: editing_service.delete_version(
                project, second["version"]["id"]
            ),
        )


def test_checkpoint_lifecycle(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    _bootstrap(editing_service, sqlite_factory, project_id)
    created = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.create_checkpoint(
            db,
            project,
            CreateCheckpointRequest(name="自动检查点", session_id="ses_test"),
        ),
    )
    checkpoint_id = created["checkpoint"]["id"]
    listed = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.list_checkpoints(project),
    )
    assert [entry["id"] for entry in listed] == [checkpoint_id]

    restored = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.restore_checkpoint(
            db, project, checkpoint_id
        ),
    )
    assert restored["restored_from"]["type"] == "checkpoint"

    deleted = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.delete_checkpoint(
            project, checkpoint_id
        ),
    )
    assert deleted["deleted"] is True


def test_snapshot_recovers_when_main_and_backup_are_corrupt(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    asset_id, sequence_id, _, seq_revision = _bootstrap(
        editing_service, sqlite_factory, project_id
    )
    created = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.create_version(
            db, project, CreateVersionRequest(name="旧版本")
        ),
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
    storage.editing_document_path(project_id).write_text("{ broken", encoding="utf-8")
    storage.editing_backup_path(project_id).write_text("{ broken", encoding="utf-8")

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        loaded = editing_service.ensure_document(db, project)

    assert loaded.recovered_from == "snapshot"
    assert loaded.document.sequences[0].tracks[0].items == []
    assert loaded.document.meta.revision > created["revision"]


def test_corrupt_snapshot_is_rejected(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    _bootstrap(editing_service, sqlite_factory, project_id)
    created = _call(
        editing_service,
        sqlite_factory,
        project_id,
        lambda db, project: editing_service.create_version(
            db, project, CreateVersionRequest(name="会损坏的版本")
        ),
    )
    version_id = created["version"]["id"]
    entry, _ = editing_service.snapshots.find_entry(
        project_id, "version", version_id
    )
    snapshot_path = storage.resolve_editing_relative_path(
        project_id, entry.snapshot_path
    )
    snapshot_path.write_text("{}", encoding="utf-8")

    with pytest.raises(EditingSnapshotCorruptError):
        _call(
            editing_service,
            sqlite_factory,
            project_id,
            lambda db, project: editing_service.restore_version(
                db, project, version_id
            ),
        )