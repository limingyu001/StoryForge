"""Deterministic repair planning for the S1 beat rough cut.

The LLM chooses which clip serves each beat.  This module handles the part
that is pure arithmetic and should never be guessed by a language model:
allocating durations inside hard beat/coverage bounds and laying the selected
clips end to end.  It only produces ``update_item`` operations; applying them
is left to the caller's draft transaction.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.editing.core import asset_duration_ms
from app.editing.gaps import DEFAULT_COVERAGE_RATIO
from app.editing.schema import (
    ClipItem,
    EditingDocument,
    EditingSequence,
    EditingTrack,
    Storyboard,
    item_timeline_duration_ms,
)
from app.schemas.editing import TransactionOperation


@dataclass
class _ClipSlot:
    item: ClipItem
    current_ms: int
    minimum_ms: int
    maximum_ms: int
    target_ms: int = 0
    target_start_ms: int = 0
    target_out_ms: int = 0


@dataclass
class _BeatSlot:
    beat_id: str
    clips: list[_ClipSlot]
    allowed_low_ms: int = 0
    allowed_high_ms: int = 0


def _failure(code: str, message: str) -> dict[str, Any]:
    return {
        "feasible": False,
        "code": code,
        "message": message,
        "operations": [],
        "changes": [],
    }


def plan_first_cut_repair(
    document: EditingDocument,
    sequence: EditingSequence,
    storyboard: Storyboard,
) -> dict[str, Any]:
    """Compute a contiguous V1/A1 layout from the clips already selected.

    The planner preserves every selected clip and its source in-point.  It
    only adjusts ``timeline_start_ms`` and ``source_out_ms`` inside asset and
    beat bounds.  If the current selections cannot satisfy all hard rules, it
    returns an explicit infeasible result instead of making partial edits.
    """

    if storyboard.mode != "beats" or not storyboard.beats:
        return _failure(
            "not_applicable", "自动排程只适用于 beats 故事板。"
        )
    if sequence.locked:
        return _failure("sequence_locked", "时间线已锁定，无法自动排程。")
    target_ms = int(storyboard.target_duration_ms or 0)
    if target_ms <= 0:
        return _failure(
            "missing_target", "故事板缺少 target_duration_ms，无法计算最低覆盖。"
        )

    candidates_by_track: dict[str, list[tuple[EditingTrack, Any]]] = {}
    for track in sequence.tracks:
        if track.type != "video":
            continue
        for item in track.items:
            if item.kind != "clip":
                continue
            if getattr(item, "beat_id", None) is None:
                # S1 should only contain clips that belong to the storyboard.
                # Touching an unclassified clip would be a destructive guess.
                return _failure(
                    "unclassified_video",
                    f"视频轨 {track.name} 含未绑定 beat 的片段 {item.id}，"
                    "请先由模型归属或清理后再自动排程。",
                )
            candidates_by_track.setdefault(track.id, []).append((track, item))

    tracks_used = len(candidates_by_track)
    if tracks_used == 0:
        return _failure("no_video_clips", "还没有可排程的视频片段。")
    if tracks_used > 1:
        return _failure(
            "multiple_video_tracks",
            "S1 自动排程只处理单一视频主轨；当前片段分布在多条视频轨。",
        )
    entries = next(iter(candidates_by_track.values()))
    if any(entry[0].state.locked for entry in entries):
        return _failure("track_locked", "主视频轨已锁定，无法自动排程。")

    assets = {asset.id: asset for asset in document.assets.items}
    groups = {
        group.id: group for group in sequence.linked_groups
    }
    located = {
        item.id: (track, item)
        for track in sequence.tracks
        for item in track.items
    }
    grouped: dict[str, list[tuple[EditingTrack, ClipItem]]] = {
        beat.id: [] for beat in storyboard.beats
    }
    for track, item in entries:
        if not isinstance(item, ClipItem):
            return _failure("unsupported_item", f"片段 {item.id} 不是视频 clip。")
        beat_id = item.beat_id
        if beat_id not in grouped:
            return _failure(
                "orphan_clip",
                f"片段 {item.id} 属于当前故事板之外的 beat {beat_id}，"
                "请先清理旧片段。",
            )
        if (
            item.provenance.created_by == "user"
            or item.provenance.updated_by == "user"
        ):
            return _failure(
                "user_owned_clip",
                f"片段 {item.id} 是用户手动编辑的，自动排程不会覆盖它。",
            )
        if not item.enabled:
            return _failure(
                "disabled_clip",
                f"片段 {item.id} 已禁用，自动排程不会自行重新启用它。",
            )
        grouped[beat_id].append((track, item))

    beat_slots: list[_BeatSlot] = []
    partner_targets: dict[str, ClipItem] = {}
    for beat in sorted(storyboard.beats, key=lambda value: value.order):
        low, high = (list(beat.duration_range_ms) + [0, 0])[:2]
        if low <= 0 or high < low:
            return _failure("invalid_beat_range", f"beat {beat.id} 时长范围非法。")
        selected = sorted(
            grouped.get(beat.id, []),
            key=lambda entry: (entry[1].timeline_start_ms, entry[1].id),
        )
        if not selected:
            return _failure(
                "missing_beat",
                f"beat {beat.id} 还没有选择视频片段，程序不能替模型决定素材。",
            )
        clip_slots: list[_ClipSlot] = []
        for track, clip in selected:
            if clip.speed != 1.0 or clip.speed_curve is not None:
                return _failure(
                    "unsupported_speed",
                    f"片段 {clip.id} 使用了变速，S1 自动排程只处理 1 倍速片段。",
                )
            asset = assets.get(clip.source.asset_id)
            known_duration = asset_duration_ms(asset) if asset is not None else None
            current = item_timeline_duration_ms(clip)
            if asset is not None and asset.type == "image":
                # Still images have no intrinsic duration; they can be shown
                # for any length, so the beat's upper range is a safe cap.
                maximum = max(current, high)
            else:
                if asset is None or asset.type != "video" or known_duration is None:
                    return _failure(
                        "unknown_asset_duration",
                        f"片段 {clip.id} 的素材时长未知，无法安全计算可延长范围。",
                    )
                maximum = known_duration - clip.source.in_ms
                if maximum <= 0 or current > maximum:
                    return _failure(
                        "invalid_source_range",
                        f"片段 {clip.id} 的素材区间超出素材范围，需先修复素材出点。",
                    )
            slot = _ClipSlot(
                item=clip,
                current_ms=current,
                minimum_ms=1,
                maximum_ms=maximum,
            )
            clip_slots.append(slot)

            # Validate linked A/V partners up front and record the exact
            # source/timeline delta they will receive with their video item.
            if clip.linked_group_id is not None:
                group = groups.get(clip.linked_group_id)
                if group is None or len(group.item_ids) != 2:
                    return _failure(
                        "invalid_linked_group",
                        f"片段 {clip.id} 的联动组不完整，无法同步排程。",
                    )
                other_id = next(
                    (value for value in group.item_ids if value != clip.id),
                    None,
                )
                partner_entry = located.get(other_id or "")
                if partner_entry is None:
                    return _failure(
                        "invalid_linked_group",
                        f"片段 {clip.id} 的联动伙伴不存在。",
                    )
                partner_track, partner = partner_entry
                if (
                    partner_track.type != "audio"
                    or not isinstance(partner, ClipItem)
                    or partner.source.asset_id != clip.source.asset_id
                    or partner.source.in_ms != clip.source.in_ms
                    or partner.source.out_ms != clip.source.out_ms
                    or partner.timeline_start_ms != clip.timeline_start_ms
                    or partner.speed != clip.speed
                    or partner.speed_curve != clip.speed_curve
                ):
                    return _failure(
                        "linked_partner_drift",
                        f"片段 {clip.id} 与联动音频当前未同步，"
                        "无法在 S1 自动修复中安全覆盖。",
                    )
                if partner_track.state.locked:
                    return _failure(
                        "track_locked",
                        f"联动音频轨 {partner_track.name} 已锁定。",
                    )
                partner_targets[clip.id] = partner

        minimum_sum = sum(slot.minimum_ms for slot in clip_slots)
        maximum_sum = sum(slot.maximum_ms for slot in clip_slots)
        allowed_low = max(low, minimum_sum)
        allowed_high = min(high, maximum_sum)
        if allowed_low > allowed_high:
            return _failure(
                "beat_infeasible",
                f"beat {beat.id} 可用素材时长无法落在硬范围 [{low}, {high}] 内。",
            )
        beat_slots.append(
            _BeatSlot(
                beat_id=beat.id,
                clips=clip_slots,
                allowed_low_ms=allowed_low,
                allowed_high_ms=allowed_high,
            )
        )

    coverage_min_ms = int(
        target_ms * DEFAULT_COVERAGE_RATIO + 0.999999
    )
    total_low, total_high = (list(storyboard.duration_range_ms) + [0, 0])[:2]
    tolerance = max(1000, int(target_ms * 0.02))
    required_low = max(
        0,
        total_low - tolerance,
        coverage_min_ms,
        sum(beat.allowed_low_ms for beat in beat_slots),
    )
    required_high = min(
        total_high + tolerance,
        sum(beat.allowed_high_ms for beat in beat_slots),
    )
    if required_low > required_high:
        return _failure(
            "constraints_infeasible",
            "当前所选素材无法同时满足 S1 硬约束：可形成的总时长范围 "
            f"[{required_low}, {required_high}]ms 与最低覆盖/故事板范围冲突。"
            "请换更长的素材，或调整故事板目标与 beat 范围。",
        )

    # Clipping every beat into its own range is the minimum local correction.
    # Only move durations further when that clamped total misses the global
    # coverage or storyboard interval.
    base_values = [
        max(
            beat.allowed_low_ms,
            min(
                beat.allowed_high_ms,
                sum(clip.current_ms for clip in beat.clips),
            ),
        )
        for beat in beat_slots
    ]
    desired_total = max(required_low, min(required_high, sum(base_values)))
    # Apply the global delta to the already clamped baseline, so only the
    # minimum number of beats move beyond their local hard-range correction.
    allocated = list(base_values)
    delta = desired_total - sum(allocated)
    if delta > 0:
        for index, beat in enumerate(beat_slots):
            room = beat.allowed_high_ms - allocated[index]
            take = min(room, delta)
            allocated[index] += take
            delta -= take
            if delta == 0:
                break
    elif delta < 0:
        needed = -delta
        for index, beat in enumerate(beat_slots):
            room = allocated[index] - beat.allowed_low_ms
            take = min(room, needed)
            allocated[index] -= take
            needed -= take
            if needed == 0:
                delta = 0
                break
    if delta != 0:
        return _failure("allocation_failed", "无法在 beat 硬范围内分配总时长。")

    cursor_ms = 0
    for beat, beat_duration in zip(beat_slots, allocated):
        # Put the minimum (clamped current) duration into each clip first.
        clip_baseline = [
            max(slot.minimum_ms, min(slot.maximum_ms, slot.current_ms))
            for slot in beat.clips
        ]
        clip_values = list(clip_baseline)
        clip_delta = beat_duration - sum(clip_values)
        if clip_delta > 0:
            for index, slot in enumerate(beat.clips):
                room = slot.maximum_ms - clip_values[index]
                take = min(room, clip_delta)
                clip_values[index] += take
                clip_delta -= take
                if clip_delta == 0:
                    break
        elif clip_delta < 0:
            needed = -clip_delta
            for index, slot in enumerate(beat.clips):
                room = clip_values[index] - slot.minimum_ms
                take = min(room, needed)
                clip_values[index] -= take
                needed -= take
                if needed == 0:
                    clip_delta = 0
                    break
        if clip_delta != 0:
            return _failure(
                "allocation_failed", f"beat {beat.beat_id} 内无法分配片段时长。"
            )
        for slot, clip_duration in zip(beat.clips, clip_values):
            slot.target_ms = clip_duration
            slot.target_start_ms = cursor_ms
            slot.target_out_ms = slot.item.source.in_ms + clip_duration
            cursor_ms += clip_duration

    operations: list[TransactionOperation] = []
    changes: list[dict[str, Any]] = []
    for beat in beat_slots:
        for slot in beat.clips:
            clip = slot.item
            payload: dict[str, Any] = {"linked": False}
            change: dict[str, Any] = {
                "item_id": clip.id,
                "beat_id": beat.beat_id,
                "old_start_ms": clip.timeline_start_ms,
                "new_start_ms": slot.target_start_ms,
                "old_source_out_ms": clip.source.out_ms,
                "new_source_out_ms": slot.target_out_ms,
                "timeline_duration_ms": slot.target_ms,
            }
            if slot.target_start_ms != clip.timeline_start_ms:
                payload["timeline_start_ms"] = slot.target_start_ms
            if slot.target_out_ms != clip.source.out_ms:
                payload["source_out_ms"] = slot.target_out_ms
            if len(payload) > 1:
                operations.append(
                    TransactionOperation(
                        op="update_item", item_id=clip.id, payload=payload
                    )
                )
                changes.append(change)

            if clip.linked_group_id is None:
                continue
            partner = partner_targets[clip.id]
            partner_start = partner.timeline_start_ms + (
                slot.target_start_ms - clip.timeline_start_ms
            )
            partner_out = partner.source.out_ms + (
                slot.target_out_ms - clip.source.out_ms
            )
            partner_payload: dict[str, Any] = {"linked": False}
            if partner_start != partner.timeline_start_ms:
                partner_payload["timeline_start_ms"] = partner_start
            if partner_out != partner.source.out_ms:
                partner_payload["source_out_ms"] = partner_out
            if len(partner_payload) > 1:
                operations.append(
                    TransactionOperation(
                        op="update_item",
                        item_id=partner.id,
                        payload=partner_payload,
                    )
                )
                changes.append(
                    {
                        "item_id": partner.id,
                        "beat_id": beat.beat_id,
                        "role": "linked_audio",
                        "old_start_ms": partner.timeline_start_ms,
                        "new_start_ms": partner_start,
                        "old_source_out_ms": partner.source.out_ms,
                        "new_source_out_ms": partner_out,
                        "timeline_duration_ms": partner_out
                        - partner.source.in_ms,
                    }
                )

    return {
        "feasible": True,
        "operations": operations,
        "changes": changes,
        "before": {
            "total_duration_ms": sum(
                slot.current_ms
                for beat in beat_slots
                for slot in beat.clips
            ),
            "beat_durations_ms": {
                beat.beat_id: sum(slot.current_ms for slot in beat.clips)
                for beat in beat_slots
            },
        },
        "after": {
            "total_duration_ms": cursor_ms,
            "coverage_min_ms": coverage_min_ms,
            "beat_durations_ms": {
                beat.beat_id: sum(slot.target_ms for slot in beat.clips)
                for beat in beat_slots
            },
        },
    }
