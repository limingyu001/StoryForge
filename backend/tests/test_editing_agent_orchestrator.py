"""Phase C: deterministic fast path, LLM path, verify, rollback, service wiring."""

from __future__ import annotations

import json

import app.agents.editor.orchestration.orchestrator as orchestrator_module
from app.agents.director.revision_contracts import (
    DesiredOutcome,
    DetailEditInstruction,
    EditTarget,
    PlanBase,
    RevisionIntent,
)
from app.agents.editor.orchestration import (
    CallableEditPlanLLM,
    EditingAgentOrchestrator,
    StubEditPlanLLM,
)
from app.agents.editor.service import EditingAgentService
from app.agents.editor.snapshot import TimelineDiff, VerificationResult
from app.agents.editor.tools.executor import ToolExecutor
from app.models.project import Project
from editing_agent_helpers import make_director_plan


def _executor(db, project, service):
    return ToolExecutor(
        db=db,
        project=project,
        editing_service=service,
        session_id="dsn_orchestrator",
    )


def _brief(executor):
    result = executor.execute("get_project_brief", {})
    assert result["ok"] is True, result
    return result["result"]


def _first_cut(executor, editing_service, project_media):
    project_id, media_id = project_media
    revision = _brief(executor)["sequence"]["revision"]
    result = executor.execute(
        "assemble_first_cut",
        {
            "plan": make_director_plan(project_id, media_id).model_dump(
                mode="json"
            ),
            "expected_revision": revision,
            "idempotency_key": "orchestrator-first-cut",
        },
    )
    assert result["ok"] is True, result
    return result


def _instruction(
    project_id: str,
    *,
    category: str = "subtitle",
    content: str = "新字幕",
    description: str = "把字幕改短",
    shot_key: str = "shk_a1",
    editing_revision: int = 0,
) -> DetailEditInstruction:
    targets = [EditTarget(type="shot", shot_key=shot_key)]
    return DetailEditInstruction(
        instruction_id="ins_orch",
        session_id="dsn_orchestrator",
        project_id=project_id,
        base=PlanBase(
            plan_job_id="job_test",
            plan_revision=1,
            editing_revision=editing_revision,
        ),
        intent=RevisionIntent(
            raw_text=description,
            summary=description,
            category=category,
            scope="detail",
            targets=targets,
        ),
        targets=targets,
        desired_outcome=DesiredOutcome(
            description=description, content=content
        ),
        human_summary=description,
    )


def _plan_llm(operations: list[dict], *, summary: str = "解释后的计划"):
    payload = {
        "instruction_id": "ins_from_model",
        "outcome": "interpreted",
        "summary": summary,
        "confidence": 0.9,
        "operations": operations,
    }
    return CallableEditPlanLLM(
        lambda stage, prompt, context: json.dumps(payload, ensure_ascii=False)
    )


def _subtitle_plan(content: str = "LLM 字幕") -> list[dict]:
    return [
        {
            "op": "set_subtitle_text",
            "target": {"type": "shot", "shot_key": "shk_a1"},
            "content": content,
            "reason": "更紧凑",
        }
    ]


def _content_at(document, shot_key: str = "shk_a1") -> str:
    binding = document.extensions["director"]["shot_map"][shot_key]
    text_ids = set(binding.get("text_item_ids", []))
    for track in document.sequences[0].tracks:
        for item in track.items:
            if item.id in text_ids and item.kind == "text":
                return item.text.content
    raise AssertionError(f"{shot_key} 没有字幕")


# --- Deterministic fast path ----------------------------------------------


