from __future__ import annotations

import pytest

from app.core.exceptions import StorageError


def test_analysis_paths_stay_inside_project(storage, project_media) -> None:
    project_id, media_id = project_media
    resolved = storage.resolve_analysis_path(project_id, "analysis/run.json")
    assert resolved.is_relative_to(storage.project_dir(project_id))
    with pytest.raises(StorageError):
        storage.resolve_analysis_path(project_id, "../outside.json")
    with pytest.raises(StorageError):
        storage.resolve_analysis_path(project_id, "C:\\Windows\\evil.json")
    with pytest.raises(StorageError):
        storage.resolve_analysis_path(project_id, "")


def test_analysis_ids_are_validated(storage, project_media) -> None:
    project_id, media_id = project_media
    with pytest.raises(StorageError):
        storage.analysis_run_dir(project_id, "../media", "run_" + "a" * 12)
    with pytest.raises(StorageError):
        storage.analysis_run_dir(project_id, media_id, "../../run")
    with pytest.raises(StorageError):
        storage.analysis_log_path(project_id, "run_bad")


def test_editing_paths_stay_inside_project(storage, project_media) -> None:
    project_id, _ = project_media
    project_dir = storage.project_dir(project_id)
    editing_dir = storage.editing_dir(project_id)

    assert editing_dir == project_dir / "editing"
    assert editing_dir.is_dir()
    assert storage.editing_document_path(project_id) == editing_dir / "project.json"
    assert storage.editing_backup_path(project_id) == editing_dir / "project.json.bak"
    assert storage.editing_lock_path(project_id) == editing_dir / ".project.lock"
    assert storage.ensure_editing_dir(project_id) == editing_dir


def test_editing_paths_reject_invalid_project_id(storage) -> None:
    with pytest.raises(StorageError):
        storage.editing_document_path("../etc")
    with pytest.raises(StorageError):
        storage.editing_backup_path("project_bad")
    with pytest.raises(StorageError):
        storage.editing_lock_path("project_" + "A" * 12)


def test_p1_editing_paths_stay_inside_project(storage, project_media) -> None:
    project_id, _ = project_media
    editing_dir = storage.editing_dir(project_id)
    snapshots = storage.editing_snapshots_dir(project_id)
    assert snapshots == editing_dir / "snapshots"
    assert storage.editing_snapshot_index_path(project_id) == snapshots / "index.json"
    assert storage.editing_changes_path(project_id) == editing_dir / "changes.jsonl"
    assert (
        storage.editing_idempotency_path(project_id)
        == editing_dir / "idempotency.json"
    )
    workspace = storage.editing_workspace_dir(project_id)
    assert workspace == editing_dir / "workspace"
    assert storage.editing_workspace_path(project_id, "desktop_1") == (
        workspace / "desktop_1.json"
    )


def test_p1_paths_reject_invalid_client_and_traversal(storage, project_media) -> None:
    project_id, _ = project_media
    with pytest.raises(StorageError):
        storage.editing_workspace_path(project_id, "../evil")
    with pytest.raises(StorageError):
        storage.editing_workspace_path(project_id, "bad/client")
    with pytest.raises(StorageError):
        storage.editing_workspace_path(project_id, "")

    resolved = storage.resolve_editing_relative_path(
        project_id, "snapshots/versions/ver_" + "a" * 12 + ".json"
    )
    assert resolved.is_relative_to(storage.editing_dir(project_id))
    with pytest.raises(StorageError):
        storage.resolve_editing_relative_path(project_id, "../outside.json")
    with pytest.raises(StorageError):
        storage.resolve_editing_relative_path(project_id, "C:\\evil.json")


def test_resolve_project_relative_path(storage, project_media) -> None:
    project_id, _ = project_media
    resolved = storage.resolve_project_relative_path(
        project_id, "source/video.mp4"
    )
    assert resolved.is_relative_to(storage.project_dir(project_id))
    with pytest.raises(StorageError):
        storage.resolve_project_relative_path(project_id, "../outside.mp4")
    with pytest.raises(StorageError):
        storage.resolve_project_relative_path(project_id, "C:\\Windows\\evil.mp4")
    with pytest.raises(StorageError):
        storage.resolve_project_relative_path(project_id, "")


def test_cleanup_keeps_product_json(storage, project_media) -> None:
    project_id, media_id = project_media
    run_id = "run_" + "e" * 12
    run_dir = storage.ensure_analysis_run_dir(project_id, media_id, run_id)
    (run_dir / "analysis_detail.json").write_text("{}", encoding="utf-8")
    (run_dir / "search_index.json").write_text("{}", encoding="utf-8")
    (run_dir / "frames" / "frame.jpg").write_bytes(b"jpg")
    storage.remove_analysis_intermediates(project_id, media_id, run_id)
    assert (run_dir / "analysis_detail.json").is_file()
    assert (run_dir / "search_index.json").is_file()
    assert not (run_dir / "frames").exists()