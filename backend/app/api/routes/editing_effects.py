from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_editing_service, get_project_service
from app.api.routes.editing_common import mutation_read
from app.db.session import get_db
from app.editing.effect_catalog import get_effect_spec
from app.editing.service import EditingService
from app.effect_library.registry import get_effect_library
from app.editing.transition_catalog import catalog_payload as transition_catalog_payload
from app.schemas.editing import (
    AddEffectRequest,
    AddMarkerRequest,
    AddTransitionRequest,
    EditingMutationRead,
    EffectCatalogRead,
    TransitionCatalogRead,
    UpdateEffectRequest,
    UpdateMarkerRequest,
    UpdateTransitionRequest,
)
from app.services.project_service import ProjectService

router = APIRouter(
    prefix="/projects/{project_id}/editing",
    tags=["editing"],
)


@router.get("/effects/catalog", response_model=EffectCatalogRead)
def effect_catalog(
    project_id: str,
    project_service: ProjectService = Depends(get_project_service),
    db: Session = Depends(get_db),
    editing_service: EditingService = Depends(get_editing_service),
) -> EffectCatalogRead:
    project_service.get_project(db, project_id)
    return EffectCatalogRead(**editing_service.effect_catalog())


@router.get("/effects/luts/{filter_type}")
def filter_lut(
    project_id: str,
    filter_type: str,
    project_service: ProjectService = Depends(get_project_service),
    db: Session = Depends(get_db),
) -> Response:
    project_service.get_project(db, project_id)
    spec = get_effect_spec(filter_type)
    if spec is None or spec.get("kind") != "filter":
        raise HTTPException(status_code=404, detail="LUT 滤镜不存在")
    size = (spec.get("renderer") or {}).get("lut_size")
    data = get_effect_library().filter_lut_bytes(filter_type)
    if size is None or data is None:
        raise HTTPException(status_code=404, detail="该滤镜没有 LUT 文件")
    return Response(
        content=data,
        media_type="application/octet-stream",
        headers={"X-Lut-Size": str(size)},
    )


@router.get("/transitions/catalog", response_model=TransitionCatalogRead)
def transition_catalog(
    project_id: str,
    project_service: ProjectService = Depends(get_project_service),
    db: Session = Depends(get_db),
) -> TransitionCatalogRead:
    project_service.get_project(db, project_id)
    return TransitionCatalogRead(**transition_catalog_payload())


@router.post(
    "/sequences/{sequence_id}/items/{item_id}/effects",
    response_model=EditingMutationRead,
    status_code=status.HTTP_201_CREATED,
)
def add_effect(
    project_id: str,
    sequence_id: str,
    item_id: str,
    payload: AddEffectRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> EditingMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.add_effect(
        db, project, sequence_id, item_id, payload
    )
    editing_service.mark_project_editing(db, project)
    return mutation_read(result)


@router.patch(
    "/sequences/{sequence_id}/items/{item_id}/effects/{effect_id}",
    response_model=EditingMutationRead,
)
def update_effect(
    project_id: str,
    sequence_id: str,
    item_id: str,
    effect_id: str,
    payload: UpdateEffectRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> EditingMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.update_effect(
        db, project, sequence_id, item_id, effect_id, payload
    )
    editing_service.mark_project_editing(db, project)
    return mutation_read(result)


@router.delete(
    "/sequences/{sequence_id}/items/{item_id}/effects/{effect_id}",
    response_model=EditingMutationRead,
)
def remove_effect(
    project_id: str,
    sequence_id: str,
    item_id: str,
    effect_id: str,
    expected_revision: int = Query(ge=1),
    idempotency_key: str | None = Query(default=None, max_length=200),
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> EditingMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.remove_effect(
        db,
        project,
        sequence_id,
        item_id,
        effect_id,
        expected_revision=expected_revision,
        idempotency_key=idempotency_key,
    )
    editing_service.mark_project_editing(db, project)
    return mutation_read(result)


@router.post(
    "/sequences/{sequence_id}/transitions",
    response_model=EditingMutationRead,
    status_code=status.HTTP_201_CREATED,
)
def add_transition(
    project_id: str,
    sequence_id: str,
    payload: AddTransitionRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> EditingMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.add_transition(db, project, sequence_id, payload)
    editing_service.mark_project_editing(db, project)
    return mutation_read(result)


@router.patch(
    "/sequences/{sequence_id}/transitions/{transition_id}",
    response_model=EditingMutationRead,
)
def update_transition(
    project_id: str,
    sequence_id: str,
    transition_id: str,
    payload: UpdateTransitionRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> EditingMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.update_transition(
        db, project, sequence_id, transition_id, payload
    )
    editing_service.mark_project_editing(db, project)
    return mutation_read(result)


@router.delete(
    "/sequences/{sequence_id}/transitions/{transition_id}",
    response_model=EditingMutationRead,
)
def remove_transition(
    project_id: str,
    sequence_id: str,
    transition_id: str,
    expected_revision: int = Query(ge=1),
    idempotency_key: str | None = Query(default=None, max_length=200),
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> EditingMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.remove_transition(
        db,
        project,
        sequence_id,
        transition_id,
        expected_revision=expected_revision,
        idempotency_key=idempotency_key,
    )
    editing_service.mark_project_editing(db, project)
    return mutation_read(result)


@router.post(
    "/sequences/{sequence_id}/markers",
    response_model=EditingMutationRead,
    status_code=status.HTTP_201_CREATED,
)
def add_marker(
    project_id: str,
    sequence_id: str,
    payload: AddMarkerRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> EditingMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.add_marker(db, project, sequence_id, payload)
    editing_service.mark_project_editing(db, project)
    return mutation_read(result)


@router.patch(
    "/sequences/{sequence_id}/markers/{marker_id}",
    response_model=EditingMutationRead,
)
def update_marker(
    project_id: str,
    sequence_id: str,
    marker_id: str,
    payload: UpdateMarkerRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> EditingMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.update_marker(
        db, project, sequence_id, marker_id, payload
    )
    editing_service.mark_project_editing(db, project)
    return mutation_read(result)


@router.delete(
    "/sequences/{sequence_id}/markers/{marker_id}",
    response_model=EditingMutationRead,
)
def remove_marker(
    project_id: str,
    sequence_id: str,
    marker_id: str,
    expected_revision: int = Query(ge=1),
    idempotency_key: str | None = Query(default=None, max_length=200),
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> EditingMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.remove_marker(
        db,
        project,
        sequence_id,
        marker_id,
        expected_revision=expected_revision,
        idempotency_key=idempotency_key,
    )
    editing_service.mark_project_editing(db, project)
    return mutation_read(result)