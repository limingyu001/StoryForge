from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import (
    EditingItemOverlapError,
    EditingNotFoundError,
    EditingRevisionConflictError,
    EditingSequenceLockedError,
    EditingSourceRangeError,
    EditingTimeRangeError,
    EditingValidationError,
)
from app.editing.bootstrap import build_document, sync_assets
from app.editing.ids import new_id
from app.editing.projection import find_sequence
from app.editing.schema import (
    ClipItem,
    ClipSource,
    EditingAsset,
    EditingDocument,
    EditingSequence,
    EditingTrack,
    LastWrite,
    Provenance,
    item_timeline_duration_ms,
    item_timeline_end_ms,
)
from app.editing.store import EditingStore
from app.editing.time import utc_now_iso
from app.editing.validation import collect_warnings, validate_document
from app.models.analysis import AnalysisRun
from app.models.project import Project, ProjectStatus
from app.schemas.editing import AddClipRequest, SplitClipRequest, UpdateClipRequest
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


@dataclass
class MutationResult:
    document: EditingDocument
    sequence: EditingSequence
    created_item: ClipItem | None = None
    updated_items: list[ClipItem] = field(default_factory=list)
    deleted_item_id: str | None = None
    warnings: list[str] = field(default_factory=list)
    recovered_from: str | None = None
    idempotent_replay: bool = False


def _asset_duration_ms(asset: EditingAsset) -> int | None:
    if asset.analysis.duration_ms is not None:
        return asset.analysis.duration_ms
    if asset.source.probe is not None:
        return asset.source.probe.duration_ms
    return None


