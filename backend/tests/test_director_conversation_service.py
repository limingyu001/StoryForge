from __future__ import annotations

import json

import pytest

from app.agents.director.contracts import DirectorInput, DirectorPlan
from app.agents.editor.contracts import (
    ApplyReport,
    DryRunResult,
    EditingAgentCapabilities,
)
from app.agents.editor.stub import StubEditingAgent
from app.core.exceptions import (
    DirectorArtifactConflictError,
)
from app.models.director_job import DirectorJob
from app.models.project import Project
from app.models.director_session import (
    DirectorArtifact,
    DirectorMessage,
    DirectorSession,
)
from app.schemas.director_conversation import DirectorMessageCreate
from app.services.director_conversation_service import (
    DirectorConversationService,
)
from editing_helpers import ITEM_ID, make_document, make_item
from revision_helpers import (
    FakeLLM,
    detail_instruction_payload,
    detail_intent_payload,
    framework_intent_payload,
    make_plan,
)

PROJECT_ID = "project_" + "a" * 12
JOB_ID = "job_" + "1" * 12


class AppliedAgent(StubEditingAgent):
    def apply(self, artifact, *, editing_revision: int) -> ApplyReport:
        return ApplyReport(
            artifact_id=artifact.revision_id
            if artifact.kind == "storyboard_revision"
            else artifact.instruction_id,
            status="applied",
            base_revision=editing_revision,
            new_revision=editing_revision + 1,
            interpreted_as="测试执行成功",
            shot_list_changed=artifact.kind == "storyboard_revision",
        )

    def dry_run(self, artifact, *, editing_revision: int) -> DryRunResult:
        return DryRunResult(
            artifact_id=artifact.revision_id
            if artifact.kind == "storyboard_revision"
            else artifact.instruction_id,
            shot_list_changed=True,
        )


def _make_job(
    db,
    *,
    project_id: str,
    inp: DirectorInput,
    plan: DirectorPlan,
    job_id: str = JOB_ID,
) -> DirectorJob:
    job = DirectorJob(
        id=job_id,
        project_id=project_id,
        status="completed",
        input_hash="hash-" + job_id,
        input_json=inp.model_dump_json(),
        brief_json=plan.brief.model_dump_json(),
        plan_json=plan.model_dump_json(),
    )
    db.add(job)
    db.commit()
    return job


def _make_input(project_id: str, sample_index: dict, job_id: str = JOB_ID):
    return DirectorInput(
        job_id=job_id,
        project_id=project_id,
        index=sample_index,
        intent={"raw_text": "剪成 10 分钟"},
    )


