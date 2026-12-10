"""Persistence and orchestration for director conversations."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.director.brief_planner import (
    build_brief_from_plan,
    validate_brief,
)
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
from app.agents.editor.brief.contracts import EditProposal, StorylineBrief
from app.agents.editor.contracts import (
    AppliedOperation,
    ApplyReport,
    Deviation,
    EditingAgentCapabilities,
)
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
        editing_mode: str = "legacy_plan",
    ) -> None:
        self.storage = storage
        self.editing_service = editing_service
        self.llm = llm
        self.editing_agent = editing_agent
        self.editing_mode = (
            editing_mode if editing_mode in {"legacy_plan", "brief"} else "legacy_plan"
        )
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
            self._ensure_initial_artifact(db, existing, job)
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
        self._ensure_initial_artifact(db, session, job)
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

    # -- brief regeneration ----------------------------------------------

    def regenerate_brief(
        self,
        db: Session,
        project_id: str,
        session_id: str,
        *,
        notes: str = "",
        client_message_id: str | None = None,
    ) -> DirectorTurnRead:
        """Explicit brief regeneration that never goes through intent parsing."""

        session = self._get_session(db, project_id, session_id)
        if client_message_id:
            replay = db.scalar(
                select(DirectorMessage).where(
                    DirectorMessage.session_id == session.id,
                    DirectorMessage.client_message_id == client_message_id,
                )
            )
            if replay is not None:
                structured = _json_dict(replay.structured_json)
                director_message_id = structured.get("director_message_id")
                if director_message_id:
                    director_message = db.get(
                        DirectorMessage, str(director_message_id)
                    )
                    if director_message is not None:
                        return self._turn_from_message(db, director_message)
                return self._turn_from_message(db, replay)
        text = notes.strip() or "重新生成 brief"
        user_message = self._add_message(
            db,
            session,
            role="user",
            text=text,
            artifact_ids=[],
            structured={"mode": "regenerate_brief", "notes": notes},
            client_message_id=client_message_id,
        )
        return self._regenerate_brief_turn(
            db,
            session,
            project_id,
            user_message=user_message,
            notes=notes,
        )

    def _regenerate_brief_turn(
        self,
        db: Session,
        session: DirectorSession,
        project_id: str,
        *,
        user_message: DirectorMessage | None,
        notes: str = "",
    ) -> DirectorTurnRead:
        project = db.get(Project, project_id)
        if project is not None:
            self.editing_service.ensure_document(db, project)
        context = self.context_service.build_context(db, session, None)
        plan = context.plan
        if plan is None:
            raise DirectorJobConflictError("会话没有可用的导演方案")
        item_count = self._timeline_item_count(project_id)
        scope = "build" if item_count == 0 else "revise"
        brief = build_brief_from_plan(
            plan,
            session_id=session.id,
            project_id=project_id,
            base_editing_revision=context.editing_revision,
            scope=scope,
            notes=notes,
            include_duration=(scope == "build"),
        )
        brief = brief.model_copy(
            update={
                "human_summary": (
                    f"重新生成的故事线 brief：{len(brief.acts)} 幕 / "
                    f"{sum(len(act.beats) for act in brief.acts)} 个节拍"
                )
            }
        )
        issues = validate_brief(brief)
        if issues:
            message = "；".join(issues)
            director_message = self._add_message(
                db,
                session,
                role="director",
                text=f"无法重新生成 brief：{message}",
                artifact_ids=[],
                structured={
                    "status": "needs_clarification",
                    "needs_clarification": True,
                    "clarification_question": message,
                    "editing_mode": "brief",
                },
            )
            if user_message is not None:
                self._link_user_message(user_message, director_message, None)
            db.commit()
            db.refresh(director_message)
            return self._turn_from_message(db, director_message)

        store = self.context_service.plan_store(project_id)
        record = self._persist_artifact(
            db, session, brief, "awaiting_confirm", store, None
        )
        state = SessionState.from_json(session.session_state_json)
        cancelled = self._cancel_pending_artifacts(
            db, session, state, keep=record.id
        )
        state.mark_pending(record.id)
        state.initial_first_cut_artifact_id = record.id
        session.session_state_json = state.to_json()
        text = (
            "已按当前导演方案重新生成故事线 brief。"
            "确认后剪辑 Agent 会"
            + ("自行选材并给出剪辑提案。" if scope == "build" else "读取当前时间线并给出修改提案。")
        )
        if cancelled:
            text += f" 已取消 {cancelled} 条待处理卡片。"
        director_message = self._add_message(
            db,
            session,
            role="director",
            text=text,
            artifact_ids=[record.id],
            structured={
                "status": "awaiting_confirm",
                "brief_id": record.id,
                "editing_mode": "brief",
                "scope": brief.scope,
                "regenerated": True,
                "cancelled_artifact_count": cancelled,
            },
        )
        if user_message is not None:
            self._link_user_message(user_message, director_message, None)
        db.commit()
        db.refresh(director_message)
        db.refresh(record)
        return self._turn_from_message(db, director_message)

    def _is_brief_meta_request(
        self, db: Session, session: DirectorSession, text: str
    ) -> bool:
        normalized = "".join(text.lower().split())
        strong = ("重新生成", "重生成", "重新来", "再来一版", "刷新", "重做")
        weak = ("更新", "重写")
        whole = ("整个", "全片", "全部", "现有", "当前", "文本")
        if "brief" in normalized:
            if any(verb in normalized for verb in strong):
                return True
            if any(verb in normalized for verb in weak) and any(
                marker in normalized for marker in whole
            ):
                return True
            # "整个 brief" / "全片 brief" without an explicit verb.
            return "整个" in normalized or "全片" in normalized
        if "故事线" in normalized:
            if any(verb in normalized for verb in strong):
                return True
            if any(verb in normalized for verb in weak) and any(
                marker in normalized for marker in whole
            ):
                return True
        if normalized in {"整个", "全部", "全片", "整个项目", "整个片子", "全都"}:
            latest = db.scalar(
                select(DirectorMessage)
                .where(
                    DirectorMessage.session_id == session.id,
                    DirectorMessage.role == "director",
                )
                .order_by(DirectorMessage.created_at.desc())
                .limit(1)
            )
            return latest is not None and "brief" in (latest.text or "").lower()
        return False

    def _cancel_pending_artifacts(
        self,
        db: Session,
        session: DirectorSession,
        state: SessionState,
        *,
        keep: str | None = None,
    ) -> int:
        pending = list(
            db.scalars(
                select(DirectorArtifactRecord).where(
                    DirectorArtifactRecord.session_id == session.id,
                    DirectorArtifactRecord.status.in_(_PENDING_STATUSES),
                )
            )
        )
        cancelled = 0
        for record in pending:
            if record.id == keep:
                continue
            record.status = "cancelled"
            cancelled += 1
        state.pending_artifact_ids = []
        state.initial_first_cut_artifact_id = None
        return cancelled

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

        if self.editing_mode == "brief":
            return self._post_brief_message(
                db,
                project_id,
                session,
                payload,
                progress_key=progress_key,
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
        last_framework_record: DirectorArtifactRecord | None = None
        for artifact in turn.result.artifacts:
            record = self._persist_artifact(
                db,
                session,
                artifact,
                turn.result.status,
                store,
                turn.plan,
            )
            # A mixed turn produces framework then detail. Link the detail to
            # the exact stored framework record so a later manual confirm can
            # safely rebase it (artifact ids are allocated by the store).
            if record.kind == "storyboard_revision":
                last_framework_record = record
            elif record.kind == "detail_edit" and last_framework_record is not None:
                record_payload = _json_dict(record.payload_json)
                record_payload["follows_artifact_id"] = (
                    last_framework_record.id
                )
                record.payload_json = json.dumps(
                    record_payload, ensure_ascii=False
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
                    if not self._rebase_followup_detail(db, record, context):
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

    def _post_brief_message(
        self,
        db: Session,
        project_id: str,
        session: DirectorSession,
        payload: DirectorMessageCreate,
        *,
        progress_key: str | None = None,
    ) -> DirectorTurnRead:
        """Brief-mode turn: classify the request, then emit a StorylineBrief.

        We still reuse the director revision orchestrator to understand the
        request and, for framework changes, to produce a new narrative plan.
        Its shot-level artifacts are not persisted: only the derived brief is.
        Presentation-only requests (e.g. "remove chapter titles") keep the
        current plan and carry the raw request in ``brief.notes``; the editing
        agent then proposes the concrete timeline operations.
        """

        state = SessionState.from_json(session.session_state_json)
        selection = (
            SelectionContext(**payload.selection.model_dump())
            if payload.selection is not None
            else None
        )

        if self._is_brief_meta_request(db, session, payload.text):
            # Meta requests ("重新生成 brief", "整个", "重写 brief 文本")
            # must not enter the shot-level intent parser, which has no
            # concept of a StorylineBrief and would only ask clarifications.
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
                    "mode": "regenerate_brief",
                },
                client_message_id=payload.client_message_id,
            )
            return self._regenerate_brief_turn(
                db,
                session,
                project_id,
                user_message=user_message,
                notes="",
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
                progress_registry.update(session.id, progress_key, stage, message)

        report("context", "正在读取导演方案和时间线")
        project = db.get(Project, project_id)
        if project is not None:
            # Keep the brief baseline and the editing agent's first read on
            # the same revision (asset/analysis sync may bump it).
            self.editing_service.ensure_document(db, project)
        context = self.context_service.build_context(db, session, selection)
        turn = DirectorRevisionOrchestrator(self.llm).handle_message(
            payload.text, selection, context, progress=report
        )

        if turn.result.needs_clarification:
            director_message = self._add_message(
                db,
                session,
                role="director",
                text=turn.result.message,
                artifact_ids=[],
                structured={
                    "needs_clarification": True,
                    "clarification_question": turn.result.clarification_question,
                    "status": "needs_clarification",
                },
            )
            self._link_user_message(
                user_message, director_message, payload.client_message_id
            )
            db.commit()
            db.refresh(director_message)
            return self._turn_from_message(db, director_message)

        plan = turn.plan or context.plan
        item_count = self._timeline_item_count(project_id)
        scope = "build" if item_count == 0 else "revise"
        brief = build_brief_from_plan(
            plan,
            session_id=session.id,
            project_id=project_id,
            base_editing_revision=context.editing_revision,
            scope=scope,
            notes=payload.text,
            include_duration=(scope == "build"),
        )
        brief = brief.model_copy(
            update={
                "human_summary": (
                    f"{'故事线 brief' if scope == 'build' else '故事线修订 brief'}："
                    f"{len(brief.acts)} 幕 / "
                    f"{sum(len(act.beats) for act in brief.acts)} 个节拍"
                )
            }
        )
        issues = validate_brief(brief)
        if issues:
            message = "；".join(issues)
            director_message = self._add_message(
                db,
                session,
                role="director",
                text=f"故事线 brief 还不能生成：{message}",
                artifact_ids=[],
                structured={
                    "needs_clarification": True,
                    "clarification_question": message,
                    "status": "needs_clarification",
                },
            )
            self._link_user_message(
                user_message, director_message, payload.client_message_id
            )
            db.commit()
            db.refresh(director_message)
            return self._turn_from_message(db, director_message)

        store = self.context_service.plan_store(project_id)
        new_plan = turn.plan
        record = self._persist_artifact(
            db,
            session,
            brief,
            "awaiting_confirm",
            store,
            new_plan,
        )

        # A user revision supersedes the still-pending initial brief offer.
        initial_id = state.initial_first_cut_artifact_id
        if initial_id and initial_id != record.id:
            previous = db.get(DirectorArtifactRecord, initial_id)
            if previous is not None and previous.status in _PENDING_STATUSES:
                previous.status = "cancelled"
            state.pending_artifact_ids = [
                item
                for item in state.pending_artifact_ids
                if item != initial_id
            ]
            state.initial_first_cut_artifact_id = None
        state.mark_pending(record.id)
        session.session_state_json = state.to_json()

        warnings = list(turn.result.warnings)
        text = (
            "已把这条请求整理成故事线 brief（修订）。"
            "确认后剪辑 Agent 会读取当前时间线并给出具体修改提案。"
            if scope == "revise"
            else "故事线 brief 已生成。确认后剪辑 Agent 会自行选材并给出剪辑提案。"
        )
        if warnings:
            text += " 注意：" + "；".join(warnings)
        director_message = self._add_message(
            db,
            session,
            role="director",
            text=text,
            artifact_ids=[record.id],
            structured={
                "status": "awaiting_confirm",
                "brief_id": record.id,
                "editing_mode": "brief",
                "scope": brief.scope,
                "warnings": warnings,
            },
        )
        self._link_user_message(
            user_message, director_message, payload.client_message_id
        )
        db.commit()
        db.refresh(director_message)
        for artifact_record in (record,):
            db.refresh(artifact_record)
        return self._turn_from_message(db, director_message)

    def _link_user_message(
        self,
        user_message: DirectorMessage,
        director_message: DirectorMessage,
        client_message_id: str | None,
    ) -> None:
        user_structured = _json_dict(user_message.structured_json)
        user_structured["director_message_id"] = director_message.id
        user_message.structured_json = json.dumps(
            user_structured, ensure_ascii=False
        )

    def _timeline_item_count(self, project_id: str) -> int:
        document = self.editing_service.read_document_for_view(project_id)
        return sum(
            len(track.items)
            for sequence in (document.sequences if document is not None else [])
            for track in sequence.tracks
        )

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
        parent = self._followup_parent(db, record)
        if parent is not None and parent.status != "applied":
            # Mixed turn: the detail half targets the framework's new shot
            # list. Confirming it first would apply it to the old timeline.
            # Leave it pending; the user must apply/cancel the framework card.
            return self._artifact_read(record)
        try:
            # A mixed turn's detail card may be confirmed after its framework
            # card. Rebase it onto the framework's resulting revision, but
            # only when the parent is applied and nothing else has changed.
            self._rebase_followup_detail(db, record, context)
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
        if artifact.kind == "storyline_brief":
            self._apply_brief_artifact(
                db, session, record, artifact, context, confirmed=confirmed
            )
            return
        if artifact.kind == "edit_proposal":
            self._apply_proposal_artifact(
                db, session, record, artifact, context, confirmed=confirmed
            )
            return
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

    def _apply_brief_artifact(
        self,
        db: Session,
        session: DirectorSession,
        record: DirectorArtifactRecord,
        artifact: StorylineBrief,
        context,
        *,
        confirmed: bool,
    ) -> None:
        """Run the agentic editor and turn the brief into an EditProposal."""

        if artifact.apply.confirm_required and not confirmed:
            record.status = "awaiting_confirm"
            return
        # Briefs are always composed against an explicit baseline, including the
# empty timeline (revision 0). Compare unconditionally.
        if artifact.base_editing_revision != context.editing_revision:
            raise DirectorArtifactConflictError("时间线基线已变化，请重新生成 brief")

        propose = getattr(self.editing_agent, "propose_brief", None)
        if propose is None:
            self._finish_brief_without_proposal(
                db,
                session,
                record,
                "unsupported",
                "当前剪辑 Agent 不支持 brief 模式",
                {},
            )
            return

        record.status = "applying"
        progress_key = f"brief:{record.id}"
        progress_registry.start(session.id, progress_key)
        try:
            response = propose(
                artifact,
                progress=lambda stage, message: progress_registry.update(
                    session.id, progress_key, stage, message
                ),
            )
        except Exception as exc:  # noqa: BLE001 - agent boundary
            progress_registry.finish(
                session.id, progress_key, error=str(exc)
            )
            self._finish_brief_without_proposal(
                db, session, record, "failed", f"剪辑 Agent 执行失败：{exc}", {}
            )
            return
        progress_registry.finish(session.id, progress_key)

        payload = (response or {}).get("result") or {}
        outcome = str(
            payload.get("outcome") or payload.get("status") or "failed"
        )
        proposal_payload = payload.get("proposal")
        if (
            not (response or {}).get("ok")
            or outcome != "proposal"
            or not isinstance(proposal_payload, dict)
        ):
            message = (
                ((response or {}).get("error") or {}).get("message")
                or payload.get("clarification_question")
                or payload.get("message")
                or "剪辑 Agent 没有产出提案"
            )
            self._finish_brief_without_proposal(
                db,
                session,
                record,
                _brief_failure_status(outcome),
                message,
                payload,
            )
            return

        try:
            proposal = EditProposal.model_validate(proposal_payload)
        except Exception as exc:  # noqa: BLE001 - agent boundary
            self._finish_brief_without_proposal(
                db,
                session,
                record,
                "failed",
                f"剪辑提案格式非法：{exc}",
                payload,
            )
            return

        # ``propose_brief`` may bootstrap the editing document (new project),
# which moves meta.revision. The proposal must target the revision that
# exists *after* the agent ran, not the context snapshot taken before.
        current_revision = self._editing_revision(session.project_id)
        proposal = proposal.model_copy(
            update={
                "brief_snapshot": artifact,
                "brief_id": record.id,
                "base_editing_revision": current_revision,
                "base_sequence_revision": self._sequence_revision(
                    session.project_id
                ),
            }
        )
        store = self.context_service.plan_store(session.project_id)
        proposal_record = self._persist_artifact(
            db, session, proposal, "awaiting_confirm", store, None
        )
        state = SessionState.from_json(session.session_state_json)
        state.mark_pending(proposal_record.id)
        session.session_state_json = state.to_json()

        self._activate_brief_plan(db, session, artifact)
        record.status = "applied"
        record.applied_at = datetime.now(timezone.utc)
        self._mark_applied(db, session, record)
        check = payload.get("proposal_check") or {}
        report_payload = {
            "artifact_id": record.id,
            "status": "applied",
            "base_revision": current_revision,
            "new_revision": current_revision,
            "interpreted_as": "已生成剪辑提案",
            "proposal_artifact_id": proposal_record.id,
            "candidate_id": check.get("candidate_id"),
            "shot_list_changed": False,
            "conflicts": [],
            "warnings": list(payload.get("warnings") or []),
            "issues": list(payload.get("issues") or []),
            "stages": list(payload.get("stages") or []),
            "budget": dict(payload.get("budget") or {}),
        }
        record.report_json = json.dumps(report_payload, ensure_ascii=False)
        store.write_report(record.id, report_payload)

        self._add_message(
            db,
            session,
            role="director",
            text=(
                "剪辑 Agent 已根据 brief 生成剪辑提案。"
                "确认后会把这次修改作为一条原子事务写入时间线。"
            ),
            artifact_ids=[proposal_record.id],
            structured={
                "status": "awaiting_confirm",
                "brief_id": record.id,
                "proposal_id": proposal_record.id,
                "editing_mode": "brief",
            },
        )

    def _apply_proposal_artifact(
        self,
        db: Session,
        session: DirectorSession,
        record: DirectorArtifactRecord,
        artifact: EditProposal,
        context,
        *,
        confirmed: bool,
    ) -> None:
        if artifact.needs_confirmation and not confirmed:
            record.status = "awaiting_confirm"
            return
        if artifact.base_editing_revision != context.editing_revision:
            raise DirectorArtifactConflictError("时间线基线已变化，请重新生成提案")

        brief = artifact.brief_snapshot
        if brief is None:
            brief_record = db.get(DirectorArtifactRecord, artifact.brief_id)
            if brief_record is not None:
                try:
                    parsed = parse_artifact(
                        json.loads(brief_record.payload_json)
                    )
                except Exception:  # noqa: BLE001 - defensive
                    parsed = None
                if isinstance(parsed, StorylineBrief):
                    brief = parsed

        apply_brief = getattr(self.editing_agent, "apply_brief", None)
        if apply_brief is None:
            self._finish_proposal(
                db,
                session,
                record,
                status="unsupported",
                message="当前剪辑 Agent 不支持应用 brief 提案",
                context=context,
            )
            return
        if brief is None:
            self._finish_proposal(
                db,
                session,
                record,
                status="needs_clarification",
                message="找不到提案对应的故事线 brief，请重新生成",
                context=context,
            )
            return

        record.status = "applying"
        try:
            response = apply_brief(artifact, brief=brief)
        except Exception as exc:  # noqa: BLE001 - agent boundary
            self._finish_proposal(
                db,
                session,
                record,
                status="failed",
                message=f"应用剪辑提案失败：{exc}",
                context=context,
            )
            return

        payload = (response or {}).get("result") or {}
        error = (response or {}).get("error") or {}
        if (response or {}).get("ok"):
            status = str(payload.get("status") or "applied")
        else:
            status = _status_from_error_code(str(error.get("code") or ""))
        if status not in {
            "applied",
            "partial",
            "rejected",
            "unsupported",
            "needs_clarification",
            "conflict",
            "failed",
        }:
            status = "failed"
        message = (
            payload.get("message")
            or error.get("message")
            or ("剪辑提案已应用" if status == "applied" else "剪辑提案未应用")
        )
        acceptance = dict(payload.get("acceptance") or {})
        operations = [
            AppliedOperation(
                type=str(entry.get("type") or ""),
                target_item_ids=list(entry.get("target_item_ids") or []),
                target_shot_keys=list(entry.get("target_shot_keys") or []),
                summary=str(entry.get("summary") or ""),
            )
            for entry in (payload.get("applied_operations") or [])
            if isinstance(entry, dict)
        ]
        warnings = list(payload.get("warnings") or [])
        for issue in error.get("issues") or []:
            if issue not in warnings:
                warnings.append(str(issue))
        conflicts = list(payload.get("conflicts") or [])
        if status == "conflict" and message and message not in conflicts:
            conflicts.append(message)
        report = ApplyReport(
            artifact_id=record.id,
            status=status,
            base_revision=context.editing_revision,
            new_revision=int(
                payload.get("revision") or context.editing_revision
            ),
            interpreted_as=message,
            applied_operations=operations,
            shot_list_changed=False,
            deviations=[],
            conflicts=conflicts,
            warnings=warnings,
            total_duration_ms=int(payload.get("total_duration_ms") or 0),
            candidate_id=payload.get("candidate_id"),
            proposal_id=artifact.proposal_id,
            acceptance=acceptance,
            beat_coverage=dict(acceptance.get("beat_coverage") or {}),
            duration_delta_ms=acceptance.get("duration_delta_ms"),
            duplicate_segments=list(
                acceptance.get("duplicate_segments") or []
            ),
        )
        record.status = report.status
        record.report_json = report.model_dump_json()
        if report.status == "applied":
            record.applied_at = datetime.now(timezone.utc)
            self._mark_applied(db, session, record)
        else:
            self._remove_pending(session, record.id)
        store = self.context_service.plan_store(session.project_id)
        store.write_report(record.id, report.model_dump(mode="json"))

    def _finish_proposal(
        self,
        db: Session,
        session: DirectorSession,
        record: DirectorArtifactRecord,
        *,
        status: str,
        message: str,
        context,
    ) -> None:
        report = ApplyReport(
            artifact_id=record.id,
            status=status,
            base_revision=context.editing_revision,
            new_revision=context.editing_revision,
            interpreted_as=message,
            warnings=[message],
            conflicts=[message] if status == "conflict" else [],
        )
        record.status = report.status
        record.report_json = report.model_dump_json()
        self._remove_pending(session, record.id)
        store = self.context_service.plan_store(session.project_id)
        store.write_report(record.id, report.model_dump(mode="json"))

    def _finish_brief_without_proposal(
        self,
        db: Session,
        session: DirectorSession,
        record: DirectorArtifactRecord,
        status: str,
        message: str,
        payload: dict[str, Any],
    ) -> None:
        record.status = status
        self._remove_pending(session, record.id)
        report_payload = {
            "artifact_id": record.id,
            "status": status,
            "base_revision": record.base_editing_revision,
            "new_revision": record.base_editing_revision,
            "interpreted_as": message,
            "conflicts": [message] if status == "conflict" else [],
            "warnings": [message],
            "issues": list(payload.get("errors") or []),
            "stages": list(payload.get("stages") or []),
            "budget": dict(payload.get("budget") or {}),
            "proposal_check": payload.get("proposal_check") or {},
        }
        record.report_json = json.dumps(report_payload, ensure_ascii=False)
        store = self.context_service.plan_store(session.project_id)
        store.write_report(record.id, report_payload)
        self._add_message(
            db,
            session,
            role="director",
            text=message,
            artifact_ids=[],
            structured={
                "status": status,
                "needs_clarification": status == "needs_clarification",
                "clarification_question": (
                    message if status == "needs_clarification" else None
                ),
                "editing_mode": "brief",
            },
        )

    def _remove_pending(
        self, session: DirectorSession, artifact_id: str
    ) -> None:
        state = SessionState.from_json(session.session_state_json)
        state.pending_artifact_ids = [
            item for item in state.pending_artifact_ids if item != artifact_id
        ]
        session.session_state_json = state.to_json()

    def _activate_brief_plan(
        self,
        db: Session,
        session: DirectorSession,
        artifact: StorylineBrief,
    ) -> None:
        """Make the session's plan match the confirmed brief revision."""

        plan_revision = artifact.plan_revision
        if not plan_revision or plan_revision == session.active_plan_revision:
            return
        store = self.context_service.plan_store(session.project_id)
        plan = store.read_plan_revision(session.plan_job_id, plan_revision)
        if plan is None:
            return
        job = db.get(DirectorJob, session.plan_job_id)
        if job is not None:
            job.plan_json = plan.model_dump_json()
            job.brief_json = plan.brief.model_dump_json()
        store.write_current_plan(plan)
        session.active_plan_revision = plan.plan_revision

    def _editing_revision(self, project_id: str) -> int:
        document = self.editing_service.read_document_for_view(project_id)
        return int(document.meta.revision) if document is not None else 0

    def _sequence_revision(self, project_id: str) -> int:
        document = self.editing_service.read_document_for_view(project_id)
        if document is None or not document.sequences:
            return 0
        return int(document.sequences[0].revision)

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

    def _followup_parent(
        self, db, record
    ) -> DirectorArtifactRecord | None:
        """The framework artifact a mixed-turn detail belongs to, if any."""

        if record.kind != "detail_edit":
            return None
        payload = _json_dict(record.payload_json)
        parent_id = payload.get("follows_artifact_id")
        if not parent_id:
            return None
        parent = db.get(DirectorArtifactRecord, str(parent_id))
        if parent is None or parent.session_id != record.session_id:
            return None
        return parent

    def _rebase_followup_detail(self, db, record, context) -> bool:
        """Rebase a mixed-turn detail card onto its applied framework card.

        Only safe when the parent framework artifact was actually applied to
        the revision that is still current; any unrelated write in between
        leaves the stale baseline in place so the normal conflict path fires.
        """

        parent = self._followup_parent(db, record)
        if parent is None or parent.status != "applied":
            return False
        report = _json_dict(parent.report_json)
        applied_revision = report.get("new_revision")
        try:
            applied_revision = int(applied_revision)
        except (TypeError, ValueError):
            return False
        if applied_revision != context.editing_revision:
            return False
        self._rebase_detail_record(record, context)
        return True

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

    def _ensure_initial_artifact(
        self,
        db: Session,
        session: DirectorSession,
        job: DirectorJob,
    ) -> DirectorArtifactRecord | None:
        if self.editing_mode == "brief":
            return self._ensure_initial_brief(db, session, job)
        return self._ensure_initial_first_cut(db, session, job)

    def _ensure_initial_brief(
        self,
        db: Session,
        session: DirectorSession,
        job: DirectorJob,
    ) -> DirectorArtifactRecord | None:
        """Offer the plan as a StorylineBrief instead of a precise first cut."""

        project = db.get(Project, session.project_id)
        if project is not None:
            # Sync assets/analysis before freezing the brief's baseline; a
            # later sync would otherwise move meta.revision under the brief.
            self.editing_service.ensure_document(db, project)
        document = self.editing_service.read_document_for_view(session.project_id)
        item_count = sum(
            len(track.items)
            for sequence in (document.sequences if document is not None else [])
            for track in sequence.tracks
        )
        if item_count:
            return None
        existing = db.scalar(
            select(DirectorArtifactRecord.id)
            .where(
                DirectorArtifactRecord.session_id == session.id,
                DirectorArtifactRecord.kind == "storyline_brief",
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

        brief = build_brief_from_plan(
            plan,
            session_id=session.id,
            project_id=session.project_id,
            base_editing_revision=(
                document.meta.revision if document is not None else 0
            ),
            scope="build",
            human_summary=(
                f"故事线 brief：{len(plan.story.acts)} 幕，"
                "确认后由剪辑 Agent 自行选材"
            ),
        )
        record = self._persist_artifact(
            db, session, brief, "awaiting_confirm", store, None
        )
        state = SessionState.from_json(session.session_state_json)
        # If this session was previously opened in legacy mode, its pending
        # first-cut card is now superseded by the brief.
        legacy = db.scalar(
            select(DirectorArtifactRecord).where(
                DirectorArtifactRecord.session_id == session.id,
                DirectorArtifactRecord.kind == "storyboard_revision",
                DirectorArtifactRecord.status.in_(_PENDING_STATUSES),
            )
        )
        if legacy is not None:
            legacy.status = "cancelled"
            state.pending_artifact_ids = [
                item
                for item in state.pending_artifact_ids
                if item != legacy.id
            ]
        state.mark_pending(record.id)
        state.initial_first_cut_artifact_id = record.id
        session.session_state_json = state.to_json()
        self._add_message(
            db,
            session,
            role="director",
            text=(
                "故事线 brief 已生成。确认后剪辑 Agent 会检索素材、"
                "自己决定选段和节奏，并给出一份剪辑提案。"
            ),
            artifact_ids=[record.id],
            structured={
                "status": "awaiting_confirm",
                "initial_brief": True,
                "editing_mode": "brief",
            },
        )
        return record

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
            elif artifact.kind == "storyline_brief":
                aid = f"brf_{uuid.uuid4().hex[:12]}"
                artifact = artifact.model_copy(update={"brief_id": aid})
            elif artifact.kind == "edit_proposal":
                aid = f"prp_{uuid.uuid4().hex[:12]}"
                artifact = artifact.model_copy(update={"proposal_id": aid})
            else:
                aid = f"ins_{uuid.uuid4().hex[:12]}"
                artifact = artifact.model_copy(update={"instruction_id": aid})

        if artifact.kind in {"storyboard_revision", "storyline_brief"} and new_plan is not None:
            # Allocate a unique immutable plan revision before persisting the
            # artifact, then record that exact revision on the artifact. Two
            # previews generated before either is applied must not overwrite
            # each other's plan.v{N}.json.
            parent_plan_revision = (
                artifact.base.plan_revision
                if artifact.kind == "storyboard_revision"
                else artifact.base_plan_revision
            )
            plan_revision = store.next_plan_revision(session.plan_job_id)
            new_plan = new_plan.model_copy(
                update={
                    "session_id": session.id,
                    "plan_revision": plan_revision,
                    "parent_plan_revision": parent_plan_revision,
                }
            )
            artifact = artifact.model_copy(
                update={"plan_revision": plan_revision}
            )
            store.write_plan_revision(new_plan)

        if artifact.kind == "storyline_brief":
            base_plan_revision = artifact.base_plan_revision
            base_editing_revision = artifact.base_editing_revision
            human_summary = artifact.human_summary
        elif artifact.kind == "edit_proposal":
            base_plan_revision = 0
            base_editing_revision = artifact.base_editing_revision
            human_summary = artifact.summary
        else:
            base_plan_revision = artifact.base.plan_revision
            base_editing_revision = artifact.base.editing_revision
            human_summary = artifact.human_summary

        record = DirectorArtifactRecord(
            id=aid or generate_artifact_id(),
            session_id=session.id,
            project_id=session.project_id,
            kind=artifact.kind,
            status=status,
            base_plan_revision=base_plan_revision,
            base_editing_revision=base_editing_revision,
            payload_json=artifact.model_dump_json(),
            human_summary=human_summary,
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


def _brief_failure_status(outcome: str) -> str:
    return {
        "clarification": "needs_clarification",
        "needs_clarification": "needs_clarification",
        "unsupported": "unsupported",
        "conflict": "conflict",
        "rejected": "rejected",
    }.get(outcome, "failed")


def _status_from_error_code(code: str) -> str:
    code = code.upper()
    if code in {
        "REVISION_CONFLICT",
        "PROJECT_BUSY",
        "LOCKED",
        "CONFLICT",
        "USER_EDIT_PROTECTED",
    }:
        return "conflict"
    if code in {"NOT_FOUND", "NEEDS_CLARIFICATION"}:
        return "needs_clarification"
    if code in {"UNSUPPORTED", "UNSUPPORTED_CAPABILITY", "TOOL_NOT_ALLOWED"}:
        return "unsupported"
    if code in {"REJECTED", "VALIDATION_FAILED", "INVALID_ARGUMENTS"}:
        return "rejected"
    return "failed"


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