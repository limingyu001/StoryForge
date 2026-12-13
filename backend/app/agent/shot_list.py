"""ShotsList normalization, validation and compilation.

A shotsList is a one-shot execution contract: the director names every asset and
source in/out point, and the editor applies it verbatim. Unlike a beat
storyboard, the editor may not choose material, change in/out points or reorder
items; the only program-side accommodation is frame alignment.

This module is deliberately independent from the tool layer. It turns the
model's loose JSON into a canonical payload, validates it against the current
document (assets, durations, transitions, total duration), compiles the payload
into a :class:`PlanApplyRequest` for the draft applier, and compares the applied
timeline with the contract.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from app.editing.ids import new_id
from app.editing.schema import (
    EditingAsset,
    EditingDocument,
    EditingSequence,
    item_timeline_duration_ms,
    item_timeline_end_ms,
)
from app.editing.transition_catalog import get_spec as get_transition_spec
from app.schemas.plan import (
    PlanApplyRequest,
    PlanClipSpec,
    PlanDirectorBinding,
    PlanLinkedGroupSpec,
    PlanTrackSpec,
    PlanTransitionSpec,
)

MAX_SHOT_LIST_ITEMS = 200
DEFAULT_TRACK_KEYS = {"video": "V1", "audio": "A1"}


class ShotListError(Exception):
    """One or more structural problems make the shot list unusable."""

    def __init__(self, issues: Iterable[str]) -> None:
        self.issues = [str(issue) for issue in issues]
        super().__init__("；".join(self.issues))


@dataclass
class ShotListCompileResult:
    payload: dict[str, Any]
    plan: PlanApplyRequest
    issues: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    total_duration_ms: int = 0
    target_duration_ms: int = 0
    duration_tolerance_ms: int = 0


def _int(value: Any, default: int | None = None) -> int | None:
    if value is None or value == "":
        return default
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return default


def _float(value: Any, default: float = 1.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def asset_duration_ms(asset: EditingAsset) -> int | None:
    if asset.analysis.duration_ms is not None:
        return asset.analysis.duration_ms
    if asset.source.probe is not None:
        return asset.source.probe.duration_ms
    return None


def asset_has_audio(asset: EditingAsset) -> bool:
    if asset.type != "video":
        return False
    if asset.source.probe is not None and asset.source.probe.has_audio is False:
        return False
    # Unknown metadata is treated as "has audio": the draft applier already
    # warns and skips the linked audio when the probe says otherwise.
    return True


def _align_ms(value: int, fps: int | None) -> int:
    if not fps or fps <= 0:
        return int(value)
    frame_ms = 1000.0 / fps
    return int(round(value / frame_ms) * frame_ms + 0.5)


def _normalize_transition(raw: Any, *, order: int) -> dict[str, Any] | None:
    if raw is None:
        return None
    if isinstance(raw, str):
        raw = {"type": raw}
    if not isinstance(raw, dict):
        raise ShotListError([f"第 {order} 段的 transition_in 必须是对象"])
    transition_type = str(
        raw.get("type") or raw.get("transition_type") or ""
    ).strip()
    transition_type = {
        "dissolve": "cross_dissolve",
        "crossfade": "cross_dissolve",
        "fade": "cross_dissolve",
        "audio_fade": "audio_crossfade",
    }.get(transition_type, transition_type)
    if not transition_type:
        raise ShotListError([f"第 {order} 段的 transition_in 缺少 type"])
    spec = get_transition_spec(transition_type)
    if spec is None:
        known = sorted(
            name
            for name in ("cross_dissolve", "slide", "wipe", "zoom_dissolve")
        )
        raise ShotListError(
            [f"第 {order} 段转场类型不存在：{transition_type}；可用：{', '.join(known)}"]
        )
    duration = _int(raw.get("duration_ms"), spec["default_duration_ms"])
    return {
        "type": transition_type,
        "duration_ms": int(duration or spec["default_duration_ms"]),
        "alignment": str(raw.get("alignment") or spec["default_alignment"]),
        "params": dict(raw.get("params") or {}),
    }


def normalize_shot_list(
    raw: dict[str, Any],
    *,
    document: EditingDocument,
    sequence: EditingSequence,
    usable_ranges: dict[str, list[tuple[int, int]]] | None = None,
    allow_drop_user_items: bool = False,
) -> ShotListCompileResult:
    """Build the canonical payload and compile it to a plan request.

    Structural problems raise :class:`ShotListError`; soft problems are
    returned in ``warnings``. The returned plan is *not* applied.
    """

    issues: list[str] = []
    warnings: list[str] = []

    raw_items = (
        raw.get("items")
        if isinstance(raw.get("items"), list)
        else raw.get("clips")
        if isinstance(raw.get("clips"), list)
        else raw.get("shots")
        if isinstance(raw.get("shots"), list)
        else None
    )
    if not isinstance(raw_items, list) or not raw_items:
        raise ShotListError(["shotsList 至少需要 1 个 item"])
    if len(raw_items) > MAX_SHOT_LIST_ITEMS:
        raise ShotListError(
            [f"shotsList 最多 {MAX_SHOT_LIST_ITEMS} 个 item，当前 {len(raw_items)} 个"]
        )

    assets = {asset.id: asset for asset in document.assets.items}
    sequence_id = sequence.id
    fps = sequence.format.fps

    items: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for index, raw_item in enumerate(raw_items, start=1):
        if not isinstance(raw_item, dict):
            issues.append(f"第 {index} 个 item 必须是对象")
            continue
        order = _int(raw_item.get("order"), index) or index
        key = str(raw_item.get("key") or raw_item.get("local_id") or f"s{index}")
        if key in seen_keys:
            issues.append(f"item key 重复：{key}")
        seen_keys.add(key)
        asset_id = str(
            raw_item.get("asset_id")
            or raw_item.get("media_id")
            or raw_item.get("asset")
            or ""
        ).strip()
        source_in = _int(
            raw_item.get("source_in_ms")
            if raw_item.get("source_in_ms") is not None
            else raw_item.get("in_ms")
            if raw_item.get("in_ms") is not None
            else raw_item.get("start_ms"),
            0,
        )
        source_out = _int(
            raw_item.get("source_out_ms")
            if raw_item.get("source_out_ms") is not None
            else raw_item.get("out_ms")
            if raw_item.get("out_ms") is not None
            else raw_item.get("end_ms")
        )
        speed = _float(raw_item.get("speed"), 1.0)
        transition = _normalize_transition(
            raw_item.get("transition_in"), order=order
        )
        if transition is not None and index == 1:
            issues.append("第一个 item 不能有 transition_in")
        items.append(
            {
                "key": key,
                "order": order,
                "asset_id": asset_id,
                "source_in_ms": int(source_in or 0),
                "source_out_ms": int(source_out or 0),
                "speed": speed,
                "name": raw_item.get("name"),
                "transition_in": transition,
                "allow_reuse": bool(raw_item.get("allow_reuse")),
            }
        )

    # Orders must be continuous 1..N.
    orders = sorted(item["order"] for item in items)
    if orders != list(range(1, len(items) + 1)):
        issues.append("items 的 order 必须从 1 连续排列")

    # Assets and source ranges.
    for item in items:
        asset = assets.get(item["asset_id"])
        if asset is None:
            issues.append(f"{item['key']}: 素材不存在：{item['asset_id'] or '<empty>'}")
            continue
        if asset.type not in {"video", "image"}:
            issues.append(f"{item['key']}: 素材 {asset.id} 不是视频/图片")
        if asset.type == "video" and asset.analysis.status != "ready":
            warnings.append(
                f"{item['key']}: 素材 {asset.id} 未完成内容分析，"
                "源区间只能按素材时长校验"
            )
        duration = asset_duration_ms(asset)
        in_ms = item["source_in_ms"]
        out_ms = item["source_out_ms"]
        if in_ms < 0:
            issues.append(f"{item['key']}: source_in_ms 不能为负")
        if out_ms <= in_ms:
            issues.append(f"{item['key']}: source_out_ms 必须大于 source_in_ms")
        if duration is not None and out_ms > duration:
            issues.append(
                f"{item['key']}: 源区间 {in_ms}–{out_ms}ms 超出素材时长 "
                f"{duration}ms"
            )
        if not (0.25 <= item["speed"] <= 4.0):
            issues.append(f"{item['key']}: speed 必须在 0.25–4.0 之间")
        if out_ms > in_ms:
            timeline_ms = (out_ms - in_ms) / max(item["speed"], 0.01)
            if timeline_ms < (1000 / max(fps, 1)):
                issues.append(
                    f"{item['key']}: 片段时长不足 1 帧"
                    f"（{timeline_ms:.1f}ms）"
                )
        ranges = (usable_ranges or {}).get(asset.id) or []
        if ranges and out_ms > in_ms:
            if not any(low <= in_ms and out_ms <= high for low, high in ranges):
                issues.append(
                    f"{item['key']}: 源区间 {in_ms}–{out_ms}ms 不在可用范围内 "
                    + "、".join(f"{low}–{high}ms" for low, high in ranges[:5])
                )

    # Transitions: duration must fit both neighbours and the catalog.
    by_order = {item["order"]: item for item in items}
    for order, item in by_order.items():
        transition = item["transition_in"]
        if transition is None:
            continue
        spec = get_transition_spec(transition["type"])
        if spec is None:
            issues.append(f"{item['key']}: 不支持的转场类型 {transition['type']}")
            continue
        duration = transition["duration_ms"]
        if (
            duration < spec["min_duration_ms"]
            or duration > spec["max_duration_ms"]
        ):
            issues.append(
                f"{item['key']}: 转场时长需在 "
                f"{spec['min_duration_ms']}–{spec['max_duration_ms']}ms 之间"
            )
        previous = by_order.get(order - 1)
        if previous is not None:
            prev_duration = int(
                round(
                    (previous["source_out_ms"] - previous["source_in_ms"])
                    / max(previous["speed"], 0.01)
                )
            )
            cur_duration = int(
                round(
                    (item["source_out_ms"] - item["source_in_ms"])
                    / max(item["speed"], 0.01)
                )
            )
            if duration > prev_duration or duration > cur_duration:
                issues.append(
                    f"{item['key']}: 转场 {duration}ms 超过相邻片段时长"
                    f"（{prev_duration}ms / {cur_duration}ms）"
                )

    # Non-adjacent reuse of the same asset interval must be explicit.
    used_ranges: dict[str, list[tuple[int, int, int]]] = {}
    for item in items:
        ranges = used_ranges.setdefault(item["asset_id"], [])
        in_ms = item["source_in_ms"]
        out_ms = item["source_out_ms"]
        for prev_in, prev_out, prev_order in ranges:
            overlap = min(out_ms, prev_out) - max(in_ms, prev_in)
            if (
                overlap > 0
                and abs(item["order"] - prev_order) > 1
                and not item["allow_reuse"]
            ):
                issues.append(
                    f"{item['key']}: 与第 {prev_order} 段复用同一素材区间"
                    "（非相邻复用需要 allow_reuse=true）"
                )
        ranges.append((in_ms, out_ms, item["order"]))

    total_duration = sum(
        int(
            round(
                (item["source_out_ms"] - item["source_in_ms"])
                / max(item["speed"], 0.01)
            )
        )
        for item in items
    )
    target = _int(raw.get("target_duration_ms"), 0) or 0
    tolerance = _int(raw.get("duration_tolerance_ms"), 0) or 0
    if target <= 0:
        target = total_duration
    if abs(total_duration - target) > tolerance:
        issues.append(
            f"清单总时长 {total_duration}ms 与目标 {target}ms 相差 "
            f"{abs(total_duration - target)}ms，超出容差 {tolerance}ms"
        )

    mode = str(raw.get("mode") or "replace").strip().lower()
    if mode not in {"replace", "append"}:
        issues.append(f"不支持的 shotsList mode：{mode}（replace / append）")
        mode = "replace"
    preserve_ids = [
        str(item) for item in (raw.get("preserve_item_ids") or []) if item
    ]
    item_ids = {
        item.id
        for track in sequence.tracks
        for item in track.items
    }
    for item_id in preserve_ids:
        if item_id not in item_ids:
            issues.append(f"preserve_item_ids 引用了不存在的片段：{item_id}")
    user_items = [
        item.id
        for track in sequence.tracks
        if track.type == "video"
        for item in track.items
        if item.kind == "clip"
        and getattr(item.provenance, "created_by", "user") == "user"
        and item.id not in preserve_ids
    ]
    if mode == "replace" and user_items and not allow_drop_user_items:
        issues.append(
            "时间线已有用户手工片段（"
            + "、".join(user_items[:5])
            + "）；请改用 mode=\"append\" 或把这些片段写进 "
            "preserve_item_ids；用户明确要求重剪时再传 allow_drop_user_items=true"
        )

    if issues:
        raise ShotListError(issues)

    ordered_items = sorted(items, key=lambda item: item["order"])
    payload = {
        "kind": "shot_list",
        "schema_version": "1.0",
        "shot_list_id": new_id("sls"),
        "sequence_id": sequence_id,
        "mode": mode,
        "preserve_item_ids": preserve_ids,
        "target_duration_ms": target,
        "duration_tolerance_ms": tolerance,
        "track_keys": {
            **DEFAULT_TRACK_KEYS,
            **dict(raw.get("track_keys") or {}),
        },
        "items": ordered_items,
        "notes": str(raw.get("notes") or ""),
        "human_summary": str(raw.get("human_summary") or ""),
        "allow_drop_user_items": bool(allow_drop_user_items),
    }

    plan = compile_shot_list(payload, document=document, sequence=sequence)
    payload["base"] = {
        "editing_revision": document.meta.revision,
        "sequence_revision": sequence.revision,
    }
    payload["total_duration_ms"] = total_duration
    start_cursor = 0
    if mode == "append":
        start_cursor = max(
            (
                item_timeline_end_ms(item)
                for track in sequence.tracks
                for item in track.items
            ),
            default=0,
        )
    payload["timeline_start_ms"] = start_cursor
    payload["aligned_items"] = _aligned_contract(
        payload, fps=fps, start_ms=start_cursor
    )
    return ShotListCompileResult(
        payload=payload,
        plan=plan,
        issues=[],
        warnings=warnings,
        total_duration_ms=total_duration,
        target_duration_ms=target,
        duration_tolerance_ms=tolerance,
    )


def _aligned_contract(
    payload: dict[str, Any], *, fps: int, start_ms: int = 0
) -> list[dict[str, Any]]:
    contract: list[dict[str, Any]] = []
    cursor = start_ms
    for item in payload["items"]:
        in_ms = _align_ms(item["source_in_ms"], fps)
        out_ms = _align_ms(item["source_out_ms"], fps)
        if out_ms <= in_ms:
            out_ms = in_ms + max(1, int(round(1000 / max(fps, 1))))
        duration = int(round((out_ms - in_ms) / max(item["speed"], 0.01)))
        contract.append(
            {
                "key": item["key"],
                "order": item["order"],
                "asset_id": item["asset_id"],
                "source_in_ms": in_ms,
                "source_out_ms": out_ms,
                "timeline_start_ms": cursor,
                "timeline_duration_ms": duration,
            }
        )
        cursor += duration
    return contract


def _intervals_overlap(
    start: int, end: int, items: list[Any]
) -> bool:
    return any(
        start < item_timeline_end_ms(item) and end > item.timeline_start_ms
        for item in items
    )


def _pick_video_track(sequence: EditingSequence):
    return next(
        (
            track
            for track in sequence.tracks
            if track.type == "video" and not track.state.locked
        ),
        None,
    )


def _pick_audio_track(
    sequence: EditingSequence,
    intervals: list[tuple[int, int]],
    *,
    replace: bool = False,
):
    for track in sequence.tracks:
        if track.type != "audio" or track.state.locked:
            continue
        if replace:
            return track
        if not any(
            _intervals_overlap(start, end, track.items)
            for start, end in intervals
        ):
            return track
    return None


def compile_shot_list(
    payload: dict[str, Any],
    *,
    document: EditingDocument,
    sequence: EditingSequence,
    expected_revision: int | None = None,
    idempotency_key: str | None = None,
) -> PlanApplyRequest:
    """Compile a canonical shotsList payload into one atomic plan request."""

    fps = sequence.format.fps
    items = sorted(payload["items"], key=lambda item: item["order"])
    mode = str(payload.get("mode") or "replace")

    if mode == "append":
        start_cursor = max(
            (
                item_timeline_end_ms(item)
                for track in sequence.tracks
                for item in track.items
            ),
            default=0,
        )
    else:
        start_cursor = 0

    # Plan the timeline intervals first so the audio track can be selected
    # without colliding with existing audio.
    planned: list[dict[str, Any]] = []
    cursor = start_cursor
    for item in items:
        in_ms = _align_ms(item["source_in_ms"], fps)
        out_ms = _align_ms(item["source_out_ms"], fps)
        if out_ms <= in_ms:
            out_ms = in_ms + max(1, int(round(1000 / max(fps, 1))))
        duration = int(round((out_ms - in_ms) / max(item["speed"], 0.01)))
        planned.append(
            {
                **item,
                "source_in_ms": in_ms,
                "source_out_ms": out_ms,
                "timeline_start_ms": cursor,
                "timeline_duration_ms": duration,
            }
        )
        cursor += duration

    video_track = _pick_video_track(sequence) if mode != "replace" else None
    if mode == "replace":
        # In replace mode existing items are removed, so any unlocked video
        # track is free. Reuse it to keep the track layout stable.
        video_track = _pick_video_track(sequence)
    tracks: list[PlanTrackSpec] = []
    if video_track is not None:
        tracks.append(
            PlanTrackSpec(
                key="video", type="video", track_id=video_track.id
            )
        )
    else:
        tracks.append(PlanTrackSpec(key="video", type="video", name="V1"))

    assets = {asset.id: asset for asset in document.assets.items}
    audio_intervals: list[tuple[int, int]] = []
    for item in planned:
        asset = assets.get(item["asset_id"])
        if asset is not None and asset_has_audio(asset):
            audio_intervals.append(
                (
                    item["timeline_start_ms"],
                    item["timeline_start_ms"]
                    + item["timeline_duration_ms"],
                )
            )
    needs_audio = bool(audio_intervals)
    audio_track = None
    if needs_audio:
        audio_track = _pick_audio_track(
            sequence, audio_intervals, replace=(mode == "replace")
        )
        if audio_track is not None:
            tracks.append(
                PlanTrackSpec(
                    key="audio", type="audio", track_id=audio_track.id
                )
            )
        else:
            tracks.append(PlanTrackSpec(key="audio", type="audio", name="A1"))

    clips: list[PlanClipSpec] = []
    linked_groups: list[PlanLinkedGroupSpec] = []
    rationale = f"shot_list:{payload['shot_list_id']}"
    for item, planned_item in zip(items, planned):
        asset = assets.get(item["asset_id"])
        if asset is None:  # normalize_shot_list already rejected this
            continue
        clips.append(
            PlanClipSpec(
                local_id=item["key"],
                track="video",
                timeline_start_ms=planned_item["timeline_start_ms"],
                asset_id=asset.id,
                source_in_ms=planned_item["source_in_ms"],
                source_out_ms=planned_item["source_out_ms"],
                speed=item["speed"],
                name=item.get("name"),
                rationale=rationale,
            )
        )
        if asset_has_audio(asset):
            audio_key = f"{item['key']}__audio"
            clips.append(
                PlanClipSpec(
                    local_id=audio_key,
                    track="audio",
                    timeline_start_ms=planned_item["timeline_start_ms"],
                    asset_id=asset.id,
                    source_in_ms=planned_item["source_in_ms"],
                    source_out_ms=planned_item["source_out_ms"],
                    speed=item["speed"],
                    name=item.get("name"),
                    rationale=rationale,
                )
            )
            linked_groups.append(
                PlanLinkedGroupSpec(local_ids=[item["key"], audio_key])
            )

    transitions: list[PlanTransitionSpec] = []
    for index, item in enumerate(items):
        transition = item.get("transition_in")
        if transition is None or index == 0:
            continue
        transitions.append(
            PlanTransitionSpec(
                from_ref=items[index - 1]["key"],
                to_ref=item["key"],
                type=transition["type"],
                duration_ms=transition["duration_ms"],
                alignment=transition.get("alignment") or "center",
                params=dict(transition.get("params") or {}),
            )
        )

    binding = PlanDirectorBinding(
        last_shot_list_id=payload["shot_list_id"],
        shot_map={},
        beat_map={},
    )
    return PlanApplyRequest(
        sequence_id=sequence.id,
        mode=mode if mode in {"replace", "append"} else "replace",
        preserve_item_ids=list(payload.get("preserve_item_ids") or []),
        tracks=tracks,
        clips=clips,
        texts=[],
        overlays=[],
        transitions=transitions,
        linked_groups=linked_groups,
        director_binding=binding,
        expected_revision=(
            expected_revision
            if expected_revision is not None
            else sequence.revision
        ),
        idempotency_key=idempotency_key,
        dry_run=False,
    )


def contract_from_plan(plan: PlanApplyRequest) -> list[dict[str, Any]]:
    """Derive the expected video contract from a compiled plan.

    ``aligned_items`` stored on the artifact describes the timeline as the
    director saw it. Recompiling at apply time (append mode, user edits between
    preview and execution) can move the base, so compare against the plan that
    was actually applied.
    """

    contract: list[dict[str, Any]] = []
    for index, clip in enumerate(
        (spec for spec in plan.clips if spec.track == "video"), start=1
    ):
        contract.append(
            {
                "key": clip.local_id,
                "order": index,
                "asset_id": clip.asset_id,
                "source_in_ms": clip.source_in_ms,
                "source_out_ms": clip.source_out_ms,
                "timeline_start_ms": clip.timeline_start_ms,
                "timeline_duration_ms": int(
                    round(
                        (clip.source_out_ms - clip.source_in_ms)
                        / max(clip.speed, 0.01)
                    )
                ),
            }
        )
    return contract


def compare_applied(
    payload: dict[str, Any],
    document: EditingDocument,
    sequence: EditingSequence,
    *,
    created_item_ids: Iterable[str] = (),
) -> dict[str, Any]:
    """Verify that the draft timeline matches the shotsList contract."""

    issues: list[str] = []
    warnings: list[str] = []
    shot_list_id = payload.get("shot_list_id")
    rationale = f"shot_list:{shot_list_id}"
    fps = sequence.format.fps
    tolerance = max(1, int(round(1000 / max(fps, 1))))

    contract = payload.get("aligned_items") or _aligned_contract(
        payload,
        fps=fps,
        start_ms=int(payload.get("timeline_start_ms") or 0),
    )
    video_items = sorted(
        (
            item
            for track in sequence.tracks
            if track.type == "video"
            for item in track.items
            if item.kind == "clip"
            and (
                str(getattr(item.provenance, "rationale", "") or "")
                == rationale
            )
        ),
        key=lambda item: item.timeline_start_ms,
    )
    expected_count = len(contract)
    if len(video_items) != expected_count:
        issues.append(
            f"shotsList 有 {expected_count} 段，时间线上找到 {len(video_items)} 段"
        )
    for index, (expected, actual) in enumerate(
        zip(contract, video_items), start=1
    ):
        if actual.source.asset_id != expected["asset_id"]:
            issues.append(
                f"第 {index} 段素材应为 {expected['asset_id']}，"
                f"实际为 {actual.source.asset_id}"
            )
        if abs(actual.source.in_ms - expected["source_in_ms"]) > tolerance:
            issues.append(
                f"第 {index} 段入点应为 {expected['source_in_ms']}ms，"
                f"实际 {actual.source.in_ms}ms"
            )
        if abs(actual.source.out_ms - expected["source_out_ms"]) > tolerance:
            issues.append(
                f"第 {index} 段出点应为 {expected['source_out_ms']}ms，"
                f"实际 {actual.source.out_ms}ms"
            )
        if abs(actual.timeline_start_ms - expected["timeline_start_ms"]) > tolerance:
            issues.append(
                f"第 {index} 段起点应为 {expected['timeline_start_ms']}ms，"
                f"实际 {actual.timeline_start_ms}ms"
            )

    total_duration = sum(
        item_timeline_duration_ms(item) for item in video_items
    )
    expected_total = sum(
        item["timeline_duration_ms"] for item in contract
    )
    if abs(total_duration - expected_total) > tolerance * max(
        1, expected_count
    ):
        issues.append(
            f"shotsList 总时长应为 {expected_total}ms，实际 {total_duration}ms"
        )

    # Linked audio must exist for every video item that carries audio.
    assets = {asset.id: asset for asset in document.assets.items}
    audio_items = [
        item
        for track in sequence.tracks
        if track.type == "audio"
        for item in track.items
        if item.kind == "clip"
        and str(getattr(item.provenance, "rationale", "") or "") == rationale
    ]
    for expected in contract:
        asset = assets.get(expected["asset_id"])
        if asset is None or not asset_has_audio(asset):
            continue
        if not any(
            audio.source.asset_id == expected["asset_id"]
            and abs(audio.source.in_ms - expected["source_in_ms"]) <= tolerance
            and abs(audio.source.out_ms - expected["source_out_ms"]) <= tolerance
            for audio in audio_items
        ):
            warnings.append(
                f"第 {expected['order']} 段没有联动音频（素材可能没有音轨）"
            )

    # Transitions must be attached only between adjacent shot-list clips.
    video_ids = {item.id for item in video_items}
    transition_count = sum(
        1
        for transition in sequence.transitions
        if transition.from_item_id in video_ids
        and transition.to_item_id in video_ids
    )
    expected_transitions = sum(
        1 for item in payload["items"] if item.get("transition_in")
    )
    if transition_count != expected_transitions:
        issues.append(
            f"shotsList 有 {expected_transitions} 个转场，时间线上找到 "
            f"{transition_count} 个"
        )

    return {
        "shot_list_id": shot_list_id,
        "item_count": expected_count,
        "video_item_ids": [item.id for item in video_items],
        "audio_item_ids": [item.id for item in audio_items],
        "total_duration_ms": total_duration,
        "target_duration_ms": payload.get("target_duration_ms"),
        "issues": issues,
        "warnings": warnings,
        "matched": not issues,
    }


def apply_in_memory(
    service,
    document: EditingDocument,
    plan: PlanApplyRequest,
):
    """Run the plan against a candidate copy for dry-run validation.

    Returns ``(candidate, issues, warnings)``. The caller must not write the
    candidate; this is only used by ``emit_shots_list`` and
    ``apply_shots_list(dry_run=true)``.
    """

    from app.editing.mutation_core import MutationCore
    from app.editing.validation import collect_warnings, validate_document

    candidate = document.model_copy(deep=True)
    issues: list[str] = []
    warnings: list[str] = []
    try:
        MutationCore(
            service, candidate, actor="agent", compute_diff=False
        ).apply_plan(plan.sequence_id, plan)
    except Exception as exc:  # EditingError / ValidationError style
        issues.extend(list(getattr(exc, "issues", []) or [str(exc)]))
        return candidate, issues, warnings
    try:
        validate_document(
            candidate,
            storage=service.storage,
            expected_project_id=candidate.project_id,
        )
        warnings.extend(
            collect_warnings(candidate, storage=service.storage)
        )
    except Exception as exc:
        issues.extend(list(getattr(exc, "issues", []) or [str(exc)]))
    return candidate, issues, warnings