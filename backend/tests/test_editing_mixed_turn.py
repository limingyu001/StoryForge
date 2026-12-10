"""Phase D: mixed turn executes framework first, then rebased detail."""

from __future__ import annotations

import json

from app.agents.director.contracts import DirectorInput, DirectorPlan
from app.agents.director.revision_contracts import artifact_id
from app.agents.editor.contracts import ApplyReport, DryRunResult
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
    make_plan,
    framework_intent_payload,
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
            input_hash="hash-mixed",
            input_json=inp.model_dump_json(),
            brief_json=plan.brief.model_dump_json(),
            plan_json=plan.model_dump_json(),
        )
    )
    db.commit()


def _write_binding(editing_service, project_id: str, plan: DirectorPlan) -> None:
    document = make_document(
        project_id=project_id, items=[make_item()]
    )
    # ``make_document`` writes schema 1.0; keep the fixture at the current
    # schema so ``ensure_document`` does not migrate (and bump revisions)
    # between the director context read and the editing-agent apply.
    from app.editing.schema import CURRENT_SCHEMA_VERSION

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


class _BumpingAgent(StubEditingAgent):
    """Simulate the first cut changing meta.revision."""

    def __init__(self, editing_service, session_factory) -> None:
        self.editing_service = editing_service
        self.session_factory = session_factory
        self.calls: list[tuple[str, int]] = []

    def apply(self, artifact, *, editing_revision: int) -> ApplyReport:
        self.calls.append((artifact.kind, editing_revision))
        new_revision = editing_revision + 1
        if artifact.kind == "storyboard_revision":
            with self.session_factory() as db:
                project = db.get(Project, artifact.project_id)
                document = self.editing_service.ensure_document(
                    db, project
                ).document
                document.meta.revision += 1
                self.editing_service.store.write(
                    document, backup_current=False
                )
                # Report the revision that actually landed (asset sync may
                # have moved it before our bump).
                new_revision = document.meta.revision
        return ApplyReport(
            artifact_id=artifact_id(artifact),
            status="applied",
            base_revision=editing_revision,
            new_revision=new_revision,
            interpreted_as="测试执行成功",
            shot_list_changed=artifact.kind == "storyboard_revision",
        )

    def dry_run(self, artifact, *, editing_revision: int) -> DryRunResult:
        return DryRunResult(
            artifact_id=artifact_id(artifact), shot_list_changed=True
        )


class _FailsStoryboardAgent(_BumpingAgent):
    def apply(self, artifact, *, editing_revision: int) -> ApplyReport:
        if artifact.kind == "storyboard_revision":
            self.calls.append((artifact.kind, editing_revision))
            return ApplyReport(
                artifact_id=artifact_id(artifact),
                status="unsupported",
                base_revision=editing_revision,
                new_revision=editing_revision,
                interpreted_as="故事板重剪未接入",
            )
        return super().apply(artifact, editing_revision=editing_revision)


def _mixed_llm(plan: DirectorPlan) -> FakeLLM:
    act = next(item for item in plan.story.acts if item.act_id == "act_2")
    shots = [
        shot.model_dump(mode="json")
        for shot in plan.shots
        if shot.act_id == "act_2"
    ]
    detail_shot_key = next(
        shot.shot_key for shot in plan.shots if shot.act_id == "act_1"
    )
    payload = framework_intent_payload(act_id="act_2")
    payload["scope"] = "mixed"
    payload["category"] = "subtitle"
    payload["requested_operations"] = ["replace_shots", "update_subtitle"]
    payload["targets"] = [
        {"type": "act", "scope": "framework", "act_id": "act_2"},
        {"type": "shot", "scope": "detail", "shot_key": detail_shot_key},
    ]
    return FakeLLM(
        {
            "revision_intent": payload,
            "change_classify": {"scope": "mixed"},
            "story_revision": {
                "act": act.model_dump(mode="json"),
                "shots": shots,
            },
            "detail_instruction": detail_instruction_payload(
                shot_key=detail_shot_key
            ),
        }
    )


def _run_mixed(
    sqlite_factory,
    storage,
    editing_service,
    project_media,
    sample_index,
    tmp_path,
    agent,
    *,
    mode="apply_directly",
):
    project_id, _ = project_media
    inp = _make_input(project_id, sample_index)
    plan = make_plan(inp, tmp_path)
    _write_binding(editing_service, project_id, plan)
    service = DirectorConversationService(
        storage=storage,
        editing_service=editing_service,
        llm=_mixed_llm(plan),
        editing_agent=agent,
        context_messages=5,
    )
    with sqlite_factory() as db:
        _make_job(db, project_id, inp, plan)
        session = service.create_session(db, project_id)
        turn = service.post_message(
            db,
            project_id,
            session.id,
            DirectorMessageCreate(
                text="换掉第二幕，同时改开头字幕", mode=mode
            ),
        )
        detail_record = db.get(DirectorArtifact, turn.artifacts[1].id)
        payload = json.loads(detail_record.payload_json)
        return turn, payload


