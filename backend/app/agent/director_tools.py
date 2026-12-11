"""Director-only artifact tools."""

from __future__ import annotations

import re
from typing import Any

from pydantic import ValidationError

from app.agent.errors import AgentToolError
from app.agent.tools import AgentContext, ToolSpec, Toolbox, ok
from app.editing.ids import BEAT_ID_PATTERN
from app.schemas.editing import (
    BeatInput,
    CreateStoryboardRequest,
)

_FORBIDDEN_BEAT_KEYS = {
    "source_in_ms",
    "source_out_ms",
    "in_ms",
    "out_ms",
    "timeline_start_ms",
    "timeline_end_ms",
    "starts_at_ms",
}


def _range(value: Any, *, target: int, fallback: tuple[int, int]) -> list[int]:
    if isinstance(value, (list, tuple)) and len(value) == 2:
        low, high = int(value[0]), int(value[1])
        if low <= 0 and high <= 0:
            # Many models emit a placeholder [0, 0]; treat it as missing.
            return list(fallback)
        if low > 0 and high >= low:
            return [low, high]
        raise AgentToolError(
            f"时长范围非法：{value}",
            code="AGENT_INVALID_DURATION_RANGE",
        )
    if target > 0:
        spread = max(1000, int(target * 0.1))
        return [max(1, target - spread), target + spread]
    return list(fallback)


def _check_no_exact_times(beat: dict[str, Any], index: int) -> None:
    bad = _FORBIDDEN_BEAT_KEYS.intersection(beat)
    if bad:
        raise AgentToolError(
            f"beat {index} 包含 storyboard 禁止的精确时间字段："
            f"{', '.join(sorted(bad))}",
            code="AGENT_STORYBOARD_HAS_EXACT_TIME",
            hint="storyboard 只写目的、时长范围、倾向素材和约束；"
            "具体出入点留给剪辑",
            retryable=True,
        )


def _build_beats(raw: Any) -> list[BeatInput]:
    if not isinstance(raw, list) or not raw:
        raise AgentToolError(
            "storyboard 至少需要 1 个 beat",
            code="AGENT_STORYBOARD_EMPTY",
        )
    beats: list[BeatInput] = []
    for index, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            raise AgentToolError(
                f"beat {index} 必须是对象",
                code="AGENT_STORYBOARD_INVALID",
            )
        _check_no_exact_times(item, index)
        duration_range = item.get("duration_range_ms")
        target = int(item.get("duration_target_ms") or 0)
        normalized_range = _range(
            duration_range, target=target, fallback=(3000, 8000)
        )
        if target <= 0:
            target = (normalized_range[0] + normalized_range[1]) // 2
        raw_id = item.get("id")
        # Beat ids are program-generated. A model-supplied alias such as
        # ``beat_1`` is ignored; only a real existing ``bt_`` id is preserved
        # for storyboard revisions.
        beat_id = (
            raw_id
            if isinstance(raw_id, str) and re.match(BEAT_ID_PATTERN, raw_id)
            else None
        )
        payload = {
            "id": beat_id,
            "order": int(item.get("order") or index),
            "purpose": str(item.get("purpose") or "").strip(),
            "narrative_role": item.get("narrative_role"),
            "duration_target_ms": target,
            "duration_range_ms": normalized_range,
            "preferred_asset_ids": list(item.get("preferred_asset_ids") or []),
            "locked_asset_ids": list(item.get("locked_asset_ids") or []),
            "must_include": list(item.get("must_include") or []),
            "must_avoid": list(item.get("must_avoid") or []),
            "notes": item.get("notes"),
        }
        if not payload["purpose"]:
            raise AgentToolError(
                f"beat {index} 缺少 purpose",
                code="AGENT_STORYBOARD_INVALID",
            )
        try:
            beats.append(BeatInput.model_validate(payload))
        except ValidationError as exc:
            messages = [
                f"{'.'.join(str(part) for part in error.get('loc', ()))}: "
                f"{error.get('msg')}"
                for error in exc.errors()
            ]
            raise AgentToolError(
                f"beat {index} 参数错误：" + "；".join(messages),
                code="AGENT_STORYBOARD_INVALID",
            ) from exc
    return beats


