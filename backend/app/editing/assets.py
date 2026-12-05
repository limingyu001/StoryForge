from __future__ import annotations

from app.core.exceptions import EditingNotFoundError, EditingValidationError
from app.editing.time import utc_now_iso
from app.models.project import Project


class AssetMixin:
    """Project-level asset removal that keeps the editing document consistent."""

    def remove_media_asset(
        self,
        db,
        project: Project,
        media_id: str,
        *,
        expected_revision: int | None = None,
        idempotency_key: str | None = None,
    ):
        with self.store.lock(project.id):
            loaded, replay = self._begin_document_write(
                db,
                project,
                expected_revision=expected_revision,
                idempotency_key=idempotency_key,
            )
            if replay:
                return self._replay_result(loaded)
            document = loaded.document
            asset = next(
                (
                    item
                    for item in document.assets.items
                    if item.source.media_id == media_id
                ),
                None,
            )
            if asset is None:
                raise EditingNotFoundError("asset", media_id)

            in_use = [
                item.id
                for sequence in document.sequences
                for track in sequence.tracks
                for item in track.items
                if item.kind == "clip" and item.source.asset_id == asset.id
            ]
            if in_use:
                raise EditingValidationError(
                    [
                        f"素材仍被 {len(in_use)} 个时间线片段使用："
                        + "、".join(in_use[:5])
                    ],
                    message="素材仍在使用中，请先从时间线删除对应片段",
                )

            now = utc_now_iso()
            document.assets.items = [
                item for item in document.assets.items if item.id != asset.id
            ]
            document.assets.revision += 1

            removed_transcripts = {
                transcript.id
                for transcript in document.transcripts
                if transcript.asset_id == asset.id
            }
            document.transcripts = [
                transcript
                for transcript in document.transcripts
                if transcript.asset_id != asset.id
            ]
            if removed_transcripts:
                for sequence in document.sequences:
                    for track in sequence.tracks:
                        for item in track.items:
                            if item.kind != "text" or item.text.source_ref is None:
                                continue
                            if item.text.source_ref.transcript_id in removed_transcripts:
                                item.text.source_ref = None
                                item.updated_at = now

            for storyboard in document.storyboards:
                changed = False
                for shot in storyboard.shots:
                    kept = [
                        candidate
                        for candidate in shot.candidate_refs
                        if candidate.asset_id != asset.id
                    ]
                    if len(kept) != len(shot.candidate_refs):
                        shot.candidate_refs = kept
                        shot.updated_at = now
                        changed = True
                if changed:
                    storyboard.revision += 1

            return self._finalize(
                loaded,
                operation="remove_asset",
                summary=f"移除素材 {asset.name}",
                idempotency_key=idempotency_key,
                payload={
                    "deleted_asset_id": asset.id,
                    "media_id": media_id,
                    "removed_transcript_ids": sorted(removed_transcripts),
                },
                change_extra={
                    "asset_id": asset.id,
                    "media_id": media_id,
                },
            )