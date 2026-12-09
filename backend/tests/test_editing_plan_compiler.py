"""Phase A: EditPlan schema, target resolution, compiler and acceptance diff."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.agents.editor.orchestration import (
    EditPlan,
    EditPlanCompileError,
    EditPlanOutcome,
    OrchestrationState,
    apply_status_for,
    artifact_status_for,
    compile_edit_plan,
    parse_edit_plan,
)
from app.agents.editor.orchestration.contracts import (
    AddTextOverlay,
    DuckMusic,
    RemoveTextItems,
    ReplaceTransition,
    SetAudioGain,
    SetColorGrade,
    SetSubtitleStyle,
    SetSubtitleText,
    TargetSelector,
)
from app.agents.editor.orchestration.validator import verify_compiled_apply
from app.agents.editor.snapshot import capture_snapshot
from app.agents.editor.tools.executor import ToolExecutor
from app.models.project import Project
from editing_agent_helpers import make_director_plan


def _executor(db, project, service):
    return ToolExecutor(
        db=db,
        project=project,
        editing_service=service,
        session_id="dsn_compiler",
    )


def _brief(executor):
    result = executor.execute("get_project_brief", {})
    assert result["ok"] is True, result
    return result["result"]


def _first_cut(sqlite_factory, editing_service, project_media):
    project_id, media_id = project_media
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        executor = _executor(db, project, editing_service)
        revision = _brief(executor)["sequence"]["revision"]
        result = executor.execute(
            "assemble_first_cut",
            {
                "plan": make_director_plan(project_id, media_id).model_dump(
                    mode="json"
                ),
                "expected_revision": revision,
                "idempotency_key": "compiler-first-cut",
            },
        )
        assert result["ok"] is True, result
        document = editing_service.ensure_document(db, project).document
        return project_id, executor, document


def _plan(*operations, outcome=EditPlanOutcome.INTERPRETED, **kwargs):
    return EditPlan(
        instruction_id="ins_compiler",
        outcome=outcome,
        operations=list(operations),
        **kwargs,
    )


def _apply_compiled(executor, editing_service, db, project, compiled):
    revision = _brief(executor)["sequence"]["revision"]
    result = executor.execute(
        "edit_items",
        {
            "operations": [
                operation.model_dump(mode="json")
                for operation in compiled.operations
            ],
            "expected_revision": revision,
        },
    )
    assert result["ok"] is True, result
    return result


# --- Schema ---------------------------------------------------------------


def test_edit_plan_schema_is_a_discriminated_union() -> None:
    plan = parse_edit_plan(
        {
            "instruction_id": "ins_x",
            "operations": [
                {
                    "op": "set_subtitle_text",
                    "target": {"type": "shot", "shot_key": "shk_a1"},
                    "content": "新字幕",
                    "reason": "更口语",
                },
                {
                    "op": "duck_music",
                    "target": {"type": "item", "item_id": "itm_x"},
                    "amount_db": -8,
                },
            ],
        }
    )
    assert isinstance(plan.operations[0], SetSubtitleText)
    assert isinstance(plan.operations[1], DuckMusic)


def test_edit_plan_rejects_unknown_ops_and_bad_outcomes() -> None:
    with pytest.raises(ValidationError):
        parse_edit_plan(
            {
                "instruction_id": "ins_x",
                "operations": [
                    {
                        "op": "add_pip",
                        "target": {"type": "shot", "shot_key": "shk_a1"},
                    }
                ],
            }
        )
    with pytest.raises(ValidationError):
        EditPlan(instruction_id="ins_x", operations=[])
    with pytest.raises(ValidationError):
        EditPlan(
            instruction_id="ins_x",
            outcome=EditPlanOutcome.NEEDS_CLARIFICATION,
            operations=[],
        )
    with pytest.raises(ValidationError):
        TargetSelector(type="shot")


# --- Compilation ----------------------------------------------------------


def test_compile_and_apply_subtitle_text(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, executor, document = _first_cut(
        sqlite_factory, editing_service, project_media
    )
    plan = _plan(
        SetSubtitleText(
            target=TargetSelector(type="shot", shot_key="shk_a1"),
            content="编译后的字幕",
            reason="更口语",
        )
    )
    compiled = compile_edit_plan(plan, document=document)
    assert len(compiled.operations) == 1
    assert compiled.operations[0].op == "update_item"
    assert compiled.affected_shot_keys == ["shk_a1"]
    assert compiled.unchanged_shot_keys == sorted(
        document.extensions["director"]["shot_map"]
    )

    before = capture_snapshot(document)
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        _apply_compiled(executor, editing_service, db, project, compiled)
        after_document = editing_service.ensure_document(db, project).document
    after = capture_snapshot(after_document)
    verification = verify_compiled_apply(before, after, compiled)
    assert verification.valid is True, verification.issues
    text = next(
        item
        for track in after_document.sequences[0].tracks
        if track.type == "subtitle"
        for item in track.items
    )
    assert text.text.content == "编译后的字幕"


def test_match_first_and_all_expand_deterministically(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    _, _, document = _first_cut(
        sqlite_factory, editing_service, project_media
    )
    first = _plan(
        SetSubtitleText(
            target=TargetSelector(type="act", act_id="act_1", match="first"),
            content="只改第一条",
        )
    )
    assert len(compile_edit_plan(first, document=document).operations) == 1

    every = _plan(
        SetSubtitleText(
            target=TargetSelector(type="act", act_id="act_1", match="all"),
            content="全部改",
        )
    )
    assert len(compile_edit_plan(every, document=document).operations) == 3


def test_compile_style_color_transition_and_audio(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, executor, document = _first_cut(
        sqlite_factory, editing_service, project_media
    )

    style_id = document.settings.default_text_style_id
    plans = [
        _plan(
            SetSubtitleStyle(
                target=TargetSelector(type="shot", shot_key="shk_a1"),
                style_id=style_id,
            )
        ),
        _plan(
            SetColorGrade(
                target=TargetSelector(type="shot", shot_key="shk_b2"),
                effect_type="warm_film",
                strength=0.6,
            )
        ),
        _plan(
            ReplaceTransition(
                target=TargetSelector(type="shot", shot_key="shk_b2"),
                transition_type="slide",
            )
        ),
        _plan(
            SetAudioGain(
                target=TargetSelector(type="shot", shot_key="shk_c3"),
                gain_db=-6,
            )
        ),
    ]

    before = capture_snapshot(document)
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        for plan in plans:
            compiled = compile_edit_plan(plan, document=document)
            _apply_compiled(executor, editing_service, db, project, compiled)
        after_document = editing_service.ensure_document(db, project).document

    after = capture_snapshot(after_document)
    for plan in plans:
        compiled = compile_edit_plan(plan, document=document)
        verification = verify_compiled_apply(before, after, compiled)
        assert verification.valid is True, (
            plan.operations[0].op,
            verification.issues,
        )

    audio_items = [
        item
        for track in after_document.sequences[0].tracks
        if track.type == "audio"
        for item in track.items
    ]
    assert any(
        effect.type == "audio_gain"
        for item in audio_items
        for effect in item.effects
    )
    video_items = [
        item
        for track in after_document.sequences[0].tracks
        if track.type == "video"
        for item in track.items
    ]
    assert not any(
        effect.type == "audio_gain"
        for item in video_items
        for effect in item.effects
    )


def test_compile_duck_music_builds_envelope(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, executor, document = _first_cut(
        sqlite_factory, editing_service, project_media
    )
    plan = _plan(
        DuckMusic(
            target=TargetSelector(type="shot", shot_key="shk_a1"),
            amount_db=-10,
        )
    )
    compiled = compile_edit_plan(plan, document=document)
    assert compiled.operations
    assert all(op.op == "update_item" for op in compiled.operations)
    assert all(op.payload["audio_envelope"] for op in compiled.operations)

    before = capture_snapshot(document)
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        _apply_compiled(executor, editing_service, db, project, compiled)
        after_document = editing_service.ensure_document(db, project).document
    verification = verify_compiled_apply(
        before, capture_snapshot(after_document), compiled
    )
    assert verification.valid is True, verification.issues


def test_add_text_overlay_is_positioned_inside_the_shot(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    _, _, document = _first_cut(
        sqlite_factory, editing_service, project_media
    )
    plan = _plan(
        AddTextOverlay(
            target=TargetSelector(type="shot", shot_key="shk_b2"),
            content="叠加文字",
            position="top",
            duration_ms=60_000,
        )
    )
    compiled = compile_edit_plan(plan, document=document)
    assert len(compiled.operations) == 1
    payload = compiled.operations[0].payload
    assert payload["kind"] == "text"
    assert payload["timeline_start_ms"] == 3000
    assert payload["duration_ms"] == 3000  # clamped to the shot
    assert payload["text_style"]["position"]["y_pct"] == 18.0
    assert compiled.created_item_count == 1
    assert any("shot_map" in warning for warning in compiled.warnings)


def test_overlay_is_not_blocked_by_an_unmodified_user_text(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    _, _, document = _first_cut(
        sqlite_factory, editing_service, project_media
    )
    for track in document.sequences[0].tracks:
        for item in track.items:
            if item.kind == "text":
                item.provenance.updated_by = "user"
    plan = _plan(
        AddTextOverlay(
            target=TargetSelector(type="shot", shot_key="shk_a1"),
            content="不碰用户字幕",
        )
    )
    # Adding text does not modify the existing (user-edited) subtitles, so the
    # user-edit guard must not fire.
    compiled = compile_edit_plan(plan, document=document)
    assert len(compiled.operations) == 1


# --- All-or-nothing -------------------------------------------------------


def test_unknown_capability_aborts_the_whole_plan(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    _, _, document = _first_cut(
        sqlite_factory, editing_service, project_media
    )
    plan = _plan(
        SetSubtitleText(
            target=TargetSelector(type="shot", shot_key="shk_a1"),
            content="这条本来合法",
        ),
        SetColorGrade(
            target=TargetSelector(type="shot", shot_key="shk_b2"),
            effect_type="not_a_real_effect",
        ),
    )
    with pytest.raises(EditPlanCompileError) as excinfo:
        compile_edit_plan(plan, document=document)
    assert excinfo.value.outcome == "unsupported"
    assert excinfo.value.missing_capabilities == ["effect:not_a_real_effect"]


def test_missing_target_needs_clarification(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    _, _, document = _first_cut(
        sqlite_factory, editing_service, project_media
    )
    plan = _plan(
        SetSubtitleText(
            target=TargetSelector(type="shot", shot_key="shk_missing"),
            content="不会执行",
        )
    )
    with pytest.raises(EditPlanCompileError) as excinfo:
        compile_edit_plan(plan, document=document)
    assert excinfo.value.outcome == "needs_clarification"


def test_user_edited_target_aborts_with_conflict(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    _, _, document = _first_cut(
        sqlite_factory, editing_service, project_media
    )
    text = next(
        item
        for track in document.sequences[0].tracks
        if track.type == "subtitle"
        for item in track.items
    )
    text.provenance.updated_by = "user"
    plan = _plan(
        SetSubtitleText(
            target=TargetSelector(type="item", item_id=text.id),
            content="覆盖用户修改",
        )
    )
    with pytest.raises(EditPlanCompileError) as excinfo:
        compile_edit_plan(plan, document=document)
    assert excinfo.value.outcome == "conflict"

    compiled = compile_edit_plan(
        plan, document=document, allow_user_edit_overwrite=True
    )
    assert compiled.operations


def test_low_confidence_needs_clarification(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    _, _, document = _first_cut(
        sqlite_factory, editing_service, project_media
    )
    plan = _plan(
        SetSubtitleText(
            target=TargetSelector(type="shot", shot_key="shk_a1"),
            content="不确定",
        ),
        confidence=0.3,
    )
    with pytest.raises(EditPlanCompileError) as excinfo:
        compile_edit_plan(plan, document=document)
    assert excinfo.value.outcome == "needs_clarification"


def test_operation_outside_the_instruction_scope_is_rejected(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    from app.agents.director.revision_contracts import (
        DetailEditInstruction,
        EditTarget,
        PlanBase,
        RevisionIntent,
    )

    _, _, document = _first_cut(
        sqlite_factory, editing_service, project_media
    )
    instruction = DetailEditInstruction(
        instruction_id="ins_scope",
        session_id="dsn_scope",
        project_id=document.project_id,
        base=PlanBase(plan_job_id="job_test", plan_revision=1),
        intent=RevisionIntent(
            raw_text="只改第一个镜头",
            summary="只改第一个镜头",
            category="subtitle",
            scope="detail",
            targets=[EditTarget(type="shot", shot_key="shk_a1")],
        ),
        targets=[EditTarget(type="shot", shot_key="shk_a1")],
        human_summary="只改第一个镜头",
    )
    in_scope = _plan(
        SetSubtitleText(
            target=TargetSelector(type="shot", shot_key="shk_a1"),
            content="允许",
        )
    )
    compiled = compile_edit_plan(
        in_scope, document=document, instruction=instruction
    )
    assert compiled.operations

    out_of_scope = _plan(
        SetSubtitleText(
            target=TargetSelector(type="shot", shot_key="shk_b2"),
            content="越权",
        )
    )
    with pytest.raises(EditPlanCompileError) as excinfo:
        compile_edit_plan(
            out_of_scope, document=document, instruction=instruction
        )
    assert excinfo.value.outcome == "rejected"
    assert "未授权" in excinfo.value.issues[0]


def test_operation_budget_aborts(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    _, _, document = _first_cut(
        sqlite_factory, editing_service, project_media
    )
    plan = _plan(
        SetSubtitleText(
            target=TargetSelector(type="act", act_id="act_1", match="all"),
            content="全部",
        )
    )
    with pytest.raises(EditPlanCompileError) as excinfo:
        compile_edit_plan(plan, document=document, max_operations=1)
    assert excinfo.value.outcome == "unsupported"


# --- States ---------------------------------------------------------------


def test_state_to_status_mapping() -> None:
    assert apply_status_for(OrchestrationState.APPLIED) == "applied"
    assert apply_status_for(OrchestrationState.APPLIED_WITH_WARNINGS) == "applied"
    assert apply_status_for(OrchestrationState.AWAITING_CONFIRMATION) is None
    assert apply_status_for(OrchestrationState.CANCELLED) is None
    assert (
        artifact_status_for(OrchestrationState.AWAITING_CONFIRMATION)
        == "awaiting_confirm"
    )
    assert artifact_status_for(OrchestrationState.CANCELLED) == "cancelled"

def _add_chapter_card(executor, content: str = "第1章 起点") -> str:
    revision = _brief(executor)["sequence"]["revision"]
    response = executor.execute(
        "edit_text",
        {
            "action": "add",
            "kind": "text",
            "content": content,
            "role": "caption",
            "timeline_start_ms": 1000,
            "duration_ms": 1000,
            "expected_revision": revision,
        },
    )
    assert response["ok"] is True, response
    return response["result"]["created_item_ids"][0]


def _scope_instruction(project_id: str) -> "DetailEditInstruction":
    from app.agents.director.revision_contracts import (
        DetailEditInstruction,
        EditTarget,
        PlanBase,
        RevisionIntent,
    )

    targets = [EditTarget(type="act", act_id="act_1")]
    return DetailEditInstruction(
        instruction_id="ins_remove_text",
        session_id="dsn_compiler",
        project_id=project_id,
        base=PlanBase(plan_job_id="job_test", plan_revision=1),
        intent=RevisionIntent(
            raw_text="去掉章节标题",
            summary="去掉章节标题",
            category="text_overlay",
            scope="detail",
            targets=targets,
        ),
        targets=targets,
        human_summary="去掉章节标题",
    )


def test_remove_text_items_deletes_unbound_chapter_cards(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, executor, _ = _first_cut(
        sqlite_factory, editing_service, project_media
    )
    chapter_id = _add_chapter_card(executor, "第1章 起点")

    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document = editing_service.ensure_document(db, project).document
        instruction = _scope_instruction(project_id)
        plan = _plan(
            RemoveTextItems(
                target=TargetSelector(type="act", act_id="act_1"),
                role="caption",
                content_contains="第",
            )
        )
        compiled = compile_edit_plan(
            plan, document=document, instruction=instruction
        )
        assert compiled.expected_deleted_item_ids == [chapter_id]
        assert len(compiled.operations) == 1
        assert compiled.operations[0].op == "delete_item"

        before = capture_snapshot(document)
        _apply_compiled(executor, editing_service, db, project, compiled)
        after_document = editing_service.ensure_document(db, project).document
        after = capture_snapshot(after_document)
        verification = verify_compiled_apply(before, after, compiled)
        assert verification.valid is True, verification.issues
        remaining = {
            item.id
            for track in after_document.sequences[0].tracks
            for item in track.items
        }
        assert chapter_id not in remaining


def test_remove_text_items_rejects_bound_subtitles(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    _, _, document = _first_cut(
        sqlite_factory, editing_service, project_media
    )
    plan = _plan(
        RemoveTextItems(
            target=TargetSelector(type="act", act_id="act_1"),
        )
    )
    with pytest.raises(EditPlanCompileError) as excinfo:
        compile_edit_plan(plan, document=document)
    assert excinfo.value.outcome == "unsupported"
    assert any("绑定" in issue for issue in excinfo.value.issues)


def test_remove_text_items_respects_user_edits(
    sqlite_factory, storage, project_media, analysis_run, editing_service
) -> None:
    project_id, executor, _ = _first_cut(
        sqlite_factory, editing_service, project_media
    )
    chapter_id = _add_chapter_card(executor, "第2章 工序")
    with sqlite_factory() as db:
        project = db.get(Project, project_id)
        document = editing_service.ensure_document(db, project).document
        chapter = next(
            item
            for track in document.sequences[0].tracks
            for item in track.items
            if item.id == chapter_id
        )
        chapter.provenance.updated_by = "user"
        plan = _plan(
            RemoveTextItems(
                target=TargetSelector(type="item", item_id=chapter_id),
                role="caption",
            )
        )
        with pytest.raises(EditPlanCompileError) as excinfo:
            compile_edit_plan(plan, document=document)
        assert excinfo.value.outcome == "conflict"
