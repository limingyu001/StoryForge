"""Phase E: RunBudget, budget gates, repair and deterministic fallback."""

from __future__ import annotations

import json

import pytest

from app.agents.director.revision_contracts import (
    DesiredOutcome,
    DetailEditInstruction,
    EditTarget,
    PlanBase,
    RevisionIntent,
)
from app.agents.editor.orchestration import (
    BudgetExceeded,
    BudgetedEditPlanLLM,
    CallableEditPlanLLM,
    EditingAgentOrchestrator,
    RunBudget,
)
from app.agents.editor.orchestration.budget import BudgetedExecutor
from app.agents.editor.orchestration.llm import LLMResult
from app.agents.editor.tools.executor import ToolExecutor
from app.models.project import Project
from editing_agent_helpers import make_director_plan


def _executor(db, project, service):
    return ToolExecutor(
        db=db,
        project=project,
        editing_service=service,
        session_id="dsn_budget",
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
            "idempotency_key": "budget-first-cut",
        },
    )
    assert result["ok"] is True, result
    return result


def _instruction(project_id: str, *, category: str = "subtitle"):
    targets = [EditTarget(type="shot", shot_key="shk_a1")]
    return DetailEditInstruction(
        instruction_id="ins_budget",
        session_id="dsn_budget",
        project_id=project_id,
        base=PlanBase(plan_job_id="job_test", plan_revision=1),
        intent=RevisionIntent(
            raw_text="改字幕",
            summary="改字幕",
            category=category,
            scope="detail",
            targets=targets,
        ),
        targets=targets,
        desired_outcome=DesiredOutcome(description="改字幕", content="新字幕"),
        human_summary="改字幕",
    )


def _plan_llm(content: str = "LLM 字幕"):
    payload = {
        "instruction_id": "ins_model",
        "outcome": "interpreted",
        "summary": "解释后的计划",
        "confidence": 0.9,
        "operations": [
            {
                "op": "set_subtitle_text",
                "target": {"type": "shot", "shot_key": "shk_a1"},
                "content": content,
            }
        ],
    }
    return CallableEditPlanLLM(
        lambda stage, prompt, context: json.dumps(payload, ensure_ascii=False)
    )


# --- Budget primitives -----------------------------------------------------


def test_run_budget_counts_and_gates() -> None:
    budget = RunBudget(max_llm_calls=1, max_tool_calls=1, max_total_tokens=100)
    budget.ensure_llm()
    budget.record_llm(
        LLMResult(text="{}", tokens_in=40, tokens_out=10, cost_usd=0.01)
    )
    assert budget.llm_calls == 1
    assert budget.tokens_in + budget.tokens_out == 50
    with pytest.raises(BudgetExceeded):
        budget.ensure_llm()

    budget.ensure_tool()
    budget.record_tool()
    with pytest.raises(BudgetExceeded):
        budget.ensure_tool()

    with pytest.raises(BudgetExceeded):
        budget.ensure_work(operations=1, affected_items=151)

    fresh = budget.fresh()
    assert fresh.llm_calls == fresh.tool_calls == 0
    assert fresh.max_llm_calls == 1


def test_budget_gates_tokens_and_cost_before_calls() -> None:
    tokens = RunBudget(max_total_tokens=10)
    tokens.tokens_in = 10
    with pytest.raises(BudgetExceeded):
        tokens.ensure_llm()

    cost = RunBudget(max_cost_usd=0.0)
    with pytest.raises(BudgetExceeded):
        cost.ensure_llm()


class _CountingLLM:
    def __init__(self) -> None:
        self.calls = 0

    def complete(self, *, stage, prompt, context):
        self.calls += 1
        return LLMResult(text="{}", tokens_in=1, tokens_out=1, cost_usd=0.01)


def test_budget_wrappers_count_and_stop() -> None:
    budget = RunBudget(max_llm_calls=1, max_tool_calls=1)
    llm = _CountingLLM()
    wrapped = BudgetedEditPlanLLM(llm, budget)
    wrapped.complete(stage="edit_plan", prompt="p", context={})
    assert llm.calls == 1
    with pytest.raises(BudgetExceeded):
        wrapped.complete(stage="edit_plan", prompt="p", context={})

    class _Inner:
        db = None
        project = None
        editing_service = None
        session_id = None

        def __init__(self):
            self.calls = 0

        def execute(self, name, args=None):
            self.calls += 1
            return {"ok": True, "tool": name, "result": {}}

    inner = _Inner()
    executor = BudgetedExecutor(
        inner, RunBudget(max_tool_calls=1)
    )
    executor.execute("get_project_brief")
    with pytest.raises(BudgetExceeded):
        executor.execute("read_timeline")
    assert inner.calls == 1


# --- Orchestrator budget ---------------------------------------------------


