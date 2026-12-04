"""Service layer + HTTP API integration (SQLite, offline stub LLM)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_director_service
from app.db.session import get_db
from app.main import app
from app.services.director_service import DirectorService

PROJECT_ID = "project_abc123def456"


@pytest.fixture
def client(db_session):
    app.dependency_overrides[get_db] = lambda: db_session
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def service() -> DirectorService:
    get_director_service.cache_clear()
    return get_director_service()


def _payload(index, **overrides):
    data = {"index": index, "intent": {"raw_text": "10 分钟横屏纪录片"}}
    data.update(overrides)
    return data


def _create(client, index, **overrides):
    return client.post(
        f"/api/projects/{PROJECT_ID}/director", json=_payload(index, **overrides)
    )


def test_create_job_and_read_plan(client, project, sample_index):
    response = _create(client, sample_index)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "completed"
    assert body["degraded"] is False
    assert body["has_plan"] is True
    job_id = body["id"]

    plan = client.get(f"/api/projects/{PROJECT_ID}/director/jobs/{job_id}/plan")
    assert plan.status_code == 200
    assert len(plan.json()["shots"]) == 25
    assert plan.json()["render_spec"]["total_duration_ms"] == 600_000

    listed = client.get(f"/api/projects/{PROJECT_ID}/director/jobs")
    assert listed.status_code == 200
    assert any(job["id"] == job_id for job in listed.json())


def test_create_job_is_idempotent(client, project, sample_index):
    first = _create(client, sample_index).json()
    second = _create(client, sample_index).json()
    assert first["id"] == second["id"]
    assert second["attempts"] == first["attempts"]


def test_queued_job_can_be_cancelled(client, project, sample_index):
    created = _create(client, sample_index, execute=False)
    assert created.status_code == 201
    job_id = created.json()["id"]
    assert created.json()["status"] == "queued"

    cancelled = client.post(
        f"/api/projects/{PROJECT_ID}/director/jobs/{job_id}/cancel"
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"


def test_hitl_review_flow(client, project, sample_index):
    created = _create(
        client,
        sample_index,
        intent={"raw_text": "人工确认版"},
        policy={"hitl": True},
    )
    job_id = created.json()["id"]
    assert created.json()["status"] == "awaiting_review"

    approved = client.post(
        f"/api/projects/{PROJECT_ID}/director/jobs/{job_id}/review",
        json={"approve": True},
    )
    assert approved.status_code == 200
    assert approved.json()["status"] == "completed"


def test_review_reject_reruns(client, project, sample_index, db_session):
    created = _create(
        client,
        sample_index,
        intent={"raw_text": "打回测试"},
        policy={"hitl": True},
    )
    job_id = created.json()["id"]
    rejected = client.post(
        f"/api/projects/{PROJECT_ID}/director/jobs/{job_id}/review",
        json={"approve": False, "feedback": "节奏再慢一点"},
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "awaiting_review"
    assert rejected.json()["revision_count"] == 1


def test_review_timeout_auto_approves(client, project, sample_index, db_session):
    from datetime import datetime, timedelta, timezone

    from app.models import DirectorEventRecord, DirectorJob

    created = _create(
        client,
        sample_index,
        intent={"raw_text": "24 小时超时测试"},
        policy={"hitl": True},
    )
    job_id = created.json()["id"]
    assert created.json()["status"] == "awaiting_review"

    job = db_session.get(DirectorJob, job_id)
    job.updated_at = datetime.now(timezone.utc) - timedelta(hours=25)
    db_session.commit()

    # A read is enough to trigger the deterministic REVIEW_TIMEOUT transition.
    got = client.get(f"/api/projects/{PROJECT_ID}/director/jobs/{job_id}")
    assert got.status_code == 200
    assert got.json()["status"] == "completed"

    events = (
        db_session.query(DirectorEventRecord)
        .filter_by(job_id=job_id)
        .order_by(DirectorEventRecord.seq)
        .all()
    )
    assert events[-1].event == "REVIEW_TIMEOUT"
    assert events[-1].to_state == "completed"


def test_unknown_job_returns_404(client, project):
    response = client.get(
        f"/api/projects/{PROJECT_ID}/director/jobs/job_doesnotexist"
    )
    assert response.status_code == 404


def test_review_on_completed_job_returns_409(client, project, sample_index):
    job_id = _create(client, sample_index).json()["id"]
    response = client.post(
        f"/api/projects/{PROJECT_ID}/director/jobs/{job_id}/review",
        json={"approve": True},
    )
    assert response.status_code == 409


def test_plan_missing_for_queued_job_returns_404(client, project, sample_index):
    job_id = _create(client, sample_index, execute=False).json()["id"]
    response = client.get(
        f"/api/projects/{PROJECT_ID}/director/jobs/{job_id}/plan"
    )
    assert response.status_code == 404


def test_service_persists_events(db_session, project, sample_index, service):
    from app.models import DirectorEventRecord
    from app.schemas.director import DirectorJobCreate

    job = service.create_job(
        db_session,
        PROJECT_ID,
        DirectorJobCreate(
            index=sample_index, intent={"raw_text": "service 层事件测试"}
        ),
    )
    events = (
        db_session.query(DirectorEventRecord)
        .filter_by(job_id=job.id)
        .order_by(DirectorEventRecord.seq)
        .all()
    )
    assert [e.event for e in events] == [
        "START",
        "LOADED",
        "BRIEF_READY",
        "STRUCTURE_READY",
        "ALL_ACTS_DONE",
        "VALID",
    ]
    assert [e.seq for e in events] == [1, 2, 3, 4, 5, 6]
