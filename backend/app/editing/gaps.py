"""Timeline gap analysis.

A gap is an interval inside ``0..target_ms`` that has no enabled item on the
track. Overlapping/adjacent items are merged first, so this is the same idea as
finding empty connected components in the occupied set.
"""

from __future__ import annotations

DEFAULT_COVERAGE_RATIO = 0.9


def merge_intervals(
    intervals: list[tuple[int, int]]
) -> list[tuple[int, int]]:
    ordered = sorted(
        (max(0, int(start)), max(0, int(end)))
        for start, end in intervals
        if int(end) > int(start)
    )
    merged: list[tuple[int, int]] = []
    for start, end in ordered:
        if not merged or start > merged[-1][1]:
            merged.append((start, end))
            continue
        previous_start, previous_end = merged[-1]
        merged[-1] = (previous_start, max(previous_end, end))
    return merged


def analyze_gaps(
    intervals: list[tuple[int, int]],
    *,
    target_ms: int,
    min_gap_ms: int = 0,
    coverage_ratio: float = DEFAULT_COVERAGE_RATIO,
) -> dict:
    merged = merge_intervals(intervals)
    target = max(0, int(target_ms))
    minimum = max(0, int(min_gap_ms))
    gaps: list[dict] = []

    previous_end = 0
    for start, end in merged:
        if start - previous_end > minimum:
            gaps.append(
                {
                    "start_ms": previous_end,
                    "end_ms": start,
                    "duration_ms": start - previous_end,
                    "kind": "lead" if previous_end == 0 else "internal",
                }
            )
        previous_end = max(previous_end, end)

    video_end = previous_end
    if target > video_end + minimum:
        gaps.append(
            {
                "start_ms": video_end,
                "end_ms": target,
                "duration_ms": target - video_end,
                "kind": "tail",
            }
        )

    total_gap = sum(gap["duration_ms"] for gap in gaps)
    max_gap = max((gap["duration_ms"] for gap in gaps), default=0)
    coverage_ok = (
        target <= 0 or video_end >= target * max(0.0, min(1.0, coverage_ratio))
    )
    return {
        "target_ms": target,
        "covered_end_ms": video_end,
        "merged_intervals": [
            {"start_ms": start, "end_ms": end} for start, end in merged
        ],
        "gaps": gaps,
        "total_gap_ms": total_gap,
        "max_gap_ms": max_gap,
        "has_gaps": bool(gaps),
        "coverage_ok": coverage_ok and not any(
            gap["kind"] in {"lead", "internal"} and gap["duration_ms"] > minimum
            for gap in gaps
        ),
    }
