"""Internal orchestration states and their one-to-one report mapping.

``ApplyStatus`` stays the seven public values. Control states such as
``awaiting_confirmation`` and ``cancelled`` are internal: they produce no
``ApplyReport`` and are persisted on the artifact instead.
"""

from __future__ import annotations

from enum import Enum


class OrchestrationState(str, Enum):
    RECEIVING = "receiving"
    LOADING_CONTEXT = "loading_context"
    ROUTING = "routing"
    FIRST_CUT_CHECK = "first_cut_check"
    FIRST_CUT_PLAN = "first_cut_plan"
    FIRST_CUT_DRY_RUN = "first_cut_dry_run"
    FIRST_CUT_APPLY = "first_cut_apply"
    RECUT_CHECK = "recut_check"
    RECUT_DRY_RUN = "recut_dry_run"
    RECUT_APPLY = "recut_apply"
    DETAIL_RESOLVING = "detail_resolving"
    DETERMINISTIC_FAST_PATH = "deterministic_fast_path"
    DETAIL_INTERPRETING = "detail_interpreting"
    DETAIL_REPAIR = "detail_repair"
    FALLBACK = "fallback"
    DETAIL_COMPILED = "detail_compiled"
    DETAIL_VALIDATING = "detail_validating"
    DETAIL_DRY_RUN = "detail_dry_run"
    APPLYING = "applying"
    VERIFYING = "verifying"
    REPORTING = "reporting"
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    CANCELLED = "cancelled"
    APPLIED = "applied"
    APPLIED_WITH_WARNINGS = "applied_with_warnings"
    REJECTED = "rejected"
    UNSUPPORTED = "unsupported"
    NEEDS_CLARIFICATION = "needs_clarification"
    CONFLICT = "conflict"
    FAILED = "failed"


APPLY_STATUS_BY_STATE: dict[OrchestrationState, str | None] = {
    OrchestrationState.APPLIED: "applied",
    OrchestrationState.APPLIED_WITH_WARNINGS: "applied",
    OrchestrationState.REJECTED: "rejected",
    OrchestrationState.UNSUPPORTED: "unsupported",
    OrchestrationState.NEEDS_CLARIFICATION: "needs_clarification",
    OrchestrationState.CONFLICT: "conflict",
    OrchestrationState.FAILED: "failed",
    # Control states persist on the artifact but never produce an ApplyStatus.
    OrchestrationState.AWAITING_CONFIRMATION: None,
    OrchestrationState.CANCELLED: None,
}

ARTIFACT_STATUS_BY_STATE: dict[OrchestrationState, str] = {
    OrchestrationState.APPLIED: "applied",
    OrchestrationState.APPLIED_WITH_WARNINGS: "applied",
    OrchestrationState.REJECTED: "rejected",
    OrchestrationState.UNSUPPORTED: "unsupported",
    OrchestrationState.NEEDS_CLARIFICATION: "needs_clarification",
    OrchestrationState.CONFLICT: "conflict",
    OrchestrationState.FAILED: "failed",
    OrchestrationState.AWAITING_CONFIRMATION: "awaiting_confirm",
    OrchestrationState.CANCELLED: "cancelled",
}


def apply_status_for(state: OrchestrationState) -> str | None:
    return APPLY_STATUS_BY_STATE.get(state)


def artifact_status_for(state: OrchestrationState) -> str | None:
    return ARTIFACT_STATUS_BY_STATE.get(state)


__all__ = [
    "APPLY_STATUS_BY_STATE",
    "ARTIFACT_STATUS_BY_STATE",
    "OrchestrationState",
    "apply_status_for",
    "artifact_status_for",
]