from __future__ import annotations

import logging
import shutil
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import (
    EditingDocumentUnrecoverableError,
    EditingItemOverlapError,
    EditingNotFoundError,
    EditingRevisionConflictError,
    EditingSchemaMigrationFailedError,
    EditingSequenceLockedError,
    EditingSnapshotCorruptError,
    EditingTrackLockedError,
    EditingValidationError,
)
from app.editing.bootstrap import build_document, sync_assets
from app.editing.change_log import ChangeLog, diff_documents
from app.editing.drafts import DraftRegistry
from app.editing.ids import new_id
from app.editing.idempotency import IdempotencyLedger
from app.editing.media_probe import PROBE_BACKGROUND
from app.editing.migrations import migrate_document
from app.editing.overlap_guard import TRANSACTION_MUTATED_IDS
from app.editing.projection import find_sequence
from app.editing.schema import (
    EditingAsset,
    EditingDocument,
    EditingItem,
    EditingSequence,
    EditingTrack,
    LastWrite,
    Storyboard,
    TextStyle,
    item_timeline_end_ms,
)
from app.editing.snapshot_store import SnapshotStore
from app.editing.store import EditingStore
from app.editing.text_layout import (
    is_text_position_migrated,
    migrate_text_positions,
)
from app.editing.time import utc_now_iso
from app.editing.validation import collect_warnings, validate_document
from app.editing.workspace_store import WorkspaceStore
from app.models.analysis import AnalysisRun
from app.models.project import Project, ProjectStatus
from app.storage.local import LocalStorageService

logger = logging.getLogger(__name__)

_EDITING_STATUSES = {
    ProjectStatus.CREATED.value,
    ProjectStatus.UPLOADED.value,
    ProjectStatus.ANALYZED.value,
}


@dataclass
class LoadedDocument:
    document: EditingDocument
    recovered_from: str | None = None
    changed: bool = False
    bootstrapped: bool = False
    migrated: bool = False
    before: dict[str, Any] | None = None


@dataclass
class TransactionBuffer:
    """Collected effects of the operations inside one atomic transaction."""

    created_items: list[EditingItem] = field(default_factory=list)
    updated_items: list[EditingItem] = field(default_factory=list)
    deleted_item_ids: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    operation_count: int = 0
    operations: list[str] = field(default_factory=list)


# Per-request transaction scope. ContextVar keeps concurrent FastAPI requests
# from seeing each other's buffers even if they share an EditingService.
TRANSACTION_BUFFER: ContextVar[TransactionBuffer | None] = ContextVar(
    "editing_transaction_buffer", default=None
)

# Who is performing the current write. The workbench UI leaves this at the
# default; agent/tool callers wrap their work in ``service.write_as("agent")``.
WRITE_ACTOR: ContextVar[str] = ContextVar("editing_write_actor", default="user")


def current_actor() -> str:
    return WRITE_ACTOR.get()


@dataclass
class MutationResult:
    document: EditingDocument
    sequence: EditingSequence | None = None
    created_item: EditingItem | None = None
    created_items: list[EditingItem] = field(default_factory=list)
    updated_items: list[EditingItem] = field(default_factory=list)
    deleted_item_id: str | None = None
    deleted_item_ids: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    recovered_from: str | None = None
    idempotent_replay: bool = False
    payload: dict[str, Any] = field(default_factory=dict)


def asset_duration_ms(asset: EditingAsset) -> int | None:
    if asset.analysis.duration_ms is not None:
        return asset.analysis.duration_ms
    if asset.source.probe is not None:
        return asset.source.probe.duration_ms
    return None


