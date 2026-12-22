"""Recording upload and asset rename endpoints for the editing workbench."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy.orm import Session

from app.api.deps import (
    get_editing_service,
    get_project_service,
    get_recording_service,
    get_storage_service,
)
from app.db.session import get_db
from app.editing.projection import build_asset_read
from app.editing.service import EditingService
from app.schemas.recording import (
    RecordingAssetRenameRead,
    RecordingAssetRenameRequest,
    RecordingRead,
)
from app.services.project_service import ProjectService
from app.services.recording_service import (
    RecordingService,
    RecordingServiceError,
    rename_editing_asset,
)
from app.storage.local import LocalStorageService

router = APIRouter(
    prefix="/projects/{project_id}/editing",
    tags=["editing-recordings"],
)


@router.post(
    "/recordings",
    response_model=RecordingRead,
    status_code=status.HTTP_201_CREATED,
    summary="保存浏览器录音为音频素材",
)
async def save_recording(
    project_id: str,
    file: UploadFile = File(...),
    name: str | None = Form(default=None),
    duration_ms: int | None = Form(default=None),
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    recording_service: RecordingService = Depends(get_recording_service),
) -> RecordingRead:
    project = project_service.get_project(db, project_id)
    try:
        result = await recording_service.save_recording(
            db,
            project,
            upload=file,
            name=name,
            duration_ms=duration_ms,
        )
    except RecordingServiceError as exc:
        raise HTTPException(
            status_code=exc.http_status,
            detail=str(exc),
        ) from exc
    return RecordingRead(
        media_id=result.media_id,
        file_name=result.file_name,
        name=result.name,
        duration_ms=result.duration_ms,
        size_bytes=result.size_bytes,
        sample_rate=result.sample_rate,
        channels=result.channels,
    )


@router.patch(
    "/assets/{asset_id}",
    response_model=RecordingAssetRenameRead,
    summary="重命名素材",
)
def rename_asset(
    project_id: str,
    asset_id: str,
    payload: RecordingAssetRenameRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
    storage: LocalStorageService = Depends(get_storage_service),
) -> RecordingAssetRenameRead:
    project = project_service.get_project(db, project_id)
    result = rename_editing_asset(
        editing_service,
        db,
        project,
        asset_id,
        name=payload.name,
        expected_revision=payload.expected_revision,
    )
    editing_service.mark_project_editing(db, project)
    asset_read = build_asset_read(result.asset, result.document, storage)
    return RecordingAssetRenameRead(
        **asset_read.model_dump(),
        revision=result.document.meta.revision,
    )
