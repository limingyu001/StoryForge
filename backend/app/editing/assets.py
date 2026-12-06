from __future__ import annotations

from app.core.exceptions import EditingNotFoundError, EditingValidationError
from app.editing.schema import EditingAsset
from app.editing.time import utc_now_iso
from app.models.project import Project


class AssetMixin:
    """Project-level asset changes that keep the editing document consistent."""

    def add_library_asset(
        self,
        db,
        project: Project,
        asset: EditingAsset,
        *,
        expected_revision: int | None = None,
        idempotency_key: str | None = None,
    ):
        """Add an already-downloaded online-library asset to the project.

        The caller is responsible for creating the backing ``MediaFile`` row
        and writing the file. This method only updates the editing document so
        the asset appears in the project asset pool and can be dropped on the
        timeline.
        """

        library_id = (
            asset.source.library.asset_id
            if asset.source.library is not None
            else None
        )
        if not library_id:
            raise EditingValidationError(["素材库素材缺少 library asset_id"])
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
            if library_id:
                existing = next(
                    (
                        item
                        for item in document.assets.items
                        if item.source.library is not None
                        and item.source.library.asset_id == library_id
                    ),
                    None,
                )
                if existing is not None:
                    return self._replay_result(
                        loaded,
                        payload={
                            "asset_id": existing.id,
                            "library_asset_id": library_id,
                            "already_imported": True,
                        },
                    )

            # ``sync_assets`` may have just created a generic asset for the
            # MediaFile that backs this import. Replace it with the richer
            # library-sourced asset instead of leaving two rows for one media.
            if asset.source.media_id:
                document.assets.items = [
                    item
                    for item in document.assets.items
                    if not (
                        item.source.media_id == asset.source.media_id
                        and (
                            item.source.library is None
                            or item.source.library.asset_id != library_id
                        )
                    )
                ]

            if any(item.id == asset.id for item in document.assets.items):
                raise EditingValidationError([f"素材 ID 已存在：{asset.id}"])

            document.assets.items.append(asset)
            document.assets.revision += 1
            now = utc_now_iso()
            asset.created_at = now
            asset.updated_at = now

            return self._finalize(
                loaded,
                operation="import_library_asset",
                summary=f"导入素材库素材 {asset.name}",
                idempotency_key=idempotency_key,
                payload={
                    "asset_id": asset.id,
                    "library_asset_id": library_id,
                    "already_imported": False,
                },
                change_extra={"asset_id": asset.id},
            )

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
                if (
                    item.kind == "clip"
                    and item.source.asset_id == asset.id
                )
                or (
                    item.kind == "overlay"
                    and (
                        item.asset_id == asset.id
                        or (
                            item.art_text is not None
                            and item.art_text.template_asset_id == asset.id
                        )
                    )
                )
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