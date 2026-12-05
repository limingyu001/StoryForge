"""Assemble the context for one director conversation turn."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.director.artifact_store import DirectorArtifactStore
from app.agents.director.checkpoints import editing_root
from app.agents.director.contracts import DirectorInput, DirectorPlan
from app.agents.director.editing_view import EditingView
from app.agents.director.index_view import IndexView
from app.agents.director.revision_context import RevisionContext
from app.agents.director.revision_contracts import SelectionContext
from app.agents.director.session_state import SessionState
from app.agents.editor.port import EditingAgentPort
from app.core.exceptions import DirectorJobConflictError
from app.editing.service import EditingService
from app.models.director_job import DirectorJob
from app.models.director_session import DirectorMessage, DirectorSession
from app.storage.local import LocalStorageService


class DirectorContextService:
    def __init__(
        self,
        *,
        storage: LocalStorageService,
        editing_service: EditingService,
        editing_agent: EditingAgentPort,
        context_messages: int = 12,
    ) -> None:
        self.storage = storage
        self.editing_service = editing_service
        self.editing_agent = editing_agent
        self.context_messages = context_messages

    def plan_store(self, project_id: str) -> DirectorArtifactStore:
        return DirectorArtifactStore(
            editing_root(self.storage.root, project_id)
        )

    def build_context(
        self,
        db: Session,
        session: DirectorSession,
        selection: SelectionContext | None,
    ) -> RevisionContext:
        job = db.get(DirectorJob, session.plan_job_id)
        if job is None:
            raise DirectorJobConflictError("会话关联的导演作业不存在")
        try:
            inp = DirectorInput.model_validate_json(job.input_json)
        except ValueError as exc:
            raise DirectorJobConflictError("导演作业输入已损坏") from exc
        view = IndexView.from_dict(inp.index)

        store = self.plan_store(session.project_id)
        plan = store.read_plan_revision(
            session.plan_job_id, session.active_plan_revision
        )
        if plan is None and job.plan_json:
            plan = DirectorPlan.model_validate_json(job.plan_json)
        if plan is None:
            raise DirectorJobConflictError("会话没有可用的导演方案")

        document = self.editing_service.read_document_for_view(session.project_id)
        editing_revision = document.meta.revision if document is not None else 0
        editing_payload = (
            document.model_dump(mode="json") if document is not None else None
        )
        editing = EditingView.from_context(editing_payload, plan)

        messages = list(
            db.scalars(
                select(DirectorMessage)
                .where(DirectorMessage.session_id == session.id)
                .order_by(DirectorMessage.created_at.desc())
                .limit(self.context_messages)
            )
        )
        messages.reverse()

        return RevisionContext(
            project_id=session.project_id,
            session_id=session.id,
            inp=inp,
            plan=plan,
            view=view,
            editing=editing,
            state=SessionState.from_json(session.session_state_json),
            editing_revision=editing_revision,
            selection=selection,
            recent_messages=[
                {"role": message.role, "text": message.text}
                for message in messages
            ],
            capabilities=self.editing_agent.capabilities(),
        )

    @staticmethod
    def binding_status(document) -> tuple[bool, bool]:
        if document is None:
            return False, False
        binding = (
            document.extensions.get("director") if document.extensions else None
        )
        if not isinstance(binding, dict):
            return False, False
        return bool(binding.get("shot_map")), bool(binding.get("first_cut_at"))