from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_editing_service, get_project_service, get_storage_service
from app.db.session import get_db
from app.editing.projection import build_mutation_read, build_projection
from app.editing.service import EditingService, MutationResult
from app.schemas.editing import (
    AddClipRequest,
    EditingMutationRead,
    EditingProjectRead,
    SplitClipRequest,
    UpdateClipRequest,
)
from app.services.project_service import ProjectService
from app.storage.local import LocalStorageService

router = APIRouter(
    prefix="/projects/{project_id}/editing",
    tags=["editing"],
)


def _mutation_read(result: MutationResult) -> EditingMutationRead:
    return build_mutation_read(
        result.document,
        result.sequence,
        created_item=result.created_item,
        updated_items=result.updated_items,
        deleted_item_id=result.deleted_item_id,
        warnings=result.warnings,
        recovered_from=result.recovered_from,
        idempotent_replay=result.idempotent_replay,
    )


@router.get("", response_model=EditingProjectRead)
def get_editing_project(
    project_id: str,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
    storage: LocalStorageService = Depends(get_storage_service),
) -> EditingProjectRead:
    project = project_service.get_project(db, project_id)
    loaded = editing_service.ensure_document(db, project)
    return build_projection(
        loaded.document, storage, recovered_from=loaded.recovered_from
    )


@router.post(
    "/sequences/{sequence_id}/items",
    response_model=EditingMutationRead,
    status_code=status.HTTP_201_CREATED,
)
def add_clip(
    project_id: str,
    sequence_id: str,
    payload: AddClipRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> EditingMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.add_clip(db, project, sequence_id, payload)
    editing_service.mark_project_editing(db, project)
    return _mutation_read(result)


@router.patch(
    "/sequences/{sequence_id}/items/{item_id}",
    response_model=EditingMutationRead,
)
def update_clip(
    project_id: str,
    sequence_id: str,
    item_id: str,
    payload: UpdateClipRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> EditingMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.update_clip(db, project, sequence_id, item_id, payload)
    editing_service.mark_project_editing(db, project)
    return _mutation_read(result)


@router.post(
    "/sequences/{sequence_id}/items/{item_id}/split",
    response_model=EditingMutationRead,
)
def split_clip(
    project_id: str,
    sequence_id: str,
    item_id: str,
    payload: SplitClipRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> EditingMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.split_clip(db, project, sequence_id, item_id, payload)
    editing_service.mark_project_editing(db, project)
    return _mutation_read(result)


@router.delete(
    "/sequences/{sequence_id}/items/{item_id}",
    response_model=EditingMutationRead,
)
def delete_clip(
    project_id: str,
    sequence_id: str,
    item_id: str,
    expected_revision: int = Query(ge=1),
    idempotency_key: str | None = Query(default=None, max_length=200),
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> EditingMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.delete_clip(
        db,
        project,
        sequence_id,
        item_id,
        expected_revision=expected_revision,
        idempotency_key=idempotency_key,
    )
    editing_service.mark_project_editing(db, project)
    return _mutation_read(result)