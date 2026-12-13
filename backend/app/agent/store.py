"""Persistence helpers for agent sessions, turns, artifacts and events."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agent.errors import (
    AgentArtifactNotFoundError,
    AgentSessionNotFoundError,
    AgentTurnNotFoundError,
)
from app.agent.models import (
    DirectorArtifact,
    DirectorEvent,
    DirectorJob,
    DirectorMessage,
    DirectorSession,
)

TERMINAL_TURN_STATES = {
    "completed",
    "partial",
    "failed",
    "cancelled",
    "blocked",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _dump(value: Any) -> str:
    return json.dumps(
        value, ensure_ascii=False, separators=(",", ":"), default=str
    )


def _load(raw: str | None, fallback: Any) -> Any:
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return fallback


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


class AgentStore:
    """Small repository over the ``director_*`` tables.

    Each call takes the caller's SQLAlchemy session. The orchestrator creates a
    session per turn, so the store never holds a long-lived connection.
    """

    # --- Sessions -------------------------------------------------------

    def get_or_create_session(
        self, db: Session, project_id: str
    ) -> DirectorSession:
        session = db.scalar(
            select(DirectorSession)
            .where(
                DirectorSession.project_id == project_id,
                DirectorSession.status == "active",
            )
            .order_by(DirectorSession.created_at.desc())
            .limit(1)
        )
        if session is not None:
            return session
        session = DirectorSession(
            id=_id("dsn"),
            project_id=project_id,
            plan_job_id=None,
            status="active",
            active_plan_revision=0,
            session_state_json="{}",
            created_at=_now(),
            updated_at=_now(),
        )
        db.add(session)
        db.commit()
        db.refresh(session)
        return session

    def get_session(
        self, db: Session, project_id: str, session_id: str
    ) -> DirectorSession:
        session = db.get(DirectorSession, session_id)
        if session is None or session.project_id != project_id:
            raise AgentSessionNotFoundError("会话不存在")
        return session

    def get_active_session(
        self, db: Session, project_id: str
    ) -> DirectorSession | None:
        return db.scalar(
            select(DirectorSession)
            .where(
                DirectorSession.project_id == project_id,
                DirectorSession.status == "active",
            )
            .order_by(DirectorSession.created_at.desc())
            .limit(1)
        )

    def update_session_state(
        self,
        db: Session,
        session: DirectorSession,
        *,
        active_draft_id: str | None = None,
        current_turn_id: str | None = None,
        state_patch: dict[str, Any] | None = None,
        replace_draft: bool = False,
        replace_turn: bool = False,
    ) -> None:
        if replace_draft:
            session.active_draft_id = active_draft_id
        elif active_draft_id is not None:
            session.active_draft_id = active_draft_id
        if replace_turn:
            session.current_turn_id = current_turn_id
        elif current_turn_id is not None:
            session.current_turn_id = current_turn_id
        if state_patch:
            # Another writer may have updated the state while this instance
            # was held (for example a preview artifact written by a tool).
            # Merge into the stored value, not a stale in-memory copy.
            try:
                db.refresh(session, attribute_names=["session_state_json"])
            except Exception:
                pass
            state = _load(session.session_state_json, {})
            if not isinstance(state, dict):
                state = {}
            state.update(state_patch)
            session.session_state_json = _dump(state)
        session.updated_at = _now()
        db.commit()

    def session_read(self, session: DirectorSession) -> dict[str, Any]:
        return {
            "session_id": session.id,
            "project_id": session.project_id,
            "status": session.status,
            "active_draft_id": session.active_draft_id,
            "current_turn_id": session.current_turn_id,
            "state": _load(session.session_state_json, {}),
            "created_at": _iso(session.created_at),
            "updated_at": _iso(session.updated_at),
        }

    # --- Messages -------------------------------------------------------

    def add_message(
        self,
        db: Session,
        *,
        session_id: str,
        role: str,
        text: str,
        structured: dict[str, Any] | None = None,
        artifact_ids: list[str] | None = None,
        client_message_id: str | None = None,
    ) -> DirectorMessage:
        message = DirectorMessage(
            id=_id("dms"),
            session_id=session_id,
            role=role,
            text=text,
            structured_json=_dump(structured or {}),
            artifact_ids_json=_dump(artifact_ids or []),
            client_message_id=client_message_id,
            created_at=_now(),
        )
        db.add(message)
        db.commit()
        db.refresh(message)
        return message

    def find_message_by_client_id(
        self, db: Session, session_id: str, client_message_id: str
    ) -> DirectorMessage | None:
        return db.scalar(
            select(DirectorMessage)
            .where(
                DirectorMessage.session_id == session_id,
                DirectorMessage.client_message_id == client_message_id,
            )
            .limit(1)
        )

    def list_messages(
        self, db: Session, session_id: str, *, limit: int = 100
    ) -> list[DirectorMessage]:
        rows = db.scalars(
            select(DirectorMessage)
            .where(DirectorMessage.session_id == session_id)
            .order_by(DirectorMessage.created_at.desc())
            .limit(max(1, min(limit, 500)))
        ).all()
        return list(reversed(rows))

    def message_read(self, message: DirectorMessage) -> dict[str, Any]:
        return {
            "message_id": message.id,
            "session_id": message.session_id,
            "role": message.role,
            "text": message.text,
            "structured": _load(message.structured_json, {}),
            "artifact_ids": _load(message.artifact_ids_json, []),
            "client_message_id": message.client_message_id,
            "created_at": _iso(message.created_at),
        }

    # --- Turns / jobs ---------------------------------------------------

    def create_job(
        self,
        db: Session,
        *,
        project_id: str,
        session_id: str,
        input_payload: dict[str, Any],
        model: str,
        prompt_version: str,
        stage: str | None = None,
    ) -> DirectorJob:
        job = DirectorJob(
            id=_id("turn"),
            project_id=project_id,
            session_id=session_id,
            status="queued",
            stage=stage,
            input_hash="",
            input_json=_dump(input_payload),
            brief_json="{}",
            degraded=False,
            attempts=0,
            repair_count=0,
            revision_count=0,
            cancel_requested=False,
            cost_usd=0.0,
            tokens_in=0,
            tokens_out=0,
            model=model,
            prompt_version=prompt_version,
            started_at=_now(),
            updated_at=_now(),
        )
        db.add(job)
        db.commit()
        db.refresh(job)
        return job

    def get_job(self, db: Session, project_id: str, turn_id: str) -> DirectorJob:
        job = db.get(DirectorJob, turn_id)
        if job is None or job.project_id != project_id:
            raise AgentTurnNotFoundError("turn 不存在")
        return job

    def update_job(self, db: Session, job: DirectorJob, **fields: Any) -> None:
        for key, value in fields.items():
            if hasattr(job, key):
                setattr(job, key, value)
        job.updated_at = _now()
        db.commit()
        db.refresh(job)

    def finish_job(
        self,
        db: Session,
        job: DirectorJob,
        *,
        status: str,
        result: dict[str, Any] | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> None:
        job.status = status
        job.result_json = _dump(result or {})
        job.error_code = error_code
        job.error_message = error_message
        job.finished_at = _now()
        job.updated_at = _now()
        db.commit()
        db.refresh(job)

    def job_read(self, job: DirectorJob) -> dict[str, Any]:
        return {
            "turn_id": job.id,
            "project_id": job.project_id,
            "session_id": job.session_id,
            "status": job.status,
            "stage": job.stage,
            "draft_id": job.draft_id,
            "input": _load(job.input_json, {}),
            "result": _load(job.result_json, {}),
            "error_code": job.error_code,
            "error_message": job.error_message,
            "tokens_in": job.tokens_in,
            "tokens_out": job.tokens_out,
            "cost_usd": job.cost_usd,
            "model": job.model,
            "prompt_version": job.prompt_version,
            "started_at": _iso(job.started_at),
            "finished_at": _iso(job.finished_at),
            "updated_at": _iso(job.updated_at),
        }

    # --- Events ---------------------------------------------------------

    def append_event(
        self,
        db: Session,
        *,
        job_id: str,
        event: str,
        payload: dict[str, Any] | None = None,
        from_state: str = "",
        to_state: str = "",
    ) -> DirectorEvent:
        for _ in range(4):
            current = db.scalar(
                select(func.max(DirectorEvent.seq)).where(
                    DirectorEvent.job_id == job_id
                )
            )
            row = DirectorEvent(
                job_id=job_id,
                seq=int(current or 0) + 1,
                from_state=from_state,
                to_state=to_state,
                event=event,
                payload_json=_dump(payload or {}),
                at=_now(),
            )
            db.add(row)
            try:
                db.commit()
                db.refresh(row)
                return row
            except IntegrityError:
                db.rollback()
                continue
        raise RuntimeError("无法写入 turn 事件（seq 冲突）")

    def list_events(
        self,
        db: Session,
        job_id: str,
        *,
        since_seq: int = 0,
        limit: int = 1000,
    ) -> list[DirectorEvent]:
        return list(
            db.scalars(
                select(DirectorEvent)
                .where(
                    DirectorEvent.job_id == job_id,
                    DirectorEvent.seq > max(0, since_seq),
                )
                .order_by(DirectorEvent.seq)
                .limit(max(1, min(limit, 2000)))
            ).all()
        )

    def event_read(self, row: DirectorEvent) -> dict[str, Any]:
        return {
            "seq": row.seq,
            "turn_id": row.job_id,
            "event": row.event,
            "from_state": row.from_state,
            "to_state": row.to_state,
            "payload": _load(row.payload_json, {}),
            "at": _iso(row.at),
        }

    # --- Recovery -------------------------------------------------------

    def recover_interrupted(self, db: Session) -> list[str]:
        """Close turns orphaned by a process restart.

        The orchestrator runs turns in process-local threads and drafts live in
        process memory. A reload/restart therefore cannot resume a running
        turn; leaving it ``running`` makes the workbench poll forever. Mark the
        job terminal here. Committed checkpoints are already in the formal
        document, so they are preserved and reported.
        """

        jobs = list(
            db.scalars(
                select(DirectorJob).where(
                    DirectorJob.status.in_(("queued", "running"))
                )
            ).all()
        )
        recovered: list[str] = []
        for job in jobs:
            events = self.list_events(db, job.id, limit=2000)
            committed = []
            for event in events:
                if event.event != "checkpoint.committed":
                    continue
                payload = _load(event.payload_json, {})
                stage = str(payload.get("stage") or "").strip()
                if stage and stage not in committed:
                    committed.append(stage)
            status = "partial" if committed else "failed"
            if committed:
                summary = (
                    "服务重启，任务收尾中断；已提交的 checkpoint 保留："
                    + "、".join(committed)
                )
            else:
                summary = "服务重启，任务中断；正式文档未变"
            self.finish_job(
                db,
                job,
                status=status,
                result={
                    "status": status,
                    "completed_stages": committed,
                    "committed_checkpoints": committed,
                    "stages": [],
                    "interrupted": True,
                    "human_summary": summary,
                },
                error_code="AGENT_TURN_INTERRUPTED",
                error_message=summary,
            )
            self.append_event(
                db,
                job_id=job.id,
                event="turn.interrupted",
                payload={
                    "human_summary": summary,
                    "completed_stages": committed,
                    "committed_checkpoints": committed,
                },
                from_state="running",
                to_state=status,
            )
            if job.session_id:
                session = db.get(DirectorSession, job.session_id)
                if session is not None:
                    self.update_session_state(
                        db,
                        session,
                        active_draft_id=None,
                        replace_draft=True,
                        current_turn_id=None,
                        replace_turn=True,
                        state_patch={"interrupted_turn_id": job.id},
                    )
            recovered.append(job.id)
        return recovered

    # --- Artifacts ------------------------------------------------------

    def create_artifact(
        self,
        db: Session,
        *,
        session_id: str,
        project_id: str,
        kind: str,
        status: str,
        payload: dict[str, Any],
        human_summary: str = "",
        base_editing_revision: int = 0,
        base_sequence_revision: int | None = None,
        report: dict[str, Any] | None = None,
    ) -> DirectorArtifact:
        artifact = DirectorArtifact(
            id=_id("art"),
            session_id=session_id,
            project_id=project_id,
            kind=kind,
            status=status,
            base_plan_revision=0,
            base_editing_revision=base_editing_revision,
            base_sequence_revision=base_sequence_revision,
            payload_json=_dump(payload),
            report_json=_dump(report) if report is not None else None,
            human_summary=(human_summary or "")[:512],
            created_at=_now(),
            updated_at=_now(),
        )
        db.add(artifact)
        db.commit()
        db.refresh(artifact)
        return artifact

    def get_artifact(
        self, db: Session, project_id: str, artifact_id: str
    ) -> DirectorArtifact:
        artifact = db.get(DirectorArtifact, artifact_id)
        if artifact is None or artifact.project_id != project_id:
            raise AgentArtifactNotFoundError("产物不存在")
        return artifact

    def update_artifact(
        self,
        db: Session,
        artifact: DirectorArtifact,
        *,
        status: str | None = None,
        payload: dict[str, Any] | None = None,
        report: dict[str, Any] | None = None,
        human_summary: str | None = None,
        applied: bool = False,
    ) -> None:
        if status is not None:
            artifact.status = status
        if payload is not None:
            artifact.payload_json = _dump(payload)
        if report is not None:
            artifact.report_json = _dump(report)
        if human_summary is not None:
            artifact.human_summary = human_summary[:512]
        if applied:
            artifact.applied_at = _now()
        artifact.updated_at = _now()
        db.commit()
        db.refresh(artifact)

    def artifact_read(self, artifact: DirectorArtifact) -> dict[str, Any]:
        return {
            "artifact_id": artifact.id,
            "session_id": artifact.session_id,
            "project_id": artifact.project_id,
            "kind": artifact.kind,
            "status": artifact.status,
            "base_editing_revision": artifact.base_editing_revision,
            "base_sequence_revision": artifact.base_sequence_revision,
            "payload": _load(artifact.payload_json, {}),
            "report": _load(artifact.report_json, {}),
            "human_summary": artifact.human_summary,
            "created_at": _iso(artifact.created_at),
            "updated_at": _iso(artifact.updated_at),
            "applied_at": _iso(artifact.applied_at),
        }