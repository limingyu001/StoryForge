import logging

from fastapi import UploadFile
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.exceptions import MediaNotFoundError
from app.models.analysis import (
    AnalysisChunk,
    AnalysisDocument,
    AnalysisRun,
    EngineStatus,
    IndexStatus,
)
from app.models.media_file import MediaFile
from app.models.project import Project, ProjectStatus
from app.storage.local import LocalStorageService
from app.services.vector_cache import invalidate_project

logger = logging.getLogger(__name__)


class MediaService:
    def __init__(self, storage: LocalStorageService) -> None:
        self.storage = storage

    async def upload_video(self, db: Session, project: Project, upload: UploadFile) -> MediaFile:
        stored = await self.storage.save_video_upload(project.id, upload)

        media = MediaFile(
            project_id=project.id,
            file_name=stored.file_name,
            file_path=stored.relative_path,
            file_type=stored.media_type,
            file_size=stored.size,
            content_sha256=stored.sha256,
        )
        try:
            project.status = ProjectStatus.UPLOADED.value
            db.add(media)
            db.commit()
            invalidate_project(project.id)
            db.refresh(media)
        except Exception:
            db.rollback()
            logger.exception("Failed to persist uploaded media; removing stored file")
            self.storage.remove_relative_file(project.id, stored.relative_path)
            raise

        return media

    def get_media(self, db: Session, project_id: str, media_id: str) -> MediaFile:
        statement = select(MediaFile).where(
            MediaFile.id == media_id,
            MediaFile.project_id == project_id,
        )
        media = db.scalar(statement)
        if media is None:
            raise MediaNotFoundError(media_id)
        return media

    def assert_deletable(self, db: Session, media: MediaFile) -> None:
        active = db.scalar(
            select(AnalysisRun.id)
            .where(
                AnalysisRun.media_id == media.id,
                (
                    AnalysisRun.engine_status.in_(
                        [EngineStatus.QUEUED.value, EngineStatus.RUNNING.value]
                    )
                    | (AnalysisRun.index_status == IndexStatus.INDEXING.value)
                ),
            )
            .limit(1)
        )
        if active is not None:
            raise ValueError("素材正在分析中，请等待分析完成或取消后再删除")

    def delete_media(
        self, db: Session, project: Project, media: MediaFile
    ) -> None:
        self.assert_deletable(db, media)
        media_id = media.id
        relative_path = media.file_path
        run_ids = list(
            db.scalars(
                select(AnalysisRun.id).where(AnalysisRun.media_id == media.id)
            )
        )
        db.execute(
            delete(AnalysisChunk).where(
                AnalysisChunk.project_id == project.id,
                AnalysisChunk.media_id == media.id,
            )
        )
        if run_ids:
            db.execute(
                delete(AnalysisDocument).where(
                    AnalysisDocument.run_id.in_(run_ids)
                )
            )
            db.execute(
                delete(AnalysisRun).where(AnalysisRun.id.in_(run_ids))
            )
        db.delete(media)
        db.flush()
        remaining = db.scalar(
            select(func.count(MediaFile.id)).where(
                MediaFile.project_id == project.id
            )
        )
        if not remaining:
            project.status = ProjectStatus.CREATED.value
        db.commit()
        invalidate_project(project.id)

        try:
            self.storage.remove_media_artifacts(
                project.id,
                media_id=media_id,
                relative_path=relative_path,
                run_ids=run_ids,
            )
        except OSError:
            logger.warning(
                "Failed to remove media artifacts for %s/%s",
                project.id,
                media_id,
                exc_info=True,
            )