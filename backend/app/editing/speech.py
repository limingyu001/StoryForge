"""Read-only speech intervals for ducking and subtitle alignment.

Intervals come from two sources:

* enabled text items on visible subtitle tracks (what the viewer hears as
  subtitles), and
* transcript segments mapped onto the timeline through the clips that actually
  use their asset. This lets the audio stage duck BGM before subtitles exist.

The helper deliberately does not mutate the document, bump revisions or write
files.
"""

from __future__ import annotations

from app.editing.schema import EditingDocument, EditingSequence, TextItem
from app.editing.speed import timeline_local_ms


def intervals_for_segments(
    sequence: EditingSequence,
    asset_id: str,
    segments: list[tuple[int, int]],
) -> list[tuple[int, int]]:
    """Map source-time speech segments onto the timeline through used clips."""

    intervals: list[tuple[int, int]] = []
    for video_track in sequence.tracks:
        if video_track.type != "video" or video_track.state.hidden:
            continue
        for item in video_track.items:
            if (
                item.kind != "clip"
                or not item.enabled
                or item.source.asset_id != asset_id
            ):
                continue
            for segment_start, segment_end in segments:
                start = max(segment_start, item.source.in_ms)
                end = min(segment_end, item.source.out_ms)
                if end <= start:
                    continue
                timeline_start = item.timeline_start_ms + round(
                    timeline_local_ms(item, start)
                )
                timeline_end = item.timeline_start_ms + round(
                    timeline_local_ms(item, end)
                )
                if timeline_end > timeline_start:
                    intervals.append((timeline_start, timeline_end))
    return intervals


def _transcript_intervals(
    sequence: EditingSequence, document: EditingDocument
) -> list[tuple[int, int]]:
    intervals: list[tuple[int, int]] = []
    for transcript in document.transcripts:
        intervals.extend(
            intervals_for_segments(
                sequence,
                transcript.asset_id,
                [
                    (segment.start_ms, segment.end_ms)
                    for segment in transcript.segments
                ],
            )
        )
    return intervals


def merge_intervals(
    intervals: list[tuple[int, int]],
) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def collect_speech_intervals(
    sequence: EditingSequence,
    document: EditingDocument | None = None,
) -> tuple[list[tuple[int, int]], list[str]]:
    """Return merged timeline intervals ``[start_ms, end_ms)``.

    Only enabled text items on visible subtitle tracks and, when ``document``
    is provided, transcript segments on used clips participate. Intervals that
    overlap or touch are merged so callers get a clean speech map.
    """

    raw: list[tuple[int, int]] = []
    for track in sequence.tracks:
        if track.type != "subtitle" or track.state.hidden:
            continue
        for item in track.items:
            if not isinstance(item, TextItem) or not item.enabled:
                continue
            start = item.timeline_start_ms
            end = start + item.duration_ms
            if end > start:
                raw.append((start, end))
    if document is not None:
        raw.extend(_transcript_intervals(sequence, document))

    merged = merge_intervals(raw)

    warnings: list[str] = []
    if not raw:
        warnings.append("没有可用的字幕或转录句段，无法生成对白区间")
    return merged, warnings