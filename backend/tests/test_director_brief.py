"""Phase 5: director StorylineBrief -> EditProposal -> atomic apply."""

from __future__ import annotations

import json

from app.agents.director.brief_planner import (
    build_brief_from_plan,
    validate_brief,
)
from app.agents.director.contracts import DirectorInput, DirectorPlan
from app.agents.director.revision_contracts import (
    artifact_id,
    parse_artifact,
)
from app.agents.editor.brief.contracts import EditProposal, StorylineBrief
from app.agents.editor.orchestration.llm import LLMResult
from app.agents.editor.service import EditingAgentService
from app.agents.editor.stub import StubEditingAgent
from app.models.director_job import DirectorJob
from app.models.director_session import DirectorArtifact
from app.models.project import Project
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

JOB_ID = "job_" + "1" * 12


def _make_input(project_id: str, sample_index: dict) -> DirectorInput:
    return DirectorInput(
        job_id=JOB_ID,
        project_id=project_id,
        index=sample_index,
        intent={"raw_text": "剪成 10 分钟"},
    )


def _make_job(db, project_id: str, inp: DirectorInput, plan: DirectorPlan) -> None:
    db.add(
        DirectorJob(
            id=JOB_ID,
            project_id=project_id,
            status="completed",
            input_hash="hash-brief",
            input_json=inp.model_dump_json(),
            brief_json=plan.brief.model_dump_json(),
            plan_json=plan.model_dump_json(),
        )
    )
    db.commit()


def _write_binding(editing_service, project_id: str, plan: DirectorPlan) -> None:
    from app.editing.schema import CURRENT_SCHEMA_VERSION

    document = make_document(project_id=project_id, items=[make_item()])
    document.schema_version = CURRENT_SCHEMA_VERSION
    document.extensions["director"] = {
        "session_id": "dsn_test",
        "plan_job_id": plan.job_id,
        "plan_revision": plan.plan_revision,
        "shot_map": {
            plan.shots[0].shot_key: {
                "clip_item_ids": [ITEM_ID],
                "status": "landed",
            }
        },
    }
    editing_service.store.write(document, backup_current=False)


class FakeBriefAgent(StubEditingAgent):
    def __init__(self, *, propose=None, apply=None) -> None:
        self.propose_calls: list[StorylineBrief] = []
        self.apply_calls: list[tuple[EditProposal, StorylineBrief | None]] = []
        self._propose = propose
        self._apply = apply

    def propose_brief(self, brief: StorylineBrief, *, progress=None) -> dict:
        self.propose_calls.append(brief)
        if self._propose is not None:
            return self._propose(brief)
        return {
            "ok": True,
            "tool": "brief_agent",
            "result": {
                "status": "proposal",
                "outcome": "proposal",
                "message": "已生成提案",
                "proposal": {
                    "proposal_id": "prp_test",
                    "brief_id": brief.brief_id,
                    "session_id": brief.session_id,
                    "project_id": brief.project_id,
                    "summary": "移除章节标题",
                    "operations": [
                        {
                            "op": "remove_text_items",
                            "content_contains": "第",
                        }
                    ],
                },
                "proposal_check": {
                    "ok": True,
                    "candidate_id": "cand_test",
                    "issues": [],
                    "warnings": [],
                },
            },
        }

    def apply_brief(
        self,
        proposal: EditProposal,
        *,
        brief: StorylineBrief | None = None,
    ) -> dict:
        self.apply_calls.append((proposal, brief))
        if self._apply is not None:
            return self._apply(proposal, brief)
        return {
            "ok": True,
            "tool": "brief_apply",
            "result": {
                "status": "applied",
                "message": "剪辑提案已应用",
                "revision": 2,
                "sequence_revision": 2,
                "created_item_ids": ["itm_brief"],
                "updated_item_ids": [],
                "deleted_item_ids": ["itm_old"],
                "warnings": [],
                "issues": [],
                "total_duration_ms": 9000,
                "candidate_id": "cand_test",
                "applied_operations": [
                    {
                        "type": "remove_text_items",
                        "target_item_ids": ["itm_old"],
                        "summary": "移除章节标题",
                    }
                ],
                "acceptance": {
                    "valid": True,
                    "issues": [],
                    "warnings": [],
                    "beat_coverage": {"act_1_beat_1": {"covered": True}},
                    "duration_delta_ms": 0,
                    "duplicate_segments": [],
                },
            },
        }


