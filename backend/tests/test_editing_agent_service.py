from __future__ import annotations

from app.agents.director.revision_contracts import (
    ApplyPolicy,
    DesiredOutcome,
    DetailEditInstruction,
    EditTarget,
    PlanBase,
    RevisionIntent,
)
from app.agents.editor.service import EditingAgentService
from app.agents.editor.tools.executor import ToolExecutor
from app.models.project import Project
from editing_agent_helpers import make_director_plan


def _instruction(
    project_id: str,
    editing_revision: int,
    *,
    instruction_id: str = "ins_service",
) -> DetailEditInstruction:
    return DetailEditInstruction(
        instruction_id=instruction_id,
        session_id="dsn_service",
        project_id=project_id,
        base=PlanBase(
            plan_job_id="job_test",
            plan_revision=1,
            editing_revision=editing_revision,
        ),
        intent=RevisionIntent(
            raw_text="改字幕",
            summary="改字幕",
            category="subtitle",
            scope="detail",
            requested_operations=["update_subtitle"],
        ),
        targets=[EditTarget(type="shot", shot_key="shk_a1")],
        desired_outcome=DesiredOutcome(
            description="改字幕", content="服务层新字幕"
        ),
        apply=ApplyPolicy(),
        human_summary="改字幕",
    )


def test_editing_agent_service_applies_detail_instruction(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, media_id = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = ToolExecutor(
            db=db,
            project=project,
            editing_service=editing_service,
            session_id="dsn_service",
        )
        plan = make_director_plan(project_id, media_id)
        brief = executor.execute("get_project_brief", {})["result"]
        first = executor.execute(
            "assemble_first_cut",
            {
                "plan": plan.model_dump(mode="json"),
                "expected_revision": brief["sequence"]["revision"],
                "idempotency_key": "service-first-cut",
            },
        )
        assert first["ok"] is True, first
        meta_revision = first["result"]["revision"]

    service = EditingAgentService(
        editing_service=editing_service,
        session_factory=sqlite_factory,
    )

    dry = service.dry_run(
        _instruction(project_id, meta_revision),
        editing_revision=meta_revision,
    )
    assert dry.artifact_id == "ins_service"
    assert dry.shot_list_changed is False
    assert dry.conflicts == []

    report = service.apply(
        _instruction(project_id, meta_revision),
        editing_revision=meta_revision,
    )
    assert report.status == "applied"
    assert report.new_revision > meta_revision
    assert report.applied_operations

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document = editing_service.ensure_document(db, project).document
    text = next(
        item
        for track in document.sequences[0].tracks
        if track.type == "subtitle"
        for item in track.items
        if item.kind == "text"
    )
    assert text.text.content == "服务层新字幕"

    # Retrying the same artifact replays instead of writing again: the
    # idempotency key does not contain the sequence revision.
    replay = service.apply(
        _instruction(project_id, meta_revision),
        editing_revision=meta_revision,
    )
    assert replay.status == "applied"
    assert replay.new_revision == report.new_revision
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        after_replay = editing_service.ensure_document(db, project).document
    assert after_replay.meta.revision == report.new_revision

    # A different artifact with a stale baseline is a real conflict.
    conflict = service.apply(
        _instruction(
            project_id, meta_revision - 1, instruction_id="ins_other"
        ),
        editing_revision=meta_revision - 1,
    )
    assert conflict.status == "conflict"