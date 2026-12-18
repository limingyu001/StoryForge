"""Server-side agent drafts and checkpoint commits.

A draft is a full, in-process copy of ``EditingDocument``. Editor tools mutate
the copy through :class:`~app.editing.mutation_core.MutationCore`; only the
draft revision advances. A checkpoint validates the copy once, compares its base
revisions with the formal document, normalizes every object revision, writes
once and records one undo point.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any

from app.core.exceptions import (
    EditingDraftBusyError,
    EditingDraftConflictError,
    EditingDraftNotFoundError,
    EditingValidationError,
)
from app.editing.change_log import diff_documents
from app.editing.ids import new_id
from app.editing.mutation_core import MutationCore, MutationOutcome
from app.editing.schema import EditingDocument, LastWrite
from app.editing.time import utc_now_iso
from app.editing.validation import validate_document
from app.models.project import Project
from app.schemas.editing import BeatInput, TransactionOperation


@dataclass
class DraftSession:
    draft_id: str
    project_id: str
    sequence_id: str
    base_editing_revision: int
    base_sequence_revision: int
    base_assets_revision: int
    draft_revision: int
    document: EditingDocument
    turn_id: str | None = None
    session_id: str | None = None
    operations: list[dict[str, Any]] = field(default_factory=list)
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)
    last_touched: float = field(default_factory=time.monotonic)

    def touch(self) -> None:
        self.updated_at = utc_now_iso()
        self.last_touched = time.monotonic()

    def summary(self) -> dict[str, Any]:
        return {
            "draft_id": self.draft_id,
            "project_id": self.project_id,
            "sequence_id": self.sequence_id,
            "turn_id": self.turn_id,
            "session_id": self.session_id,
            "base_editing_revision": self.base_editing_revision,
            "base_sequence_revision": self.base_sequence_revision,
            "base_assets_revision": self.base_assets_revision,
            "draft_revision": self.draft_revision,
            "operation_count": len(self.operations),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass
class DraftMutationResult:
    draft_id: str
    draft_revision: int
    sequence_id: str
    created_items: list[Any] = field(default_factory=list)
    updated_items: list[Any] = field(default_factory=list)
    deleted_item_ids: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    ops: list[dict[str, Any]] = field(default_factory=list)
    changed: list[dict[str, Any]] = field(default_factory=list)
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass
class DraftCommitResult:
    draft_id: str
    committed: bool
    revision: int
    stage: str
    sequence_revision: int | None = None
    storyboard_revision: int | None = None
    changed_item_ids: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    idempotent_replay: bool = False


class DraftRegistry:
    """Process-local draft registry with TTL and one active draft per project."""

    def __init__(self, ttl_seconds: int = 1800) -> None:
        self.ttl_seconds = ttl_seconds
        self._drafts: dict[str, DraftSession] = {}
        self._lock = threading.RLock()

    def _cleanup_locked(self) -> None:
        now = time.monotonic()
        expired = [
            draft_id
            for draft_id, draft in self._drafts.items()
            if now - draft.last_touched > self.ttl_seconds
        ]
        for draft_id in expired:
            self._drafts.pop(draft_id, None)

    def create(
        self,
        project_id: str,
        document: EditingDocument,
        *,
        sequence_id: str,
        turn_id: str | None = None,
        session_id: str | None = None,
    ) -> DraftSession:
        with self._lock:
            self._cleanup_locked()
            if any(
                draft.project_id == project_id
                for draft in self._drafts.values()
            ):
                raise EditingDraftBusyError(project_id)
            sequence = next(
                (
                    item
                    for item in document.sequences
                    if item.id == sequence_id
                ),
                None,
            )
            if sequence is None:
                raise EditingValidationError(["草稿引用的序列不存在"])
            draft = DraftSession(
                draft_id=new_id("drf"),
                project_id=project_id,
                sequence_id=sequence_id,
                base_editing_revision=document.meta.revision,
                base_sequence_revision=sequence.revision,
                base_assets_revision=document.assets.revision,
                draft_revision=0,
                document=document.model_copy(deep=True),
                turn_id=turn_id,
                session_id=session_id,
            )
            self._drafts[draft.draft_id] = draft
            return draft

    def get_active(self, project_id: str) -> DraftSession | None:
        with self._lock:
            self._cleanup_locked()
            return next(
                (
                    draft
                    for draft in self._drafts.values()
                    if draft.project_id == project_id
                ),
                None,
            )

    def get(self, project_id: str, draft_id: str) -> DraftSession:
        with self._lock:
            self._cleanup_locked()
            draft = self._drafts.get(draft_id)
            if draft is None or draft.project_id != project_id:
                raise EditingDraftNotFoundError(draft_id)
            return draft

    def discard(self, project_id: str, draft_id: str) -> DraftSession:
        with self._lock:
            self._cleanup_locked()
            draft = self._drafts.get(draft_id)
            if draft is None or draft.project_id != project_id:
                raise EditingDraftNotFoundError(draft_id)
            self._drafts.pop(draft_id, None)
            return draft

    def clear(self) -> None:
        with self._lock:
            self._drafts.clear()


class DraftMixin:
    # --- Lifecycle -------------------------------------------------------

    def create_draft(
        self,
        db,
        project: Project,
        *,
        sequence_id: str | None = None,
        turn_id: str | None = None,
        session_id: str | None = None,
    ) -> DraftSession:
        with self.store.lock(project.id):
            loaded = self._load_or_bootstrap_locked(db, project)
            self._persist_loaded_if_needed(loaded)
            sequence = (
                self._find_sequence(loaded.document, sequence_id)
                if sequence_id is not None
                else (
                    loaded.document.sequences[0]
                    if loaded.document.sequences
                    else None
                )
            )
            if sequence is None:
                raise EditingValidationError(["工程至少需要一条序列"])
            return self.drafts.create(
                project.id,
                loaded.document,
                sequence_id=sequence.id,
                turn_id=turn_id,
                session_id=session_id,
            )

    def create_or_get_draft(
        self,
        db,
        project: Project,
        *,
        sequence_id: str | None = None,
        turn_id: str | None = None,
        session_id: str | None = None,
    ) -> DraftSession:
        """Return the project's active draft, creating one when absent.

        A turn can resume after ``ask_user`` and reuse the draft that already
        contains the director's storyboard.
        """
        with self.store.lock(project.id):
            active = self.drafts.get_active(project.id)
            if active is not None:
                if turn_id is not None:
                    active.turn_id = turn_id
                if session_id is not None:
                    active.session_id = session_id
                active.touch()
                return active
            loaded = self._load_or_bootstrap_locked(db, project)
            self._persist_loaded_if_needed(loaded)
            sequence = (
                self._find_sequence(loaded.document, sequence_id)
                if sequence_id is not None
                else (
                    loaded.document.sequences[0]
                    if loaded.document.sequences
                    else None
                )
            )
            if sequence is None:
                raise EditingValidationError(["工程至少需要一条序列"])
            return self.drafts.create(
                project.id,
                loaded.document,
                sequence_id=sequence.id,
                turn_id=turn_id,
                session_id=session_id,
            )

    def get_draft(self, project_id: str, draft_id: str) -> DraftSession:
        return self.drafts.get(project_id, draft_id)

    def get_active_draft(self, project_id: str) -> DraftSession | None:
        return self.drafts.get_active(project_id)

    def discard_draft(self, project_id: str, draft_id: str) -> DraftSession:
        return self.drafts.discard(project_id, draft_id)

    # --- Mutations -------------------------------------------------------

    def apply_draft_operations(
        self,
        project_id: str,
        draft_id: str,
        operations: list[TransactionOperation],
        *,
        sequence_id: str | None = None,
    ) -> DraftMutationResult:
        draft = self.drafts.get(project_id, draft_id)
        candidate = draft.document.model_copy(deep=True)
        core = MutationCore(self, candidate, actor="agent")
        outcome = core.apply_operations(
            sequence_id or draft.sequence_id, operations
        )
        return self._commit_draft_step(draft, outcome, kind="operations")

    def apply_draft_plan(
        self,
        project_id: str,
        draft_id: str,
        request,
    ) -> DraftMutationResult:
        draft = self.drafts.get(project_id, draft_id)
        candidate = draft.document.model_copy(deep=True)
        core = MutationCore(self, candidate, actor="agent")
        outcome = core.apply_plan(
            request.sequence_id or draft.sequence_id, request
        )
        return self._commit_draft_step(draft, outcome, kind="plan")

    def create_draft_storyboard(
        self, project_id: str, draft_id: str, request
    ) -> DraftMutationResult:
        draft = self.drafts.get(project_id, draft_id)
        candidate = draft.document.model_copy(deep=True)
        outcome = MutationCore(self, candidate, actor="agent").create_storyboard(
            request
        )
        return self._commit_draft_step(draft, outcome, kind="create_storyboard")

    def create_draft_storyboard_approved(
        self,
        project_id: str,
        draft_id: str,
        request,
        *,
        approved_by: str = "director_agent",
    ) -> DraftMutationResult:
        """Create a storyboard and release it to the editor in one draft step."""

        draft = self.drafts.get(project_id, draft_id)
        candidate = draft.document.model_copy(deep=True)
        outcome = MutationCore(
            self, candidate, actor="agent"
        ).create_approved_storyboard(
            request, approved_by=approved_by
        )
        return self._commit_draft_step(
            draft, outcome, kind="create_approved_storyboard"
        )

    def update_draft_storyboard(
        self, project_id: str, draft_id: str, storyboard_id: str, request
    ) -> DraftMutationResult:
        draft = self.drafts.get(project_id, draft_id)
        candidate = draft.document.model_copy(deep=True)
        outcome = MutationCore(self, candidate, actor="agent").update_storyboard(
            storyboard_id, request
        )
        return self._commit_draft_step(draft, outcome, kind="update_storyboard")

    def replace_draft_beats(
        self,
        project_id: str,
        draft_id: str,
        storyboard_id: str,
        beats: list[BeatInput],
    ) -> DraftMutationResult:
        draft = self.drafts.get(project_id, draft_id)
        candidate = draft.document.model_copy(deep=True)
        outcome = MutationCore(self, candidate, actor="agent").replace_beats(
            storyboard_id, beats
        )
        return self._commit_draft_step(draft, outcome, kind="replace_beats")

    def bind_draft_storyboard(
        self,
        project_id: str,
        draft_id: str,
        storyboard_id: str,
        *,
        revision: int | None = None,
    ) -> DraftMutationResult:
        draft = self.drafts.get(project_id, draft_id)
        candidate = draft.document.model_copy(deep=True)
        outcome = MutationCore(self, candidate, actor="agent").bind_storyboard(
            draft.sequence_id, storyboard_id, revision
        )
        return self._commit_draft_step(draft, outcome, kind="bind_storyboard")

    def write_draft_director_binding(
        self, project_id: str, draft_id: str, binding: dict[str, Any]
    ) -> DraftMutationResult:
        draft = self.drafts.get(project_id, draft_id)
        candidate = draft.document.model_copy(deep=True)
        outcome = MutationCore(
            self, candidate, actor="agent"
        ).write_director_binding(binding)
        return self._commit_draft_step(draft, outcome, kind="director_binding")

    # --- Subtitles / styles / assets -------------------------------------

    def import_draft_transcript(
        self,
        db,
        project: Project,
        draft_id: str,
        *,
        asset_id: str,
        force: bool = False,
    ) -> DraftMutationResult:
        draft = self.drafts.get(project.id, draft_id)
        candidate = draft.document.model_copy(deep=True)
        with self.write_as("agent"):
            transcript, warnings = self._import_transcript_into(
                db, candidate, asset_id, force=force
            )
        outcome = MutationOutcome(
            document=candidate,
            warnings=list(warnings),
            payload={"transcript": transcript.model_dump(mode="json")},
        )
        return self._commit_draft_step(
            draft, outcome, kind="import_transcript"
        )

    def generate_draft_subtitles(
        self, project_id: str, draft_id: str, request
    ) -> DraftMutationResult:
        draft = self.drafts.get(project_id, draft_id)
        candidate = draft.document.model_copy(deep=True)
        sequence = self._find_sequence(candidate, draft.sequence_id)
        with self.write_as("agent"):
            transcript, created, deleted_ids, warnings = (
                self._generate_subtitle_items(candidate, sequence, request)
            )
        outcome = MutationOutcome(
            document=candidate,
            created_items=list(created),
            deleted_item_ids=list(deleted_ids),
            warnings=list(warnings),
            payload={"transcript_id": transcript.id},
        )
        return self._commit_draft_step(
            draft, outcome, kind="generate_subtitles"
        )

    def replace_draft_timeline_subtitles(
        self, project_id: str, draft_id: str, recognition, *, expected_draft_revision: int
    ) -> DraftMutationResult:
        draft = self.drafts.get(project_id, draft_id)
        if draft.draft_revision != expected_draft_revision:
            raise EditingValidationError(["音轨识别期间草稿已变更，需要重新转录"])
        if any(cue.end_ms > recognition.duration_ms for cue in recognition.cues):
            raise EditingValidationError(["剪后字幕超出音轨时长"])
        candidate = draft.document.model_copy(deep=True)
        sequence = self._find_sequence(candidate, draft.sequence_id)
        with self.write_as("agent"):
            created, deleted_ids = self._replace_timeline_subtitle_items(
                candidate, sequence, recognition.cues, recognition.language
            )
        outcome = MutationOutcome(
            document=candidate,
            created_items=created,
            deleted_item_ids=deleted_ids,
            warnings=list(recognition.warnings),
            payload={"timebase": "timeline", "recognition_status": recognition.status},
        )
        return self._commit_draft_step(draft, outcome, kind="timeline_subtitles")

    def update_draft_text_style(
        self,
        project_id: str,
        draft_id: str,
        style_id: str,
        request,
    ) -> DraftMutationResult:
        draft = self.drafts.get(project_id, draft_id)
        candidate = draft.document.model_copy(deep=True)
        with self.write_as("agent"):
            style = self._apply_text_style(candidate, style_id, request)
        outcome = MutationOutcome(
            document=candidate,
            payload={"text_style": style.model_dump(mode="json")},
        )
        return self._commit_draft_step(
            draft, outcome, kind="update_text_style"
        )

    def rebase_draft_assets(
        self, db, project: Project, draft_id: str
    ) -> DraftSession:
        """Refresh the draft's asset pool after an out-of-band import.

        Asset sync/import writes the formal document. The draft keeps its
        sequence changes but adopts the new asset pool and base revisions so a
        later checkpoint does not report a false conflict.
        """

        draft = self.drafts.get(project.id, draft_id)
        # TTS/asset import adds a MediaFile through the same session. The
        # Project instance was loaded before that write, so force the media
        # relationship to reload or ensure_document will not see the new file.
        try:
            db.expire(project, ["media_files"])
        except Exception:
            pass
        loaded = self.ensure_document(db, project)
        formal = loaded.document
        draft.document.assets = formal.assets.model_copy(deep=True)
        # Fonts can be imported together with an art-text template (or as a
        # standalone library asset). The draft must see them before it can
        # render/validate the overlay, and the later checkpoint must not drop
        # them from the formal document.
        draft.document.fonts = [
            font.model_copy(deep=True) for font in formal.fonts
        ]
        draft.base_editing_revision = formal.meta.revision
        draft.base_assets_revision = formal.assets.revision
        formal_sequence = next(
            (
                item
                for item in formal.sequences
                if item.id == draft.sequence_id
            ),
            None,
        )
        if formal_sequence is not None:
            draft.base_sequence_revision = formal_sequence.revision
        draft.touch()
        return draft

    def _commit_draft_step(
        self, draft: DraftSession, outcome: MutationOutcome, *, kind: str
    ) -> DraftMutationResult:
        warnings = list(
            validate_document(
                outcome.document,
                storage=self.storage,
                expected_project_id=draft.project_id,
            )
        )
        for warning in outcome.warnings:
            if warning not in warnings:
                warnings.append(warning)
        draft.document = outcome.document
        draft.draft_revision += 1
        draft.touch()
        draft.operations.append(
            {
                "revision": draft.draft_revision,
                "kind": kind,
                "operation_log": outcome.operation_log,
                "created_item_ids": [
                    item.id for item in outcome.created_items
                ],
                "updated_item_ids": [
                    item.id for item in outcome.updated_items
                ],
                "deleted_item_ids": outcome.deleted_item_ids,
                "warnings": list(outcome.warnings),
            }
        )
        return DraftMutationResult(
            draft_id=draft.draft_id,
            draft_revision=draft.draft_revision,
            sequence_id=draft.sequence_id,
            created_items=outcome.created_items,
            updated_items=outcome.updated_items,
            deleted_item_ids=outcome.deleted_item_ids,
            warnings=warnings,
            ops=outcome.ops,
            changed=outcome.changed,
            payload=outcome.payload,
        )

    # --- Commit ----------------------------------------------------------

    def commit_draft(
        self,
        db,
        project: Project,
        draft_id: str,
        *,
        stage: str,
        turn_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> DraftCommitResult:
        draft = self.drafts.get(project.id, draft_id)
        key = idempotency_key or (
            f"checkpoint:{turn_id or draft.turn_id or draft.draft_id}:{stage}"
        )
        with self.store.lock(project.id):
            loaded = self._load_or_bootstrap_locked(db, project)
            self._persist_loaded_if_needed(loaded)
            formal = loaded.document

            if self.idempotency.lookup(project.id, key) is not None or (
                formal.meta.last_write is not None
                and formal.meta.last_write.idempotency_key == key
            ):
                return DraftCommitResult(
                    draft_id=draft.draft_id,
                    committed=False,
                    revision=formal.meta.revision,
                    stage=stage,
                    idempotent_replay=True,
                )

            formal_sequence = next(
                (
                    item
                    for item in formal.sequences
                    if item.id == draft.sequence_id
                ),
                None,
            )
            current_sequence_revision = (
                formal_sequence.revision if formal_sequence is not None else 0
            )
            if (
                draft.base_editing_revision != formal.meta.revision
                or draft.base_sequence_revision != current_sequence_revision
            ):
                raise EditingDraftConflictError(
                    draft_id=draft.draft_id,
                    base_editing_revision=draft.base_editing_revision,
                    current_editing_revision=formal.meta.revision,
                    base_sequence_revision=draft.base_sequence_revision,
                    current_sequence_revision=current_sequence_revision,
                    changed=self._conflict_changed(
                        project.id,
                        expected=draft.base_editing_revision,
                        sequence_id=draft.sequence_id,
                    ),
                )

            candidate = draft.document.model_copy(deep=True)
            # Uploads/analysis/font imports happen outside the turn. Keep the
            # current asset and font pools so a checkpoint never drops a newly
            # imported file/font.
            candidate.assets = formal.assets.model_copy(deep=True)
            candidate.fonts = [
                font.model_copy(deep=True) for font in formal.fonts
            ]

            if _content_payload(candidate) == _content_payload(formal):
                draft.document = candidate
                draft.base_editing_revision = formal.meta.revision
                draft.base_sequence_revision = current_sequence_revision
                draft.base_assets_revision = formal.assets.revision
                draft.touch()
                return DraftCommitResult(
                    draft_id=draft.draft_id,
                    committed=False,
                    revision=formal.meta.revision,
                    stage=stage,
                    sequence_revision=current_sequence_revision,
                )

            now = utc_now_iso()
            changed_storyboard_revisions = _normalize_revisions(
                formal, candidate, now=now
            )
            transaction_id = new_id("txn")
            candidate.meta.updated_at = now
            candidate.meta.last_write = LastWrite(
                revision=candidate.meta.revision,
                transaction_id=transaction_id,
                idempotency_key=key,
                actor="agent",
                result={
                    "operation": "checkpoint",
                    "stage": stage,
                    "draft_id": draft.draft_id,
                    "turn_id": turn_id or draft.turn_id,
                    "draft_operation_count": len(draft.operations),
                },
            )

            warnings = validate_document(
                candidate,
                storage=self.storage,
                expected_project_id=project.id,
            )
            before = formal.model_dump(mode="json")
            after = candidate.model_dump(mode="json")
            ops, changed = diff_documents(before, after)

            self.store.write(
                candidate,
                backup_current=True,
                record_undo=True,
            )
            self.change_log.append(
                project.id,
                revision=candidate.meta.revision,
                actor="agent",
                transaction_id=transaction_id,
                op="checkpoint",
                summary=f"提交剪辑阶段 {stage}",
                ops=ops,
                changed=changed,
                extra={
                    "stage": stage,
                    "draft_id": draft.draft_id,
                    "turn_id": turn_id or draft.turn_id,
                    "checkpoint": stage,
                },
            )
            self.idempotency.record(
                project.id,
                key,
                revision=candidate.meta.revision,
                result={
                    "checkpoint": stage,
                    "draft_id": draft.draft_id,
                },
            )

            draft.document = candidate
            draft.base_editing_revision = candidate.meta.revision
            draft.base_sequence_revision = (
                next(
                    (
                        item.revision
                        for item in candidate.sequences
                        if item.id == draft.sequence_id
                    ),
                    0,
                )
            )
            draft.base_assets_revision = candidate.assets.revision
            draft.touch()

            sequence_revision = next(
                (
                    item.revision
                    for item in candidate.sequences
                    if item.id == draft.sequence_id
                ),
                None,
            )
            return DraftCommitResult(
                draft_id=draft.draft_id,
                committed=True,
                revision=candidate.meta.revision,
                stage=stage,
                sequence_revision=sequence_revision,
                storyboard_revision=(
                    max(changed_storyboard_revisions)
                    if changed_storyboard_revisions
                    else None
                ),
                changed_item_ids=_changed_item_ids(formal, candidate),
                warnings=warnings,
            )


# --- Commit helpers -------------------------------------------------------


def _object_data(value) -> dict[str, Any]:
    return value.model_dump(mode="json", exclude={"revision", "updated_at"})


def _content_payload(document: EditingDocument) -> dict[str, Any]:
    payload = document.model_dump(mode="json")
    meta = payload.get("meta", {})
    meta.pop("revision", None)
    meta.pop("updated_at", None)
    meta.pop("last_write", None)
    for key in ("sequences", "storyboards", "transcripts"):
        for item in payload.get(key, []):
            item.pop("revision", None)
            item.pop("updated_at", None)
    payload.get("assets", {}).pop("revision", None)
    return payload


def _normalize_revisions(
    formal: EditingDocument,
    candidate: EditingDocument,
    *,
    now: str,
) -> list[int]:
    """Bump every changed object by one, starting from the formal revision."""

    candidate.meta.revision = formal.meta.revision + 1

    formal_sequences = {item.id: item for item in formal.sequences}
    for sequence in candidate.sequences:
        original = formal_sequences.get(sequence.id)
        if original is None:
            sequence.revision = 1
            sequence.updated_at = now
        elif _object_data(sequence) != _object_data(original):
            sequence.revision = original.revision + 1
            sequence.updated_at = now
        else:
            sequence.revision = original.revision
            sequence.updated_at = original.updated_at

    changed_storyboards: list[int] = []
    formal_storyboards = {item.id: item for item in formal.storyboards}
    for storyboard in candidate.storyboards:
        original = formal_storyboards.get(storyboard.id)
        if original is None:
            storyboard.revision = 1
            storyboard.updated_at = now
            changed_storyboards.append(storyboard.revision)
        elif _object_data(storyboard) != _object_data(original):
            storyboard.revision = original.revision + 1
            storyboard.updated_at = now
            changed_storyboards.append(storyboard.revision)
        else:
            storyboard.revision = original.revision
            storyboard.updated_at = original.updated_at

    formal_transcripts = {item.id: item for item in formal.transcripts}
    for transcript in candidate.transcripts:
        original = formal_transcripts.get(transcript.id)
        if original is None:
            transcript.revision = 1
            transcript.updated_at = now
        elif _object_data(transcript) != _object_data(original):
            transcript.revision = original.revision + 1
            transcript.updated_at = now
        else:
            transcript.revision = original.revision
            transcript.updated_at = original.updated_at

    if [item.model_dump(mode="json") for item in candidate.assets.items] != [
        item.model_dump(mode="json") for item in formal.assets.items
    ]:
        candidate.assets.revision = formal.assets.revision + 1
    else:
        candidate.assets.revision = formal.assets.revision
    return changed_storyboards


def _changed_item_ids(
    formal: EditingDocument, candidate: EditingDocument
) -> list[str]:
    def _index(document: EditingDocument) -> dict[str, dict[str, Any]]:
        return {
            item.id: item.model_dump(mode="json")
            for sequence in document.sequences
            for track in sequence.tracks
            for item in track.items
        }

    before = _index(formal)
    after = _index(candidate)
    return sorted(
        item_id
        for item_id in set(before) | set(after)
        if before.get(item_id) != after.get(item_id)
    )
