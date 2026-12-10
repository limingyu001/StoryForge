"""Acceptance checks for a brief-mode proposal.

These checks run after the atomic transaction has been applied (or against the
in-memory candidate) and compare the *actual* result with the brief. A hard
failure makes the caller undo the transaction; warnings never do.

Checks:

* ``beat_coverage`` — every beat has at least one clip in its compiled window;
* ``duration_within_tolerance`` — total duration against the brief target;
* ``must_keep_present`` / ``must_avoid_absent``;
* ``locked_media_used``;
* ``no_duplicate_segments`` (warning by default, hard when requested);
* ``user_edits_preserved``;
* ``linked_groups_intact``;
* ``render_supported``.

Design reference: ``docs/editing-agent-agentic-redesign.md`` §4.4.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.agents.editor.brief.compiler import CompiledProposal
from app.agents.editor.brief.contracts import EditProposal, StorylineBrief
from app.agents.editor.snapshot import (
    TimelineSnapshot,
    capture_snapshot,
    diff_snapshots,
)
from app.editing.effect_catalog import get_effect_spec
from app.editing.transition_catalog import get_spec as get_transition_spec

KNOWN_CHECKS = frozenset(
    {
        "beat_coverage",
        "duration_within_tolerance",
        "must_keep_present",
        "must_avoid_absent",
        "no_duplicate_segments",
        "locked_media_used",
        "user_edits_preserved",
        "linked_groups_intact",
        "render_supported",
    }
)


@dataclass
class AcceptanceResult:
    valid: bool
    issues: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    checks: list[dict[str, Any]] = field(default_factory=list)
    beat_coverage: dict[str, dict[str, Any]] = field(default_factory=dict)
    duration_delta_ms: int | None = None
    duplicate_segments: list[dict[str, Any]] = field(default_factory=list)
    must_keep_missing: list[str] = field(default_factory=list)
    must_avoid_present: list[str] = field(default_factory=list)
    deviations: list[dict[str, Any]] = field(default_factory=list)

    def payload(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "issues": list(self.issues),
            "warnings": list(self.warnings),
            "checks": list(self.checks),
            "beat_coverage": dict(self.beat_coverage),
            "duration_delta_ms": self.duration_delta_ms,
            "duplicate_segments": list(self.duplicate_segments),
            "must_keep_missing": list(self.must_keep_missing),
            "must_avoid_present": list(self.must_avoid_present),
            "deviations": list(self.deviations),
        }


def evaluate_acceptance(
    *,
    brief: StorylineBrief,
    proposal: EditProposal,
    compiled: CompiledProposal,
    before_document,
    after_document,
    sequence_id: str | None = None,
    strict_duplicates: bool = False,
    protect_user_edits: bool = True,
) -> AcceptanceResult:
    after = capture_snapshot(after_document, sequence_id)
    before = capture_snapshot(before_document, after.sequence_id)
    requested = {check.check for check in proposal.acceptance}
    for check in proposal.acceptance:
        if check.check not in KNOWN_CHECKS:
            # Unknown checks are reported, never silently ignored.
            requested.discard(check.check)

    result = AcceptanceResult(valid=True)
    unknown = sorted(
        {check.check for check in proposal.acceptance} - KNOWN_CHECKS
    )
    if unknown:
        result.warnings.append(
            "提案声明了未知验收项，已忽略：" + ", ".join(unknown)
        )

    _check_beat_coverage(brief, compiled, after, result)
    _check_duration(brief, proposal, after, result)
    _check_must_keep_avoid(brief, after_document, after, result)
    _check_locked_media(brief, after_document, after, result)
    _check_duplicates(
        after,
        result,
        hard="no_duplicate_segments" in requested or strict_duplicates,
    )
    if protect_user_edits:
        _check_user_edits(before, after, result)
    _check_linked_groups(after, result)
    _check_render_support(after_document, after, result)

    result.valid = not result.issues
    return result


# ---------------------------------------------------------------------------
# Individual checks
# ---------------------------------------------------------------------------


def _record(
    result: AcceptanceResult,
    check: str,
    ok: bool,
    detail: str = "",
) -> None:
    result.checks.append({"check": check, "ok": ok, "detail": detail})


def _check_beat_coverage(
    brief: StorylineBrief,
    compiled: CompiledProposal,
    after: TimelineSnapshot,
    result: AcceptanceResult,
) -> None:
    video_clips = [
        item
        for item in after.items
        if item.kind == "clip" and item.track_type == "video"
    ]
    all_ok = True
    checked = 0
    for act in brief.acts:
        for beat in act.beats:
            windows = compiled.beat_windows.get(beat.beat_id) or []
            # A revise brief edits an existing timeline; beats it does not
            # touch are not required to gain a new clip. A build brief must
            # cover every beat from scratch.
            if not windows and brief.scope == "revise":
                continue
            checked += 1
            covered = any(
                item.start_ms < window["end_ms"]
                and item.end_ms > window["start_ms"]
                for window in windows
                for item in video_clips
            )
            result.beat_coverage[beat.beat_id] = {
                "covered": bool(covered),
                "windows": list(windows),
            }
            if not windows:
                all_ok = False
                result.issues.append(
                    f"beat {beat.beat_id} 没有任何 add_clip 覆盖"
                )
            elif not covered:
                all_ok = False
                result.issues.append(
                    f"beat {beat.beat_id} 的窗口里没有视频片段"
                )
    _record(
        result,
        "beat_coverage",
        all_ok,
        f"{checked} 个 beat",
    )


def _check_duration(
    brief: StorylineBrief,
    proposal: EditProposal,
    after: TimelineSnapshot,
    result: AcceptanceResult,
) -> None:
    target: int | None = brief.total_duration_ms
    tolerance: int | None = None
    for check in proposal.acceptance:
        if check.check != "duration_within_tolerance":
            continue
        if check.target_ms is not None:
            target = check.target_ms
        if check.tolerance_ms is not None:
            tolerance = check.tolerance_ms
    if target is None:
        _record(result, "duration_within_tolerance", True, "未指定目标时长")
        return
    if tolerance is None:
        tolerance = max(2_000, int(target * 0.1))
    delta = after.duration_ms - target
    result.duration_delta_ms = delta
    ok = abs(delta) <= tolerance
    if not ok:
        result.issues.append(
            f"总时长 {after.duration_ms}ms 偏离目标 {target}ms "
            f"超过容差 {tolerance}ms"
        )
    _record(
        result,
        "duration_within_tolerance",
        ok,
        f"actual={after.duration_ms} target={target} tolerance={tolerance}",
    )


def _collect_tokens(brief: StorylineBrief, attribute: str) -> list[str]:
    tokens: list[str] = list(getattr(brief, attribute))
    for act in brief.acts:
        for beat in act.beats:
            tokens.extend(getattr(beat, attribute))
    seen: set[str] = set()
    unique: list[str] = []
    for token in tokens:
        text = str(token).strip()
        if text and text not in seen:
            seen.add(text)
            unique.append(text)
    return unique


def _asset_matches(asset, token: str) -> bool:
    needle = token.casefold()
    if token == asset.id:
        return True
    if asset.source.media_id and token == asset.source.media_id:
        return True
    library = asset.source.library
    if library is not None and library.asset_id == token:
        return True
    if needle and needle in asset.name.casefold():
        return True
    if any(str(tag).casefold() == needle for tag in asset.tags):
        return True
    return False


def _token_state(
    token: str, after_document, after: TimelineSnapshot
) -> dict[str, Any]:
    matched_assets = [
        asset
        for asset in after_document.assets.items
        if _asset_matches(asset, token)
    ]
    asset_ids = {asset.id for asset in matched_assets}
    present_items = [
        item for item in after.items if item.asset_id in asset_ids
    ]
    text_hits = [
        item
        for item in after.items
        if item.text_content and token.casefold() in item.text_content.casefold()
    ]
    resolved = bool(matched_assets or text_hits)
    return {
        "resolved": resolved,
        "present": bool(present_items or text_hits),
        "item_ids": [item.id for item in present_items]
        + [item.id for item in text_hits],
    }


def _check_must_keep_avoid(
    brief: StorylineBrief,
    after_document,
    after: TimelineSnapshot,
    result: AcceptanceResult,
) -> None:
    keep_ok = True
    for token in _collect_tokens(brief, "must_keep"):
        state = _token_state(token, after_document, after)
        if not state["resolved"]:
            result.warnings.append(f"无法解析 must_keep：{token}")
            continue
        if not state["present"]:
            keep_ok = False
            result.must_keep_missing.append(token)
            result.issues.append(f"must_keep 素材没有出现在时间线：{token}")
    _record(
        result,
        "must_keep_present",
        keep_ok,
        ", ".join(result.must_keep_missing),
    )

    avoid_ok = True
    for token in _collect_tokens(brief, "must_avoid"):
        state = _token_state(token, after_document, after)
        if not state["resolved"]:
            result.warnings.append(f"无法解析 must_avoid：{token}")
            continue
        if state["present"]:
            avoid_ok = False
            result.must_avoid_present.append(token)
            result.issues.append(f"must_avoid 素材出现在时间线：{token}")
    _record(
        result,
        "must_avoid_absent",
        avoid_ok,
        ", ".join(result.must_avoid_present),
    )


def _check_locked_media(
    brief: StorylineBrief,
    after_document,
    after: TimelineSnapshot,
    result: AcceptanceResult,
) -> None:
    locked: list[str] = []
    for act in brief.acts:
        for beat in act.beats:
            locked.extend(beat.locked_media_ids)
    seen: set[str] = set()
    ok = True
    for media_id in locked:
        if media_id in seen:
            continue
        seen.add(media_id)
        asset_ids = {
            asset.id
            for asset in after_document.assets.items
            if asset.source.media_id == media_id
        }
        present = any(item.asset_id in asset_ids for item in after.items)
        if not present:
            ok = False
            result.issues.append(f"锁定素材没有被使用：{media_id}")
    _record(result, "locked_media_used", ok, f"{len(seen)} 个锁定素材")


def _check_duplicates(
    after: TimelineSnapshot,
    result: AcceptanceResult,
    *,
    hard: bool,
) -> None:
    by_asset: dict[str, list] = {}
    for item in after.items:
        if item.kind != "clip" or item.track_type != "video":
            continue
        if item.asset_id is None or item.source_in_ms is None:
            continue
        by_asset.setdefault(item.asset_id, []).append(item)
    duplicates: list[dict[str, Any]] = []
    for asset_id, items in by_asset.items():
        ordered = sorted(items, key=lambda item: item.source_in_ms)
        for index, left in enumerate(ordered):
            for right in ordered[index + 1 :]:
                if right.source_in_ms >= left.source_out_ms:
                    break
                overlap = min(left.source_out_ms, right.source_out_ms) - max(
                    left.source_in_ms, right.source_in_ms
                )
                shorter = min(
                    left.source_out_ms - left.source_in_ms,
                    right.source_out_ms - right.source_in_ms,
                )
                if overlap <= 0 or shorter <= 0 or overlap / shorter < 0.8:
                    # Small shared context is normal; only near-identical
                    # reuse is treated as a duplicate.
                    continue
                duplicates.append(
                    {
                        "asset_id": asset_id,
                        "item_ids": [left.id, right.id],
                        "ranges": [
                            [left.source_in_ms, left.source_out_ms],
                            [right.source_in_ms, right.source_out_ms],
                        ],
                    }
                )
    result.duplicate_segments = duplicates
    if duplicates:
        message = f"检测到 {len(duplicates)} 组重复素材区间"
        if hard:
            result.issues.append(message)
        else:
            result.warnings.append(message)
    _record(
        result,
        "no_duplicate_segments",
        not duplicates or not hard,
        f"{len(duplicates)} 组",
    )


def _check_user_edits(
    before: TimelineSnapshot,
    after: TimelineSnapshot,
    result: AcceptanceResult,
) -> None:
    diff = diff_snapshots(before, after)
    deleted_user = [
        item_id
        for item_id in diff.deleted_item_ids
        if (before.item(item_id) is not None and before.item(item_id).user_edited)
    ]
    overwritten = diff.overwritten_user_item_ids
    ok = not overwritten and not deleted_user
    if overwritten:
        result.issues.append(
            "覆盖了用户修改的片段：" + ", ".join(overwritten)
        )
    if deleted_user:
        result.issues.append(
            "删除了用户创建的片段：" + ", ".join(deleted_user)
        )
    _record(result, "user_edits_preserved", ok)


def _check_linked_groups(
    after: TimelineSnapshot, result: AcceptanceResult
) -> None:
    items = {item.id: item for item in after.items}
    issues: list[str] = []
    for group in after.linked_groups:
        members = [items.get(item_id) for item_id in group.item_ids]
        if any(member is None for member in members):
            issues.append(f"联动组 {group.id} 引用了不存在的片段")
            continue
        if len(members) != 2:
            issues.append(f"联动组 {group.id} 不是两人组")
            continue
        types = sorted(
            member.track_type for member in members if member is not None
        )
        if types != ["audio", "video"]:
            issues.append(f"联动组 {group.id} 不是一视频一音频")
    result.issues.extend(issues)
    _record(result, "linked_groups_intact", not issues)


def _check_render_support(
    after_document,
    after: TimelineSnapshot,
    result: AcceptanceResult,
) -> None:
    issues: list[str] = []
    sequence = after_document.sequences[0] if after_document.sequences else None
    if sequence is not None:
        for transition in sequence.transitions:
            if get_transition_spec(transition.type) is None:
                issues.append(f"渲染器不支持转场：{transition.type}")
    for track in sequence.tracks if sequence is not None else []:
        for item in track.items:
            for effect in getattr(item, "effects", []):
                if get_effect_spec(effect.type) is None:
                    issues.append(f"渲染器不支持效果：{effect.type}")
    result.issues.extend(issues)
    _record(result, "render_supported", not issues)


__all__ = [
    "AcceptanceResult",
    "KNOWN_CHECKS",
    "evaluate_acceptance",
]