"""Editing-layer helpers for audio fade/envelope controls.

Rendering lives in ``app/rendering/audio_envelope.py``; this module owns the
document-side semantics such as slicing controls when a clip is split.
"""

from __future__ import annotations

from typing import Sequence

from app.editing.schema import AudioEnvelopePoint, ClipItem


def _ease(progress: float, easing: str) -> float:
    t = min(1.0, max(0.0, progress))
    if easing == "ease_in":
        return t * t * t
    if easing == "ease_out":
        return 1.0 - (1.0 - t) ** 3
    if easing == "ease_in_out":
        if t < 0.5:
            return 4.0 * t * t * t
        return 1.0 - ((-2.0 * t + 2.0) ** 3) / 2.0
    return t


def envelope_db_at(points: Sequence[AudioEnvelopePoint], local_ms: float) -> float:
    """Value of the envelope (in dB) at a clip-local position."""
    if not points:
        return 0.0
    if local_ms <= points[0].at_ms:
        return points[0].gain_db
    if local_ms >= points[-1].at_ms:
        return points[-1].gain_db
    for index in range(len(points) - 1):
        left = points[index]
        right = points[index + 1]
        if local_ms <= right.at_ms:
            span = right.at_ms - left.at_ms
            progress = 0.0 if span <= 0 else (local_ms - left.at_ms) / span
            eased = _ease(progress, left.easing)
            return left.gain_db + (right.gain_db - left.gain_db) * eased
    return points[-1].gain_db


def _normalize(points: list[AudioEnvelopePoint]) -> list[AudioEnvelopePoint] | None:
    ordered = sorted(points, key=lambda point: point.at_ms)
    deduped: list[AudioEnvelopePoint] = []
    for point in ordered:
        if deduped and point.at_ms <= deduped[-1].at_ms:
            deduped[-1] = point
        else:
            deduped.append(point)
    # The document contract allows 2..64 points; if slicing produced more
    # (only possible at the 64-point ceiling) drop automation rather than
    # failing the split.
    if len(deduped) < 2 or len(deduped) > 64:
        return None
    return deduped


def slice_envelope(
    points: Sequence[AudioEnvelopePoint] | None,
    *,
    split_ms: int,
    left_duration_ms: int,
    right_duration_ms: int,
    original_duration_ms: int,
) -> tuple[list[AudioEnvelopePoint] | None, list[AudioEnvelopePoint] | None]:
    """Split an envelope at ``split_ms`` while preserving both sides' values."""
    if points is None:
        return None, None

    boundary_db = envelope_db_at(points, split_ms)
    left = [
        point.model_copy(deep=True)
        for point in points
        if point.at_ms < split_ms
    ]
    left.append(
        AudioEnvelopePoint(at_ms=split_ms, gain_db=boundary_db, easing="linear")
    )
    if len(left) == 1:
        left.insert(
            0,
            AudioEnvelopePoint(
                at_ms=0,
                gain_db=envelope_db_at(points, 0),
                easing="linear",
            ),
        )

    right = [
        AudioEnvelopePoint(
            at_ms=point.at_ms - split_ms,
            gain_db=point.gain_db,
            easing=point.easing,
        )
        for point in points
        if point.at_ms > split_ms
    ]
    right.append(
        AudioEnvelopePoint(at_ms=0, gain_db=boundary_db, easing="linear")
    )
    if len(right) == 1:
        right.append(
            AudioEnvelopePoint(
                at_ms=right_duration_ms,
                gain_db=envelope_db_at(points, original_duration_ms),
                easing="linear",
            ),
        )

    return _normalize(left), _normalize(right)


def trim_envelope(
    points: Sequence[AudioEnvelopePoint] | None,
    duration_ms: int,
) -> list[AudioEnvelopePoint] | None:
    """Drop automation past a shortened clip end and keep continuity."""
    if points is None:
        return None
    if duration_ms <= 0:
        return None
    if all(point.at_ms <= duration_ms for point in points):
        return [point.model_copy(deep=True) for point in points]
    left, _ = slice_envelope(
        points,
        split_ms=duration_ms,
        left_duration_ms=duration_ms,
        right_duration_ms=0,
        original_duration_ms=duration_ms,
    )
    return left


def fit_audio_controls(item: ClipItem, duration_ms: int) -> None:
    """Clamp fades/envelope after an implicit duration change (trim/speed)."""
    upper = max(0, int(duration_ms))
    item.fade_in_ms = max(0, min(item.fade_in_ms, upper))
    item.fade_out_ms = max(0, min(item.fade_out_ms, upper - item.fade_in_ms))
    item.audio_envelope = trim_envelope(item.audio_envelope, upper)


def split_fades(
    fade_in_ms: int,
    fade_out_ms: int,
    *,
    left_duration_ms: int,
    right_duration_ms: int,
) -> tuple[tuple[int, int], tuple[int, int]]:
    """Keep the fade-in on the left half and the fade-out on the right half."""
    left = (min(fade_in_ms, left_duration_ms), 0)
    right = (0, min(fade_out_ms, right_duration_ms))
    return left, right