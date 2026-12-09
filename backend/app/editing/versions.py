from __future__ import annotations

from typing import Any

from app.core.exceptions import (
    EditingDocumentUnrecoverableError,
    EditingNotFoundError,
    EditingSnapshotCorruptError,
)
from app.editing.change_log import diff_documents
from app.editing.ids import new_id
from app.editing.schema import EditingDocument, LastWrite
from app.editing.time import utc_now_iso
from app.editing.validation import validate_document
from app.models.project import Project
from app.schemas.editing import CreateCheckpointRequest, CreateVersionRequest


class VersionMixin:
    @staticmethod
    def _entry_payload(entry) -> dict[str, Any]:
        return {
            "id": entry.id,
            "name": entry.name,
            "description": entry.description,
            "revision": entry.revision,
            "sha256": entry.sha256,
            "created_by": entry.created_by,
            "created_at": entry.created_at,
            "session_id": entry.session_id,
            "expires_at": entry.expires_at,
        }

    def create_version(self, db, project: Project, request: CreateVersionRequest):
        with self.store.lock(project.id):
            loaded = self._load_or_bootstrap_locked(db, project)
            self._persist_loaded_if_needed(loaded)
            index = self.snapshots.read_index(project.id)
            if (
                request.expected_index_revision is not None
                and request.expected_index_revision != index.revision
            ):
                self._raise_conflict(
                    loaded,
                    expected=request.expected_index_revision,
                    current=index.revision,
                    target_kind="index",
                    target_id="index",
                )
            entry, index_revision = self.snapshots.create_version(
                project.id,
                loaded.document,
                name=request.name,
                description=request.description,
            )
            return {
                "revision": loaded.document.meta.revision,
                "index_revision": index_revision,
                "version": self._entry_payload(entry),
            }

    def list_versions(self, project: Project):
        with self.store.lock(project.id):
            return [
                self._entry_payload(entry)
                for entry in self.snapshots.list_versions(project.id)
            ]

    def delete_version(self, project: Project, version_id: str):
        with self.store.lock(project.id):
            deleted = self.snapshots.delete(project.id, "version", version_id)
            if not deleted:
                raise EditingNotFoundError("version", version_id)
            index = self.snapshots.read_index(project.id)
            return {"index_revision": index.revision, "deleted": True}

    def create_checkpoint(
        self, db, project: Project, request: CreateCheckpointRequest
    ):
        with self.store.lock(project.id):
            loaded = self._load_or_bootstrap_locked(db, project)
            self._persist_loaded_if_needed(loaded)
            index = self.snapshots.read_index(project.id)
            if (
                request.expected_index_revision is not None
                and request.expected_index_revision != index.revision
            ):
                self._raise_conflict(
                    loaded,
                    expected=request.expected_index_revision,
                    current=index.revision,
                    target_kind="index",
                    target_id="index",
                )
            entry, index_revision = self.snapshots.create_checkpoint(
                project.id,
                loaded.document,
                name=request.name,
                session_id=request.session_id,
            )
            return {
                "revision": loaded.document.meta.revision,
                "index_revision": index_revision,
                "checkpoint": self._entry_payload(entry),
            }

    def list_checkpoints(self, project: Project):
        with self.store.lock(project.id):
            return [
                self._entry_payload(entry)
                for entry in self.snapshots.list_checkpoints(project.id)
            ]

    def delete_checkpoint(self, project: Project, checkpoint_id: str):
        with self.store.lock(project.id):
            deleted = self.snapshots.delete(
                project.id, "checkpoint", checkpoint_id
            )
            if not deleted:
                raise EditingNotFoundError("checkpoint", checkpoint_id)
            index = self.snapshots.read_index(project.id)
            return {"index_revision": index.revision, "deleted": True}

    def restore_version(self, db, project: Project, version_id: str):
        return self._restore_entry(db, project, "version", version_id)

    def restore_checkpoint(self, db, project: Project, checkpoint_id: str):
        return self._restore_entry(db, project, "checkpoint", checkpoint_id)

    def _restore_entry(
        self, db, project: Project, kind: str, entry_id: str
    ) -> dict[str, Any]:
        with self.store.lock(project.id):
            current: EditingDocument | None = None
            loaded = None
            try:
                loaded = self._load_or_bootstrap_locked(db, project)
                current = loaded.document
            except (EditingDocumentUnrecoverableError, EditingSnapshotCorruptError):
                current = None
            entry, _ = self.snapshots.find_entry(project.id, kind, entry_id)
            if entry is None:
                raise EditingNotFoundError(kind, entry_id)
            snapshot_document = self.snapshots.load_snapshot(project.id, entry)
            restored = self._merge_restored(current, snapshot_document)
            warnings: list[str] = []
            if current is None:
                warnings.append("当前主文件不可用，已直接使用快照内容")
            backup_current = bool(
                loaded is not None
                and loaded.recovered_from is None
                and not loaded.bootstrapped
            )
            before = (
                current.model_dump(mode="json")
                if current is not None
                else snapshot_document.model_dump(mode="json")
            )
            validate_document(
                restored,
                storage=self.storage,
                expected_project_id=project.id,
                include_warnings=False,
            )
            self.store.write(
                restored,
                backup_current=backup_current,
                record_undo=backup_current,
            )
            after = restored.model_dump(mode="json")
            ops, changed = diff_documents(before, after)
            restored_from = {
                "type": kind,
                "id": entry.id,
                "revision": entry.revision,
            }
            self.change_log.append(
                project.id,
                revision=restored.meta.revision,
                actor="system",
                transaction_id=restored.meta.last_write.transaction_id
                if restored.meta.last_write is not None
                else new_id("txn"),
                op="restore",
                summary=f"恢复{kind} {entry.id}",
                ops=ops,
                changed=changed,
                extra={"restored_from": restored_from},
            )
            return {
                "revision": restored.meta.revision,
                "restored_from": restored_from,
                "warnings": warnings,
            }

    @staticmethod
    def _merge_director_binding(
        current: EditingDocument, restored: EditingDocument
    ) -> None:
        """Keep the first-cut binding alive across undo/version restore.

        A snapshot may predate the director binding entirely, or may be older
        than the latest applied detail instructions. Restoring the timeline must
        not silently orphan the director session:

        * if the snapshot has no binding, keep the current binding but mark it
          for reconciliation;
        * if both have one, restore the snapshot's map/list, filling missing
          identity fields from the current binding.
        """

        current_binding = (
            current.extensions.get("director") if current.extensions else None
        )
        if not isinstance(current_binding, dict):
            return
        restored_binding = (
            restored.extensions.get("director") if restored.extensions else None
        )
        if not isinstance(restored_binding, dict):
            preserved = dict(current_binding)
            preserved["needs_reconcile"] = True
            # The timeline moved back to a version that predates the detail
            # instructions, so their records no longer describe the edit.
            preserved["applied_detail_instruction_ids"] = []
            preserved.pop("applied_detail_instructions", None)
            if isinstance(preserved.get("shot_map"), dict):
                preserved["shot_map"] = _prune_binding_shot_map(
                    preserved["shot_map"], restored
                )
            restored.extensions["director"] = preserved
            return

        merged = dict(current_binding)
        merged.update(restored_binding)
        for key in ("session_id", "plan_job_id", "first_cut_at"):
            if not merged.get(key):
                merged[key] = current_binding.get(key)
        merged["applied_detail_instruction_ids"] = list(
            restored_binding.get("applied_detail_instruction_ids")
            or restored_binding.get("applied_detail_instructions")
            or []
        )
        if isinstance(merged.get("shot_map"), dict):
            merged["shot_map"] = _prune_binding_shot_map(
                merged["shot_map"], restored
            )
            if current_binding.get("shot_map") and not merged["shot_map"]:
                # Undoing the first cut removes every bound item. Keep the
                # session/job metadata but disable the stale map so the next
                # director turn knows a rebind is required.
                merged["needs_reconcile"] = True
        restored.extensions["director"] = merged

    def _merge_restored(
        self, current: EditingDocument | None, snapshot: EditingDocument
    ) -> EditingDocument:
        restored = snapshot.model_copy(deep=True)
        now = utc_now_iso()
        if current is not None:
            self._merge_director_binding(current, restored)
            restored.meta.name = current.meta.name
            restored.meta.description = current.meta.description
            restored.meta.status = current.meta.status
            restored.meta.created_at = current.meta.created_at
            restored.meta.created_by = current.meta.created_by
            restored.meta.app_version = current.meta.app_version
            restored.meta.revision = current.meta.revision + 1
            restored.assets.revision = max(
                current.assets.revision + 1, restored.assets.revision + 1
            )
            current_sequences = {item.id: item for item in current.sequences}
            for sequence in restored.sequences:
                existing = current_sequences.get(sequence.id)
                sequence.revision = (
                    existing.revision + 1
                    if existing is not None
                    else sequence.revision + 1
                )
                sequence.updated_at = now
            current_storyboards = {item.id: item for item in current.storyboards}
            for storyboard in restored.storyboards:
                existing = current_storyboards.get(storyboard.id)
                storyboard.revision = (
                    existing.revision + 1
                    if existing is not None
                    else storyboard.revision + 1
                )
                storyboard.updated_at = now
            current_transcripts = {item.id: item for item in current.transcripts}
            for transcript in restored.transcripts:
                existing = current_transcripts.get(transcript.id)
                transcript.revision = (
                    existing.revision + 1
                    if existing is not None
                    else transcript.revision + 1
                )
                transcript.updated_at = now
        else:
            restored.meta.revision += 1
            restored.assets.revision += 1
            for sequence in restored.sequences:
                sequence.revision += 1
                sequence.updated_at = now
            for storyboard in restored.storyboards:
                storyboard.revision += 1
                storyboard.updated_at = now
            for transcript in restored.transcripts:
                transcript.revision += 1
                transcript.updated_at = now
        restored.meta.updated_at = now
        restored.meta.last_write = LastWrite(
            revision=restored.meta.revision,
            transaction_id=new_id("txn"),
            idempotency_key=None,
            actor="system",
            result={"operation": "restore"},
        )
        return restored

    def get_changes(
        self,
        db,
        project: Project,
        *,
        since_revision: int,
        limit: int = 100,
    ) -> dict[str, Any]:
        with self.store.lock(project.id):
            loaded = self._load_or_bootstrap_locked(db, project)
            self._persist_loaded_if_needed(loaded)
            current = loaded.document.meta.revision
            changes = self.change_log.read_since(
                project.id,
                since_revision,
                current_revision=current,
                limit=limit,
            )
            return {
                "since_revision": since_revision,
                "current_revision": current,
                "changes": changes,
            }


def _prune_binding_shot_map(shot_map, document) -> dict:
    """Drop item ids that no longer exist after an undo/version restore.

    The binding metadata itself (session/job/plan) is preserved by the caller.
    A shot whose items are gone is marked ``missing``; if every shot loses its
    items, the map is cleared so ``binding_ready`` becomes false and the next
    director turn asks for a rebind.
    """

    existing = {
        item.id
        for sequence in document.sequences
        for track in sequence.tracks
        for item in track.items
    }
    pruned: dict[str, dict] = {}
    for shot_key, raw in shot_map.items():
        if not isinstance(raw, dict):
            continue
        entry = dict(raw)
        for field in ("clip_item_ids", "text_item_ids", "item_ids"):
            value = entry.get(field)
            if isinstance(value, list):
                entry[field] = [
                    item_id for item_id in value if item_id in existing
                ]
        if not any(
            entry.get(field)
            for field in ("clip_item_ids", "text_item_ids", "item_ids")
        ):
            entry["status"] = "missing"
        pruned[shot_key] = entry
    if pruned and not any(
        any(
            entry.get(field)
            for field in ("clip_item_ids", "text_item_ids", "item_ids")
        )
        for entry in pruned.values()
    ):
        return {}
    return pruned