class EditingService:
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
            # P0 assumes one active run per media; keep the newest if seed data
            # happens to contain more.
            runs.setdefault(run.media_id, run)
        return runs

    def _load_or_bootstrap_locked(
        self, db: Session, project: Project
    ) -> LoadedDocument:
        """Caller must hold the store lock."""
        self.store.cleanup_temp_files(project.id)
        active_runs = self._active_runs(db, project.id)
        media_files = list(project.media_files)

        if not self.store.document_exists(project.id):
            document = build_document(project, media_files, active_runs, self.config)
            validate_document(
                document,
                storage=self.storage,
                expected_project_id=project.id,
            )
            return LoadedDocument(document, bootstrapped=True)

        document, recovered_from = self.store.read_or_recover(project.id)
        if recovered_from == "backup":
            document = self.store.recovered_document(document)

        changed = sync_assets(document, project, media_files, active_runs)
        validate_document(
            document,
            storage=self.storage,
            expected_project_id=project.id,
        )
        return LoadedDocument(
            document,
            recovered_from=recovered_from,
            changed=changed,
        )

    def _persist_loaded_if_needed(self, loaded: LoadedDocument) -> None:
        if not (loaded.bootstrapped or loaded.changed or loaded.recovered_from):
            return
        # A recovered document must not overwrite the only good backup with the
        # corrupt main file.
        backup_current = (
            loaded.recovered_from is None and not loaded.bootstrapped
        )
        self.store.write(loaded.document, backup_current=backup_current)
        loaded.changed = False
        loaded.bootstrapped = False

    def ensure_document(self, db: Session, project: Project) -> LoadedDocument:
        """GET entry point: create/sync the document and persist if needed."""
        with self.store.lock(project.id):
            loaded = self._load_or_bootstrap_locked(db, project)
            self._persist_loaded_if_needed(loaded)
            return loaded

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
    ) -> tuple[EditingTrack, ClipItem]:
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
        if asset is None or asset.type != "video":
            raise EditingNotFoundError("asset", asset_id)
        return asset

    @staticmethod
    def _resolve_target_track(
        sequence: EditingSequence, track_id: str | None
    ) -> EditingTrack:
        if track_id is None:
            track = next(
                (item for item in sequence.tracks if item.type == "video"), None
            )
            if track is None:
                raise EditingNotFoundError("track", "video")
            return track
        track = EditingService._find_track(sequence, track_id)
        if track.type != "video":
            raise EditingValidationError(
                ["P0 只允许在视频轨添加片段"], message="目标轨道不支持添加片段"
            )
        return track

    @staticmethod
    def _ensure_unlocked(
        sequence: EditingSequence, track: EditingTrack | None = None
    ) -> None:
        if sequence.locked:
            raise EditingSequenceLockedError("序列")
        if track is not None and track.state.locked:
            raise EditingSequenceLockedError("轨道")

    @staticmethod
    def _assert_no_overlap(
        track: EditingTrack,
        candidate: ClipItem,
        *,
        ignore_item_id: str | None = None,
        current_revision: int | None = None,
    ) -> None:
        start = candidate.timeline_start_ms
        end = item_timeline_end_ms(candidate)
        for other in track.items:
            if other.id == candidate.id or other.id == ignore_item_id:
                continue
            other_start = other.timeline_start_ms
            other_end = item_timeline_end_ms(other)
            if start < other_end and other_start < end:
                raise EditingItemOverlapError(
                    path=f"/tracks/{track.id}/items/{candidate.id}/timeline_start_ms",
                    current_revision=current_revision,
                )

    # --- Write window ----------------------------------------------------

    def _begin_write(
        self,
        db: Session,
        project: Project,
        sequence_id: str,
        *,
        expected_revision: int,
        idempotency_key: str | None,
    ) -> tuple[LoadedDocument, EditingSequence, bool]:
        loaded = self._load_or_bootstrap_locked(db, project)
        sequence = self._find_sequence(loaded.document, sequence_id)

        last_write = loaded.document.meta.last_write
        if (
            idempotency_key
            and last_write is not None
            and last_write.idempotency_key == idempotency_key
        ):
            # Replays may still need to persist bootstrap/sync/recovery output,
            # but never re-apply the requested operation.
            self._persist_loaded_if_needed(loaded)
            return loaded, sequence, True

        if sequence.revision != expected_revision:
            raise EditingRevisionConflictError(
                expected_revision=expected_revision,
                current_revision=sequence.revision,
                sequence_id=sequence.id,
            )
        return loaded, sequence, False

    def _finalize(
        self,
        loaded: LoadedDocument,
        sequence: EditingSequence,
        *,
        operation: str,
        idempotency_key: str | None,
        created_item: ClipItem | None,
        updated_items: list[ClipItem],
        deleted_item_id: str | None,
    ) -> MutationResult:
        document = loaded.document
        now = utc_now_iso()
        if loaded.recovered_from == "backup":
            # recovered_document already moved meta/sequence/assets past the
            # backup; fold this operation into the same write instead of
            # bumping revisions twice.
            document.meta.updated_at = now
            sequence.updated_at = now
        else:
            document.meta.revision += 1
            document.meta.updated_at = now
            sequence.revision += 1
            sequence.updated_at = now

        created_ids = [created_item.id] if created_item is not None else []
        updated_ids = [item.id for item in updated_items]
        deleted_ids = [deleted_item_id] if deleted_item_id is not None else []
        document.meta.last_write = LastWrite(
            revision=document.meta.revision,
            transaction_id=new_id("txn"),
            idempotency_key=idempotency_key,
            actor="user",
            result={
                "operation": operation,
                "created_item_ids": created_ids,
                "updated_item_ids": updated_ids,
                "deleted_item_ids": deleted_ids,
            },
        )

        warnings = validate_document(
            document,
            storage=self.storage,
            expected_project_id=document.project_id,
        )
        backup_current = loaded.recovered_from is None and not loaded.bootstrapped
        self.store.write(document, backup_current=backup_current)

        return MutationResult(
            document=document,
            sequence=sequence,
            created_item=created_item,
            updated_items=updated_items,
            deleted_item_id=deleted_item_id,
            warnings=warnings,
            recovered_from=loaded.recovered_from,
        )

    def _replay_result(
        self, loaded: LoadedDocument, sequence: EditingSequence
    ) -> MutationResult:
        return MutationResult(
            document=loaded.document,
            sequence=sequence,
            warnings=collect_warnings(loaded.document, storage=self.storage),
            recovered_from=loaded.recovered_from,
            idempotent_replay=True,
        )

    # --- Operations ------------------------------------------------------

    def add_clip(
        self,
        db: Session,
        project: Project,
        sequence_id: str,
        request: AddClipRequest,
    ) -> MutationResult:
        with self.store.lock(project.id):
            loaded, sequence, replay = self._begin_write(
                db,
                project,
                sequence_id,
                expected_revision=request.expected_revision,
                idempotency_key=request.idempotency_key,
            )
            if replay:
                return self._replay_result(loaded, sequence)

            self._ensure_unlocked(sequence)
            track = self._resolve_target_track(sequence, request.track_id)
            self._ensure_unlocked(sequence, track)
            asset = self._find_asset(loaded.document, request.asset_id)
            known_duration = _asset_duration_ms(asset)

            source_in = request.source_in_ms
            if known_duration is not None and source_in > known_duration:
                raise EditingSourceRangeError(
                    "素材入点超出素材时长",
                    path=f"/tracks/{track.id}/items/source_in_ms",
                    current_revision=sequence.revision,
                )

            if request.source_out_ms is not None:
                source_out = request.source_out_ms
                if known_duration is not None and source_out > known_duration:
                    raise EditingSourceRangeError(
                        "素材出点超出素材时长",
                        path=f"/tracks/{track.id}/items/source_out_ms",
                        current_revision=sequence.revision,
                    )
            elif known_duration is not None:
                source_out = known_duration
            else:
                # Unknown duration: default to 5 seconds, as documented.
                source_out = source_in + 5000

            if source_out <= source_in:
                raise EditingTimeRangeError("素材出点必须大于入点")

            if request.timeline_start_ms is not None:
                timeline_start = request.timeline_start_ms
            else:
                timeline_start = max(
                    (item_timeline_end_ms(item) for item in track.items), default=0
                )

            now = utc_now_iso()
            item = ClipItem(
                id=new_id("itm"),
                kind="clip",
                name=None,
                timeline_start_ms=timeline_start,
                speed=1.0,
                enabled=True,
                source=ClipSource(
                    asset_id=asset.id, in_ms=source_in, out_ms=source_out
                ),
                linked_group_id=None,
                shot_id=None,
                effects=[],
                provenance=Provenance(created_by="user"),
                created_at=now,
                updated_at=now,
            )
            self._assert_no_overlap(
                track, item, current_revision=sequence.revision
            )
            track.items.append(item)
            track.items.sort(key=lambda entry: (entry.timeline_start_ms, entry.id))

            return self._finalize(
                loaded,
                sequence,
                operation="add_clip",
                idempotency_key=request.idempotency_key,
                created_item=item,
                updated_items=[],
                deleted_item_id=None,
            )

    def update_clip(
        self,
        db: Session,
        project: Project,
        sequence_id: str,
        item_id: str,
        request: UpdateClipRequest,
    ) -> MutationResult:
        with self.store.lock(project.id):
            loaded, sequence, replay = self._begin_write(
                db,
                project,
                sequence_id,
                expected_revision=request.expected_revision,
                idempotency_key=request.idempotency_key,
            )
            if replay:
                return self._replay_result(loaded, sequence)

            track, item = self._find_item(sequence, item_id)
            self._ensure_unlocked(sequence, track)

            new_start = (
                request.timeline_start_ms
                if request.timeline_start_ms is not None
                else item.timeline_start_ms
            )
            new_in = (
                request.source_in_ms
                if request.source_in_ms is not None
                else item.source.in_ms
            )
            new_out = (
                request.source_out_ms
                if request.source_out_ms is not None
                else item.source.out_ms
            )
            if new_out <= new_in:
                raise EditingTimeRangeError("素材出点必须大于入点")

            asset = self._find_asset(loaded.document, item.source.asset_id)
            known_duration = _asset_duration_ms(asset)
            if known_duration is not None:
                if new_in > known_duration:
                    raise EditingSourceRangeError(
                        "素材入点超出素材时长",
                        path=f"/tracks/{track.id}/items/{item.id}/source_in_ms",
                        current_revision=sequence.revision,
                    )
                if new_out > known_duration:
                    raise EditingSourceRangeError(
                        "素材出点超出素材时长",
                        path=f"/tracks/{track.id}/items/{item.id}/source_out_ms",
                        current_revision=sequence.revision,
                    )

            candidate = item.model_copy(deep=True)
            candidate.timeline_start_ms = new_start
            candidate.source.in_ms = new_in
            candidate.source.out_ms = new_out
            frame_ms = 1000 / sequence.format.fps
            if item_timeline_duration_ms(candidate) < frame_ms:
                raise EditingTimeRangeError("片段时长至少需要 1 帧")
            self._assert_no_overlap(
                track,
                candidate,
                ignore_item_id=item.id,
                current_revision=sequence.revision,
            )

            now = utc_now_iso()
            item.timeline_start_ms = new_start
            item.source.in_ms = new_in
            item.source.out_ms = new_out
            if request.enabled is not None:
                item.enabled = request.enabled
            item.updated_at = now
            item.provenance.updated_by = "user"
            track.items.sort(key=lambda entry: (entry.timeline_start_ms, entry.id))

            return self._finalize(
                loaded,
                sequence,
                operation="update_clip",
                idempotency_key=request.idempotency_key,
                created_item=None,
                updated_items=[item],
                deleted_item_id=None,
            )

    def split_clip(
        self,
        db: Session,
        project: Project,
        sequence_id: str,
        item_id: str,
        request: SplitClipRequest,
    ) -> MutationResult:
        with self.store.lock(project.id):
            loaded, sequence, replay = self._begin_write(
                db,
                project,
                sequence_id,
                expected_revision=request.expected_revision,
                idempotency_key=request.idempotency_key,
            )
            if replay:
                return self._replay_result(loaded, sequence)

            track, item = self._find_item(sequence, item_id)
            self._ensure_unlocked(sequence, track)

            at_ms = request.at_ms
            start = item.timeline_start_ms
            duration = item_timeline_duration_ms(item)
            end = start + duration
            if not (start < at_ms < end):
                raise EditingTimeRangeError("分割点必须严格位于片段内部")

            fps = sequence.format.fps
            frame_start = round(start * fps / 1000)
            frame_at = round(at_ms * fps / 1000)
            frame_end = round(end * fps / 1000)
            if frame_at - frame_start < 1 or frame_end - frame_at < 1:
                raise EditingTimeRangeError("分割点距离片段边缘不足 1 帧")

            source_split = item.source.in_ms + round(
                (at_ms - start) * item.speed
            )
            if not (item.source.in_ms < source_split < item.source.out_ms):
                raise EditingTimeRangeError("分割后的素材范围不合法")

            now = utc_now_iso()
            right = ClipItem(
                id=new_id("itm"),
                kind="clip",
                name=item.name,
                timeline_start_ms=at_ms,
                speed=item.speed,
                enabled=item.enabled,
                source=ClipSource(
                    asset_id=item.source.asset_id,
                    in_ms=source_split,
                    out_ms=item.source.out_ms,
                ),
                linked_group_id=None,
                shot_id=None,
                effects=list(item.effects),
                provenance=Provenance(created_by="user"),
                created_at=now,
                updated_at=now,
            )

            item.source.out_ms = source_split
            item.updated_at = now
            item.provenance.updated_by = "user"
            track.items.append(right)
            track.items.sort(key=lambda entry: (entry.timeline_start_ms, entry.id))

            return self._finalize(
                loaded,
                sequence,
                operation="split_clip",
                idempotency_key=request.idempotency_key,
                created_item=right,
                updated_items=[item],
                deleted_item_id=None,
            )

    def delete_clip(
        self,
        db: Session,
        project: Project,
        sequence_id: str,
        item_id: str,
        *,
        expected_revision: int,
        idempotency_key: str | None,
    ) -> MutationResult:
        with self.store.lock(project.id):
            loaded, sequence, replay = self._begin_write(
                db,
                project,
                sequence_id,
                expected_revision=expected_revision,
                idempotency_key=idempotency_key,
            )
            if replay:
                return self._replay_result(loaded, sequence)

            track, item = self._find_item(sequence, item_id)
            self._ensure_unlocked(sequence, track)
            track.items = [entry for entry in track.items if entry.id != item_id]

            return self._finalize(
                loaded,
                sequence,
                operation="delete_clip",
                idempotency_key=idempotency_key,
                created_item=None,
                updated_items=[],
                deleted_item_id=item_id,
            )

    # --- Project status --------------------------------------------------

    def mark_project_editing(self, db: Session, project: Project) -> None:
        """Best-effort status update; never undo a successfully written file."""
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