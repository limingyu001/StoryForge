from __future__ import annotations

from app.editing.schema import (
    ItemTransform,
    KeyframeEasing,
    TransformKeyframe,
    TransformProperty,
)

PROPERTIES: tuple[TransformProperty, ...] = (
    "x",
    "y",
    "scale",
    "rotation",
    "opacity",
)


def apply_easing(progress: float, easing: KeyframeEasing) -> float:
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


def evaluate_number(
    base: float,
    frames: list[TransformKeyframe],
    local_ms: float,
) -> float:
    if not frames:
        return base
    ordered = sorted(frames, key=lambda frame: frame.at_ms)
    if local_ms <= ordered[0].at_ms:
        return ordered[0].value
    if local_ms >= ordered[-1].at_ms:
        return ordered[-1].value
    for index in range(len(ordered) - 1):
        left = ordered[index]
        right = ordered[index + 1]
        if left.at_ms <= local_ms <= right.at_ms:
            span = right.at_ms - left.at_ms
            if span <= 0:
                return right.value
            progress = apply_easing((local_ms - left.at_ms) / span, left.easing)
            return left.value + (right.value - left.value) * progress
    return ordered[-1].value


def evaluate_transform(transform: ItemTransform, local_ms: float) -> dict[str, float]:
    values: dict[str, float] = {}
    for prop in PROPERTIES:
        values[prop] = evaluate_number(
            float(getattr(transform, prop)),
            transform.keyframes.get(prop, []),
            local_ms,
        )
    return values


def normalize_transform(transform: ItemTransform, duration_ms: int) -> ItemTransform:
    """Drop keyframes outside the (new) item duration."""
    normalized = transform.model_copy(deep=True)
    upper = max(0, int(duration_ms))
    cleaned: dict[TransformProperty, list[TransformKeyframe]] = {}
    for prop, frames in normalized.keyframes.items():
        kept = [
            frame.model_copy(deep=True)
            for frame in frames
            if 0 <= frame.at_ms <= upper
        ]
        if kept:
            cleaned[prop] = kept
    normalized.keyframes = cleaned
    return normalized


def slice_transform(
    transform: ItemTransform,
    offset_ms: int,
    duration_ms: int,
) -> ItemTransform:
    """Build the transform for the right half of a split.

    Keyframes are shifted to the new local timebase and a synthetic keyframe at
    0 keeps the visual value continuous at the cut.
    """
    right = transform.model_copy(deep=True)
    upper = max(0, int(duration_ms))
    sliced: dict[TransformProperty, list[TransformKeyframe]] = {}
    for prop in PROPERTIES:
        frames = transform.keyframes.get(prop, [])
        if not frames:
            continue
        boundary = evaluate_number(
            float(getattr(transform, prop)), frames, float(offset_ms)
        )
        kept = [
            TransformKeyframe(
                at_ms=frame.at_ms - offset_ms,
                value=frame.value,
                easing=frame.easing,
            )
            for frame in sorted(frames, key=lambda entry: entry.at_ms)
            if frame.at_ms > offset_ms and frame.at_ms - offset_ms <= upper
        ]
        rebuilt = [TransformKeyframe(at_ms=0, value=boundary, easing="linear")]
        for frame in kept:
            if frame.at_ms <= 0:
                continue
            rebuilt.append(frame)
        sliced[prop] = rebuilt
    right.keyframes = sliced
    return right