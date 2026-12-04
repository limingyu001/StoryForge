from __future__ import annotations

from app.editing.bootstrap import build_document, sync_assets
from app.editing.validation import validate_document
from app.models.analysis import AnalysisRun
from app.models.media_file import MediaFile
from app.models.project import Project


def _load_project(db, project_id: str) -> Project:
    project = db.get(Project, project_id)
    assert project is not None
    return project


def test_bootstrap_creates_asset_sequence_and_tracks(
    sqlite_factory, storage, project_media, analysis_run, editing_config
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        project = _load_project(db, project_id)
        media = db.get(MediaFile, media_id)
        run = db.get(AnalysisRun, analysis_run)
        document = build_document(project, [media], {media_id: run}, editing_config)

    assert len(document.assets.items) == 1
    asset = document.assets.items[0]
    assert asset.source.media_id == media_id
    assert asset.analysis.run_id == analysis_run
    assert asset.analysis.status == "ready"
    assert asset.analysis.duration_ms == 60000
    assert asset.source.probe is not None
    assert asset.source.probe.duration_ms == 60000

    assert len(document.sequences) == 1
    sequence = document.sequences[0]
    assert [track.name for track in sequence.tracks] == ["V1", "A1", "S1"]
    assert [track.type for track in sequence.tracks] == ["video", "audio", "subtitle"]
    assert sequence.revision == 1
    assert document.meta.revision == 1
    assert document.assets.revision == 1
    validate_document(document, storage=storage, expected_project_id=project_id)


def test_sync_is_idempotent(
    sqlite_factory, storage, project_media, analysis_run, editing_config
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        project = _load_project(db, project_id)
        media = db.get(MediaFile, media_id)
        run = db.get(AnalysisRun, analysis_run)
        document = build_document(project, [media], {media_id: run}, editing_config)

    changed = sync_assets(document, project, [media], {media_id: run})
    assert changed is False
    assert len(document.assets.items) == 1
    assert document.meta.revision == 1
    assert document.assets.revision == 1


def test_sync_adds_new_media_once(
    sqlite_factory, storage, project_media, analysis_run, editing_config
) -> None:
    project_id, media_id = project_media
    new_media_id = "media_" + "d" * 12
    with sqlite_factory() as db:
        project = _load_project(db, project_id)
        media = db.get(MediaFile, media_id)
        run = db.get(AnalysisRun, analysis_run)
        document = build_document(project, [media], {media_id: run}, editing_config)

        second = MediaFile(
            id=new_media_id,
            project_id=project_id,
            file_name="second.mp4",
            file_path="source/second.mp4",
            file_type="video",
            file_size=2048,
        )
        db.add(second)
        db.commit()
        media_files = [media, second]

        changed = sync_assets(document, project, media_files, {media_id: run})
        assert changed is True
        assert len(document.assets.items) == 2
        assert document.assets.revision == 2
        assert document.meta.revision == 2

        changed_again = sync_assets(document, project, media_files, {media_id: run})
        assert changed_again is False
        assert len(document.assets.items) == 2
        assert document.assets.revision == 2


def test_sync_updates_name_and_analysis_duration(
    sqlite_factory, storage, project_media, analysis_run, editing_config
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        project = _load_project(db, project_id)
        media = db.get(MediaFile, media_id)
        run = db.get(AnalysisRun, analysis_run)
        document = build_document(project, [media], {media_id: run}, editing_config)

    # Rename only: meta revision moves, assets revision does not.
    project.name = "新的项目名"
    changed = sync_assets(document, project, [media], {media_id: run})
    assert changed is True
    assert document.meta.name == "新的项目名"
    assert document.meta.revision == 2
    assert document.assets.revision == 1

    # Analysis duration refresh bumps both revisions.
    run.duration_ms = 70000
    changed = sync_assets(document, project, [media], {media_id: run})
    assert changed is True
    asset = document.assets.items[0]
    assert asset.analysis.duration_ms == 70000
    assert asset.source.probe is not None
    assert asset.source.probe.duration_ms == 70000
    assert document.assets.revision == 2
    assert document.meta.revision == 3
    assert document.meta.last_write is None