class EditingCore:
    def __init__(
        self,
        storage: LocalStorageService,
        *,
        config: Any | None = None,
        lock_timeout_seconds: float = 5.0,
        max_document_bytes: int = 32 * 1024 * 1024,
    ) -> None:
        self.storage = storage
        self.config = config if config is not None else get_settings()
        self.store = EditingStore(
            storage,
            lock_timeout_seconds=lock_timeout_seconds,
            max_document_bytes=max_document_bytes,
        )
        self.change_log = ChangeLog(storage)
        self.idempotency = IdempotencyLedger(storage)
        self.snapshots = SnapshotStore(storage)
        self.workspaces = WorkspaceStore(storage)
        self.drafts = DraftRegistry(
            ttl_seconds=getattr(
                self.config, "editing_draft_ttl_seconds", 1800
            )
        )

    # --- Actor -----------------------------------------------------------

    @contextmanager
    def write_as(self, actor: str) -> Iterator[None]:
        """Tag every write inside this context with ``actor``.

        The default is ``user`` so all existing workbench callers keep their
        current behaviour. Agent tools wrap their execution in
        ``service.write_as("agent")``; provenance, change-log records and
        ``meta.last_write.actor`` all pick up the same value.
        """

        token = WRITE_ACTOR.set(actor or "user")
        try:
            yield
        finally:
            WRITE_ACTOR.reset(token)

    # --- Loading ---------------------------------------------------------

    def _active_runs(self, db: Session, project_id: str) -> dict[str, AnalysisRun]:
        statement = (
            select(AnalysisRun)
            .where(
                AnalysisRun.project_id == project_id,
                AnalysisRun.is_active.is_(True),
            )
            .order_by(AnalysisRun.created_at.desc())
        )
        runs: dict[str, AnalysisRun] = {}
        for run in db.scalars(statement).all():
            runs.setdefault(run.media_id, run)
        return runs

    def _media_paths(
        self, project_id: str, media_files: list[Any]
    ) -> dict[str, Path]:
        paths: dict[str, Path] = {}
        for media in media_files:
            try:
                paths[media.id] = self.storage.get_media_path(
                    project_id, media.file_path
                )
            except Exception:
                continue
        return paths

    @staticmethod
    def _migration_backup_path(
        project_id: str, storage: LocalStorageService, from_version: str
    ):
        stamp = (
            utc_now_iso()
            .replace("-", "")
            .replace(":", "")
            .replace(".", "")
            .replace("T", "")
            .replace("Z", "")
        )
        base = storage.editing_dir(project_id)
        candidate = base / f"project.json.pre-{from_version}.{stamp}"
        index = 1
        while candidate.exists():
            candidate = base / f"project.json.pre-{from_version}.{stamp}-{index}"
            index += 1
        return candidate

    def _backup_before_migration(
        self, project_id: str, source, from_version: str
    ) -> None:
        if source is None or not source.is_file():
            return
        target = self._migration_backup_path(
            project_id, self.storage, from_version
        )
        shutil.copy2(source, target)

    def _snapshot_recovered_document(
        self, document: EditingDocument, entry: Any
    ) -> EditingDocument:
        recovered = document.model_copy(deep=True)
        now = utc_now_iso()
        recovered.meta.revision += 1
        recovered.meta.updated_at = now
        recovered.assets.revision += 1
        for sequence in recovered.sequences:
            sequence.revision += 1
            sequence.updated_at = now
        for storyboard in recovered.storyboards:
            storyboard.revision += 1
            storyboard.updated_at = now
        for transcript in recovered.transcripts:
            transcript.revision += 1
            transcript.updated_at = now
        recovered.meta.last_write = LastWrite(
            revision=recovered.meta.revision,
            transaction_id=new_id("txn"),
            idempotency_key=None,
            actor="system",
            result={
                "operation": "recover",
                "recovered_from": {"type": "snapshot", "id": entry.id},
            },
        )
        return recovered

    def _load_or_bootstrap_locked(
        self, db: Session, project: Project
    ) -> LoadedDocument:
        """Caller must hold the store lock."""
        self.store.cleanup_temp_files(project.id)
        active_runs = self._active_runs(db, project.id)
        media_files = list(project.media_files)
        media_paths = self._media_paths(project.id, media_files)

        if not self.store.document_exists(project.id):
            entry = self.snapshots.latest_entry(project.id)
            if entry is None:
                document = build_document(
                    project,
                    media_files,
                    active_runs,
                    self.config,
                    media_paths=media_paths,
                )
                validate_document(
                    document,
                    storage=self.storage,
                    expected_project_id=project.id,
                    include_warnings=False,
                )
                return LoadedDocument(document, bootstrapped=True, before={})
            try:
                document = self.snapshots.load_snapshot(project.id, entry)
            except EditingSnapshotCorruptError:
                raise
            before = document.model_dump(mode="json")
            document = self._snapshot_recovered_document(document, entry)
            recovered_from = "snapshot"
        else:
            try:
                document, recovered_from = self.store.read_or_recover(project.id)
            except EditingDocumentUnrecoverableError:
                entry = self.snapshots.latest_entry(project.id)
                if entry is None:
                    raise
                document = self.snapshots.load_snapshot(project.id, entry)
                before = document.model_dump(mode="json")
                document = self._snapshot_recovered_document(document, entry)
                recovered_from = "snapshot"
            else:
                before = document.model_dump(mode="json")
                if recovered_from == "backup":
                    document = self.store.recovered_document(document)

        migrated = False
        source_version = document.schema_version
        needs_schema = source_version in {
            "1.0",
            "1.1",
            "1.2",
            "1.3",
            "1.4",
            "1.5",
            "1.6",
        }
        needs_text_layout = not is_text_position_migrated(document)
        if needs_schema or needs_text_layout:
            try:
                if recovered_from is None:
                    self._backup_before_migration(
                        project.id,
                        self.storage.editing_document_path(project.id),
                        source_version,
                    )
                elif recovered_from == "backup":
                    self._backup_before_migration(
                        project.id,
                        self.storage.editing_backup_path(project.id),
                        source_version,
                    )
                if needs_schema:
                    document = migrate_document(document)
                    migrated = True
                if needs_text_layout:
                    document, _ = migrate_text_positions(document)
                    migrated = True
            except Exception as exc:
                logger.exception("Schema migration failed for %s", project.id)
                raise EditingSchemaMigrationFailedError(str(exc)) from exc

        changed = sync_assets(
            document,
            project,
            media_files,
            active_runs,
            media_paths=media_paths,
            ffprobe_bin=getattr(self.config, "ffprobe_bin", None),
        )
        try:
            validate_document(
                document,
                storage=self.storage,
                expected_project_id=project.id,
                include_warnings=False,
            )
        except EditingValidationError as exc:
            if migrated:
                raise EditingSchemaMigrationFailedError("; ".join(exc.issues)) from exc
            raise
        return LoadedDocument(
            document,
            recovered_from=recovered_from,
            changed=changed or migrated,
            migrated=migrated,
            before=before,
        )

    def _persist_loaded_if_needed(self, loaded: LoadedDocument) -> None:
        if not (
            loaded.bootstrapped
            or loaded.changed
            or loaded.recovered_from
            or loaded.migrated
        ):
            return
        backup_current = (
            loaded.recovered_from is None and not loaded.bootstrapped
        )
        written_payload = self.store.write(
            loaded.document, backup_current=backup_current
        )

        before = loaded.before or {}
        last_write = loaded.document.meta.last_write
        last_operation = ""
        if last_write is not None and isinstance(last_write.result, dict):
            last_operation = str(last_write.result.get("operation") or "")
        if loaded.migrated:
            if last_operation == "migrate_text_position":
                op = "migrate_text_position"
                summary = "文字位置迁移到逐条 transform"
                if before.get("schema_version") not in {
                    None,
                    loaded.document.schema_version,
                }:
                    summary += (
                        f"（同时升级 schema 到 "
                        f"{loaded.document.schema_version}）"
                    )
            else:
                op = "migrate_schema"
                summary = (
                    f"工程文件迁移到 schema "
                    f"{loaded.document.schema_version}"
                )
        elif loaded.recovered_from:
            op = "recover"
            summary = f"从 {loaded.recovered_from} 恢复工程文件"
        elif loaded.bootstrapped:
            op = "bootstrap"
            summary = "创建初始工程文件"
        else:
            op = "sync_assets"
            summary = "同步素材与分析缓存"
        after = written_payload
        ops, changed = diff_documents(before, after)
        transaction_id = (
            last_write.transaction_id if last_write is not None else new_id("txn")
        )
        self.change_log.append(
            loaded.document.project_id,
            revision=loaded.document.meta.revision,
            actor="system",
            transaction_id=transaction_id,
            op=op,
            summary=summary,
            ops=ops,
            changed=changed,
            extra={"recovered_from": loaded.recovered_from},
        )
        loaded.changed = False
        loaded.bootstrapped = False
        loaded.migrated = False

    def ensure_document(self, db: Session, project: Project) -> LoadedDocument:
        with self.store.lock(project.id):
            # Read-only loads must not hold the project lock while ffprobe
            # runs. Missing durations are filled by a background probe and
            # picked up on the next read.
            token = PROBE_BACKGROUND.set(True)
            try:
                loaded = self._load_or_bootstrap_locked(db, project)
            finally:
                PROBE_BACKGROUND.reset(token)
            self._persist_loaded_if_needed(loaded)
            return loaded

    def read_document_for_view(self, project_id: str) -> EditingDocument | None:
        """Read the current document without bootstrapping, migrating or writing.

        Director-side context assembly only needs a snapshot of the project.
        Calling :meth:`ensure_document` there would create a default project or
        bump its revision as a side effect, so this method deliberately skips
        ``_load_or_bootstrap_locked`` and never touches the store.
        """

        if not self.store.document_exists(project_id):
            return None
        try:
            document, _recovered_from = self.store.read_or_recover(project_id)
        except EditingDocumentUnrecoverableError:
            logger.warning(
                "Editing document for %s is unreadable; using an empty view",
                project_id,
                exc_info=True,
            )
            return None
        return document

    # --- Write windows ---------------------------------------------------

    def _is_replay(self, loaded: LoadedDocument, key: str | None) -> bool:
        if not key:
            return False
        if self.idempotency.lookup(loaded.document.project_id, key) is not None:
            return True
        last_write = loaded.document.meta.last_write
        return last_write is not None and last_write.idempotency_key == key

    def _begin_any_write(
        self,
        db: Session,
        project: Project,
        *,
        idempotency_key: str | None,
    ) -> tuple[LoadedDocument, bool]:
        loaded = self._load_or_bootstrap_locked(db, project)
        if self._is_replay(loaded, idempotency_key):
            self._persist_loaded_if_needed(loaded)
            return loaded, True
        return loaded, False

    def _begin_write(
        self,
        db: Session,
        project: Project,
        sequence_id: str,
        *,
        expected_revision: int,
        idempotency_key: str | None,
    ) -> tuple[LoadedDocument, EditingSequence, bool]:
        loaded, replay = self._begin_any_write(
            db, project, idempotency_key=idempotency_key
        )
        sequence = self._find_sequence(loaded.document, sequence_id)
        if replay:
            return loaded, sequence, True
        if sequence.revision != expected_revision:
            self._raise_conflict(
                loaded,
                expected=expected_revision,
                current=sequence.revision,
                sequence_id=sequence.id,
            )
        return loaded, sequence, False

    def _begin_document_write(
        self,
        db: Session,
        project: Project,
        *,
        expected_revision: int | None,
        idempotency_key: str | None,
    ) -> tuple[LoadedDocument, bool]:
        loaded, replay = self._begin_any_write(
            db, project, idempotency_key=idempotency_key
        )
        if replay:
            return loaded, True
        current = loaded.document.meta.revision
        if expected_revision is not None and expected_revision != current:
            self._raise_conflict(
                loaded, expected=expected_revision, current=current
            )
        return loaded, False

    def _conflict_changed(
        self,
        project_id: str,
        *,
        expected: int,
        sequence_id: str | None = None,
        target_kind: str | None = None,
        target_id: str | None = None,
    ) -> list[dict[str, Any]]:
        records = self.change_log.all_records(project_id)
        changed: list[dict[str, Any]] = []
        for record in records:
            revision = None
            if sequence_id is not None:
                if record.get("sequence_id") == sequence_id:
                    revision = record.get("sequence_revision")
            elif target_kind == "storyboard":
                if record.get("storyboard_id") == target_id:
                    revision = record.get("storyboard_revision")
            elif target_kind == "transcript":
                if record.get("transcript_id") == target_id:
                    revision = record.get("transcript_revision")
            elif target_kind == "index":
                revision = record.get("index_revision")
            else:
                revision = record.get("revision")
            if not isinstance(revision, int) or revision <= expected:
                continue
            for item in record.get("changed", []):
                changed.append(
                    {
                        "path": item.get("path"),
                        "old": _short(item.get("old")),
                        "new": _short(item.get("new")),
                        "actor": record.get("actor"),
                        "at": record.get("at"),
                    }
                )
                if len(changed) >= 200:
                    return changed
        return changed

    def _raise_conflict(
        self,
        loaded: LoadedDocument,
        *,
        expected: int,
        current: int,
        sequence_id: str | None = None,
        target_kind: str | None = None,
        target_id: str | None = None,
    ) -> None:
        raise EditingRevisionConflictError(
            expected_revision=expected,
            current_revision=current,
            sequence_id=sequence_id,
            target_id=target_id,
            changed=self._conflict_changed(
                loaded.document.project_id,
                expected=expected,
                sequence_id=sequence_id,
                target_kind=target_kind,
                target_id=target_id,
            ),
        )

    def _finalize(
        self,
        loaded: LoadedDocument,
        *,
        operation: str,
        summary: str,
        idempotency_key: str | None,
        sequence: EditingSequence | None = None,
        bump_sequence: bool = False,
        bump_meta: bool = True,
        created_items: list[EditingItem] | None = None,
        updated_items: list[EditingItem] | None = None,
        deleted_item_ids: list[str] | None = None,
        warnings_extra: list[str] | None = None,
        change_extra: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> MutationResult:
        if TRANSACTION_BUFFER.get() is not None:
            # Inside a transaction every per-operation finalize only records
            # its changes. The transaction executor validates and writes once.
            buffer = TRANSACTION_BUFFER.get()
            buffer.operation_count += 1
            buffer.created_items.extend(created_items or [])
            buffer.updated_items.extend(updated_items or [])
            buffer.deleted_item_ids.extend(deleted_item_ids or [])
            for warning in warnings_extra or []:
                if warning not in buffer.warnings:
                    buffer.warnings.append(warning)
            return MutationResult(
                document=loaded.document,
                sequence=sequence,
                created_item=(created_items[0] if created_items else None),
                created_items=list(created_items or []),
                updated_items=list(updated_items or []),
                deleted_item_id=(
                    deleted_item_ids[0] if deleted_item_ids else None
                ),
                deleted_item_ids=list(deleted_item_ids or []),
                warnings=list(warnings_extra or []),
                recovered_from=loaded.recovered_from,
                payload=payload or {},
            )

        document = loaded.document
        now = utc_now_iso()
        recovered = loaded.recovered_from in ("backup", "snapshot")

        if bump_meta and not recovered:
            document.meta.revision += 1
        if bump_sequence and sequence is not None and not recovered:
            sequence.revision += 1
        document.meta.updated_at = now
        if sequence is not None:
            sequence.updated_at = now

        created_items = created_items or []
        updated_items = updated_items or []
        deleted_item_ids = deleted_item_ids or []
        created_ids = [item.id for item in created_items]
        updated_ids = [item.id for item in updated_items]
        transaction_id = new_id("txn")
        result = {
            "operation": operation,
            "created_item_ids": created_ids,
            "updated_item_ids": updated_ids,
            "deleted_item_ids": deleted_item_ids,
        }
        if change_extra:
            result.update(
                {
                    key: value
                    for key, value in change_extra.items()
                    if key.endswith("_id") or key.endswith("_revision")
                }
            )
        document.meta.last_write = LastWrite(
            revision=document.meta.revision,
            transaction_id=transaction_id,
            idempotency_key=idempotency_key,
            actor=current_actor(),
            result=result,
        )

        warnings = validate_document(
            document,
            storage=self.storage,
            expected_project_id=document.project_id,
        )
        for warning in warnings_extra or []:
            if warning not in warnings:
                warnings.append(warning)

        backup_current = loaded.recovered_from is None and not loaded.bootstrapped
        after = self.store.write(
            document,
            backup_current=backup_current,
            record_undo=backup_current,
        )

        before = loaded.before or {}
        ops, changed = diff_documents(before, after)
        extras: dict[str, Any] = dict(change_extra or {})
        if sequence is not None:
            extras.setdefault("sequence_id", sequence.id)
            extras.setdefault("sequence_revision", sequence.revision)
        self.change_log.append(
            document.project_id,
            revision=document.meta.revision,
            actor=current_actor(),
            transaction_id=transaction_id,
            op=operation,
            summary=summary,
            ops=ops,
            changed=changed,
            extra=extras,
        )
        self.idempotency.record(
            document.project_id,
            idempotency_key,
            revision=document.meta.revision,
            result=result,
        )

        return MutationResult(
            document=document,
            sequence=sequence,
            created_item=created_items[0] if created_items else None,
            created_items=created_items,
            updated_items=updated_items,
            deleted_item_id=deleted_item_ids[0] if deleted_item_ids else None,
            deleted_item_ids=deleted_item_ids,
            warnings=warnings,
            recovered_from=loaded.recovered_from,
            payload=payload or {},
        )

    def _replay_result(
        self,
        loaded: LoadedDocument,
        sequence: EditingSequence | None = None,
        *,
        payload: dict[str, Any] | None = None,
    ) -> MutationResult:
        return MutationResult(
            document=loaded.document,
            sequence=sequence,
            warnings=collect_warnings(loaded.document, storage=self.storage),
            recovered_from=loaded.recovered_from,
            idempotent_replay=True,
            payload=payload or {},
        )

    # --- Lookups ---------------------------------------------------------

    @staticmethod
    def _find_sequence(document: EditingDocument, sequence_id: str) -> EditingSequence:
        sequence = find_sequence(document, sequence_id)
        if sequence is None:
            raise EditingNotFoundError("sequence", sequence_id)
        return sequence

    @staticmethod
    def _find_track(sequence: EditingSequence, track_id: str) -> EditingTrack:
        track = next((item for item in sequence.tracks if item.id == track_id), None)
        if track is None:
            raise EditingNotFoundError("track", track_id)
        return track

    @staticmethod
    def _find_item(
        sequence: EditingSequence, item_id: str
    ) -> tuple[EditingTrack, EditingItem]:
        for track in sequence.tracks:
            for item in track.items:
                if item.id == item_id:
                    return track, item
        raise EditingNotFoundError("item", item_id)

    @staticmethod
    def _find_asset(document: EditingDocument, asset_id: str) -> EditingAsset:
        asset = next(
            (item for item in document.assets.items if item.id == asset_id), None
        )
        if asset is None:
            raise EditingNotFoundError("asset", asset_id)
        return asset

    @staticmethod
    def _find_storyboard(document: EditingDocument, storyboard_id: str) -> Storyboard:
        storyboard = next(
            (item for item in document.storyboards if item.id == storyboard_id), None
        )
        if storyboard is None:
            raise EditingNotFoundError("storyboard", storyboard_id)
        return storyboard

    @staticmethod
    def _find_shot(storyboard: Storyboard, shot_id: str):
        shot = next((item for item in storyboard.shots if item.id == shot_id), None)
        if shot is None:
            raise EditingNotFoundError("shot", shot_id)
        return shot

    @staticmethod
    def _find_style(document: EditingDocument, style_id: str) -> TextStyle:
        style = next(
            (item for item in document.text_styles if item.id == style_id), None
        )
        if style is None:
            raise EditingNotFoundError("text_style", style_id)
        return style

    @staticmethod
    def _find_group(sequence: EditingSequence, group_id: str) -> LinkedGroup:
        group = next(
            (item for item in sequence.linked_groups if item.id == group_id), None
        )
        if group is None:
            raise EditingNotFoundError("linked_group", group_id)
        return group

    TRACK_TYPE_ORDER = {
        "video": 0,
        "overlay": 1,
        "audio": 2,
        "subtitle": 3,
    }
    TRACK_TYPE_PREFIX = {
        "video": "V",
        "overlay": "O",
        "audio": "A",
        "subtitle": "S",
    }

    @staticmethod
    def _track_has_room(
        track: EditingTrack, start_ms: int, duration_ms: int
    ) -> bool:
        end_ms = start_ms + max(0, duration_ms)
        for item in track.items:
            if start_ms < item_timeline_end_ms(item) and item.timeline_start_ms < end_ms:
                return False
        return True

    @classmethod
    def _sort_tracks(cls, sequence: EditingSequence) -> None:
        sequence.tracks.sort(
            key=lambda track: (
                cls.TRACK_TYPE_ORDER.get(track.type, 99),
                track.index,
                track.id,
            )
        )

    @classmethod
    def _create_track(
        cls,
        sequence: EditingSequence,
        track_type: str,
        *,
        name: str | None = None,
        index: int | None = None,
    ) -> EditingTrack:
        existing = [track for track in sequence.tracks if track.type == track_type]
        if index is None:
            index = max((track.index for track in existing), default=-1) + 1
        if any(track.index == index for track in existing):
            raise EditingValidationError(
                [f"同类型轨道 index 重复：{track_type}/{index}"],
                message="轨道 index 已存在",
            )
        resolved_name = name or (
            f"{cls.TRACK_TYPE_PREFIX.get(track_type, 'T')}{index + 1}"
        )
        track = EditingTrack(
            id=new_id("trk"),
            type=track_type,
            name=resolved_name,
            index=index,
        )
        sequence.tracks.append(track)
        cls._sort_tracks(sequence)
        return track

    @classmethod
    def _reindex_tracks(cls, sequence: EditingSequence) -> None:
        for track_type in cls.TRACK_TYPE_ORDER:
            tracks = sorted(
                (track for track in sequence.tracks if track.type == track_type),
                key=lambda track: (track.index, track.id),
            )
            for index, track in enumerate(tracks):
                track.index = index

    @classmethod
    def _resolve_track(
        cls,
        sequence: EditingSequence,
        track_type: str,
        track_id: str | None,
        start_ms: int,
        duration_ms: int,
    ) -> EditingTrack:
        type_labels = {
            "video": "视频",
            "overlay": "叠加",
            "audio": "音频",
            "subtitle": "字幕",
        }
        type_label = type_labels.get(track_type, track_type)
        if track_id is not None:
            track = cls._find_track(sequence, track_id)
            if track.type != track_type:
                actual_label = type_labels.get(track.type, track.type)
                raise EditingValidationError(
                    [
                        f"只允许在{type_label}轨添加该类片段"
                        f"（目标轨 {track.id} 是{actual_label}轨）"
                    ],
                    message=(
                        f"目标轨道不支持添加{type_label}片段"
                        f"（目标轨 {track.id} 是{actual_label}轨）"
                    ),
                )
            cls._ensure_track_unlocked(track)
            return track

        candidates = sorted(
            (track for track in sequence.tracks if track.type == track_type),
            key=lambda track: (track.index, track.id),
        )
        usable = [track for track in candidates if not track.state.locked]
        for track in usable:
            if cls._track_has_room(track, start_ms, duration_ms):
                return track
        if candidates and not usable:
            raise EditingTrackLockedError()
        return cls._create_track(sequence, track_type)

    @staticmethod
    def _resolve_video_track(
        sequence: EditingSequence,
        track_id: str | None,
        start_ms: int = 0,
        duration_ms: int = 0,
    ) -> EditingTrack:
        return EditingCore._resolve_track(
            sequence, "video", track_id, start_ms, duration_ms
        )

    @staticmethod
    def _resolve_subtitle_track(
        sequence: EditingSequence,
        track_id: str | None,
        start_ms: int = 0,
        duration_ms: int = 0,
    ) -> EditingTrack:
        return EditingCore._resolve_track(
            sequence, "subtitle", track_id, start_ms, duration_ms
        )

    @staticmethod
    def _audio_track(
        sequence: EditingSequence,
        start_ms: int = 0,
        duration_ms: int = 0,
    ) -> EditingTrack:
        return EditingCore._resolve_track(
            sequence, "audio", None, start_ms, duration_ms
        )

    @staticmethod
    def _ensure_sequence_unlocked(sequence: EditingSequence) -> None:
        if sequence.locked:
            raise EditingSequenceLockedError("序列")

    @staticmethod
    def _ensure_track_unlocked(track: EditingTrack) -> None:
        if track.state.locked:
            raise EditingTrackLockedError()

    @staticmethod
    def _assert_no_overlap(
        track: EditingTrack,
        candidate: EditingItem,
        *,
        ignore_item_id: str | None = None,
        current_revision: int | None = None,
    ) -> None:
        start = candidate.timeline_start_ms
        end = item_timeline_end_ms(candidate)
        transaction_mutated = TRANSACTION_MUTATED_IDS.get()
        for other in track.items:
            if other.id == candidate.id or other.id == ignore_item_id:
                continue
            # The transaction may move/delete this item later in the batch;
            # the final document validation decides whether the batch is valid.
            if other.id in transaction_mutated:
                continue
            other_end = item_timeline_end_ms(other)
            if start < other_end and other.timeline_start_ms < end:
                raise EditingItemOverlapError(
                    path=f"/tracks/{track.id}/items/{candidate.id}/timeline_start_ms",
                    current_revision=current_revision,
                    track_id=track.id,
                    candidate_item_id=candidate.id,
                    conflict_item_id=other.id,
                    conflict_start_ms=other.timeline_start_ms,
                    conflict_end_ms=other_end,
                    candidate_start_ms=start,
                    candidate_end_ms=end,
                )

    def _shot_exists(self, document: EditingDocument, shot_id: str) -> bool:
        return any(
            shot.id == shot_id
            for storyboard in document.storyboards
            for shot in storyboard.shots
        )

    def _beat_exists(self, document: EditingDocument, beat_id: str) -> bool:
        return any(
            beat.id == beat_id
            for storyboard in document.storyboards
            for beat in storyboard.beats
        )

    @staticmethod
    def _sort_track(track: EditingTrack) -> None:
        track.items.sort(key=lambda item: (item.timeline_start_ms, item.id))

    # --- Project status --------------------------------------------------

    def mark_project_editing(self, db: Session, project: Project) -> None:
        if project.status == ProjectStatus.ANALYZING.value:
            return
        if project.status not in _EDITING_STATUSES:
            return
        try:
            project.status = ProjectStatus.EDITING.value
            db.commit()
        except Exception:
            db.rollback()
            logger.exception(
                "Failed to mark project %s as editing; document write is kept",
                project.id,
            )


def _short(value: Any, limit: int = 500) -> Any:
    if isinstance(value, str) and len(value) > limit:
        return value[:limit] + "…"
    return value