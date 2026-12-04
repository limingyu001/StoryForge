"""The director must read the project's material from the database first."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.exceptions import DirectorJobConflictError
from app.db.session import get_db
from app.main import app
from app.models.analysis import AnalysisDocument, AnalysisRun
from app.models.media_file import MediaFile
from app.services.director_index import build_project_index

PROJECT_ID = "project_abc123def456"


def _payload(**overrides):
    data = {
        "intent": {
            "raw_text": "把素材剪成一个短片",
            "target_duration_ms": 10_000,
        },
        "policy": {"short_source_action": "clamp_to_source"},
    }
    data.update(overrides)
    return data


@pytest.fixture
def client(db_session):
    app.dependency_overrides[get_db] = lambda: db_session
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _add_analysed_media(
    db_session,
    *,
    media_id: str = "media_000000000001",
    run_id: str = "run_000000000001",
    file_name: str = "clip.mp4",
    duration_ms: int = 12_000,
    scene_offset: int = 0,
) -> None:
    db_session.add(
        MediaFile(
            id=media_id,
            project_id=PROJECT_ID,
            file_name=file_name,
            file_path=f"source/{file_name}",
            file_type="video",
            file_size=1024,
        )
    )
    db_session.add(
        AnalysisRun(
            id=run_id,
            project_id=PROJECT_ID,
            media_id=media_id,
            engine_status="succeeded",
            index_status="ready",
            index_path=f"analysis/{media_id}/{run_id}/search_index.json",
            detail_path=f"analysis/{media_id}/{run_id}/analysis_detail.json",
            duration_ms=duration_ms,
            has_audio=True,
            is_active=True,
        )
    )
    db_session.add(
        AnalysisDocument(
            run_id=run_id,
            kind="overall",
            payload={
                "schema_version": "1.0",
                "generated_at_utc": "2026-12-04T00:00:00+00:00",
                "duration_ms": duration_ms,
                "truncated": {"scenes": False, "transcript": False},
                "overall": {
                    "title": "测试素材",
                    "one_line_summary": "一段用于测试的素材",
                    "keywords": ["测试"],
                },
                "scenes": [
                    {
                        "scene_id": "scene_0001",
                        "span": {
                            "start_ms": scene_offset,
                            "end_ms": scene_offset + duration_ms,
                        },
                        "summary": "场景摘要",
                        "narrative_role": "发展",
                        "highlight": True,
                    }
                ],
                "key_moments": [
                    {
                        "moment_id": "moment_0001",
                        "span": {
                            "start_ms": scene_offset + 1_000,
                            "end_ms": scene_offset + 3_000,
                        },
                        "title": "高光瞬间",
                        "scene_id": "scene_0001",
                    }
                ],
                "transcript_outline": [
                    {
                        "span": {
                            "start_ms": scene_offset,
                            "end_ms": scene_offset + duration_ms,
                        },
                        "gist": "对白摘要",
                        "utterance_ids": ["uttr_0001"],
                    }
                ],
            },
        )
    )
    db_session.commit()


def test_build_index_reads_media_scenes_and_evidence(db_session, project):
    _add_analysed_media(db_session)

    index = build_project_index(db_session, PROJECT_ID)

    assert index["schema_version"] == "1.0"
    assert index["stats"]["media_count"] == 1
    assert index["media"][0]["media_id"] == "media_000000000001"
    assert index["media"][0]["duration_ms"] == 12_000
    assert index["scenes"][0]["scene_id"] == "media_000000000001:scene_0001"
    assert index["scenes"][0]["media_id"] == "media_000000000001"
    assert index["scenes"][0]["source_scene_id"] == "scene_0001"
    assert index["key_moments"][0]["moment_id"] == (
        "media_000000000001:moment_0001"
    )
    assert index["utterances"][0]["utterance_id"] == (
        "media_000000000001:uttr_0001"
    )
    assert index["truncated"] is False


def test_build_index_rejects_unanalysed_video(db_session, project):
    db_session.add(
        MediaFile(
            id="media_000000000002",
            project_id=PROJECT_ID,
            file_name="pending.mp4",
            file_path="source/pending.mp4",
            file_type="video",
            file_size=1024,
        )
    )
    db_session.commit()

    with pytest.raises(DirectorJobConflictError) as excinfo:
        build_project_index(db_session, PROJECT_ID)
    assert "pending.mp4" in str(excinfo.value)


def test_create_job_builds_index_server_side(client, db_session, project):
    _add_analysed_media(db_session)

    response = client.post(f"/api/projects/{PROJECT_ID}/director", json=_payload())
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "completed"
    assert body["has_plan"] is True

    plan = client.get(
        f"/api/projects/{PROJECT_ID}/director/jobs/{body['id']}/plan"
    )
    assert plan.status_code == 200
    assert plan.json()["shots"]
    assert plan.json()["render_spec"]["total_duration_ms"] > 0


def test_background_job_returns_immediately_and_completes(client, db_session, project):
    import time

    _add_analysed_media(db_session)

    created = client.post(
        f"/api/projects/{PROJECT_ID}/director",
        json=_payload(background=True),
    )
    assert created.status_code == 201, created.text
    job_id = created.json()["id"]
    assert created.json()["status"] in {"queued", "loading", "planning", "scripting"}

    status = ""
    for _ in range(100):
        db_session.expire_all()
        status = client.get(
            f"/api/projects/{PROJECT_ID}/director/jobs/{job_id}"
        ).json()["status"]
        if status in {"completed", "failed", "cancelled"}:
            break
        time.sleep(0.05)
    assert status == "completed"


def test_progress_reports_material_and_completed_acts(client, db_session, project):
    _add_analysed_media(db_session)

    created = client.post(f"/api/projects/{PROJECT_ID}/director", json=_payload())
    job_id = created.json()["id"]
    assert created.json()["status"] == "completed"

    progress = client.get(
        f"/api/projects/{PROJECT_ID}/director/jobs/{job_id}/progress"
    )
    assert progress.status_code == 200, progress.text
    body = progress.json()
    assert body["media_count"] == 1
    assert body["scene_count"] == 1
    assert body["moment_count"] == 1
    assert body["utterance_count"] == 1
    assert body["source_duration_ms"] == 12_000
    assert body["structure_ready"] is True
    assert body["validation_ready"] is True
    assert body["acts_done"] == body["acts_total"] == 5
    assert body["shots_done"] > 0


def test_progress_reports_current_act_during_scripting(client, db_session, project):
    from app.agents.director.checkpoints import CheckpointStore, editing_root
    from app.core.config import get_settings
    from app.models.director_job import DirectorJob

    _add_analysed_media(db_session)
    created = client.post(
        f"/api/projects/{PROJECT_ID}/director",
        json=_payload(execute=False),
    )
    job_id = created.json()["id"]

    store = CheckpointStore(editing_root(get_settings().storage_root, PROJECT_ID))
    store.write_checkpoint(
        "structure.json",
        {
            "structure": "chaptered",
            "logline": "",
            "acts": [
                {"act_id": "act_1"},
                {"act_id": "act_2"},
                {"act_id": "act_3"},
            ],
        },
    )
    store.write_act("act_1", {"shots": [{"shot_id": "a"}, {"shot_id": "b"}]})

    job = db_session.get(DirectorJob, job_id)
    job.status = "scripting"
    db_session.commit()

    body = client.get(
        f"/api/projects/{PROJECT_ID}/director/jobs/{job_id}/progress"
    ).json()
    assert body["status"] == "scripting"
    assert body["structure_ready"] is True
    assert body["acts_total"] == 3
    assert body["acts_done"] == 1
    assert body["shots_done"] == 2
    assert body["current_act"] == "act_2"


def test_create_job_reports_missing_analysis(client, db_session, project):
    db_session.add(
        MediaFile(
            id="media_000000000002",
            project_id=PROJECT_ID,
            file_name="pending.mp4",
            file_path="source/pending.mp4",
            file_type="video",
            file_size=1024,
        )
    )
    db_session.commit()

    response = client.post(f"/api/projects/{PROJECT_ID}/director", json=_payload())
    assert response.status_code == 409
    assert "内容分析" in response.json()["detail"]