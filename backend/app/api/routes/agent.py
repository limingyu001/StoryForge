"""Agent-facing session, turn, artifact and draft routes."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.agent.models import DirectorJob, DirectorSession
from app.agent.operation_registry import operation_registry
from app.agent.orchestrator import TurnOrchestrator
from app.agent.store import TERMINAL_TURN_STATES, AgentStore
from app.core.exceptions import EditingDraftNotFoundError
from app.api.deps import (
    get_agent_store,
    get_editing_service,
    get_project_service,
    get_storage_service,
    get_turn_orchestrator,
)
from app.db.session import get_db
from app.editing.projection import (
    build_brief,
    build_projection,
    build_timeline_page,
    find_sequence,
)
from app.editing.service import EditingService
from app.schemas.agent import (
    AgentAnswerRequest,
    AgentArtifactRead,
    AgentEventsRead,
    AgentEventRead,
    AgentMessageRequest,
    AgentSessionRead,
    AgentTurnAccepted,
    AgentTurnRead,
)
from app.schemas.editing import (
    EditingBriefRead,
    EditingProjectRead,
    TimelinePageRead,
)
from app.services.project_service import ProjectService
from app.storage.local import LocalStorageService

router = APIRouter(
    prefix="/projects/{project_id}/agent",
    tags=["agent"],
)


def _split_query(value: str | None) -> set[str] | None:
    if not value:
        return None
    return {part.strip() for part in value.split(",") if part.strip()}


def _require_project(project_id: str, db: Session, service: ProjectService):
    return service.get_project(db, project_id)


def _reconcile_stale_draft(
    db: Session,
    session: DirectorSession,
    store: AgentStore,
    editing_service: EditingService,
) -> None:
    """Clear a session's draft reference when the in-process draft is gone.

    Drafts live only in backend memory (TTL or process restart drops them),
    while director_sessions keeps the last active_draft_id. Without this the
    frontend keeps offering 保留/丢弃草稿 for a draft the server no longer has.
    """

    draft_id = session.active_draft_id
    if not draft_id:
        return
    try:
        editing_service.get_draft(session.project_id, draft_id)
    except EditingDraftNotFoundError:
        store.update_session_state(
            db, session, active_draft_id=None, replace_draft=True
        )


# --- Sessions / turns -----------------------------------------------------


@router.post("/sessions", response_model=AgentSessionRead)
def create_session(
    project_id: str,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    store: AgentStore = Depends(get_agent_store),
    editing_service: EditingService = Depends(get_editing_service),
) -> AgentSessionRead:
    _require_project(project_id, db, project_service)
    session = store.get_or_create_session(db, project_id)
    _reconcile_stale_draft(db, session, store, editing_service)
    return AgentSessionRead(**store.session_read(session))


@router.get("/sessions/{session_id}", response_model=AgentSessionRead)
def get_session(
    project_id: str,
    session_id: str,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    store: AgentStore = Depends(get_agent_store),
    editing_service: EditingService = Depends(get_editing_service),
) -> AgentSessionRead:
    _require_project(project_id, db, project_service)
    session = store.get_session(db, project_id, session_id)
    _reconcile_stale_draft(db, session, store, editing_service)
    return AgentSessionRead(**store.session_read(session))


@router.post(
    "/sessions/{session_id}/messages",
    response_model=AgentTurnAccepted,
    status_code=202,
)
def send_message(
    project_id: str,
    session_id: str,
    payload: AgentMessageRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    store: AgentStore = Depends(get_agent_store),
    orchestrator: TurnOrchestrator = Depends(get_turn_orchestrator),
) -> AgentTurnAccepted:
    project = _require_project(project_id, db, project_service)
    session = store.get_session(db, project_id, session_id)
    job, duplicate = orchestrator.start_turn(
        db,
        project,
        session,
        text=payload.text,
        client_message_id=payload.client_message_id,
        selection=(
            payload.selection.model_dump(mode="json")
            if payload.selection is not None
            else {}
        ),
        playhead_ms=payload.playhead_ms,
        mode_hint=payload.mode_hint,
    )
    db.refresh(job)
    return AgentTurnAccepted(
        turn_id=job.id,
        session_id=session.id,
        status=job.status,
        duplicate=duplicate,
    )


@router.get("/turns/{turn_id}", response_model=AgentTurnRead)
def get_turn(
    project_id: str,
    turn_id: str,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    store: AgentStore = Depends(get_agent_store),
) -> AgentTurnRead:
    _require_project(project_id, db, project_service)
    job = store.get_job(db, project_id, turn_id)
    return AgentTurnRead(**store.job_read(job))


@router.post("/turns/{turn_id}/cancel", response_model=AgentTurnRead)
def cancel_turn(
    project_id: str,
    turn_id: str,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    store: AgentStore = Depends(get_agent_store),
    orchestrator: TurnOrchestrator = Depends(get_turn_orchestrator),
) -> AgentTurnRead:
    project = _require_project(project_id, db, project_service)
    orchestrator.cancel(db, project, turn_id)
    job = store.get_job(db, project_id, turn_id)
    return AgentTurnRead(**store.job_read(job))


@router.post("/turns/{turn_id}/answers", response_model=AgentTurnAccepted)
def answer_turn(
    project_id: str,
    turn_id: str,
    payload: AgentAnswerRequest,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    store: AgentStore = Depends(get_agent_store),
    orchestrator: TurnOrchestrator = Depends(get_turn_orchestrator),
) -> AgentTurnAccepted:
    project = _require_project(project_id, db, project_service)
    job = store.get_job(db, project_id, turn_id)
    session = store.get_session(db, project_id, job.session_id)
    new_job, duplicate = orchestrator.answer(
        db,
        project,
        session,
        turn_id,
        answer=payload.answer,
        question_id=payload.question_id,
    )
    db.refresh(new_job)
    return AgentTurnAccepted(
        turn_id=new_job.id,
        session_id=session.id,
        status=new_job.status,
        duplicate=duplicate,
    )


@router.get("/turns/{turn_id}/events", response_model=AgentEventsRead)
def get_events(
    project_id: str,
    turn_id: str,
    since_seq: int = Query(default=0, ge=0),
    limit: int = Query(default=1000, ge=1, le=2000),
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    store: AgentStore = Depends(get_agent_store),
) -> AgentEventsRead:
    _require_project(project_id, db, project_service)
    job = store.get_job(db, project_id, turn_id)
    events = store.list_events(db, turn_id, since_seq=since_seq, limit=limit)
    return AgentEventsRead(
        turn_id=turn_id,
        status=job.status,
        events=[AgentEventRead(**store.event_read(row)) for row in events],
    )


@router.get("/turns/{turn_id}/events/stream")
def stream_events(
    project_id: str,
    turn_id: str,
    request: Request,
    since_seq: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    store: AgentStore = Depends(get_agent_store),
    orchestrator: TurnOrchestrator = Depends(get_turn_orchestrator),
):
    _require_project(project_id, db, project_service)
    store.get_job(db, project_id, turn_id)
    poll = max(0.1, orchestrator.settings.agent_event_poll_seconds)
    cursor = since_seq

    def poll_events():
        with orchestrator.session_factory() as event_db:
            job = event_db.get(DirectorJob, turn_id)
            rows = store.list_events(
                event_db, turn_id, since_seq=cursor, limit=500
            )
            status_value = job.status if job is not None else "failed"
            return status_value, [store.event_read(row) for row in rows]

    async def generator():
        nonlocal cursor
        idle = 0.0
        while True:
            if await request.is_disconnected():
                break
            # SQLAlchemy is synchronous. Running it directly in this async
            # generator would block the event loop (and every other request)
            # for the duration of each poll.
            status, payloads = await run_in_threadpool(poll_events)
            for item in payloads:
                cursor = int(item["seq"])
                yield (
                    f"id: {item['seq']}\n"
                    f"event: {item['event']}\n"
                    f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
                )
            if status in TERMINAL_TURN_STATES:
                yield (
                    "event: turn.end\n"
                    f"data: {json.dumps({'status': status})}\n\n"
                )
                break
            if payloads:
                idle = 0.0
            else:
                idle += poll
            if idle > 60:
                yield "event: ping\ndata: {}\n\n"
                idle = 0.0
            await asyncio.sleep(poll)

    return StreamingResponse(
        generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/artifacts/{artifact_id}", response_model=AgentArtifactRead)
def get_artifact(
    project_id: str,
    artifact_id: str,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    store: AgentStore = Depends(get_agent_store),
) -> AgentArtifactRead:
    _require_project(project_id, db, project_service)
    artifact = store.get_artifact(db, project_id, artifact_id)
    return AgentArtifactRead(**store.artifact_read(artifact))


# --- Operation catalog ----------------------------------------------------


@router.get("/operations", response_model=dict)
def list_operations(
    project_id: str,
    category: str | None = Query(default=None),
    stage: str | None = Query(default=None),
    read_only: bool | None = Query(default=None),
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
) -> dict[str, Any]:
    _require_project(project_id, db, project_service)
    specs = operation_registry.list(
        category=category, stage=stage, read_only=read_only
    )
    return {
        "operations": [
            {
                "name": spec.name,
                "summary": spec.summary,
                "category": spec.category,
                "stage": list(spec.stage),
                "read_only": spec.read_only,
            }
            for spec in specs
        ],
        "total": len(specs),
    }


@router.get("/operations/{name}", response_model=dict)
def describe_operation(
    project_id: str,
    name: str,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
) -> dict[str, Any]:
    _require_project(project_id, db, project_service)
    spec = operation_registry.get(name)
    if spec is None:
        raise HTTPException(status_code=404, detail=f"未知操作：{name}")
    return spec.describe()


# --- Draft reads ----------------------------------------------------------


@router.get("/drafts/{draft_id}", response_model=dict)
def get_draft(
    project_id: str,
    draft_id: str,
    editing_service: EditingService = Depends(get_editing_service),
) -> dict[str, Any]:
    draft = editing_service.get_draft(project_id, draft_id)
    return draft.summary()


@router.get(
    "/drafts/{draft_id}/project", response_model=EditingProjectRead
)
def get_draft_project(
    project_id: str,
    draft_id: str,
    editing_service: EditingService = Depends(get_editing_service),
    storage: LocalStorageService = Depends(get_storage_service),
) -> EditingProjectRead:
    """Full draft projection for the workbench timeline and preview."""

    draft = editing_service.get_draft(project_id, draft_id)
    result = build_projection(draft.document, storage)
    result.warnings.append(
        f"这是 AI 草稿（r{draft.draft_revision}），尚未提交到正式文档"
    )
    return result


@router.get("/drafts/{draft_id}/brief", response_model=EditingBriefRead)
def get_draft_brief(
    project_id: str,
    draft_id: str,
    editing_service: EditingService = Depends(get_editing_service),
    storage: LocalStorageService = Depends(get_storage_service),
) -> EditingBriefRead:
    draft = editing_service.get_draft(project_id, draft_id)
    result = build_brief(draft.document, storage)
    result.draft_revision = draft.draft_revision
    return result


@router.get("/drafts/{draft_id}/timeline", response_model=TimelinePageRead)
def get_draft_timeline(
    project_id: str,
    draft_id: str,
    sequence_id: str | None = Query(default=None),
    start_ms: int | None = Query(default=None, ge=0),
    end_ms: int | None = Query(default=None, ge=0),
    track_types: str | None = Query(default=None),
    kinds: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=200),
    editing_service: EditingService = Depends(get_editing_service),
) -> TimelinePageRead:
    draft = editing_service.get_draft(project_id, draft_id)
    resolved_id = sequence_id or draft.sequence_id
    sequence = find_sequence(draft.document, resolved_id)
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


@router.post("/drafts/{draft_id}/discard", response_model=dict)
def discard_draft(
    project_id: str,
    draft_id: str,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
) -> dict[str, Any]:
    project_service.get_project(db, project_id)
    draft = editing_service.discard_draft(project_id, draft_id)
    return {
        "draft_id": draft.draft_id,
        "project_id": draft.project_id,
        "discarded": True,
    }


@router.post("/drafts/{draft_id}/keep", response_model=dict)
def keep_draft(
    project_id: str,
    draft_id: str,
    db: Session = Depends(get_db),
    project_service: ProjectService = Depends(get_project_service),
    editing_service: EditingService = Depends(get_editing_service),
    store: AgentStore = Depends(get_agent_store),
) -> dict[str, Any]:
    """Manually apply a validation-failed AI draft to the formal document."""

    project = project_service.get_project(db, project_id)
    draft = editing_service.get_draft(project_id, draft_id)
    session_id = draft.session_id
    turn_id = draft.turn_id
    commit = editing_service.keep_draft(db, project, draft_id)

    if session_id:
        session = db.get(DirectorSession, session_id)
        if session is not None and session.active_draft_id == draft_id:
            store.update_session_state(
                db,
                session,
                active_draft_id=None,
                replace_draft=True,
            )

    if turn_id:
        job = db.get(DirectorJob, turn_id)
        if (
            job is not None
            and job.project_id == project_id
            and job.draft_id == draft_id
        ):
            try:
                result = json.loads(job.result_json or "{}")
            except (TypeError, ValueError):
                result = {}
            if not isinstance(result, dict):
                result = {}
            result.update(
                {
                    "draft_kept": True,
                    "kept_draft_id": draft_id,
                    "kept_revision": commit.revision,
                }
            )
            store.update_job(
                db,
                job,
                draft_id=None,
                result_json=json.dumps(result, ensure_ascii=False),
            )
            store.append_event(
                db,
                job_id=job.id,
                event="draft.kept",
                payload={
                    "draft_id": draft_id,
                    "revision": commit.revision,
                    "committed": commit.committed,
                    "issues": commit.issues,
                },
                from_state=job.status,
                to_state=job.status,
            )

    editing_service.discard_draft(project_id, draft_id)
    return {
        "draft_id": draft_id,
        "project_id": project_id,
        "kept": True,
        "committed": commit.committed,
        "revision": commit.revision,
        "sequence_revision": commit.sequence_revision,
        "changed_item_ids": commit.changed_item_ids,
        "warnings": commit.warnings,
        "issues": commit.issues,
    }