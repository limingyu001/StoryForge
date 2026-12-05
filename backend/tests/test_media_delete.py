from __future__ import annotations

from pathlib import Path

from app.models.analysis import AnalysisRun
from app.models.media_file import MediaFile
from app.models.project import Project


def test_delete_unused_media(api_client, sqlite_factory, storage, project_media) -> None:
    project_id, media_id = project_media
    editing = api_client.get(f"/api/projects/{project_id}/editing")
    assert editing.status_code == 200
    revision = editing.json()["revision"]
    source = storage.project_dir(project_id) / "source" / "video.mp4"
    assert source.is_file()

    response = api_client.delete(
        f"/api/projects/{project_id}/media/{media_id}",
        params={"expected_revision": revision, "idempotency_key": "delete-unused-media"},
    )
    assert response.status_code == 204, response.text
    assert not source.exists()
    with sqlite_factory() as db:
        assert db.get(MediaFile, media_id) is None
        assert db.get(Project, project_id).status == "created"
    editing = api_client.get(f"/api/projects/{project_id}/editing").json()
    assert editing["assets"] == []


def test_delete_media_in_use_is_rejected(
    api_client, sqlite_factory, storage, project_media
) -> None:
    project_id, media_id = project_media
    editing = api_client.get(f"/api/projects/{project_id}/editing").json()
    asset_id = editing["assets"][0]["id"]
    sequence = editing["sequences"][0]
    added = api_client.post(
        f"/api/projects/{project_id}/editing/sequences/{sequence['id']}/items",
        json={
            "asset_id": asset_id,
            "source_out_ms": 3000,
            "link_audio": False,
            "expected_revision": sequence["revision"],
        },
    )
    assert added.status_code == 201, added.text

    response = api_client.delete(
        f"/api/projects/{project_id}/media/{media_id}",
        params={"expected_revision": editing["revision"] + 1},
    )
    assert response.status_code == 422
    assert "素材仍在使用中" in response.text
    with sqlite_factory() as db:
        assert db.get(MediaFile, media_id) is not None
    assert (storage.project_dir(project_id) / "source" / "video.mp4").is_file()


def test_delete_media_with_active_analysis_is_conflict(
    api_client, sqlite_factory, project_media
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        db.add(
            AnalysisRun(
                id="run_aaaaaaaaaaaa",
                project_id=project_id,
                media_id=media_id,
                engine_status="running",
                index_status="pending",
                is_active=True,
            )
        )
        db.commit()
    api_client.get(f"/api/projects/{project_id}/editing")
    response = api_client.delete(f"/api/projects/{project_id}/media/{media_id}")
    assert response.status_code == 409
    assert "分析中" in response.text
