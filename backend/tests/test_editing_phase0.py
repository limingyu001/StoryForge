"""Phase 0 contract fixes: plan revisions, idempotency, ownership, policy."""

from __future__ import annotations

import json

import pytest

from app.agents.director.artifact_store import DirectorArtifactStore
from app.agents.director.contracts import DirectorInput, DirectorPlan
from app.agents.director.revision_contracts import (
    ApplyPolicy,
    DesiredOutcome,
    DetailEditInstruction,
    EditTarget,
    PlanBase,
    RevisionIntent,
)
from app.agents.editor.contracts import ApplyReport
from app.agents.editor.ownership import (
    DIRECTOR_FIRST_CUT,
    EMPTY,
    MIXED,
    USER_BUILT,
    classify_timeline_ownership,
)
from app.agents.editor.service import EditingAgentService
from app.agents.editor.snapshot import (
    ExpectedChange,
    capture_snapshot,
    diff_snapshots,
    verify_snapshots,
)
from app.agents.editor.stub import StubEditingAgent
from app.agents.editor.tools.executor import ToolExecutor


def _instruction(project_id: str, editing_revision: int) -> DetailEditInstruction:
    return DetailEditInstruction(
        instruction_id="ins_phase0",
        session_id="dsn_phase0",
        project_id=project_id,
        base=PlanBase(
            plan_job_id="job_test",
            plan_revision=1,
            editing_revision=editing_revision,
        ),
        intent=RevisionIntent(
            raw_text="改字幕",
            summary="改字幕",
            category="subtitle",
            scope="detail",
            requested_operations=["update_subtitle"],
        ),
        targets=[EditTarget(type="shot", shot_key="shk_a1")],
        desired_outcome=DesiredOutcome(description="改字幕", content="新字幕"),
        human_summary="改字幕",
    )


class _AppliedAgent(StubEditingAgent):
    def apply(self, artifact, *, editing_revision: int) -> ApplyReport:
        return ApplyReport(
            artifact_id=(
                artifact.revision_id
                if artifact.kind == "storyboard_revision"
                else artifact.instruction_id
            ),
            status="applied",
            base_revision=editing_revision,
            new_revision=editing_revision + 1,
            interpreted_as="测试执行成功",
            shot_list_changed=artifact.kind == "storyboard_revision",
        )
from app.core.exceptions import (
    DirectorArtifactConflictError,
    EditingTimelineNotEmptyError,
    StorageError,
)
from app.models.director_job import DirectorJob
from app.models.director_session import DirectorArtifact, DirectorSession
from app.models.project import Project
from app.schemas.director_conversation import DirectorMessageCreate
from app.services.director_conversation_service import (
    DirectorConversationService,
)
from app.services.director_context_service import DirectorContextService
from editing_agent_helpers import make_director_plan
from editing_helpers import make_document, make_item
from revision_helpers import FakeLLM, framework_intent_payload, make_plan

PROJECT_ID_PLACEHOLDER = "project_placeholder"


def _executor(db, project, service):
    return ToolExecutor(
        db=db,
        project=project,
        editing_service=service,
        session_id="dsn_phase0",
    )


def _brief(executor):
    result = executor.execute("get_project_brief", {})
    assert result["ok"] is True, result
    return result["result"]


def _first_cut(executor, plan, revision, *, idempotency_key=None, **options):
    return executor.execute(
        "assemble_first_cut",
        {
            "plan": plan.model_dump(mode="json"),
            "expected_revision": revision,
            "idempotency_key": idempotency_key
            or f"phase0-first-cut-{revision}",
            "options": options,
        },
    )


# --- Plan revisions -------------------------------------------------------


def test_plan_revision_store_refuses_overwrite(tmp_path) -> None:
    store = DirectorArtifactStore(tmp_path)
    plan = DirectorPlan.model_validate(
        {
            "job_id": "job_phase0",
            "project_id": "project_phase0",
            "plan_revision": 1,
            "brief": {},
            "story": {"structure": "three_act", "logline": "", "acts": []},
            "shots": [],
        }
    )
    store.write_plan_revision(plan)
    assert store.next_plan_revision("job_phase0") == 2
    with pytest.raises(StorageError):
        store.write_plan_revision(plan)