def _emit_storyboard(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    beats = _build_beats(args.get("beats"))
    derived_low = sum(beat.duration_range_ms[0] for beat in beats)
    derived_high = sum(beat.duration_range_ms[1] for beat in beats)
    target = int(args.get("target_duration_ms") or 0)
    duration_range = args.get("duration_range_ms")
    if not duration_range and target <= 0:
        # The model sometimes omits the storyboard total. Derive a feasible
        # range from the beats instead of rejecting an otherwise usable plan.
        normalized_range = [derived_low, derived_high]
        target = max(1, (derived_low + derived_high) // 2)
    else:
        normalized_range = _range(
            duration_range,
            target=target,
            fallback=(derived_low, derived_high),
        )
        if target <= 0:
            target = max(
                1, (normalized_range[0] + normalized_range[1]) // 2
            )
    warnings: list[str] = []
    if len(beats) < 3:
        warnings.append("beat 少于 3 个，叙事结构可能过简")
    if len(beats) > 8:
        warnings.append("beat 多于 8 个，建议合并相邻段落")
    if len(beats) > 12:
        warnings.append("beat 超过 12 个，剪辑与对账成本会明显上升")

    request = CreateStoryboardRequest(
        name=str(args.get("name") or "主故事板"),
        brief=str(args.get("brief") or ""),
        platform=str(args.get("platform") or ""),
        mode="beats",
        target_duration_ms=target,
        duration_range_ms=normalized_range,
        constraints=dict(args.get("constraints") or {}),
        beats=beats,
        expected_revision=1,
        idempotency_key=None,
    )
    document = ctx.current_document()
    base_editing = document.meta.revision
    sequence = ctx.current_sequence()
    base_sequence = sequence.revision if sequence is not None else None
    preview_only = bool(args.get("preview_only"))
    draft = ctx.require_draft() if not preview_only else ctx.draft

    if preview_only:
        payload = {
            "storyboard": request.model_dump(mode="json"),
            "draft_id": draft.draft_id if draft is not None else None,
            "preview_only": True,
        }
        artifact = ctx.store.create_artifact(
            ctx.db,
            session_id=ctx.session.id,
            project_id=ctx.project.id,
            kind="storyboard_beats",
            status="draft",
            payload=payload,
            human_summary=str(args.get("brief") or request.name),
            base_editing_revision=base_editing,
            base_sequence_revision=base_sequence,
        )
        ctx.store.update_session_state(
            ctx.db,
            ctx.session,
            state_patch={"current_artifact_id": artifact.id},
        )
        return ok(
            "emit_storyboard",
            "已产出 storyboard 预览（未执行）",
            {
                "artifact_id": artifact.id,
                "storyboard": request.model_dump(mode="json"),
                "preview_only": True,
            },
            warnings=warnings,
            next_hint="等待用户确认后再开始剪辑",
        )

    if draft is None:
        raise AgentToolError(
            "当前没有草稿，无法写入 storyboard",
            code="AGENT_DRAFT_REQUIRED",
            retryable=False,
        )
    result = ctx.editing_service.create_draft_storyboard_approved(
        ctx.project.id,
        draft.draft_id,
        request,
        approved_by="director_agent",
    )
    storyboard_payload = result.payload.get("storyboard") or {}
    artifact = ctx.store.create_artifact(
        ctx.db,
        session_id=ctx.session.id,
        project_id=ctx.project.id,
        kind="storyboard_beats",
        status="issued",
        payload={
            "storyboard": storyboard_payload,
            "storyboard_id": storyboard_payload.get("id"),
            "draft_id": draft.draft_id,
            "base": {
                "editing_revision": base_editing,
                "sequence_revision": base_sequence,
            },
        },
        human_summary=str(args.get("brief") or request.name),
        base_editing_revision=base_editing,
        base_sequence_revision=base_sequence,
    )
    ctx.store.update_session_state(
        ctx.db,
        ctx.session,
        state_patch={
            "current_artifact_id": artifact.id,
            "storyboard_id": storyboard_payload.get("id"),
        },
    )
    return ok(
        "emit_storyboard",
        f"storyboard 已写入草稿：{len(beats)} 个 beat，"
        f"目标 {target / 1000:.1f}s",
        {
            "artifact_id": artifact.id,
            "storyboard": storyboard_payload,
            "draft_id": draft.draft_id,
            "draft_revision": result.draft_revision,
        },
        warnings=warnings,
        next_hint="把控制权交给剪辑执行 S1 粗剪",
    )


def _ask_user(ctx: AgentContext, args: dict[str, Any]) -> dict[str, Any]:
    text = str(args.get("question") or args.get("text") or "").strip()
    if not text:
        raise AgentToolError(
            "ask_user 需要一个问题",
            code="AGENT_INVALID_ARGUMENT",
        )
    options = args.get("options")
    return ok(
        "ask_user",
        "需要用户确认",
        {
            "question": {
                "text": text,
                "options": options if isinstance(options, list) else [],
            }
        },
        next_hint="等待用户回答后继续",
    )


def build_director_toolbox() -> Toolbox:
    from app.agent.read_tools import register_read_tools

    box = Toolbox()
    register_read_tools(box)
    box.register(
        ToolSpec(
            "emit_storyboard",
            "产出段落级 storyboard（beats），写入草稿并释放给剪辑。"
            "不写源出入点和时间线位置。",
            {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "brief": {"type": "string"},
                    "platform": {"type": "string"},
                    "target_duration_ms": {"type": "integer"},
                    "duration_range_ms": {
                        "type": "array",
                        "items": {"type": "integer"},
                    },
                    "constraints": {"type": "object"},
                    "beats": {"type": "array", "items": {"type": "object"}},
                    "preview_only": {"type": "boolean"},
                },
                "required": ["beats"],
            },
            _emit_storyboard,
            category="emit",
        )
    )
    box.register(
        ToolSpec(
            "ask_user",
            "向用户提一个明确的问题",
            {
                "type": "object",
                "properties": {
                    "question": {"type": "string"},
                    "options": {"type": "array"},
                },
                "required": ["question"],
            },
            _ask_user,
            category="control",
        )
    )
    return box