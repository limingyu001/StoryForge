"""Persistence and orchestration for director conversations."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.director.contracts import DirectorPlan
from app.agents.director.revision_contracts import (
    ApplyPolicy,
    DirectorArtifact as DirectorArtifactPayload,
    PlanBase,
    RevisionIntent,
    RevisionPreserve,
    SelectionContext,
    StoryboardRevision,
    artifact_id,
    parse_artifact,
)
from app.agents.director.revision_orchestrator import DirectorRevisionOrchestrator
from app.agents.director.session_state import SessionState
from app.agents.editor.contracts import ApplyReport, EditingAgentCapabilities
from app.agents.editor.port import EditingAgentPort
from app.core.exceptions import (
    DirectorArtifactConflictError,
    DirectorArtifactNotFoundError,
    DirectorJobConflictError,
    DirectorSessionNotFoundError,
    ProjectNotFoundError,
)
from app.editing.service import EditingService
from app.models.director_job import DirectorJob
from app.models.director_session import (
    DirectorArtifact as DirectorArtifactRecord,
    DirectorMessage,
    DirectorSession,
    generate_artifact_id,
    generate_message_id,
    generate_session_id,
)
from app.models.project import Project
from app.schemas.director_conversation import (
    DirectorArtifactRead,
    DirectorMessageCreate,
    DirectorMessageRead,
    DirectorSessionRead,
    DirectorTurnRead,
)
from app.services.director_context_service import DirectorContextService
from app.services.director_progress import progress_registry
from app.storage.local import LocalStorageService

_PENDING_STATUSES = (
    "draft",
    "awaiting_confirm",
    "awaiting_apply",
    "applying",
)


class DirectorConversationService:
    def __init__(
        self,
        *,
        storage: LocalStorageService,
        editing_service: EditingService,
        llm,
        editing_agent: EditingAgentPort,
        context_messages: int = 12,
    ) -> None:
        self.storage = storage
        self.editing_service = editing_service
        self.llm = llm
        self.editing_agent = editing_agent
        self.context_service = DirectorContextService(
            storage=storage,
            editing_service=editing_service,
            editing_agent=editing_agent,
            context_messages=context_messages,
        )

    # -- sessions --------------------------------------------------------

    def create_session(
        self,
        db: Session,
        project_id: str,
        plan_job_id: str | None = None,
    ) -> DirectorSessionRead:
        project = db.get(Project, project_id)
        if project is None:
            raise ProjectNotFoundError(project_id)

        job = self._resolve_job(db, project_id, plan_job_id)
        existing = db.scalar(
            select(DirectorSession)
            .where(
                DirectorSession.project_id == project_id,
                DirectorSession.plan_job_id == job.id,
                DirectorSession.status == "active",
            )
            .order_by(DirectorSession.updated_at.desc())
        )
        if existing is not None:
            self._ensure_plan_file(db, existing, job)
            self._ensure_initial_first_cut(db, existing, job)
            db.commit()
            db.refresh(existing)
            return self._session_read(db, existing)

        # A regenerated plan starts a new conversation; keep the old sessions
        # queryable but stop them from talking about the previous shot list.
        active_sessions = list(
            db.scalars(
                select(DirectorSession).where(
                    DirectorSession.project_id == project_id,
                    DirectorSession.status == "active",
                )
            )
        )
        for session in active_sessions:
            session.status = "archived"

        session = DirectorSession(
            id=generate_session_id(),
            project_id=project_id,
            plan_job_id=job.id,
            status="active",
            active_plan_revision=1,
            session_state_json=SessionState().to_json(),
        )
        db.add(session)
        db.flush()
        self._ensure_plan_file(db, session, job)
        self._ensure_initial_first_cut(db, session, job)
        db.commit()
        db.refresh(session)
        return self._session_read(db, session)

    def get_session(
        self, db: Session, project_id: str, session_id: str
    ) -> DirectorSessionRead:
        session = self._get_session(db, project_id, session_id)
        return self._session_read(db, session)

    def list_messages(
        self,
        db: Session,
        project_id: str,
        session_id: str,
    ) -> list[DirectorMessageRead]:
        self._get_session(db, project_id, session_id)
        messages = list(
            db.scalars(
                select(DirectorMessage)
                .where(DirectorMessage.session_id == session_id)
                .order_by(DirectorMessage.created_at.asc())
            )
        )
        return [self._message_read(message) for message in messages]

    # -- messages --------------------------------------------------------

    def post_message(
        self,
        db: Session,
        project_id: str,
        session_id: str,
        payload: DirectorMessageCreate,
        *,
        progress_key: str | None = None,
    ) -> DirectorTurnRead:
        session = self._get_session(db, project_id, session_id)

        if payload.client_message_id:
            replay = db.scalar(
                select(DirectorMessage).where(
                    DirectorMessage.session_id == session.id,
                    DirectorMessage.client_message_id == payload.client_message_id,
                )
            )
            if replay is not None:
                replay_structured = _json_dict(replay.structured_json)
                director_message_id = replay_structured.get(
                    "director_message_id"
                )
                if director_message_id:
                    director_message = db.get(
                        DirectorMessage, str(director_message_id)
                    )
                    if director_message is not None:
                        return self._turn_from_message(db, director_message)
                return self._turn_from_message(db, replay)

        state = SessionState.from_json(session.session_state_json)
        pending_records = list(
            db.scalars(
                select(DirectorArtifactRecord).where(
                    DirectorArtifactRecord.session_id == session.id,
                    DirectorArtifactRecord.status.in_(_PENDING_STATUSES),
                )
            )
        )
        # The initial "lay the plan as the first cut" offer is pending, but it
        # must not lock the user out of asking for a revision first.
        pending = next(
            (
                record
                for record in pending_records
                if record.id != state.initial_first_cut_artifact_id
            ),
            None,
        )
        if pending is not None:
            raise DirectorArtifactConflictError(
                "还有一条修改没有确认或取消，请先处理它"
            )

        selection = (
            SelectionContext(**payload.selection.model_dump())
            if payload.selection is not None
            else None
        )
        user_message = self._add_message(
            db,
            session,
            role="user",
            text=payload.text,
            artifact_ids=[],
            structured={
                "selection": selection.model_dump(mode="json")
                if selection
                else None,
                "mode": payload.mode,
            },
            client_message_id=payload.client_message_id,
        )

        def report(stage: str, message: str) -> None:
            if progress_key:
                progress_registry.update(
                    session.id, progress_key, stage, message
                )

        report("context", "正在读取导演方案和时间线")
        context = self.context_service.build_context(db, session, selection)
        turn = DirectorRevisionOrchestrator(self.llm).handle_message(
            payload.text, selection, context, progress=report
        )

        artifact_records: list[DirectorArtifactRecord] = []
        store = self.context_service.plan_store(project_id)
        for artifact in turn.result.artifacts:
            record = self._persist_artifact(
                db,
                session,
                artifact,
                turn.result.status,
                store,
                turn.plan,
            )
            context.state.mark_pending(record.id)
            artifact_records.append(record)

        session.session_state_json = context.state.to_json()
        director_message = self._add_message(
            db,
            session,
            role="director",
            text=turn.result.message,
            artifact_ids=[record.id for record in artifact_records],
            structured={
                "needs_clarification": turn.result.needs_clarification,
                "clarification_question": turn.result.clarification_question,
                "status": turn.result.status,
                "warnings": turn.result.warnings,
            },
        )
        # Link the user turn to its reply so a retried client message returns
        # the director's answer, not the bare user message.
        user_structured = _json_dict(user_message.structured_json)
        user_structured["director_message_id"] = director_message.id
        user_message.structured_json = json.dumps(
            user_structured, ensure_ascii=False
        )
        db.commit()
        db.refresh(director_message)
        for record in artifact_records:
            db.refresh(record)

        should_apply = payload.mode == "apply_directly" or (
            payload.mode == "auto" and turn.result.status == "awaiting_apply"
        )
        if should_apply:
            previous_applied = False
            turn_failed = False
            turn_blocked = False
            for record in artifact_records:
                if turn_failed:
                    self._fail_artifact_record(
                        session,
                        record,
                        "同一轮的前一条修订没有成功，本 artifact 未执行",
                    )
                    continue
                if turn_blocked:
                    self._fail_artifact_record(
                        session,
                        record,
                        "同一轮的前一条修订还在等待确认，本 artifact 未执行",
                    )
                    continue
                if previous_applied:
                    # Framework first, then detail: the document, binding and
                    # revisions changed, so rebuild context and rebase the
                    # detail artifact onto the new baseline.
                    context = self.context_service.build_context(
                        db, session, None
                    )
                    if record.kind == "detail_edit":
                        self._rebase_detail_record(record, context)
                # ``confirm_required`` / ``dry_run`` artifacts must wait for an
                # explicit confirm; only ``apply_directly`` overrides them.
                if (
                    payload.mode != "apply_directly"
                    and _policy_blocks_auto_apply(record)
                ):
                    turn_blocked = True
                    continue
                report(
                    "applying",
                    "正在把修改应用到时间线"
                    if record.kind == "detail_edit"
                    else "正在铺设/重剪时间线",
                )
                self._apply_artifact(
                    db,
                    session,
                    record,
                    context,
                    confirmed=payload.mode == "apply_directly",
                )
                if record.status == "applied":
                    previous_applied = True
                elif record.status not in {"awaiting_confirm", "awaiting_apply"}:
                    turn_failed = True
            db.commit()
            for record in artifact_records:
                db.refresh(record)

        return self._turn_from_message(db, director_message)

    # -- artifacts -------------------------------------------------------

    def get_artifact(
        self, db: Session, project_id: str, artifact_id_value: str
    ) -> DirectorArtifactRead:
        record = self._get_artifact(db, project_id, artifact_id_value)
        return self._artifact_read(record)

    def confirm_artifact(
        self,
        db: Session,
        project_id: str,
        artifact_id_value: str,
        *,
        expected_editing_revision: int | None = None,
    ) -> DirectorArtifactRead:
        record = self._get_artifact(db, project_id, artifact_id_value)
        if record.status not in {"draft", "awaiting_confirm", "awaiting_apply"}:
            raise DirectorArtifactConflictError(
                "这个修改已经处理过，不能重复应用"
            )
        session = self._get_session(db, project_id, record.session_id)
        context = self.context_service.build_context(db, session, None)
        if (
            expected_editing_revision is not None
            and expected_editing_revision != context.editing_revision
        ):
            raise DirectorArtifactConflictError("时间线已经变化，请刷新后再试")
        try:
            self._apply_artifact(
                db, session, record, context, confirmed=True
            )
        except DirectorArtifactConflictError as exc:
            # The artifact was generated against an older timeline. Mark it
            # terminal so the UI shows "有冲突" instead of leaving an apply
            # button that can only fail again.
            self._mark_artifact_conflict(
                db, session, record, context, str(exc)
            )
            db.commit()
            db.refresh(record)
            return self._artifact_read(record)
        db.commit()
        db.refresh(record)
        return self._artifact_read(record)

    def cancel_artifact(
        self, db: Session, project_id: str, artifact_id_value: str
    ) -> DirectorArtifactRead:
        record = self._get_artifact(db, project_id, artifact_id_value)
        if record.status in {"applied", "applying"}:
            raise DirectorArtifactConflictError("这个修改已经应用，不能取消")
        record.status = "cancelled"
        session = self._get_session(db, project_id, record.session_id)
        state = SessionState.from_json(session.session_state_json)
        state.pending_artifact_ids = [
            item for item in state.pending_artifact_ids if item != record.id
        ]
        session.session_state_json = state.to_json()
        db.commit()
        db.refresh(record)
        return self._artifact_read(record)

    def capabilities(self) -> EditingAgentCapabilities:
        return self.editing_agent.capabilities()

    # -- apply -----------------------------------------------------------

    def _apply_artifact(
        self,
        db: Session,
        session: DirectorSession,
        record: DirectorArtifactRecord,
        context,
        *,
        confirmed: bool = False,
    ) -> None:
        artifact = parse_artifact(json.loads(record.payload_json))
        if (
            artifact.apply.confirm_required
            or artifact.apply.dry_run
        ) and not confirmed:
            # Policy says "ask first": keep the artifact pending and write
            # nothing. The explicit confirm endpoint is the only way forward.
            record.status = (
                "awaiting_confirm"
                if artifact.apply.confirm_required
                else "awaiting_apply"
            )
            return
        if (
            artifact.base.editing_revision
            and artifact.base.editing_revision != context.editing_revision
        ):
            if artifact.apply.on_conflict == "ask" and not confirmed:
                record.status = "awaiting_confirm"
                return
            raise DirectorArtifactConflictError("时间线基线已变化，请重新生成修改")

        record.status = "applying"
        report = self.editing_agent.apply(
            artifact, editing_revision=context.editing_revision
        )
        record.status = report.status
        if (
            report.status == "conflict"
            and artifact.apply.on_conflict == "ask"
            and not confirmed
        ):
            # Ask the user instead of discarding the artifact; nothing was
            # written because conflicts are detected before the transaction.
            record.status = "awaiting_confirm"
        record.report_json = report.model_dump_json()
        if report.status == "applied":
            record.applied_at = datetime.now(timezone.utc)
            self._mark_applied(db, session, record)
        store = self.context_service.plan_store(session.project_id)
        store.write_report(record.id, report.model_dump(mode="json"))

    def _rebase_detail_record(self, record, context) -> None:
        """A detail artifact follows its framework artifact in the same turn.

        The framework apply changed ``meta.revision`` / ``sequence.revision``
        and, potentially, the shot map. The detail instruction was composed
        against the new plan, so rebase only its baseline; target resolution
        still happens against the freshly built context.
        """

        if record.kind != "detail_edit":
            return
        payload = _json_dict(record.payload_json)
        base = payload.get("base")
        if not isinstance(base, dict):
            base = {}
        base["editing_revision"] = context.editing_revision
        base["plan_revision"] = context.plan.plan_revision
        payload["base"] = base
        record.payload_json = json.dumps(payload, ensure_ascii=False)
        record.base_editing_revision = context.editing_revision

    def _mark_artifact_conflict(
        self,
        db: Session,
        session: DirectorSession,
        record: DirectorArtifactRecord,
        context,
        message: str,
    ) -> None:
        record.status = "conflict"
        report = ApplyReport(
            artifact_id=record.id,
            status="conflict",
            base_revision=context.editing_revision,
            new_revision=context.editing_revision,
            interpreted_as=message or "时间线基线已变化，请重新生成修改",
            conflicts=[message or "时间线基线已变化，请重新生成修改"],
            warnings=[message or "时间线基线已变化，请重新生成修改"],
        )
        record.report_json = report.model_dump_json()
        store = self.context_service.plan_store(session.project_id)
        store.write_report(record.id, report.model_dump(mode="json"))
        state = SessionState.from_json(session.session_state_json)
        state.pending_artifact_ids = [
            item for item in state.pending_artifact_ids if item != record.id
        ]
        session.session_state_json = state.to_json()

    def _fail_artifact_record(
        self,
        session: DirectorSession,
        record: DirectorArtifactRecord,
        message: str,
    ) -> None:
        record.status = "failed"
        report = ApplyReport(
            artifact_id=record.id,
            status="failed",
            base_revision=record.base_editing_revision,
            new_revision=record.base_editing_revision,
            interpreted_as=message,
            warnings=[message],
        )
        record.report_json = report.model_dump_json()
        store = self.context_service.plan_store(session.project_id)
        store.write_report(record.id, report.model_dump(mode="json"))
        state = SessionState.from_json(session.session_state_json)
        state.pending_artifact_ids = [
            item for item in state.pending_artifact_ids if item != record.id
        ]
        session.session_state_json = state.to_json()

    def _mark_applied(
        self,
        db: Session,
        session: DirectorSession,
        record: DirectorArtifactRecord,
    ) -> None:
        state = SessionState.from_json(session.session_state_json)
        state.mark_applied(record.id)
        session.session_state_json = state.to_json()

        artifact = parse_artifact(json.loads(record.payload_json))
        if artifact.kind != "storyboard_revision":
            return
        # The artifact records the exact plan revision it produced. Never
        # derive it from ``base_plan_revision + 1``: a cancelled or pending
        # sibling may already own that revision.
        if artifact.plan_revision is None:
            return
        store = self.context_service.plan_store(session.project_id)
        new_plan = store.read_plan_revision(
            session.plan_job_id, artifact.plan_revision
        )
        if new_plan is None:
            return
        job = db.get(DirectorJob, session.plan_job_id)
        if job is not None:
            job.plan_json = new_plan.model_dump_json()
            job.brief_json = new_plan.brief.model_dump_json()
        store.write_current_plan(new_plan)
        session.active_plan_revision = new_plan.plan_revision

    # -- persistence helpers --------------------------------------------

    def _resolve_job(
        self,
        db: Session,
        project_id: str,
        plan_job_id: str | None,
    ) -> DirectorJob:
        if plan_job_id:
            job = db.get(DirectorJob, plan_job_id)
            if (
                job is None
                or job.project_id != project_id
                or not job.plan_json
            ):
                raise DirectorJobConflictError("指定的导演方案不存在或不可用")
            return job

        document = self.editing_service.read_document_for_view(project_id)
        binding = (
            document.extensions.get("director")
            if document is not None and document.extensions
            else None
        )
        binding_job_id = (
            binding.get("plan_job_id")
            if isinstance(binding, dict)
            else None
        )
        if binding_job_id:
            job = db.get(DirectorJob, str(binding_job_id))
            if job is not None and job.project_id == project_id and job.plan_json:
                return job

        job = db.scalar(
            select(DirectorJob)
            .where(
                DirectorJob.project_id == project_id,
                DirectorJob.status == "completed",
                DirectorJob.plan_json.isnot(None),
            )
            .order_by(
                DirectorJob.finished_at.desc(), DirectorJob.started_at.desc()
            )
            .limit(1)
        )
        if job is None:
            raise DirectorJobConflictError("这个项目还没有可对话的导演方案")
        return job

    def _ensure_plan_file(
        self,
        db: Session,
        session: DirectorSession,
        job: DirectorJob,
    ) -> None:
        plan = DirectorPlan.model_validate_json(job.plan_json or "{}")
        plan = plan.model_copy(update={"session_id": session.id})
        store = self.context_service.plan_store(session.project_id)
        existing = store.read_plan_revision(job.id, plan.plan_revision)
        if existing is None:
            store.write_plan_revision(plan)
        session.active_plan_revision = plan.plan_revision
        # Old plans without shot_key are normalised lazily on first use.
        job.plan_json = plan.model_dump_json()
        db.flush()

    def _ensure_initial_first_cut(
        self,
        db: Session,
        session: DirectorSession,
        job: DirectorJob,
    ) -> DirectorArtifactRecord | None:
        """Offer the initial plan as a confirmable first-cut card.

        The editor's plan panel is read-only, and the initial plan is not a
        StoryboardRevision. Without this card a new project has no way to turn
        an approved storyline into a timeline. Only offered when the timeline
        is still empty and no storyboard artifact exists for the session.
        """

        document = self.editing_service.read_document_for_view(session.project_id)
        binding = (
            document.extensions.get("director")
            if document is not None and document.extensions
            else None
        )
        shot_map = (
            binding.get("shot_map")
            if isinstance(binding, dict)
            and isinstance(binding.get("shot_map"), dict)
            else {}
        )
        item_count = sum(
            len(track.items)
            for sequence in (document.sequences if document is not None else [])
            for track in sequence.tracks
        )
        if shot_map or item_count:
            return None

        existing = db.scalar(
            select(DirectorArtifactRecord.id)
            .where(
                DirectorArtifactRecord.session_id == session.id,
                DirectorArtifactRecord.kind == "storyboard_revision",
            )
            .limit(1)
        )
        if existing is not None:
            return None

        store = self.context_service.plan_store(session.project_id)
        plan = store.read_plan_revision(
            session.plan_job_id, session.active_plan_revision
        )
        if plan is None and job.plan_json:
            plan = DirectorPlan.model_validate_json(job.plan_json)
        if plan is None:
            return None
        if store.read_plan_revision(session.plan_job_id, plan.plan_revision) is None:
            store.write_plan_revision(
                plan.model_copy(update={"session_id": session.id})
            )

        revision_id = f"rev_init{uuid.uuid4().hex[:8]}"
        artifact = StoryboardRevision(
            revision_id=revision_id,
            session_id=session.id,
            project_id=session.project_id,
            base=PlanBase(
                plan_job_id=session.plan_job_id,
                plan_revision=plan.plan_revision,
                editing_revision=(
                    document.meta.revision if document is not None else 0
                ),
            ),
            plan_revision=plan.plan_revision,
            intent=RevisionIntent(
                raw_text="初始导演方案",
                summary="把导演方案铺成首剪",
                category="structure",
                scope="framework",
            ),
            story=plan.story,
            shots=plan.shots,
            affected_shot_keys=[shot.shot_key for shot in plan.shots],
            preserve=RevisionPreserve(
                user_edits=True,
                unaffected_shots=True,
                total_duration_ms=plan.render_spec.total_duration_ms,
            ),
            apply=ApplyPolicy(
                mode="atomic",
                on_conflict="abort_and_report",
                dry_run=False,
                confirm_required=True,
            ),
            human_summary=f"把导演方案铺成首剪（{len(plan.shots)} 个镜头）",
        )
        record = DirectorArtifactRecord(
            id=revision_id,
            session_id=session.id,
            project_id=session.project_id,
            kind="storyboard_revision",
            status="awaiting_confirm",
            base_plan_revision=plan.plan_revision,
            base_editing_revision=artifact.base.editing_revision,
            payload_json=artifact.model_dump_json(),
            human_summary=artifact.human_summary,
        )
        db.add(record)
        db.flush()

        state = SessionState.from_json(session.session_state_json)
        state.mark_pending(record.id)
        state.initial_first_cut_artifact_id = record.id
        session.session_state_json = state.to_json()
        self._add_message(
            db,
            session,
            role="director",
            text="导演方案已生成。确认后可以把这份方案铺成首剪。",
            artifact_ids=[record.id],
            structured={
                "status": "awaiting_confirm",
                "initial_first_cut": True,
                "warnings": [],
            },
        )
        return record

    def _persist_artifact(
        self,
        db: Session,
        session: DirectorSession,
        artifact: DirectorArtifactPayload,
        status: str,
        store,
        new_plan: DirectorPlan | None,
    ) -> DirectorArtifactRecord:
        aid = artifact_id(artifact)
        if db.get(DirectorArtifactRecord, aid) is not None:
            # Artifact ids are global primary keys. A model-supplied
            # placeholder (or a reused id) must never break the insert.
            if artifact.kind == "storyboard_revision":
                aid = f"rev_{uuid.uuid4().hex[:12]}"
                artifact = artifact.model_copy(update={"revision_id": aid})
            else:
                aid = f"ins_{uuid.uuid4().hex[:12]}"
                artifact = artifact.model_copy(update={"instruction_id": aid})
        if artifact.kind == "storyboard_revision" and new_plan is not None:
            # Allocate a unique immutable plan revision before persisting the
            # artifact, then record that exact revision on the artifact. Two
            # previews generated before either is applied must not overwrite
            # each other's plan.v{N}.json.
            plan_revision = store.next_plan_revision(session.plan_job_id)
            new_plan = new_plan.model_copy(
                update={
                    "session_id": session.id,
                    "plan_revision": plan_revision,
                    "parent_plan_revision": artifact.base.plan_revision,
                }
            )
            artifact = artifact.model_copy(
                update={"plan_revision": plan_revision}
            )
            store.write_plan_revision(new_plan)
        record = DirectorArtifactRecord(
            id=aid or generate_artifact_id(),
            session_id=session.id,
            project_id=session.project_id,
            kind=artifact.kind,
            status=status,
            base_plan_revision=artifact.base.plan_revision,
            base_editing_revision=artifact.base.editing_revision,
            payload_json=artifact.model_dump_json(),
            human_summary=artifact.human_summary,
        )
        db.add(record)
        db.flush()
        if artifact.kind != "storyboard_revision":
            store.write_instruction(aid, artifact.model_dump(mode="json"))
        return record

    def _add_message(
        self,
        db: Session,
        session: DirectorSession,
        *,
        role: str,
        text: str,
        artifact_ids: list[str],
        structured: dict[str, Any],
        client_message_id: str | None = None,
    ) -> DirectorMessage:
        message = DirectorMessage(
            id=generate_message_id(),
            session_id=session.id,
            role=role,
            text=text,
            structured_json=json.dumps(structured, ensure_ascii=False),
            artifact_ids_json=json.dumps(artifact_ids, ensure_ascii=False),
            client_message_id=client_message_id,
        )
        db.add(message)
        db.flush()
        return message

    # -- lookups / DTOs --------------------------------------------------

    def _get_session(
        self, db: Session, project_id: str, session_id: str
    ) -> DirectorSession:
        session = db.get(DirectorSession, session_id)
        if session is None or session.project_id != project_id:
            raise DirectorSessionNotFoundError(session_id)
        return session

    def _get_artifact(
        self, db: Session, project_id: str, artifact_id_value: str
    ) -> DirectorArtifactRecord:
        record = db.get(DirectorArtifactRecord, artifact_id_value)
        if record is None or record.project_id != project_id:
            raise DirectorArtifactNotFoundError(artifact_id_value)
        return record

    def _session_read(
        self, db: Session, session: DirectorSession
    ) -> DirectorSessionRead:
        document = self.editing_service.read_document_for_view(session.project_id)
        binding_ready, first_cut_ready = self.context_service.binding_status(
            document
        )
        return DirectorSessionRead(
            id=session.id,
            project_id=session.project_id,
            plan_job_id=session.plan_job_id,
            status=session.status,
            active_plan_revision=session.active_plan_revision,
            binding_ready=binding_ready,
            first_cut_ready=first_cut_ready,
            created_at=session.created_at,
            updated_at=session.updated_at,
        )

    def _message_read(self, message: DirectorMessage) -> DirectorMessageRead:
        return DirectorMessageRead(
            id=message.id,
            session_id=message.session_id,
            role=message.role,
            text=message.text,
            artifact_ids=_json_list(message.artifact_ids_json),
            created_at=message.created_at,
        )

    def _artifact_read(
        self, record: DirectorArtifactRecord
    ) -> DirectorArtifactRead:
        payload = _json_dict(record.payload_json)
        plan_revision = payload.get("plan_revision")
        return DirectorArtifactRead(
            id=record.id,
            session_id=record.session_id,
            kind=record.kind,
            status=record.status,
            base_plan_revision=record.base_plan_revision,
            base_editing_revision=record.base_editing_revision,
            plan_revision=(
                plan_revision if isinstance(plan_revision, int) else None
            ),
            human_summary=record.human_summary,
            payload=payload,
            report=_json_dict(record.report_json) if record.report_json else None,
            created_at=record.created_at,
            updated_at=record.updated_at,
            applied_at=record.applied_at,
        )

    def _turn_from_message(
        self, db: Session, message: DirectorMessage
    ) -> DirectorTurnRead:
        structured = _json_dict(message.structured_json)
        artifact_ids = _json_list(message.artifact_ids_json)
        artifacts = [
            self._artifact_read(record)
            for artifact_id_value in artifact_ids
            if (record := db.get(DirectorArtifactRecord, artifact_id_value))
            is not None
        ]
        status = str(structured.get("status") or "draft")
        if artifacts:
            status = artifacts[0].status
        return DirectorTurnRead(
            message=self._message_read(message),
            artifacts=artifacts,
            needs_clarification=bool(structured.get("needs_clarification")),
            clarification_question=structured.get("clarification_question"),
            status=status,
        )


def _policy_blocks_auto_apply(record: DirectorArtifactRecord) -> bool:
    payload = _json_dict(record.payload_json)
    policy = payload.get("apply")
    if not isinstance(policy, dict):
        return False
    return bool(policy.get("confirm_required") or policy.get("dry_run"))


def _json_dict(value: str | None) -> dict[str, Any]:
    if not value:
        return {}
    try:
        payload = json.loads(value)
    except (TypeError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _json_list(value: str | None) -> list[str]:
    if not value:
        return []
    try:
        payload = json.loads(value)
    except (TypeError, ValueError):
        return []
    return [str(item) for item in payload] if isinstance(payload, list) else []