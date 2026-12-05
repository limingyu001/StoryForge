from __future__ import annotations

from app.models.analysis import AnalysisRun
from app.models.media_file import MediaFile
from app.models.project import Project


def test_delete_project_removes_rows_and_storage(
    api_client, sqlite_factory, storage, project_media, analysis_run
) -> None:
    project_id, media_id = project_media
    # Materialise the editing document too; its directory must go with the
    # project.
    editing = api_client.get(f"/api/projects/{project_id}/editing")
    assert editing.status_code == 200
    project_dir = storage.project_dir(project_id)
    assert project_dir.is_dir()

    response = api_client.delete(f"/api/projects/{project_id}")
    assert response.status_code == 204, response.text

    with sqlite_factory() as db:
        assert db.get(Project, project_id) is None
        assert db.get(MediaFile, media_id) is None
        assert db.get(AnalysisRun, analysis_run) is None
    assert not project_dir.exists()
    assert api_client.get(f"/api/projects/{project_id}").status_code == 404


def test_delete_missing_project_returns_404(api_client) -> None:
    response = api_client.delete("/api/projects/project_ffffffffffff")
    assert response.status_code == 404