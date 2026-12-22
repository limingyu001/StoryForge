"""画面分支。先切镜头，再抽帧，并按时序归纳每个片段的变化。"""

import math
import os
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from .cache import LOCK, atomic_json, file_sha256, fingerprint, load_cache, merge_cache
from .config import VisualConfig
from .contracts import (
    ChangeSignal,
    ExcludedVisualRange,
    Frame,
    Segment,
    TimeSpan,
    Track,
    VisualChange,
    VisualResult,
    VisualSegment,
)
from .keys import ApiKeys
from .llm import (
    DashScopeClient,
    ensure_models_configured,
    is_model_not_configured,
    load_json_object,
    load_json_value,
    resolved_model,
)
from .media import run_command
from .telemetry import increment, submit_with_context, timed
from .visual_changes import POLICY_VERSION, parse_summary, validate_policy

_BLACK_RANGE = re.compile(r"black_start:([\d.]+)\s+black_end:([\d.]+)")


def _vision_messages(segments):
    """Interleaved text/image content via the gateway helper (data URIs).

    Imported lazily: the gateway root is optional for offline modes such as
    `--frames-only` / `--demo` which never reach a model call.
    """

    from model_gateway.vision_messages import vision_messages

    return vision_messages(segments)


def _clip(video: Track, start_ms: float, end_ms: float) -> TimeSpan | None:
    """把画面轨内的相对时间换算回原视频时间轴，超出轨道的部分裁掉。"""
    start = min(
        max(round(start_ms) + video.span.start_ms, video.span.start_ms),
        video.span.end_ms,
    )
    end = min(
        max(round(end_ms) + video.span.start_ms, video.span.start_ms),
        video.span.end_ms,
    )
    if end <= start:
        return None
    return TimeSpan(start, end)


@timed("visual.detect_segments")
def detect_segments(video: Track, config: VisualConfig) -> list[Segment]:
    """顺序解码切分镜头；没有切点时整条画面轨作为一个片段。"""
    # 示例模式只依赖标准库，PySceneDetect 在真正处理视频时才加载
    from scenedetect import SceneManager, open_video
    from scenedetect.detectors import AdaptiveDetector

    stream = open_video(str(video.file))
    manager = SceneManager()
    manager.add_detector(
        AdaptiveDetector(
            adaptive_threshold=config.adaptive_threshold,
            min_scene_len=config.min_scene_len_frames,
            window_width=config.adaptive_window_width,
        )
    )
    try:
        manager.detect_scenes(stream, show_progress=False)
        scene_list = manager.get_scene_list(start_in_scene=True)
    finally:
        stream.close()

    spans = []
    for start, end in scene_list:
        span = _clip(video, start.seconds * 1000, end.seconds * 1000)
        if span is not None:
            spans.append(span)
    if not spans:
        spans = [video.span]

    return [Segment(f"scene_{index + 1:04d}", span) for index, span in enumerate(spans)]


_REASON_PRIORITY = {
    "black_screen": 0,
    "blank_screen": 1,
    "blurred": 2,
    "frozen": 3,
}


def _merge_excluded_ranges(
    ranges: list[ExcludedVisualRange],
) -> list[ExcludedVisualRange]:
    merged: list[ExcludedVisualRange] = []
    for item in sorted(ranges, key=lambda item: (item.span.start_ms, item.span.end_ms)):
        reasons = set(item.reasons or (item.reason,))
        if merged and item.span.start_ms <= merged[-1].span.end_ms:
            last = merged[-1]
            reasons.update(last.reasons or (last.reason,))
            main = min(reasons, key=lambda reason: _REASON_PRIORITY.get(reason, 99))
            merged[-1] = ExcludedVisualRange(
                TimeSpan(last.span.start_ms, max(last.span.end_ms, item.span.end_ms)),
                main,
                tuple(sorted(reasons)),
            )
        else:
            main = min(reasons, key=lambda reason: _REASON_PRIORITY.get(reason, 99))
            merged.append(
                ExcludedVisualRange(item.span, main, tuple(sorted(reasons)))
            )
    return merged


@timed("visual.blackdetect")
def detect_black_ranges(
    video: Track, config: VisualConfig, ffmpeg: str
) -> list[ExcludedVisualRange]:
    """用 FFmpeg blackdetect 找出黑屏时间段，记录为 black_screen。"""
    filter_arg = "blackdetect=d={:g}:pix_th={:g}:pic_th={:g}".format(
        config.black_min_duration_ms / 1000,
        config.black_pixel_threshold,
        config.black_pic_threshold,
    )
    command = [
        ffmpeg,
        "-hide_banner",
        "-nostats",
        "-v",
        "info",
        "-i",
        str(video.file),
        "-an",
        "-vf",
        filter_arg,
        "-f",
        "null",
        "-",
    ]
    output = run_command(command).stderr

    ranges = []
    for start_seconds, end_seconds in _BLACK_RANGE.findall(output):
        span = _clip(video, float(start_seconds) * 1000, float(end_seconds) * 1000)
        if span is not None:
            ranges.append(ExcludedVisualRange(span, "black_screen"))
    return ranges


@dataclass(frozen=True)
class FrameStat:
    timestamp_ms: int
    diff: float | None
    std: float
    blur: float


@timed("visual.scan_frame_stats")
def scan_frame_stats(
    video: Track, config: VisualConfig, ffmpeg: str
) -> list[FrameStat]:
    """按 scan_interval_ms 抽低分辨率缩略图，记录帧差、灰度和清晰度。

    变化窗口和无用片段共用这一次扫描结果，避免重复解码。
    """
    import cv2
    import numpy as np

    interval = max(1, config.scan_interval_ms)
    stats = []
    with tempfile.TemporaryDirectory(prefix="storyforge_stats_") as tmp_dir:
        pattern = str(Path(tmp_dir) / "%06d.jpg")
        run_command(
            [
                ffmpeg,
                "-hide_banner",
                "-nostdin",
                "-v",
                "error",
                "-i",
                str(video.file),
                "-an",
                "-vf",
                f"fps=1000/{interval},scale={config.motion_sample_width}:-2",
                "-q:v",
                "3",
                "-y",
                pattern,
            ]
        )
        previous = None
        for index, path in enumerate(sorted(Path(tmp_dir).glob("*.jpg"))):
            image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
            if image is None:
                continue
            diff = None
            if previous is not None and previous.shape == image.shape:
                diff = float(
                    np.mean(
                        np.abs(image.astype(np.int16) - previous.astype(np.int16))
                    )
                )
            stats.append(
                FrameStat(
                    timestamp_ms=video.span.start_ms + index * interval,
                    diff=diff,
                    std=float(image.std()),
                    blur=float(cv2.Laplacian(image, cv2.CV_64F).var()),
                )
            )
            previous = image
    return stats


@dataclass(frozen=True)
class SamplePoint:
    timestamp_ms: int
    reason: str  # change / anchor / representative
    signal_id: str | None = None


def _relocate_point(
    timestamp_ms: int, valid_ranges: list[TimeSpan], search_ms: int
) -> int | None:
    """Return timestamp_ms if valid, otherwise the nearest valid millisecond."""
    for span in valid_ranges:
        if span.start_ms <= timestamp_ms < span.end_ms:
            return timestamp_ms
    candidates: list[int] = []
    for span in valid_ranges:
        if span.end_ms <= timestamp_ms and timestamp_ms - span.end_ms <= search_ms:
            candidates.append(span.end_ms - 1)
        if span.start_ms > timestamp_ms and span.start_ms - timestamp_ms <= search_ms:
            candidates.append(span.start_ms)
    if not candidates:
        return None
    return min(candidates, key=lambda value: (abs(value - timestamp_ms), value))


def _diff_peaks(
    stats: list[FrameStat], segment: Segment, config: VisualConfig
) -> list[tuple[int, float]]:
    """Greedy non-maximum suppression over all high-diff samples."""
    candidates = [
        (stat.timestamp_ms, float(stat.diff))
        for stat in stats
        if stat.diff is not None
        and stat.diff >= config.motion_threshold
        and segment.span.start_ms <= stat.timestamp_ms < segment.span.end_ms
    ]
    candidates.sort(key=lambda item: (-item[1], item[0]))
    accepted: list[tuple[int, float]] = []
    for peak, strength in candidates:
        if any(abs(peak - kept[0]) < config.change_peak_min_gap_ms for kept in accepted):
            continue
        accepted.append((peak, strength))
    return accepted


