"""Audio-plan helpers: music cue ducking from dialogue intervals."""

from __future__ import annotations

from app.agents.editor.plan_resolver import ResolvedPlan
from app.editing.schema import AudioEnvelopePoint

DUCK_ATTACK_MS = 200
DUCK_RELEASE_MS = 400
MAX_ENVELOPE_POINTS = 64


def duck_db_for_resolved(resolved: ResolvedPlan) -> float:
    values = [
        shot.audio.duck_db
        for shot in resolved.shots
        if shot.audio.duck_db
    ]
    if not values:
        return -8.0
    return float(max(-60.0, min(0.0, sum(values) / len(values))))


def build_duck_envelope(
    clip_start_ms: int,
    duration_ms: int,
    intervals: list[tuple[int, int]],
    duck_db: float,
    *,
    attack_ms: int = DUCK_ATTACK_MS,
    release_ms: int = DUCK_RELEASE_MS,
) -> tuple[list[AudioEnvelopePoint] | None, list[str]]:
    """Build a gain envelope that ducks music under dialogue.

    ``intervals`` are absolute timeline ranges. Envelope points are relative to
    the music clip start, which is what ``ClipItem.audio_envelope`` expects.
    """

    warnings: list[str] = []
    relevant = [
        (start, end)
        for start, end in intervals
        if end > clip_start_ms and start < clip_start_ms + duration_ms
    ]
    if not relevant:
        return None, ["没有对白区间，未生成闪避包络"]

    points: dict[int, float] = {}
    for start, end in relevant:
        local_start = start - clip_start_ms
        local_end = end - clip_start_ms
        candidates = [
            (local_start - attack_ms, 0.0),
            (local_start, duck_db),
            (local_end, duck_db),
            (local_end + release_ms, 0.0),
        ]
        for at_ms, gain in candidates:
            at_ms = max(0, min(duration_ms, int(at_ms)))
            existing = points.get(at_ms)
            points[at_ms] = gain if existing is None else min(existing, gain)

    ordered = sorted(points.items())
    if len(ordered) > MAX_ENVELOPE_POINTS:
        warnings.append("闪避包络点超过 64 个，已截断")
        ordered = ordered[:MAX_ENVELOPE_POINTS]
    if len(ordered) < 2:
        return None, warnings
    return (
        [
            AudioEnvelopePoint(at_ms=at_ms, gain_db=gain, easing="linear")
            for at_ms, gain in ordered
        ],
        warnings,
    )