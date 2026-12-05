"""Text-to-speech endpoint for the editing workbench."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_project_service, get_tts_service
from app.db.session import get_db
from app.schemas.tts import TTSSynthesisRead, TTSSynthesisRequest
from app.services.project_service import ProjectService
from app.services.tts_service import (
    TTSNotConfiguredError,
    TTSService,
    TTSServiceError,
)

router = APIRouter(
    prefix="/projects/{project_id}/editing",
    tags=["editing-tts"],
)


@router.post(
    "/tts",
    response_model=TTSSynthesisRead,
    status_code=status.HTTP_201_CREATED,
    summary="用 MiMo mimo-v2.5-tts 把文字合成为音频素材",
)
def synthesize_text(
    project_id: str,
    payload: TTSSynthesisRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    tts_service: TTSService = Depends(get_tts_service),
) -> TTSSynthesisRead:
    project = project_service.get_project(db, project_id)
    try:
        result = tts_service.synthesize(
            db,
            project,
            text=payload.text,
            voice=payload.voice,
            style=payload.style,
        )
    except TTSNotConfiguredError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except TTSServiceError as exc:
        raise HTTPException(
            status_code=exc.http_status,
            detail=str(exc),
        ) from exc
    return TTSSynthesisRead(
        media_id=result.media_id,
        file_name=result.file_name,
        duration_ms=result.duration_ms,
        size_bytes=result.size_bytes,
        voice=result.voice,
        model=result.model,
    )