def _strength_near(
    stats: list[FrameStat], timestamp_ms: int, config: VisualConfig
) -> float:
    nearby = [
        float(stat.diff)
        for stat in stats
        if stat.diff is not None
        and abs(stat.timestamp_ms - timestamp_ms) <= config.scan_interval_ms * 2
    ]
    return max(nearby) if nearby else float(config.motion_threshold)


def _adjust_pair(
    before: int | None,
    after: int | None,
    segment: Segment,
    valid_ranges: list[TimeSpan],
    config: VisualConfig,
) -> tuple[int | None, int | None]:
    if before is None or after is None:
        return before, after
    if after <= before:
        return before, None
    minimum = config.change_min_span_ms
    maximum = config.change_max_frame_gap_ms
    if after - before < minimum:
        candidate = before + minimum
        if candidate < segment.span.end_ms and _relocate_point(candidate, valid_ranges, 0) == candidate:
            after = candidate
        else:
            candidate = after - minimum
            if candidate >= segment.span.start_ms and _relocate_point(candidate, valid_ranges, 0) == candidate:
                before = candidate
            else:
                return before, None
    if after - before > maximum:
        candidate = after - maximum
        if candidate >= segment.span.start_ms and _relocate_point(candidate, valid_ranges, 0) == candidate:
            before = candidate
        else:
            return None, after
    return before, after


def build_change_signals(
    stats: list[FrameStat],
    scene_cuts: list[int],
    segments: list[Segment],
    video: Track,
    excluded_ranges: list[ExcludedVisualRange],
    config: VisualConfig,
) -> list[ChangeSignal]:
    """Build explicit before/after change signals for every visual segment."""
    valid_by_segment = {
        segment.segment_id: _valid_ranges(segment.span, excluded_ranges)
        for segment in segments
    }
    raw: list[ChangeSignal] = []
    segment_by_id = {segment.segment_id: segment for segment in segments}

    for segment in segments:
        valid = valid_by_segment[segment.segment_id]
        for peak, strength in _diff_peaks(stats, segment, config):
            before = _relocate_point(
                peak - config.change_before_offset_ms,
                valid,
                config.change_relocate_search_ms,
            )
            after = _relocate_point(
                peak + config.change_after_offset_ms,
                valid,
                config.change_relocate_search_ms,
            )
            before, after = _adjust_pair(before, after, segment, valid, config)
            if before is None and after is None:
                continue
            anchor = after if after is not None else before
            span = (
                TimeSpan(before, after)
                if before is not None and after is not None
                else TimeSpan(
                    max(segment.span.start_ms, anchor),
                    min(segment.span.end_ms, anchor + 1),
                )
            )
            raw.append(
                ChangeSignal(
                    signal_id="",
                    segment_id=segment.segment_id,
                    source="diff_peak",
                    peak_ms=anchor,
                    span=span,
                    strength=strength,
                    before_ms=before,
                    after_ms=after,
                    pair_complete=before is not None and after is not None,
                )
            )

    for index in range(1, len(segments)):
        cut = segments[index].span.start_ms
        if not video.span.start_ms < cut < video.span.end_ms:
            continue
        previous = segments[index - 1]
        following = segments[index]
        strength = _strength_near(stats, cut, config)
        guard = config.scene_cut_guard_ms
        previous_valid = valid_by_segment[previous.segment_id]
        following_valid = valid_by_segment[following.segment_id]
        before = _relocate_point(
            cut - guard, previous_valid, config.change_relocate_search_ms
        )
        if before is not None:
            raw.append(
                ChangeSignal(
                    signal_id="",
                    segment_id=previous.segment_id,
                    source="scene_cut",
                    peak_ms=cut - 1,
                    span=TimeSpan(before, cut),
                    strength=strength,
                    before_ms=before,
                    after_ms=None,
                    pair_complete=False,
                )
            )
        after = _relocate_point(
            cut + guard, following_valid, config.change_relocate_search_ms
        )
        if after is not None:
            raw.append(
                ChangeSignal(
                    signal_id="",
                    segment_id=following.segment_id,
                    source="scene_cut",
                    peak_ms=cut,
                    span=TimeSpan(cut, after + 1),
                    strength=strength,
                    before_ms=None,
                    after_ms=after,
                    pair_complete=False,
                )
            )

    # A scene cut wins over a nearby diff signal in the same segment.
    result: list[ChangeSignal] = []
    for segment in segments:
        segment_signals = [s for s in raw if s.segment_id == segment.segment_id]
        cuts = [s for s in segment_signals if s.source == "scene_cut"]
        kept = []
        for signal in segment_signals:
            if signal.source == "diff_peak" and any(
                abs(signal.peak_ms - cut.peak_ms) < config.change_peak_min_gap_ms
                for cut in cuts
            ):
                continue
            kept.append(signal)
        kept.sort(
            key=lambda item: (
                0 if item.source == "scene_cut" else 1,
                -item.strength,
                item.peak_ms,
            )
        )
        result.extend(kept[: max(1, config.max_change_signals_per_segment)])

    result.sort(
        key=lambda item: (
            segment_by_id[item.segment_id].span.start_ms,
            item.peak_ms,
            0 if item.source == "scene_cut" else 1,
            -item.strength,
        )
    )
    return [
        replace(signal, signal_id=f"signal_{index + 1:04d}")
        for index, signal in enumerate(result)
    ]


def _snap_cut(
    ideal_ms: int, segment: Segment, stats: list[FrameStat], config: VisualConfig
) -> int:
    """把理想切点吸附到附近帧差最大的采样点，尽量切在画面变化处。"""
    best_ms = ideal_ms
    best_key = None
    for stat in stats:
        if abs(stat.timestamp_ms - ideal_ms) > config.split_snap_window_ms:
            continue
        if not segment.span.start_ms < stat.timestamp_ms < segment.span.end_ms:
            continue
        diff = stat.diff if stat.diff is not None else -1.0
        key = (diff, -abs(stat.timestamp_ms - ideal_ms))
        if best_key is None or key > best_key:
            best_key = key
            best_ms = stat.timestamp_ms
    return best_ms


def _split_segment(
    segment: Segment, stats: list[FrameStat], config: VisualConfig
) -> list[Segment]:
    duration = segment.span.end_ms - segment.span.start_ms
    if duration <= config.max_segment_ms:
        return [segment]

    parts = max(2, math.ceil(duration / config.target_segment_ms))
    cuts: list[int] = []
    for index in range(1, parts):
        ideal = segment.span.start_ms + round(duration * index / parts)
        cut = _snap_cut(ideal, segment, stats, config)
        if cut - segment.span.start_ms < config.min_segment_ms:
            continue
        if segment.span.end_ms - cut < config.min_segment_ms:
            continue
        if cuts and cut - cuts[-1] < config.min_segment_ms:
            continue
        cuts.append(cut)

    spans = []
    previous = segment.span.start_ms
    for cut in cuts:
        spans.append(TimeSpan(previous, cut))
        previous = cut
    spans.append(TimeSpan(previous, segment.span.end_ms))
    return [Segment(segment.segment_id, span) for span in spans]


def refine_segments(
    segments: list[Segment], stats: list[FrameStat], config: VisualConfig
) -> list[Segment]:
    """镜头内二次切分：过长的镜头按变化点拆成多个子片段并重新编号。

    镜头切点只反映硬切，长镜头会一直是一段；这里把超过 max_segment_ms 的
    镜头按 target_segment_ms 均分，再让每个切点吸附到附近帧差最大的采样点，
    使子片段边界尽量落在画面真正变化的位置。
    """
    refined: list[Segment] = []
    for segment in segments:
        refined.extend(_split_segment(segment, stats, config))
    return [Segment(f"scene_{index + 1:04d}", item.span) for index, item in enumerate(refined)]


def _classify_stat(stat: FrameStat, config: VisualConfig) -> str | None:
    if stat.std < config.unusable_flat_std:
        return "blank_screen"
    if stat.blur < config.unusable_blur_threshold:
        return "blurred"
    if stat.diff is not None and stat.diff < config.unusable_frozen_diff:
        return "frozen"
    return None


