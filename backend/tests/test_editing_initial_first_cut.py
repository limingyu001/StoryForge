"""The initial director plan is offered as a confirmable first-cut card."""

from __future__ import annotations

import json

from app.agents.director.contracts import DirectorInput
from app.agents.editor.service import EditingAgentService
from app.agents.editor.stub import StubEditingAgent
from app.models.director_job import DirectorJob
from app.models.director_session import DirectorArtifact, DirectorMessage, DirectorSession
from app.models.project import Project
from app.schemas.director_conversation import DirectorMessageCreate
from app.services.director_conversation_service import (
    DirectorConversationService,
)
from editing_agent_helpers import make_director_plan
from editing_helpers import make_item


def _service(editing_service, storage, agent=None):
    return DirectorConversationService(
        storage=storage,
        editing_service=editing_service,
        llm=None,
        editing_agent=agent or StubEditingAgent(),
        context_messages=5,
    )


def _make_job(db, project_id: str, plan) -> None:
    inp = DirectorInput(
        job_id=plan.job_id,
        project_id=project_id,
        index={"media": []},
        intent={"raw_text": "按导演方案铺首剪"},
    )
    db.add(
        DirectorJob(
            id=plan.job_id,
            project_id=project_id,
            status="completed",
            input_hash="hash-initial-first-cut",
            input_json=inp.model_dump_json(),
            brief_json=plan.brief.model_dump_json(),
            plan_json=plan.model_dump_json(),
        )
    )
    db.commit()


def _initial_artifact(db, session_id: str) -> DirectorArtifact | None:
    return db.query(DirectorArtifact).filter_by(
        session_id=session_id, kind="storyboard_revision"
    ).first()


def test_new_session_offers_an_initial_first_cut_card(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    plan = make_director_plan(project_id, media_id)
    service = _service(editing_service, storage)

    with sqlite_factory() as db:
        _make_job(db, project_id, plan)
        session = service.create_session(db, project_id)
        record = _initial_artifact(db, session.id)
        assert record is not None
        assert record.status == "awaiting_confirm"
        payload = json.loads(record.payload_json)
        assert payload["kind"] == "storyboard_revision"
        assert payload["plan_revision"] == plan.plan_revision
        assert "首剪" in payload["human_summary"]

        messages = list(
            db.query(DirectorMessage)
            .filter_by(session_id=session.id)
            .order_by(DirectorMessage.created_at.asc())
        )
        assert len(messages) == 1
        assert messages[0].role == "director"
        assert json.loads(messages[0].artifact_ids_json) == [record.id]
        assert "首剪" in messages[0].text

        # A second session fetch must not duplicate the offer.
        service.create_session(db, project_id)
        count = (
            db.query(DirectorArtifact)
            .filter_by(session_id=session.id, kind="storyboard_revision")
            .count()
        )
        assert count == 1
        message_count = (
            db.query(DirectorMessage)
            .filter_by(session_id=session.id)
            .count()
        )
        assert message_count == 1


def test_confirming_the_initial_card_lays_the_first_cut(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    plan = make_director_plan(project_id, media_id)
    agent = EditingAgentService(
        editing_service=editing_service, session_factory=sqlite_factory
    )
    service = _service(editing_service, storage, agent=agent)

    with sqlite_factory() as db:
        _make_job(db, project_id, plan)
        session = service.create_session(db, project_id)
        record = _initial_artifact(db, session.id)
        assert record is not None

        applied = service.confirm_artifact(db, project_id, record.id)
        assert applied.status == "applied", applied
        assert applied.report is not None
        assert applied.report["applied_operations"][0]["type"] == "assemble_first_cut"

        project = db.get(Project, project_id)
        document = editing_service.ensure_document(db, project).document
        item_count = sum(
            len(track.items) for track in document.sequences[0].tracks
        )
        assert item_count == 9
        binding = document.extensions.get("director") or {}
        assert binding.get("shot_map")
        assert binding.get("first_cut_at")


def test_non_empty_timeline_gets_no_initial_card(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    plan = make_director_plan(project_id, media_id)
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document = editing_service.ensure_document(db, project).document
        asset_id = document.assets.items[0].id
        document.sequences[0].tracks[0].items.append(
            make_item(item_id="itm_" + "a" * 12, asset_id=asset_id)
        )
        editing_service.store.write(document, backup_current=False)

    service = _service(editing_service, storage)
    with sqlite_factory() as db:
        _make_job(db, project_id, plan)
        session = service.create_session(db, project_id)
        assert _initial_artifact(db, session.id) is None


def test_cancelled_initial_card_is_not_recreated(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    plan = make_director_plan(project_id, media_id)
    service = _service(editing_service, storage)
    with sqlite_factory() as db:
        _make_job(db, project_id, plan)
        session = service.create_session(db, project_id)
        record = _initial_artifact(db, session.id)
        assert record is not None
        service.cancel_artifact(db, project_id, record.id)

        service.create_session(db, project_id)
        assert (
            db.query(DirectorArtifact)
            .filter_by(session_id=session.id, kind="storyboard_revision")
            .count()
            == 1
        )


def test_initial_card_does_not_block_asking_for_a_revision(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    from revision_helpers import FakeLLM, detail_intent_payload

    project_id, media_id = project_media
    plan = make_director_plan(project_id, media_id)
    intent = detail_intent_payload(shot_key=plan.shots[0].shot_key)
    intent["needs_clarification"] = True
    intent["clarification_question"] = "你想改哪一段？"
    service = DirectorConversationService(
        storage=storage,
        editing_service=editing_service,
        llm=FakeLLM({"revision_intent": intent}),
        editing_agent=StubEditingAgent(),
        context_messages=5,
    )
    with sqlite_factory() as db:
        _make_job(db, project_id, plan)
        session = service.create_session(db, project_id)
        turn = service.post_message(
            db,
            project_id,
            session.id,
            DirectorMessageCreate(text="先改一下第二幕", mode="preview_only"),
        )
        assert turn.needs_clarification is True
        # The pending first-cut offer is still available.
        assert _initial_artifact(db, session.id) is not None


def test_session_record_is_created_with_the_card(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    plan = make_director_plan(project_id, media_id)
    service = _service(editing_service, storage)
    with sqlite_factory() as db:
        _make_job(db, project_id, plan)
        session = service.create_session(db, project_id)
        record = db.get(DirectorSession, session.id)
        assert record is not None
        state = json.loads(record.session_state_json)
        artifact = _initial_artifact(db, session.id)
        assert artifact is not None
        assert artifact.id in state.get("pending_artifact_ids", [])