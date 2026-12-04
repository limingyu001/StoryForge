import logging

from fastapi import UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import MediaNotFoundError
from app.models.media_file import MediaFile
from app.models.project import Project, ProjectStatus
from app.storage.local import LocalStorageService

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
        )
        try:
            project.status = ProjectStatus.UPLOADED.value
            db.add(media)
            db.commit()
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