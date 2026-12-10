"""In-memory candidate timelines for brief-mode proposals.

A candidate is built by dry-running a compiled proposal through the normal
transaction engine. It never bumps a revision, never writes a version and never
creates an undo entry. The agent can read it back before asking the user to
confirm. Handles are short-lived and process-local on purpose; the real
timeline is the only durable artifact.

Design reference: ``docs/editing-agent-agentic-redesign.md`` §6.3.
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from app.agents.editor.brief.agent_loop import ProposalCheck
from app.agents.editor.brief.acceptance import evaluate_acceptance
from app.agents.editor.brief.compiler import (
    CompiledProposal,
    ProposalCompileError,
    compile_edit_proposal,
)
from app.agents.editor.brief.contracts import StorylineBrief
from app.core.exceptions import EditingError
from app.editing.projection import (
    build_item_read,
    build_timeline_page,
    find_sequence,
)
from app.schemas.editing import TransactionRequest


@dataclass
class Candidate:
    candidate_id: str
    document: Any
    sequence_id: str
    warnings: list[str] = field(default_factory=list)
    created_at: float = field(default_factory=time.monotonic)
    expires_at: float = 0.0


class CandidateStore:
    def __init__(self, *, ttl_seconds: float = 300.0, max_entries: int = 32) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._lock = threading.Lock()
        self._items: dict[str, Candidate] = {}

    def put(
        self,
        document,
        *,
        sequence_id: str,
        warnings: list[str] | None = None,
    ) -> str:
        now = time.monotonic()
        with self._lock:
            self._purge_locked(now)
            if len(self._items) >= self.max_entries:
                oldest = min(
                    self._items.values(), key=lambda item: item.created_at
                )
                self._items.pop(oldest.candidate_id, None)
            candidate_id = f"cand_{uuid.uuid4().hex[:12]}"
            self._items[candidate_id] = Candidate(
                candidate_id=candidate_id,
                document=document,
                sequence_id=sequence_id,
                warnings=list(warnings or []),
                created_at=now,
                expires_at=now + self.ttl_seconds,
            )
            return candidate_id

    def get(self, candidate_id: str) -> Candidate | None:
        now = time.monotonic()
        with self._lock:
            self._purge_locked(now)
            return self._items.get(candidate_id)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def _purge_locked(self, now: float) -> None:
        expired = [
            key for key, item in self._items.items() if item.expires_at <= now
        ]
        for key in expired:
            self._items.pop(key, None)


candidate_store = CandidateStore()


@dataclass
class CandidateResult:
    valid: bool
    issues: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    candidate_id: str | None = None
    summary: dict[str, Any] = field(default_factory=dict)
    # The in-memory candidate document. Used by the proposal checker to run
    # acceptance before the user ever sees the proposal.
    document: Any | None = None


def build_candidate(
    editing_service,
    db,
    project,
    *,
    sequence_id: str,
    compiled: CompiledProposal,
    expected_revision: int,
    store: CandidateStore | None = None,
) -> CandidateResult:
    """Dry-run one compiled proposal and keep the candidate in memory."""

    request = TransactionRequest(
        operations=compiled.operations,
        dry_run=True,
        sequence_id=sequence_id,
        expected_revision=expected_revision,
    )
    try:
        result = editing_service.execute_transaction(db, project, request)
    except EditingError as exc:
        return CandidateResult(
            valid=False,
            issues=list(getattr(exc, "issues", []) or [exc.message]),
            warnings=[],
            summary=compiled.summary(),
        )

    issues = list(result.payload.get("issues", []))
    warnings = list(result.warnings)
    valid = bool(result.payload.get("valid", False))
    candidate_id = None
    if valid:
        candidate_id = (store or candidate_store).put(
            result.document,
            sequence_id=sequence_id,
            warnings=warnings,
        )
    return CandidateResult(
        valid=valid,
        issues=issues,
        warnings=warnings,
        candidate_id=candidate_id,
        summary=compiled.summary(),
        document=result.document,
    )


def make_proposal_checker(
    *,
    editing_service,
    db,
    project,
    brief: StorylineBrief | None = None,
    protect_user_edits: bool = True,
    max_operations: int = 200,
    max_affected_items: int = 150,
    store: CandidateStore | None = None,
    resolve_segment=None,
    strict_duplicates: bool = False,
):
    """Build the ``ProposalChecker`` the agent loop calls for each proposal."""

    def resolve_segment_dynamic(segment_id: str):
        if resolve_segment is not None:
            return resolve_segment(segment_id)
        from app.agents.editor.brief.compiler import build_segment_resolver

        return build_segment_resolver(db, project.id)(segment_id)

    def check(proposal, observations) -> ProposalCheck:
        loaded = editing_service.ensure_document(db, project)
        document = loaded.document
        sequence = (
            document.sequences[0] if document.sequences else None
        )
        if sequence is None:
            return ProposalCheck(ok=False, issues=["工程没有序列"])
        try:
            compiled = compile_edit_proposal(
                proposal,
                document=document,
                sequence=sequence,
                resolve_segment=resolve_segment_dynamic,
                protect_user_edits=protect_user_edits,
                max_operations=max_operations,
                max_affected_items=max_affected_items,
            )
        except ProposalCompileError as exc:
            return ProposalCheck(
                ok=False,
                issues=list(exc.issues),
                warnings=[],
                payload={
                    "outcome": exc.outcome,
                    "missing_capabilities": list(exc.missing_capabilities),
                },
            )

        result = build_candidate(
            editing_service,
            db,
            project,
            sequence_id=sequence.id,
            compiled=compiled,
            expected_revision=sequence.revision,
            store=store,
        )
        payload = {
            "candidate_id": result.candidate_id,
            "compiled": result.summary,
            "issues": list(result.issues),
        }
        if not result.valid:
            return ProposalCheck(
                ok=False,
                issues=result.issues or ["候选时间线校验失败"],
                warnings=result.warnings,
                payload=payload,
            )

        # Run the brief's acceptance checks against the candidate before the
        # user sees the proposal. Beat coverage / duration failures become a
        # repair hint for the agent loop instead of a post-confirm rejection.
        if brief is not None and result.document is not None:
            acceptance = evaluate_acceptance(
                brief=brief,
                proposal=proposal,
                compiled=compiled,
                before_document=document,
                after_document=result.document,
                sequence_id=sequence.id,
                strict_duplicates=strict_duplicates,
                protect_user_edits=protect_user_edits,
            )
            payload = {
                **payload,
                "acceptance": acceptance.payload(),
            }
            if not acceptance.valid:
                return ProposalCheck(
                    ok=False,
                    issues=list(acceptance.issues),
                    warnings=list(compiled.warnings)
                    + list(result.warnings)
                    + list(acceptance.warnings),
                    candidate_id=result.candidate_id,
                    payload=payload,
                )
            return ProposalCheck(
                ok=True,
                warnings=list(compiled.warnings)
                + list(result.warnings)
                + list(acceptance.warnings),
                candidate_id=result.candidate_id,
                payload=payload,
            )

        return ProposalCheck(
            ok=True,
            warnings=list(compiled.warnings) + list(result.warnings),
            candidate_id=result.candidate_id,
            payload=payload,
        )

    return check


# ---------------------------------------------------------------------------
# Reading a candidate (never the persisted document)
# ---------------------------------------------------------------------------


def _candidate_sequence(candidate: Candidate):
    return find_sequence(candidate.document, candidate.sequence_id)


def _shot_map(document) -> dict[str, Any]:
    binding = document.extensions.get("director") if document.extensions else None
    if not isinstance(binding, dict):
        return {}
    shot_map = binding.get("shot_map")
    return shot_map if isinstance(shot_map, dict) else {}


def _shot_key_by_item(document) -> dict[str, str]:
    reverse: dict[str, str] = {}
    for shot_key, entry in _shot_map(document).items():
        if not isinstance(entry, dict):
            continue
        for key in ("clip_item_ids", "text_item_ids", "item_ids"):
            values = entry.get(key)
            if isinstance(values, list):
                for item_id in values:
                    reverse[str(item_id)] = str(shot_key)
    return reverse


def read_candidate_timeline(
    candidate_id: str,
    *,
    start_ms: int | None = None,
    end_ms: int | None = None,
    page: int = 1,
    page_size: int = 100,
    text_preview_chars: int = 200,
    store: CandidateStore | None = None,
) -> dict[str, Any] | None:
    candidate = (store or candidate_store).get(candidate_id)
    if candidate is None:
        return None
    sequence = _candidate_sequence(candidate)
    if sequence is None:
        return None
    return build_timeline_page(
        sequence,
        start_ms=start_ms,
        end_ms=end_ms,
        page=page,
        page_size=page_size,
        text_preview_chars=text_preview_chars,
        shot_keys=_shot_key_by_item(candidate.document),
    ).model_dump(mode="json")


def read_candidate_item(
    candidate_id: str,
    item_id: str,
    *,
    store: CandidateStore | None = None,
) -> dict[str, Any] | None:
    candidate = (store or candidate_store).get(candidate_id)
    if candidate is None:
        return None
    sequence = _candidate_sequence(candidate)
    if sequence is None:
        return None
    for track in sequence.tracks:
        for item in track.items:
            if item.id != item_id:
                continue
            result = build_item_read(item).model_dump(mode="json")
            result["track_type"] = track.type
            result["track_name"] = track.name
            result["track_id"] = track.id
            result["transitions"] = [
                transition.model_dump(mode="json")
                for transition in sequence.transitions
                if transition.from_item_id == item.id
                or transition.to_item_id == item.id
            ]
            result["shot_key"] = _shot_key_by_item(candidate.document).get(
                item.id
            )
            result["created_by"] = item.provenance.created_by
            result["updated_by"] = item.provenance.updated_by
            return result
    return None


__all__ = [
    "Candidate",
    "CandidateResult",
    "CandidateStore",
    "build_candidate",
    "candidate_store",
    "make_proposal_checker",
    "read_candidate_item",
    "read_candidate_timeline",
]