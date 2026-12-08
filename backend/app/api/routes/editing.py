from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_editing_service, get_project_service, get_storage_service
from app.api.routes.editing_common import mutation_read
from app.db.session import get_db
from app.editing.projection import (
    build_item_read,
    build_projection,
    build_sequence_read,
)
from app.editing.service import EditingService
from app.schemas.editing import (
    AddItemRequest,
    AddTrackRequest,
    BatchDeleteRequest,
    BatchMoveRequest,
    EditingMutationRead,
    EditingProjectRead,
    LinkGroupRequest,
    MoveToTrackRequest,
    SequenceValidateRead,
    SpeechIntervalsRead,
    SplitClipRequest,
    TransactionRead,
    TransactionRequest,
    UpdateItemRequest,
    UpdateTrackRequest,
)
from app.services.project_service import ProjectService
from app.storage.local import LocalStorageService

router = APIRouter(
    prefix="/projects/{project_id}/editing",
    tags=["editing"],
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
    result = build_projection(
        loaded.document, storage, recovered_from=loaded.recovered_from
    )
    latest_change = editing_service.change_log.latest_revision(project_id)
    if latest_change is not None and latest_change != result.revision:
        result.warnings.append(
            "变更流与工程版本不一致，建议刷新或查看最近变更"
        )
    return result


@router.post("/undo", response_model=EditingProjectRead)
def undo_last_mutation(
    project_id: str,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
    storage: LocalStorageService = Depends(get_storage_service),
) -> EditingProjectRead:
    project = project_service.get_project(db, project_id)
    document, warnings = editing_service.undo(db, project)
    editing_service.mark_project_editing(db, project)
    result = build_projection(document, storage)
    for warning in warnings:
        if warning not in result.warnings:
            result.warnings.append(warning)
    return result


@router.post("/transactions", response_model=TransactionRead)
def execute_transaction(
    project_id: str,
    payload: TransactionRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> TransactionRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.execute_transaction(db, project, payload)
    if not payload.dry_run:
        editing_service.mark_project_editing(db, project)
    return TransactionRead(
        revision=result.document.meta.revision,
        sequence=(
            build_sequence_read(result.sequence)
            if result.sequence is not None
            else None
        ),
        created_items=[build_item_read(item) for item in result.created_items],
        updated_items=[build_item_read(item) for item in result.updated_items],
        deleted_item_ids=result.deleted_item_ids,
        warnings=result.warnings,
        dry_run=bool(result.payload.get("dry_run", False)),
        valid=bool(result.payload.get("valid", True)),
        issues=list(result.payload.get("issues", [])),
        idempotent_replay=result.idempotent_replay,
    )


@router.post(
    "/sequences/{sequence_id}/items",
    response_model=EditingMutationRead,
    status_code=status.HTTP_201_CREATED,
)
def add_item(
    project_id: str,
    sequence_id: str,
    payload: AddItemRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> EditingMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.add_item(db, project, sequence_id, payload)
    editing_service.mark_project_editing(db, project)
    return mutation_read(result)


@router.patch(
    "/sequences/{sequence_id}/items/{item_id}",
    response_model=EditingMutationRead,
)
def update_item(
    project_id: str,
    sequence_id: str,
    item_id: str,
    payload: UpdateItemRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> EditingMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.update_item(
        db, project, sequence_id, item_id, payload
    )
    editing_service.mark_project_editing(db, project)
    return mutation_read(result)


@router.post(
    "/sequences/{sequence_id}/items/{item_id}/split",
    response_model=EditingMutationRead,
)
def split_item(
    project_id: str,
    sequence_id: str,
    item_id: str,
    payload: SplitClipRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> EditingMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.split_item(
        db, project, sequence_id, item_id, payload
    )
    editing_service.mark_project_editing(db, project)
    return mutation_read(result)


@router.delete(
    "/sequences/{sequence_id}/items/{item_id}",
    response_model=EditingMutationRead,
)
def delete_item(
    project_id: str,
    sequence_id: str,
    item_id: str,
    expected_revision: int = Query(ge=1),
    idempotency_key: str | None = Query(default=None, max_length=200),
    mode: str = Query(default="lift", pattern="^(lift|ripple)$"),
    ripple_scope: str = Query(
        default="linked", pattern="^(linked|track|all_tracks)$"
    ),
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> EditingMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.delete_item(
        db,
        project,
        sequence_id,
        item_id,
        expected_revision=expected_revision,
        idempotency_key=idempotency_key,
        mode=mode,
        ripple_scope=ripple_scope,
    )
    editing_service.mark_project_editing(db, project)
    return mutation_read(result)


@router.post(
    "/sequences/{sequence_id}/items/batch-move",
    response_model=EditingMutationRead,
)
def batch_move_items(
    project_id: str,
    sequence_id: str,
    payload: BatchMoveRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> EditingMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.batch_move_items(db, project, sequence_id, payload)
    editing_service.mark_project_editing(db, project)
    return mutation_read(result)


@router.post(
    "/sequences/{sequence_id}/items/batch-delete",
    response_model=EditingMutationRead,
)
def batch_delete_items(
    project_id: str,
    sequence_id: str,
    payload: BatchDeleteRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> EditingMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.batch_delete_items(db, project, sequence_id, payload)
    editing_service.mark_project_editing(db, project)
    return mutation_read(result)


@router.patch(
    "/sequences/{sequence_id}/tracks/{track_id}",
    response_model=EditingMutationRead,
)
def update_track(
    project_id: str,
    sequence_id: str,
    track_id: str,
    payload: UpdateTrackRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> EditingMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.update_track(
        db, project, sequence_id, track_id, payload
    )
    editing_service.mark_project_editing(db, project)
    return mutation_read(result)


@router.post(
    "/sequences/{sequence_id}/tracks",
    response_model=EditingMutationRead,
    status_code=status.HTTP_201_CREATED,
)
def add_track(
    project_id: str,
    sequence_id: str,
    payload: AddTrackRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> EditingMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.add_track(db, project, sequence_id, payload)
    editing_service.mark_project_editing(db, project)
    return mutation_read(result)


@router.delete(
    "/sequences/{sequence_id}/tracks/{track_id}",
    response_model=EditingMutationRead,
)
def delete_track(
    project_id: str,
    sequence_id: str,
    track_id: str,
    expected_revision: int = Query(ge=1),
    idempotency_key: str | None = Query(default=None, max_length=200),
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> EditingMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.delete_track(
        db,
        project,
        sequence_id,
        track_id,
        expected_revision=expected_revision,
        idempotency_key=idempotency_key,
    )
    editing_service.mark_project_editing(db, project)
    return mutation_read(result)


@router.post(
    "/sequences/{sequence_id}/items/{item_id}/move-to-track",
    response_model=EditingMutationRead,
)
def move_item_to_track(
    project_id: str,
    sequence_id: str,
    item_id: str,
    payload: MoveToTrackRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> EditingMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.move_item_to_track(
        db, project, sequence_id, item_id, payload
    )
    editing_service.mark_project_editing(db, project)
    return mutation_read(result)


@router.post(
    "/sequences/{sequence_id}/linked-groups",
    response_model=EditingMutationRead,
    status_code=status.HTTP_201_CREATED,
)
def link_group(
    project_id: str,
    sequence_id: str,
    payload: LinkGroupRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> EditingMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.link_group(db, project, sequence_id, payload)
    editing_service.mark_project_editing(db, project)
    return mutation_read(result)


@router.delete(
    "/sequences/{sequence_id}/linked-groups/{group_id}",
    response_model=EditingMutationRead,
)
def unlink_group(
    project_id: str,
    sequence_id: str,
    group_id: str,
    expected_revision: int = Query(ge=1),
    idempotency_key: str | None = Query(default=None, max_length=200),
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> EditingMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.unlink_group(
        db,
        project,
        sequence_id,
        group_id,
        expected_revision=expected_revision,
        idempotency_key=idempotency_key,
    )
    editing_service.mark_project_editing(db, project)
    return mutation_read(result)


@router.get(
    "/sequences/{sequence_id}/validate",
    response_model=SequenceValidateRead,
)
def validate_sequence(
    project_id: str,
    sequence_id: str,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> SequenceValidateRead:
    project = project_service.get_project(db, project_id)
    return SequenceValidateRead(
        **editing_service.validate_sequence(db, project, sequence_id)
    )


@router.get(
    "/sequences/{sequence_id}/speech-intervals",
    response_model=SpeechIntervalsRead,
)
def get_speech_intervals(
    project_id: str,
    sequence_id: str,
    source: str = Query(default="subtitle", pattern="^subtitle$"),
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> SpeechIntervalsRead:
    project = project_service.get_project(db, project_id)
    return SpeechIntervalsRead(
        **editing_service.speech_intervals(
            db, project, sequence_id, source=source
        )
    )