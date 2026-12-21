"""Authoritative validation shared by the turn orchestrator and editor tools.

The workbench-facing read tools used to report only structural validity.  An
S1 draft could therefore look "valid" to the model while the orchestrator
would reject it for a beat outside its hard range or insufficient V1
coverage.  Keep the real stage rules here so tool feedback and checkpoint
validation cannot drift apart.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from app.agent.tools import AgentContext
from app.editing.gaps import DEFAULT_COVERAGE_RATIO, analyze_gaps
from app.editing.schema import item_timeline_end_ms, sequence_duration_ms
from app.editing.validation import collect_warnings, validate_document


def timeline_state_fingerprint(sequence) -> str:
    """Stable identity of timeline content, excluding bookkeeping fields."""

    if sequence is None:
        return ""
    tracks = []
    for track in sequence.tracks:
        items = []
        for item in track.items:
            raw = item.model_dump(mode="json")
            for key in ("created_at", "updated_at", "provenance"):
                raw.pop(key, None)
            items.append(raw)
        tracks.append(
            {
                "id": track.id,
                "type": track.type,
                "state": track.state.model_dump(mode="json"),
                "items": items,
            }
        )
    payload = {"sequence_id": sequence.id, "tracks": tracks}
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:20]


def first_cut_feedback(ctx: AgentContext, storyboard_id: str) -> dict[str, Any]:
    """Compact authoritative S1 state attached to every draft write."""

    checked = validate_first_cut(ctx, storyboard_id)
    issues = list(checked.get("issues") or [])
    metrics = dict(checked.get("metrics") or {})
    return {
        "valid": not issues,
        "hard_issue_count": len(issues),
        "hard_defect_score": int(metrics.get("hard_defect_score") or 0),
        "issues": issues[:12],
        "metrics": metrics,
    }


def validate_first_cut(ctx: AgentContext, storyboard_id: str) -> dict[str, Any]:
    """Return the same issues/warnings/reconcile used before S1 commit."""

    document = ctx.current_document()
    sequence = ctx.current_sequence()
    issues: list[str] = []
    warnings: list[str] = []
    reconcile: dict[str, Any] = {}
    metrics: dict[str, Any] = {
        "hard_defect_score": 0,
    }
    try:
        warnings.extend(
            validate_document(
                document,
                storage=ctx.editing_service.storage,
                expected_project_id=ctx.project.id,
            )
        )
    except Exception as exc:
        issues.extend(list(getattr(exc, "issues", [str(exc)])))
    extras = collect_warnings(
        document, storage=ctx.editing_service.storage
    )
    warnings.extend(item for item in extras if item not in warnings)
    structural_issue_count = len(issues)
    storyboard = next(
        (item for item in document.storyboards if item.id == storyboard_id),
        None,
    )
    if storyboard is None or sequence is None:
        issues.append("故事板或序列不存在")
        metrics["hard_defect_score"] = len(issues) * 1_000_000
        return {
            "issues": issues,
            "warnings": warnings,
            "reconcile": reconcile,
            "metrics": metrics,
        }

    reconcile = (
        ctx.editing_service._reconcile_beats(sequence, storyboard)
        if storyboard.mode == "beats"
        else ctx.editing_service._reconcile_shots(sequence, storyboard)
    )
    reconcile = dict(reconcile)
    reconcile["total_duration_ms"] = sequence_duration_ms(sequence)
    reconcile["target_range_ms"] = list(storyboard.duration_range_ms)
    video_end = max(
        (
            item_timeline_end_ms(item)
            for track in sequence.tracks
            if track.type == "video"
            for item in track.items
            if item.kind == "clip" and item.enabled
        ),
        default=0,
    )
    video_target = int(storyboard.target_duration_ms or 0)
    coverage_min_ms = int(
        video_target * DEFAULT_COVERAGE_RATIO + 0.999999
    )
    reconcile["video_end_ms"] = video_end
    reconcile["video_target_ms"] = video_target
    reconcile["video_min_end_ms"] = coverage_min_ms
    reconcile["video_coverage_ok"] = (
        video_target <= 0 or video_end >= coverage_min_ms
    )
    coverage_shortfall_ms = max(0, coverage_min_ms - video_end)
    if not reconcile["video_coverage_ok"]:
        issues.append(
            f"V1 视频内容只到 {video_end}ms，故事板目标 "
            f"{video_target}ms；请补足画面，不能用 BGM 单独撑时长"
        )
    video_intervals = [
        (item.timeline_start_ms, item_timeline_end_ms(item))
        for track in sequence.tracks
        if track.type == "video"
        for item in track.items
        if item.kind == "clip" and item.enabled
    ]
    gap_analysis = analyze_gaps(
        video_intervals,
        target_ms=video_target,
        min_gap_ms=100,
        coverage_ratio=DEFAULT_COVERAGE_RATIO,
    )
    blocking_gaps = [
        gap
        for gap in gap_analysis["gaps"]
        if gap.get("kind") in {"lead", "internal"}
    ]
    internal_gap_ms = sum(
        int(gap.get("duration_ms") or 0) for gap in blocking_gaps
    )
    for gap in blocking_gaps:
        position = "开头" if gap.get("kind") == "lead" else "内部"
        issues.append(
            f"V1 {position}在 {gap['start_ms']}–{gap['end_ms']}ms "
            "存在空洞，请补齐或前移后续片段"
        )
    reconcile["blocking_gaps"] = blocking_gaps
    reconcile["internal_gap_ms"] = internal_gap_ms
    landed = 0
    missing_beats = 0
    beat_range_excess_ms = 0
    for beat in reconcile.get("beats") or []:
        beat_id = beat.get("beat_id")
        if beat.get("missing") or beat.get("status") == "missing":
            issues.append(f"beat {beat_id} 没有落地")
            missing_beats += 1
            continue
        landed += 1
        low, high = (beat.get("range_ms") or [0, 0])[:2]
        duration = int(beat.get("actual_duration_ms") or 0)
        if duration < low or duration > high:
            beat_range_excess_ms += (
                low - duration if duration < low else duration - high
            )
            issues.append(
                f"beat {beat_id} 时长 {duration}ms "
                f"不在硬范围 [{low}, {high}] 内"
            )
    reconcile["landed_beats"] = landed
    orphans = list(reconcile.get("orphan_item_ids") or [])
    if orphans:
        issues.append(
            "存在不属于当前故事板的旧片段："
            + "、".join(orphans[:8])
            + "；故事板修订后请先删除旧 beat 的片段再重建"
        )
    total = reconcile["total_duration_ms"]
    low, high = (storyboard.duration_range_ms + [0, 0])[:2]
    tolerance = max(1000, int(storyboard.target_duration_ms * 0.02))
    total_range_excess_ms = 0
    if total < low - tolerance or total > high + tolerance:
        total_range_excess_ms = (
            low - tolerance - total
            if total < low - tolerance
            else total - high - tolerance
        )
        issues.append(
            f"总时长 {total}ms 超出故事板范围 "
            f"[{low}, {high}]（容差 {tolerance}ms）"
        )
    hard_defect_score = (
        coverage_shortfall_ms
        + internal_gap_ms
        + beat_range_excess_ms
        + total_range_excess_ms
        + missing_beats * 1_000_000
        + len(orphans) * 1_000_000
        + structural_issue_count * 1_000_000
    )
    metrics = {
        "hard_defect_score": hard_defect_score,
        "coverage_shortfall_ms": coverage_shortfall_ms,
        "beat_range_excess_ms": beat_range_excess_ms,
        "internal_gap_ms": internal_gap_ms,
        "total_range_excess_ms": total_range_excess_ms,
        "missing_beats": missing_beats,
        "orphan_items": len(orphans),
        "video_end_ms": video_end,
        "coverage_min_ms": coverage_min_ms,
    }
    reconcile["metrics"] = metrics
    reconcile["issues"] = list(issues)
    reconcile["warnings"] = list(warnings)
    return {
        "issues": issues,
        "warnings": warnings,
        "reconcile": reconcile,
        "metrics": metrics,
    }
