from __future__ import annotations

import json

import pytest

from app.core.exceptions import EditingSchemaMigrationFailedError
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


def test_p0_document_migrates_to_1_2(
    sqlite_factory, storage, project_media, editing_service
) -> None:
    project_id, media_id = project_media
    _write_p0_document(storage, project_id, media_id)

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        loaded = editing_service.ensure_document(db, project)

    document = loaded.document
    assert document.schema_version == "1.2"
    assert len(document.text_styles) == 1
    assert document.settings.default_text_style_id == document.text_styles[0].id
    item = document.sequences[0].tracks[0].items[0]
    assert item.timeline_start_ms == 1000
    assert item.source.in_ms == 1000
    assert item.source.out_ms == 7000
    # +2 migrations (1.0→1.1→1.2), +1 for syncing the database project name.
    assert document.meta.revision == 4

    backups = list(
        storage.editing_dir(project_id).glob("project.json.pre-1.0.*")
    )
    assert backups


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

    assert second.document.schema_version == "1.2"
    assert second.document.meta.revision == revision
    assert second.document.settings.default_text_style_id == style_id
    assert len(second.document.text_styles) == 1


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