class _OneShotLLM:
    def __init__(self, payload: dict) -> None:
        self.payload = payload
        self.calls = 0

    def complete(self, *, stage: str, prompt: str, context: dict) -> LLMResult:
        self.calls += 1
        text = json.dumps(self.payload, ensure_ascii=False)
        return LLMResult(text=text, tokens_in=10, tokens_out=10)


def _service(storage, editing_service, llm, agent) -> DirectorConversationService:
    return DirectorConversationService(
        storage=storage,
        editing_service=editing_service,
        llm=llm,
        editing_agent=agent,
        context_messages=5,
        editing_mode="brief",
    )


def _initial_brief(db, project_id: str):
    record = db.query(DirectorArtifact).filter_by(
        project_id=project_id, kind="storyline_brief"
    ).order_by(DirectorArtifact.created_at.asc()).first()
    assert record is not None
    return record


def test_regenerate_brief_cancels_pending_and_creates_new_card(
    sqlite_factory, storage, editing_service, project_media, sample_index, tmp_path
) -> None:
    project_id, _ = project_media
    inp = _make_input(project_id, sample_index)
    plan = make_plan(inp, tmp_path)
    agent = FakeBriefAgent()
    service = _service(storage, editing_service, FakeLLM(), agent)
    with sqlite_factory() as db:
        _make_job(db, project_id, inp, plan)
        session = service.create_session(db, project_id)
        old = _initial_brief(db, project_id)
        assert old.status == "awaiting_confirm"

        turn = service.regenerate_brief(db, project_id, session.id)
        assert len(turn.artifacts) == 1
        new = db.get(DirectorArtifact, turn.artifacts[0].id)
        assert new is not None and new.id != old.id
        assert new.kind == "storyline_brief"
        assert new.status == "awaiting_confirm"
        db.refresh(old)
        assert old.status == "cancelled"
        assert "重新生成" in turn.message.text
        payload = json.loads(new.payload_json)
        assert payload["scope"] == "build"
        assert payload["acts"]


def test_brief_meta_request_bypasses_shot_intent_parser(
    sqlite_factory, storage, editing_service, project_media, sample_index, tmp_path
) -> None:
    project_id, _ = project_media
    inp = _make_input(project_id, sample_index)
    plan = make_plan(inp, tmp_path)
    _write_binding(editing_service, project_id, plan)
    llm = FakeLLM()  # empty responses would normally trigger clarification
    service = _service(storage, editing_service, llm, FakeBriefAgent())
    with sqlite_factory() as db:
        _make_job(db, project_id, inp, plan)
        session = service.create_session(db, project_id)
        first = service.post_message(
            db,
            project_id,
            session.id,
            DirectorMessageCreate(text="重新生成 brief", mode="preview_only"),
        )
        assert first.artifacts and first.artifacts[0].kind == "storyline_brief"
        assert llm.calls == []
        assert "重新生成" in first.message.text

        # A bare "整个" resolves against the previous brief-oriented message.
        second = service.post_message(
            db,
            project_id,
            session.id,
            DirectorMessageCreate(text="整个", mode="preview_only"),
        )
        assert second.artifacts and second.artifacts[0].kind == "storyline_brief"
        assert llm.calls == []


def test_targeted_brief_edit_does_not_trigger_whole_brief_regenerate(
    sqlite_factory, storage, editing_service, project_media, sample_index, tmp_path
) -> None:
    project_id, _ = project_media
    inp = _make_input(project_id, sample_index)
    plan = make_plan(inp, tmp_path)
    _write_binding(editing_service, project_id, plan)
    llm = FakeLLM()
    service = _service(storage, editing_service, llm, FakeBriefAgent())
    with sqlite_factory() as db:
        _make_job(db, project_id, inp, plan)
        session = service.create_session(db, project_id)
        turn = service.post_message(
            db,
            project_id,
            session.id,
            DirectorMessageCreate(
                text="更新 brief 里的第二幕", mode="preview_only"
            ),
        )
        # It went through the shot-level parser (which clarifies here), not
        # the whole-brief fast path.
        assert llm.calls
        assert not turn.artifacts
        assert (
            db.query(DirectorArtifact)
            .filter_by(project_id=project_id, kind="storyline_brief")
            .count()
            == 0
        )


