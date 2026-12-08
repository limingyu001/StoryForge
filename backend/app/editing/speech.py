"""Read-only speech intervals derived from subtitle tracks.

The workbench, the future ducking helper and agents all consume this one
model. It deliberately does not mutate the document, bump revisions or write
files.
"""

from __future__ import annotations

from app.editing.schema import EditingSequence, TextItem


def collect_speech_intervals(
    sequence: EditingSequence,
) -> tuple[list[tuple[int, int]], list[str]]:
    """Return merged timeline intervals ``[start_ms, end_ms)``.

    Only enabled text items on visible subtitle tracks participate. Items that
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

    merged: list[tuple[int, int]] = []
    for start, end in sorted(raw):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))

    warnings: list[str] = []
    if not raw:
        warnings.append("没有可用的字幕片段，无法生成对白区间")
    return merged, warnings