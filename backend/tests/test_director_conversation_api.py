from __future__ import annotations

from app.agents.director.contracts import DirectorInput
from app.agents.editor.stub import StubEditingAgent
from app.models.director_job import DirectorJob
from app.schemas.director_conversation import DirectorMessageCreate
from app.services.director_conversation_service import (
    DirectorConversationService,
)
from editing_helpers import ITEM_ID, make_document, make_item
from revision_helpers import (
    FakeLLM,
    detail_instruction_payload,
    detail_intent_payload,
    make_plan,
)

PROJECT_ID = "project_" + "a" * 12
JOB_ID = "job_" + "1" * 12


def _job(project_id: str, inp: DirectorInput, plan) -> DirectorJob:
    return DirectorJob(
        id=JOB_ID,
        project_id=project_id,
        status="completed",
        input_hash="api-hash",
        input_json=inp.model_dump_json(),
        brief_json=plan.brief.model_dump_json(),
        plan_json=plan.model_dump_json(),
    )


def _write_editing(editing_service, project_id: str, plan) -> None:
    document = make_document(project_id=project_id, items=[make_item()])
    document.extensions["director"] = {
        "plan_job_id": plan.job_id,
        "plan_revision": plan.plan_revision,
        "shot_map": {
            plan.shots[0].shot_key: {
                "storyboard_shot_id": "sht_" + "9" * 12,
                "clip_item_ids": [ITEM_ID],
                "status": "landed",
            }
        },
    }
    editing_service.store.write(document, backup_current=False)


def test_session_message_artifact_and_capabilities(
    api_client,
    sqlite_factory,
    storage,
    editing_service,
    project_media,
    sample_index,
    tmp_path,
) -> None:
    from app.api.deps import (
        get_director_conversation_service,
        get_editing_agent,
    )
    from app.main import app

    project_id, _ = project_media
    inp = DirectorInput(
        job_id=JOB_ID,
        project_id=project_id,
        index=sample_index,
        intent={"raw_text": "剪成 10 分钟"},
    )
    plan = make_plan(inp, tmp_path)
    _write_editing(editing_service, project_id, plan)
    shot_key = plan.shots[0].shot_key
    llm = FakeLLM(
        {
            "revision_intent": detail_intent_payload(shot_key=shot_key),
            "change_classify": {"scope": "detail"},
            "detail_instruction": detail_instruction_payload(shot_key=shot_key),
        }
    )
    service = DirectorConversationService(
        storage=storage,
        editing_service=editing_service,
        llm=llm,
        editing_agent=StubEditingAgent(),
    )

    with sqlite_factory() as db:
        db.add(_job(project_id, inp, plan))
        db.commit()

    app.dependency_overrides[get_director_conversation_service] = lambda: service
    app.dependency_overrides[get_editing_agent] = lambda: StubEditingAgent()

    created = api_client.post(
        f"/api/projects/{project_id}/director/sessions", json={}
    )
    assert created.status_code == 201, created.text
    session_id = created.json()["id"]

    turn = api_client.post(
        f"/api/projects/{project_id}/director/sessions/{session_id}/messages",
        json={"text": "把开头字幕改口语一点"},
    )
    assert turn.status_code == 200, turn.text
    body = turn.json()
    assert body["artifacts"][0]["kind"] == "detail_edit"
    assert body["artifacts"][0]["status"] == "awaiting_confirm"
    artifact_id = body["artifacts"][0]["id"]

    progress = api_client.get(
        f"/api/projects/{project_id}/director/sessions/{session_id}/progress"
    )
    assert progress.status_code == 200, progress.text
    progress_body = progress.json()
    assert progress_body["done"] is True
    assert progress_body["stage"] in {"done", "failed"}
    assert progress_body["elapsed_ms"] >= 0

    read = api_client.get(
        f"/api/projects/{project_id}/director/artifacts/{artifact_id}"
    )
    assert read.status_code == 200
    assert read.json()["payload"]["kind"] == "detail_edit"

    confirmed = api_client.post(
        f"/api/projects/{project_id}/director/artifacts/{artifact_id}/confirm",
        json={},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "unsupported"

    capabilities = api_client.get(
        f"/api/projects/{project_id}/editing/agent/capabilities"
    )
    assert capabilities.status_code == 200
    assert "subtitle_text" in capabilities.json()["supported_detail_categories"]

    dry = api_client.post(
        f"/api/projects/{project_id}/editing/agent/artifacts/dry-run",
        json={"artifact": read.json()["payload"], "editing_revision": 1},
    )
    assert dry.status_code == 200, dry.text
    assert dry.json()["shot_list_changed"] is False


def test_missing_session_returns_404(api_client) -> None:
    response = api_client.get(
        f"/api/projects/{PROJECT_ID}/director/sessions/dsn_missing"
    )
    assert response.status_code == 404

def test_guard_maps_director_model_failures_to_502() -> None:
    import pytest
    from fastapi import HTTPException

    from app.agents.director.errors import DirectorJobError
    from app.api.routes.director_conversation import _guard

    def _boom():
        raise DirectorJobError("E201", "upstream timeout")

    with pytest.raises(HTTPException) as excinfo:
        _guard(_boom)
    assert excinfo.value.status_code == 502
    assert "E201" in excinfo.value.detail
