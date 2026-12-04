from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_editing_service, get_project_service
from app.api.routes.editing_common import mutation_read, storyboard_mutation_read
from app.db.session import get_db
from app.editing.service import EditingService
from app.schemas.editing import (
    AddShotRequest,
    ApproveStoryboardRequest,
    BindStoryboardRequest,
    CreateStoryboardRequest,
    EditingMutationRead,
    StoryboardMutationRead,
    StoryboardReconcileRead,
    StoryboardValidateRead,
    UpdateShotRequest,
    UpdateStoryboardRequest,
)
from app.services.project_service import ProjectService

router = APIRouter(
    prefix="/projects/{project_id}/editing",
    tags=["editing"],
)


@router.post(
    "/storyboards",
    response_model=StoryboardMutationRead,
    status_code=status.HTTP_201_CREATED,
)
def create_storyboard(
    project_id: str,
    payload: CreateStoryboardRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> StoryboardMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.create_storyboard(db, project, payload)
    editing_service.mark_project_editing(db, project)
    return storyboard_mutation_read(result)


@router.patch(
    "/storyboards/{storyboard_id}",
    response_model=StoryboardMutationRead,
)
def update_storyboard(
    project_id: str,
    storyboard_id: str,
    payload: UpdateStoryboardRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> StoryboardMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.update_storyboard(
        db, project, storyboard_id, payload
    )
    editing_service.mark_project_editing(db, project)
    return storyboard_mutation_read(result)


@router.post(
    "/storyboards/{storyboard_id}/shots",
    response_model=StoryboardMutationRead,
    status_code=status.HTTP_201_CREATED,
)
def add_shot(
    project_id: str,
    storyboard_id: str,
    payload: AddShotRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> StoryboardMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.add_shot(db, project, storyboard_id, payload)
    editing_service.mark_project_editing(db, project)
    return storyboard_mutation_read(result)


@router.patch(
    "/storyboards/{storyboard_id}/shots/{shot_id}",
    response_model=StoryboardMutationRead,
)
def update_shot(
    project_id: str,
    storyboard_id: str,
    shot_id: str,
    payload: UpdateShotRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> StoryboardMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.update_shot(
        db, project, storyboard_id, shot_id, payload
    )
    editing_service.mark_project_editing(db, project)
    return storyboard_mutation_read(result)


@router.delete(
    "/storyboards/{storyboard_id}/shots/{shot_id}",
    response_model=StoryboardMutationRead,
)
def delete_shot(
    project_id: str,
    storyboard_id: str,
    shot_id: str,
    expected_revision: int = Query(ge=1),
    idempotency_key: str | None = Query(default=None, max_length=200),
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> StoryboardMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.delete_shot(
        db,
        project,
        storyboard_id,
        shot_id,
        expected_revision=expected_revision,
        idempotency_key=idempotency_key,
    )
    editing_service.mark_project_editing(db, project)
    return storyboard_mutation_read(result)


@router.post(
    "/storyboards/{storyboard_id}/validate",
    response_model=StoryboardValidateRead,
)
def validate_storyboard(
    project_id: str,
    storyboard_id: str,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> StoryboardValidateRead:
    project = project_service.get_project(db, project_id)
    return StoryboardValidateRead(
        **editing_service.validate_storyboard(db, project, storyboard_id)
    )


@router.post(
    "/storyboards/{storyboard_id}/approve",
    response_model=StoryboardMutationRead,
)
def approve_storyboard(
    project_id: str,
    storyboard_id: str,
    payload: ApproveStoryboardRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> StoryboardMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.approve_storyboard(
        db, project, storyboard_id, payload
    )
    editing_service.mark_project_editing(db, project)
    return storyboard_mutation_read(result)


@router.post(
    "/sequences/{sequence_id}/storyboard",
    response_model=EditingMutationRead,
)
def bind_storyboard(
    project_id: str,
    sequence_id: str,
    payload: BindStoryboardRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> EditingMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.bind_sequence(db, project, sequence_id, payload)
    editing_service.mark_project_editing(db, project)
    return mutation_read(result)


@router.get(
    "/sequences/{sequence_id}/storyboard-reconcile",
    response_model=StoryboardReconcileRead,
)
def reconcile_storyboard(
    project_id: str,
    sequence_id: str,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> StoryboardReconcileRead:
    project = project_service.get_project(db, project_id)
    return StoryboardReconcileRead(
        **editing_service.reconcile_sequence(db, project, sequence_id)
    )