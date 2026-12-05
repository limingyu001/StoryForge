"""Director conversation HTTP API."""

from __future__ import annotations

from typing import Callable, TypeVar

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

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
    DirectorArtifactConfirm,
    DirectorArtifactRead,
    DirectorMessageCreate,
    DirectorMessageRead,
    DirectorSessionCreate,
    DirectorSessionRead,
    DirectorTurnRead,
)
from app.services.director_conversation_service import DirectorConversationService

router = APIRouter(
    prefix="/projects/{project_id}/director",
    tags=["director-conversation"],
)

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
    return _guard(
        lambda: service.post_message(db, project_id, session_id, payload)
    )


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