"""Detail-edit orchestrator: deterministic fast path, LLM plan, verify, report.

Order of operations for one ``DetailEditInstruction``:

1. load a bounded context from the read tools;
2. try the deterministic ``apply_detail_instruction`` subset in dry-run;
3. otherwise interpret the instruction into an ``EditPlan`` and compile it;
4. dry-run the compiled transaction;
5. apply once (one revision), verify against a before snapshot;
6. on hard verification failure, undo and report ``rejected``.

Nothing here writes outside the tool executor except the compensating undo,
which also runs under ``write_as("agent")``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.agents.director.revision_contracts import (
    DetailEditInstruction,
    StoryboardRevision,
    artifact_id,
)
from app.agents.editor.orchestration.budget import (
    BudgetExceeded,
    BudgetedEditPlanLLM,
    BudgetedExecutor,
    RunBudget,
)
from app.agents.editor.orchestration.compiler import (
    CompiledPlan,
    EditPlanCompileError,
    compile_edit_plan,
    resolve_instruction_scope,
)
from app.agents.editor.orchestration.context import (
    AgentContext,
    ContextBuildError,
    build_agent_context,
)
from app.agents.editor.orchestration.contracts import EditPlan, EditPlanOutcome
from app.agents.editor.orchestration.interpreter import EditPlanInterpreter
from app.agents.editor.orchestration.states import OrchestrationState
from app.agents.editor.orchestration.validator import (
    validate_compiled_plan,
    verify_compiled_apply,
)
from app.agents.editor.ownership import (
    DIRECTOR_FIRST_CUT,
    MIXED,
    classify_timeline_ownership,
)
from app.agents.editor.snapshot import (
    TimelineSnapshot,
    capture_snapshot,
)
from app.editing.schema import sequence_duration_ms

_FAST_CONFLICT_CODES = {
    "REVISION_CONFLICT",
    "PROJECT_BUSY",
    "LOCKED",
    "USER_EDIT_PROTECTED",
}
_FAST_FALLBACK_CODES = {
    "UNSUPPORTED_CAPABILITY",
    "TOOL_NOT_FOUND",
}
_FAST_REJECTED_CODES = {
    "INVALID_ARGUMENTS",
    "VALIDATION_FAILED",
    "ITEM_OVERLAP",
    "TIME_RANGE_INVALID",
    "SOURCE_RANGE_INVALID",
    "TRANSITION_INVALID",
}
_RETRYABLE_TRANSACTION_CODES = {"REVISION_CONFLICT", "PROJECT_BUSY"}

_COMPILE_OUTCOME_TO_STATUS = {
    "needs_clarification": "needs_clarification",
    "unsupported": "unsupported",
    "conflict": "conflict",
    "rejected": "rejected",
}


@dataclass
class OrchestrationRunResult:
    payload: dict[str, Any]
    state_history: list[str] = field(default_factory=list)


# Backwards-compatible alias for the Phase C name.
DetailRunResult = OrchestrationRunResult


class EditingAgentOrchestrator:
    def __init__(
        self,
        *,
        llm=None,
        budget: RunBudget | None = None,
        max_llm_attempts: int = 2,
        max_operations: int = 200,
        max_affected_items: int = 150,
        max_affected_shots: int = 150,
        max_transaction_retries: int = 1,
        max_repair_attempts: int = 1,
        max_prompt_chars: int = 24_000,
    ) -> None:
        self.llm = llm
        if budget is None:
            budget = RunBudget(
                max_llm_calls=max_llm_attempts,
                max_operations=max_operations,
                max_affected_items=max_affected_items,
            )
        # Limits are fixed for the orchestrator; counters are per run.
        self.budget_template = budget
        self.max_llm_attempts = max(1, budget.max_llm_calls)
        self.max_operations = budget.max_operations
        self.max_affected_items = budget.max_affected_items
        self.max_affected_shots = max_affected_shots
        self.max_transaction_retries = max(0, max_transaction_retries)
        self.max_repair_attempts = max(0, max_repair_attempts)
        self.max_prompt_chars = max_prompt_chars

    # -- entry point ------------------------------------------------------

    def run_detail(
        self,
        instruction: DetailEditInstruction,
        executor,
        *,
        dry_run: bool,
        idempotency_key: str | None,
    ) -> OrchestrationRunResult:
        trace: list[str] = [OrchestrationState.RECEIVING.value]
        budget = self.budget_template.fresh()
        budgeted = BudgetedExecutor(executor, budget)
        try:
            payload = self._run_detail(
                instruction,
                budgeted,
                dry_run=dry_run,
                idempotency_key=idempotency_key,
                budget=budget,
                trace=trace,
            )
        except BudgetExceeded as exc:
            payload = self._failure(
                "failed", f"预算耗尽：{exc.message}", trace=trace
            )
        except Exception as exc:  # noqa: BLE001 - orchestration boundary
            payload = self._failure(
                "failed",
                f"剪辑 Agent 执行异常：{exc}",
                trace=trace,
            )
        payload["state_history"] = list(trace)
        payload["budget"] = budget.snapshot()
        return OrchestrationRunResult(payload=payload, state_history=list(trace))

    # -- first cut --------------------------------------------------------

    def run_storyboard(
        self,
        artifact: StoryboardRevision,
        executor,
        *,
        dry_run: bool,
        idempotency_key: str | None,
    ) -> OrchestrationRunResult:
        trace: list[str] = [OrchestrationState.RECEIVING.value]
        budget = self.budget_template.fresh()
        budgeted = BudgetedExecutor(executor, budget)
        try:
            payload = self._run_storyboard(
                artifact,
                budgeted,
                dry_run=dry_run,
                idempotency_key=idempotency_key,
                trace=trace,
            )
        except BudgetExceeded as exc:
            payload = self._failure(
                "failed", f"预算耗尽：{exc.message}", trace=trace
            )
        except Exception as exc:  # noqa: BLE001 - orchestration boundary
            payload = self._failure(
                "failed",
                f"剪辑 Agent 执行异常：{exc}",
                trace=trace,
            )
        payload["state_history"] = list(trace)
        payload["budget"] = budget.snapshot()
        return OrchestrationRunResult(payload=payload, state_history=list(trace))

    def _run_storyboard(
        self,
        artifact: StoryboardRevision,
        executor,
        *,
        dry_run: bool,
        idempotency_key: str | None,
        trace: list[str],
    ) -> dict[str, Any]:
        if artifact.kind != "storyboard_revision":
            return self._failure(
                "unsupported", "首剪路径只处理 storyboard_revision", trace=trace
            )
        if artifact.project_id != executor.project.id:
            return self._failure("rejected", "artifact 不属于当前项目", trace=trace)
        if artifact.plan_revision is None:
            return self._failure(
                "rejected",
                "PLAN_REVISION_UNRESOLVED：artifact 没有记录要应用的方案版本",
                trace=trace,
                issues=["artifact.plan_revision 为空"],
            )

        trace.append(OrchestrationState.LOADING_CONTEXT.value)
        document = self._document(executor)
        if not document.sequences:
            return self._failure("failed", "工程没有序列", trace=trace)
        sequence = document.sequences[0]

        trace.append(OrchestrationState.FIRST_CUT_CHECK.value)
        ownership = classify_timeline_ownership(document, sequence)
        if not ownership.is_empty:
            if (
                ownership.state in {DIRECTOR_FIRST_CUT, MIXED}
                and ownership.shot_count
            ):
                return self._run_recut(
                    artifact,
                    executor,
                    document,
                    sequence,
                    dry_run=dry_run,
                    idempotency_key=idempotency_key,
                    trace=trace,
                )
            return self._failure(
                "conflict",
                f"{ownership.summary()}；首剪只允许在空时间线上执行",
                trace=trace,
            )

        params = {
            "plan_job_id": artifact.base.plan_job_id,
            "plan_revision": artifact.plan_revision,
            "mode": "replace",
            "options": {
                "allow_replace": False,
                "preserve_user_items": True,
                "link_audio": "auto",
                "subtitle_source": "plan",
                "duck_music": True,
            },
            "expected_revision": sequence.revision,
        }

        trace.append(OrchestrationState.FIRST_CUT_DRY_RUN.value)
        dry = executor.execute(
            "assemble_first_cut", {**params, "dry_run": True}
        )
        if not dry.get("ok"):
            status, message, issues = _map_tool_error(dry)
            return self._failure(
                status, message, trace=trace, issues=issues
            )
        dry_payload = dry.get("result") or {}
        if not dry_payload.get("valid", False):
            issues = list(dry_payload.get("issues", []))
            return self._failure(
                "rejected",
                "；".join(issues) or "首剪 dry-run 校验失败",
                trace=trace,
                issues=issues,
                warnings=list(dry_payload.get("warnings", [])),
            )
        dry_summary = dict(dry_payload.get("summary") or {})
        dry_shot_keys = sorted((dry_payload.get("shot_map") or {}).keys())
        warnings = list(dry_payload.get("warnings", []))

        if dry_run:
            return self._first_cut_dry_run_payload(
                artifact, dry_summary, dry_shot_keys, warnings, sequence, trace
            )

        trace.append(OrchestrationState.FIRST_CUT_APPLY.value)
        response: dict[str, Any] | None = None
        for attempt in range(self.max_transaction_retries + 1):
            document = self._document(executor)
            sequence = document.sequences[0]
            ownership = classify_timeline_ownership(document, sequence)
            if not ownership.is_empty:
                return self._failure(
                    "conflict",
                    f"{ownership.summary()}；时间线在首剪前发生了变化",
                    trace=trace,
                )
            response = executor.execute(
                "assemble_first_cut",
                {
                    **params,
                    "expected_revision": sequence.revision,
                    "dry_run": False,
                    "idempotency_key": idempotency_key,
                },
            )
            if response.get("ok"):
                break
            code = (response.get("error") or {}).get("code")
            if (
                code in _RETRYABLE_TRANSACTION_CODES
                and attempt < self.max_transaction_retries
            ):
                continue
            break

        if response is None or not response.get("ok"):
            status, message, issues = _map_tool_error(response or {})
            return self._failure(
                status, message, trace=trace, issues=issues
            )
        apply_payload = response.get("result") or {}
        for warning in apply_payload.get("warnings", []):
            if warning not in warnings:
                warnings.append(warning)

        trace.append(OrchestrationState.VERIFYING.value)
        expected_duration = dry_summary.get("total_duration_ms")
        validation = executor.execute(
            "validate_edit",
            {
                "require_binding": True,
                "expected_duration_ms": expected_duration,
                "duration_tolerance_ms": 0,
            },
        )
        if not validation.get("ok"):
            status, message, issues = _map_tool_error(validation)
            undo_ok = self._undo(executor)
            return self._failure(
                status,
                message,
                trace=trace,
                issues=issues,
                undo_performed=undo_ok,
            )
        validation_payload = validation.get("result") or {}
        if not validation_payload.get("valid", False):
            issues = list(validation_payload.get("issues", []))
            undo_ok = self._undo(executor)
            restored = self._document(executor)
            return self._failure(
                "rejected" if undo_ok else "failed",
                "；".join(issues) or "首剪验收失败",
                trace=trace,
                issues=issues,
                revision=restored.meta.revision,
                undo_performed=undo_ok,
            )

        trace.append(OrchestrationState.REPORTING.value)
        after_document = self._document(executor)
        after_sequence = after_document.sequences[0]
        shot_keys = sorted((apply_payload.get("shot_map") or {}).keys())
        created_ids = list(apply_payload.get("created_item_ids", []))
        summary_text = (
            f"铺设导演首剪：{dry_summary.get('shots', len(shot_keys))} 个镜头，"
            f"{len(created_ids)} 个片段"
        )
        return {
            "status": "applied",
            "path": "first_cut",
            "message": summary_text,
            "interpreted_as": artifact.human_summary or summary_text,
            "revision": after_document.meta.revision,
            "sequence_revision": after_sequence.revision,
            "created_item_ids": created_ids,
            "updated_item_ids": [],
            "deleted_item_ids": list(apply_payload.get("deleted_item_ids", [])),
            "shot_keys": shot_keys,
            "applied_operations": [
                {
                    "type": "assemble_first_cut",
                    "target_item_ids": created_ids,
                    "target_shot_keys": shot_keys,
                    "summary": summary_text,
                }
            ],
            "estimated_changes": [],
            "shot_list_changed": True,
            "shot_list_diff": {
                "added": shot_keys,
                "removed": [],
                "reordered": [],
                "source_changed": [],
            },
            "deviations": [],
            "conflicts": [],
            "warnings": warnings,
            "issues": [],
            "total_duration_ms": sequence_duration_ms(after_sequence),
            "undo_performed": False,
            "state_history": list(trace),
        }

    def _first_cut_dry_run_payload(
        self,
        artifact: StoryboardRevision,
        summary: dict[str, Any],
        shot_keys: list[str],
        warnings: list[str],
        sequence,
        trace: list[str],
    ) -> dict[str, Any]:
        return {
            "status": "dry_run",
            "path": "first_cut",
            "valid": True,
            "issues": [],
            "warnings": warnings,
            "interpreted_as": artifact.human_summary or "铺设导演首剪",
            "estimated_changes": [
                {
                    "kind": "first_cut",
                    "shots": summary.get("shots", len(shot_keys)),
                    "total_duration_ms": summary.get("total_duration_ms", 0),
                    "transitions": summary.get("transitions", 0),
                    "text_items": summary.get("text_items", 0),
                    "audio_clips": summary.get("audio_clips", 0),
                    "music_cues": summary.get("music_cues", 0),
                }
            ],
            "conflicts": [],
            "revision": sequence.revision,
            "sequence_revision": sequence.revision,
            "shot_keys": shot_keys,
            "total_duration_ms": summary.get("total_duration_ms", 0),
            "shot_list_changed": True,
            "shot_list_diff": {
                "added": shot_keys,
                "removed": [],
                "reordered": [],
                "source_changed": [],
            },
            "created_item_ids": [],
            "updated_item_ids": [],
            "deleted_item_ids": [],
            "applied_operations": [],
            "deviations": [],
            "state_history": list(trace),
        }

    # -- re-cut -----------------------------------------------------------

    def _run_recut(
        self,
        artifact: StoryboardRevision,
        executor,
        document,
        sequence,
        *,
        dry_run: bool,
        idempotency_key: str | None,
        trace: list[str],
    ) -> dict[str, Any]:
        """Rebuild an existing director timeline from a new plan revision.

        v1 rebuilds the whole director timeline in one atomic replace:
        user-created items are preserved at their absolute times, and any
        user edit to an agent-created item blocks the re-cut. Overlaps between
        preserved user items and the new layout are rejected by the dry-run.
        """

        trace.append(OrchestrationState.RECUT_CHECK.value)
        binding = _director_binding(document)
        shot_map = binding.get("shot_map") or {}
        if not shot_map:
            return self._failure(
                "conflict", "时间线没有导演镜头绑定，无法重剪", trace=trace
            )
        if binding.get("plan_revision") == artifact.plan_revision:
            return self._failure(
                "rejected", "方案版本没有变化，不需要重剪", trace=trace
            )
        edited = _user_edited_agent_items(document)
        if edited:
            return self._failure(
                "conflict",
                "重剪会重建整条时间线，以下片段有用户修改，未执行："
                + ", ".join(sorted(edited)),
                trace=trace,
            )

        old_order = list(shot_map)
        params = {
            "plan_job_id": artifact.base.plan_job_id,
            "plan_revision": artifact.plan_revision,
            "mode": "replace",
            "options": {
                "allow_replace": True,
                "preserve_user_items": True,
                "link_audio": "auto",
                "subtitle_source": "plan",
                "duck_music": True,
            },
            "expected_revision": sequence.revision,
        }

        trace.append(OrchestrationState.RECUT_DRY_RUN.value)
        dry = executor.execute(
            "assemble_first_cut", {**params, "dry_run": True}
        )
        if not dry.get("ok"):
            status, message, issues = _map_tool_error(dry)
            return self._failure(
                status, message, trace=trace, issues=issues
            )
        dry_payload = dry.get("result") or {}
        if not dry_payload.get("valid", False):
            issues = list(dry_payload.get("issues", []))
            return self._failure(
                "rejected",
                "；".join(issues) or "重剪 dry-run 校验失败",
                trace=trace,
                issues=issues,
                warnings=list(dry_payload.get("warnings", [])),
            )
        dry_summary = dict(dry_payload.get("summary") or {})
        new_keys = list((dry_payload.get("shot_map") or {}).keys())
        warnings = list(dry_payload.get("warnings", []))
        added = [key for key in new_keys if key not in set(old_order)]
        removed = [key for key in old_order if key not in set(new_keys)]

        if dry_run:
            return {
                "status": "dry_run",
                "path": "recut",
                "valid": True,
                "issues": [],
                "warnings": warnings,
                "interpreted_as": artifact.human_summary or "重剪导演时间线",
                "estimated_changes": [
                    {
                        "kind": "recut",
                        "shots": dry_summary.get("shots", len(new_keys)),
                        "added": added,
                        "removed": removed,
                        "total_duration_ms": dry_summary.get(
                            "total_duration_ms", 0
                        ),
                    }
                ],
                "conflicts": [],
                "revision": sequence.revision,
                "sequence_revision": sequence.revision,
                "shot_keys": new_keys,
                "total_duration_ms": dry_summary.get("total_duration_ms", 0),
                "shot_list_changed": bool(added or removed),
                "shot_list_diff": {
                    "added": added,
                    "removed": removed,
                    "reordered": [],
                    "source_changed": [],
                },
                "created_item_ids": [],
                "updated_item_ids": [],
                "deleted_item_ids": [],
                "applied_operations": [],
                "deviations": [],
                "state_history": list(trace),
            }

        trace.append(OrchestrationState.RECUT_APPLY.value)
        response: dict[str, Any] | None = None
        before: TimelineSnapshot | None = None
        old_order_now = old_order
        for attempt in range(self.max_transaction_retries + 1):
            document = self._document(executor)
            sequence = document.sequences[0]
            binding = _director_binding(document)
            shot_map = binding.get("shot_map") or {}
            if not shot_map:
                return self._failure(
                    "conflict", "重剪前导演绑定消失，未执行", trace=trace
                )
            if binding.get("plan_revision") == artifact.plan_revision:
                return self._failure(
                    "conflict", "方案已被另一条请求应用", trace=trace
                )
            edited = _user_edited_agent_items(document)
            if edited:
                return self._failure(
                    "conflict",
                    "重剪前发现有片段被用户修改，未执行："
                    + ", ".join(sorted(edited)),
                    trace=trace,
                )
            old_order_now = list(shot_map)
            before = capture_snapshot(document, sequence.id)
            response = executor.execute(
                "assemble_first_cut",
                {
                    **params,
                    "expected_revision": sequence.revision,
                    "dry_run": False,
                    "idempotency_key": idempotency_key,
                },
            )
            if response.get("ok"):
                break
            code = (response.get("error") or {}).get("code")
            if (
                code in _RETRYABLE_TRANSACTION_CODES
                and attempt < self.max_transaction_retries
            ):
                continue
            break

        if response is None or not response.get("ok"):
            status, message, issues = _map_tool_error(response or {})
            return self._failure(
                status, message, trace=trace, issues=issues
            )
        apply_payload = response.get("result") or {}
        for warning in apply_payload.get("warnings", []):
            if warning not in warnings:
                warnings.append(warning)

        trace.append(OrchestrationState.VERIFYING.value)
        validation = executor.execute(
            "validate_edit", {"require_binding": True}
        )
        if not validation.get("ok"):
            status, message, issues = _map_tool_error(validation)
            undo_ok = self._undo(executor)
            return self._failure(
                status,
                message,
                trace=trace,
                issues=issues,
                undo_performed=undo_ok,
            )
        validation_payload = validation.get("result") or {}
        after_document = self._document(executor)
        after_sequence = after_document.sequences[0]
        after = capture_snapshot(after_document, after_sequence.id)
        issues = list(validation_payload.get("issues", []))
        if not validation_payload.get("valid", False) and not issues:
            issues.append("重剪后时间线结构校验失败")
        if before is not None:
            issues.extend(_user_item_issues(before, after))
        if issues:
            undo_ok = self._undo(executor)
            restored = self._document(executor)
            return self._failure(
                "rejected" if undo_ok else "failed",
                "；".join(issues) or "重剪验收失败",
                trace=trace,
                issues=issues,
                revision=restored.meta.revision,
                undo_performed=undo_ok,
            )

        trace.append(OrchestrationState.REPORTING.value)
        new_order = list(_director_binding(after_document).get("shot_map", {}))
        diff = (
            _shot_list_diff(before, after, old_order_now, new_order)
            if before is not None
            else {
                "added": added,
                "removed": removed,
                "reordered": [],
                "source_changed": [],
            }
        )
        created_ids = list(apply_payload.get("created_item_ids", []))
        deleted_ids = list(apply_payload.get("deleted_item_ids", []))
        preserved = sum(
            1
            for item in (before.items if before is not None else [])
            if item.created_by == "user"
        )
        summary_text = (
            f"重剪导演时间线：{len(new_order)} 个镜头，"
            f"新增 {len(diff['added'])}，移除 {len(diff['removed'])}"
        )
        warnings.append(
            f"重剪重建整条时间线；保留 {preserved} 个用户片段，"
            f"重建 {len(created_ids)} 个片段"
        )
        if deleted_ids:
            warnings.append(f"重剪删除了 {len(deleted_ids)} 个原有片段")
        return {
            "status": "applied",
            "path": "recut",
            "message": summary_text,
            "interpreted_as": artifact.human_summary or summary_text,
            "revision": after_document.meta.revision,
            "sequence_revision": after_sequence.revision,
            "created_item_ids": created_ids,
            "updated_item_ids": [],
            "deleted_item_ids": deleted_ids,
            "shot_keys": sorted(new_order),
            "applied_operations": [
                {
                    "type": "apply_storyboard_revision",
                    "target_item_ids": created_ids,
                    "target_shot_keys": sorted(new_order),
                    "summary": summary_text,
                }
            ],
            "estimated_changes": [],
            "shot_list_changed": bool(
                diff["added"]
                or diff["removed"]
                or diff["reordered"]
                or diff["source_changed"]
            ),
            "shot_list_diff": diff,
            "deviations": [
                {
                    "op_id": "recut",
                    "target": "timeline",
                    "requested": {"shots": len(new_order)},
                    "actual": {
                        "created_items": len(created_ids),
                        "deleted_items": len(deleted_ids),
                        "preserved_user_items": preserved,
                    },
                    "reason": "v1 重剪按整条时间线重建；用户片段保留在绝对时间",
                }
            ],
            "conflicts": [],
            "warnings": warnings,
            "issues": [],
            "total_duration_ms": sequence_duration_ms(after_sequence),
            "undo_performed": False,
            "state_history": list(trace),
        }

    # -- pipeline ---------------------------------------------------------

    def _run_detail(
        self,
        instruction: DetailEditInstruction,
        executor,
        *,
        dry_run: bool,
        idempotency_key: str | None,
        budget: RunBudget,
        trace: list[str],
    ) -> dict[str, Any]:
        if instruction.kind != "detail_edit":
            return self._failure(
                "unsupported", "编排器只处理 detail_edit 指令", trace=trace
            )
        if instruction.project_id != executor.project.id:
            return self._failure(
                "rejected", "指令不属于当前项目", trace=trace
            )

        trace.append(OrchestrationState.LOADING_CONTEXT.value)
        document = self._document(executor)
        if not document.sequences:
            return self._failure("failed", "工程没有序列", trace=trace)
        sequence = document.sequences[0]
        try:
            context = build_agent_context(executor, instruction)
        except ContextBuildError as exc:
            return self._failure(
                "failed", f"读取工程上下文失败：{exc}", trace=trace
            )

        if context.locks.sequence_locked:
            return self._failure(
                "conflict", "序列已锁定，不能修改", trace=trace
            )

        trace.append(OrchestrationState.ROUTING.value)
        fast = executor.execute(
            "apply_detail_instruction",
            {
                "instruction": instruction.model_dump(mode="json"),
                "dry_run": True,
                "expected_revision": sequence.revision,
            },
        )
        decision, fast_payload = _classify_fast(fast)

        if decision == "conflict":
            return self._from_fast_failure(
                instruction, fast, "conflict", trace
            )
        if decision == "rejected":
            return self._from_fast_failure(
                instruction, fast, "rejected", trace
            )
        if decision == "error":
            status, message, issues = _map_tool_error(fast)
            return self._failure(
                status, message, trace=trace, issues=issues
            )
        if decision == "done":
            trace.append(OrchestrationState.DETERMINISTIC_FAST_PATH.value)
            conflict = self._fast_user_edit_conflict(instruction, document)
            if conflict is not None:
                return self._failure(
                    "conflict", conflict, trace=trace
                )
            if dry_run:
                return self._fast_dry_run_payload(
                    instruction, fast_payload or {}, trace
                )
            return self._apply_deterministic(
                instruction,
                executor,
                idempotency_key=idempotency_key,
                trace=trace,
            )

        # Fast path could not express the instruction: semantic fallback.
        trace.append(OrchestrationState.DETAIL_INTERPRETING.value)
        if self.llm is None:
            message = (
                (fast_payload or {}).get("message")
                or "当前确定性执行器不支持该指令，且没有配置语义解释器"
            )
            return self._failure("unsupported", message, trace=trace)

        interpreter = EditPlanInterpreter(
            BudgetedEditPlanLLM(self.llm, budget),
            max_attempts=self.max_llm_attempts,
            max_prompt_chars=self.max_prompt_chars,
        )
        interpretation = interpreter.interpret(instruction, context)
        if not interpretation.ok:
            return self._fallback_after_llm_failure(
                instruction,
                executor,
                dry_run=dry_run,
                idempotency_key=idempotency_key,
                errors=list(interpretation.errors),
                fast_message=(fast_payload or {}).get("message", ""),
                trace=trace,
            )
        plan = interpretation.plan
        assert plan is not None

        if plan.outcome != EditPlanOutcome.INTERPRETED:
            return self._from_plan_outcome(
                plan,
                trace,
                fallback_message=(fast_payload or {}).get("message", ""),
            )

        compiled: CompiledPlan | None = None
        dry_result: dict[str, Any] | None = None
        before: TimelineSnapshot | None = None
        for attempt in range(self.max_repair_attempts + 1):
            trace.append(
                OrchestrationState.DETAIL_COMPILED.value
                if attempt == 0
                else OrchestrationState.DETAIL_REPAIR.value
            )
            document = self._document(executor)
            sequence = document.sequences[0]
            before = capture_snapshot(document, sequence.id)
            try:
                compiled = self._compile(plan, instruction, document)
            except EditPlanCompileError as exc:
                return self._failure(
                    _COMPILE_OUTCOME_TO_STATUS.get(exc.outcome, "rejected"),
                    "；".join(exc.issues) or "计划无法编译",
                    trace=trace,
                    issues=exc.issues,
                )

            trace.append(OrchestrationState.DETAIL_VALIDATING.value)
            validation = validate_compiled_plan(
                plan,
                compiled,
                max_affected_items=self.max_affected_items,
                max_affected_shots=(
                    instruction.constraints.max_affected_shots
                    or self.max_affected_shots
                ),
            )
            if not validation.ok:
                return self._failure(
                    "rejected",
                    "；".join(validation.issues),
                    trace=trace,
                    issues=validation.issues,
                    warnings=validation.warnings,
                )
            budget.ensure_work(
                operations=len(compiled.operations),
                affected_items=len(compiled.affected_item_ids),
            )

            trace.append(OrchestrationState.DETAIL_DRY_RUN.value)
            dry = executor.execute(
                "edit_items",
                {
                    "operations": self._operations(compiled),
                    "dry_run": True,
                    "expected_revision": sequence.revision,
                },
            )
            if not dry.get("ok"):
                status, message, issues = _map_tool_error(dry)
                code = (dry.get("error") or {}).get("code")
                if (
                    code in {"VALIDATION_FAILED", "ITEM_OVERLAP"}
                    and attempt < self.max_repair_attempts
                ):
                    continue
                return self._failure(
                    status, message, trace=trace, issues=issues
                )
            dry_result = dry.get("result") or {}
            if dry_result.get("valid", False):
                break
            if attempt >= self.max_repair_attempts:
                issues = list(dry_result.get("issues", []))
                return self._failure(
                    "rejected",
                    "；".join(issues) or "dry-run 校验失败",
                    trace=trace,
                    issues=issues,
                    warnings=list(dry_result.get("warnings", [])),
                )

        if compiled is None or dry_result is None or before is None:
            return self._failure(
                "failed", "计划没有编译结果", trace=trace
            )
        if dry_run:
            return self._llm_dry_run_payload(
                plan, compiled, dry_result, before, trace
            )

        trace.append(OrchestrationState.APPLYING.value)
        compiled, apply_result, applied_before = self._apply_llm(
            plan, instruction, executor, idempotency_key=idempotency_key
        )
        if apply_result is None:
            return self._failure(
                "conflict", "时间线在编译过程中发生变化，请重新生成修改", trace=trace
            )
        if applied_before is not None:
            before = applied_before
        if not apply_result.get("ok"):
            status, message, issues = _map_tool_error(apply_result)
            return self._failure(
                status, message, trace=trace, issues=issues
            )
        apply_payload = apply_result.get("result") or {}

        trace.append(OrchestrationState.VERIFYING.value)
        after_document = self._document(executor)
        after_sequence = after_document.sequences[0]
        after: TimelineSnapshot = capture_snapshot(
            after_document, after_sequence.id
        )
        expected_duration, tolerance = self._expected_duration(
            instruction, before
        )
        verification = verify_compiled_apply(
            before,
            after,
            compiled,
            preserve_shot_list=instruction.constraints.preserve_shot_list,
            protect_user_edits=instruction.constraints.protect_user_edits,
            expected_duration_ms=expected_duration,
            duration_tolerance_ms=tolerance,
        )
        if not verification.valid:
            undo_ok = self._undo(executor)
            restored = self._document(executor)
            issues = list(verification.issues)
            if not undo_ok:
                issues.append("自动撤销失败，请手动检查时间线")
            return self._failure(
                "rejected" if undo_ok else "failed",
                "；".join(issues),
                trace=trace,
                issues=issues,
                revision=restored.meta.revision,
                undo_performed=undo_ok,
            )

        trace.append(OrchestrationState.REPORTING.value)
        warnings = list(compiled.warnings) + list(verification.warnings)
        for warning in apply_payload.get("warnings", []):
            if warning not in warnings:
                warnings.append(warning)
        return {
            "status": "applied",
            "path": "llm",
            "message": plan.summary,
            "interpreted_as": plan.summary or instruction.human_summary,
            "revision": after_document.meta.revision,
            "sequence_revision": after_sequence.revision,
            "created_item_ids": list(
                apply_payload.get("created_item_ids", [])
            ),
            "updated_item_ids": list(
                apply_payload.get("updated_item_ids", [])
            ),
            "deleted_item_ids": list(
                apply_payload.get("deleted_item_ids", [])
            ),
            "shot_keys": list(compiled.affected_shot_keys),
            "applied_operations": [
                {
                    "type": operation.type,
                    "target_item_ids": list(operation.target_item_ids),
                    "target_shot_keys": list(operation.target_shot_keys),
                    "summary": operation.summary,
                }
                for operation in compiled.applied
            ],
            "estimated_changes": [],
            "shot_list_changed": verification.diff.shot_list_changed,
            "shot_list_diff": {
                "added": verification.diff.added_shot_keys,
                "removed": verification.diff.removed_shot_keys,
                "reordered": [],
                "source_changed": [],
            },
            "deviations": [],
            "conflicts": [],
            "warnings": warnings,
            "issues": [],
            "total_duration_ms": after.duration_ms,
            "undo_performed": False,
            "state_history": list(trace),
        }

    # -- deterministic fast path -----------------------------------------

    def _apply_deterministic(
        self,
        instruction: DetailEditInstruction,
        executor,
        *,
        idempotency_key: str | None,
        trace: list[str],
    ) -> dict[str, Any]:
        response = None
        before: TimelineSnapshot | None = None
        for attempt in range(self.max_transaction_retries + 1):
            document = self._document(executor)
            sequence = document.sequences[0]
            before = capture_snapshot(document, sequence.id)
            response = executor.execute(
                "apply_detail_instruction",
                {
                    "instruction": instruction.model_dump(mode="json"),
                    "dry_run": False,
                    "expected_revision": sequence.revision,
                    "idempotency_key": idempotency_key,
                    "allow_user_edit_overwrite": False,
                },
            )
            if response.get("ok"):
                break
            code = (response.get("error") or {}).get("code")
            if (
                code in _RETRYABLE_TRANSACTION_CODES
                and attempt < self.max_transaction_retries
            ):
                continue
            break

        if response is None or not response.get("ok"):
            status, message, issues = _map_tool_error(response or {})
            return self._failure(
                status, message, trace=trace, issues=issues
            )
        payload = response.get("result") or {}
        if payload.get("status") == "conflict":
            return self._failure(
                "conflict",
                payload.get("message", "目标片段有用户修改"),
                trace=trace,
            )
        if payload.get("status") not in {"applied", "dry_run"}:
            return self._failure(
                "unsupported",
                payload.get("message", "确定性执行器没有执行该指令"),
                trace=trace,
                issues=list(payload.get("issues", [])),
                warnings=list(payload.get("warnings", [])),
            )

        after_document = self._document(executor)
        after_sequence = after_document.sequences[0]
        if before is not None:
            after = capture_snapshot(after_document, after_sequence.id)
            expected_duration, tolerance = self._expected_duration(
                instruction, before
            )
            compiled = CompiledPlan(
                operations=[],
                unchanged_shot_keys=(
                    sorted(before.shot_keys)
                    if instruction.constraints.preserve_shot_list
                    else []
                ),
            )
            verification = verify_compiled_apply(
                before,
                after,
                compiled,
                preserve_shot_list=instruction.constraints.preserve_shot_list,
                protect_user_edits=instruction.constraints.protect_user_edits,
                expected_duration_ms=expected_duration,
                duration_tolerance_ms=tolerance,
            )
            if not verification.valid:
                undo_ok = self._undo(executor)
                restored = self._document(executor)
                issues = list(verification.issues)
                if not undo_ok:
                    issues.append("自动撤销失败，请手动检查时间线")
                return self._failure(
                    "rejected" if undo_ok else "failed",
                    "；".join(issues),
                    trace=trace,
                    issues=issues,
                    revision=restored.meta.revision,
                    undo_performed=undo_ok,
                )

        warnings = list(payload.get("warnings", []))
        interpreted_as = payload.get("interpreted_as", "")
        updated = list(payload.get("updated_item_ids", []))
        created = list(payload.get("created_item_ids", []))
        shot_keys = list(payload.get("shot_keys", []))
        trace.append(OrchestrationState.REPORTING.value)
        return {
            "status": "applied",
            "path": "deterministic",
            "message": interpreted_as,
            "interpreted_as": interpreted_as,
            "revision": after_document.meta.revision,
            "sequence_revision": after_sequence.revision,
            "created_item_ids": created,
            "updated_item_ids": updated,
            "deleted_item_ids": list(payload.get("deleted_item_ids", [])),
            "shot_keys": shot_keys,
            "applied_operations": [
                {
                    "type": instruction.intent.category,
                    "target_item_ids": [*created, *updated],
                    "target_shot_keys": shot_keys,
                    "summary": interpreted_as,
                }
            ],
            "estimated_changes": [],
            "shot_list_changed": False,
            "shot_list_diff": {
                "added": [],
                "removed": [],
                "reordered": [],
                "source_changed": [],
            },
            "deviations": [],
            "conflicts": [],
            "warnings": warnings,
            "issues": [],
            "total_duration_ms": sequence_duration_ms(after_sequence),
            "undo_performed": False,
            "state_history": list(trace),
        }

    def _fallback_after_llm_failure(
        self,
        instruction: DetailEditInstruction,
        executor,
        *,
        dry_run: bool,
        idempotency_key: str | None,
        errors: list[str],
        fast_message: str,
        trace: list[str],
    ) -> dict[str, Any]:
        """One more deterministic attempt before giving up.

        The deterministic subset already ran once; retrying it after a model
        failure is the only safe degradation path. If it still cannot express
        the instruction, return ``unsupported`` with the model errors as
        warnings — never a guessed edit.
        """

        trace.append(OrchestrationState.FALLBACK.value)
        document = self._document(executor)
        if not document.sequences:
            return self._failure("failed", "工程没有序列", trace=trace)
        sequence = document.sequences[0]
        response = executor.execute(
            "apply_detail_instruction",
            {
                "instruction": instruction.model_dump(mode="json"),
                "dry_run": True,
                "expected_revision": sequence.revision,
            },
        )
        decision, payload = _classify_fast(response)
        if decision == "conflict":
            return self._from_fast_failure(
                instruction, response, "conflict", trace
            )
        if decision == "rejected":
            return self._from_fast_failure(
                instruction, response, "rejected", trace
            )
        if decision == "done":
            if dry_run:
                result = self._fast_dry_run_payload(
                    instruction, payload or {}, trace
                )
                result["path"] = "fallback"
                result["warnings"] = [
                    *list(result.get("warnings", [])),
                    *errors,
                ]
                return result
            result = self._apply_deterministic(
                instruction,
                executor,
                idempotency_key=idempotency_key,
                trace=trace,
            )
            if result.get("status") == "applied":
                result["path"] = "fallback"
            warnings = list(result.get("warnings", []))
            warnings.extend(error for error in errors if error not in warnings)
            result["warnings"] = warnings
            return result

        message = (
            (payload or {}).get("message")
            or fast_message
            or "确定性 fallback 无法执行该指令"
        )
        if errors:
            message = f"{message}（模型解释失败：{errors[-1]}）"
        return self._failure(
            "unsupported", message, trace=trace, warnings=list(errors)
        )

    def _fast_user_edit_conflict(
        self, instruction: DetailEditInstruction, document
    ) -> str | None:
        if not instruction.constraints.protect_user_edits:
            return None
        kinds = _fast_path_item_kinds(instruction.intent.category)
        if kinds is None:
            return None
        scope = resolve_instruction_scope(instruction, document=document)
        if scope is None:
            return None
        scoped_ids, _shot_keys = scope
        edited: list[str] = []
        for sequence in document.sequences:
            for track in sequence.tracks:
                if kinds == "text" and track.type != "subtitle":
                    continue
                if kinds == "video_clip" and track.type != "video":
                    continue
                for item in track.items:
                    if item.id not in scoped_ids:
                        continue
                    if kinds == "video_clip" and item.kind != "clip":
                        continue
                    if (
                        item.provenance.updated_by == "user"
                        or item.provenance.created_by == "user"
                    ):
                        edited.append(item.id)
        if not edited:
            return None
        return "目标片段有用户修改，未执行：" + ", ".join(sorted(edited))

    def _fast_dry_run_payload(
        self,
        instruction: DetailEditInstruction,
        payload: dict[str, Any],
        trace: list[str],
    ) -> dict[str, Any]:
        interpreted_as = payload.get("interpreted_as", "")
        return {
            "status": "dry_run",
            "path": "deterministic",
            "valid": bool(payload.get("valid", True)),
            "issues": list(payload.get("issues", [])),
            "warnings": list(payload.get("warnings", [])),
            "interpreted_as": interpreted_as,
            "estimated_changes": [
                {
                    "interpreted_as": interpreted_as,
                    "status": "dry_run",
                    "updated_item_ids": list(
                        payload.get("updated_item_ids", [])
                    ),
                    "created_item_ids": list(
                        payload.get("created_item_ids", [])
                    ),
                }
            ],
            "conflicts": [],
            "revision": payload.get("revision", 0),
            "sequence_revision": payload.get("sequence_revision"),
            "shot_keys": list(payload.get("shot_keys", [])),
            "total_duration_ms": payload.get("total_duration_ms", 0),
            "state_history": list(trace),
            "created_item_ids": list(payload.get("created_item_ids", [])),
            "updated_item_ids": list(payload.get("updated_item_ids", [])),
            "deleted_item_ids": [],
            "applied_operations": [],
            "shot_list_changed": False,
            "shot_list_diff": {},
            "deviations": [],
            "issues": list(payload.get("issues", [])),
        }

    # -- LLM path helpers -------------------------------------------------

    def _compile(
        self,
        plan: EditPlan,
        instruction: DetailEditInstruction,
        document,
    ) -> CompiledPlan:
        return compile_edit_plan(
            plan,
            document=document,
            instruction=instruction,
            protect_user_edits=instruction.constraints.protect_user_edits,
            allow_user_edit_overwrite=False,
            preserve_shot_list=instruction.constraints.preserve_shot_list,
            max_operations=self.max_operations,
            max_affected_items=self.max_affected_items,
        )

    def _apply_llm(
        self,
        plan: EditPlan,
        instruction: DetailEditInstruction,
        executor,
        *,
        idempotency_key: str | None,
    ) -> tuple[
        CompiledPlan | None, dict[str, Any] | None, TimelineSnapshot | None
    ]:
        compiled: CompiledPlan | None = None
        response: dict[str, Any] | None = None
        before: TimelineSnapshot | None = None
        for attempt in range(self.max_transaction_retries + 1):
            document = self._document(executor)
            sequence = document.sequences[0]
            try:
                compiled = self._compile(plan, instruction, document)
            except EditPlanCompileError:
                # A target disappeared after the revision moved; the caller
                # reports a conflict rather than retrying the stale plan.
                return None, None, None
            before = capture_snapshot(document, sequence.id)
            response = executor.execute(
                "edit_items",
                {
                    "operations": self._operations(compiled),
                    "expected_revision": sequence.revision,
                    "idempotency_key": idempotency_key,
                },
            )
            if response.get("ok"):
                return compiled, response, before
            code = (response.get("error") or {}).get("code")
            if (
                code in _RETRYABLE_TRANSACTION_CODES
                and attempt < self.max_transaction_retries
            ):
                continue
            return compiled, response, before
        return compiled, response, before

    def _llm_dry_run_payload(
        self,
        plan: EditPlan,
        compiled: CompiledPlan,
        dry_result: dict[str, Any],
        before: TimelineSnapshot,
        trace: list[str],
    ) -> dict[str, Any]:
        warnings = list(compiled.warnings) + list(
            dry_result.get("warnings", [])
        )
        return {
            "status": "dry_run",
            "path": "llm",
            "valid": True,
            "issues": [],
            "warnings": warnings,
            "interpreted_as": plan.summary,
            "estimated_changes": [
                {
                    "op": operation.type,
                    "summary": operation.summary,
                    "target_item_ids": list(operation.target_item_ids),
                    "target_shot_keys": list(operation.target_shot_keys),
                }
                for operation in compiled.applied
            ],
            "conflicts": [],
            "revision": before.meta_revision,
            "sequence_revision": before.sequence_revision,
            "shot_keys": list(compiled.affected_shot_keys),
            "total_duration_ms": before.duration_ms,
            "state_history": list(trace),
            "created_item_ids": [],
            "updated_item_ids": [],
            "deleted_item_ids": [],
            "applied_operations": [],
            "shot_list_changed": False,
            "shot_list_diff": {},
            "deviations": [],
        }

    def _from_plan_outcome(
        self,
        plan: EditPlan,
        trace: list[str],
        fallback_message: str,
    ) -> dict[str, Any]:
        if plan.outcome == EditPlanOutcome.NEEDS_CLARIFICATION:
            return self._failure(
                "needs_clarification",
                plan.clarification_question or plan.summary,
                trace=trace,
            )
        if plan.outcome == EditPlanOutcome.UNSUPPORTED:
            message = plan.summary or fallback_message or "当前能力不支持该指令"
            if plan.missing_capabilities:
                message += "（缺少：" + ", ".join(plan.missing_capabilities) + "）"
            return self._failure(
                "unsupported",
                message,
                trace=trace,
                warnings=list(plan.missing_capabilities),
            )
        return self._failure("conflict", plan.summary or "指令与应用状态冲突", trace=trace)

    # -- shared helpers ---------------------------------------------------

    def _expected_duration(
        self, instruction: DetailEditInstruction, before: TimelineSnapshot
    ) -> tuple[int | None, int]:
        expected: int | None = None
        tolerance = 0
        if instruction.constraints.preserve_total_duration:
            expected = before.duration_ms
        for check in instruction.acceptance:
            if check.check in {"total_duration_unchanged", "expected_duration"}:
                if check.target_ms is not None:
                    expected = check.target_ms
                elif expected is None:
                    expected = before.duration_ms
                if check.tolerance_ms is not None:
                    tolerance = check.tolerance_ms
        return expected, tolerance

    def _undo(self, executor) -> bool:
        try:
            with executor.editing_service.write_as("agent"):
                executor.editing_service.undo(
                    executor.db, executor.project
                )
            return True
        except Exception:  # noqa: BLE001 - best-effort compensating action
            return False

    def _document(self, executor):
        return executor.editing_service.ensure_document(
            executor.db, executor.project
        ).document

    def _operations(self, compiled: CompiledPlan) -> list[dict[str, Any]]:
        return [
            operation.model_dump(mode="json")
            for operation in compiled.operations
        ]

    def _from_fast_failure(
        self,
        instruction: DetailEditInstruction,
        response: dict[str, Any],
        status: str,
        trace: list[str],
    ) -> dict[str, Any]:
        error = response.get("error") or {}
        issues = list(error.get("issues", []))
        message = error.get("message") or (response.get("result") or {}).get(
            "message", ""
        )
        return self._failure(
            status, message or "确定性执行被拒绝", trace=trace, issues=issues
        )

    def _failure(
        self,
        status: str,
        message: str,
        *,
        trace: list[str],
        issues: list[str] | None = None,
        warnings: list[str] | None = None,
        revision: int = 0,
        undo_performed: bool = False,
    ) -> dict[str, Any]:
        return {
            "status": status,
            "path": "",
            "message": message,
            "interpreted_as": message,
            "revision": revision,
            "sequence_revision": None,
            "created_item_ids": [],
            "updated_item_ids": [],
            "deleted_item_ids": [],
            "shot_keys": [],
            "applied_operations": [],
            "estimated_changes": [],
            "shot_list_changed": False,
            "shot_list_diff": {},
            "deviations": [],
            "conflicts": [message] if status == "conflict" else [],
            "warnings": list(warnings or []),
            "issues": list(issues or []),
            "total_duration_ms": 0,
            "undo_performed": undo_performed,
            "state_history": list(trace),
        }


def _director_binding(document) -> dict[str, Any]:
    binding = (
        document.extensions.get("director")
        if document.extensions
        else None
    )
    return binding if isinstance(binding, dict) else {}


def _user_edited_agent_items(document) -> list[str]:
    """Agent-created items the user has since edited.

    A full re-cut replaces agent-created content, so any user edit to it must
    stop the re-cut instead of being silently overwritten. User-created items
    are kept and validated separately.
    """

    edited: list[str] = []
    for sequence in document.sequences:
        for track in sequence.tracks:
            for item in track.items:
                provenance = item.provenance
                if (
                    provenance.updated_by == "user"
                    and provenance.created_by != "user"
                ):
                    edited.append(item.id)
    return edited


def _shot_source_signature(snapshot: TimelineSnapshot, shot_key: str):
    return sorted(
        (
            item.asset_id,
            item.source_in_ms,
            item.source_out_ms,
            item.speed,
        )
        for item in snapshot.items
        if item.shot_key == shot_key and item.kind == "clip"
    )


def _shot_list_diff(
    before: TimelineSnapshot,
    after: TimelineSnapshot,
    old_order: list[str],
    new_order: list[str],
) -> dict[str, list[str]]:
    old_set = set(old_order)
    new_set = set(new_order)
    added = [key for key in new_order if key not in old_set]
    removed = [key for key in old_order if key not in new_set]
    common_old = [key for key in old_order if key in new_set]
    common_new = [key for key in new_order if key in old_set]
    reordered = [
        key
        for index, key in enumerate(common_old)
        if common_new[index] != key
    ]
    source_changed = [
        key
        for key in common_old
        if _shot_source_signature(before, key)
        != _shot_source_signature(after, key)
    ]
    return {
        "added": added,
        "removed": removed,
        "reordered": reordered,
        "source_changed": source_changed,
    }


def _user_item_issues(
    before: TimelineSnapshot, after: TimelineSnapshot
) -> list[str]:
    """User-created items must survive a re-cut unchanged (ignoring linking)."""

    after_by_id = {item.id: item for item in after.items}
    issues: list[str] = []
    for old in before.items:
        if old.created_by != "user":
            continue
        new = after_by_id.get(old.id)
        if new is None:
            issues.append(f"用户片段 {old.id} 在重剪后丢失")
            continue
        old_signature = (
            old.kind,
            old.track_id,
            old.start_ms,
            old.end_ms,
            old.asset_id,
            old.source_in_ms,
            old.source_out_ms,
            old.text_content,
            old.style_id,
            tuple(old.effect_types),
        )
        new_signature = (
            new.kind,
            new.track_id,
            new.start_ms,
            new.end_ms,
            new.asset_id,
            new.source_in_ms,
            new.source_out_ms,
            new.text_content,
            new.style_id,
            tuple(new.effect_types),
        )
        if old_signature != new_signature:
            issues.append(f"用户片段 {old.id} 被重剪修改")
    return issues


def _classify_fast(
    response: dict[str, Any],
) -> tuple[str, dict[str, Any] | None]:
    if not response.get("ok"):
        code = (response.get("error") or {}).get("code")
        if code in _FAST_CONFLICT_CODES:
            return "conflict", None
        if code in _FAST_FALLBACK_CODES:
            return "fallback", None
        if code in _FAST_REJECTED_CODES:
            return "rejected", None
        return "error", None

    result = response.get("result") or {}
    status = result.get("status")
    if status in {"applied", "dry_run"}:
        if result.get("valid") is False:
            return "fallback", result
        return "done", result
    if status == "conflict":
        return "conflict", result
    return "fallback", result


def _map_tool_error(response: dict[str, Any]) -> tuple[str, str, list[str]]:
    error = response.get("error") or {}
    code = error.get("code", "EDITING_ERROR")
    message = error.get("message") or "工具执行失败"
    issues = list(error.get("issues", []))
    if code in {
        "REVISION_CONFLICT",
        "PROJECT_BUSY",
        "LOCKED",
        "USER_EDIT_PROTECTED",
        "TIMELINE_NOT_EMPTY",
    }:
        return "conflict", message, issues
    if code in {"NOT_FOUND", "SHOT_NOT_BOUND"}:
        return "needs_clarification", message, issues
    if code in {
        "UNSUPPORTED_CAPABILITY",
        "TOOL_NOT_FOUND",
    }:
        return "unsupported", message, issues
    if code in {
        "INVALID_ARGUMENTS",
        "VALIDATION_FAILED",
        "ITEM_OVERLAP",
        "TIME_RANGE_INVALID",
        "SOURCE_RANGE_INVALID",
        "TRANSITION_INVALID",
    }:
        return "rejected", message, issues
    return "failed", message, issues


def _fast_path_item_kinds(category: str) -> str | None:
    if category in {"subtitle", "subtitle_text", "subtitle_style", "text_overlay"}:
        return "text"
    if category in {"color", "color_grade", "style"}:
        return "video_clip"
    return None


__all__ = [
    "DetailRunResult",
    "EditingAgentOrchestrator",
    "OrchestrationRunResult",
]