def unusable_ranges_from_stats(
    stats: list[FrameStat], video: Track, config: VisualConfig
) -> list[ExcludedVisualRange]:
    """把连续的纯色、失焦、冻结画面标成排除区间。

    每个采样点按优先级只归一类：纯色 > 失焦 > 冻结，避免区间重叠。
    冻结要求持续 frozen_min_duration_ms，短暂停帧不算。
    """
    ranges = []
    label = None
    run_start = 0
    for stat in stats + [None]:
        next_label = _classify_stat(stat, config) if stat is not None else None
        if next_label != label:
            if label is not None:
                end_ms = (
                    stat.timestamp_ms
                    if stat is not None
                    else stats[-1].timestamp_ms + config.scan_interval_ms
                )
                span = TimeSpan(run_start, min(video.span.end_ms, end_ms))
                minimum = (
                    config.unusable_frozen_min_duration_ms
                    if label == "frozen"
                    else config.unusable_min_duration_ms
                )
                if span.end_ms - span.start_ms >= minimum:
                    ranges.append(ExcludedVisualRange(span, label))
            if stat is not None:
                run_start = stat.timestamp_ms
            label = next_label
    return ranges




def _valid_ranges(
    span: TimeSpan, excluded_ranges: list[ExcludedVisualRange]
) -> list[TimeSpan]:
    remaining = [span]
    for excluded in excluded_ranges:
        next_remaining = []
        for current in remaining:
            if (
                excluded.span.end_ms <= current.start_ms
                or excluded.span.start_ms >= current.end_ms
            ):
                next_remaining.append(current)
                continue
            if excluded.span.start_ms > current.start_ms:
                next_remaining.append(TimeSpan(current.start_ms, excluded.span.start_ms))
            if excluded.span.end_ms < current.end_ms:
                next_remaining.append(TimeSpan(excluded.span.end_ms, current.end_ms))
        remaining = next_remaining
    return [item for item in remaining if item.end_ms > item.start_ms]


def _pick_representative(
    span: TimeSpan, excluded_ranges: list[ExcludedVisualRange]
) -> int | None:
    """没有采样点落在有效画面里时，取最长有效区间的中点。"""
    valid = _valid_ranges(span, excluded_ranges)
    if not valid:
        return None
    widest = max(valid, key=lambda item: item.end_ms - item.start_ms)
    return widest.start_ms + (widest.end_ms - widest.start_ms) // 2


def _extract_frame(
    video: Track,
    timestamp_ms: int,
    segment_id: str,
    output_dir: Path,
    ffmpeg: str,
    reason: str,
    *,
    signal_id: str | None = None,
    tolerance_ms: int = 1000,
) -> Frame:
    frames_dir = output_dir / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{segment_id}_{timestamp_ms:08d}.jpg"
    target = frames_dir / filename
    extracted_ms = timestamp_ms
    # Low-frame-rate videos may have no frame at the very end; step back.
    for offset in (0, 200, 1000, 5000):
        attempt_ms = max(0, timestamp_ms - offset)
        try:
            run_command(
                [
                    ffmpeg,
                    "-hide_banner",
                    "-nostdin",
                    "-v",
                    "error",
                    "-ss",
                    f"{attempt_ms / 1000:.3f}",
                    "-i",
                    str(video.file),
                    "-frames:v",
                    "1",
                    "-q:v",
                    "2",
                    "-y",
                    str(target),
                ]
            )
        except RuntimeError:
            continue
        if target.is_file() and target.stat().st_size > 0:
            extracted_ms = attempt_ms
            break
    else:
        raise RuntimeError(
            f"抽帧失败：{video.file.name} 在 {timestamp_ms} ms 没有输出画面"
        )
    return Frame(
        timestamp_ms=timestamp_ms,
        requested_ms=timestamp_ms,
        extracted_ms=extracted_ms,
        approximate=abs(extracted_ms - timestamp_ms) > tolerance_ms,
        file=target.relative_to(output_dir).as_posix(),
        frame_id=f"f{timestamp_ms:08d}",
        reason=reason,
        change_signal_id=signal_id,
    )


def _is_excluded(
    timestamp_ms: int, excluded_ranges: list[ExcludedVisualRange]
) -> bool:
    return any(
        item.span.start_ms <= timestamp_ms < item.span.end_ms
        for item in excluded_ranges
    )


def _within_gap(
    timestamp_ms: int, points: list[SamplePoint], gap_ms: int
) -> bool:
    return any(abs(timestamp_ms - point.timestamp_ms) < gap_ms for point in points)


