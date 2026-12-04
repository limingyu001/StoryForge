from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_editing_service, get_project_service
from app.db.session import get_db
from app.editing.service import EditingService
from app.schemas.editing import (
    ChangeFeedRead,
    CheckpointCreateRead,
    CreateCheckpointRequest,
    CreateVersionRequest,
    RestoreRead,
    VersionCreateRead,
    VersionEntryRead,
)
from app.services.project_service import ProjectService

router = APIRouter(
    prefix="/projects/{project_id}/editing",
    tags=["editing"],
)


@router.get("/versions", response_model=list[VersionEntryRead])
def list_versions(
    project_id: str,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> list[VersionEntryRead]:
    project = project_service.get_project(db, project_id)
    return [VersionEntryRead(**entry) for entry in editing_service.list_versions(project)]


@router.post(
    "/versions",
    response_model=VersionCreateRead,
    status_code=status.HTTP_201_CREATED,
)
def create_version(
    project_id: str,
    payload: CreateVersionRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> VersionCreateRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.create_version(db, project, payload)
    return VersionCreateRead(**result)


@router.post("/versions/{version_id}/restore", response_model=RestoreRead)
def restore_version(
    project_id: str,
    version_id: str,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> RestoreRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.restore_version(db, project, version_id)
    return RestoreRead(**result)


@router.delete("/versions/{version_id}")
def delete_version(
    project_id: str,
    version_id: str,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> dict[str, Any]:
    project = project_service.get_project(db, project_id)
    return editing_service.delete_version(project, version_id)


@router.get("/checkpoints", response_model=list[VersionEntryRead])
def list_checkpoints(
    project_id: str,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> list[VersionEntryRead]:
    project = project_service.get_project(db, project_id)
    return [
        VersionEntryRead(**entry)
        for entry in editing_service.list_checkpoints(project)
    ]


@router.post(
    "/checkpoints",
    response_model=CheckpointCreateRead,
    status_code=status.HTTP_201_CREATED,
)
def create_checkpoint(
    project_id: str,
    payload: CreateCheckpointRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> CheckpointCreateRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.create_checkpoint(db, project, payload)
    return CheckpointCreateRead(**result)


@router.post(
    "/checkpoints/{checkpoint_id}/restore",
    response_model=RestoreRead,
)
def restore_checkpoint(
    project_id: str,
    checkpoint_id: str,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> RestoreRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.restore_checkpoint(db, project, checkpoint_id)
    return RestoreRead(**result)


@router.delete("/checkpoints/{checkpoint_id}")
def delete_checkpoint(
    project_id: str,
    checkpoint_id: str,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> dict[str, Any]:
    project = project_service.get_project(db, project_id)
    return editing_service.delete_checkpoint(project, checkpoint_id)


@router.get("/changes", response_model=ChangeFeedRead)
def get_changes(
    project_id: str,
    since_revision: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> ChangeFeedRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.get_changes(
        db, project, since_revision=since_revision, limit=limit
    )
    return ChangeFeedRead(**result)