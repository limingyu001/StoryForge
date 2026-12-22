from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app.api.deps import (
    get_editing_service,
    get_project_service,
    get_timeline_subtitle_service,
)
from app.db.session import get_db
from app.editing.projection import build_item_read
from app.editing.service import EditingService
from app.schemas.editing import (
    GenerateSubtitlesRequest,
    SubtitleGenerateRead,
    TextStyleMutationRead,
    UpdateTextStyleRequest,
)
from app.services.project_service import ProjectService
from app.services.timeline_subtitles import (
    TimelineSubtitleError,
    TimelineSubtitleService,
)

router = APIRouter(
    prefix="/projects/{project_id}/editing",
    tags=["editing"],
)


@router.post(
    "/sequences/{sequence_id}/subtitles/generate",
    response_model=SubtitleGenerateRead,
)
def generate_subtitles(
    project_id: str,
    sequence_id: str,
    payload: GenerateSubtitlesRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
    timeline_service: TimelineSubtitleService = Depends(get_timeline_subtitle_service),
) -> SubtitleGenerateRead:
    project = project_service.get_project(db, project_id)
    loaded = editing_service.ensure_document(db, project)
    if not any(sequence.id == sequence_id for sequence in loaded.document.sequences):
        raise HTTPException(status_code=404, detail="找不到时间线")
    try:
        recognition = timeline_service.transcribe(
            loaded.document, sequence_id, cancelled=lambda: False
        )
    except TimelineSubtitleError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    result = editing_service.generate_timeline_subtitles(
        db, project, sequence_id, payload, recognition
    )
    editing_service.mark_project_editing(db, project)
    return SubtitleGenerateRead(
        revision=result.document.meta.revision,
        created_items=[build_item_read(item) for item in result.created_items],
        updated_items=[build_item_read(item) for item in result.updated_items],
        deleted_item_ids=result.deleted_item_ids,
        warnings=result.warnings,
        idempotent_replay=result.idempotent_replay,
    )


@router.get("/sequences/{sequence_id}/subtitles/export")
def export_subtitles(
    project_id: str,
    sequence_id: str,
    format: str = Query(default="srt", pattern="^srt$"),
    track_id: str | None = Query(default=None),
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> Response:
    project = project_service.get_project(db, project_id)
    result = editing_service.export_srt(
        db, project, sequence_id, track_id=track_id
    )
    filename = quote(result["filename"])
    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
    }
    if result["warnings"]:
        headers["X-StoryForge-Warnings"] = "；".join(result["warnings"])
    return Response(
        content=result["content"],
        media_type="text/plain; charset=utf-8",
        headers=headers,
    )


@router.patch(
    "/text-styles/{style_id}",
    response_model=TextStyleMutationRead,
)
def update_text_style(
    project_id: str,
    style_id: str,
    payload: UpdateTextStyleRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> TextStyleMutationRead:
    project = project_service.get_project(db, project_id)
    result = editing_service.update_text_style(db, project, style_id, payload)
    editing_service.mark_project_editing(db, project)
    return TextStyleMutationRead(
        revision=result.document.meta.revision,
        text_style=result.payload,
        warnings=result.warnings,
        idempotent_replay=result.idempotent_replay,
    )