def _anchor_points(
    segment: Segment,
    excluded_ranges: list[ExcludedVisualRange],
    budget: int,
    config: VisualConfig,
    selected: list[SamplePoint],
) -> list[int]:
    """Adaptive sparse anchors that never displace a change point."""
    if budget <= 0:
        return []
    duration = max(1, segment.span.end_ms - segment.span.start_ms)
    interval = max(config.frame_interval_ms, -(-duration // max(1, budget)))
    points: list[int] = []
    timestamp = segment.span.start_ms
    while timestamp < segment.span.end_ms and len(points) < budget:
        if not _is_excluded(timestamp, excluded_ranges) and not _within_gap(
            timestamp, selected, config.frame_dedup_gap_ms
        ):
            points.append(timestamp)
        timestamp += interval
    return points


def _select_points(
    segment: Segment,
    signals: list[ChangeSignal],
    excluded_ranges: list[ExcludedVisualRange],
    config: VisualConfig,
) -> list[SamplePoint]:
    """Keep the strongest change frames, then fill the rest of the budget with anchors."""
    cap = max(1, config.max_frames_per_segment)
    signal_cap = max(1, config.max_change_signals_per_segment)
    change_cap = max(1, min(cap, config.max_change_frames_per_segment))
    segment_signals = [
        signal for signal in signals if signal.segment_id == segment.segment_id
    ]
    ordered = sorted(
        segment_signals,
        key=lambda signal: (
            -signal.strength,
            0 if signal.source == "scene_cut" else 1,
            signal.peak_ms,
            signal.signal_id,
        ),
    )[: min(cap, signal_cap)]

    changes: list[SamplePoint] = []
    for signal in ordered:
        if len(changes) >= change_cap:
            break
        # Prefer the post-change frame; fall back to the pre-change frame.
        candidates = [
            value
            for value in (signal.after_ms, signal.before_ms)
            if value is not None
        ]
        for value in candidates:
            if len(changes) >= change_cap:
                break
            if not segment.span.start_ms <= value < segment.span.end_ms:
                continue
            if _is_excluded(value, excluded_ranges):
                continue
            if _within_gap(value, changes, config.frame_dedup_gap_ms):
                continue
            changes.append(SamplePoint(value, "change", signal.signal_id))

    if not changes and ordered:
        signal = ordered[0]
        value = signal.after_ms if signal.after_ms is not None else signal.before_ms
        if (
            value is not None
            and segment.span.start_ms <= value < segment.span.end_ms
            and not _is_excluded(value, excluded_ranges)
        ):
            changes.append(SamplePoint(value, "change", signal.signal_id))

    anchor_budget = max(0, cap - len(changes))
    anchors = [
        SamplePoint(timestamp, "anchor")
        for timestamp in _anchor_points(
            segment, excluded_ranges, anchor_budget, config, changes
        )
    ]

    points = changes + anchors
    if not points:
        representative = _pick_representative(segment.span, excluded_ranges)
        if representative is None:
            return []
        points = [SamplePoint(representative, "representative")]

    priority = {"change": 0, "anchor": 1, "representative": 2}
    deduped: dict[int, SamplePoint] = {}
    for point in points:
        existing = deduped.get(point.timestamp_ms)
        if existing is None or priority[point.reason] < priority[existing.reason]:
            deduped[point.timestamp_ms] = point
    result = sorted(deduped.values(), key=lambda point: point.timestamp_ms)
    while len(result) > cap:
        anchor_indexes = [
            index for index, point in enumerate(result) if point.reason != "change"
        ]
        if not anchor_indexes:
            break
        middle = len(result) // 2
        result.pop(min(anchor_indexes, key=lambda index: abs(index - middle)))
    return result


_BATCH_GAP_MS = 2500


def _select_expression(points: list[SamplePoint], start_ms: int) -> str:
    """为每个目标时间点构造窗口，只保留窗口内第一帧。

    prev_selected_t 记录上一次选中帧的时间，保证每个窗口最多选一帧。
    """
    relatives = [(point.timestamp_ms - start_ms) / 1000 for point in points]
    terms = []
    for index, start in enumerate(relatives):
        window = f"gte(t,{start:.3f})"
        if index + 1 < len(relatives):
            window += f"*lt(t,{relatives[index + 1]:.3f})"
        if index == 0:
            guard = f"(isnan(prev_selected_t)+lt(prev_selected_t,{start:.3f}))"
        else:
            guard = f"lt(prev_selected_t,{start:.3f})"
        terms.append(f"{window}*{guard}")
    return "+".join(terms)


def _batch_groups(
    points: list[SamplePoint], gap_ms: int = _BATCH_GAP_MS
) -> list[list[SamplePoint]]:
    """把时间上密集的采样点聚成一组，一次解码只覆盖这一小段。"""
    groups: list[list[SamplePoint]] = []
    for point in points:
        if groups and point.timestamp_ms - groups[-1][-1].timestamp_ms <= gap_ms:
            groups[-1].append(point)
        else:
            groups.append([point])
    return groups


def _extract_frames_batch(
    video: Track,
    points: list[SamplePoint],
    segment_id: str,
    output_dir: Path,
    ffmpeg: str,
) -> list[Frame] | None:
    """一次解码提取一组采样点；数量对不上时返回 None 由调用方回退。"""
    if not points:
        return []
    start_ms = points[0].timestamp_ms
    duration = (points[-1].timestamp_ms - start_ms) / 1000
    with tempfile.TemporaryDirectory(prefix="storyforge_frames_") as tmp_dir:
        pattern = str(Path(tmp_dir) / "%06d.jpg")
        try:
            run_command(
                [
                    ffmpeg,
                    "-hide_banner",
                    "-nostdin",
                    "-v",
                    "error",
                    "-ss",
                    f"{start_ms / 1000:.3f}",
                    "-i",
                    str(video.file),
                    "-t",
                    f"{duration + 1:.3f}",
                    "-vf",
                    f"select='{_select_expression(points, start_ms)}'",
                    "-fps_mode",
                    "passthrough",
                    "-q:v",
                    "2",
                    "-y",
                    pattern,
                ]
            )
        except RuntimeError:
            return None

        produced = sorted(Path(tmp_dir).glob("*.jpg"))
        if len(produced) != len(points):
            return None

        frames_dir = output_dir / "frames"
        frames_dir.mkdir(parents=True, exist_ok=True)
        frames = []
        for point, source in zip(points, produced):
            timestamp = point.timestamp_ms
            data = source.read_bytes()
            if not data:
                return None
            target = frames_dir / f"{segment_id}_{timestamp:08d}.jpg"
            target.write_bytes(data)
            frames.append(
                Frame(
                    timestamp_ms=timestamp,
                    requested_ms=timestamp,
                    extracted_ms=timestamp,
                    approximate=False,
                    file=target.relative_to(output_dir).as_posix(),
                    frame_id=f"f{timestamp:08d}",
                    reason=point.reason,
                    change_signal_id=point.signal_id,
                )
            )
        return frames


@timed("visual.sample_frames")
def sample_frames(
    video: Track,
    segment: Segment,
    excluded_ranges: list[ExcludedVisualRange],
    signals: list[ChangeSignal],
    output_dir: Path,
    config: VisualConfig,
    ffmpeg: str,
) -> list[Frame]:
    """Reserve change frames first, then fill sparse anchors and deduplicate."""
    points = _select_points(segment, signals, excluded_ranges, config)
    frames: list[Frame] = []
    for group in _batch_groups(points):
        if len(group) == 1:
            point = group[0]
            frames.append(
                _extract_frame(
                    video,
                    point.timestamp_ms,
                    segment.segment_id,
                    output_dir,
                    ffmpeg,
                    point.reason,
                    signal_id=point.signal_id,
                    tolerance_ms=config.frame_fallback_tolerance_ms,
                )
            )
            continue
        batch = _extract_frames_batch(
            video, group, segment.segment_id, output_dir, ffmpeg
        )
        if batch is not None:
            frames.extend(batch)
            continue
        frames.extend(
            _extract_frame(
                video,
                point.timestamp_ms,
                segment.segment_id,
                output_dir,
                ffmpeg,
                point.reason,
                signal_id=point.signal_id,
                tolerance_ms=config.frame_fallback_tolerance_ms,
            )
            for point in group
        )

    # A change frame extracted far from its target must not be used as evidence.
    frames = [
        frame
        for frame in frames
        if not (frame.reason == "change" and frame.approximate)
    ]
    priority = {"change": 0, "anchor": 1, "representative": 2}
    deduped: dict[int, Frame] = {}
    for frame in frames:
        existing = deduped.get(frame.timestamp_ms)
        if existing is None or priority.get(frame.reason, 9) < priority.get(existing.reason, 9):
            deduped[frame.timestamp_ms] = frame
    return sorted(deduped.values(), key=lambda frame: frame.timestamp_ms)


_MODEL_FRAME_JPEG_QUALITY_DEFAULT = 77


def _model_frame_jpeg_quality(config) -> int:
    """Map FFmpeg qscale (2..31, lower is better) to OpenCV JPEG quality (1..100).

    Calibrated on sampled frames: FFmpeg q4 had median PSNR ~45.5 while
    OpenCV q75 gave ~46.0 at a smaller file, so the linear mapping
    101 - 6 * qscale (default q4 -> 77, clamped to 1..100) matches quality.
    """
    return max(1, min(100, 101 - 6 * int(config.model_frame_jpeg_quality)))


def _model_frame_path(
    output_dir: Path,
    frame_file: str,
    max_width: int = 0,
    jpeg_quality: int = _MODEL_FRAME_JPEG_QUALITY_DEFAULT,
) -> Path:
    stem = Path(frame_file).stem
    variant = f"{stem}_w{max(0, int(max_width))}_q{int(jpeg_quality)}.jpg"
    return (Path(output_dir) / "frames_model" / variant).resolve()


def _prepare_model_frame(
    source: Path, output_dir: Path, config: VisualConfig, ffmpeg: str
) -> Path:
    """Create a smaller JPEG copy used only for model upload; keep evidence original.

    Compression runs in-process with OpenCV/NumPy instead of spawning one
    ffmpeg process per frame. The target name encodes the effective width and
    JPEG quality so a config change never reuses a stale copy; writes go
    through a temporary file + os.replace for thread safety.
    """
    if not config.enable_model_frame_compression:
        return source
    max_width = max(0, int(config.model_frame_max_width))
    quality = _model_frame_jpeg_quality(config)
    target = _model_frame_path(output_dir, source.name, max_width, quality)
    try:
        source_stat = source.stat()
    except OSError:
        return source
    try:
        target_stat = target.stat()
    except OSError:
        target_stat = None
    if (
        target_stat is not None
        and target_stat.st_size > 0
        and target_stat.st_mtime >= source_stat.st_mtime
    ):
        return target

    try:
        import cv2
    except ImportError:
        return source
    image = _imread_image(source, cv2.IMREAD_COLOR)
    if image is None:
        return source
    height, width = image.shape[:2]
    target_width = min(max_width, width) if max_width > 0 else width
    if target_width < width and width > 0:
        target_height = max(1, int(round(height * target_width / width)))
        image = cv2.resize(
            image,
            (target_width, target_height),
            interpolation=cv2.INTER_AREA,
        )
    if not _write_jpeg(target, image, quality):
        return source
    increment("model_frame_compressed")
    return target


_GRID_COLUMNS = 2
_GRID_ROWS = 2
_GRID_WIDTH = 1920
_GRID_HEIGHT = 1080
_GRID_CELL_WIDTH = _GRID_WIDTH // _GRID_COLUMNS
_GRID_CELL_HEIGHT = _GRID_HEIGHT // _GRID_ROWS
_NEAR_DUPLICATE_SIZE = 32


def _imread_image(path: Path, flags: int):
    """Read an image through imdecode so Windows non-ASCII paths work."""
    try:
        import cv2
        import numpy as np
    except ImportError:
        return None
    try:
        data = np.fromfile(str(path), dtype=np.uint8)
    except OSError:
        return None
    if data.size == 0:
        return None
    return cv2.imdecode(data, flags)


def _write_jpeg(path: Path, image, quality: int = 92) -> bool:
    """Write a JPEG through imencode so Windows non-ASCII paths work.

    Encoded bytes are written to a sibling temporary file and then replaced
    into place atomically, so concurrent writers never expose a partial JPEG.
    """
    try:
        import cv2
    except ImportError:
        return False
    ok, encoded = cv2.imencode(
        ".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, int(quality)]
    )
    if not ok:
        return False
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
        )
        os.close(descriptor)
    except OSError:
        return False
    temporary = Path(temporary_name)
    try:
        encoded.tofile(str(temporary))
        os.replace(str(temporary), str(path))
    except OSError:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        return False
    return True


def _near_duplicate_signature(path: Path):
    """Small grayscale thumbnail used to detect near-identical frames."""
    try:
        import cv2
        import numpy as np
    except ImportError:
        return None
    image = _imread_image(path, cv2.IMREAD_GRAYSCALE)
    if image is None:
        return None
    small = cv2.resize(
        image,
        (_NEAR_DUPLICATE_SIZE, _NEAR_DUPLICATE_SIZE),
        interpolation=cv2.INTER_AREA,
    )
    return small.astype(np.float32) / 255.0


def _filter_near_duplicates(
    pending: list[tuple[Frame, Path]], config
) -> tuple[list[tuple[Frame, Path]], dict[str, str]]:
    """Drop near-identical frames from model input and map them to a representative."""
    if len(pending) < 2 or not config.enable_near_duplicate_filter:
        return pending, {}
    try:
        import numpy as np
    except ImportError:
        return pending, {}
    unique: list[tuple[Frame, Path]] = []
    signatures = []
    duplicate_of: dict[str, str] = {}
    for frame, path in pending:
        signature = _near_duplicate_signature(path)
        match = None
        if signature is not None:
            for representative, representative_signature in signatures:
                if representative_signature is None:
                    continue
                if (
                    float(np.mean(np.abs(signature - representative_signature)))
                    <= config.near_duplicate_max_diff
                ):
                    match = representative
                    break
        if match is not None:
            duplicate_of[frame.frame_id] = match.frame_id
            continue
        unique.append((frame, path))
        signatures.append((frame, signature))
    if duplicate_of:
        increment("near_duplicate_frames_filtered", len(duplicate_of))
    return unique, duplicate_of


def _grid_path(output_dir: Path, batch: list[tuple[Frame, Path]]) -> Path:
    first = batch[0][0].frame_id
    return (Path(output_dir) / "frames_grid" / f"grid_{first}_{len(batch)}.jpg").resolve()


def _draw_grid_label(canvas, cell_x: int, cell_y: int, frame: Frame, cv2) -> None:
    text = f"{frame.frame_id} {frame.timestamp_ms}ms"
    font = cv2.FONT_HERSHEY_SIMPLEX
    scale = 0.72
    thickness = 2
    (text_width, text_height), baseline = cv2.getTextSize(text, font, scale, thickness)
    pad = 6
    cv2.rectangle(
        canvas,
        (cell_x, cell_y),
        (cell_x + text_width + pad * 2, cell_y + text_height + baseline + pad),
        (0, 0, 0),
        -1,
    )
    cv2.putText(
        canvas,
        text,
        (cell_x + pad, cell_y + text_height + pad // 2),
        font,
        scale,
        (255, 255, 255),
        thickness,
        cv2.LINE_AA,
    )


def _compose_grid(
    batch: list[tuple[Frame, Path]], config, output_dir: Path, ffmpeg: str
) -> Path | None:
    """Compose up to four frames into a fixed 1920x1080 2x2 contact sheet."""
    try:
        import cv2
        import numpy as np
    except ImportError:
        return None
    if not 2 <= len(batch) <= _GRID_COLUMNS * _GRID_ROWS:
        return None
    canvas = np.full((_GRID_HEIGHT, _GRID_WIDTH, 3), 24, dtype=np.uint8)
    for index in range(_GRID_COLUMNS * _GRID_ROWS):
        column = index % _GRID_COLUMNS
        row = index // _GRID_COLUMNS
        cell_x = column * _GRID_CELL_WIDTH
        cell_y = row * _GRID_CELL_HEIGHT
        if index >= len(batch):
            cv2.putText(
                canvas,
                "empty",
                (cell_x + 16, cell_y + 36),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.8,
                (140, 140, 140),
                2,
                cv2.LINE_AA,
            )
        else:
            frame, path = batch[index]
            model_path = _prepare_model_frame(path, output_dir, config, ffmpeg)
            image = _imread_image(model_path, cv2.IMREAD_COLOR)
            if image is None:
                image = _imread_image(path, cv2.IMREAD_COLOR)
            if image is None:
                return None
            height, width = image.shape[:2]
            scale = min(_GRID_CELL_WIDTH / width, _GRID_CELL_HEIGHT / height)
            target_width = max(1, int(round(width * scale)))
            target_height = max(1, int(round(height * scale)))
            resized = cv2.resize(
                image, (target_width, target_height), interpolation=cv2.INTER_AREA
            )
            x = cell_x + (_GRID_CELL_WIDTH - target_width) // 2
            y = cell_y + (_GRID_CELL_HEIGHT - target_height) // 2
            canvas[y : y + target_height, x : x + target_width] = resized
            _draw_grid_label(canvas, cell_x, cell_y, frame, cv2)
        cv2.rectangle(
            canvas,
            (cell_x, cell_y),
            (cell_x + _GRID_CELL_WIDTH - 1, cell_y + _GRID_CELL_HEIGHT - 1),
            (90, 90, 90),
            2,
        )
    target = _grid_path(output_dir, batch)
    target.parent.mkdir(parents=True, exist_ok=True)
    if not _write_jpeg(target, canvas):
        return None
    increment("model_frame_grids")
    return target


def _describe_frame(
    client: DashScopeClient,
    config,
    path: Path,
    timestamp_ms: int,
    output_dir: Path,
    ffmpeg: str,
    *,
    count_request: bool = True,
) -> str:
    if count_request:
        increment("frame_description_requests")
    increment("model_attempts")
    model_path = _prepare_model_frame(path, output_dir, config, ffmpeg)
    prompt = (
        f"这是视频第 {timestamp_ms / 1000:.2f} 秒的画面。"
        "请客观描述看到的场景、人物、动作、物体和文字，"
        "不要推测剧情，用一到两句话回答。"
    )
    try:
        return client.call_vision(
            model_path, prompt, f"第 {timestamp_ms} ms 画面描述"
        )
    except Exception:
        if model_path != path:
            # A malformed/transient upload of the compressed copy must not
            # lose the frame; retry the original evidence image.
            return client.call_vision(
                path, prompt, f"第 {timestamp_ms} ms 画面描述"
            )
        raise


def _batch_descriptions(payload, frame_ids: list[str]) -> dict[str, str]:
    descriptions: dict[str, str] = {}
    if not isinstance(payload, list):
        return descriptions
    required = set(frame_ids)
    for item in payload:
        if not isinstance(item, dict):
            continue
        frame_id = item.get("frame_id")
        description = item.get("description")
        if (
            isinstance(frame_id, str)
            and frame_id in required
            and frame_id not in descriptions
            and isinstance(description, str)
            and description.strip()
        ):
            descriptions[frame_id] = description.strip()
    return descriptions


def _describe_frames_separate(
    client: DashScopeClient,
    batch: list[tuple[Frame, Path]],
    config,
    output_dir: Path,
    ffmpeg: str,
) -> dict[str, str]:
    """Describe one batch with tagged images and a strict JSON-array contract."""
    if not batch:
        return {}
    increment("frame_description_batches")
    increment("frame_description_requests", len(batch))
    increment("model_attempts")
    segments: list[tuple[str, object]] = []
    for frame, path in batch:
        model_path = _prepare_model_frame(path, output_dir, config, ffmpeg)
        segments.append(("text", f"帧 {frame.frame_id}（{frame.timestamp_ms} ms）："))
        # Pass the Path; vision_messages turns it into a base64 data URI.
        segments.append(("image", model_path))
    frame_ids = [frame.frame_id for frame, _ in batch]
    segments.append(
        (
            "text",
            (
                f"请按顺序客观描述以上 {len(batch)} 张视频帧，每张一到两句话，"
                "描述场景、人物、动作、物体和文字，不要推测剧情。\n"
                f"必须恰好覆盖这些 frame_id：{', '.join(frame_ids)}。\n"
                "只输出 JSON 数组，不要 Markdown，不要解释，格式：\n"
                '[{"frame_id":"f00000000","description":"…"}]'
            ),
        )
    )
    messages = _vision_messages(segments)
    try:
        text = client.call_messages(
            messages,
            f"批量帧描述 {len(batch)} 张",
            max_tokens=min(2048, max(512, 160 * len(batch))),
        )
        payload = load_json_value(text)
    except Exception as error:
        if is_model_not_configured(error):
            # Missing model/key: never degrade into per-frame fallbacks.
            raise
        # Fall back to per-frame requests for the whole batch.
        payload = None
    descriptions = _batch_descriptions(payload, frame_ids)

    # Only retry missing frames; a malformed whole batch naturally retries all.
    for frame, path in batch:
        if frame.frame_id in descriptions:
            continue
        descriptions[frame.frame_id] = _describe_frame(
            client,
            config,
            path,
            frame.timestamp_ms,
            output_dir,
            ffmpeg,
            count_request=False,
        )
    return descriptions


def _describe_frames_grid(
    client: DashScopeClient,
    batch: list[tuple[Frame, Path]],
    config,
    output_dir: Path,
    ffmpeg: str,
) -> dict[str, str]:
    """Describe a fixed 2x2 contact sheet, falling back to separate images."""
    grid = _compose_grid(batch, config, output_dir, ffmpeg)
    if grid is None:
        return _describe_frames_separate(client, batch, config, output_dir, ffmpeg)
    increment("frame_description_batches")
    increment("frame_description_requests")
    increment("model_attempts")
    frame_ids = [frame.frame_id for frame, _ in batch]
    prompt = (
        f"这是一张 2×2 视频帧拼图，共包含 {len(batch)} 帧，其余为空白格。\n"
        "排列顺序为左上、右上、左下、右下；每格左上角标注了 frame_id 和毫秒时间。\n"
        f"必须恰好覆盖这些 frame_id：{', '.join(frame_ids)}。\n"
        "请逐格客观描述每帧的场景、人物、动作、物体和文字，每帧一到两句话，"
        "不要推测剧情，不要描述空白格；每格左上角的 frame_id 和毫秒时间是系统标签，"
        "不要把它当作画面内容描述。\n"
        "只输出 JSON 数组，不要 Markdown，不要解释，格式：\n"
        '[{"frame_id":"f00000000","description":"…"}]'
    )
    messages = _vision_messages([("image", grid), ("text", prompt)])
    try:
        text = client.call_messages(
            messages,
            f"拼图帧描述 {len(batch)} 张",
            max_tokens=min(2048, max(1024, 200 * len(batch))),
        )
        payload = load_json_value(text)
    except Exception as error:
        if is_model_not_configured(error):
            raise
        payload = None
    descriptions = _batch_descriptions(payload, frame_ids)
    for frame, path in batch:
        if frame.frame_id in descriptions:
            continue
        descriptions[frame.frame_id] = _describe_frame(
            client,
            config,
            path,
            frame.timestamp_ms,
            output_dir,
            ffmpeg,
            count_request=False,
        )
    return descriptions


def _describe_frames_batch(
    client: DashScopeClient,
    batch: list[tuple[Frame, Path]],
    config,
    output_dir: Path,
    ffmpeg: str,
) -> dict[str, str]:
    if config.describe_layout == "grid" and len(batch) > 1:
        return _describe_frames_grid(client, batch, config, output_dir, ffmpeg)
    return _describe_frames_separate(client, batch, config, output_dir, ffmpeg)


def _describe_frames(
    client,
    pending: list[tuple[Frame, Path]],
    config,
    output_dir: Path,
    ffmpeg: str,
) -> tuple[list[str], dict[str, str]]:
    """Describe pending frames per segment; near-duplicates reuse a representative."""
    if not pending:
        return [], {}
    original = pending
    pending, duplicate_of = _filter_near_duplicates(pending, config)
    batch_size = (
        4 if config.describe_layout == "grid" else max(1, config.describe_batch_size)
    )
    results: dict[str, str] = {}
    if batch_size == 1:
        workers = min(max(1, config.describe_concurrency), len(pending))
        if workers == 1:
            for frame, path in pending:
                results[frame.frame_id] = _describe_frame(
                    client, config, path, frame.timestamp_ms, output_dir, ffmpeg
                )
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {
                    submit_with_context(
                        pool, _describe_frame, client, config, path, frame.timestamp_ms,
                        output_dir, ffmpeg,
                    ): frame.frame_id
                    for frame, path in pending
                }
                for future in as_completed(futures):
                    results[futures[future]] = future.result()
    else:
        batches = [
            pending[index : index + batch_size]
            for index in range(0, len(pending), batch_size)
        ]
        workers = min(max(1, config.describe_concurrency), len(batches))
        if workers == 1:
            for batch in batches:
                results.update(_describe_frames_batch(client, batch, config, output_dir, ffmpeg))
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {
                    submit_with_context(
                        pool, _describe_frames_batch, client, batch, config, output_dir, ffmpeg
                    ): index
                    for index, batch in enumerate(batches)
                }
                for future in as_completed(futures):
                    results.update(future.result())

    for duplicate, representative in duplicate_of.items():
        results[duplicate] = results[representative]
    return [results[frame.frame_id] for frame, _ in original], duplicate_of


_CACHE_FILE = "cache/frame_descriptions.json"
_FRAME_PROMPT_VERSION = "frame-description-v2"
_SUMMARY_PROMPT_VERSION = "summary-signals-v1"
_AUDIT_FILE = "debug/visual_change_audit.json"


def _load_frame_cache(output_dir: Path) -> dict[str, dict]:
    return load_cache(output_dir, _CACHE_FILE)


def _save_frame_cache(output_dir: Path, updates: dict[str, dict]) -> None:
    merge_cache(output_dir, _CACHE_FILE, updates)


def _model_name(config) -> str:
    """Effective vision model for cache fingerprints.

    The gateway's configured model wins (so a change in the settings panel
    invalidates cached descriptions); the deprecated config value is the
    fallback when no gateway is bootstrapped (tests, offline helpers).
    """

    return resolved_model("vision", config.dashscope_model)


def _frame_fingerprint(path: Path, timestamp_ms: int, config) -> str:
    return fingerprint(
        dict(
            sha256=file_sha256(path),
            timestamp_ms=timestamp_ms,
            model=_model_name(config),
            temperature=config.model_temperature,
            prompt=_FRAME_PROMPT_VERSION,
            namespace=config.cache_namespace,
            layout=config.describe_layout,
            compression=dict(
                enabled=config.enable_model_frame_compression,
                max_width=config.model_frame_max_width,
                jpeg_quality=config.model_frame_jpeg_quality,
            ),
        )
    )


def _summary_fingerprint(segment, frames, config) -> str:
    return fingerprint(
        dict(
            segment=asdict(segment),
            frames=[
                dict(
                    frame_id=frame.frame_id,
                    timestamp_ms=frame.timestamp_ms,
                    description=frame.description,
                    reason=frame.reason,
                    change_signal_id=frame.change_signal_id,
                    near_duplicate_of=frame.near_duplicate_of,
                )
                for frame in frames
            ],
            model=_model_name(config),
            temperature=config.model_temperature,
            prompt=_SUMMARY_PROMPT_VERSION,
            policy=POLICY_VERSION,
            minimum_confidence=config.change_min_confidence,
            minimum_span=validate_policy(config),
            maximum_gap=config.change_max_frame_gap_ms,
            namespace=config.cache_namespace,
        )
    )


def _cached_summary(entry, segment, frames, config):
    try:
        result = entry["result"]
        if fingerprint(result) != entry["result_sha256"] or not isinstance(result["audit"], list):
            return None
        payload = dict(
            summary=result["summary"],
            changes=[
                dict(
                    start_ms=change["span"]["start_ms"],
                    end_ms=change["span"]["end_ms"],
                    description=change["description"],
                    frame_ids=change["frame_ids"],
                    confidence=change["confidence"],
                )
                for change in result["changes"]
            ],
        )
        summary, changes, _ = parse_summary(payload, segment, frames, config)
        if [asdict(change) for change in changes] != result["changes"]:
            return None
        return summary, changes, result["audit"]
    except (KeyError, TypeError, ValueError, RuntimeError):
        return None


def _record_change_audit(output_dir, segment, changes, decisions, config, source):
    increment("visual_changes_accepted", len(changes))
    increment("visual_changes_rejected", sum(d.get("status") == "rejected" for d in decisions))
    data = dict(
        segment_span=asdict(segment.span),
        policy=POLICY_VERSION,
        source=source,
        minimum_confidence=config.change_min_confidence,
        minimum_span_ms=validate_policy(config),
        maximum_frame_gap_ms=config.change_max_frame_gap_ms,
        model=_model_name(config),
        temperature=config.model_temperature,
        accepted=[asdict(change) for change in changes],
        decisions=decisions,
    )
    with LOCK:
        audit = load_cache(output_dir, _AUDIT_FILE)
        if not isinstance(audit.get("segments"), dict):
            audit = dict(time_unit="ms", segments={})
        audit["segments"][segment.segment_id] = data
        atomic_json(output_dir / _AUDIT_FILE, audit)


def _summarize_descriptions(
    client: DashScopeClient,
    config,
    segment: Segment,
    frames: list[Frame],
    *,
    change_signals: list[ChangeSignal],
    audit=None,
) -> tuple[str, list[VisualChange]]:
    increment("summary_requests")
    increment("model_attempts")
    lines = []
    for frame in frames:
        signal = f" signal={frame.change_signal_id}" if frame.change_signal_id else ""
        duplicate = (
            f" near_duplicate_of={frame.near_duplicate_of}"
            if frame.near_duplicate_of
            else ""
        )
        lines.append(
            f"[{frame.frame_id} {frame.timestamp_ms} ms reason={frame.reason}{signal}{duplicate}] "
            f"{frame.description or '（无描述）'}"
        )
    prompt = (
        f"以下是一个视频镜头内按时间排序的帧描述，镜头区间为 "
        f"{segment.span.start_ms}–{segment.span.end_ms} ms。\n"
        "请完成两件事：\n"
        "1. 用一到三句话概括这个镜头的内容，不超过 80 字；\n"
        "2. 找出画面发生明显变化的时间段，给出区间、变化描述和支撑这次变化的帧。\n"
        "判断标准：主体、动作、场景、构图或画面内容发生可见变化；"
        "同一主体的轻微位移、镜头抖动、光照差异或压缩噪点不算变化。\n"
        "标记为 reason=change 的帧是系统按帧差选出的变化点；"
        "同一 signal= 的前后帧应优先作为一次变化的证据。\n"
        "变化必须由至少两帧共同体现（前后对比），frame_ids 只能引用给出的帧 id；"
        "没有明显变化就让 changes 为空数组。\n"
        "只输出 JSON，不要 Markdown 代码块，格式为：\n"
        '{"summary": "…", "changes": [{"start_ms": 0, "end_ms": 2000, '
        '"frame_ids": ["f00000000", "f00002000"], "description": "…", "confidence": 0.9}]}\n'
        "confidence 为 0 到 1 的自评支持度，不是准确率；证据弱时不要输出变化。"
        "必须明确引用变化前后的已知帧，不要为无证据的变化补帧。"
        f"引用帧的首尾时间至少相隔 {validate_policy(config)} ms，"
        f"相邻证据帧间隔不超过 {config.change_max_frame_gap_ms} ms。\n"
        "要求：每条变化描述不超过 40 字；时间单位为毫秒，"
        "changes 按时间排序、互不重叠且 start_ms < end_ms，"
        f"全部落在 {segment.span.start_ms}–{segment.span.end_ms} 之间；"
        "只依据帧描述作答，不要编造。\n\n"
        f"各帧描述：\n" + "\n".join(lines)
    )
    text = client.call_text(prompt, "镜头汇总")
    payload = load_json_object(text)
    if payload is None:
        raise RuntimeError("Visual model summary is not valid JSON; refusing to report no changes")
    summary, changes, decisions = parse_summary(payload, segment, frames, config)
    if audit is not None:
        audit.extend(decisions)
    return summary, changes


def _vision_client(api_keys: ApiKeys, config: VisualConfig) -> DashScopeClient:
    """Gateway-backed vision client.

    `api_keys` is kept for signature compatibility and ignored: the key, model
    and endpoint come from storage/model_settings.json through the gateway.
    A missing vision configuration raises ModelNotConfiguredError here rather
    than degrading silently.
    """

    ensure_models_configured("vision")
    return DashScopeClient(
        "",
        _model_name(config),
        temperature=config.model_temperature,
        max_retries=config.model_max_retries,
        backoff_ms=config.model_retry_backoff_ms,
    )


@timed("visual.summarize_segment")
def summarize_segment(
    segment: Segment,
    frames: list[Frame],
    output_dir: Path,
    config: VisualConfig,
    api_keys: ApiKeys,
    change_signals: list[ChangeSignal] | None = None,
    ffmpeg: str = "ffmpeg",
) -> VisualSegment:
    """Describe frames and summarize one visual segment with cache support."""
    validate_policy(config)
    change_signals = change_signals or []
    ordered = sorted(frames, key=lambda frame: (frame.timestamp_ms, frame.frame_id))
    frame_cache = _load_frame_cache(output_dir)

    described: list[Frame] = []
    pending: list[tuple[Frame, Path]] = []
    fingerprints = {}
    for frame in ordered:
        if frame.description is not None or frame.file is None:
            if not isinstance(frame.description, str) or not frame.description.strip():
                raise RuntimeError(f"Missing frame description: {frame.frame_id}")
            described.append(frame)
            continue
        path = (output_dir / frame.file).resolve()
        fingerprints[frame.file] = _frame_fingerprint(path, frame.timestamp_ms, config)
        entry = frame_cache.get(frame.file)
        if (
            isinstance(entry, dict)
            and entry.get("fingerprint") == fingerprints[frame.file]
            and entry.get("size") == path.stat().st_size
            and isinstance(entry.get("description"), str)
            and entry["description"].strip()
        ):
            increment("cache_hits")
            cached_duplicate = entry.get("near_duplicate_of")
            if not isinstance(cached_duplicate, str) or not cached_duplicate.strip():
                cached_duplicate = None
            described.append(
                replace(
                    frame,
                    description=entry["description"],
                    near_duplicate_of=cached_duplicate,
                )
            )
            continue
        pending.append((frame, path))

    increment("cache_misses", len(pending))

    if pending:
        client = _vision_client(api_keys, config)
        updates = {}
        texts, duplicate_of = _describe_frames(
            client, pending, config, output_dir, ffmpeg
        )
        for (frame, path), text in zip(pending, texts):
            if not text.strip():
                raise RuntimeError(f"Empty model frame description: {frame.frame_id}")
            described.append(
                replace(
                    frame,
                    description=text,
                    near_duplicate_of=duplicate_of.get(frame.frame_id),
                )
            )
            updates[frame.file] = {
                "size": path.stat().st_size,
                "fingerprint": fingerprints[frame.file],
                "description": text,
                "near_duplicate_of": duplicate_of.get(frame.frame_id),
            }
        _save_frame_cache(output_dir, updates)
        described.sort(key=lambda frame: frame.timestamp_ms)

    key = _summary_fingerprint(segment, described, config)
    cached = (
        _cached_summary(
            load_cache(output_dir, "cache/segment_summaries.json").get(key),
            segment,
            described,
            config,
        )
        if config.enable_summary_cache
        else None
    )
    if cached is not None:
        increment("summary_cache_hits")
        summary, changes, decisions = cached
        source = "cache"
    else:
        increment("summary_cache_misses")
        decisions = []
        client = _vision_client(api_keys, config)
        summary, changes = _summarize_descriptions(
            client,
            config,
            segment,
            described,
            change_signals=change_signals,
            audit=decisions,
        )
        source = "model"
        if config.enable_summary_cache:
            result = dict(
                summary=summary,
                changes=[asdict(change) for change in changes],
                audit=decisions,
            )
            merge_cache(
                output_dir,
                "cache/segment_summaries.json",
                {key: dict(result=result, result_sha256=fingerprint(result))},
            )
    _record_change_audit(output_dir, segment, changes, decisions, config, source)
    return VisualSegment(
        segment_id=segment.segment_id,
        span=segment.span,
        frames=described,
        summary=summary,
        changes=changes,
        status="ok",
        change_signals=change_signals,
    )


@dataclass(frozen=True)
class PreparedSegment:
    segment: Segment
    frames: list[Frame]
    signals: list[ChangeSignal]


@dataclass(frozen=True)
class PreparedVisual:
    segments: list[Segment]
    prepared: list[PreparedSegment]
    excluded_ranges: list[ExcludedVisualRange]
    signals: list[ChangeSignal]


def prepare_visual(
    video: Track,
    output_dir: Path,
    config: VisualConfig,
    ffmpeg: str,
) -> PreparedVisual:
    """Run all local visual work: segmentation, stats, exclusions, signals, frames."""
    validate_policy(config)
    atomic_json(
        output_dir / _AUDIT_FILE, dict(time_unit="ms", segments={})
    )
    detected = detect_segments(video, config)
    scene_cuts = [segment.span.start_ms for segment in detected[1:]]
    stats = scan_frame_stats(video, config, ffmpeg)
    segments = refine_segments(detected, stats, config)

    excluded_ranges = []
    if config.enable_black_detection:
        excluded_ranges.extend(detect_black_ranges(video, config, ffmpeg))
    if config.enable_unusable_detection:
        excluded_ranges.extend(unusable_ranges_from_stats(stats, video, config))
    excluded_ranges = _merge_excluded_ranges(excluded_ranges)

    signals = build_change_signals(
        stats, scene_cuts, segments, video, excluded_ranges, config
    )
    increment("change_signals", len(signals))

    prepared: list[PreparedSegment] = []
    for segment in segments:
        segment_signals = [
            signal for signal in signals if signal.segment_id == segment.segment_id
        ]
        frames = sample_frames(
            video,
            segment,
            excluded_ranges,
            segment_signals,
            output_dir,
            config,
            ffmpeg,
        )
        frames.sort(key=lambda frame: frame.timestamp_ms)
        if frames:
            increment("frames_sampled", len(frames))
            increment(
                "change_frames",
                sum(1 for frame in frames if frame.reason == "change"),
            )
        prepared.append(PreparedSegment(segment, frames, segment_signals))
    return PreparedVisual(
        segments=segments,
        prepared=prepared,
        excluded_ranges=excluded_ranges,
        signals=signals,
    )


def build_frames_manifest(
    prepared_visual: PreparedVisual,
    config: VisualConfig,
    *,
    source_video: str,
    duration_ms: int,
    has_audio: bool,
    generated_at: str | None = None,
) -> dict:
    selected: dict[str, list[str]] = {}
    for item in prepared_visual.prepared:
        for frame in item.frames:
            if frame.change_signal_id:
                selected.setdefault(frame.change_signal_id, []).append(frame.frame_id)
    updated_signals = [
        replace(
            signal,
            selected_frame_ids=tuple(selected.get(signal.signal_id, ())),
            pair_complete=len(selected.get(signal.signal_id, ())) >= 2,
        )
        for signal in prepared_visual.signals
    ]
    by_id = {signal.signal_id: signal for signal in updated_signals}
    segments = []
    signal_total = pair_complete = single_frame = without_frames = 0
    for item in prepared_visual.prepared:
        segment_signals = [
            by_id[signal.signal_id]
            for signal in item.signals
            if signal.signal_id in by_id
        ]
        signal_total += len(segment_signals)
        pair_complete += sum(1 for signal in segment_signals if signal.pair_complete)
        single_frame += sum(
            1 for signal in segment_signals if len(signal.selected_frame_ids) == 1
        )
        without_frames += sum(
            1 for signal in segment_signals if not signal.selected_frame_ids
        )
        segments.append(
            {
                "segment_id": item.segment.segment_id,
                "span": asdict(item.segment.span),
                "status": "ok" if item.frames else "no_usable_frames",
                "frames": [asdict(frame) for frame in item.frames],
                "change_signals": [asdict(signal) for signal in segment_signals],
            }
        )
    return {
        "schema_version": "1.0",
        "time_unit": "ms",
        "mode": "frames_only",
        "source_video": source_video,
        "duration_ms": duration_ms,
        "has_audio": has_audio,
        "generated_at_utc": generated_at
        or datetime.now(timezone.utc).isoformat(),
        "settings": {
            "frame_interval_ms": config.frame_interval_ms,
            "scan_interval_ms": config.scan_interval_ms,
            "max_segment_ms": config.max_segment_ms,
            "target_segment_ms": config.target_segment_ms,
            "max_frames_per_segment": config.max_frames_per_segment,
            "max_change_signals_per_segment": config.max_change_signals_per_segment,
            "max_change_frames_per_segment": config.max_change_frames_per_segment,
            "change_min_span_ms": config.change_min_span_ms,
            "change_peak_min_gap_ms": config.change_peak_min_gap_ms,
            "scene_cut_guard_ms": config.scene_cut_guard_ms,
        },
        "sampling": {
            "frames_total": sum(len(item.frames) for item in prepared_visual.prepared),
            "frames_anchor": sum(
                1 for item in prepared_visual.prepared for frame in item.frames
                if frame.reason == "anchor"
            ),
            "frames_change": sum(
                1 for item in prepared_visual.prepared for frame in item.frames
                if frame.reason == "change"
            ),
            "frames_representative": sum(
                1 for item in prepared_visual.prepared for frame in item.frames
                if frame.reason == "representative"
            ),
            "signals_total": signal_total,
            "signals_pair_complete": pair_complete,
            "signals_single_frame": single_frame,
            "signals_without_frames": without_frames,
        },
        "segments": segments,
        "excluded_ranges": [asdict(item) for item in prepared_visual.excluded_ranges],
    }


def analyze_visual(
    video: Track,
    output_dir: Path,
    config: VisualConfig,
    ffmpeg: str,
    api_keys: ApiKeys,
) -> VisualResult:
    prepared_visual = prepare_visual(video, output_dir, config, ffmpeg)
    segments = prepared_visual.segments
    signals = prepared_visual.signals
    excluded_ranges = prepared_visual.excluded_ranges
    prepared = [
        (item.segment, item.frames, item.signals)
        for item in prepared_visual.prepared
        if item.frames
    ]
    empty_results: dict[str, VisualSegment] = {
        item.segment.segment_id: VisualSegment(
            segment_id=item.segment.segment_id,
            span=item.segment.span,
            frames=[],
            summary="该时段无可用画面（黑屏/纯色/失焦/冻结）。",
            changes=[],
            status="no_usable_frames",
            change_signals=item.signals,
        )
        for item in prepared_visual.prepared
        if not item.frames
    }

    workers = min(max(1, config.segment_concurrency), len(prepared))
    summarized: dict[str, VisualSegment] = {}
    if prepared:
        if workers <= 1:
            for segment, frames, segment_signals in prepared:
                summarized[segment.segment_id] = summarize_segment(
                    segment, frames, output_dir, config, api_keys,
                    change_signals=segment_signals, ffmpeg=ffmpeg,
                )
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {
                    submit_with_context(
                        pool,
                        summarize_segment,
                        segment,
                        frames,
                        output_dir,
                        config,
                        api_keys,
                        segment_signals,
                        ffmpeg,
                    ): segment.segment_id
                    for segment, frames, segment_signals in prepared
                }
                for future, segment_id in futures.items():
                    summarized[segment_id] = future.result()

    results_by_id = dict(empty_results)
    results_by_id.update(summarized)
    results = [
        results_by_id[segment.segment_id]
        for segment in segments
        if segment.segment_id in results_by_id
    ]

    selected: dict[str, list[str]] = {}
    for visual_segment in results:
        for frame in visual_segment.frames:
            if frame.change_signal_id:
                selected.setdefault(frame.change_signal_id, []).append(frame.frame_id)
    updated_signals = [
        replace(
            signal,
            selected_frame_ids=tuple(selected.get(signal.signal_id, ())),
            pair_complete=len(selected.get(signal.signal_id, ())) >= 2,
        )
        for signal in signals
    ]
    updated_by_id = {signal.signal_id: signal for signal in updated_signals}
    results = [
        replace(
            visual_segment,
            change_signals=[
                updated_by_id[signal.signal_id]
                for signal in visual_segment.change_signals
                if signal.signal_id in updated_by_id
            ],
        )
        for visual_segment in results
    ]
    return VisualResult(
        segments=results,
        excluded_ranges=excluded_ranges,
        change_signals=updated_signals,
        status="ok",
    )
