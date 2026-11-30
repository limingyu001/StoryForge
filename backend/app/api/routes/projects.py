import mimetypes
import os
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api.deps import get_media_service, get_project_service, get_storage_service
from app.core.exceptions import StorageError
from app.db.session import get_db
from app.schemas.media import MediaFileRead
from app.schemas.project import ProjectCreate, ProjectRead
from app.services.media_service import MediaService
from app.services.project_service import ProjectService
from app.storage.local import LocalStorageService

router = APIRouter(prefix="/projects", tags=["projects"])

_FALLBACK_MEDIA_TYPES = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".avi": "video/x-msvideo",
    ".mkv": "video/x-matroska",
    ".webm": "video/webm",
}


@router.get("", response_model=list[ProjectRead])
def list_projects(
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
) -> list[ProjectRead]:
    return project_service.list_projects(db)


@router.post("", response_model=ProjectRead, status_code=status.HTTP_201_CREATED)
def create_project(
    payload: ProjectCreate,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
) -> ProjectRead:
    return project_service.create_project(db, payload)


@router.get("/{project_id}", response_model=ProjectRead)
def get_project(
    project_id: str,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
) -> ProjectRead:
    return project_service.get_project(db, project_id)


@router.post(
    "/{project_id}/upload",
    response_model=MediaFileRead,
    status_code=status.HTTP_201_CREATED,
)
async def upload_video(
    project_id: str,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    media_service: MediaService = Depends(get_media_service),
) -> MediaFileRead:
    project = project_service.get_project(db, project_id)
    return await media_service.upload_video(db, project, file)


@router.get("/{project_id}/media/{media_id}/content")
def stream_media(
    project_id: str,
    media_id: str,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    media_service: MediaService = Depends(get_media_service),
    storage: LocalStorageService = Depends(get_storage_service),
) -> FileResponse:
    # Ensure the project exists before looking up a file beneath it.
    project_service.get_project(db, project_id)
    media = media_service.get_media(db, project_id, media_id)

    try:
        path = storage.get_media_path(project_id, media.file_path)
    except StorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="素材文件不存在或无法访问",
        ) from exc

    suffix = Path(path).suffix.lower()
    media_type = (
        _FALLBACK_MEDIA_TYPES.get(suffix)
        or mimetypes.guess_type(os.fspath(path))[0]
        or "application/octet-stream"
    )

    # FileResponse supports HTTP Range requests, which the browser video
    # element relies on for seeking.
    return FileResponse(
        path,
        media_type=media_type,
        headers={"Cache-Control": "private, max-age=3600"},
    )