from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_editing_service, get_project_service
from app.db.session import get_db
from app.editing.service import EditingService
from app.schemas.editing import SaveWorkspaceRequest, WorkspaceRead
from app.services.project_service import ProjectService

router = APIRouter(
    prefix="/projects/{project_id}/editing",
    tags=["editing"],
)


@router.get("/workspace", response_model=WorkspaceRead)
def get_workspace(
    project_id: str,
    client_id: str = Query(min_length=1, max_length=64),
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> WorkspaceRead:
    project_service.get_project(db, project_id)
    return WorkspaceRead(
        **editing_service.get_workspace(project_id, client_id)
    )


@router.put("/workspace", response_model=WorkspaceRead)
def save_workspace(
    project_id: str,
    payload: SaveWorkspaceRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> WorkspaceRead:
    project_service.get_project(db, project_id)
    return WorkspaceRead(
        **editing_service.save_workspace(
            project_id, payload.client_id, payload.state
        )
    )