def _write_editing_document(editing_service, project_id: str, plan: DirectorPlan):
    document = make_document(
        project_id=project_id, items=[make_item()]
    )
    document.extensions["director"] = {
        "session_id": "dsn_test",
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


def _service(editing_service, storage, llm, agent=None):
    return DirectorConversationService(
        storage=storage,
        editing_service=editing_service,
        llm=llm,
        editing_agent=agent or StubEditingAgent(),
        context_messages=5,
    )


def test_create_session_without_editing_binding_uses_latest_job(
    sqlite_factory, storage, editing_service, project_media, sample_index, tmp_path
) -> None:
    project_id, _ = project_media
    inp = _make_input(project_id, sample_index)
    plan = make_plan(inp, tmp_path)
    # No editing document / no extensions.director binding: this is the
    # "plan generated, workbench just opened" path that previously hit a
    # DirectorJob.created_at attribute error.
    service = _service(editing_service, storage, FakeLLM())

    with sqlite_factory() as db:
        _make_job(db, project_id=project_id, inp=inp, plan=plan)
        session = service.create_session(db, project_id)
        assert session.plan_job_id == JOB_ID
        assert session.binding_ready is False
        assert session.first_cut_ready is False


def test_detail_session_message_confirm_and_cancel(
    sqlite_factory, storage, editing_service, project_media, sample_index, tmp_path
) -> None:
    project_id, _ = project_media
    inp = _make_input(project_id, sample_index)
    plan = make_plan(inp, tmp_path)
    _write_editing_document(editing_service, project_id, plan)
    shot_key = plan.shots[0].shot_key
    llm = FakeLLM(
        {
            "revision_intent": detail_intent_payload(shot_key=shot_key),
            "change_classify": {"scope": "detail"},
            "detail_instruction": detail_instruction_payload(shot_key=shot_key),
        }
    )
    service = _service(editing_service, storage, llm)

    with sqlite_factory() as db:
        _make_job(db, project_id=project_id, inp=inp, plan=plan)
        session = service.create_session(db, project_id)
        assert session.status == "active"
        assert session.plan_job_id == JOB_ID

        turn = service.post_message(
            db,
            project_id,
            session.id,
            DirectorMessageCreate(text="把开头字幕改口语一点"),
        )
        assert turn.artifacts
        artifact = turn.artifacts[0]
        assert artifact.kind == "detail_edit"
        assert artifact.status == "awaiting_confirm"
        assert artifact.report is None

        # A pending artifact blocks a second intent.
        with pytest.raises(DirectorArtifactConflictError):
            service.post_message(
                db,
                project_id,
                session.id,
                DirectorMessageCreate(text="再改一下"),
            )

        confirmed = service.confirm_artifact(
            db, project_id, artifact.id
        )
        assert confirmed.status == "unsupported"
        assert confirmed.report is not None
        assert db.get(DirectorArtifact, artifact.id) is not None


def test_idempotent_client_message(
    sqlite_factory, storage, editing_service, project_media, sample_index, tmp_path
) -> None:
    project_id, _ = project_media
    inp = _make_input(project_id, sample_index)
    plan = make_plan(inp, tmp_path)
    _write_editing_document(editing_service, project_id, plan)
    shot_key = plan.shots[0].shot_key
    llm = FakeLLM(
        {
            "revision_intent": detail_intent_payload(shot_key=shot_key),
            "change_classify": {"scope": "detail"},
            "detail_instruction": detail_instruction_payload(shot_key=shot_key),
        }
    )
    service = _service(editing_service, storage, llm)

    with sqlite_factory() as db:
        _make_job(db, project_id=project_id, inp=inp, plan=plan)
        session = service.create_session(db, project_id)
        payload = DirectorMessageCreate(
            text="把开头字幕改口语一点", client_message_id="client-1"
        )
        first = service.post_message(db, project_id, session.id, payload)
        second = service.post_message(db, project_id, session.id, payload)
        assert first.message.id == second.message.id
        count = db.query(DirectorMessage).filter_by(session_id=session.id).count()
        assert count == 2  # one user + one director


def test_framework_apply_updates_plan_and_archives_old_session(
    sqlite_factory, storage, editing_service, project_media, sample_index, tmp_path
) -> None:
    project_id, _ = project_media
    inp = _make_input(project_id, sample_index)
    plan = make_plan(inp, tmp_path)
    _write_editing_document(editing_service, project_id, plan)
    act_id = "act_2"
    act = next(item for item in plan.story.acts if item.act_id == act_id)
    shots = [
        shot.model_dump(mode="json")
        for shot in plan.shots
        if shot.act_id == act_id
    ]
    llm = FakeLLM(
        {
            "revision_intent": framework_intent_payload(act_id=act_id),
            "change_classify": {"scope": "framework"},
            "story_revision": {
                "act": act.model_dump(mode="json"),
                "shots": shots,
            },
        }
    )
    service = _service(editing_service, storage, llm, AppliedAgent())

    with sqlite_factory() as db:
        _make_job(db, project_id=project_id, inp=inp, plan=plan)
        session = service.create_session(db, project_id)
        turn = service.post_message(
            db,
            project_id,
            session.id,
            DirectorMessageCreate(text="把这一幕换掉", mode="preview_only"),
        )
        artifact = turn.artifacts[0]
        assert artifact.kind == "storyboard_revision"
        assert artifact.status == "awaiting_apply"

        applied = service.confirm_artifact(db, project_id, artifact.id)
        assert applied.status == "applied"

        session_record = db.get(DirectorSession, session.id)
        db.refresh(session_record)
        assert session_record.active_plan_revision == plan.plan_revision + 1
        job = db.get(DirectorJob, JOB_ID)
        assert job is not None
        assert json.loads(job.plan_json)["plan_revision"] == plan.plan_revision + 1

        # A regenerated plan starts a new session and archives the old one.
        second_job_id = "job_" + "2" * 12
        second_plan = plan.model_copy(
            update={"job_id": second_job_id, "plan_revision": 1}
        )
        second_inp = _make_input(project_id, sample_index, job_id=second_job_id)
        _make_job(
            db,
            project_id=project_id,
            inp=second_inp,
            plan=second_plan,
            job_id=second_job_id,
        )
        new_session = service.create_session(
            db, project_id, plan_job_id=second_job_id
        )
        db.refresh(session_record)
        assert session_record.status == "archived"
        assert new_session.plan_job_id == second_job_id

def test_stale_artifact_is_marked_conflict_on_confirm(
    sqlite_factory, storage, editing_service, project_media, sample_index, tmp_path
) -> None:
    project_id, _ = project_media
    inp = _make_input(project_id, sample_index)
    plan = make_plan(inp, tmp_path)
    _write_editing_document(editing_service, project_id, plan)
    shot_key = plan.shots[0].shot_key
    llm = FakeLLM(
        {
            "revision_intent": detail_intent_payload(shot_key=shot_key),
            "change_classify": {"scope": "detail"},
            "detail_instruction": detail_instruction_payload(shot_key=shot_key),
        }
    )
    service = _service(editing_service, storage, llm, AppliedAgent())

    with sqlite_factory() as db:
        _make_job(db, project_id=project_id, inp=inp, plan=plan)
        session = service.create_session(db, project_id)
        turn = service.post_message(
            db,
            project_id,
            session.id,
            DirectorMessageCreate(
                text="把开头字幕改口语一点", mode="preview_only"
            ),
        )
        artifact = turn.artifacts[0]
        assert artifact.status in {"awaiting_confirm", "awaiting_apply"}

        # The user edits the timeline after the artifact was generated.
        project = db.get(Project, project_id)
        document = editing_service.ensure_document(db, project).document
        document.meta.revision += 1
        editing_service.store.write(document, backup_current=False)
        meta_after_edit = document.meta.revision

        confirmed = service.confirm_artifact(db, project_id, artifact.id)
        assert confirmed.status == "conflict"
        assert confirmed.report is not None
        assert "基线" in confirmed.report["interpreted_as"]

        current = editing_service.ensure_document(db, project).document
        assert current.meta.revision == meta_after_edit
        session_record = db.get(DirectorSession, session.id)
        db.refresh(session_record)
        state = json.loads(session_record.session_state_json)
        assert artifact.id not in state.get("pending_artifact_ids", [])


def test_persist_artifact_regenerates_a_colliding_id(
    sqlite_factory, storage, editing_service, project_media, sample_index, tmp_path
) -> None:
    import re

    from app.agents.director.revision_contracts import (
        DetailEditInstruction,
        PlanBase,
        RevisionIntent,
    )

    project_id, _ = project_media
    inp = _make_input(project_id, sample_index)
    plan = make_plan(inp, tmp_path)
    service = _service(
        editing_service, storage, FakeLLM(), AppliedAgent()
    )

    with sqlite_factory() as db:
        _make_job(db, project_id=project_id, inp=inp, plan=plan)
        session = service.create_session(db, project_id)
        db.add(
            DirectorArtifact(
                id="ins_test",
                session_id=session.id,
                project_id=project_id,
                kind="detail_edit",
                status="applied",
            )
        )
        db.commit()
        session_record = db.get(DirectorSession, session.id)
        artifact = DetailEditInstruction(
            instruction_id="ins_test",
            session_id=session.id,
            project_id=project_id,
            base=PlanBase(plan_job_id=plan.job_id, plan_revision=1),
            intent=RevisionIntent(raw_text="x", summary="x"),
            human_summary="x",
        )
        store = service.context_service.plan_store(project_id)
        record = service._persist_artifact(
            db,
            session_record,
            artifact,
            "awaiting_apply",
            store,
            None,
        )
        db.commit()
        assert record.id != "ins_test"
        assert re.fullmatch(r"ins_[0-9a-f]{12}", record.id)
        payload = json.loads(record.payload_json)
        assert payload["instruction_id"] == record.id
