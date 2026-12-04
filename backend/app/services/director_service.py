"""Persistence + orchestration boundary for director jobs.

The API layer never drives the state machine directly: it creates a job,
optionally runs it, and reads back the persisted result. Idempotency,
checkpoint resume, event logging and error mapping all live here.
"""

from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents.director.checkpoints import CheckpointStore, editing_root
from app.agents.director.contracts import DirectorInput, DirectorPlan
from app.agents.director.index_view import IndexView
from app.agents.director.llm import DirectorLLM, default_llm
from app.agents.director.orchestrator import (
    compute_input_hash,
    run_director_job,
)
from app.agents.director.states import DirectorState, TERMINAL_STATES
from app.services.director_index import build_project_index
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
from app.schemas.director import DirectorJobCreate, DirectorProgressRead
from app.storage.local import LocalStorageService

logger = logging.getLogger(__name__)

REVIEW_TIMEOUT_HOURS = 24

# A project may only have one director job in flight: the checkpoint directory
# is shared, so two concurrent runs would overwrite each other's acts.
ACTIVE_STATES = frozenset(
    {
        DirectorState.QUEUED,
        DirectorState.LOADING,
        DirectorState.BRIEFING,
        DirectorState.PLANNING,
        DirectorState.SCRIPTING,
        DirectorState.VALIDATING,
        DirectorState.REPAIRING,
        DirectorState.AWAITING_REVIEW,
    }
)
ACTIVE_STATUSES = frozenset(state.value for state in ACTIVE_STATES)


