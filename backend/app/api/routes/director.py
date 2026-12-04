"""Director job HTTP API.

v1 exposes explicit ``run`` / ``review`` endpoints rather than a background
worker: the state machine already models ``queued -> START``, so swapping in a
worker later only changes who calls ``run_job``.
"""

from __future__ import annotations

from typing import Any, Callable, TypeVar

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_director_service
from app.core.exceptions import (
    DirectorJobConflictError,
    DirectorJobNotFoundError,
    ProjectNotFoundError,
)
from app.db.session import get_db
from app.schemas.director import (
    DirectorJobCreate,
    DirectorJobRead,
    DirectorProgressRead,
    DirectorReview,
)
from app.services.director_service import DirectorService

router = APIRouter(prefix="/projects/{project_id}/director", tags=["director"])

T = TypeVar("T")


def _guard(call: Callable[[], T]) -> T:
    try:
        return call()
    except (DirectorJobNotFoundError, ProjectNotFoundError) as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except DirectorJobConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post(
    "",
    response_model=DirectorJobRead,
    status_code=status.HTTP_201_CREATED,
    summary="创建导演作业（index 可省略，由后端从项目素材与分析结果汇总）",
)
def create_job(
    project_id: str,
    payload: DirectorJobCreate,
    db: Session = Depends(get_db),
    service: DirectorService = Depends(get_director_service),
) -> DirectorJobRead:
    job = _guard(lambda: service.create_job(db, project_id, payload))
    return DirectorJobRead.from_job(job)


@router.get("/jobs", response_model=list[DirectorJobRead])
def list_jobs(
    project_id: str,
    db: Session = Depends(get_db),
    service: DirectorService = Depends(get_director_service),
) -> list[DirectorJobRead]:
    return [DirectorJobRead.from_job(job) for job in service.list_jobs(db, project_id)]


@router.get("/jobs/{job_id}", response_model=DirectorJobRead)
def get_job(
    project_id: str,
    job_id: str,
    db: Session = Depends(get_db),
    service: DirectorService = Depends(get_director_service),
) -> DirectorJobRead:
    job = _guard(lambda: service.get_job(db, project_id, job_id))
    return DirectorJobRead.from_job(job)


@router.get(
    "/jobs/{job_id}/progress",
    response_model=DirectorProgressRead,
    summary="读取作业实时进度（素材数、幕进度、已产出镜头数）",
)
def get_progress(
    project_id: str,
    job_id: str,
    db: Session = Depends(get_db),
    service: DirectorService = Depends(get_director_service),
) -> DirectorProgressRead:
    return _guard(lambda: service.get_progress(db, project_id, job_id))


@router.post("/jobs/{job_id}/run", response_model=DirectorJobRead)
def run_job(
    project_id: str,
    job_id: str,
    db: Session = Depends(get_db),
    service: DirectorService = Depends(get_director_service),
) -> DirectorJobRead:
    job = _guard(lambda: service.run_job(db, project_id, job_id))
    return DirectorJobRead.from_job(job)


@router.get("/jobs/{job_id}/plan", summary="读取导演方案 JSON")
def get_plan(
    project_id: str,
    job_id: str,
    db: Session = Depends(get_db),
    service: DirectorService = Depends(get_director_service),
) -> dict[str, Any]:
    plan = _guard(lambda: service.get_plan(db, project_id, job_id))
    if plan is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="方案尚未生成（作业仍在排队或已失败）",
        )
    return plan


@router.post("/jobs/{job_id}/cancel", response_model=DirectorJobRead)
def cancel_job(
    project_id: str,
    job_id: str,
    db: Session = Depends(get_db),
    service: DirectorService = Depends(get_director_service),
) -> DirectorJobRead:
    job = _guard(lambda: service.cancel_job(db, project_id, job_id))
    return DirectorJobRead.from_job(job)


@router.post("/jobs/{job_id}/review", response_model=DirectorJobRead)
def review_job(
    project_id: str,
    job_id: str,
    payload: DirectorReview,
    db: Session = Depends(get_db),
    service: DirectorService = Depends(get_director_service),
) -> DirectorJobRead:
    job = _guard(
        lambda: service.review_job(
            db,
            project_id,
            job_id,
            approve=payload.approve,
            feedback=payload.feedback,
        )
    )
    return DirectorJobRead.from_job(job)