def test_mixed_turn_applies_framework_then_rebased_detail(
    sqlite_factory, storage, editing_service, project_media, sample_index, tmp_path
) -> None:
    agent = _BumpingAgent(editing_service, sqlite_factory)
    turn, detail_payload = _run_mixed(
        sqlite_factory,
        storage,
        editing_service,
        project_media,
        sample_index,
        tmp_path,
        agent,
    )

    assert [artifact.kind for artifact in turn.artifacts] == [
        "storyboard_revision",
        "detail_edit",
    ]
    assert [artifact.status for artifact in turn.artifacts] == [
        "applied",
        "applied",
    ]
    assert [call[0] for call in agent.calls] == [
        "storyboard_revision",
        "detail_edit",
    ]
    # The framework apply changed the document; the loop rebuilt context and
    # rebased the detail artifact before applying it (otherwise the base
    # check would have rejected it).
    assert agent.calls[1][1] != agent.calls[0][1]
    assert detail_payload["base"]["editing_revision"] == agent.calls[1][1]
    assert turn.artifacts[1].base_editing_revision == agent.calls[1][1]
    # The detail half points at the stored framework record so a later manual
    # confirm can rebase safely.
    assert detail_payload["follows_artifact_id"] == turn.artifacts[0].id


def test_late_confirm_rebases_detail_after_framework(
    sqlite_factory, storage, editing_service, project_media, sample_index, tmp_path
) -> None:
    """Confirming the two mixed cards separately must still rebase the detail."""

    project_id, _ = project_media
    inp = _make_input(project_id, sample_index)
    plan = make_plan(inp, tmp_path)
    _write_binding(editing_service, project_id, plan)
    agent = _BumpingAgent(editing_service, sqlite_factory)
    service = DirectorConversationService(
        storage=storage,
        editing_service=editing_service,
        llm=_mixed_llm(plan),
        editing_agent=agent,
        context_messages=5,
    )
    with sqlite_factory() as db:
        _make_job(db, project_id, inp, plan)
        session = service.create_session(db, project_id)
        turn = service.post_message(
            db,
            project_id,
            session.id,
            DirectorMessageCreate(
                text="换掉第二幕，同时改开头字幕", mode="preview_only"
            ),
        )
        framework_id = turn.artifacts[0].id
        detail_id = turn.artifacts[1].id
        assert turn.artifacts[0].status != "applied"
        assert turn.artifacts[1].status != "applied"

        # Confirming the detail before its framework card is a no-op: it must
        # not run against the old shot list.
        pending = service.confirm_artifact(db, project_id, detail_id)
        assert pending.status not in {"applied", "conflict"}
        assert [call[0] for call in agent.calls] == []

        framework = service.confirm_artifact(db, project_id, framework_id)
        assert framework.status == "applied"

        detail = service.confirm_artifact(db, project_id, detail_id)
        assert detail.status == "applied", detail.report
        assert [call[0] for call in agent.calls] == [
            "storyboard_revision",
            "detail_edit",
        ]
        # The detail was rebased onto the framework's new revision (asset sync
# may move the revision more than once, so only require forward motion).
        assert agent.calls[1][1] > agent.calls[0][1]
        framework_record = db.get(DirectorArtifact, framework_id)
        framework_report = json.loads(framework_record.report_json)
        assert agent.calls[1][1] == framework_report["new_revision"]
        record = db.get(DirectorArtifact, detail_id)
        payload = json.loads(record.payload_json)
        assert payload["base"]["editing_revision"] == agent.calls[1][1]
        assert record.base_editing_revision == agent.calls[1][1]


def test_failed_framework_artifact_prevents_the_detail(
    sqlite_factory, storage, editing_service, project_media, sample_index, tmp_path
) -> None:
    agent = _FailsStoryboardAgent(editing_service, sqlite_factory)
    turn, _payload = _run_mixed(
        sqlite_factory,
        storage,
        editing_service,
        project_media,
        sample_index,
        tmp_path,
        agent,
    )

    assert [artifact.status for artifact in turn.artifacts] == [
        "unsupported",
        "failed",
    ]
    # The detail apply was never invoked.
    assert [call[0] for call in agent.calls] == ["storyboard_revision"]