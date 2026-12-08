"""Atomic multi-operation edits.

The executor applies add/update/delete operations to one in-memory candidate
document, validates the whole result once and writes once. Any failure leaves
the project untouched and produces no revision or undo entry.
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from app.core.exceptions import EditingError, EditingValidationError
from app.editing.core import (
    TRANSACTION_BUFFER,
    LoadedDocument,
    MutationResult,
    TransactionBuffer,
)
from app.editing.validation import collect_warnings, validate_document
from app.schemas.editing import (
    AddItemRequest,
    TransactionOperation,
    TransactionRequest,
    UpdateItemRequest,
)

_DELETE_MODES = {"lift", "ripple"}
_RIPPLE_SCOPES = {"linked", "track", "all_tracks"}


class TransactionMixin:
    def execute_transaction(
        self, db, project, request: TransactionRequest
    ) -> MutationResult:
        with self.store.lock(project.id):
            loaded, replay = self._begin_any_write(
                db, project, idempotency_key=request.idempotency_key
            )
            document = loaded.document
            sequence = self._transaction_sequence(
                document, request.sequence_id
            )
            if replay:
                return self._replay_result(loaded, sequence)
            if sequence.revision != request.expected_revision:
                self._raise_conflict(
                    loaded,
                    expected=request.expected_revision,
                    current=sequence.revision,
                    sequence_id=sequence.id,
                )

            if request.dry_run:
                return self._dry_run_transaction(loaded, sequence, request)

            buffer = self._apply_transaction_operations(
                loaded, sequence, request.operations
            )
            deleted = set(buffer.deleted_item_ids)
            created = []
            updated = []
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

            return self._finalize(
                loaded,
                sequence=sequence,
                bump_sequence=True,
                operation="transaction",
                summary=f"批量编辑（{len(request.operations)} 个操作）",
                idempotency_key=request.idempotency_key,
                created_items=created,
                updated_items=updated,
                deleted_item_ids=list(buffer.deleted_item_ids),
                warnings_extra=buffer.warnings,
                change_extra={
                    "operation_count": len(request.operations),
                    "operations": buffer.operations[:50],
                },
            )

    # --- Helpers ---------------------------------------------------------

    def _transaction_sequence(self, document, sequence_id: str | None):
        if sequence_id is not None:
            return self._find_sequence(document, sequence_id)
        if not document.sequences:
            raise EditingValidationError(["工程至少需要一条序列"])
        return document.sequences[0]

    def _dry_run_transaction(
        self, loaded: LoadedDocument, sequence, request: TransactionRequest
    ) -> MutationResult:
        candidate = loaded.document.model_copy(deep=True)
        candidate_sequence = self._transaction_sequence(
            candidate, sequence.id
        )
        candidate_loaded = LoadedDocument(
            document=candidate,
            recovered_from=loaded.recovered_from,
            bootstrapped=loaded.bootstrapped,
        )
        issues: list[str] = []
        warnings: list[str] = []
        buffer: TransactionBuffer | None = None
        try:
            buffer = self._apply_transaction_operations(
                candidate_loaded, candidate_sequence, request.operations
            )
        except EditingValidationError as exc:
            issues = list(exc.issues)
        except EditingError as exc:
            issues = [exc.message]
        if not issues:
            try:
                warnings = validate_document(
                    candidate,
                    storage=self.storage,
                    expected_project_id=candidate.project_id,
                )
            except EditingValidationError as exc:
                issues = list(exc.issues)
                warnings = collect_warnings(candidate, storage=self.storage)
        if buffer is not None and not issues:
            for warning in buffer.warnings:
                if warning not in warnings:
                    warnings.append(warning)
        return MutationResult(
            document=candidate,
            sequence=None,
            warnings=warnings,
            payload={
                "dry_run": True,
                "valid": not issues,
                "issues": issues,
            },
        )

    def _apply_transaction_operations(
        self,
        loaded: LoadedDocument,
        sequence,
        operations: list[TransactionOperation],
    ) -> TransactionBuffer:
        buffer = TransactionBuffer()
        token = TRANSACTION_BUFFER.set(buffer)
        try:
            for index, operation in enumerate(operations, start=1):
                if operation.op == "add_item":
                    request = self._parse_operation(
                        AddItemRequest,
                        operation.payload,
                        index=index,
                        label="add_item",
                        needs_expected_revision=True,
                    )
                    result = self._apply_add_item(
                        loaded, sequence, request
                    )
                    created_ids = ",".join(
                        item.id for item in result.created_items
                    )
                    buffer.operations.append(
                        f"add_item:{created_ids}" if created_ids else "add_item"
                    )
                elif operation.op == "update_item":
                    if not operation.item_id:
                        raise EditingValidationError(
                            [f"第 {index} 个操作（update_item）缺少 item_id"]
                        )
                    request = self._parse_operation(
                        UpdateItemRequest,
                        operation.payload,
                        index=index,
                        label="update_item",
                        needs_expected_revision=True,
                    )
                    result = self._apply_update_item(
                        loaded, sequence, operation.item_id, request
                    )
                    updated_ids = ",".join(
                        item.id for item in result.updated_items
                    )
                    buffer.operations.append(
                        f"update_item:{updated_ids}"
                        if updated_ids
                        else f"update_item:{operation.item_id}"
                    )
                elif operation.op == "delete_item":
                    if not operation.item_id:
                        raise EditingValidationError(
                            [f"第 {index} 个操作（delete_item）缺少 item_id"]
                        )
                    mode = operation.payload.get("mode", "lift")
                    ripple_scope = operation.payload.get(
                        "ripple_scope", "linked"
                    )
                    if mode not in _DELETE_MODES:
                        raise EditingValidationError(
                            [f"第 {index} 个操作的 mode 不合法：{mode}"]
                        )
                    if ripple_scope not in _RIPPLE_SCOPES:
                        raise EditingValidationError(
                            [
                                f"第 {index} 个操作的 ripple_scope 不合法："
                                f"{ripple_scope}"
                            ]
                        )
                    deleted_ids = self._delete_item_locked(
                        loaded,
                        sequence,
                        operation.item_id,
                        mode=mode,
                        ripple_scope=ripple_scope,
                        idempotency_key=None,
                    ).deleted_item_ids
                    buffer.operations.append(
                        "delete_item:" + ",".join(deleted_ids)
                        if deleted_ids
                        else f"delete_item:{operation.item_id}"
                    )
                else:  # pragma: no cover - schema Literal blocks this
                    raise EditingValidationError(
                        [f"第 {index} 个操作类型不支持：{operation.op}"]
                    )
        finally:
            TRANSACTION_BUFFER.reset(token)
        return buffer

    @staticmethod
    def _parse_operation(
        model,
        payload: dict[str, Any],
        *,
        index: int,
        label: str,
        needs_expected_revision: bool,
    ):
        data = dict(payload or {})
        data["idempotency_key"] = None
        if needs_expected_revision:
            data["expected_revision"] = 1
        try:
            return model.model_validate(data)
        except ValidationError as exc:
            messages = []
            for error in exc.errors():
                location = ".".join(str(part) for part in error.get("loc", ()))
                message = str(error.get("msg", "参数错误"))
                messages.append(f"{location}: {message}" if location else message)
            raise EditingValidationError(
                [
                    f"第 {index} 个操作（{label}）参数错误："
                    + "；".join(messages)
                ]
            ) from exc