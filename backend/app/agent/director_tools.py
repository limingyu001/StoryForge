"""Director-only artifact tools."""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import ValidationError

from app.agent.errors import AgentToolError
from app.agent.operation_registry import operation_registry
from app.agent.shot_list import (
    ShotListError,
    apply_in_memory,
    normalize_shot_list,
)
from app.agent.tools import AgentContext, ToolSpec, Toolbox, ok
from app.editing.effect_catalog import (
    target_kind_for,
    validate_effect_instance,
)
from app.editing.ids import BEAT_ID_PATTERN
from app.editing.schema import EffectInstance, EffectParam
from app.schemas.editing import (
    BeatInput,
    CreateStoryboardRequest,
    UpdateStoryboardRequest,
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


_CN_DURATION_NUMBERS = {
    "半": 0.5,
    "一": 1.0,
    "两": 2.0,
    "二": 2.0,
    "三": 3.0,
    "四": 4.0,
    "五": 5.0,
    "六": 6.0,
    "七": 7.0,
    "八": 8.0,
    "九": 9.0,
    "十": 10.0,
}


def _requested_duration_ms(text: str) -> int | None:
    """Best-effort user-requested total duration, in milliseconds."""

    if not text:
        return None
    minute_matches = re.findall(
        r"(半|一|两|二|三|四|五|六|七|八|九|十|\d+)\s*(?:分钟|分)",
        text,
    )
    if minute_matches:
        raw = minute_matches[-1]
        number = (
            float(raw)
            if raw.replace(".", "", 1).isdigit()
            else _CN_DURATION_NUMBERS.get(raw, 1.0)
        )
        return int(number * 60_000)
    second_matches = re.findall(
        r"(\d+)\s*(?:秒钟|秒|s|S)\b", text
    )
    if second_matches:
        return int(second_matches[-1]) * 1000
    return None


def _check_storyboard_total(
    target: int, derived_low: int, derived_high: int
) -> None:
    """Reject a storyboard whose beats cannot cover its own target."""

    if target <= 0:
        return
    if target < derived_low * 0.9 or target > derived_high * 1.1:
        raise AgentToolError(
            f"beat 时长总和 {derived_low}–{derived_high}ms 与 storyboard "
            f"目标 {target}ms 不一致。",
            code="AGENT_STORYBOARD_DURATION_MISMATCH",
            hint=(
                "请调整 beat 数量或每个 beat 的 duration_target_ms/"
                "duration_range_ms，让总和覆盖目标时长。"
                "例如目标 60s、5 个 beat 时，每个应约 12s，"
                "而不是每个 5.5s。"
            ),
            retryable=True,
        )


def _strip_existing_beat_ids(beats: list[BeatInput], document) -> None:
    """A new storyboard must not reuse beat ids from an existing storyboard."""

    existing_beat_ids = {
        beat.id
        for storyboard in document.storyboards
        for beat in storyboard.beats
    }
    for beat in beats:
        if beat.id in existing_beat_ids:
            beat.id = None


def _preserve_beat_ids(beats: list[BeatInput], storyboard) -> None:
    """Keep existing beat ids on a storyboard revision.

    The model is told not to invent ``bt_`` ids, so a revision that omits ids
    would otherwise orphan every clip bound to the old beats. Match by an
    explicit id, then by identical purpose, then by order.
    """

    existing = list(storyboard.beats)
    by_id = {beat.id: beat for beat in existing}
    by_purpose = {beat.purpose.strip(): beat for beat in existing}
    by_order = {beat.order: beat for beat in existing}
    used: set[str] = set()
    for beat in beats:
        target = None
        if beat.id and beat.id in by_id and beat.id not in used:
            target = by_id[beat.id]
        elif beat.purpose.strip() in by_purpose:
            candidate = by_purpose[beat.purpose.strip()]
            if candidate.id not in used:
                target = candidate
        if target is None:
            candidate = by_order.get(beat.order)
            if candidate is not None and candidate.id not in used:
                target = candidate
        if target is not None:
            beat.id = target.id
            used.add(target.id)
        else:
            beat.id = None


def _reject_forced_mode(
    ctx: AgentContext, *, emitting: str
) -> None:
    forced = str(
        ctx.summary.get("forced_director_mode") or ""
    ).lower()
    if not forced or forced == emitting:
        return
    alternate = (
        "emit_shots_list"
        if forced == "shot_list"
        else "emit_storyboard"
    )
    label = "shotsList" if forced == "shot_list" else "storyboard"
    raise AgentToolError(
        f"项目在创建时锁定了 {label} 模式，不能使用 "
        f"{'shotsList' if emitting == 'shot_list' else 'storyboard'} 产物",
        code="AGENT_PROJECT_MODE_MISMATCH",
        hint=(
            f"请改用 {alternate}；如果用户明确要切换模式，"
            "需要先在项目层面解除模式锁定。"
        ),
        retryable=True,
        details={"forced_director_mode": forced},
    )


def _emit_storyboard(

    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    _reject_forced_mode(ctx, emitting="storyboard")
    beats = _build_beats(args.get("beats"))
    document = ctx.current_document()
    storyboard_id = args.get("storyboard_id")
    existing_storyboard = None
    if storyboard_id:
        existing_storyboard = next(
            (
                item
                for item in document.storyboards
                if item.id == storyboard_id
            ),
            None,
        )
        if existing_storyboard is None:
            raise AgentToolError(
                f"要修订的 storyboard 不存在：{storyboard_id}",
                code="AGENT_STORYBOARD_NOT_FOUND",
                hint="先 read_storyboard 确认 id；新建故事板时不要传 storyboard_id",
                retryable=True,
            )
        if existing_storyboard.mode != "beats":
            raise AgentToolError(
                "只能修订 beat 模式故事板",
                code="AGENT_STORYBOARD_MODE_MISMATCH",
                retryable=False,
            )
        _preserve_beat_ids(beats, existing_storyboard)
    else:
        _strip_existing_beat_ids(beats, document)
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
    _check_storyboard_total(target, derived_low, derived_high)
    requested = ctx.summary.get("planned_target_duration_ms")
    if not isinstance(requested, int) or requested <= 0:
        requested = _requested_duration_ms(
            str(ctx.summary.get("user_text") or "")
        )
    if (
        existing_storyboard is None
        and requested
        and abs(target - requested) > max(3_000, requested * 0.2)
    ):
        raise AgentToolError(
            f"用户要求约 {requested / 1000:.1f}s，但 storyboard 目标是 "
            f"{target / 1000:.1f}s。",
            code="AGENT_STORYBOARD_DURATION_MISMATCH",
            hint=(
                "要把 target_duration_ms 和 beats 的总时长调整到用户要求；"
                "目标 60s 时不要让 5 个 beat 仍然各 5.5s。"
            ),
            retryable=True,
        )
    warnings: list[str] = []
    if len(beats) < 3:
        warnings.append("beat 少于 3 个，叙事结构可能过简")
    if len(beats) > 8:
        warnings.append("beat 多于 8 个，建议合并相邻段落")
    if len(beats) > 12:
        warnings.append("beat 超过 12 个，剪辑与对账成本会明显上升")

    if existing_storyboard is not None:
        request = UpdateStoryboardRequest(
            name=str(args.get("name") or existing_storyboard.name),
            brief=str(
                args.get("brief")
                if args.get("brief") is not None
                else existing_storyboard.brief
            ),
            platform=str(
                args.get("platform")
                if args.get("platform") is not None
                else existing_storyboard.platform
            ),
            mode="beats",
            target_duration_ms=target,
            duration_range_ms=normalized_range,
            constraints=dict(
                args.get("constraints")
                if args.get("constraints") is not None
                else existing_storyboard.constraints
            ),
            beats=beats,
            expected_revision=existing_storyboard.revision,
            idempotency_key=None,
        )
        request_payload = {
            "storyboard_id": existing_storyboard.id,
            **request.model_dump(mode="json"),
        }
        request_name = request.name or existing_storyboard.name
    else:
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
        request_payload = request.model_dump(mode="json")
        request_name = request.name
    base_editing = document.meta.revision
    sequence = ctx.current_sequence()
    base_sequence = sequence.revision if sequence is not None else None
    preview_only = bool(args.get("preview_only"))
    draft = ctx.require_draft() if not preview_only else ctx.draft

    if preview_only:
        payload = {
            "storyboard": request_payload,
            "storyboard_id": (
                existing_storyboard.id
                if existing_storyboard is not None
                else None
            ),
            "draft_id": draft.draft_id if draft is not None else None,
            "preview_only": True,
            "revision": bool(existing_storyboard is not None),
        }
        artifact = ctx.store.create_artifact(
            ctx.db,
            session_id=ctx.session.id,
            project_id=ctx.project.id,
            kind="storyboard_beats",
            status="draft",
            payload=payload,
            human_summary=str(args.get("brief") or request_name),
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
                "storyboard": request_payload,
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
    if existing_storyboard is not None:
        result = ctx.editing_service.update_draft_storyboard(
            ctx.project.id,
            draft.draft_id,
            existing_storyboard.id,
            request,
        )
    else:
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
            "revision": existing_storyboard is not None,
        },
        human_summary=str(args.get("brief") or request_name),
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


# --- ShotsList / instruction ---------------------------------------------

_OPERATION_ALIASES = {
    "update_text": "add_text",
    "edit_text": "add_text",
    "delete_clip": "delete_item",
    "remove_clip": "delete_item",
    "trim_clip": "update_item",
    "trim_item": "update_item",
    "move_clip": "move_item_to_track",
    "replace_clip": "replace_clip_source",
}

# Operations that carry their own target or create one; they do not need an
# existing item/time range.
_TARGET_OPTIONAL_OPERATIONS = {
    "add_item",
    "add_text",
    "add_track",
    "update_text_style",
    "import_asset",
    "tts",
    "import_transcript",
    "generate_subtitles",
    "replace_clip_source",
}


def _session_state(ctx: AgentContext) -> dict[str, Any]:
    try:
        value = json.loads(ctx.session.session_state_json or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _supersede_artifact(
    ctx: AgentContext,
    artifact_id: str | None,
    *,
    include_applied: bool = False,
) -> None:
    if not artifact_id:
        return
    try:
        artifact = ctx.store.get_artifact(
            ctx.db, ctx.project.id, artifact_id
        )
        blocked = {"superseded", "cancelled"}
        if not include_applied:
            blocked.add("applied")
        if artifact.status not in blocked:
            ctx.store.update_artifact(
                ctx.db, artifact, status="superseded"
            )
    except Exception:
        pass


def _supersede_previous(ctx: AgentContext) -> None:
    previous = _session_state(ctx).get("current_artifact_id")
    if previous:
        _supersede_artifact(ctx, str(previous))


def _usable_ranges(
    ctx: AgentContext, asset
) -> list[tuple[int, int]]:
    from app.agent.read_tools import (
        _active_run,
        _analysis_payload,
        _asset_duration,
    )
    from app.services.analysis_window import slice_analysis_window

    duration = _asset_duration(asset)
    detail = _analysis_payload(ctx, asset, "detail")
    if isinstance(detail, dict):
        run = _active_run(ctx, asset)
        try:
            window = slice_analysis_window(
                asset.id,
                run.id if run is not None else "",
                detail,
                start_ms=0,
                end_ms=duration,
                kinds={"scene"},
                max_frames=0,
                duration_ms=duration,
            )
            ranges = [
                (int(span.start_ms), int(span.end_ms))
                for span in window.usable_ranges
                if span.end_ms > span.start_ms
            ]
            if ranges:
                return ranges
        except Exception:
            pass
    if duration is not None and duration > 0:
        return [(0, int(duration))]
    return []


def _emit_shots_list(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    _reject_forced_mode(ctx, emitting="shot_list")
    document = ctx.current_document()
    sequence = ctx.current_sequence()
    if sequence is None:
        raise AgentToolError("工程缺少序列", code="AGENT_NO_SEQUENCE")

    raw_items = args.get("items") or args.get("clips") or []
    asset_ids = {
        str(item.get("asset_id") or item.get("asset") or "")
        for item in raw_items
        if isinstance(item, dict)
    }
    assets = {asset.id: asset for asset in document.assets.items}
    probed = ctx.summary.get("probed_asset_ids") or set()
    from app.agent.read_tools import _analysis_payload

    unprobed = [
        asset_id
        for asset_id in asset_ids
        if asset_id in assets
        and assets[asset_id].type == "video"
        and assets[asset_id].analysis.status == "ready"
        and asset_id not in probed
        and _analysis_payload(ctx, assets[asset_id], "detail") is not None
    ]
    if unprobed:
        raise AgentToolError(
            "shotsList 引用了尚未 probe 的素材："
            + "、".join(unprobed[:5]),
            code="AGENT_SHOT_LIST_UNPROBED",
            hint=(
                "写精确出入点前先对每个候选素材调用 probe_asset，确认 "
                "usable_ranges 和关键时间点；不要凭素材卡猜时间。"
            ),
            retryable=True,
            details={"unprobed_asset_ids": unprobed},
        )
    usable = {}
    for asset_id in asset_ids:
        if not asset_id or asset_id not in assets:
            continue
        usable[asset_id] = _usable_ranges(ctx, assets[asset_id])
    try:
        normalized = normalize_shot_list(
            {**args, "items": raw_items},
            document=document,
            sequence=sequence,
            usable_ranges=usable,
            allow_drop_user_items=bool(args.get("allow_drop_user_items")),
        )
    except ShotListError as exc:
        duration_issue = any(
            "总时长" in issue or "目标" in issue for issue in exc.issues
        )
        hint = (
            "逐项修正素材、源区间、顺序、转场和总时长后重发。"
            "源出入点必须在 probe_asset 返回的 usable_ranges 内；"
            "不要把未 probe 的精确时间写进清单。"
        )
        if duration_issue:
            hint = (
                "清单总时长必须落在 target_duration_ms ± "
                "duration_tolerance_ms 内。素材总长不够时：用户没指定时长就"
                "把 target_duration_ms 改成清单实际总时长；用户明确要求更长时"
                "增加片段，或改用 ask_user 让用户决定，不要反复提交同一份清单。"
            )
        raise AgentToolError(
            "shotsList 校验未通过：" + "；".join(exc.issues[:6]),
            code="AGENT_SHOT_LIST_INVALID",
            issues=exc.issues,
            hint=hint,
            retryable=True,
        ) from exc

    _, dry_issues, dry_warnings = apply_in_memory(
        ctx.editing_service, document, normalized.plan
    )
    if dry_issues:
        raise AgentToolError(
            "shotsList 无法铺到时间线：" + "；".join(dry_issues[:6]),
            code="AGENT_SHOT_LIST_DRYRUN_FAILED",
            issues=dry_issues,
            hint=(
                "检查素材是否在线、源区间是否越界、轨道是否被锁、"
                "转场两端是否首尾相接；修正后重发清单。"
            ),
            retryable=True,
        )

    base_editing = document.meta.revision
    base_sequence = sequence.revision
    preview_only = bool(args.get("preview_only"))
    draft = ctx.require_draft() if not preview_only else ctx.draft
    payload = {
        **normalized.payload,
        "session_id": ctx.session.id,
        "project_id": ctx.project.id,
        "base": {
            "editing_revision": base_editing,
            "sequence_revision": base_sequence,
        },
        "draft_id": draft.draft_id if draft is not None else None,
    }
    human_summary = str(
        normalized.payload.get("human_summary")
        or f"{len(normalized.payload['items'])} 段，总时长 "
        f"{normalized.total_duration_ms / 1000:.1f}s"
    )
    _supersede_previous(ctx)
    artifact = ctx.store.create_artifact(
        ctx.db,
        session_id=ctx.session.id,
        project_id=ctx.project.id,
        kind="shot_list",
        status="draft" if preview_only else "issued",
        payload=payload,
        human_summary=human_summary,
        base_editing_revision=base_editing,
        base_sequence_revision=base_sequence,
        report={
            "dry_run": True,
            "valid": True,
            "warnings": dry_warnings,
        },
    )
    ctx.store.update_session_state(
        ctx.db,
        ctx.session,
        state_patch={
            "current_artifact_id": artifact.id,
            "current_artifact_kind": "shot_list",
            "shot_list_id": payload["shot_list_id"],
        },
    )
    return ok(
        "emit_shots_list",
        (
            "已产出 shotsList 预览（未执行）"
            if preview_only
            else f"shotsList 已校验并通过 dry-run：{len(payload['items'])} 段，"
            f"总时长 {normalized.total_duration_ms / 1000:.1f}s"
        ),
        {
            "artifact_id": artifact.id,
            "artifact_kind": "shot_list",
            "shot_list": payload,
            "shot_list_id": payload["shot_list_id"],
            "draft_id": draft.draft_id if draft is not None else None,
            "preview_only": preview_only,
            "total_duration_ms": normalized.total_duration_ms,
        },
        warnings=[*normalized.warnings, *dry_warnings],
        next_hint=(
            "等待用户确认后再开始剪辑"
            if preview_only
            else "把清单交给剪辑，严格按 apply_shots_list 执行"
        ),
    )


def _string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value if item]
    return []


def _time_range(value: Any) -> list[int] | None:
    if isinstance(value, dict):
        start = value.get("start_ms")
        end = value.get("end_ms")
    elif isinstance(value, (list, tuple)) and len(value) == 2:
        start, end = value
    else:
        return None
    try:
        start_ms = int(start or 0)
        end_ms = int(end or 0)
    except (TypeError, ValueError):
        return None
    if end_ms <= start_ms:
        return None
    return [start_ms, end_ms]


_EFFECT_ANIMATION_HINT = (
    "add_effect 目前只支持静态参数，例如 "
    '{"opacity":{"value":0.8}}，不支持 keyframes。'
    '做入场/出场动画请把 operation 改成 "animate"，只写 preset/in_ms；'
    "剪辑会根据对象类型选择文字动画或艺术字关键帧。"
)


def _validate_effect_instruction(
    ctx: AgentContext,
    *,
    item_ids: list[str],
    time_range: list[int] | None,
    params: dict[str, Any],
) -> None:
    """Reject add_effect params the document validator would reject.

    Emit-time validation keeps the director from producing an instruction the
    editor can only fail on. The common mistake is using effect keyframes for
    an entrance animation; only static effect params are supported.
    """

    effect_type = str(params.get("type") or "").strip()
    if not effect_type:
        raise AgentToolError(
            "add_effect 需要 type",
            code="AGENT_INSTRUCTION_INVALID",
            hint="先用 read_capabilities(stage=\"visual\") 查效果名",
            retryable=True,
        )
    raw_params = params.get("params")
    raw_params = raw_params if isinstance(raw_params, dict) else {}
    issues: list[str] = []
    parsed: dict[str, EffectParam] = {}
    for name, value in raw_params.items():
        if isinstance(value, dict):
            if "keyframes" in value or value.get("mode") == "keyframes":
                issues.append(
                    f"效果参数 {effect_type}.{name} 使用了 keyframes，"
                    "目前只支持静态 value"
                )
                continue
            try:
                parsed[name] = EffectParam(**value)
            except ValidationError:
                issues.append(
                    f"效果参数 {effect_type}.{name} 结构不合法，"
                    '应写成 {"value": ...}'
                )
        else:
            parsed[name] = EffectParam(value=value)

    sequence = ctx.current_sequence()
    targets: set[str] = set()
    if sequence is not None:
        for track in sequence.tracks:
            for item in track.items:
                selected = item.id in item_ids
                if not selected and time_range is not None:
                    selected = (
                        item.timeline_start_ms < time_range[1]
                        and item.timeline_start_ms + _item_duration(item)
                        > time_range[0]
                    )
                if selected:
                    targets.add(target_kind_for(track.type, item.kind))
    if not targets:
        targets.add("video")
    try:
        effect = EffectInstance(
            id="fx_0123456789ab",
            type=effect_type,
            params=parsed,
        )
    except ValidationError:
        raise AgentToolError(
            "add_effect 参数不可执行",
            code="AGENT_INSTRUCTION_INVALID",
            issues=issues,
            hint=_EFFECT_ANIMATION_HINT,
            retryable=True,
        ) from None
    for target in targets:
        issues.extend(
            validate_effect_instance(effect, target=target)
        )
    if issues:
        issues = list(dict.fromkeys(issues))
        raise AgentToolError(
            "instruction 的 add_effect 参数不可执行：" + "；".join(issues),
            code="AGENT_INSTRUCTION_INVALID",
            issues=issues,
            hint=_EFFECT_ANIMATION_HINT,
            retryable=True,
        )


def _normalize_instruction(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    """Validate one instruction item (also used for batch entries)."""

    document = ctx.current_document()
    sequence = ctx.current_sequence()
    operation = str(
        args.get("operation") or args.get("op") or args.get("name") or ""
    ).strip()
    operation = _OPERATION_ALIASES.get(operation, operation)
    spec = operation_registry.get(operation)
    if spec is None or spec.read_only:
        known = [
            entry.name
            for entry in operation_registry.list(read_only=False)
            if entry.stage
            and (ctx.stage in entry.stage or "first_cut" in entry.stage)
        ]
        raise AgentToolError(
            f"未知或只读操作：{operation or '<empty>'}",
            code="AGENT_OPERATION_NOT_FOUND",
            hint=(
                "先用 list_operations 查看可写操作；常用："
                "update_item / delete_item / add_text / add_effect / "
                "replace_clip_source。可用示例：" + ", ".join(known[:12])
            ),
            retryable=True,
        )

    raw_target = dict(args.get("target") or {})
    item_ids = _string_list(
        raw_target.get("item_ids")
        or raw_target.get("items")
        or args.get("item_ids")
    )
    track_ids = _string_list(
        raw_target.get("track_ids") or args.get("track_ids")
    )
    beat_ids = _string_list(
        raw_target.get("beat_ids") or args.get("beat_ids")
    )
    time_range = _time_range(
        raw_target.get("time_range")
        or raw_target.get("time_range_ms")
        or args.get("time_range")
    )
    if not item_ids and not time_range and not track_ids and not beat_ids:
        selection = dict(ctx.selection or {})
        item_ids = _string_list(selection.get("item_ids"))
        time_range = _time_range(
            selection.get("time_range") or selection.get("time_range_ms")
        )
        track_ids = _string_list(selection.get("track_ids"))
        beat_ids = _string_list(selection.get("beat_ids"))
    if (
        not item_ids
        and not time_range
        and not track_ids
        and not beat_ids
        and operation not in _TARGET_OPTIONAL_OPERATIONS
    ):
        raise AgentToolError(
            f"{operation} 缺少具体目标",
            code="AGENT_INSTRUCTION_TARGET_REQUIRED",
            hint=(
                "instruction 必须带具体 item_ids、time_range 或 track_ids。"
                "先 read_selection / read_timeline_summary / find_items "
                "把“这段 / 这个字幕”解析成 id；解析不了就 ask_user，不要猜。"
            ),
            retryable=True,
        )

    index = {}
    if sequence is not None:
        for track in sequence.tracks:
            for item in track.items:
                index[item.id] = (track, item)
    missing_items = [item_id for item_id in item_ids if item_id not in index]
    if missing_items:
        raise AgentToolError(
            f"指令目标片段不存在：{', '.join(missing_items[:5])}",
            code="AGENT_INSTRUCTION_TARGET_MISSING",
            hint="目标可能已被删除；重新读时间线，或 ask_user 确认",
            retryable=True,
        )
    track_index = {
        track.id: track for track in (sequence.tracks if sequence else [])
    }
    missing_tracks = [
        track_id for track_id in track_ids if track_id not in track_index
    ]
    if missing_tracks:
        raise AgentToolError(
            f"指令目标轨道不存在：{', '.join(missing_tracks[:5])}",
            code="AGENT_INSTRUCTION_TARGET_MISSING",
            retryable=True,
        )
    beat_index = {
        beat.id
        for storyboard in document.storyboards
        for beat in storyboard.beats
    }
    missing_beats = [
        beat_id for beat_id in beat_ids if beat_id not in beat_index
    ]
    if missing_beats:
        raise AgentToolError(
            f"指令目标 beat 不存在：{', '.join(missing_beats[:5])}",
            code="AGENT_INSTRUCTION_TARGET_MISSING",
            retryable=True,
        )
    if (
        time_range is not None
        and not item_ids
        and operation not in _TARGET_OPTIONAL_OPERATIONS
    ):
        intersects = [
            item.id
            for track in (sequence.tracks if sequence else [])
            if not track_ids or track.id in track_ids
            for item in track.items
            if item.timeline_start_ms < time_range[1]
            and item.timeline_start_ms + _item_duration(item) > time_range[0]
        ]
        if not intersects:
            raise AgentToolError(
                f"时间范围 {time_range[0]}–{time_range[1]}ms 内没有可操作片段",
                code="AGENT_INSTRUCTION_TARGET_MISSING",
                hint="重新 read_window 确认范围，或 ask_user",
                retryable=True,
            )

    params = args.get("params")
    if params is None:
        params = args.get("payload")
    if isinstance(params, str):
        try:
            params = json.loads(params)
        except ValueError:
            params = {}
    if not isinstance(params, dict):
        params = {}
    constraints = dict(args.get("constraints") or {})
    constraints.setdefault("preserve_other_items", True)
    constraints.setdefault("preserve_other_items_by_default", True)
    if operation == "add_effect":
        _validate_effect_instruction(
            ctx,
            item_ids=item_ids,
            time_range=time_range,
            params=params,
        )
    return {
        "operation": operation,
        "target": {
            **({"item_ids": item_ids} if item_ids else {}),
            **({"time_range": time_range} if time_range else {}),
            **({"track_ids": track_ids} if track_ids else {}),
            **({"beat_ids": beat_ids} if beat_ids else {}),
        },
        "params": params,
        "constraints": constraints,
        "expected_outcome": str(
            args.get("expected_outcome")
            or args.get("expected")
            or args.get("human_summary")
            or ""
        ),
        "goal": str(
            args.get("goal")
            or args.get("rationale")
            or operation
        ),
    }


def _emit_instruction(
    ctx: AgentContext, args: dict[str, Any]
) -> dict[str, Any]:
    document = ctx.current_document()
    sequence = ctx.current_sequence()
    raw_operations = args.get("operations")
    batch: list[dict[str, Any]] = []
    if isinstance(raw_operations, list) and raw_operations:
        for index, raw in enumerate(raw_operations, start=1):
            if not isinstance(raw, dict):
                raise AgentToolError(
                    f"operations[{index}] 必须是对象",
                    code="AGENT_INVALID_ARGUMENT",
                )
            batch.append(_normalize_instruction(ctx, raw))
        primary = batch[0]
        operation = primary["operation"]
        item_ids: list[str] = []
        track_ids: list[str] = []
        beat_ids: list[str] = []
        for entry in batch:
            target = entry["target"]
            item_ids.extend(target.get("item_ids") or [])
            track_ids.extend(target.get("track_ids") or [])
            beat_ids.extend(target.get("beat_ids") or [])
        item_ids = list(dict.fromkeys(item_ids))
        track_ids = list(dict.fromkeys(track_ids))
        beat_ids = list(dict.fromkeys(beat_ids))
        merged_target = {
            **({"item_ids": item_ids} if item_ids else {}),
            **({"track_ids": track_ids} if track_ids else {}),
            **({"beat_ids": beat_ids} if beat_ids else {}),
        }
        params = primary["params"]
        constraints = primary["constraints"]
    elif isinstance(raw_operations, list):
        raise AgentToolError(
            "operations 不能为空；单条修改直接用 operation/target/params",
            code="AGENT_INVALID_ARGUMENT",
            retryable=True,
        )
    else:
        normalized = _normalize_instruction(ctx, args)
        operation = normalized["operation"]
        merged_target = normalized["target"]
        params = normalized["params"]
        constraints = normalized["constraints"]

    preview_only = bool(args.get("preview_only"))
    draft = ctx.require_draft() if not preview_only else ctx.draft
    payload = {
        "kind": "instruction",
        "schema_version": "1.0",
        "instruction_id": f"ins_{_hex12()}",
        "session_id": ctx.session.id,
        "project_id": ctx.project.id,
        "sequence_id": sequence.id if sequence is not None else None,
        "base": {
            "editing_revision": document.meta.revision,
            "sequence_revision": (
                sequence.revision if sequence is not None else None
            ),
        },
        "goal": str(
            args.get("goal")
            or args.get("rationale")
            or (batch[0]["goal"] if batch else operation)
        ),
        "operation": operation,
        "target": merged_target,
        "params": params,
        "constraints": constraints,
        "expected_outcome": str(
            args.get("expected_outcome")
            or args.get("expected")
            or args.get("human_summary")
            or ""
        ),
        "human_summary": str(
            args.get("human_summary")
            or args.get("goal")
            or args.get("rationale")
            or (
                f"{len(batch)} 条指令"
                if batch
                else operation
            )
        ),
        "draft_id": draft.draft_id if draft is not None else None,
    }
    if batch:
        payload["operations"] = batch
    supersedes = args.get("supersedes_artifact_id")
    if supersedes:
        _supersede_artifact(ctx, str(supersedes), include_applied=True)
    _supersede_previous(ctx)
    artifact = ctx.store.create_artifact(
        ctx.db,
        session_id=ctx.session.id,
        project_id=ctx.project.id,
        kind="instruction",
        status="draft" if preview_only else "issued",
        payload=payload,
        human_summary=payload["human_summary"],
        base_editing_revision=document.meta.revision,
        base_sequence_revision=(
            sequence.revision if sequence is not None else None
        ),
    )
    ctx.store.update_session_state(
        ctx.db,
        ctx.session,
        state_patch={
            "current_artifact_id": artifact.id,
            "current_artifact_kind": "instruction",
            "instruction_id": payload["instruction_id"],
        },
    )
    label = f"{len(batch)} 条指令" if batch else operation
    return ok(
        "emit_instruction",
        (
            "已产出 instruction 预览（未执行）"
            if preview_only
            else f"instruction 已校验：{label}"
        ),
        {
            "artifact_id": artifact.id,
            "artifact_kind": "instruction",
            "instruction": payload,
            "instruction_id": payload["instruction_id"],
            "draft_id": draft.draft_id if draft is not None else None,
            "preview_only": preview_only,
        },
        next_hint=(
            "等待用户确认后再执行"
            if preview_only
            else "把 instruction 交给剪辑执行并读回验证"
        ),
    )


def _item_duration(item) -> int:
    from app.editing.schema import item_timeline_duration_ms

    return item_timeline_duration_ms(item)


def _hex12() -> str:
    import uuid

    return uuid.uuid4().hex[:12]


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
                    "storyboard_id": {
                        "type": "string",
                        "description": (
                            "修订已有故事板时传其 id；新建时不要传。"
                            "修订会保留未改动的 beat id 以便已落地片段继续对账。"
                        ),
                    },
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
            "emit_shots_list",
            "产出精确镜头表（shotsList）：每段素材、源出入点、顺序、可选转场；"
            "程序会做可用范围、时长、转场和 dry-run 校验。只在用户明确要求"
            "精确控制时使用。",
            {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "items": {
                        "type": "array",
                        "description": (
                            "按 order 排列的片段；每项包含 key/order/asset_id/"
                            "source_in_ms/source_out_ms/speed，可选 name/"
                            "transition_in/allow_reuse"
                        ),
                        "items": {"type": "object"},
                    },
                    "mode": {
                        "type": "string",
                        "enum": ["replace", "append"],
                    },
                    "preserve_item_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "allow_drop_user_items": {"type": "boolean"},
                    "target_duration_ms": {"type": "integer"},
                    "duration_tolerance_ms": {"type": "integer"},
                    "track_keys": {"type": "object"},
                    "notes": {"type": "string"},
                    "human_summary": {"type": "string"},
                    "preview_only": {"type": "boolean"},
                },
                "required": ["items"],
            },
            _emit_shots_list,
            category="emit",
        )
    )
    box.register(
        ToolSpec(
            "emit_instruction",
            "把用户的一次局部修改解析成具体操作：operation 来自操作目录，"
            "target 必须带 item_ids / time_range / track_ids，params 是该操作参数。"
            "一次要改多个对象时用 operations 数组，每项是 "
            "{operation,target,params,expected_outcome}。",
            {
                "type": "object",
                "properties": {
                    "goal": {"type": "string"},
                    "operation": {"type": "string"},
                    "operations": {
                        "type": "array",
                        "description": "批量指令；与顶层 operation/target/params 二选一",
                        "items": {"type": "object"},
                    },
                    "target": {
                        "type": "object",
                        "properties": {
                            "item_ids": {
                                "type": "array",
                                "items": {"type": "string"},
                            },
                            "time_range": {
                                "type": "array",
                                "items": {"type": "integer"},
                            },
                            "track_ids": {
                                "type": "array",
                                "items": {"type": "string"},
                            },
                            "beat_ids": {
                                "type": "array",
                                "items": {"type": "string"},
                            },
                        },
                    },
                    "params": {"type": "object"},
                    "constraints": {"type": "object"},
                    "expected_outcome": {"type": "string"},
                    "human_summary": {"type": "string"},
                    "supersedes_artifact_id": {"type": "string"},
                    "preview_only": {"type": "boolean"},
                },
            },
            _emit_instruction,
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