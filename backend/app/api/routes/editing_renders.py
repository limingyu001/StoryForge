from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api.deps import (
    get_editing_service,
    get_project_service,
    get_render_service,
)
from app.db.session import get_db
from app.editing.service import EditingService
from app.rendering.service import RenderService
from app.schemas.editing import RenderJobRead, RenderListRead
from app.services.project_service import ProjectService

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
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
    render_service: RenderService = Depends(get_render_service),
) -> RenderJobRead:
    project = project_service.get_project(db, project_id)
    loaded = editing_service.ensure_document(db, project)
    try:
        job = render_service.start(
            project_id,
            loaded.document,
            revision=loaded.document.meta.revision,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    return RenderJobRead(**job)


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