def _make_job(db, *, project_id, inp, plan, job_id="job_phase0rev"):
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


def _service(editing_service, storage, llm):
    return DirectorConversationService(
        storage=storage,
        editing_service=editing_service,
        llm=llm,
        editing_agent=_AppliedAgent(),
        context_messages=5,
    )


def test_cancelled_revision_does_not_share_plan_revision(
    sqlite_factory, storage, editing_service, project_media, sample_index, tmp_path
) -> None:
    project_id, _ = project_media
    inp = DirectorInput(
        job_id="job_phase0rev",
        project_id=project_id,
        index=sample_index,
        intent={"raw_text": "剪成 10 分钟"},
    )
    plan = make_plan(inp, tmp_path)
    act = next(item for item in plan.story.acts if item.act_id == "act_2")
    shots = [
        shot.model_dump(mode="json")
        for shot in plan.shots
        if shot.act_id == "act_2"
    ]
    llm = FakeLLM(
        {
            "revision_intent": framework_intent_payload(act_id="act_2"),
            "change_classify": {"scope": "framework"},
            "story_revision": {
                "act": act.model_dump(mode="json"),
                "shots": shots,
            },
        }
    )
    service = _service(editing_service, storage, llm)

    with sqlite_factory() as db:
        _make_job(db, project_id=project_id, inp=inp, plan=plan)
        session = service.create_session(db, project_id)
        first = service.post_message(
            db,
            project_id,
            session.id,
            DirectorMessageCreate(text="把这一幕换掉", mode="preview_only"),
        )
        first_artifact = first.artifacts[0]
        first_payload = first_artifact.payload
        store = DirectorContextService(
            storage=storage,
            editing_service=editing_service,
            editing_agent=StubEditingAgent(),
        ).plan_store(project_id)
        assert first_payload["plan_revision"] == 2
        assert first_artifact.plan_revision == 2
        assert store.list_plan_revisions("job_phase0rev") == [1, 2]

        service.cancel_artifact(db, project_id, first_artifact.id)

        second = service.post_message(
            db,
            project_id,
            session.id,
            DirectorMessageCreate(text="把这一幕换掉", mode="preview_only"),
        )
        second_artifact = second.artifacts[0]
        # The cancelled preview's plan.v2.json is untouched: the new artifact
        # allocates v3 instead of overwriting v2.
        assert second_artifact.payload["plan_revision"] == 3
        assert second_artifact.plan_revision == 3
        assert store.list_plan_revisions("job_phase0rev") == [1, 2, 3]

        applied = service.confirm_artifact(db, project_id, second_artifact.id)
        assert applied.status == "applied"
        record_session = db.get(DirectorSession, session.id)
        db.refresh(record_session)
        assert record_session.active_plan_revision == 3
        job = db.get(DirectorJob, "job_phase0rev")
        assert json.loads(job.plan_json)["plan_revision"] == 3


