"""Director conversation HTTP API."""

from __future__ import annotations

import logging
import uuid
from typing import Callable, TypeVar

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.agents.director.errors import DirectorJobError
from app.api.deps import get_director_conversation_service
from app.core.exceptions import (
    DirectorArtifactConflictError,
    DirectorArtifactNotFoundError,
    DirectorJobConflictError,
    DirectorSessionNotFoundError,
    ProjectNotFoundError,
)
from app.db.session import get_db
from app.schemas.director_conversation import (
    BriefRegenerateRequest,
    DirectorArtifactConfirm,
    DirectorArtifactRead,
    DirectorMessageCreate,
    DirectorMessageRead,
    DirectorSessionCreate,
    DirectorSessionRead,
    DirectorTurnProgressRead,
    DirectorTurnRead,
)
from app.services.director_conversation_service import DirectorConversationService
from app.services.director_progress import progress_registry

router = APIRouter(
    prefix="/projects/{project_id}/director",
    tags=["director-conversation"],
)

logger = logging.getLogger(__name__)

T = TypeVar("T")


def _guard(call: Callable[[], T]) -> T:
    try:
        return call()
    except (
        DirectorSessionNotFoundError,
        DirectorArtifactNotFoundError,
        ProjectNotFoundError,
    ) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except (DirectorArtifactConflictError, DirectorJobConflictError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except DirectorJobError as exc:
        # Model/network failures should surface as a readable upstream error,
        # not an opaque HTTP 500 (and the turn progress records the failure).
        logger.warning("Director turn failed: %s", exc, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
        ) from exc


@router.post(
    "/sessions",
    response_model=DirectorSessionRead,
    status_code=status.HTTP_201_CREATED,
    summary="创建或恢复一个导演会话",
)
def create_session(
    project_id: str,
    payload: DirectorSessionCreate,
    db: Session = Depends(get_db),
    service: DirectorConversationService = Depends(
        get_director_conversation_service
    ),
) -> DirectorSessionRead:
    return _guard(
        lambda: service.create_session(db, project_id, payload.plan_job_id)
    )


@router.get("/sessions/{session_id}", response_model=DirectorSessionRead)
def get_session(
    project_id: str,
    session_id: str,
    db: Session = Depends(get_db),
    service: DirectorConversationService = Depends(
        get_director_conversation_service
    ),
) -> DirectorSessionRead:
    return _guard(lambda: service.get_session(db, project_id, session_id))


@router.get(
    "/sessions/{session_id}/messages",
    response_model=list[DirectorMessageRead],
)
def list_messages(
    project_id: str,
    session_id: str,
    db: Session = Depends(get_db),
    service: DirectorConversationService = Depends(
        get_director_conversation_service
    ),
) -> list[DirectorMessageRead]:
    return _guard(lambda: service.list_messages(db, project_id, session_id))


@router.post(
    "/sessions/{session_id}/messages",
    response_model=DirectorTurnRead,
    summary="发送一条导演修改意图",
)
def post_message(
    project_id: str,
    session_id: str,
    payload: DirectorMessageCreate,
    db: Session = Depends(get_db),
    service: DirectorConversationService = Depends(
        get_director_conversation_service
    ),
) -> DirectorTurnRead:
    progress_key = payload.client_message_id or f"auto_{uuid.uuid4().hex[:8]}"
    progress_registry.start(session_id, progress_key)
    try:
        result = _guard(
            lambda: service.post_message(
                db,
                project_id,
                session_id,
                payload,
                progress_key=progress_key,
            )
        )
    except Exception as exc:
        progress_registry.finish(
            session_id,
            progress_key,
            error=str(exc) or exc.__class__.__name__,
        )
        raise
    progress_registry.finish(session_id, progress_key)
    return result


@router.post(
    "/sessions/{session_id}/brief/regenerate",
    response_model=DirectorTurnRead,
    summary="按当前导演方案重新生成一份故事线 brief（不经过镜头意图解析）",
)
def regenerate_brief(
    project_id: str,
    session_id: str,
    payload: BriefRegenerateRequest,
    db: Session = Depends(get_db),
    service: DirectorConversationService = Depends(
        get_director_conversation_service
    ),
) -> DirectorTurnRead:
    return _guard(
        lambda: service.regenerate_brief(
            db,
            project_id,
            session_id,
            notes=payload.notes,
            client_message_id=payload.client_message_id,
        )
    )


@router.get(
    "/sessions/{session_id}/progress",
    response_model=DirectorTurnProgressRead,
    summary="查询当前导演 turn 的进度（动作级，不是模型思维链）",
)
def get_turn_progress(
    project_id: str,
    session_id: str,
    client_message_id: str | None = None,
    db: Session = Depends(get_db),
    service: DirectorConversationService = Depends(
        get_director_conversation_service
    ),
) -> DirectorTurnProgressRead:
    _guard(lambda: service.get_session(db, project_id, session_id))
    data = progress_registry.get(session_id, client_message_id)
    if data is None:
        return DirectorTurnProgressRead(
            session_id=session_id,
            client_message_id=client_message_id,
            stage="idle",
            message="",
            done=True,
        )
    return DirectorTurnProgressRead(**data)


@router.get(
    "/artifacts/{artifact_id}",
    response_model=DirectorArtifactRead,
)
def get_artifact(
    project_id: str,
    artifact_id: str,
    db: Session = Depends(get_db),
    service: DirectorConversationService = Depends(
        get_director_conversation_service
    ),
) -> DirectorArtifactRead:
    return _guard(lambda: service.get_artifact(db, project_id, artifact_id))


@router.post(
    "/artifacts/{artifact_id}/confirm",
    response_model=DirectorArtifactRead,
    summary="确认并应用一条导演修改",
)
def confirm_artifact(
    project_id: str,
    artifact_id: str,
    payload: DirectorArtifactConfirm,
    db: Session = Depends(get_db),
    service: DirectorConversationService = Depends(
        get_director_conversation_service
    ),
) -> DirectorArtifactRead:
    return _guard(
        lambda: service.confirm_artifact(
            db,
            project_id,
            artifact_id,
            expected_editing_revision=payload.expected_editing_revision,
        )
    )


@router.post(
    "/artifacts/{artifact_id}/cancel",
    response_model=DirectorArtifactRead,
    summary="取消一条尚未应用的导演修改",
)
def cancel_artifact(
    project_id: str,
    artifact_id: str,
    db: Session = Depends(get_db),
    service: DirectorConversationService = Depends(
        get_director_conversation_service
    ),
) -> DirectorArtifactRead:
    return _guard(
        lambda: service.cancel_artifact(db, project_id, artifact_id)
    )