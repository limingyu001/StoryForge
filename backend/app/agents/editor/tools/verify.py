"""Verification and render tools."""

from __future__ import annotations

import base64
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from app.agents.editor.snapshot import (
    ExpectedChange,
    TimelineSnapshot,
    capture_snapshot,
    verify_snapshots,
)
from app.agents.editor.tools.common import ToolContext, ToolRegistry, ToolSpec
from app.core.exceptions import EditingValidationError
from app.editing.projection import find_sequence
from app.editing.schema import sequence_duration_ms


class ValidateEditInput(BaseModel):
    sequence_id: str | None = None
    expected_duration_ms: int | None = Field(default=None, ge=0)
    duration_tolerance_ms: int = Field(default=500, ge=0)
    require_binding: bool = False
    checks: list[str] = Field(default_factory=list)
    # Before/after acceptance. ``baseline`` is the snapshot captured before
    # the transaction; without it only the persisted document is checked.
    baseline: TimelineSnapshot | None = None
    expected_changes: list[ExpectedChange] = Field(default_factory=list)
    unchanged_shot_keys: list[str] = Field(default_factory=list)
    preserve_shot_list: bool = False
    protect_user_edits: bool = False


class RenderInput(BaseModel):
    action: Literal["preview_frame", "draft", "export", "status"] = "preview_frame"
    time_ms: int | None = Field(default=None, ge=0)
    start_ms: int | None = Field(default=None, ge=0)
    end_ms: int | None = Field(default=None, gt=0)
    quality: Literal["draft", "standard", "high"] | None = None
    width: int | None = Field(default=None, ge=16, le=8192)
    height: int | None = Field(default=None, ge=16, le=8192)
    fps: int | None = Field(default=None, ge=1, le=120)
    video_bitrate_kbps: int | None = Field(default=None, ge=100, le=100_000)
    cover: dict[str, Any] | None = None
    job_id: str | None = None

    @model_validator(mode="after")
    def check_output(self) -> "RenderInput":
        if (self.width is None) != (self.height is None):
            raise ValueError("width 与 height 必须同时提供")
        if self.width is not None and self.width % 2:
            raise ValueError("width 必须是偶数")
        if self.height is not None and self.height % 2:
            raise ValueError("height 必须是偶数")
        if (
            self.start_ms is not None
            and self.end_ms is not None
            and self.end_ms <= self.start_ms
        ):
            raise ValueError("end_ms 必须大于 start_ms")
        return self


def _document(context: ToolContext):
    return context.editing_service.ensure_document(
        context.db, context.project
    ).document


def _validate_edit(context: ToolContext, payload: ValidateEditInput) -> Any:
    document = _document(context)
    if payload.sequence_id:
        sequence = find_sequence(document, payload.sequence_id)
    else:
        sequence = document.sequences[0] if document.sequences else None
    if sequence is None:
        raise EditingValidationError(["序列不存在"])

    result = context.editing_service.validate_sequence(
        context.db, context.project, sequence.id
    )
    issues = list(result.get("issues", []))
    warnings = list(result.get("warnings", []))
    duration = sequence_duration_ms(sequence)
    delta = None
    if payload.expected_duration_ms is not None:
        delta = duration - payload.expected_duration_ms
        if abs(delta) > payload.duration_tolerance_ms:
            issues.append(
                f"总时长 {duration}ms 偏离目标 {payload.expected_duration_ms}ms "
                f"超过 {payload.duration_tolerance_ms}ms"
            )

    binding = (
        document.extensions.get("director")
        if document.extensions
        else None
    )
    shot_map = binding.get("shot_map") if isinstance(binding, dict) else None
    shot_map = shot_map if isinstance(shot_map, dict) else {}
    bound = 0
    missing = 0
    for entry in shot_map.values():
        if not isinstance(entry, dict):
            continue
        if entry.get("status") in {"missing", "unbound"}:
            missing += 1
        else:
            bound += 1
    if payload.require_binding and not shot_map:
        issues.append("时间线没有导演镜头绑定")

    diff_payload = None
    if payload.baseline is not None:
        if payload.baseline.sequence_id != sequence.id:
            issues.append("baseline 快照与目标序列不一致")
        else:
            verification = verify_snapshots(
                payload.baseline,
                capture_snapshot(document, sequence.id),
                expected_changes=payload.expected_changes,
                unchanged_shot_keys=payload.unchanged_shot_keys,
                preserve_shot_list=payload.preserve_shot_list,
                protect_user_edits=payload.protect_user_edits,
            )
            issues.extend(verification.issues)
            for warning in verification.warnings:
                if warning not in warnings:
                    warnings.append(warning)
            diff_payload = verification.diff.model_dump(mode="json")

    return {
        "valid": not issues,
        "issues": issues,
        "warnings": warnings,
        "duration_ms": duration,
        "duration_delta_ms": delta,
        "sequence_revision": sequence.revision,
        "binding": {
            "ready": bool(shot_map),
            "bound_shots": bound,
            "missing_shots": missing,
        },
        "diff": diff_payload,
    }


