"""Phase B: bounded AgentContext built from the read tools."""

from __future__ import annotations

import pytest

from app.agents.director.revision_contracts import (
    DesiredOutcome,
    DetailEditInstruction,
    EditTarget,
    PlanBase,
    RevisionIntent,
)
from app.agents.editor.orchestration.context import (
    ContextBuildError,
    ContextLimits,
    build_agent_context,
)
from app.agents.editor.tools.executor import ToolExecutor
from app.models.project import Project
from editing_agent_helpers import make_director_plan


def _executor(db, project, service):
    return ToolExecutor(
        db=db,
        project=project,
        editing_service=service,
        session_id="dsn_context",
    )


def _brief(executor):
    result = executor.execute("get_project_brief", {})
    assert result["ok"] is True, result
    return result["result"]


def _first_cut(executor, editing_service, project_media):
    project_id, media_id = project_media
    revision = _brief(executor)["sequence"]["revision"]
    result = executor.execute(
        "assemble_first_cut",
        {
            "plan": make_director_plan(project_id, media_id).model_dump(
                mode="json"
            ),
            "expected_revision": revision,
            "idempotency_key": "context-first-cut",
        },
    )
    assert result["ok"] is True, result
    return result


def _instruction(project_id: str, targets: list[EditTarget]) -> DetailEditInstruction:
    return DetailEditInstruction(
        instruction_id="ins_context",
        session_id="dsn_context",
        project_id=project_id,
        base=PlanBase(plan_job_id="job_test", plan_revision=1, editing_revision=0),
        intent=RevisionIntent(
            raw_text="改字幕",
            summary="改字幕",
            category="subtitle",
            scope="detail",
            targets=targets,
        ),
        targets=targets,
        desired_outcome=DesiredOutcome(description="改字幕", content="新字幕"),
        human_summary="改字幕",
    )


def test_context_resolves_shot_targets_and_bounded_window(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        _first_cut(executor, editing_service, project_media)

        instruction = _instruction(
            project_id, [EditTarget(type="shot", shot_key="shk_b2")]
        )
        context = build_agent_context(executor, instruction)

        assert context.project.id == project_id
        assert context.project.revision >= 1
        assert context.sequence.revision >= 1
        assert context.sequence.duration_ms == 9000
        assert context.binding.ready is True
        assert context.binding.plan_revision == 1
        assert context.targets.shot_keys == ["shk_b2"]
        assert context.targets.item_ids
        assert context.targets.truncated is False
        assert all(
            item["shot_key"] == "shk_b2" for item in context.target_items
        )
        text_item = next(
            item for item in context.target_items if item["kind"] == "text"
        )
        assert text_item["text"]["content"] == "第二句字幕"
        # The window includes neighbouring shot items but never duplicates a
        # target item.
        assert context.timeline_window.items
        assert not (
            {item["id"] for item in context.timeline_window.items}
            & set(context.targets.item_ids)
        )
        assert context.capabilities["transitions"]
        assert context.text_styles
        assert context.locks.sequence_locked is False


def test_context_expands_act_and_time_range_targets(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        _first_cut(executor, editing_service, project_media)

        act = build_agent_context(
            executor,
            _instruction(project_id, [EditTarget(type="act", act_id="act_1")]),
        )
        assert set(act.targets.shot_keys) == {"shk_a1", "shk_b2", "shk_c3"}
        assert len(act.targets.item_ids) >= 3

        windowed = build_agent_context(
            executor,
            _instruction(
                project_id,
                [EditTarget(type="time_range", time_range_ms=[3000, 6000])],
            ),
        )
        assert windowed.targets.item_ids
        assert windowed.timeline_window.start_ms <= 3000 - 2000
        assert windowed.timeline_window.end_ms >= 6000 + 2000


def test_context_truncates_target_items_and_keeps_selectors(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        _first_cut(executor, editing_service, project_media)

        context = build_agent_context(
            executor,
            _instruction(
                project_id,
                [EditTarget(type="act", act_id="act_1", description="整幕")],
            ),
            limits=ContextLimits(max_target_items=1),
        )
        assert context.targets.truncated is True
        assert len(context.target_items) == 1
        assert context.targets.counts["item_ids"] > 1
        assert any("编译器会按选择器展开" in warning for warning in context.warnings)


def test_context_reports_user_edits_locks_and_unresolved_targets(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        _first_cut(executor, editing_service, project_media)

        document = editing_service.ensure_document(db, project).document
        sequence = document.sequences[0]
        text = next(
            item
            for track in sequence.tracks
            if track.type == "subtitle"
            for item in track.items
        )
        text.provenance.updated_by = "user"
        sequence.tracks[0].state.locked = True
        editing_service.store.write(document, backup_current=False)

        context = build_agent_context(
            executor,
            _instruction(
                project_id,
                [
                    EditTarget(type="shot", shot_key="shk_missing"),
                    EditTarget(type="item", item_id=text.id),
                ],
            ),
        )
        assert context.targets.unresolved == ["shk_missing"]
        assert any("shk_missing" in warning for warning in context.warnings)
        assert context.locks.locked_track_ids == [sequence.tracks[0].id]
        assert [entry["item_id"] for entry in context.user_edits] == [text.id]


def test_context_on_an_empty_timeline_is_safe(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        context = build_agent_context(
            executor,
            _instruction(
                project_id, [EditTarget(type="shot", shot_key="shk_a1")]
            ),
        )
        assert context.binding.ready is False
        assert context.targets.item_ids == []
        assert context.target_items == []
        assert context.targets.unresolved == ["shk_a1"]
        assert context.timeline_window.items == []
        assert any("shk_a1" in warning for warning in context.warnings)


def test_context_raises_on_a_failed_read_tool() -> None:
    class FailingExecutor:
        def execute(self, name, args=None):
            return {
                "ok": False,
                "tool": name,
                "error": {"code": "NOT_FOUND", "message": "工程不可读"},
            }

    with pytest.raises(ContextBuildError):
        build_agent_context(FailingExecutor(), _instruction("p", []))


def test_read_binding_is_exposed_to_the_agent(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, _ = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        _first_cut(executor, editing_service, project_media)

        response = executor.execute("read_binding", {})
        assert response["ok"] is True, response
        binding = response["result"]
        assert binding["ready"] is True
        assert binding["shot_count"] == 3
        assert binding["plan_revision"] == 1
        assert {shot["shot_key"] for shot in binding["shots"]} == {
            "shk_a1",
            "shk_b2",
            "shk_c3",
        }
        assert all(shot["act_id"] == "act_1" for shot in binding["shots"])
        assert binding["missing_item_ids"] == []