def test_deterministic_fast_path_applies_and_reports(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        _first_cut(executor, editing_service, project_media)
        before = editing_service.ensure_document(db, project).document
        revision = before.meta.revision

        outcome = EditingAgentOrchestrator().run_detail(
            _instruction(project_id),
            executor,
            dry_run=False,
            idempotency_key="orchestrator-fast",
        )
        payload = outcome.payload
        assert payload["status"] == "applied", payload
        assert payload["path"] == "deterministic"
        assert "deterministic_fast_path" in payload["state_history"]
        assert payload["applied_operations"][0]["type"] == "subtitle"
        assert payload["shot_list_changed"] is False

        after = editing_service.ensure_document(db, project).document
        assert after.meta.revision == revision + 1
        assert _content_at(after) == "新字幕"


def test_dry_run_does_not_write(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        _first_cut(executor, editing_service, project_media)
        before = editing_service.ensure_document(db, project).document

        outcome = EditingAgentOrchestrator().run_detail(
            _instruction(project_id),
            executor,
            dry_run=True,
            idempotency_key=None,
        )
        payload = outcome.payload
        assert payload["status"] == "dry_run", payload
        assert payload["path"] == "deterministic"
        assert payload["estimated_changes"]

        after = editing_service.ensure_document(db, project).document
        assert after.meta.revision == before.meta.revision
        assert _content_at(after) == "第一句字幕"


# --- LLM path --------------------------------------------------------------


def test_llm_path_compiles_applies_and_verifies(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        _first_cut(executor, editing_service, project_media)

        orchestrator = EditingAgentOrchestrator(llm=_plan_llm(_subtitle_plan()))
        outcome = orchestrator.run_detail(
            # "pacing" is outside the deterministic subset.
            _instruction(project_id, category="pacing"),
            executor,
            dry_run=False,
            idempotency_key="orchestrator-llm",
        )
        payload = outcome.payload
        assert payload["status"] == "applied", payload
        assert payload["path"] == "llm"
        assert payload["interpreted_as"] == "解释后的计划"
        for state in (
            "detail_interpreting",
            "detail_compiled",
            "detail_validating",
            "detail_dry_run",
            "applying",
            "verifying",
            "reporting",
        ):
            assert state in payload["state_history"]
        assert payload["applied_operations"][0]["type"] == "set_subtitle_text"

        document = editing_service.ensure_document(db, project).document
        assert _content_at(document) == "LLM 字幕"


def test_llm_dry_run_does_not_write(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        _first_cut(executor, editing_service, project_media)
        before = editing_service.ensure_document(db, project).document

        orchestrator = EditingAgentOrchestrator(llm=_plan_llm(_subtitle_plan()))
        outcome = orchestrator.run_detail(
            _instruction(project_id, category="pacing"),
            executor,
            dry_run=True,
            idempotency_key=None,
        )
        payload = outcome.payload
        assert payload["status"] == "dry_run", payload
        assert payload["path"] == "llm"
        assert payload["estimated_changes"][0]["op"] == "set_subtitle_text"

        after = editing_service.ensure_document(db, project).document
        assert after.meta.revision == before.meta.revision
        assert _content_at(after) == "第一句字幕"


def test_llm_clarification_and_unsupported_do_not_write(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        _first_cut(executor, editing_service, project_media)
        before = editing_service.ensure_document(db, project).document

        clarification = CallableEditPlanLLM(
            lambda stage, prompt, context: json.dumps(
                {
                    "instruction_id": "x",
                    "outcome": "needs_clarification",
                    "clarification_question": "想改哪一条字幕？",
                }
            )
        )
        outcome = EditingAgentOrchestrator(llm=clarification).run_detail(
            _instruction(project_id, category="pacing"),
            executor,
            dry_run=False,
            idempotency_key="orch-clarify",
        )
        assert outcome.payload["status"] == "needs_clarification"
        assert "想改哪一条字幕" in outcome.payload["message"]

        unsupported = CallableEditPlanLLM(
            lambda stage, prompt, context: json.dumps(
                {
                    "instruction_id": "x",
                    "outcome": "unsupported",
                    "summary": "没有 PiP 原语",
                    "missing_capabilities": ["add_pip"],
                }
            )
        )
        outcome = EditingAgentOrchestrator(llm=unsupported).run_detail(
            _instruction(project_id, category="pacing"),
            executor,
            dry_run=False,
            idempotency_key="orch-unsupported",
        )
        assert outcome.payload["status"] == "unsupported"
        assert "add_pip" in outcome.payload["message"]

        after = editing_service.ensure_document(db, project).document
        assert after.meta.revision == before.meta.revision


def test_invalid_llm_output_falls_back_to_unsupported_without_writing(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        _first_cut(executor, editing_service, project_media)
        before = editing_service.ensure_document(db, project).document

        llm = CallableEditPlanLLM(
            lambda stage, prompt, context: "这不是 JSON"
        )
        outcome = EditingAgentOrchestrator(
            llm=llm, max_llm_attempts=2
        ).run_detail(
            _instruction(project_id, category="pacing"),
            executor,
            dry_run=False,
            idempotency_key="orch-invalid",
        )
        # The LLM could not produce a plan, so the deterministic fallback runs
        # once more; "pacing" is outside its subset, so the honest outcome is
        # unsupported (not a guessed edit).
        assert outcome.payload["status"] == "unsupported"
        assert "fallback" in outcome.payload["state_history"]
        assert outcome.payload["warnings"]
        after = editing_service.ensure_document(db, project).document
        assert after.meta.revision == before.meta.revision


# --- Conflict / rollback ---------------------------------------------------


def test_user_edited_target_is_a_conflict_for_both_paths(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        _first_cut(executor, editing_service, project_media)

        document = editing_service.ensure_document(db, project).document
        sequence = document.sequences[0]
        for track in sequence.tracks:
            for item in track.items:
                if item.kind == "text":
                    item.provenance.updated_by = "user"
                if item.kind == "clip" and track.type == "video":
                    item.provenance.updated_by = "user"
        editing_service.store.write(document, backup_current=False)

        # Subtitle fast path.
        outcome = EditingAgentOrchestrator().run_detail(
            _instruction(project_id, category="subtitle"),
            executor,
            dry_run=False,
            idempotency_key="orch-user-subtitle",
        )
        assert outcome.payload["status"] == "conflict"

        # Color fast path does not check user edits itself; the orchestrator
        # pre-check must catch the user-edited clip.
        outcome = EditingAgentOrchestrator(
            llm=_plan_llm(
                [
                    {
                        "op": "set_color_grade",
                        "target": {
                            "type": "shot",
                            "shot_key": "shk_a1",
                        },
                        "effect_type": "warm_film",
                    }
                ]
            )
        ).run_detail(
            _instruction(project_id, category="color"),
            executor,
            dry_run=False,
            idempotency_key="orch-user-color",
        )
        assert outcome.payload["status"] == "conflict"


def test_locked_sequence_is_a_conflict(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        _first_cut(executor, editing_service, project_media)
        document = editing_service.ensure_document(db, project).document
        document.sequences[0].locked = True
        editing_service.store.write(document, backup_current=False)

        outcome = EditingAgentOrchestrator().run_detail(
            _instruction(project_id),
            executor,
            dry_run=False,
            idempotency_key="orch-locked",
        )
        assert outcome.payload["status"] == "conflict"


class _FlakyExecutor:
    """Fail the first real edit_items apply with REVISION_CONFLICT."""

    def __init__(self, inner) -> None:
        self.inner = inner
        self.failed = False

    @property
    def db(self):
        return self.inner.db

    @property
    def project(self):
        return self.inner.project

    @property
    def editing_service(self):
        return self.inner.editing_service

    def execute(self, name, args=None):
        if (
            name == "edit_items"
            and not (args or {}).get("dry_run")
            and not self.failed
        ):
            self.failed = True
            return {
                "ok": False,
                "tool": name,
                "error": {
                    "code": "REVISION_CONFLICT",
                    "message": "时间线已被其他窗口修改",
                    "issues": [],
                },
            }
        return self.inner.execute(name, args)


def test_revision_conflict_retries_once_then_applies(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        inner = _executor(db, project, editing_service)
        _first_cut(inner, editing_service, project_media)
        executor = _FlakyExecutor(inner)

        outcome = EditingAgentOrchestrator(
            llm=_plan_llm(_subtitle_plan()), max_transaction_retries=1
        ).run_detail(
            _instruction(project_id, category="pacing"),
            executor,
            dry_run=False,
            idempotency_key="orch-retry",
        )
        assert outcome.payload["status"] == "applied", outcome.payload
        document = editing_service.ensure_document(db, project).document
        assert _content_at(document) == "LLM 字幕"


def test_verification_failure_undoes_the_transaction(
    sqlite_factory, storage, project_media, analysis_run, editing_service,
    monkeypatch,
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        _first_cut(executor, editing_service, project_media)

        def forced_failure(*args, **kwargs):
            return VerificationResult(
                valid=False,
                issues=["forced verification failure"],
                diff=TimelineDiff(),
            )

        monkeypatch.setattr(
            orchestrator_module, "verify_compiled_apply", forced_failure
        )

        outcome = EditingAgentOrchestrator(
            llm=_plan_llm(_subtitle_plan())
        ).run_detail(
            _instruction(project_id, category="pacing"),
            executor,
            dry_run=False,
            idempotency_key="orch-undo",
        )
        payload = outcome.payload
        assert payload["status"] == "rejected"
        assert payload["undo_performed"] is True
        assert "forced verification failure" in payload["issues"]

        document = editing_service.ensure_document(db, project).document
        assert _content_at(document) == "第一句字幕"


# --- Service wiring --------------------------------------------------------


def test_service_keeps_the_deterministic_fast_path_when_llm_is_configured(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        first = _first_cut(executor, editing_service, project_media)
        meta_revision = first["result"]["revision"]

    llm = StubEditPlanLLM()
    service = EditingAgentService(
        editing_service=editing_service,
        session_factory=sqlite_factory,
        llm=llm,
    )
    report = service.apply(
        _instruction(project_id, editing_revision=meta_revision),
        editing_revision=meta_revision,
    )
    assert report.status == "applied"
    # A clear subtitle instruction must not spend a model call.
    assert llm.calls == []

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document = editing_service.ensure_document(db, project).document
    assert _content_at(document) == "新字幕"


def test_service_uses_the_orchestrator_for_semantic_instructions(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        first = _first_cut(executor, editing_service, project_media)
        meta_revision = first["result"]["revision"]
        rev = first["result"]["revision"]

    service = EditingAgentService(
        editing_service=editing_service,
        session_factory=sqlite_factory,
        llm=_plan_llm(_subtitle_plan("服务层 LLM 字幕")),
    )

    instruction = _instruction(
        project_id,
        category="pacing",
        editing_revision=meta_revision,
    )
    dry = service.dry_run(instruction, editing_revision=meta_revision)
    assert dry.estimated_changes
    assert dry.conflicts == []

    report = service.apply(instruction, editing_revision=meta_revision)
    assert report.status == "applied", report
    assert report.interpreted_as == "解释后的计划"
    assert report.applied_operations[0].type == "set_subtitle_text"
    assert report.shot_list_changed is False
    assert report.total_duration_ms == 9000
    assert report.new_revision == rev + 1

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document = editing_service.ensure_document(db, project).document
    assert _content_at(document) == "服务层 LLM 字幕"