def test_brief_planner_hides_shot_sources_and_groups_roles(
    tmp_path, sample_index
) -> None:
    inp = DirectorInput(
        job_id=JOB_ID,
        project_id="project_" + "a" * 12,
        index=sample_index,
        intent={"raw_text": "剪一个短片"},
    )
    plan = make_plan(inp, tmp_path)
    brief = build_brief_from_plan(
        plan,
        session_id="dsn_test",
        project_id=inp.project_id,
        base_editing_revision=3,
    )
    assert isinstance(brief, StorylineBrief)
    assert brief.kind == "storyline_brief"
    assert brief.scope == "build"
    assert brief.base_editing_revision == 3
    assert brief.acts
    assert all(act.beats for act in brief.acts)
    dumped = brief.model_dump(mode="json")
    assert "shots" not in dumped
    assert "source_in_ms" not in json.dumps(dumped)
    assert "out_ms" not in json.dumps(dumped)
    assert validate_brief(brief) == []
    assert artifact_id(brief) == brief.brief_id
    parsed = parse_artifact(brief.model_dump(mode="json"))
    assert isinstance(parsed, StorylineBrief)


def test_create_session_emits_brief_instead_of_first_cut(
    sqlite_factory, storage, editing_service, project_media, sample_index, tmp_path
) -> None:
    project_id, _ = project_media
    inp = _make_input(project_id, sample_index)
    plan = make_plan(inp, tmp_path)
    agent = FakeBriefAgent()
    service = _service(storage, editing_service, FakeLLM(), agent)
    with sqlite_factory() as db:
        _make_job(db, project_id, inp, plan)
        session = service.create_session(db, project_id)
        messages = service.list_messages(db, project_id, session.id)
        assert messages
        record = _initial_brief(db, project_id)
        assert record.session_id == session.id
        assert record.kind == "storyline_brief"
        assert record.status == "awaiting_confirm"
        payload = json.loads(record.payload_json)
        assert payload["scope"] == "build"
        assert payload["acts"]
        assert "shots" not in payload
        assert record.id in messages[-1].artifact_ids
        # No legacy first-cut card in brief mode.
        assert (
            db.query(DirectorArtifact)
            .filter_by(project_id=project_id, kind="storyboard_revision")
            .count()
            == 0
        )


def test_confirm_brief_creates_proposal_and_message(
    sqlite_factory, storage, editing_service, project_media, sample_index, tmp_path
) -> None:
    project_id, _ = project_media
    inp = _make_input(project_id, sample_index)
    plan = make_plan(inp, tmp_path)
    agent = FakeBriefAgent()
    service = _service(storage, editing_service, FakeLLM(), agent)
    with sqlite_factory() as db:
        _make_job(db, project_id, inp, plan)
        session = service.create_session(db, project_id)
        brief_record = _initial_brief(db, project_id)
        applied = service.confirm_artifact(db, project_id, brief_record.id)
        assert applied.status == "applied"
        assert applied.report["proposal_artifact_id"]
        assert len(agent.propose_calls) == 1
        assert agent.propose_calls[0].brief_id == brief_record.id

        proposal_record = db.get(
            DirectorArtifact, applied.report["proposal_artifact_id"]
        )
        assert proposal_record is not None
        assert proposal_record.kind == "edit_proposal"
        assert proposal_record.status == "awaiting_confirm"
        proposal = EditProposal.model_validate(
            json.loads(proposal_record.payload_json)
        )
        assert proposal.brief_id == brief_record.id
        assert proposal.brief_snapshot is not None
        assert proposal.brief_snapshot.brief_id == brief_record.id
        assert (
            proposal.base_editing_revision
            == brief_record.base_editing_revision
        )

        # A new director message carries the proposal card.
        latest = service.list_messages(db, project_id, session.id)[-1]
        assert proposal_record.id in latest.artifact_ids
        assert "提案" in latest.text


