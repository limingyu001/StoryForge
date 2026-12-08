"""Audio fade and envelope evaluation shared by preview/export contracts.

The formulas here are mirrored by ``frontend/src/utils/audioEnvelope.ts``.
Keep both sides in sync: export and preview must hear the same curve.

All ``local_ms`` values are measured from the clip's timeline start. Values
may fall outside ``0..duration`` when a transition handle extends the clip;
the boundary rules below keep those regions predictable.
"""

from __future__ import annotations

from typing import Sequence

import numpy as np

from app.editing.schema import (
    AudioEnvelopePoint,
    ClipItem,
    item_timeline_duration_ms,
)


def _ease_scalar(progress: float, easing: str) -> float:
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


def _ease_array(progress: np.ndarray, easing: str) -> np.ndarray:
    t = np.clip(progress, 0.0, 1.0)
    if easing == "ease_in":
        return t * t * t
    if easing == "ease_out":
        return 1.0 - (1.0 - t) ** 3
    if easing == "ease_in_out":
        return np.where(
            t < 0.5,
            4.0 * t * t * t,
            1.0 - ((-2.0 * t + 2.0) ** 3) / 2.0,
        )
    return t


def fade_factor(
    local_ms: float,
    duration_ms: int,
    fade_in_ms: int,
    fade_out_ms: int,
) -> float:
    """Linear amplitude fade in/out, clamped to 0..1."""
    factor = 1.0
    if fade_in_ms > 0 and local_ms < fade_in_ms:
        factor *= max(0.0, local_ms / fade_in_ms)
    if fade_out_ms > 0:
        remaining = duration_ms - local_ms
        if remaining < fade_out_ms:
            factor *= max(0.0, remaining / fade_out_ms)
    return min(1.0, max(0.0, factor))


def fade_factor_array(
    local_ms: np.ndarray,
    duration_ms: int,
    fade_in_ms: int,
    fade_out_ms: int,
) -> np.ndarray:
    factor = np.ones_like(local_ms, dtype=np.float64)
    if fade_in_ms > 0:
        factor *= np.clip(local_ms / fade_in_ms, 0.0, 1.0)
    if fade_out_ms > 0:
        remaining = duration_ms - local_ms
        factor *= np.clip(remaining / fade_out_ms, 0.0, 1.0)
    return np.clip(factor, 0.0, 1.0)


def _point_gains(points: Sequence[AudioEnvelopePoint]) -> tuple[np.ndarray, np.ndarray]:
    ats = np.array([point.at_ms for point in points], dtype=np.float64)
    gains = np.array([point.gain_db for point in points], dtype=np.float64)
    return ats, gains


def envelope_factor(
    local_ms: float,
    points: Sequence[AudioEnvelopePoint] | None,
) -> float:
    """Interpolate the envelope in dB, then convert to linear gain."""
    if not points:
        return 1.0
    ats, gains = _point_gains(points)
    if local_ms <= ats[0]:
        gain_db = gains[0]
    elif local_ms >= ats[-1]:
        gain_db = gains[-1]
    else:
        index = int(np.searchsorted(ats, local_ms, side="right") - 1)
        index = min(max(index, 0), len(points) - 2)
        left_at = ats[index]
        right_at = ats[index + 1]
        span = right_at - left_at
        progress = 0.0 if span <= 0 else (local_ms - left_at) / span
        eased = _ease_scalar(progress, points[index].easing)
        gain_db = gains[index] + (gains[index + 1] - gains[index]) * eased
    return float(min(1.0, max(0.0, 10 ** (gain_db / 20))))


def envelope_factor_array(
    local_ms: np.ndarray,
    points: Sequence[AudioEnvelopePoint] | None,
) -> np.ndarray:
    if not points:
        return np.ones_like(local_ms, dtype=np.float64)
    ats, gains = _point_gains(points)
    if len(points) == 1:
        return np.full_like(local_ms, 10 ** (gains[0] / 20), dtype=np.float64)

    indices = np.searchsorted(ats, local_ms, side="right") - 1
    clipped = np.clip(indices, 0, len(points) - 2)
    left_at = ats[clipped]
    right_at = ats[clipped + 1]
    spans = right_at - left_at
    progress = np.divide(
        local_ms - left_at,
        spans,
        out=np.ones_like(local_ms, dtype=np.float64),
        where=spans > 0,
    )
    easings = [point.easing for point in points]
    eased = np.ones_like(local_ms, dtype=np.float64)
    for easing in {"linear", "ease_in", "ease_out", "ease_in_out"}:
        mask = np.array([easing == value for value in easings], dtype=bool)[clipped]
        if np.any(mask):
            eased[mask] = _ease_array(progress[mask], easing)
    gain_db = gains[clipped] + (gains[clipped + 1] - gains[clipped]) * eased
    gain_db = np.where(local_ms <= ats[0], gains[0], gain_db)
    gain_db = np.where(local_ms >= ats[-1], gains[-1], gain_db)
    return np.clip(10 ** (gain_db / 20), 0.0, 1.0)


def audio_gain_factor(item: ClipItem, local_ms: float) -> float:
    """Fade × envelope gain. Excludes ``audio_gain`` and transition curves."""
    return float(
        fade_factor(
            local_ms,
            item_timeline_duration_ms(item),
            item.fade_in_ms,
            item.fade_out_ms,
        )
        * envelope_factor(local_ms, item.audio_envelope)
    )


def audio_gain_factor_array(item: ClipItem, local_ms: np.ndarray) -> np.ndarray:
    duration = item_timeline_duration_ms(item)
    fade = fade_factor_array(
        local_ms, duration, item.fade_in_ms, item.fade_out_ms
    )
    envelope = envelope_factor_array(local_ms, item.audio_envelope)
    return np.clip(fade * envelope, 0.0, 1.0)