def test_first_cut_reads_artifact_recorded_plan_revision(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    from app.agents.director.checkpoints import editing_root

    project_id, media_id = project_media
    plan = make_director_plan(project_id, media_id)
    store = DirectorArtifactStore(editing_root(storage.root, project_id))
    store.write_plan_revision(plan)
    trimmed = plan.model_copy(
        update={"plan_revision": 2, "shots": plan.shots[:1]}
    )
    store.write_plan_revision(trimmed)

    with sqlite_factory() as db:
        job = DirectorJob(
            id=plan.job_id,
            project_id=project_id,
            status="completed",
            input_hash="hash-plan-revision",
            input_json="{}",
            brief_json=plan.brief.model_dump_json(),
            plan_json=plan.model_dump_json(),
        )
        db.add(job)
        db.commit()
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        revision = _brief(executor)["sequence"]["revision"]

        applied = executor.execute(
            "assemble_first_cut",
            {
                "plan_job_id": plan.job_id,
                "plan_revision": 2,
                "expected_revision": revision,
                "idempotency_key": "phase0-plan-revision-2",
            },
        )
        assert applied["ok"] is True, applied
        assert len(applied["result"]["shot_map"]) == 1

        missing = executor.execute(
            "assemble_first_cut",
            {
                "plan_job_id": plan.job_id,
                "plan_revision": 99,
                "expected_revision": _brief(executor)["sequence"]["revision"],
                "idempotency_key": "phase0-plan-revision-99",
            },
        )
        assert missing["ok"] is False, missing
        assert missing["error"]["code"] == "VALIDATION_FAILED"
        assert any(
            "不可用" in issue for issue in missing["error"]["issues"]
        )


# --- Timelime ownership ---------------------------------------------------


def test_ownership_classifies_empty_and_user_built(
    sqlite_factory, storage, editing_service, project_media, analysis_run
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document = editing_service.ensure_document(db, project).document
        assert classify_timeline_ownership(document).state == EMPTY

    document = make_document(project_id=project_id, items=[make_item()])
    assert classify_timeline_ownership(document).state == USER_BUILT

    document.extensions["director"] = {
        "plan_job_id": "job_x",
        "plan_revision": 1,
        "first_cut_at": "2026-12-08T10:00:00Z",
        "shot_map": {"shk_a1": {"clip_item_ids": [make_item().id]}},
    }
    assert classify_timeline_ownership(document).state == DIRECTOR_FIRST_CUT

    extra = make_item(
        item_id="itm_" + "b" * 12, start_ms=7000, in_ms=0, out_ms=1000
    )
    extra.provenance.created_by = "agent"
    extra.provenance.updated_by = "agent"
    document.sequences[0].tracks[0].items.append(extra)
    assert classify_timeline_ownership(document).state == MIXED


def test_first_cut_replace_requires_allow_on_non_empty_timeline(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    plan = make_director_plan(project_id, media_id)
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        revision = _brief(executor)["sequence"]["revision"]

        first = _first_cut(executor, plan, revision)
        assert first["ok"] is True, first
        assert first["result"]["timeline_ownership"] == EMPTY
        revision = _brief(executor)["sequence"]["revision"]

        blocked = _first_cut(executor, plan, revision)
        assert blocked["ok"] is False, blocked
        assert blocked["error"]["code"] == "TIMELINE_NOT_EMPTY"
        assert blocked["error"]["details"]["state"] == DIRECTOR_FIRST_CUT

        revision = _brief(executor)["sequence"]["revision"]
        allowed = executor.execute(
            "assemble_first_cut",
            {
                "plan": plan.model_dump(mode="json"),
                "expected_revision": revision,
                "options": {"allow_replace": True},
                "idempotency_key": "phase0-replace-allowed",
            },
        )
        assert allowed["ok"] is True, allowed


def test_first_cut_replace_blocked_on_user_built_timeline(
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
        executor = _executor(db, project, editing_service)
        revision = _brief(executor)["sequence"]["revision"]
        assert revision != 0

        blocked = _first_cut(executor, plan, revision)
        assert blocked["ok"] is False, blocked
        assert blocked["error"]["code"] == "TIMELINE_NOT_EMPTY"
        assert blocked["error"]["details"]["state"] == USER_BUILT


# --- Snapshot verification ------------------------------------------------


def test_snapshot_diff_detects_target_field_and_shot_source_changes(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    plan = make_director_plan(project_id, media_id)
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        revision = _brief(executor)["sequence"]["revision"]
        assert _first_cut(executor, plan, revision)["ok"] is True

        document = editing_service.ensure_document(db, project).document
        before = capture_snapshot(document)
        text_item = next(
            item
            for track in document.sequences[0].tracks
            if track.type == "subtitle"
            for item in track.items
        )
        revision = _brief(executor)["sequence"]["revision"]
        applied = executor.execute(
            "edit_items",
            {
                "operations": [
                    {
                        "op": "update_item",
                        "item_id": text_item.id,
                        "payload": {"content": "改过的字幕"},
                    }
                ],
                "expected_revision": revision,
            },
        )
        assert applied["ok"] is True, applied

        document = editing_service.ensure_document(db, project).document
        after = capture_snapshot(document)
        diff = diff_snapshots(before, after)
        assert diff.changed_item_ids == [text_item.id]
        assert diff.shot_list_changed is False

        verified = verify_snapshots(
            before,
            after,
            expected_changes=[
                ExpectedChange(item_id=text_item.id, field="content")
            ],
        )
        assert verified.valid is True, verified.issues

        wrong = verify_snapshots(
            before,
            after,
            expected_changes=[
                ExpectedChange(
                    item_id=text_item.id, field="content", equals="没改"
                )
            ],
        )
        assert wrong.valid is False
        assert any("期望" in issue for issue in wrong.issues)

        shot_key = next(iter(before.shot_keys))
        shot_changed = verify_snapshots(
            before,
            after,
            unchanged_shot_keys=[shot_key],
            expected_changes=[
                ExpectedChange(
                    item_id=text_item.id, field="content", changed=False
                )
            ],
        )
        assert shot_changed.valid is True, shot_changed.issues


def test_validate_edit_accepts_baseline_diff(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    plan = make_director_plan(project_id, media_id)
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        revision = _brief(executor)["sequence"]["revision"]
        assert _first_cut(executor, plan, revision)["ok"] is True

        document = editing_service.ensure_document(db, project).document
        baseline = capture_snapshot(document).model_dump(mode="json")
        text_item = next(
            item
            for track in document.sequences[0].tracks
            if track.type == "subtitle"
            for item in track.items
        )
        revision = _brief(executor)["sequence"]["revision"]
        assert executor.execute(
            "edit_items",
            {
                "operations": [
                    {
                        "op": "update_item",
                        "item_id": text_item.id,
                        "payload": {"content": "基线验收"},
                    }
                ],
                "expected_revision": revision,
            },
        )["ok"] is True

        validated = executor.execute(
            "validate_edit",
            {
                "baseline": baseline,
                "expected_changes": [
                    {
                        "item_id": text_item.id,
                        "field": "content",
                        "equals": "基线验收",
                    }
                ],
            },
        )
        assert validated["ok"] is True, validated
        assert validated["result"]["valid"] is True, validated["result"]
        assert {
            change["item_id"]
            for change in validated["result"]["diff"]["changes"]
        } == {text_item.id}

        stale = executor.execute(
            "validate_edit",
            {
                "baseline": baseline,
                "expected_changes": [
                    {
                        "item_id": text_item.id,
                        "field": "content",
                        "equals": "另一段文字",
                    }
                ],
            },
        )
        assert stale["ok"] is True
        assert stale["result"]["valid"] is False


# --- ApplyPolicy ----------------------------------------------------------


class _CountingAgent(StubEditingAgent):
    def __init__(self) -> None:
        self.apply_calls = 0

    def apply(self, artifact, *, editing_revision: int) -> ApplyReport:
        self.apply_calls += 1
        return ApplyReport(
            artifact_id=(
                artifact.revision_id
                if artifact.kind == "storyboard_revision"
                else artifact.instruction_id
            ),
            status="applied",
            base_revision=editing_revision,
            new_revision=editing_revision + 1,
            interpreted_as="gate test",
        )


def _detail_conversation(
    sqlite_factory, storage, editing_service, project_media, sample_index, tmp_path
):
    project_id, _ = project_media
    inp = DirectorInput(
        job_id="job_phase0detail",
        project_id=project_id,
        index=sample_index,
        intent={"raw_text": "剪成 10 分钟"},
    )
    plan = make_plan(inp, tmp_path)
    document = make_document(project_id=project_id, items=[make_item()])
    document.extensions["director"] = {
        "session_id": "dsn_test",
        "plan_job_id": plan.job_id,
        "plan_revision": plan.plan_revision,
        "first_cut_at": "2026-12-08T10:00:00Z",
        "shot_map": {
            plan.shots[0].shot_key: {
                "clip_item_ids": [make_item().id],
                "status": "landed",
            }
        },
    }
    editing_service.store.write(document, backup_current=False)
    shot_key = plan.shots[0].shot_key
    llm = FakeLLM(
        {
            "revision_intent": {
                "raw_text": "把开头字幕改口语一点",
                "summary": "改字幕",
                "category": "subtitle",
                "scope": "detail",
                "targets": [{"type": "shot", "shot_key": shot_key}],
                "requested_operations": ["update_subtitle"],
                "needs_clarification": False,
                "confidence": 0.9,
            },
            "change_classify": {"scope": "detail"},
            "detail_instruction": {
                "kind": "detail_edit",
                "instruction_id": "ins_phase0_gate",
                "targets": [{"type": "shot", "shot_key": shot_key}],
                "desired_outcome": {
                    "description": "字幕更口语",
                    "must_keep": ["原意"],
                    "must_avoid": [],
                },
                "constraints": {"protect_user_edits": True},
                "apply": {
                    "mode": "atomic",
                    "on_conflict": "abort_and_report",
                    "dry_run": False,
                    "confirm_required": False,
                },
                "human_summary": "只改字幕",
            },
        }
    )
    agent = _CountingAgent()
    service = DirectorConversationService(
        storage=storage,
        editing_service=editing_service,
        llm=llm,
        editing_agent=agent,
        context_messages=5,
    )
    return project_id, inp, plan, service, agent


def test_confirm_required_blocks_auto_apply(
    sqlite_factory, storage, editing_service, project_media, sample_index, tmp_path
) -> None:
    project_id, inp, plan, service, agent = _detail_conversation(
        sqlite_factory, storage, editing_service, project_media, sample_index, tmp_path
    )
    with sqlite_factory() as db:
        _make_job(db, project_id=project_id, inp=inp, plan=plan, job_id=inp.job_id)
        session = service.create_session(db, project_id)
        turn = service.post_message(
            db,
            project_id,
            session.id,
            DirectorMessageCreate(text="把开头字幕改口语一点", mode="preview_only"),
        )
        record = db.get(DirectorArtifact, turn.artifacts[0].id)
        payload = json.loads(record.payload_json)
        payload["apply"]["confirm_required"] = True
        record.payload_json = json.dumps(payload)
        db.flush()
        session_record = db.get(DirectorSession, session.id)
        context = service.context_service.build_context(db, session_record, None)

        service._apply_artifact(
            db, session_record, record, context, confirmed=False
        )
        assert record.status == "awaiting_confirm"
        assert agent.apply_calls == 0

        service._apply_artifact(
            db, session_record, record, context, confirmed=True
        )
        assert agent.apply_calls == 1


def test_on_conflict_ask_waits_for_confirmation(
    sqlite_factory, storage, editing_service, project_media, sample_index, tmp_path
) -> None:
    project_id, inp, plan, service, agent = _detail_conversation(
        sqlite_factory, storage, editing_service, project_media, sample_index, tmp_path
    )
    with sqlite_factory() as db:
        _make_job(db, project_id=project_id, inp=inp, plan=plan, job_id=inp.job_id)
        session = service.create_session(db, project_id)
        turn = service.post_message(
            db,
            project_id,
            session.id,
            DirectorMessageCreate(text="把开头字幕改口语一点", mode="preview_only"),
        )
        record = db.get(DirectorArtifact, turn.artifacts[0].id)
        payload = json.loads(record.payload_json)
        payload["apply"]["on_conflict"] = "ask"
        record.payload_json = json.dumps(payload)
        db.flush()
        session_record = db.get(DirectorSession, session.id)
        context = service.context_service.build_context(db, session_record, None)
        context.editing_revision = payload["base"]["editing_revision"] + 5

        service._apply_artifact(
            db, session_record, record, context, confirmed=False
        )
        assert record.status == "awaiting_confirm"
        assert agent.apply_calls == 0

        payload["apply"]["on_conflict"] = "abort_and_report"
        payload["apply"]["confirm_required"] = False
        record.payload_json = json.dumps(payload)
        db.flush()
        with pytest.raises(DirectorArtifactConflictError):
            service._apply_artifact(
                db, session_record, record, context, confirmed=False
            )


def test_best_effort_policy_is_unsupported_without_writing(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    plan = make_director_plan(project_id, media_id)
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        revision = _brief(executor)["sequence"]["revision"]
        assert _first_cut(executor, plan, revision)["ok"] is True

    document_before = None
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document_before = editing_service.ensure_document(db, project).document
    meta_before = document_before.meta.revision

    artifact = _instruction(project_id, meta_before)
    artifact.apply = ApplyPolicy(mode="best_effort")
    service = EditingAgentService(
        editing_service=editing_service, session_factory=sqlite_factory
    )
    report = service.apply(artifact, editing_revision=meta_before)
    assert report.status == "unsupported"

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document_after = editing_service.ensure_document(db, project).document
    assert document_after.meta.revision == meta_before