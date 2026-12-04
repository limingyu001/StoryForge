"""Persistence + orchestration boundary for director jobs.

The API layer never drives the state machine directly: it creates a job,
optionally runs it, and reads back the persisted result. Idempotency,
checkpoint resume, event logging and error mapping all live here.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents.director.checkpoints import editing_root
from app.agents.director.contracts import DirectorInput, DirectorPlan
from app.agents.director.index_view import IndexView
from app.agents.director.llm import DirectorLLM, default_llm
from app.agents.director.orchestrator import (
    compute_input_hash,
    run_director_job,
)
from app.agents.director.states import DirectorState, TERMINAL_STATES
from app.core.exceptions import (
    DirectorJobConflictError,
    DirectorJobNotFoundError,
    ProjectNotFoundError,
)
from app.models.director_job import (
    DirectorEventRecord,
    DirectorJob,
    generate_job_id,
)
from app.models.project import Project
from app.schemas.director import DirectorJobCreate
from app.storage.local import LocalStorageService

logger = logging.getLogger(__name__)

REVIEW_TIMEOUT_HOURS = 24


class DirectorService:
    def __init__(
        self,
        storage: LocalStorageService,
        llm: DirectorLLM | None = None,
    ) -> None:
        self.storage = storage
        self.llm = llm or default_llm()

    # -- queries ---------------------------------------------------------

    def get_job(
        self,
        db: Session,
        project_id: str,
        job_id: str,
        *,
        auto_approve: bool = True,
    ) -> DirectorJob:
        job = db.get(DirectorJob, job_id)
        if job is None or job.project_id != project_id:
            raise DirectorJobNotFoundError(job_id)
        if auto_approve:
            return self._auto_approve_if_expired(db, job)
        return job

    def _auto_approve_if_expired(self, db: Session, job: DirectorJob) -> DirectorJob:
        """Docs 2.2: ``awaiting_review`` auto-approves after 24h of silence."""

        if job.status != DirectorState.AWAITING_REVIEW.value or job.updated_at is None:
            return job
        try:
            inp = DirectorInput.model_validate_json(job.input_json)
        except ValueError:  # pragma: no cover - corrupt stored payload
            return job
        if inp.policy.review_timeout_action != "auto_approve":
            return job

        updated = job.updated_at
        if updated.tzinfo is None:  # SQLite returns naive datetimes
            updated = updated.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) - updated < timedelta(hours=REVIEW_TIMEOUT_HOURS):
            return job

        logger.info("Director job %s auto-approved after review timeout", job.id)
        return self.run_job(
            db, job.project_id, job.id, review_action="timeout"
        )

    def list_jobs(self, db: Session, project_id: str) -> list[DirectorJob]:
        statement = (
            select(DirectorJob)
            .where(DirectorJob.project_id == project_id)
            .order_by(DirectorJob.started_at.desc())
        )
        return list(db.scalars(statement).all())

    def get_plan(self, db: Session, project_id: str, job_id: str) -> dict[str, Any] | None:
        job = self.get_job(db, project_id, job_id)
        if not job.plan_json:
            return None
        return json.loads(job.plan_json)

    # -- create ----------------------------------------------------------

    def _build_input(self, project_id: str, payload: DirectorJobCreate) -> DirectorInput:
        return DirectorInput(
            job_id=generate_job_id(),
            project_id=project_id,
            index=payload.index,
            intent=payload.intent,
            constraints=payload.constraints,
            policy=payload.policy,
        )

    def create_job(
        self, db: Session, project_id: str, payload: DirectorJobCreate
    ) -> DirectorJob:
        project = db.get(Project, project_id)
        if project is None:
            raise ProjectNotFoundError(project_id)

        inp = self._build_input(project_id, payload)
        try:
            view = IndexView.from_dict(payload.index)
        except ValueError:
            view = IndexView()
        input_hash = compute_input_hash(inp, view)

        # Idempotency: a completed job with the same hash is reused verbatim.
        existing = db.scalar(
            select(DirectorJob).where(
                DirectorJob.project_id == project_id,
                DirectorJob.input_hash == input_hash,
                DirectorJob.status == DirectorState.COMPLETED.value,
            )
        )
        if existing is not None:
            logger.info("Reusing completed director job %s for hash %s", existing.id, input_hash[:12])
            return existing

        job = DirectorJob(
            id=inp.job_id,
            project_id=project_id,
            status=DirectorState.QUEUED.value,
            input_hash=input_hash,
            input_json=inp.model_dump_json(),
            brief_json="{}",
        )
        try:
            db.add(job)
            db.commit()
            db.refresh(job)
        except Exception:
            db.rollback()
            logger.exception("Failed to persist director job %s", inp.job_id)
            raise

        if payload.execute:
            return self.run_job(db, project_id, job.id)
        return job

    # -- run / resume ----------------------------------------------------

    def run_job(
        self,
        db: Session,
        project_id: str,
        job_id: str,
        *,
        review_action: Literal["approve", "reject", "timeout"] | None = None,
        feedback: str | None = None,
    ) -> DirectorJob:
        job = self.get_job(db, project_id, job_id, auto_approve=False)
        if job.status in {state.value for state in TERMINAL_STATES} and not review_action:
            return job  # terminal jobs are idempotent, including cancellation

        inp = DirectorInput.model_validate_json(job.input_json)
        # Rebuild the hash from the persisted input so resume is consistent.
        try:
            view = IndexView.from_dict(inp.index)
        except ValueError:
            view = IndexView()

        start_state = self._start_state(job.status)
        start_seq = db.scalar(
            select(func.coalesce(func.max(DirectorEventRecord.seq), 0)).where(
                DirectorEventRecord.job_id == job.id
            )
        ) or 0
        existing_plan = (
            DirectorPlan.model_validate_json(job.plan_json) if job.plan_json else None
        )

        result = run_director_job(
            inp,
            editing_dir=editing_root(self.storage.root, project_id),
            llm=self.llm,
            view=view,
            start_state=start_state,
            start_seq=start_seq,
            attempts=job.attempts,
            repair_attempts=job.repair_count,
            revision_count=job.revision_count,
            feedback=feedback,
            review_action=review_action,
            existing_plan=existing_plan,
        )
        self._apply_result(db, job, result)
        return job

    @staticmethod
    def _start_state(status: str) -> DirectorState:
        try:
            state = DirectorState(status)
        except ValueError:
            return DirectorState.QUEUED
        if state in TERMINAL_STATES or state == DirectorState.CANCELLED:
            return DirectorState.QUEUED  # retryable failed job: checkpoint resume
        return state

    def _apply_result(self, db: Session, job: DirectorJob, result: Any) -> None:
        job.status = result.state.value
        job.plan_json = result.plan.model_dump_json() if result.plan else None
        job.degraded = result.degraded
        job.error_code = result.error_code
        job.error_message = result.error_message
        job.attempts = result.attempts
        job.repair_count = result.repair_attempts
        job.revision_count = result.revision_count
        job.cost_usd = result.cost_usd
        job.tokens_in = result.tokens_in
        job.tokens_out = result.tokens_out
        if result.plan:
            job.model = result.plan.provenance.model
            job.brief_json = result.plan.brief.model_dump_json()
        if result.state in TERMINAL_STATES or result.state == DirectorState.CANCELLED:
            job.finished_at = datetime.now(timezone.utc)

        for event in result.events:
            seq = int(event["seq"])
            duplicate = db.scalar(
                select(DirectorEventRecord.id).where(
                    DirectorEventRecord.job_id == job.id,
                    DirectorEventRecord.seq == seq,
                )
            )
            if duplicate is not None:
                continue
            db.add(
                DirectorEventRecord(
                    job_id=job.id,
                    seq=seq,
                    from_state=event["from_state"],
                    to_state=event["to_state"],
                    event=event["event"],
                    payload_json=json.dumps(
                        event.get("payload", {}), ensure_ascii=False
                    ),
                )
            )
        try:
            db.commit()
            db.refresh(job)
        except Exception:
            db.rollback()
            logger.exception("Failed to persist director result for %s", job.id)
            raise

    # -- cancel / review -------------------------------------------------

    def cancel_job(self, db: Session, project_id: str, job_id: str) -> DirectorJob:
        job = self.get_job(db, project_id, job_id)
        if job.status in {state.value for state in TERMINAL_STATES}:
            raise DirectorJobConflictError("作业已结束，无法取消")
        if job.status == DirectorState.CANCELLED.value:
            return job
        previous = job.status
        job.status = DirectorState.CANCELLED.value
        job.finished_at = datetime.now(timezone.utc)
        last_seq = db.scalar(
            select(func.coalesce(func.max(DirectorEventRecord.seq), 0)).where(
                DirectorEventRecord.job_id == job.id
            )
        ) or 0
        db.add(
            DirectorEventRecord(
                job_id=job.id,
                seq=last_seq + 1,
                from_state=previous,
                to_state=DirectorState.CANCELLED.value,
                event="CANCEL",
                payload_json="{}",
            )
        )
        db.commit()
        db.refresh(job)
        return job

    def review_job(
        self,
        db: Session,
        project_id: str,
        job_id: str,
        *,
        approve: bool,
        feedback: str | None = None,
    ) -> DirectorJob:
        job = self.get_job(db, project_id, job_id)
        if job.status != DirectorState.AWAITING_REVIEW.value:
            raise DirectorJobConflictError("作业不在人工确认状态")
        return self.run_job(
            db,
            project_id,
            job_id,
            review_action="approve" if approve else "reject",
            feedback=feedback,
        )
