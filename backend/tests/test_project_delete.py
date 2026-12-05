from __future__ import annotations

from app.models.analysis import AnalysisRun
from app.models.director_job import DirectorJob
from app.models.director_session import (
    DirectorArtifact,
    DirectorMessage,
    DirectorSession,
)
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


def test_delete_project_removes_director_conversation_rows(
    api_client, sqlite_factory, project_media
) -> None:
    project_id, _ = project_media
    job_id = "job_" + "1" * 12
    session_id = "dsn_" + "2" * 12
    message_id = "msg_" + "3" * 12
    artifact_id = "art_" + "4" * 12

    with sqlite_factory() as db:
        db.add(
            DirectorJob(
                id=job_id,
                project_id=project_id,
                status="completed",
                input_hash="hash",
                input_json="{}",
            )
        )
        db.flush()
        db.add(
            DirectorSession(
                id=session_id,
                project_id=project_id,
                plan_job_id=job_id,
            )
        )
        db.flush()
        db.add_all(
            [
                DirectorMessage(
                    id=message_id,
                    session_id=session_id,
                    role="user",
                    text="改一下开头",
                ),
                DirectorArtifact(
                    id=artifact_id,
                    session_id=session_id,
                    project_id=project_id,
                    kind="detail_edit",
                    status="draft",
                ),
            ]
        )
        db.commit()

    response = api_client.delete(f"/api/projects/{project_id}")
    assert response.status_code == 204, response.text

    with sqlite_factory() as db:
        assert db.get(DirectorArtifact, artifact_id) is None
        assert db.get(DirectorMessage, message_id) is None
        assert db.get(DirectorSession, session_id) is None
        assert db.get(DirectorJob, job_id) is None


def test_delete_missing_project_returns_404(api_client) -> None:
    response = api_client.delete("/api/projects/project_ffffffffffff")
    assert response.status_code == 404