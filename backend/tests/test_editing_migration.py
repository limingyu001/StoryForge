from __future__ import annotations

import json

import pytest

from app.core.exceptions import EditingSchemaMigrationFailedError
from app.editing.migrations import migrate_document
from app.models.project import Project
from editing_helpers import make_asset, make_document, make_item


def _write_p0_document(storage, project_id: str, media_id: str) -> None:
    document = make_document(
        project_id=project_id,
        items=[make_item(start_ms=1000, in_ms=1000, out_ms=7000)],
        assets=[
            make_asset(
                media_id=media_id,
                relative_path="source/video.mp4",
                duration_ms=None,
                status="missing",
            )
        ],
    )
    document.schema_version = "1.0"
    document.settings.default_text_style_id = None
    document.text_styles = []
    storage.editing_document_path(project_id).parent.mkdir(
        parents=True, exist_ok=True
    )
    storage.editing_document_path(project_id).write_text(
        json.dumps(document.model_dump(mode="json"), ensure_ascii=False),
        encoding="utf-8",
    )


def test_p0_document_migrates_to_1_7(
    sqlite_factory, storage, project_media, editing_service
) -> None:
    project_id, media_id = project_media
    _write_p0_document(storage, project_id, media_id)

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        loaded = editing_service.ensure_document(db, project)

    document = loaded.document
    assert document.schema_version == "1.7"
    assert len(document.text_styles) == 1
    assert document.settings.default_text_style_id == document.text_styles[0].id
    item = document.sequences[0].tracks[0].items[0]
    assert item.timeline_start_ms == 1000
    assert item.source.in_ms == 1000
    assert item.source.out_ms == 7000
    assert item.fade_in_ms == 0
    assert item.fade_out_ms == 0
    assert item.audio_envelope is None
    # +7 migrations (1.0→…→1.7), +1 for syncing the project name.
    assert document.meta.revision == 9

    backups = list(
        storage.editing_dir(project_id).glob("project.json.pre-1.0.*")
    )
    assert backups


@pytest.mark.parametrize("version", ["1.5", "1.6"])
def test_stored_legacy_version_migrates_to_1_7(
    sqlite_factory, storage, project_media, editing_service, version
) -> None:
    """The load path must run the chain for 1.5/1.6, not just 1.0–1.4."""

    project_id, media_id = project_media
    document = make_document(
        project_id=project_id,
        items=[make_item(start_ms=1000, in_ms=1000, out_ms=7000)],
        assets=[
            make_asset(
                media_id=media_id,
                relative_path="source/video.mp4",
                duration_ms=None,
                status="missing",
            )
        ],
    )
    document.schema_version = version
    storage.editing_document_path(project_id).parent.mkdir(
        parents=True, exist_ok=True
    )
    storage.editing_document_path(project_id).write_text(
        json.dumps(document.model_dump(mode="json"), ensure_ascii=False),
        encoding="utf-8",
    )

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        loaded = editing_service.ensure_document(db, project)

    assert loaded.document.schema_version == "1.7"
    item = loaded.document.sequences[0].tracks[0].items[0]
    assert item.timeline_start_ms == 1000
    assert item.source.out_ms == 7000
    assert item.beat_id is None


def test_migration_is_idempotent(
    sqlite_factory, storage, project_media, editing_service
) -> None:
    project_id, media_id = project_media
    _write_p0_document(storage, project_id, media_id)

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        first = editing_service.ensure_document(db, project)
    style_id = first.document.settings.default_text_style_id
    revision = first.document.meta.revision

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        second = editing_service.ensure_document(db, project)

    assert second.document.schema_version == "1.7"
    assert second.document.meta.revision == revision
    assert second.document.settings.default_text_style_id == style_id
    assert len(second.document.text_styles) == 1


def test_v1_2_document_stamps_v1_7_defaults() -> None:
    document = make_document(
        project_id="project_aaaaaaaaaaaa",
        items=[make_item(start_ms=0, in_ms=0, out_ms=4000)],
        assets=[make_asset(media_id="media_bbbbbbbbbbbb")],
    )
    document.schema_version = "1.2"
    revision = document.meta.revision

    migrated = migrate_document(document)

    assert migrated.schema_version == "1.7"
    assert migrated.meta.revision == revision + 5
    item = migrated.sequences[0].tracks[0].items[0]
    assert item.blend_mode == "normal"
    assert item.speed_curve is None
    assert item.fade_in_ms == 0
    assert item.fade_out_ms == 0
    assert item.audio_envelope is None
    assert migrated.meta.last_write is not None
    assert migrated.meta.last_write.result["from"] == "1.6"


def test_v1_5_document_stamps_v1_7_defaults() -> None:
    document = make_document(
        project_id="project_aaaaaaaaaaaa",
        items=[make_item(start_ms=0, in_ms=0, out_ms=4000)],
        assets=[make_asset(media_id="media_bbbbbbbbbbbb")],
    )
    document.schema_version = "1.5"
    item = document.sequences[0].tracks[0].items[0]
    revision = document.meta.revision

    migrated = migrate_document(document)

    assert migrated.schema_version == "1.7"
    assert migrated.meta.revision == revision + 2
    migrated_item = migrated.sequences[0].tracks[0].items[0]
    assert migrated_item.fade_in_ms == item.fade_in_ms == 0
    assert migrated_item.fade_out_ms == item.fade_out_ms == 0
    assert migrated_item.audio_envelope is None


def test_migration_failure_keeps_original(
    sqlite_factory, storage, project_media, editing_service, monkeypatch
) -> None:
    project_id, media_id = project_media
    _write_p0_document(storage, project_id, media_id)

    def boom(document):
        raise RuntimeError("migration broke")

    monkeypatch.setattr("app.editing.core.migrate_document", boom)

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        with pytest.raises(EditingSchemaMigrationFailedError):
            editing_service.ensure_document(db, project)

    payload = json.loads(
        storage.editing_document_path(project_id).read_text(encoding="utf-8")
    )
    assert payload["schema_version"] == "1.0"
    assert list(
        storage.editing_dir(project_id).glob("project.json.pre-1.0.*")
    )