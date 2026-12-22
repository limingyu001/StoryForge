"""Atomic multi-operation edits.

The executor applies mutations to one in-memory candidate document, validates
the whole result once and writes once. Any failure leaves the project untouched
and produces no revision or undo entry.

``local_id`` aliases let a later operation reference an item/track/effect/
transition created earlier in the same transaction.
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
    current_actor,
)
from app.editing.mutation_core import MutationCore
from app.editing.overlap_guard import TRANSACTION_MUTATED_IDS
from app.editing.validation import collect_warnings, validate_document
from app.schemas.editing import (
    AddEffectRequest,
    AddItemRequest,
    AddTrackRequest,
    AddTransitionRequest,
    LinkGroupRequest,
    MoveToTrackRequest,
    ReplaceClipSourceRequest,
    SplitClipRequest,
    TransactionOperation,
    TransactionRequest,
    UpdateEffectRequest,
    UpdateItemRequest,
    UpdateTrackRequest,
    UpdateTransitionRequest,
)

_DELETE_MODES = {"lift", "ripple"}
_RIPPLE_SCOPES = {"linked", "track", "all_tracks"}

# Operations that can change an item's occupied interval (or remove it). A
# transaction is allowed to pass through a temporary overlap as long as these
# later operations resolve it before the final document validation.
_TIMING_MUTATIONS = {
    "replace_clip_source",
    "update_item",
    "delete_item",
    "move_item_to_track",
    "split_item",
}


def _transaction_mutated_item_ids(
    operations: list[TransactionOperation],
    sequence=None,
) -> frozenset[str]:
    ids: set[str] = set()
    for operation in operations:
        if operation.op not in _TIMING_MUTATIONS:
            continue
        item_id = operation.item_id or operation.payload.get("item_id")
        if isinstance(item_id, str) and item_id:
            ids.add(item_id)
    if sequence is None or not ids:
        return frozenset(ids)
    # Linked A/V edits propagate to the twin item. Defer overlap checks for
    # both halves together; otherwise a conflict surfaces only on the twin's
    # track and reports an item id the caller never edited.
    members_by_item: dict[str, list[str]] = {}
    for group in getattr(sequence, "linked_groups", []) or []:
        members = [
            member_id
            for member_id in getattr(group, "item_ids", [])
            if isinstance(member_id, str) and member_id
        ]
        for member_id in members:
            members_by_item[member_id] = members
    for item_id in list(ids):
        ids.update(members_by_item.get(item_id, ()))
    return frozenset(ids)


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

            core = MutationCore(
                self,
                loaded.document,
                actor=current_actor(),
                compute_diff=False,
            )
            outcome = core.apply_operations(
                sequence.id, request.operations
            )
            return self._finalize(
                loaded,
                sequence=sequence,
                bump_sequence=True,
                operation="transaction",
                summary=f"批量编辑（{len(request.operations)} 个操作）",
                idempotency_key=request.idempotency_key,
                created_items=outcome.created_items,
                updated_items=outcome.updated_items,
                deleted_item_ids=outcome.deleted_item_ids,
                warnings_extra=outcome.warnings,
                change_extra={
                    "operation_count": len(request.operations),
                    "operations": outcome.operation_log[:50],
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
        overlap_token = TRANSACTION_MUTATED_IDS.set(
            _transaction_mutated_item_ids(operations, sequence)
        )
        local_ids: dict[str, str] = {}
        try:
            for index, operation in enumerate(operations, start=1):
                self._apply_transaction_operation(
                    loaded,
                    sequence,
                    operation,
                    index=index,
                    local_ids=local_ids,
                    buffer=buffer,
                )
        finally:
            TRANSACTION_MUTATED_IDS.reset(overlap_token)
            TRANSACTION_BUFFER.reset(token)
        return buffer

    def _apply_transaction_operation(
        self,
        loaded: LoadedDocument,
        sequence,
        operation: TransactionOperation,
        *,
        index: int,
        local_ids: dict[str, str],
        buffer: TransactionBuffer,
    ) -> None:
        self._ensure_sequence_unlocked(sequence)
        op = operation.op

        if op == "add_item":
            # A compiler may create a track earlier in the same transaction
            # and refer to it by local id from the add-item payload.
            payload = _resolve_payload_refs(
                operation.payload, ("track_id",), local_ids
            )
            request = self._parse_operation(
                AddItemRequest,
                payload,
                index=index,
                label="add_item",
                needs_expected_revision=True,
            )
            result = self._apply_add_item(loaded, sequence, request)
            if operation.local_id:
                self._register_alias(
                    local_ids, operation.local_id, result.created_items, index
                )
            _record(buffer, op, result)
            return

        if op == "replace_clip_source":
            item_id = self._require_id(operation.item_id, local_ids, index, op)
            request = self._parse_operation(
                ReplaceClipSourceRequest,
                operation.payload,
                index=index,
                label=op,
                needs_expected_revision=False,
            )
            result = self._apply_replace_clip_source(loaded, sequence, item_id, request)
            if operation.local_id:
                self._register_alias(
                    local_ids, operation.local_id, result.created_items, index
                )
            _record(buffer, op, result)
            return

        if op == "update_item":
            item_id = self._require_id(operation.item_id, local_ids, index, op)
            request = self._parse_operation(
                UpdateItemRequest,
                operation.payload,
                index=index,
                label="update_item",
                needs_expected_revision=True,
            )
            result = self._apply_update_item(
                loaded, sequence, item_id, request
            )
            _record(buffer, op, result)
            return

        if op == "delete_item":
            item_id = self._require_id(operation.item_id, local_ids, index, op)
            mode = operation.payload.get("mode", "lift")
            ripple_scope = operation.payload.get("ripple_scope", "linked")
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
            result = self._delete_item_locked(
                loaded,
                sequence,
                item_id,
                mode=mode,
                ripple_scope=ripple_scope,
                idempotency_key=None,
            )
            _record(buffer, op, result)
            return

        if op == "add_effect":
            item_id = self._require_id(operation.item_id, local_ids, index, op)
            request = self._parse_operation(
                AddEffectRequest,
                operation.payload,
                index=index,
                label="add_effect",
                needs_expected_revision=True,
            )
            track, item = self._find_item(sequence, item_id)
            before = {effect.id for effect in item.effects}
            result = self._apply_add_effect(loaded, sequence, item_id, request)
            new_ids = {
                effect.id for effect in self._find_item(sequence, item_id)[1].effects
            } - before
            if operation.local_id and new_ids:
                self._register_value_alias(
                    local_ids, operation.local_id, next(iter(new_ids)), index
                )
            _record(buffer, op, result)
            return

        if op == "update_effect":
            item_id = self._require_id(operation.item_id, local_ids, index, op)
            effect_id = self._require_id(operation.effect_id, local_ids, index, op)
            request = self._parse_operation(
                UpdateEffectRequest,
                operation.payload,
                index=index,
                label="update_effect",
                needs_expected_revision=True,
            )
            result = self._apply_update_effect(
                loaded, sequence, item_id, effect_id, request
            )
            _record(buffer, op, result)
            return

        if op == "remove_effect":
            item_id = self._require_id(operation.item_id, local_ids, index, op)
            effect_id = self._require_id(operation.effect_id, local_ids, index, op)
            result = self._apply_remove_effect(
                loaded, sequence, item_id, effect_id, None
            )
            _record(buffer, op, result)
            return

        if op == "add_transition":
            payload = _resolve_payload_refs(
                operation.payload,
                ("track_id", "from_item_id", "to_item_id"),
                local_ids,
            )
            request = self._parse_operation(
                AddTransitionRequest,
                payload,
                index=index,
                label="add_transition",
                needs_expected_revision=True,
            )
            before = {transition.id for transition in sequence.transitions}
            result = self._apply_add_transition(loaded, sequence, request)
            new_ids = {
                transition.id for transition in sequence.transitions
            } - before
            if operation.local_id and new_ids:
                self._register_value_alias(
                    local_ids, operation.local_id, next(iter(new_ids)), index
                )
            _record(buffer, op, result)
            return

        if op == "update_transition":
            transition_id = self._require_id(
                operation.transition_id, local_ids, index, op
            )
            request = self._parse_operation(
                UpdateTransitionRequest,
                operation.payload,
                index=index,
                label="update_transition",
                needs_expected_revision=True,
            )
            result = self._apply_update_transition(
                loaded, sequence, transition_id, request
            )
            _record(buffer, op, result)
            return

        if op == "remove_transition":
            transition_id = self._require_id(
                operation.transition_id, local_ids, index, op
            )
            result = self._apply_remove_transition(
                loaded, sequence, transition_id, None
            )
            _record(buffer, op, result)
            return

        if op == "update_track":
            track_id = self._require_id(operation.track_id, local_ids, index, op)
            request = self._parse_operation(
                UpdateTrackRequest,
                operation.payload,
                index=index,
                label="update_track",
                needs_expected_revision=True,
            )
            result = self._apply_update_track(
                loaded, sequence, track_id, request
            )
            _record(buffer, op, result)
            return

        if op == "add_track":
            request = self._parse_operation(
                AddTrackRequest,
                operation.payload,
                index=index,
                label="add_track",
                needs_expected_revision=True,
            )
            before = {track.id for track in sequence.tracks}
            result = self._apply_add_track(loaded, sequence, request)
            new_ids = {track.id for track in sequence.tracks} - before
            if operation.local_id and new_ids:
                self._register_value_alias(
                    local_ids, operation.local_id, next(iter(new_ids)), index
                )
            _record(buffer, op, result)
            return

        if op == "delete_track":
            track_id = self._require_id(operation.track_id, local_ids, index, op)
            result = self._apply_delete_track(loaded, sequence, track_id, None)
            _record(buffer, op, result)
            return

        if op == "move_item_to_track":
            item_id = self._require_id(operation.item_id, local_ids, index, op)
            payload = _resolve_payload_refs(
                operation.payload, ("track_id",), local_ids
            )
            request = self._parse_operation(
                MoveToTrackRequest,
                payload,
                index=index,
                label="move_item_to_track",
                needs_expected_revision=True,
            )
            result = self._apply_move_item_to_track(
                loaded, sequence, item_id, request
            )
            _record(buffer, op, result)
            return

        if op == "link_group":
            payload = _resolve_payload_refs(
                operation.payload, ("item_ids",), local_ids
            )
            request = self._parse_operation(
                LinkGroupRequest,
                payload,
                index=index,
                label="link_group",
                needs_expected_revision=True,
            )
            result = self._apply_link_group(loaded, sequence, request)
            _record(buffer, op, result)
            return

        if op == "unlink_group":
            group_id = self._require_id(operation.group_id, local_ids, index, op)
            result = self._apply_unlink_group(loaded, sequence, group_id, None)
            _record(buffer, op, result)
            return

        if op == "split_item":
            item_id = self._require_id(operation.item_id, local_ids, index, op)
            request = self._parse_operation(
                SplitClipRequest,
                operation.payload,
                index=index,
                label="split_item",
                needs_expected_revision=True,
            )
            track, item = self._find_item(sequence, item_id)
            self._ensure_track_unlocked(track)
            if item.kind == "text":
                result = self._split_text_locked(
                    loaded, sequence, track, item, request.at_ms, None
                )
            else:
                result = self._split_clip_locked(
                    loaded,
                    sequence,
                    track,
                    item,
                    request.at_ms,
                    linked=request.linked,
                    idempotency_key=None,
                )
            _record(buffer, op, result)
            return

        # Schema Literal blocks unknown ops, but keep a defensive branch.
        raise EditingValidationError(
            [f"第 {index} 个操作类型不支持：{op}"]
        )

    @staticmethod
    def _require_id(
        value: str | None,
        local_ids: dict[str, str],
        index: int,
        op: str,
    ) -> str:
        if not value:
            raise EditingValidationError(
                [f"第 {index} 个操作（{op}）缺少目标 ID"]
            )
        return local_ids.get(value, value)

    @staticmethod
    def _register_alias(
        local_ids: dict[str, str],
        alias: str,
        created_items,
        index: int,
    ) -> None:
        if alias in local_ids:
            raise EditingValidationError(
                [f"第 {index} 个操作的 local_id 重复：{alias}"]
            )
        if not created_items:
            raise EditingValidationError(
                [f"第 {index} 个操作的 local_id 没有对应创建项：{alias}"]
            )
        local_ids[alias] = created_items[0].id

    @staticmethod
    def _register_value_alias(
        local_ids: dict[str, str],
        alias: str,
        value: str,
        index: int,
    ) -> None:
        if alias in local_ids:
            raise EditingValidationError(
                [f"第 {index} 个操作的 local_id 重复：{alias}"]
            )
        local_ids[alias] = value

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


def _resolve_payload_refs(
    payload: dict[str, Any],
    keys: tuple[str, ...],
    local_ids: dict[str, str],
) -> dict[str, Any]:
    data = dict(payload or {})
    for key in keys:
        value = data.get(key)
        if isinstance(value, str):
            data[key] = local_ids.get(value, value)
        elif isinstance(value, list):
            data[key] = [
                local_ids.get(item, item) if isinstance(item, str) else item
                for item in value
            ]
    return data


def _record(buffer: TransactionBuffer, label: str, result: MutationResult) -> None:
    ids = [
        *(item.id for item in result.created_items),
        *(item.id for item in result.updated_items),
        *result.deleted_item_ids,
    ]
    buffer.operations.append(f"{label}:{','.join(ids)}" if ids else label)