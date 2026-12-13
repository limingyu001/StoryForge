from __future__ import annotations

import logging

from pydantic import ValidationError

from app.core.exceptions import (
    EditingUndoUnavailableError,
    EditingValidationError,
)
from app.editing.change_log import diff_documents
from app.editing.core import current_actor
from app.editing.ids import new_id
from app.editing.migrations import migrate_document
from app.editing.schema import EditingDocument, LastWrite
from app.editing.text_layout import migrate_text_positions
from app.editing.time import utc_now_iso
from app.editing.validation import validate_document
from app.models.project import Project

logger = logging.getLogger(__name__)


class UndoMixin:
    """Project-level undo built from the previous-document snapshots."""

    def undo(self, db, project: Project) -> tuple[EditingDocument, list[str]]:
        with self.store.lock(project.id):
            loaded = self._load_or_bootstrap_locked(db, project)
            # Persist any asset/analysis sync first so the undo point is not
            # applied on top of an unwritten document.
            self._persist_loaded_if_needed(loaded)
            warnings: list[str] = []

            for _ in range(5):
                path = self.store.undo.pop(project.id)
                if path is None:
                    raise EditingUndoUnavailableError()
                try:
                    snapshot = EditingDocument.model_validate_json(
                        path.read_text(encoding="utf-8-sig")
                    )
                except (
                    OSError,
                    UnicodeDecodeError,
                    ValidationError,
                    ValueError,
                ):
                    logger.warning("Skipping corrupt undo entry %s", path.name, exc_info=True)
                    warnings.append("已跳过一条损坏的撤销记录")
                    self.store.undo.discard(path)
                    continue
                if snapshot.project_id != project.id:
                    warnings.append("已跳过一条不属于本项目的撤销记录")
                    self.store.undo.discard(path)
                    continue
                snapshot = migrate_document(snapshot)
                snapshot, _ = migrate_text_positions(snapshot, stamp=False)

                restored = self._merge_restored(loaded.document, snapshot)
                # Assets are synced from uploads/analysis outside user
                # mutations; keep the current library so undo never drops a
                # newly uploaded video.
                restored.assets = loaded.document.assets.model_copy(deep=True)
                restored.meta.updated_at = utc_now_iso()
                try:
                    validate_document(
                        restored,
                        storage=self.storage,
                        expected_project_id=project.id,
                        include_warnings=False,
                    )
                except EditingValidationError as exc:
                    logger.warning(
                        "Skipping invalid undo entry %s: %s", path.name, exc.issues
                    )
                    warnings.append("撤销记录校验失败，已跳过")
                    self.store.undo.discard(path)
                    continue

                transaction_id = new_id("txn")
                restored.meta.last_write = LastWrite(
                    revision=restored.meta.revision,
                    transaction_id=transaction_id,
                    idempotency_key=None,
                    actor=current_actor(),
                    result={"operation": "undo"},
                )
                self.store.write(
                    restored,
                    backup_current=True,
                    record_undo=False,
                )
                self.store.undo.discard(path)

                before = loaded.document.model_dump(mode="json")
                after = restored.model_dump(mode="json")
                ops, changed = diff_documents(before, after)
                self.change_log.append(
                    project.id,
                    revision=restored.meta.revision,
                    actor=current_actor(),
                    transaction_id=transaction_id,
                    op="undo",
                    summary="撤销上一步操作",
                    ops=ops,
                    changed=changed,
                    extra={"undo_from_revision": loaded.document.meta.revision},
                )
                return restored, warnings

            raise EditingUndoUnavailableError("没有可用的撤销记录")