def test_confirm_proposal_applies_and_reports(
    sqlite_factory, storage, editing_service, project_media, sample_index, tmp_path
) -> None:
    project_id, _ = project_media
    inp = _make_input(project_id, sample_index)
    plan = make_plan(inp, tmp_path)
    agent = FakeBriefAgent()
    service = _service(storage, editing_service, FakeLLM(), agent)
    with sqlite_factory() as db:
        _make_job(db, project_id, inp, plan)
        service.create_session(db, project_id)
        brief_record = _initial_brief(db, project_id)
        applied = service.confirm_artifact(db, project_id, brief_record.id)
        proposal_id = applied.report["proposal_artifact_id"]

        result = service.confirm_artifact(db, project_id, proposal_id)
        assert result.status == "applied"
        assert len(agent.apply_calls) == 1
        proposal, brief = agent.apply_calls[0]
        assert proposal.proposal_id == proposal_id
        assert brief is not None and brief.brief_id == brief_record.id
        assert result.report["candidate_id"] == "cand_test"
        assert result.report["acceptance"]["valid"] is True
        assert result.report["beat_coverage"]["act_1_beat_1"]["covered"] is True
        assert result.applied_at is not None


def test_brief_clarification_does_not_create_proposal(
    sqlite_factory, storage, editing_service, project_media, sample_index, tmp_path
) -> None:
    project_id, _ = project_media
    inp = _make_input(project_id, sample_index)
    plan = make_plan(inp, tmp_path)

    def clarify(_brief):
        return {
            "ok": True,
            "tool": "brief_agent",
            "result": {
                "status": "clarification",
                "outcome": "clarification",
                "message": "需要更多信息",
                "clarification_question": "你希望保留哪一段？",
            },
        }

    agent = FakeBriefAgent(propose=clarify)
    service = _service(storage, editing_service, FakeLLM(), agent)
    with sqlite_factory() as db:
        _make_job(db, project_id, inp, plan)
        session = service.create_session(db, project_id)
        brief_record = _initial_brief(db, project_id)
        result = service.confirm_artifact(db, project_id, brief_record.id)
        assert result.status == "needs_clarification"
        assert (
            db.query(DirectorArtifact)
            .filter_by(project_id=project_id, kind="edit_proposal")
            .count()
            == 0
        )
        latest = service.list_messages(db, project_id, session.id)[-1]
        assert "保留哪一段" in latest.text


def test_brief_baseline_conflict_is_reported(
    sqlite_factory, storage, editing_service, project_media, sample_index, tmp_path
) -> None:
    project_id, _ = project_media
    inp = _make_input(project_id, sample_index)
    plan = make_plan(inp, tmp_path)
    agent = FakeBriefAgent()
    service = _service(storage, editing_service, FakeLLM(), agent)
    with sqlite_factory() as db:
        _make_job(db, project_id, inp, plan)
        service.create_session(db, project_id)
        brief_record = _initial_brief(db, project_id)
        # Timeline moved after the brief was generated.
        document = make_document(project_id=project_id, items=[make_item()])
        from app.editing.schema import CURRENT_SCHEMA_VERSION

        document.schema_version = CURRENT_SCHEMA_VERSION
        document.meta.revision = 5
        editing_service.store.write(document, backup_current=False)

        result = service.confirm_artifact(db, project_id, brief_record.id)
        assert result.status == "conflict"
        assert not agent.propose_calls


