from __future__ import annotations

import re

from fastapi import APIRouter, Body, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session

from app.api.deps import (
    get_editing_service,
    get_project_service,
    get_render_service,
    get_storage_service,
)
from app.db.session import get_db
from app.editing.ids import COVER_ID_PATTERN, new_id
from app.editing.service import EditingService
from app.rendering.covers import CoverImageError, normalize_cover_upload
from app.rendering.service import RenderService
from app.schemas.editing import (
    CoverPreviewRequest,
    CoverUploadRead,
    RenderCreateRequest,
    RenderJobRead,
    RenderListRead,
)
from app.services.project_service import ProjectService
from app.storage.local import LocalStorageService

router = APIRouter(
    prefix="/projects/{project_id}/editing",
    tags=["editing"],
)


@router.post(
    "/renders",
    response_model=RenderJobRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def start_render(
    project_id: str,
    payload: RenderCreateRequest | None = Body(default=None),
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
    render_service: RenderService = Depends(get_render_service),
) -> RenderJobRead:
    project = project_service.get_project(db, project_id)
    loaded = editing_service.ensure_document(db, project)
    cover = (
        payload.cover.model_dump(mode="json")
        if payload is not None and payload.cover is not None
        else None
    )
    try:
        job = render_service.start(
            project_id,
            loaded.document,
            revision=loaded.document.meta.revision,
            cover=cover,
            width=payload.width if payload is not None else None,
            height=payload.height if payload is not None else None,
            fps=payload.fps if payload is not None else None,
            video_bitrate_kbps=(
                payload.video_bitrate_kbps if payload is not None else None
            ),
            quality=payload.quality if payload is not None else "standard",
            start_ms=payload.start_ms if payload is not None else None,
            end_ms=payload.end_ms if payload is not None else None,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    return RenderJobRead(**job)


@router.post(
    "/renders/covers",
    response_model=CoverUploadRead,
    status_code=status.HTTP_201_CREATED,
)
async def upload_cover_image(
    project_id: str,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    storage: LocalStorageService = Depends(get_storage_service),
) -> CoverUploadRead:
    project_service.get_project(db, project_id)
    limit = min(storage.max_upload_size_bytes, 32 * 1024 * 1024)
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="封面图片不能超过 32 MB",
        )
    try:
        normalized = normalize_cover_upload(data)
    except CoverImageError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    cover_id = new_id("cvr")
    storage.save_cover_image(project_id, cover_id, normalized)
    return CoverUploadRead(cover_id=cover_id)


@router.get("/renders/covers/{cover_id}/file")
def read_cover_image(
    project_id: str,
    cover_id: str,
    project_service: ProjectService = Depends(get_project_service),
    storage: LocalStorageService = Depends(get_storage_service),
    db: Session = Depends(get_db),
) -> FileResponse:
    project_service.get_project(db, project_id)
    if not re.fullmatch(COVER_ID_PATTERN, cover_id):
        raise HTTPException(status_code=404, detail="封面图片不存在")
    path = storage.cover_image_path(project_id, cover_id)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="封面图片不存在")
    return FileResponse(path, media_type="image/jpeg")


@router.post("/renders/cover-preview")
def preview_cover_frame(
    project_id: str,
    payload: CoverPreviewRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
    render_service: RenderService = Depends(get_render_service),
) -> Response:
    project = project_service.get_project(db, project_id)
    loaded = editing_service.ensure_document(db, project)
    try:
        image = render_service.preview_cover(
            project_id,
            loaded.document,
            payload.time_ms,
            width=payload.width,
            height=payload.height,
        )
    except Exception as exc:  # noqa: BLE001 - surface a usable message
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"封面截取失败：{exc}",
        ) from exc
    return Response(content=image, media_type="image/png")


@router.get("/renders/{job_id}/cover")
def download_cover(
    project_id: str,
    job_id: str,
    project_service: ProjectService = Depends(get_project_service),
    render_service: RenderService = Depends(get_render_service),
    db: Session = Depends(get_db),
) -> FileResponse:
    project_service.get_project(db, project_id)
    path = render_service.cover_output_path(project_id, job_id)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="封面尚未生成")
    return FileResponse(
        path,
        media_type="image/jpeg",
        filename=f"storyforge-{job_id}-cover.jpg",
    )


@router.get("/renders", response_model=RenderListRead)
def list_renders(
    project_id: str,
    project_service: ProjectService = Depends(get_project_service),
    render_service: RenderService = Depends(get_render_service),
    db: Session = Depends(get_db),
) -> RenderListRead:
    project_service.get_project(db, project_id)
    return RenderListRead(
        jobs=[RenderJobRead(**job) for job in render_service.list_jobs(project_id)]
    )


@router.get("/renders/{job_id}", response_model=RenderJobRead)
def get_render(
    project_id: str,
    job_id: str,
    project_service: ProjectService = Depends(get_project_service),
    render_service: RenderService = Depends(get_render_service),
    db: Session = Depends(get_db),
) -> RenderJobRead:
    project_service.get_project(db, project_id)
    job = render_service.get_job(project_id, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="渲染任务不存在")
    return RenderJobRead(**job)


@router.get("/renders/{job_id}/file")
def download_render(
    project_id: str,
    job_id: str,
    project_service: ProjectService = Depends(get_project_service),
    render_service: RenderService = Depends(get_render_service),
    db: Session = Depends(get_db),
) -> FileResponse:
    project_service.get_project(db, project_id)
    job = render_service.get_job(project_id, job_id)
    if job is None or job.get("status") != "completed":
        raise HTTPException(status_code=404, detail="渲染文件尚未生成")
    path = render_service.output_path(project_id, job_id)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="渲染文件不存在")
    return FileResponse(
        path,
        media_type="video/mp4",
        filename=f"storyforge-{job_id}.mp4",
    )