"""Compile-time validation and post-apply acceptance.

``validate_compiled_plan`` runs before the dry-run; ``verify_compiled_apply``
compares the before/after snapshots and turns the compiler's expectations into
pass/fail issues. Neither writes the document.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.agents.editor.orchestration.compiler import CompiledPlan
from app.agents.editor.orchestration.contracts import EditPlan
from app.agents.editor.snapshot import (
    TimelineSnapshot,
    VerificationResult,
    verify_snapshots,
)


@dataclass
class PlanValidation:
    ok: bool = True
    issues: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def validate_compiled_plan(
    plan: EditPlan,
    compiled: CompiledPlan,
    *,
    max_affected_items: int = 150,
    max_affected_shots: int = 150,
) -> PlanValidation:
    issues: list[str] = []
    warnings: list[str] = []
    if not compiled.operations:
        issues.append("计划没有编译出任何操作")
    if len(compiled.affected_item_ids) > max_affected_items:
        issues.append(
            f"影响 {len(compiled.affected_item_ids)} 个片段，"
            f"超过上限 {max_affected_items}"
        )
    if len(compiled.affected_shot_keys) > max_affected_shots:
        issues.append(
            f"影响 {len(compiled.affected_shot_keys)} 个镜头，"
            f"超过上限 {max_affected_shots}"
        )
    if plan.needs_confirmation:
        warnings.append("计划标记为需要用户确认")
    if plan.missing_capabilities:
        warnings.append(
            "计划引用的能力：" + ", ".join(plan.missing_capabilities)
        )
    return PlanValidation(ok=not issues, issues=issues, warnings=warnings)


def verify_compiled_apply(
    before: TimelineSnapshot,
    after: TimelineSnapshot,
    compiled: CompiledPlan,
    *,
    preserve_shot_list: bool = True,
    protect_user_edits: bool = True,
    expected_duration_ms: int | None = None,
    duration_tolerance_ms: int = 0,
) -> VerificationResult:
    verification = verify_snapshots(
        before,
        after,
        expected_changes=compiled.expected_changes,
        unchanged_shot_keys=(
            compiled.unchanged_shot_keys if preserve_shot_list else []
        ),
        preserve_shot_list=preserve_shot_list,
        protect_user_edits=protect_user_edits,
        expected_duration_ms=expected_duration_ms,
        duration_tolerance_ms=duration_tolerance_ms,
    )
    if compiled.created_item_count and (
        len(verification.diff.created_item_ids) < compiled.created_item_count
    ):
        verification.issues.append(
            f"计划新增 {compiled.created_item_count} 个片段，"
            f"实际新增 {len(verification.diff.created_item_ids)} 个"
        )
        verification.valid = False
    deleted = set(verification.diff.deleted_item_ids)
    missing_deleted = [
        item_id
        for item_id in compiled.expected_deleted_item_ids
        if item_id not in deleted
    ]
    if missing_deleted:
        verification.issues.append(
            "计划删除的片段没有全部删除：" + ", ".join(missing_deleted)
        )
        verification.valid = False
    return verification


__all__ = [
    "PlanValidation",
    "validate_compiled_plan",
    "verify_compiled_apply",
]