def test_real_editor_service_end_to_end(
    sqlite_factory, storage, editing_service, project_media, analysis_run,
    sample_index, tmp_path
) -> None:
    """Director brief -> real agent loop -> proposal -> atomic apply."""

    project_id, media_id = project_media
    inp = _make_input(project_id, sample_index)
    plan = make_plan(inp, tmp_path)
    _write_binding(editing_service, project_id, plan)
    shot_key = plan.shots[0].shot_key
    beat_id = f"{plan.story.acts[0].act_id}_beat_1"
    editor_llm = _OneShotLLM(
        {
            "action": "proposal",
            "proposal": {
                "summary": "在时间线尾部补一个镜头",
                "operations": [
                    {
                        "op": "add_clip",
                        "media_id": media_id,
                        "source_in_ms": 10_000,
                        "source_out_ms": 11_000,
                        "timeline_start_ms": 6_000,
                        "target_beat_id": beat_id,
                    }
                ],
            },
        }
    )
    editing_agent = EditingAgentService(
        editing_service=editing_service,
        session_factory=sqlite_factory,
        llm=None,
        brief_llm=editor_llm,
    )
    director_llm = FakeLLM(
        {
            "revision_intent": detail_intent_payload(shot_key=shot_key),
            "change_classify": {"scope": "detail"},
            "detail_instruction": detail_instruction_payload(shot_key=shot_key),
        }
    )
    service = DirectorConversationService(
        storage=storage,
        editing_service=editing_service,
        llm=director_llm,
        editing_agent=editing_agent,
        context_messages=5,
        editing_mode="brief",
    )
    with sqlite_factory() as db:
        _make_job(db, project_id, inp, plan)
        session = service.create_session(db, project_id)
        turn = service.post_message(
            db,
            project_id,
            session.id,
            DirectorMessageCreate(
                text="在结尾补一个收尾镜头", mode="preview_only"
            ),
        )
        assert turn.artifacts and turn.artifacts[0].kind == "storyline_brief"
        brief_id = turn.artifacts[0].id

        applied_brief = service.confirm_artifact(db, project_id, brief_id)
        assert applied_brief.status == "applied", applied_brief.report
        proposal_id = applied_brief.report["proposal_artifact_id"]
        assert editor_llm.calls == 1

        applied = service.confirm_artifact(db, project_id, proposal_id)
        assert applied.status == "applied", applied.report
        assert applied.report["acceptance"]["valid"] is True
        assert applied.report["acceptance"]["beat_coverage"][beat_id][
            "covered"
        ] is True

        document = editing_service.ensure_document(
            db, db.get(Project, project_id)
        ).document
        video_items = [
            item
            for track in document.sequences[0].tracks
            if track.type == "video"
            for item in track.items
        ]
        assert len(video_items) == 2


def test_post_message_in_brief_mode_emits_revised_brief(
    sqlite_factory, storage, editing_service, project_media, sample_index, tmp_path
) -> None:
    project_id, _ = project_media
    inp = _make_input(project_id, sample_index)
    plan = make_plan(inp, tmp_path)
    _write_binding(editing_service, project_id, plan)
    shot_key = plan.shots[0].shot_key
    llm = FakeLLM(
        {
            "revision_intent": detail_intent_payload(shot_key=shot_key),
            "change_classify": {"scope": "detail"},
            "detail_instruction": detail_instruction_payload(shot_key=shot_key),
        }
    )
    agent = FakeBriefAgent()
    service = _service(storage, editing_service, llm, agent)
    with sqlite_factory() as db:
        _make_job(db, project_id, inp, plan)
        session = service.create_session(db, project_id)
        # Existing timeline: no initial brief is offered.
        assert (
            db.query(DirectorArtifact)
            .filter_by(project_id=project_id, kind="storyline_brief")
            .count()
            == 0
        )
        turn = service.post_message(
            db,
            project_id,
            session.id,
            DirectorMessageCreate(
                text="不要第x章这种标题", mode="preview_only"
            ),
        )
        assert len(turn.artifacts) == 1
        record = db.get(DirectorArtifact, turn.artifacts[0].id)
        assert record.kind == "storyline_brief"
        payload = json.loads(record.payload_json)
        assert payload["scope"] == "revise"
        assert payload["notes"] == "不要第x章这种标题"
        assert payload["total_duration_ms"] is None
        # Legacy shot-level artifacts are not persisted in brief mode.
        assert (
            db.query(DirectorArtifact)
            .filter_by(project_id=project_id, kind="detail_edit")
            .count()
            == 0
        )
        assert (
            db.query(DirectorArtifact)
            .filter_by(project_id=project_id, kind="storyboard_revision")
            .count()
            == 0
        )