def test_tool_budget_exhaustion_fails_without_writing(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        _first_cut(executor, editing_service, project_media)
        before = editing_service.ensure_document(db, project).document

        orchestrator = EditingAgentOrchestrator(
            budget=RunBudget(max_tool_calls=2)
        )
        outcome = orchestrator.run_detail(
            _instruction(project_id),
            executor,
            dry_run=False,
            idempotency_key="budget-tools",
        )
        payload = outcome.payload
        assert payload["status"] == "failed"
        assert "预算耗尽" in payload["message"]
        assert payload["budget"]["tool_calls"] == 2

        after = editing_service.ensure_document(db, project).document
        assert after.meta.revision == before.meta.revision


def test_cost_budget_stops_before_the_model_call(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        _first_cut(executor, editing_service, project_media)
        before = editing_service.ensure_document(db, project).document

        llm = _plan_llm()
        orchestrator = EditingAgentOrchestrator(
            llm=llm, budget=RunBudget(max_cost_usd=0.0)
        )
        outcome = orchestrator.run_detail(
            _instruction(project_id, category="pacing"),
            executor,
            dry_run=False,
            idempotency_key="budget-cost",
        )
        assert outcome.payload["status"] == "failed"
        assert "预算耗尽" in outcome.payload["message"]
        assert llm.calls == []

        after = editing_service.ensure_document(db, project).document
        assert after.meta.revision == before.meta.revision


def test_successful_fast_path_reports_budget_usage(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        _first_cut(executor, editing_service, project_media)

        budget = RunBudget()
        outcome = EditingAgentOrchestrator(budget=budget).run_detail(
            _instruction(project_id),
            executor,
            dry_run=False,
            idempotency_key="budget-ok",
        )
        assert outcome.payload["status"] == "applied"
        snapshot = outcome.payload["budget"]
        assert snapshot["llm_calls"] == 0
        assert snapshot["tool_calls"] > 0
        assert snapshot["cost_usd"] == 0.0


# --- Repair and fallback ---------------------------------------------------


class _FlakyDryRunExecutor:
    """First edit_items dry-run is invalid; later calls delegate."""

    def __init__(self, inner) -> None:
        self.inner = inner
        self.dry_run_calls = 0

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
        if name == "edit_items" and (args or {}).get("dry_run"):
            self.dry_run_calls += 1
            if self.dry_run_calls == 1:
                return {
                    "ok": True,
                    "tool": name,
                    "result": {
                        "valid": False,
                        "issues": ["transient overlap"],
                        "warnings": [],
                    },
                }
        return self.inner.execute(name, args)


def test_invalid_dry_run_is_repaired_once(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        inner = _executor(db, project, editing_service)
        _first_cut(inner, editing_service, project_media)
        executor = _FlakyDryRunExecutor(inner)

        outcome = EditingAgentOrchestrator(
            llm=_plan_llm(), max_repair_attempts=1
        ).run_detail(
            _instruction(project_id, category="pacing"),
            executor,
            dry_run=False,
            idempotency_key="budget-repair",
        )
        assert outcome.payload["status"] == "applied", outcome.payload
        assert "detail_repair" in outcome.payload["state_history"]
        assert executor.dry_run_calls == 2


class _UnsupportedOnceExecutor:
    """First deterministic attempt is unsupported; later calls delegate."""

    def __init__(self, inner) -> None:
        self.inner = inner
        self.fast_calls = 0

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
        if name == "apply_detail_instruction" and (args or {}).get("dry_run"):
            self.fast_calls += 1
            if self.fast_calls == 1:
                return {
                    "ok": True,
                    "tool": name,
                    "result": {
                        "status": "unsupported",
                        "code": "UNSUPPORTED_CATEGORY",
                        "message": "第一次不支持",
                    },
                }
        return self.inner.execute(name, args)


def test_llm_failure_falls_back_to_the_deterministic_executor(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        inner = _executor(db, project, editing_service)
        _first_cut(inner, editing_service, project_media)
        executor = _UnsupportedOnceExecutor(inner)

        llm = CallableEditPlanLLM(
            lambda stage, prompt, context: "not json"
        )
        outcome = EditingAgentOrchestrator(llm=llm).run_detail(
            _instruction(project_id, category="subtitle"),
            executor,
            dry_run=False,
            idempotency_key="budget-fallback",
        )
        payload = outcome.payload
        assert payload["status"] == "applied", payload
        assert payload["path"] == "fallback"
        assert "fallback" in payload["state_history"]
        assert executor.fast_calls == 2

        document = editing_service.ensure_document(db, project).document
        text = next(
            item
            for track in document.sequences[0].tracks
            if track.type == "subtitle"
            for item in track.items
        )
        assert text.text.content == "新字幕"


class _BusyOnceExecutor:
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
                    "code": "PROJECT_BUSY",
                    "message": "项目正在被占用",
                    "issues": [],
                },
            }
        return self.inner.execute(name, args)


def test_project_busy_is_retried_once(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        inner = _executor(db, project, editing_service)
        _first_cut(inner, editing_service, project_media)
        executor = _BusyOnceExecutor(inner)

        outcome = EditingAgentOrchestrator(
            llm=_plan_llm(), max_transaction_retries=1
        ).run_detail(
            _instruction(project_id, category="pacing"),
            executor,
            dry_run=False,
            idempotency_key="budget-busy",
        )
        assert outcome.payload["status"] == "applied", outcome.payload