from __future__ import annotations

import json

import pytest

from app.core.exceptions import EditingWorkspaceInvalidError
from app.models.project import Project


def test_workspace_get_save_and_isolation(
    sqlite_factory, storage, project_media, editing_service
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        loaded = editing_service.ensure_document(db, project)
        revision = loaded.document.meta.revision

    empty = editing_service.get_workspace(project_id, "desktop_a")
    assert empty["state"] == {}

    saved = editing_service.save_workspace(
        project_id, "desktop_a", {"playhead": {"time_ms": 1200}}
    )
    assert saved["state"]["playhead"]["time_ms"] == 1200

    other = editing_service.get_workspace(project_id, "desktop_b")
    assert other["state"] == {}

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        loaded = editing_service.ensure_document(db, project)
        assert loaded.document.meta.revision == revision


def test_workspace_corrupt_file_returns_empty(
    sqlite_factory, storage, project_media, editing_service
) -> None:
    project_id, _ = project_media
    path = storage.editing_workspace_path(project_id, "desktop_c")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{ broken", encoding="utf-8")
    result = editing_service.get_workspace(project_id, "desktop_c")
    assert result["state"] == {}


def test_workspace_rejects_invalid_client_and_large_state(
    sqlite_factory, storage, project_media, editing_service
) -> None:
    project_id, _ = project_media
    with pytest.raises(EditingWorkspaceInvalidError):
        editing_service.get_workspace(project_id, "../bad")
    with pytest.raises(EditingWorkspaceInvalidError):
        editing_service.save_workspace(
            project_id, "desktop_d", {"blob": "x" * (300 * 1024)}
        )