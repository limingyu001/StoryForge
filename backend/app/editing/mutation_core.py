"""Pure, in-memory mutation layer.

``MutationCore`` applies timeline/storyboard/director-binding changes to one
``EditingDocument`` and returns the changed items plus an RFC6902 diff. It never
acquires locks, writes files, bumps formal revisions, or touches the change
feed/idempotency ledger. Both the public editing service (inside its lock) and
the server-side draft layer call these methods, so the two paths cannot drift.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from app.core.exceptions import EditingStoryboardNotApprovedError
from app.editing.change_log import diff_documents
from app.editing.schema import EditingDocument, EditingItem, StoryboardRef
from app.editing.time import utc_now_iso
from app.schemas.editing import BeatInput, TransactionOperation


@dataclass
class MutationOutcome:
    document: EditingDocument
    created_items: list[EditingItem] = field(default_factory=list)
    updated_items: list[EditingItem] = field(default_factory=list)
    deleted_item_ids: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    operation_log: list[str] = field(default_factory=list)
    ops: list[dict[str, Any]] = field(default_factory=list)
    changed: list[dict[str, Any]] = field(default_factory=list)
    payload: dict[str, Any] = field(default_factory=dict)


class MutationCore:
    def __init__(
        self,
        service,
        document: EditingDocument,
        *,
        actor: str = "agent",
        compute_diff: bool = True,
    ) -> None:
        self.service = service
        self.document = document
        self.actor = actor
        # Formal writes compute their diff in ``_finalize``; skipping it here
        # avoids walking a large document twice. Draft steps need the diff.
        self.compute_diff = compute_diff

    # --- Timeline -------------------------------------------------------

    def apply_operations(
        self,
        sequence_id: str | None,
        operations: list[TransactionOperation],
    ) -> MutationOutcome:
        before = self.document.model_dump(mode="json")
        loaded = SimpleNamespace(
            document=self.document,
            recovered_from=None,
            bootstrapped=False,
            before=None,
        )
        with self.service.write_as(self.actor):
            sequence = self.service._transaction_sequence(
                self.document, sequence_id
            )
            buffer = self.service._apply_transaction_operations(
                loaded, sequence, operations
            )

        deleted = set(buffer.deleted_item_ids)
        created: list[EditingItem] = []
        updated: list[EditingItem] = []
        created_ids: set[str] = set()
        updated_ids: set[str] = set()
        for item in buffer.created_items:
            if item.id in deleted or item.id in created_ids:
                continue
            created.append(item)
            created_ids.add(item.id)
        for item in buffer.updated_items:
            if item.id in deleted or item.id in created_ids:
                continue
            if item.id in updated_ids:
                continue
            updated.append(item)
            updated_ids.add(item.id)

        return self._outcome(
            before,
            created_items=created,
            updated_items=updated,
            deleted_item_ids=list(buffer.deleted_item_ids),
            warnings=list(buffer.warnings),
            operation_log=list(buffer.operations),
        )

    def apply_plan(self, sequence_id: str | None, request) -> MutationOutcome:
        before = self.document.model_dump(mode="json")
        with self.service.write_as(self.actor):
            sequence = self.service._plan_sequence(
                self.document, sequence_id
            )
            buffer = self.service._build_plan(
                self.document, sequence, request
            )
        return self._outcome(
            before,
            created_items=list(buffer.created_items),
            updated_items=list(buffer.updated_items),
            deleted_item_ids=list(buffer.deleted_item_ids),
            warnings=list(buffer.warnings),
        )

    # --- Storyboards / beats --------------------------------------------

    def create_storyboard(self, request) -> MutationOutcome:
        before = self.document.model_dump(mode="json")
        with self.service.write_as(self.actor):
            storyboard = self.service._apply_create_storyboard(
                self.document, request
            )
        return self._outcome(
            before,
            payload={"storyboard": storyboard.model_dump(mode="json")},
        )

    def create_approved_storyboard(
        self, request, *, approved_by: str = "director_agent"
    ) -> MutationOutcome:
        """Create a storyboard and immediately release it to the editor.

        The director emits a storyboard without ids; the service assigns beat
        ids. Approval is done in the same in-memory step so the draft advances
        one revision, not two.
        """

        before = self.document.model_dump(mode="json")
        with self.service.write_as(self.actor):
            storyboard = self.service._apply_create_storyboard(
                self.document, request
            )
            storyboard.status = "approved"
            storyboard.approved_by = approved_by
            storyboard.approved_at = utc_now_iso()
            storyboard.updated_at = utc_now_iso()
        return self._outcome(
            before,
            payload={"storyboard": storyboard.model_dump(mode="json")},
        )

    def update_storyboard(
        self, storyboard_id: str, request
    ) -> MutationOutcome:
        before = self.document.model_dump(mode="json")
        with self.service.write_as(self.actor):
            storyboard = self.service._apply_update_storyboard(
                self.document, storyboard_id, request
            )
        return self._outcome(
            before,
            payload={"storyboard": storyboard.model_dump(mode="json")},
        )

    def replace_beats(
        self, storyboard_id: str, beats: list[BeatInput]
    ) -> MutationOutcome:
        before = self.document.model_dump(mode="json")
        with self.service.write_as(self.actor):
            storyboard = self.service._find_storyboard(
                self.document, storyboard_id
            )
            self.service._replace_beats(storyboard, beats)
            storyboard.revision += 1
            storyboard.updated_at = utc_now_iso()
        return self._outcome(
            before,
            payload={"storyboard": storyboard.model_dump(mode="json")},
        )

    def bind_storyboard(
        self, sequence_id: str, storyboard_id: str, revision: int | None = None
    ) -> MutationOutcome:
        before = self.document.model_dump(mode="json")
        with self.service.write_as(self.actor):
            sequence = self.service._find_sequence(
                self.document, sequence_id
            )
            storyboard = self.service._find_storyboard(
                self.document, storyboard_id
            )
            if storyboard.status != "approved":
                raise EditingStoryboardNotApprovedError()
            sequence.storyboard_ref = StoryboardRef(
                id=storyboard.id,
                revision=revision or storyboard.revision,
            )
        return self._outcome(
            before,
            payload={
                "storyboard_id": storyboard.id,
                "storyboard_revision": sequence.storyboard_ref.revision,
            },
        )

    def approve_storyboard(self, storyboard_id: str) -> MutationOutcome:
        before = self.document.model_dump(mode="json")
        with self.service.write_as(self.actor):
            storyboard = self.service._apply_approve_storyboard(
                self.document, storyboard_id
            )
        return self._outcome(
            before,
            payload={"storyboard": storyboard.model_dump(mode="json")},
        )

    # --- Director binding ----------------------------------------------

    def write_director_binding(self, binding: dict[str, Any]) -> MutationOutcome:
        before = self.document.model_dump(mode="json")
        normalized = self.service._apply_director_binding(
            self.document, binding
        )
        return self._outcome(
            before,
            payload={"binding": normalized},
        )

    # --- Shared ---------------------------------------------------------

    def _outcome(
        self,
        before: dict[str, Any],
        *,
        created_items: list[EditingItem] | None = None,
        updated_items: list[EditingItem] | None = None,
        deleted_item_ids: list[str] | None = None,
        warnings: list[str] | None = None,
        operation_log: list[str] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> MutationOutcome:
        if self.compute_diff:
            after = self.document.model_dump(mode="json")
            ops, changed = diff_documents(before, after)
        else:
            ops, changed = [], []
        return MutationOutcome(
            document=self.document,
            created_items=list(created_items or []),
            updated_items=list(updated_items or []),
            deleted_item_ids=list(deleted_item_ids or []),
            warnings=list(warnings or []),
            operation_log=list(operation_log or []),
            ops=ops,
            changed=changed,
            payload=payload or {},
        )