def _render(context: ToolContext, payload: RenderInput) -> Any:
    render_service = context.render_service
    if render_service is None:
        raise EditingValidationError(["渲染服务不可用"])

    document = _document(context)
    if payload.action == "status":
        if not payload.job_id:
            raise EditingValidationError(["status 需要 job_id"])
        job = render_service.get_job(context.project.id, payload.job_id)
        if job is None:
            raise EditingValidationError([f"渲染任务不存在：{payload.job_id}"])
        return _job_summary(job)

    if payload.action == "preview_frame":
        if payload.time_ms is None:
            raise EditingValidationError(["preview_frame 需要 time_ms"])
        try:
            image = render_service.preview_cover(
                context.project.id,
                document,
                payload.time_ms,
                width=payload.width,
                height=payload.height,
            )
        except Exception as exc:  # noqa: BLE001 - surface a usable message
            raise EditingValidationError([f"帧预览失败：{exc}"]) from exc
        return {
            "action": "preview_frame",
            "time_ms": payload.time_ms,
            "mime_type": "image/png",
            "image_base64": base64.b64encode(image).decode("ascii"),
            "width": payload.width,
            "height": payload.height,
        }

    quality = payload.quality or (
        "high" if payload.action == "export" else "draft"
    )
    try:
        job = render_service.start(
            context.project.id,
            document,
            revision=document.meta.revision,
            cover=payload.cover,
            width=payload.width,
            height=payload.height,
            fps=payload.fps,
            video_bitrate_kbps=payload.video_bitrate_kbps,
            quality=quality,
            start_ms=payload.start_ms,
            end_ms=payload.end_ms,
        )
    except ValueError as exc:
        raise EditingValidationError([str(exc)]) from exc
    return _job_summary(job)


def _job_summary(job: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "job_id",
        "status",
        "progress",
        "message",
        "error",
        "output",
        "cover",
        "revision",
        "width",
        "height",
        "fps",
        "video_bitrate_kbps",
        "duration_ms",
        "timeline_duration_ms",
        "start_ms",
        "end_ms",
        "quality",
        "estimated_size_bytes",
        "size_bytes",
        "created_at",
        "updated_at",
    )
    return {key: job.get(key) for key in keys if key in job}


def register(registry: ToolRegistry) -> None:
    registry.register(
        ToolSpec(
            name="validate_edit",
            description=(
                "校验时间线结构、总时长、导演绑定和缺失镜头。只读，返回 "
                "valid/issues/warnings/duration_delta_ms/binding。"
                "传入 apply 前抓取的 baseline 快照时，还会做 before/after "
                "diff：expected_changes 检查目标字段是否真的变化，"
                "unchanged_shot_keys 检查镜头素材/源区间未动。"
                "本工具只读已落盘文档；不要用它校验 dry-run 候选，"
                "dry-run 的 valid/issues 由写工具自身返回。"
            ),
            input_model=ValidateEditInput,
            handler=_validate_edit,
            read_only=True,
        )
    )
    registry.register(
        ToolSpec(
            name="render",
            description=(
                "预览时间线某一帧、启动草稿/最终渲染、查询渲染任务。"
                "preview_frame 返回 PNG base64；draft/export 返回 job_id 和状态。"
            ),
            input_model=RenderInput,
            handler=_render,
            read_only=False,
            cost="high",
        )
    )