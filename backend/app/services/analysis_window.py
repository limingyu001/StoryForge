"""Windowed analysis reads and per-asset cards.

These helpers deliberately return only the fields the director/editor agents
need. They never expose filesystem paths and never copy a whole
``analysis_detail.json`` into a response.
"""

from __future__ import annotations

from typing import Any, Iterable

from app.schemas.analysis import (
    AnalysisSpanRead,
    AnalysisWindowAudioEventRead,
    AnalysisWindowChangeRead,
    AnalysisWindowFrameRead,
    AnalysisWindowMomentRead,
    AnalysisWindowRead,
    AnalysisWindowSceneRead,
    AnalysisWindowUtteranceRead,
    AssetCardHighlightRead,
    AssetCardRead,
    AssetCardStatsRead,
    AssetCardStructureRead,
)

_DEFAULT_CARD_CHARS = 200
_CARD_STRUCTURE_LIMIT = 8
_CARD_HIGHLIGHT_LIMIT = 5
_WINDOW_SCENE_LIMIT = 20
_WINDOW_MOMENT_LIMIT = 20
_WINDOW_UTTERANCE_LIMIT = 10
_WINDOW_AUDIO_EVENT_LIMIT = 20
_WINDOW_CHANGE_LIMIT = 20
_WINDOW_MAX_FRAMES_LIMIT = 8
_TEXT_PREVIEW_CHARS = 400
_SUMMARY_PREVIEW_CHARS = 300


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _as_str(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _truncate(value: Any, limit: int) -> str:
    text = _as_str(value)
    if limit > 0 and len(text) > limit:
        return text[:limit] + "…"
    return text


def _span(value: Any) -> AnalysisSpanRead | None:
    data = _dict(value)
    start = _as_int(data.get("start_ms"))
    end = _as_int(data.get("end_ms"))
    if start is None or end is None or end < start:
        return None
    return AnalysisSpanRead(start_ms=start, end_ms=end)


def _overlaps(span: AnalysisSpanRead, start_ms: int, end_ms: int) -> bool:
    return span.start_ms < end_ms and span.end_ms > start_ms


def _pointer(*parts: Any) -> str:
    escaped = [str(part).replace("~", "~0").replace("/", "~1") for part in parts]
    return "/" + "/".join(escaped)


def _detail_duration_ms(detail: dict[str, Any], fallback: int | None) -> int:
    meta = _dict(detail.get("meta"))
    value = _as_int(meta.get("duration_ms"))
    if value is not None and value > 0:
        return value
    if fallback is not None and fallback > 0:
        return fallback
    ends: list[int] = []
    for key in ("scenes", "key_moments"):
        for raw in _list(detail.get(key)):
            span = _span(_dict(raw).get("span"))
            if span is not None:
                ends.append(span.end_ms)
    return max(ends, default=0)


def _merge_ranges(ranges: Iterable[AnalysisSpanRead]) -> list[AnalysisSpanRead]:
    ordered = sorted(ranges, key=lambda item: (item.start_ms, item.end_ms))
    merged: list[AnalysisSpanRead] = []
    for item in ordered:
        if item.end_ms <= item.start_ms:
            continue
        if not merged or item.start_ms > merged[-1].end_ms:
            merged.append(
                AnalysisSpanRead(
                    start_ms=item.start_ms, end_ms=item.end_ms
                )
            )
            continue
        last = merged[-1]
        last.end_ms = max(last.end_ms, item.end_ms)
    return merged


def _asset_duration_ms(asset) -> int | None:
    if asset.analysis.duration_ms is not None:
        return asset.analysis.duration_ms
    probe = getattr(asset.source, "probe", None)
    if probe is not None:
        return probe.duration_ms
    return None


def build_asset_card(
    asset,
    overall: dict[str, Any] | None,
    *,
    max_chars: int = _DEFAULT_CARD_CHARS,
) -> AssetCardRead:
    """Build one compact card from ``analysis_documents(kind=overall)``."""

    payload = _dict(overall)
    data = _dict(payload.get("overall"))
    scenes = _list(payload.get("scenes"))
    moments = _list(payload.get("key_moments"))
    stats = _dict(payload.get("stats"))

    structure: list[AssetCardStructureRead] = []
    for scene in scenes[:_CARD_STRUCTURE_LIMIT]:
        span = _span(_dict(scene).get("span"))
        if span is None:
            continue
        structure.append(
            AssetCardStructureRead(
                role=_as_str(_dict(scene).get("narrative_role")) or None,
                span=span,
                summary=_truncate(
                    _dict(scene).get("summary"), max_chars
                ),
            )
        )

    highlights: list[AssetCardHighlightRead] = []
    for moment in moments[:_CARD_HIGHLIGHT_LIMIT]:
        item = _dict(moment)
        span = _span(item.get("span"))
        if span is None:
            continue
        highlights.append(
            AssetCardHighlightRead(
                span=span,
                title=_truncate(item.get("title"), max_chars),
                reason=_truncate(item.get("reason"), max_chars) or None,
            )
        )

    tone = [
        _truncate(item, 40)
        for item in _list(data.get("tone"))
        if _truncate(item, 40)
    ]
    keywords = [
        _truncate(item, 40)
        for item in _list(data.get("keywords"))
        if _truncate(item, 40)
    ]

    return AssetCardRead(
        asset_id=asset.id,
        name=asset.name,
        duration_ms=_asset_duration_ms(asset),
        analysis_status=asset.analysis.status,
        title=_truncate(data.get("title"), max_chars),
        one_line=_truncate(data.get("one_line_summary"), max_chars),
        content_type=_truncate(data.get("content_type"), 80),
        tone=tone,
        keywords=keywords,
        structure=structure,
        highlights=highlights,
        stats=AssetCardStatsRead(
            scene_count=_as_int(stats.get("scene_count")) or len(scenes),
            utterance_count=(
                _as_int(stats.get("utterance_count")) or 0
            ),
            key_moment_count=(
                _as_int(stats.get("key_moment_count")) or len(moments)
            ),
            audio_event_count=(
                _as_int(stats.get("audio_event_count")) or 0
            ),
        ),
    )


def slice_analysis_window(
    asset_id: str,
    run_id: str,
    detail: dict[str, Any],
    *,
    start_ms: int | None = None,
    end_ms: int | None = None,
    kinds: set[str] | None = None,
    max_frames: int = _WINDOW_MAX_FRAMES_LIMIT,
    duration_ms: int | None = None,
) -> AnalysisWindowRead:
    """Return only the detail entries that intersect ``[start_ms, end_ms)``."""

    payload = _dict(detail)
    duration = _detail_duration_ms(payload, duration_ms)
    start = max(0, start_ms if start_ms is not None else 0)
    end = end_ms if end_ms is not None else duration
    if end <= start:
        end = max(start + 1, duration)
    selected = kinds or {
        "scene",
        "moment",
        "utterance",
        "audio_event",
        "frame",
        "change",
    }
    frame_limit = max(0, min(max_frames, _WINDOW_MAX_FRAMES_LIMIT))
    truncated = False

    scenes: list[AnalysisWindowSceneRead] = []
    usable_ranges: list[AnalysisSpanRead] = []
    for index, raw in enumerate(_list(payload.get("scenes"))):
        item = _dict(raw)
        span = _span(item.get("span"))
        if span is None or not _overlaps(span, start, end):
            continue
        scene_ranges = [
            range_item
            for range_item in (
                _span(value) for value in _list(item.get("usable_ranges"))
            )
            if range_item is not None
        ]
        usable_ranges.extend(scene_ranges)
        if "scene" not in selected:
            continue
        if len(scenes) >= _WINDOW_SCENE_LIMIT:
            truncated = True
            continue
        scenes.append(
            AnalysisWindowSceneRead(
                scene_id=_as_str(item.get("scene_id")) or None,
                ref=_as_str(item.get("detail_ref"))
                or _pointer("scenes", index),
                span=span,
                summary=_truncate(
                    item.get("summary"), _SUMMARY_PREVIEW_CHARS
                ),
                narrative_role=_as_str(item.get("narrative_role")) or None,
                tags=[
                    _truncate(value, 40)
                    for value in _list(item.get("tags"))
                    if _truncate(value, 40)
                ],
                usable_ranges=scene_ranges,
            )
        )

    moments: list[AnalysisWindowMomentRead] = []
    for index, raw in enumerate(_list(payload.get("key_moments"))):
        item = _dict(raw)
        span = _span(item.get("span"))
        if span is None or not _overlaps(span, start, end):
            continue
        if "moment" not in selected:
            continue
        if len(moments) >= _WINDOW_MOMENT_LIMIT:
            truncated = True
            continue
        moments.append(
            AnalysisWindowMomentRead(
                moment_id=_as_str(item.get("moment_id")) or None,
                ref=_as_str(item.get("detail_ref"))
                or _pointer("key_moments", index),
                span=span,
                title=_truncate(item.get("title"), _SUMMARY_PREVIEW_CHARS),
                reason=_truncate(item.get("reason"), _SUMMARY_PREVIEW_CHARS)
                or None,
            )
        )

    speech = _dict(_dict(payload.get("dimensions")).get("speech"))
    utterances: list[AnalysisWindowUtteranceRead] = []
    all_utterances = _list(speech.get("utterances"))
    if "utterance" in selected:
        for index, raw in enumerate(all_utterances):
            item = _dict(raw)
            span = _span(item.get("span"))
            if span is None or not _overlaps(span, start, end):
                continue
            if len(utterances) >= _WINDOW_UTTERANCE_LIMIT:
                truncated = True
                continue
            utterances.append(
                AnalysisWindowUtteranceRead(
                    utterance_id=_as_str(item.get("utterance_id")) or None,
                    ref=_pointer("dimensions", "speech", "utterances", index),
                    span=span,
                    text=_truncate(item.get("text"), _TEXT_PREVIEW_CHARS),
                )
            )

    audio = _dict(_dict(payload.get("dimensions")).get("audio"))
    audio_events: list[AnalysisWindowAudioEventRead] = []
    raw_events = _list(audio.get("events")) or _list(audio.get("audio_events"))
    if "audio_event" in selected:
        for index, raw in enumerate(raw_events):
            item = _dict(raw)
            span = _span(item.get("span"))
            if span is None or not _overlaps(span, start, end):
                continue
            if len(audio_events) >= _WINDOW_AUDIO_EVENT_LIMIT:
                truncated = True
                continue
            audio_events.append(
                AnalysisWindowAudioEventRead(
                    event_id=_as_str(item.get("event_id")) or None,
                    ref=_pointer("dimensions", "audio", "events", index),
                    span=span,
                    label=_truncate(item.get("label"), 80),
                )
            )

    frames: list[AnalysisWindowFrameRead] = []
    visual = _dict(_dict(payload.get("dimensions")).get("visual"))
    if "frame" in selected and frame_limit:
        for segment_index, raw_segment in enumerate(
            _list(visual.get("segments"))
        ):
            for frame_index, raw_frame in enumerate(
                _list(_dict(raw_segment).get("frames"))
            ):
                frame = _dict(raw_frame)
                timestamp = _as_int(frame.get("timestamp_ms"))
                if timestamp is None or not (start <= timestamp < end):
                    continue
                if len(frames) >= frame_limit:
                    truncated = True
                    break
                frames.append(
                    AnalysisWindowFrameRead(
                        timestamp_ms=timestamp,
                        ref=_pointer(
                            "dimensions",
                            "visual",
                            "segments",
                            segment_index,
                            "frames",
                            frame_index,
                        ),
                        description=_truncate(
                            frame.get("description"), _TEXT_PREVIEW_CHARS
                        ),
                        reason=_as_str(frame.get("reason")) or None,
                    )
                )
            if len(frames) >= frame_limit:
                break

    changes: list[AnalysisWindowChangeRead] = []
    if "change" in selected:
        for index, raw in enumerate(_list(visual.get("changes"))):
            item = _dict(raw)
            span = _span(item.get("span"))
            if span is None or not _overlaps(span, start, end):
                continue
            if len(changes) >= _WINDOW_CHANGE_LIMIT:
                truncated = True
                continue
            changes.append(
                AnalysisWindowChangeRead(
                    change_id=_as_str(item.get("change_id")) or None,
                    ref=_pointer("dimensions", "visual", "changes", index),
                    span=span,
                    description=_truncate(
                        item.get("description"), _SUMMARY_PREVIEW_CHARS
                    ),
                )
            )

    if not usable_ranges:
        usable_ranges = [
            AnalysisSpanRead(start_ms=0, end_ms=max(1, duration))
        ]

    return AnalysisWindowRead(
        asset_id=asset_id,
        run_id=run_id,
        window=AnalysisSpanRead(start_ms=start, end_ms=end),
        scenes=scenes,
        moments=moments,
        utterances=utterances,
        audio_events=audio_events,
        frames=frames,
        changes=changes,
        usable_ranges=_merge_ranges(usable_ranges),
        truncated=truncated,
    )