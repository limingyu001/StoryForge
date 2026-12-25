"""Replace the bytes behind an existing asset while keeping its IDs.

Used by local "replace / relink" uploads and by online-library re-import.
The MediaFile row and the editing document must both point at the new file;
if the document write fails the DB row is restored and the new file removed.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from fastapi import UploadFile
from sqlalchemy import select, update

from app.core.config import get_settings
from app.models.analysis import AnalysisChunk, AnalysisRun
from app.core.exceptions import EditingValidationError
from app.editing.media_probe import file_sha256, probe_media_file
from app.editing.schema import (
    AssetProbe,
    EditingAsset,
    EditingDocument,
    LibrarySource,
)
from app.models.media_file import MediaFile
from app.models.project import Project
from app.storage.local import LocalStorageService
from app.services.vector_cache import invalidate_project

logger = logging.getLogger(__name__)


@dataclass
class AssetReplaceResult:
    document: EditingDocument
    asset: EditingAsset
    affected_item_ids: list[str]
    warnings: list[str]
    clamped: bool


class AssetContentService:
    def __init__(
        self,
        storage: LocalStorageService,
        editing_service,
        config: Any | None = None,
        proxy_service: Any | None = None,
    ) -> None:
        self.storage = storage
        self.editing_service = editing_service
        self.config = config if config is not None else get_settings()
        self.proxy_service = proxy_service

    @property
    def ffprobe_bin(self) -> str | None:
        return getattr(self.config, "ffprobe_bin", None)

    async def replace_upload(
        self,
        db,
        project: Project,
        asset_id: str,
        upload: UploadFile,
        *,
        clamp: bool = False,
        expected_revision: int | None = None,
    ) -> AssetReplaceResult:
        document, asset = self._locate(db, project, asset_id)
        self._ensure_media(db, project, asset)

        stored = await self.storage.save_video_upload(project.id, upload)
        try:
            if stored.media_type != asset.type:
                raise EditingValidationError(
                    [
                        f"新文件类型是 {stored.media_type}，与素材类型 "
                        f"{asset.type} 不一致"
                    ]
                )
            path = self.storage.get_media_path(project.id, stored.relative_path)
            probe = probe_media_file(path, self.ffprobe_bin)
            # The upload path already hashed the bytes while streaming.
            digest = stored.sha256 or file_sha256(path)
            return self._commit(
                db,
                project,
                asset,
                stored=stored,
                probe=probe,
                sha256=digest,
                name=stored.file_name,
                library=None,
                clamp=clamp,
                expected_revision=expected_revision,
            )
        except Exception:
            self.storage.remove_relative_file(project.id, stored.relative_path)
            raise

    def replace_library_bytes(
        self,
        db,
        project: Project,
        asset: EditingAsset,
        *,
        data: bytes,
        file_name: str,
        kind: str,
        media_type: str,
        new_type: str,
        probe: AssetProbe | None,
        sha256: str,
        name: str | None,
        library: LibrarySource | None,
        clamp: bool = False,
        expected_revision: int | None = None,
    ) -> AssetReplaceResult:
        stored = self.storage.save_library_file(
            project.id,
            data,
            file_name=file_name,
            kind=kind,
            media_type=media_type,
        )
        try:
            if new_type != asset.type:
                raise EditingValidationError(
                    [
                        f"新文件类型是 {new_type}，与素材类型 "
                        f"{asset.type} 不一致"
                    ]
                )
            if probe is None:
                path = self.storage.get_media_path(
                    project.id, stored.relative_path
                )
                probe = probe_media_file(path, self.ffprobe_bin)
            return self._commit(
                db,
                project,
                asset,
                stored=stored,
                probe=probe,
                sha256=sha256,
                name=name,
                library=library,
                clamp=clamp,
                expected_revision=expected_revision,
            )
        except Exception:
            self.storage.remove_relative_file(project.id, stored.relative_path)
            raise

    # --- Internals -------------------------------------------------------

    def _locate(self, db, project: Project, asset_id: str):
        loaded = self.editing_service.ensure_document(db, project)
        document = loaded.document
        asset = next(
            (item for item in document.assets.items if item.id == asset_id),
            None,
        )
        if asset is None:
            from app.core.exceptions import EditingNotFoundError

            raise EditingNotFoundError("asset", asset_id)
        return document, asset

    def _ensure_media(self, db, project: Project, asset: EditingAsset) -> MediaFile:
        media = (
            db.get(MediaFile, asset.source.media_id)
            if asset.source.media_id
            else None
        )
        if media is None or media.project_id != project.id:
            raise EditingValidationError(["素材缺少可替换的媒体文件"])
        return media

    def _commit(
        self,
        db,
        project: Project,
        asset: EditingAsset,
        *,
        stored,
        probe: AssetProbe,
        sha256: str,
        name: str | None,
        library: LibrarySource | None,
        clamp: bool,
        expected_revision: int | None,
    ) -> AssetReplaceResult:
        media = self._ensure_media(db, project, asset)
        old = {
            "file_name": media.file_name,
            "file_path": media.file_path,
            "file_type": media.file_type,
            "file_size": media.file_size,
            "content_sha256": media.content_sha256,
        }
        media.file_name = stored.file_name
        media.file_path = stored.relative_path
        media.file_type = stored.media_type
        media.file_size = stored.size
        media.content_sha256 = sha256
        db.commit()

        try:
            result = self.editing_service.replace_asset_content(
                db,
                project,
                asset.id,
                relative_path=stored.relative_path,
                size_bytes=stored.size,
                sha256=sha256,
                probe=probe,
                name=name,
                library=library,
                clamp=clamp,
                expected_revision=expected_revision,
            )
        except Exception:
            self._restore_media(db, project, media.id, old)
            raise

        if old["file_path"] and old["file_path"] != stored.relative_path:
            try:
                self.storage.remove_relative_file(project.id, old["file_path"])
            except OSError:
                logger.warning(
                    "Failed to remove replaced asset file %s",
                    old["file_path"],
                    exc_info=True,
                )

        self._deactivate_analysis(db, project.id, asset.source.media_id)

        if self.proxy_service is not None:
            keep_old_hashes: set[str] = set()
            old_sha = old.get("content_sha256")
            if old_sha:
                other = db.scalar(
                    select(MediaFile.id)
                    .where(
                        MediaFile.project_id == project.id,
                        MediaFile.content_sha256 == old_sha,
                        MediaFile.id != media.id,
                    )
                    .limit(1)
                )
                if other is not None:
                    keep_old_hashes.add(old_sha)
            try:
                self.proxy_service.replace_media(
                    project.id,
                    media.id,
                    old_content_sha256=old_sha,
                    keep_old_hashes=keep_old_hashes,
                    relative_path=stored.relative_path,
                    file_type=media.file_type,
                    content_sha256=sha256,
                )
            except Exception:  # noqa: BLE001 - proxy refresh is best-effort
                logger.warning(
                    "Failed to refresh preview proxy for replaced media %s/%s",
                    project.id,
                    media.id,
                    exc_info=True,
                )

        stored_asset = next(
            (
                item
                for item in result.document.assets.items
                if item.id == asset.id
            ),
            asset,
        )
        payload = result.payload or {}
        return AssetReplaceResult(
            document=result.document,
            asset=stored_asset,
            affected_item_ids=list(payload.get("affected_item_ids") or []),
            warnings=list(result.warnings),
            clamped=bool(payload.get("clamped")),
        )

    @staticmethod
    def _deactivate_analysis(db, project_id: str, media_id: str | None) -> None:
        """Old analysis describes the previous bytes; keep it inactive."""
        if not media_id:
            return
        try:
            db.execute(
                update(AnalysisRun)
                .where(
                    AnalysisRun.project_id == project_id,
                    AnalysisRun.media_id == media_id,
                )
                .values(is_active=False)
            )
            db.execute(
                update(AnalysisChunk)
                .where(
                    AnalysisChunk.project_id == project_id,
                    AnalysisChunk.media_id == media_id,
                )
                .values(is_active=False)
            )
            db.commit()
            invalidate_project(project_id)
        except Exception:
            db.rollback()
            logger.warning(
                "Failed to deactivate analysis after asset replacement",
                exc_info=True,
            )

    @staticmethod
    def _restore_media(db, project: Project, media_id: str, old: dict) -> None:
        try:
            media = db.get(MediaFile, media_id)
            if media is not None:
                media.file_name = old["file_name"]
                media.file_path = old["file_path"]
                media.file_type = old["file_type"]
                media.file_size = old["file_size"]
                media.content_sha256 = old["content_sha256"]
                db.commit()
        except Exception:
            db.rollback()
            logger.warning(
                "Failed to restore media row after failed asset replacement",
                exc_info=True,
            )