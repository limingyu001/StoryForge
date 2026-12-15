from __future__ import annotations

from app.core.exceptions import EditingValidationError
from app.editing.core import current_actor
from app.editing.schema import EditingItem
from app.editing.time import utc_now_iso
from app.schemas.editing import AddTrackRequest, MoveToTrackRequest
from app.models.project import Project


class TrackMixin:
    def add_track(
        self,
        db,
        project: Project,
        sequence_id: str,
        request: AddTrackRequest,
    ):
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
            return self._apply_add_track(loaded, sequence, request)

    def _apply_add_track(
        self, loaded, sequence, request: AddTrackRequest
    ):
        self._ensure_sequence_unlocked(sequence)
        track = self._create_track(
            sequence,
            request.type,
            name=request.name,
            index=request.index,
        )
        self._sort_tracks(sequence)
        return self._finalize(
            loaded,
            sequence=sequence,
            bump_sequence=True,
            operation="add_track",
            summary=f"添加{track.type}轨道 {track.name}",
            idempotency_key=request.idempotency_key,
            payload={"track": track.model_dump(mode="json")},
            change_extra={"track_id": track.id},
        )

    def delete_track(
        self,
        db,
        project: Project,
        sequence_id: str,
        track_id: str,
        *,
        expected_revision: int,
        idempotency_key: str | None,
    ):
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
            return self._apply_delete_track(
                loaded, sequence, track_id, idempotency_key
            )

    def _apply_delete_track(
        self,
        loaded,
        sequence,
        track_id: str,
        idempotency_key: str | None = None,
    ):
        self._ensure_sequence_unlocked(sequence)
        track = self._find_track(sequence, track_id)
        self._ensure_track_unlocked(track)
        if track.items:
            raise EditingValidationError(
                [f"轨道 {track.name} 仍有片段，不能删除"],
                message="只能删除空轨道",
            )
        peers = [entry for entry in sequence.tracks if entry.type == track.type]
        # Overlay tracks are optional; the rest keep at least one lane.
        if len(peers) <= 1 and track.type != "overlay":
            raise EditingValidationError(
                [f"至少保留一条 {track.type} 轨道"],
                message="不能删除最后一条同类轨道",
            )
        sequence.tracks = [entry for entry in sequence.tracks if entry.id != track.id]
        self._reindex_tracks(sequence)
        self._sort_tracks(sequence)
        return self._finalize(
            loaded,
            sequence=sequence,
            bump_sequence=True,
            operation="delete_track",
            summary=f"删除轨道 {track.name}",
            idempotency_key=idempotency_key,
            payload={"deleted_track_id": track.id},
            change_extra={"track_id": track.id},
        )

    def move_item_to_track(
        self,
        db,
        project: Project,
        sequence_id: str,
        item_id: str,
        request: MoveToTrackRequest,
    ):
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
            return self._apply_move_item_to_track(
                loaded, sequence, item_id, request
            )

    def _apply_move_item_to_track(
        self,
        loaded,
        sequence,
        item_id: str,
        request: MoveToTrackRequest,
    ):
        self._ensure_sequence_unlocked(sequence)
        source_track, item = self._find_item(sequence, item_id)
        self._ensure_track_unlocked(source_track)
        target = self._find_track(sequence, request.track_id)
        self._ensure_track_unlocked(target)

        expected_type = self._track_type_for_item(
            loaded.document, item, source_track
        )
        if target.type != expected_type:
            raise EditingValidationError(
                [f"片段只能移动到 {expected_type} 轨"],
                message="目标轨道类型不匹配",
            )

        new_start = (
            request.timeline_start_ms
            if request.timeline_start_ms is not None
            else item.timeline_start_ms
        )
        delta = new_start - item.timeline_start_ms
        moves = [(target, item, new_start)]
        if delta and item.linked_group_id:
            group = self._find_group(sequence, item.linked_group_id)
            for member_id in group.item_ids:
                if member_id == item.id:
                    continue
                member_track, member = self._find_item(sequence, member_id)
                self._ensure_track_unlocked(member_track)
                start = member.timeline_start_ms + delta
                if start < 0:
                    raise EditingValidationError(["联动片段起点不能为负"])
                moves.append((member_track, member, start))

        for track, moved, start in moves:
            self._assert_no_overlap(
                track,
                moved.model_copy(update={"timeline_start_ms": start}),
                ignore_item_id=moved.id,
                current_revision=sequence.revision,
            )

        if target.id != source_track.id:
            source_track.items = [
                entry for entry in source_track.items if entry.id != item.id
            ]
            target.items.append(item)
        now = utc_now_iso()
        for track, moved, start in moves:
            moved.timeline_start_ms = start
            moved.updated_at = now
            moved.provenance.updated_by = current_actor()
            self._sort_track(track)
        return self._finalize(
            loaded,
            sequence=sequence,
            bump_sequence=True,
            operation="move_item_to_track",
            summary=f"移动片段 {item.id} 到 {target.name}",
            idempotency_key=request.idempotency_key,
            updated_items=[moved for _, moved, _ in moves],
            change_extra={
                "item_id": item.id,
                "from_track_id": source_track.id,
                "to_track_id": target.id,
            },
        )

    def _track_type_for_item(
        self, document, item: EditingItem, current_track=None
    ) -> str:
        if item.kind == "text":
            return "subtitle"
        if item.kind == "overlay":
            return "overlay"
        # A linked audio clip uses a video asset but lives on an audio track;
        # its current track decides which side of the link it represents.
        if current_track is not None and current_track.type == "audio":
            return "audio"
        asset = self._find_asset(document, item.source.asset_id)
        return "audio" if asset.type == "audio" else "video"