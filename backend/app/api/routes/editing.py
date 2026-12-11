from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_editing_service, get_project_service, get_storage_service
from app.api.routes.editing_common import mutation_read
from app.db.session import get_db
from app.editing.projection import (
    build_brief,
    build_compact_mutation_read,
    build_director_binding,
    build_item_read,
    build_projection,
    build_sequence_read,
    build_timeline_page,
    find_sequence,
)
from app.editing.service import EditingService
from app.schemas.plan import PlanApplyRequest
from app.schemas.editing import (
    AddItemRequest,
    AddTrackRequest,
    BatchDeleteRequest,
    BatchMoveRequest,
    CompactMutationRead,
    DirectorBindingWriteRequest,
    EditingBriefRead,
    EditingDirectorBindingRead,
    EditingMutationRead,
    EditingProjectRead,
    LinkGroupRequest,
    MoveToTrackRequest,
    SequenceValidateRead,
    SpeechIntervalsRead,
    SplitClipRequest,
    TimelinePageRead,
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


@router.get("/brief", response_model=EditingBriefRead)
def get_editing_brief(
    project_id: str,
    draft_id: str | None = Query(default=None),
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
    storage: LocalStorageService = Depends(get_storage_service),
) -> EditingBriefRead:
    project = project_service.get_project(db, project_id)
    if draft_id is not None:
        draft = editing_service.get_draft(project_id, draft_id)
        result = build_brief(draft.document, storage)
        result.draft_revision = draft.draft_revision
        return result
    loaded = editing_service.ensure_document(db, project)
    return build_brief(
        loaded.document, storage, recovered_from=loaded.recovered_from
    )


@router.get(
    "/sequences/{sequence_id}/timeline",
    response_model=TimelinePageRead,
)
def get_timeline_page(
    project_id: str,
    sequence_id: str,
    draft_id: str | None = Query(default=None),
    start_ms: int | None = Query(default=None, ge=0),
    end_ms: int | None = Query(default=None, ge=0),
    track_types: str | None = Query(default=None),
    kinds: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=200),
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> TimelinePageRead:
    project = project_service.get_project(db, project_id)
    if draft_id is not None:
        draft = editing_service.get_draft(project_id, draft_id)
        sequence = find_sequence(draft.document, sequence_id)
        if sequence is None:
            raise HTTPException(status_code=404, detail="序列不存在")
        result = build_timeline_page(
            sequence,
            start_ms=start_ms,
            end_ms=end_ms,
            track_types=_split_query(track_types),
            kinds=_split_query(kinds),
            page=page,
            page_size=page_size,
        )
        result.draft_revision = draft.draft_revision
        return result
    loaded = editing_service.ensure_document(db, project)
    sequence = find_sequence(loaded.document, sequence_id)
    if sequence is None:
        raise HTTPException(status_code=404, detail="序列不存在")
    return build_timeline_page(
        sequence,
        start_ms=start_ms,
        end_ms=end_ms,
        track_types=_split_query(track_types),
        kinds=_split_query(kinds),
        page=page,
        page_size=page_size,
    )


def _split_query(value: str | None) -> set[str] | None:
    if not value:
        return None
    return {part.strip() for part in value.split(",") if part.strip()}


@router.put("/director-binding", response_model=EditingDirectorBindingRead)
def write_director_binding(
    project_id: str,
    payload: DirectorBindingWriteRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> EditingDirectorBindingRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.write_director_binding(
        db,
        project,
        payload.binding_payload(),
        expected_revision=payload.expected_revision,
        idempotency_key=payload.idempotency_key,
    )
    editing_service.mark_project_editing(db, project)
    binding = build_director_binding(result.document)
    if binding is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="导演绑定写入后无法读取",
        )
    return binding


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


@router.post("/transactions", response_model=None)
def execute_transaction(
    project_id: str,
    payload: TransactionRequest,
    compact: bool = Query(default=False),
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> TransactionRead | CompactMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.execute_transaction(db, project, payload)
    if not payload.dry_run:
        editing_service.mark_project_editing(db, project)
    if compact:
        return build_compact_mutation_read(
            result.document,
            result.sequence,
            created_items=result.created_items,
            updated_items=result.updated_items,
            deleted_item_ids=result.deleted_item_ids,
            warnings=result.warnings,
            issues=list(result.payload.get("issues", [])),
            dry_run=bool(result.payload.get("dry_run", False)),
            valid=bool(result.payload.get("valid", True)),
            idempotent_replay=result.idempotent_replay,
        )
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


@router.post("/plan", response_model=CompactMutationRead)
def apply_plan(
    project_id: str,
    payload: PlanApplyRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> CompactMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.apply_plan(db, project, payload)
    if not payload.dry_run:
        editing_service.mark_project_editing(db, project)
    return build_compact_mutation_read(
        result.document,
        result.sequence,
        created_items=result.created_items,
        updated_items=result.updated_items,
        deleted_item_ids=result.deleted_item_ids,
        warnings=result.warnings,
        issues=list(result.payload.get("issues", [])),
        dry_run=bool(result.payload.get("dry_run", False)),
        valid=bool(result.payload.get("valid", True)),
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