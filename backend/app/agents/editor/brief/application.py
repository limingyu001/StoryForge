"""Apply one confirmed brief-mode proposal atomically.

One proposal becomes:

* one compile;
* one in-memory dry-run candidate;
* one ``execute_transaction`` write (one revision, one undo entry);
* one before/after acceptance pass;
* an automatic undo when acceptance fails.

Legacy artifacts keep using ``EditingAgentService.apply``; this module is only
called after the user confirms a brief-mode proposal.

Design reference: ``docs/editing-agent-agentic-redesign.md`` §6.5.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from app.agents.editor.brief.acceptance import (
    AcceptanceResult,
    evaluate_acceptance,
)
from app.agents.editor.brief.candidate import build_candidate
from app.agents.editor.brief.compiler import (
    CompiledProposal,
    ProposalCompileError,
    build_segment_resolver,
    compile_edit_proposal,
)
from app.agents.editor.brief.contracts import EditProposal, StorylineBrief
from app.core.exceptions import (
    EditingEffectUnsupportedError,
    EditingError,
    EditingItemOverlapError,
    EditingKeyframesNotSupportedError,
    EditingLinkedGroupInvalidError,
    EditingNotFoundError,
    EditingProjectBusyError,
    EditingRevisionConflictError,
    EditingSequenceLockedError,
    EditingSourceRangeError,
    EditingTimeRangeError,
    EditingTrackLockedError,
    EditingTransitionInvalidCutError,
    EditingValidationError,
)
from app.schemas.editing import TransactionRequest

ApplyStatus = Literal[
    "applied",
    "dry_run",
    "rejected",
    "conflict",
    "needs_clarification",
    "unsupported",
    "failed",
]

_CONFLICT_ERRORS = (
    EditingRevisionConflictError,
    EditingProjectBusyError,
    EditingSequenceLockedError,
    EditingTrackLockedError,
)
_UNSUPPORTED_ERRORS = (
    EditingEffectUnsupportedError,
    EditingKeyframesNotSupportedError,
)
_REJECTED_ERRORS = (
    EditingValidationError,
    EditingItemOverlapError,
    EditingSourceRangeError,
    EditingTimeRangeError,
    EditingTransitionInvalidCutError,
    EditingLinkedGroupInvalidError,
)


@dataclass
class BriefApplyResult:
    status: ApplyStatus
    proposal_id: str
    message: str = ""
    revision: int = 0
    sequence_revision: int | None = None
    created_item_ids: list[str] = field(default_factory=list)
    updated_item_ids: list[str] = field(default_factory=list)
    deleted_item_ids: list[str] = field(default_factory=list)
    candidate_id: str | None = None
    acceptance: dict[str, Any] = field(default_factory=dict)
    compiled: dict[str, Any] = field(default_factory=dict)
    applied_operations: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    undo_performed: bool = False
    idempotent_replay: bool = False
    total_duration_ms: int = 0

    @property
    def ok(self) -> bool:
        return self.status in {"applied", "dry_run"}

    def payload(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "proposal_id": self.proposal_id,
            "message": self.message,
            "revision": self.revision,
            "sequence_revision": self.sequence_revision,
            "created_item_ids": list(self.created_item_ids),
            "updated_item_ids": list(self.updated_item_ids),
            "deleted_item_ids": list(self.deleted_item_ids),
            "candidate_id": self.candidate_id,
            "acceptance": dict(self.acceptance),
            "compiled": dict(self.compiled),
            "applied_operations": list(self.applied_operations),
            "warnings": list(self.warnings),
            "issues": list(self.issues),
            "undo_performed": self.undo_performed,
            "idempotent_replay": self.idempotent_replay,
            "total_duration_ms": self.total_duration_ms,
        }


def apply_edit_proposal(
    *,
    editing_service,
    db,
    project,
    proposal: EditProposal,
    brief: StorylineBrief | None = None,
    resolve_segment=None,
    dry_run: bool = False,
    protect_user_edits: bool = True,
    allow_user_edit_overwrite: bool = False,
    strict_duplicates: bool = False,
    max_operations: int = 200,
    max_affected_items: int = 150,
    idempotency_key: str | None = None,
) -> BriefApplyResult:
    if proposal.project_id != project.id:
        return BriefApplyResult(
            status="rejected",
            proposal_id=proposal.proposal_id,
            message="提案不属于当前项目",
            issues=["提案不属于当前项目"],
        )

    loaded = editing_service.ensure_document(db, project)
    document = loaded.document
    sequence = document.sequences[0] if document.sequences else None
    if sequence is None:
        return BriefApplyResult(
            status="failed",
            proposal_id=proposal.proposal_id,
            message="工程没有序列",
            issues=["工程没有序列"],
        )

    key = idempotency_key or f"brief:{proposal.proposal_id}"
    if not dry_run:
        replay = editing_service.idempotency.lookup(project.id, key)
        # Only replay while the recorded write is still the current state.
        # An undo after failed acceptance (or any later edit) moves the
        # revision; retrying then must recompile against the new timeline.
        if (
            replay is not None
            and int(replay.get("revision") or -1) == document.meta.revision
        ):
            stored = replay.get("result") or {}
            return BriefApplyResult(
                status="applied",
                proposal_id=proposal.proposal_id,
                message="重放已应用的剪辑提案",
                revision=document.meta.revision,
                sequence_revision=sequence.revision,
                created_item_ids=list(stored.get("created_item_ids", [])),
                updated_item_ids=list(stored.get("updated_item_ids", [])),
                deleted_item_ids=list(stored.get("deleted_item_ids", [])),
                idempotent_replay=True,
                total_duration_ms=_sequence_duration(sequence),
            )

    if (
        proposal.base_editing_revision
        and proposal.base_editing_revision != document.meta.revision
    ):
        return BriefApplyResult(
            status="conflict",
            proposal_id=proposal.proposal_id,
            message="时间线基线已变化，请重新生成提案",
            revision=document.meta.revision,
            sequence_revision=sequence.revision,
            issues=[
                f"expected {proposal.base_editing_revision}, "
                f"current {document.meta.revision}"
            ],
        )
    if (
        proposal.base_sequence_revision
        and proposal.base_sequence_revision != sequence.revision
    ):
        return BriefApplyResult(
            status="conflict",
            proposal_id=proposal.proposal_id,
            message="序列版本已变化，请重新生成提案",
            revision=document.meta.revision,
            sequence_revision=sequence.revision,
            issues=[
                f"expected {proposal.base_sequence_revision}, "
                f"current {sequence.revision}"
            ],
        )

    resolver = resolve_segment or build_segment_resolver(db, project.id)
    protect = protect_user_edits and not allow_user_edit_overwrite
    try:
        compiled = compile_edit_proposal(
            proposal,
            document=document,
            sequence=sequence,
            resolve_segment=resolver,
            protect_user_edits=protect,
            max_operations=max_operations,
            max_affected_items=max_affected_items,
        )
    except ProposalCompileError as exc:
        status = (
            exc.outcome
            if exc.outcome in {"needs_clarification", "unsupported", "conflict"}
            else "rejected"
        )
        return BriefApplyResult(
            status=status,
            proposal_id=proposal.proposal_id,
            message="；".join(exc.issues),
            revision=document.meta.revision,
            sequence_revision=sequence.revision,
            issues=list(exc.issues),
            warnings=list(exc.missing_capabilities),
        )

    candidate = build_candidate(
        editing_service,
        db,
        project,
        sequence_id=sequence.id,
        compiled=compiled,
        expected_revision=sequence.revision,
    )
    if not candidate.valid:
        return BriefApplyResult(
            status="rejected",
            proposal_id=proposal.proposal_id,
            message="候选时间线校验失败",
            revision=document.meta.revision,
            sequence_revision=sequence.revision,
            issues=list(candidate.issues),
            warnings=list(candidate.warnings),
            compiled=candidate.summary,
            candidate_id=candidate.candidate_id,
        )

    if dry_run:
        return BriefApplyResult(
            status="dry_run",
            proposal_id=proposal.proposal_id,
            message="提案 dry-run 通过",
            revision=document.meta.revision,
            sequence_revision=sequence.revision,
            candidate_id=candidate.candidate_id,
            warnings=list(compiled.warnings) + list(candidate.warnings),
            compiled=candidate.summary,
            applied_operations=_applied_operations(compiled),
            total_duration_ms=_sequence_duration(sequence),
        )

    request = TransactionRequest(
        operations=compiled.operations,
        sequence_id=sequence.id,
        expected_revision=sequence.revision,
        idempotency_key=key,
    )
    try:
        with editing_service.write_as("agent"):
            result = editing_service.execute_transaction(db, project, request)
    except EditingError as exc:
        return _error_result(proposal, document, sequence, exc)

    after = editing_service.ensure_document(db, project).document
    after_sequence = after.sequences[0] if after.sequences else sequence
    if result.idempotent_replay:
        # ``execute_transaction`` already recognized the key before applying
        # anything. Do not compile/verify a replay against a moved timeline.
        return BriefApplyResult(
            status="applied",
            proposal_id=proposal.proposal_id,
            message="重放已应用的剪辑提案",
            revision=after.meta.revision,
            sequence_revision=after_sequence.revision,
            created_item_ids=[item.id for item in result.created_items],
            updated_item_ids=[item.id for item in result.updated_items],
            deleted_item_ids=list(result.deleted_item_ids),
            candidate_id=candidate.candidate_id,
            compiled=candidate.summary,
            applied_operations=_applied_operations(compiled),
            warnings=list(result.warnings),
            idempotent_replay=True,
            total_duration_ms=_sequence_duration(after_sequence),
        )
    acceptance: AcceptanceResult = evaluate_acceptance(
        brief=brief or _brief_for_acceptance(proposal),
        proposal=proposal,
        compiled=compiled,
        before_document=document,
        after_document=after,
        sequence_id=after_sequence.id,
        strict_duplicates=strict_duplicates,
        protect_user_edits=protect,
    )
    warnings = _dedupe(
        [
            *compiled.warnings,
            *result.warnings,
            *acceptance.warnings,
        ]
    )

    if not acceptance.valid:
        undo_ok = _undo(editing_service, db, project)
        if undo_ok:
            # The compensating undo removed the write; do not let the
            # idempotency ledger replay a result that no longer exists.
            editing_service.idempotency.delete(project.id, key)
        restored = editing_service.ensure_document(db, project).document
        restored_sequence = (
            restored.sequences[0] if restored.sequences else None
        )
        return BriefApplyResult(
            status="rejected" if undo_ok else "failed",
            proposal_id=proposal.proposal_id,
            message="验收失败，已回滚" if undo_ok else "验收失败且回滚失败",
            revision=restored.meta.revision,
            sequence_revision=(
                restored_sequence.revision if restored_sequence else None
            ),
            candidate_id=candidate.candidate_id,
            acceptance=acceptance.payload(),
            compiled=compiled.summary(),
            applied_operations=_applied_operations(compiled),
            warnings=warnings,
            issues=list(acceptance.issues),
            undo_performed=undo_ok,
        )

    return BriefApplyResult(
        status="applied",
        proposal_id=proposal.proposal_id,
        message=proposal.summary or "剪辑提案已应用",
        revision=after.meta.revision,
        sequence_revision=after_sequence.revision,
        created_item_ids=[item.id for item in result.created_items],
        updated_item_ids=[item.id for item in result.updated_items],
        deleted_item_ids=list(result.deleted_item_ids),
        candidate_id=candidate.candidate_id,
        acceptance=acceptance.payload(),
        compiled=compiled.summary(),
        applied_operations=_applied_operations(compiled),
        warnings=warnings,
        idempotent_replay=result.idempotent_replay,
        total_duration_ms=_sequence_duration(after_sequence),
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _brief_for_acceptance(proposal: EditProposal) -> StorylineBrief:
    """Fallback when the caller has only the proposal.

    Callers that have the real brief must pass it so beat coverage,
    must-keep/avoid, locked media and target duration are enforced.
    """

    return StorylineBrief(
        brief_id=proposal.brief_id,
        session_id=proposal.session_id,
        project_id=proposal.project_id,
        base_editing_revision=proposal.base_editing_revision,
    )


def _error_result(
    proposal: EditProposal,
    document,
    sequence,
    exc: EditingError,
) -> BriefApplyResult:
    if isinstance(exc, _CONFLICT_ERRORS):
        status: ApplyStatus = "conflict"
    elif isinstance(exc, _UNSUPPORTED_ERRORS):
        status = "unsupported"
    elif isinstance(exc, _REJECTED_ERRORS):
        status = "rejected"
    elif isinstance(exc, EditingNotFoundError):
        status = "needs_clarification"
    else:
        status = "failed"
    issues = list(getattr(exc, "issues", []) or [exc.message])
    return BriefApplyResult(
        status=status,
        proposal_id=proposal.proposal_id,
        message=exc.message,
        revision=document.meta.revision,
        sequence_revision=sequence.revision,
        issues=issues,
    )


def _undo(editing_service, db, project) -> bool:
    try:
        with editing_service.write_as("agent"):
            editing_service.undo(db, project)
        return True
    except Exception:  # noqa: BLE001 - compensating action
        return False


def _applied_operations(compiled: CompiledProposal) -> list[dict[str, Any]]:
    return [
        {
            "type": entry.type,
            "target_item_ids": list(entry.target_item_ids),
            "target_beat_ids": list(entry.target_beat_ids),
            "summary": entry.summary,
        }
        for entry in compiled.applied
    ]


def _sequence_duration(sequence) -> int:
    from app.editing.schema import sequence_duration_ms

    return sequence_duration_ms(sequence)


def _dedupe(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            result.append(value)
    return result


__all__ = [
    "ApplyStatus",
    "BriefApplyResult",
    "apply_edit_proposal",
]