class DirectorService:
    def __init__(
        self,
        storage: LocalStorageService,
        llm: DirectorLLM | None = None,
        *,
        session_factory: Callable[[], Session] | None = None,
        max_workers: int = 2,
    ) -> None:
        self.storage = storage
        self.llm = llm or default_llm()
        self._session_factory = session_factory
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="director"
        )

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

    def get_progress(
        self, db: Session, project_id: str, job_id: str
    ) -> DirectorProgressRead:
        """Return live progress for the UI without adding DB columns.

        Material counts come from the persisted ``input_json``; act/shot counts
        come from the checkpoint files the orchestrator already writes.
        """

        job = self.get_job(db, project_id, job_id, auto_approve=False)

        media_count = scene_count = moment_count = utterance_count = 0
        source_duration_ms = 0
        target_acts = 5
        try:
            payload = json.loads(job.input_json)
            index = payload.get("index") or {}
            constraints = payload.get("constraints") or {}
            target_acts = int(constraints.get("target_acts") or target_acts)
            stats = index.get("stats") or {}
            media_count = int(
                stats.get("media_count") or len(index.get("media") or [])
            )
            scene_count = int(
                stats.get("scene_count") or len(index.get("scenes") or [])
            )
            moment_count = int(
                stats.get("key_moment_count")
                or len(index.get("key_moments") or [])
            )
            utterance_count = int(
                stats.get("utterance_count")
                or len(index.get("utterances") or [])
            )
            source_duration_ms = int(
                stats.get("total_duration_ms")
                or sum(
                    int(item.get("duration_ms") or 0)
                    for item in index.get("media") or []
                    if isinstance(item, dict)
                )
            )
        except (ValueError, TypeError):
            pass

        store = CheckpointStore(editing_root(self.storage.root, job.project_id))
        structure = store.read_checkpoint("structure.json")
        structure_ready = isinstance(structure, dict)
        act_ids: list[str] = []
        if structure_ready:
            act_ids = [
                str(item.get("act_id"))
                for item in structure.get("acts") or []
                if isinstance(item, dict) and item.get("act_id")
            ]
        if not act_ids:
            act_ids = [f"act_{number}" for number in range(1, target_acts + 1)]

        done = store.completed_act_ids()
        done_set = set(done)
        shots_done = 0
        for act_id in done:
            act_payload = store.read_act(act_id)
            if isinstance(act_payload, dict):
                shots = act_payload.get("shots")
                if isinstance(shots, list):
                    shots_done += len(shots)

        current_act: str | None = None
        if job.status == DirectorState.SCRIPTING.value:
            current_act = next(
                (act_id for act_id in act_ids if act_id not in done_set), None
            )

        started = job.started_at
        if started is not None and started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        finished = job.finished_at
        if finished is not None and finished.tzinfo is None:
            finished = finished.replace(tzinfo=timezone.utc)
        end = finished or datetime.now(timezone.utc)
        elapsed = max(0, int((end - started).total_seconds())) if started else 0

        return DirectorProgressRead(
            job_id=job.id,
            status=job.status,
            elapsed_seconds=elapsed,
            media_count=media_count,
            scene_count=scene_count,
            moment_count=moment_count,
            utterance_count=utterance_count,
            source_duration_ms=source_duration_ms,
            structure_ready=structure_ready,
            acts_done=min(len(done), len(act_ids)),
            acts_total=len(act_ids),
            shots_done=shots_done,
            validation_ready=store.has_checkpoint("validation.json"),
            current_act=current_act,
            updated_at=job.updated_at,
        )

    # -- create ----------------------------------------------------------

    def _build_input(
        self, project_id: str, payload: DirectorJobCreate, index: dict[str, Any]
    ) -> DirectorInput:
        return DirectorInput(
            job_id=generate_job_id(),
            project_id=project_id,
            index=index,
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

        # Read the material from the database first. This is what makes the
        # director reason about the actual project assets instead of accepting
        # an arbitrary client-supplied index.
        index = payload.index or build_project_index(db, project_id)
        try:
            view = IndexView.from_dict(index)
        except ValueError as exc:
            raise DirectorJobConflictError(f"素材索引不可用：{exc}") from exc

        inp = self._build_input(project_id, payload, index)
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

        active = db.scalar(
            select(DirectorJob).where(
                DirectorJob.project_id == project_id,
                DirectorJob.status.in_(ACTIVE_STATUSES),
            )
        )
        if active is not None:
            raise DirectorJobConflictError(
                "这个项目已经有一个方案在生成中，请等它完成后再试"
            )

        job = DirectorJob(
            id=inp.job_id,
            project_id=project_id,
            status=DirectorState.QUEUED.value,
            input_hash=input_hash,
            input_json=inp.model_dump_json(),
            brief_json="{}",
            model=str(getattr(self.llm, "model", "stub")),
        )
        try:
            db.add(job)
            db.commit()
            db.refresh(job)
        except Exception:
            db.rollback()
            logger.exception("Failed to persist director job %s", inp.job_id)
            raise

        # A new input must not inherit the previous job's stage checkpoints.
        CheckpointStore(editing_root(self.storage.root, project_id)).reset()

        if payload.execute:
            if payload.background and self._session_factory is not None:
                self._executor.submit(self._run_guarded, job.id)
                return job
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
        if (
            not review_action
            and job.status in ACTIVE_STATUSES
            and job.status != DirectorState.QUEUED.value
        ):
            raise DirectorJobConflictError("作业正在执行中，请稍候")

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

        def _cancelled() -> bool:
            # cancel_job writes from another session; refresh to observe it.
            try:
                db.refresh(job)
            except Exception:  # pragma: no cover - defensive
                return False
            return job.status == DirectorState.CANCELLED.value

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
            cancel_check=_cancelled,
            on_transition=lambda state: self._persist_progress(db, job, state),
        )
        self._apply_result(db, job, result)
        return job

    def _persist_progress(
        self, db: Session, job: DirectorJob, state: DirectorState
    ) -> None:
        """Expose the orchestrator's state to pollers while it runs."""

        if state in TERMINAL_STATES or job.status == state.value:
            # Final status is written together with the plan by _apply_result,
            # so a poller never sees "completed" before plan_json exists.
            return
        job.status = state.value
        try:
            db.commit()
        except Exception:
            db.rollback()
            logger.exception("Failed to persist director progress for %s", job.id)

    def _run_guarded(self, job_id: str) -> None:
        """Background worker entry point.

        A failed worker must never leave the job stuck in an active state, so
        unexpected exceptions are mapped onto ``failed`` here.
        """

        assert self._session_factory is not None
        try:
            with self._session_factory() as db:
                job = db.get(DirectorJob, job_id)
                if job is None:
                    return
                self.run_job(db, job.project_id, job.id)
        except Exception:
            logger.exception("Unhandled director worker error for %s", job_id)
            try:
                with self._session_factory() as db:
                    job = db.get(DirectorJob, job_id)
                    if job is not None and job.status not in {
                        state.value for state in TERMINAL_STATES
                    }:
                        job.status = DirectorState.FAILED.value
                        job.error_code = job.error_code or "E601"
                        job.error_message = job.error_message or "导演任务异常终止"
                        job.finished_at = datetime.now(timezone.utc)
                        db.commit()
            except Exception:
                logger.exception("Failed to mark director job %s failed", job_id)

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)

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
