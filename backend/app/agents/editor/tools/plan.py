"""Director-plan resolution and first-cut tools."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from app.agents.director.artifact_store import DirectorArtifactStore
from app.agents.director.checkpoints import editing_root
from app.agents.director.contracts import DirectorPlan
from app.agents.editor.first_cut import compile_first_cut
from app.agents.editor.ownership import classify_timeline_ownership
from app.agents.editor.plan_resolver import resolve_director_plan
from app.agents.editor.tools.common import ToolContext, ToolRegistry, ToolSpec
from app.core.exceptions import (
    EditingTimelineNotEmptyError,
    EditingValidationError,
)
from app.models.director_job import DirectorJob


class PlanOptions(BaseModel):
    default_subtitle_style: str | None = None


class ResolvePlanInput(BaseModel):
    plan_job_id: str | None = Field(
        default=None, description="已完成的导演作业 ID；与 plan 二选一"
    )
    plan_revision: int | None = Field(
        default=None,
        ge=1,
        description=(
            "要执行的不可变方案版本；传 plan_job_id 时建议总是提供，"
            "不要假设 plan_job_id 的当前版本就是要应用的版本"
        ),
    )
    plan: dict[str, Any] | None = Field(
        default=None, description="直接传入 DirectorPlan JSON；与 plan_job_id 二选一"
    )
    options: PlanOptions = Field(default_factory=PlanOptions)


class FirstCutOptions(PlanOptions):
    link_audio: Literal["auto", "always", "never"] = Field(
        default="auto",
        description="auto=按导演方案；always=有音轨就建联动音频；never=不建",
    )
    preserve_user_items: bool = Field(
        default=True,
        description="replace 模式保留 provenance 为 user 的片段",
    )
    subtitle_source: Literal["plan", "none"] = "plan"
    duck_music: bool = True
    allow_replace: bool = Field(
        default=False,
        description=(
            "时间线非空时，replace 模式必须显式确认；"
            "空时间线不需要"
        ),
    )


class AssembleFirstCutInput(BaseModel):
    plan_job_id: str | None = Field(
        default=None, description="已完成的导演作业 ID；与 plan 二选一"
    )
    plan_revision: int | None = Field(
        default=None,
        ge=1,
        description=(
            "artifact 记录的不可变方案版本；提供 plan_job_id 时使用它读取方案，"
            "不允许用 base+1 猜测"
        ),
    )
    plan: dict[str, Any] | None = Field(
        default=None, description="直接传入 DirectorPlan JSON；与 plan_job_id 二选一"
    )
    mode: Literal["replace", "append"] = "replace"
    options: FirstCutOptions = Field(default_factory=FirstCutOptions)
    dry_run: bool = False
    expected_revision: int = Field(
        ge=1, description="当前序列 revision；由 get_project_brief/read_timeline 获取"
    )
    idempotency_key: str | None = Field(default=None, max_length=200)


def _load_plan(
    context: ToolContext,
    *,
    plan_job_id: str | None,
    plan_payload: dict[str, Any] | None,
    plan_revision: int | None = None,
) -> DirectorPlan:
    if plan_payload is not None:
        try:
            plan = DirectorPlan.model_validate(plan_payload)
        except ValidationError as exc:
            issues = [
                f"{'.'.join(str(part) for part in error.get('loc', ()))}: "
                f"{error.get('msg', '参数错误')}"
                for error in exc.errors()
            ]
            raise EditingValidationError(issues) from exc
    elif plan_job_id:
        job = context.db.get(DirectorJob, plan_job_id)
        if job is None:
            raise EditingValidationError([f"导演作业不存在：{plan_job_id}"])
        if job.project_id != context.project.id:
            raise EditingValidationError(["导演作业不属于当前项目"])
        if plan_revision is not None:
            store = DirectorArtifactStore(
                editing_root(context.storage.root, context.project.id)
            )
            plan = store.read_plan_revision(plan_job_id, plan_revision)
            if plan is None:
                raise EditingValidationError(
                    [
                        f"导演方案版本 {plan_revision} 不可用"
                        "（不存在、已损坏或尚未落盘）；请重新生成方案"
                    ]
                )
        elif not job.plan_json:
            raise EditingValidationError(["导演作业还没有可用方案"])
        else:
            try:
                plan = DirectorPlan.model_validate_json(job.plan_json)
            except ValidationError as exc:
                raise EditingValidationError(
                    [f"导演方案格式错误：{exc}"]
                ) from exc
    else:
        raise EditingValidationError(["需要提供 plan_job_id 或 plan"])

    if plan.project_id != context.project.id:
        raise EditingValidationError(["导演方案不属于当前项目"])
    return plan


def _resolve(context: ToolContext, plan: DirectorPlan, options: PlanOptions):
    document = context.editing_service.ensure_document(
        context.db, context.project
    ).document
    return document, resolve_director_plan(
        document,
        plan,
        default_subtitle_style=options.default_subtitle_style,
        storage=context.storage,
    )


def _resolve_plan(context: ToolContext, payload: ResolvePlanInput) -> Any:
    plan = _load_plan(
        context,
        plan_job_id=payload.plan_job_id,
        plan_payload=payload.plan,
        plan_revision=payload.plan_revision,
    )
    _document, resolved = _resolve(context, plan, payload.options)
    return resolved


def _assemble_first_cut(context: ToolContext, payload: AssembleFirstCutInput) -> Any:
    plan = _load_plan(
        context,
        plan_job_id=payload.plan_job_id,
        plan_payload=payload.plan,
        plan_revision=payload.plan_revision,
    )
    document, resolved = _resolve(context, plan, payload.options)
    if resolved.status == "blocked":
        raise EditingValidationError(list(resolved.issues))

    idempotency_key = payload.idempotency_key or (
        f"agent:first-cut:{plan.job_id}:{plan.plan_revision}:{payload.mode}"
    )
    # A retried identical request must replay, not fail the ownership check
    # against the timeline its own first attempt just built.
    replay = (
        not payload.dry_run
        and context.editing_service.idempotency.lookup(
            context.project.id, idempotency_key
        )
        is not None
    )
    if payload.mode == "replace" and not replay:
        ownership = classify_timeline_ownership(document)
        if ownership.requires_allow_replace and not payload.options.allow_replace:
            raise EditingTimelineNotEmptyError(
                f"{ownership.summary()}。replace 会先清空现有片段，"
                "需要显式 allow_replace=true；或改用 append。",
                state=ownership.state,
                item_count=ownership.item_count,
                user_item_count=ownership.user_item_count,
            )

    if payload.options.link_audio == "never":
        for shot in resolved.shots:
            shot.audio.keep_native = False
    elif payload.options.link_audio == "always":
        for shot in resolved.shots:
            shot.audio.keep_native = shot.has_audio

    preserve_ids: list[str] = []
    if payload.options.preserve_user_items and payload.mode == "replace":
        preserve_ids = [
            item.id
            for sequence in document.sequences
            for track in sequence.tracks
            for item in track.items
            if item.provenance.created_by == "user"
            or item.provenance.updated_by == "user"
        ]

    compiled = compile_first_cut(
        document,
        plan,
        resolved,
        expected_revision=payload.expected_revision,
        mode=payload.mode,
        preserve_item_ids=preserve_ids,
        subtitle_source=payload.options.subtitle_source,
        duck_music=payload.options.duck_music,
        idempotency_key=idempotency_key,
        dry_run=payload.dry_run,
    )
    result = context.editing_service.apply_plan(
        context.db, context.project, compiled.request
    )

    summary = {
        "shots": len(resolved.shots),
        "total_duration_ms": resolved.estimated_duration_ms,
        "transitions": len(compiled.request.transitions),
        "text_items": len(compiled.request.texts),
        "audio_clips": len(
            [clip for clip in compiled.request.clips if clip.track.startswith("a")]
        ),
        "music_cues": len(resolved.music_cues),
    }
    warnings = [*resolved.warnings, *compiled.warnings]
    for warning in result.warnings:
        if warning not in warnings:
            warnings.append(warning)

    ownership = classify_timeline_ownership(document)

    if payload.dry_run:
        return {
            "status": "dry_run",
            "valid": bool(result.payload.get("valid", True)),
            "issues": list(result.payload.get("issues", [])),
            "warnings": warnings,
            "summary": summary,
            "timeline_ownership": ownership.state,
            "previous_item_count": ownership.item_count,
            "shot_map": {
                key: {
                    "clip_refs": entry.clip_refs,
                    "text_refs": entry.text_refs,
                    "status": entry.status,
                }
                for key, entry in compiled.request.director_binding.shot_map.items()
            },
        }

    binding = result.document.extensions.get("director") if result.document.extensions else None
    shot_map = (
        binding.get("shot_map", {})
        if isinstance(binding, dict)
        else {}
    )
    return {
        "status": "applied",
        "timeline_ownership": ownership.state,
        "revision": result.document.meta.revision,
        "sequence_revision": (
            result.sequence.revision if result.sequence is not None else None
        ),
        "created_item_ids": [item.id for item in result.created_items],
        "deleted_item_ids": list(result.deleted_item_ids),
        "idempotent_replay": result.idempotent_replay,
        "warnings": warnings,
        "summary": summary,
        "shot_map": shot_map,
    }


def register(registry: ToolRegistry) -> None:
    registry.register(
        ToolSpec(
            name="resolve_plan",
            description=(
                "把导演方案解析成工作台可执行结构：media_id→asset_id、"
                "素材区间/时长、转场/构图/字幕/音乐映射、缺失素材与 warning。只读。"
            ),
            input_model=ResolvePlanInput,
            handler=_resolve_plan,
            read_only=True,
        )
    )
    registry.register(
        ToolSpec(
            name="assemble_first_cut",
            description=(
                "把导演方案铺成首版时间线：创建视频/音频/字幕/音乐片段、转场、"
                "A/V 联动和导演镜头绑定。一次原子写盘、一个 revision、一个撤销点；"
                "支持 dry_run。replace 模式会清空时间线（可保留用户片段）。"
            ),
            input_model=AssembleFirstCutInput,
            handler=_assemble_first_cut,
            read_only=False,
            requires_confirmation=True,
            cost="high",
        )
    )