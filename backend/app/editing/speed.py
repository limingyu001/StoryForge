from __future__ import annotations

from functools import lru_cache

import numpy as np

from app.editing.animation import apply_easing
from app.editing.schema import (
    ClipItem,
    KeyframeEasing,
    SpeedCurve,
    SpeedPoint,
    item_timeline_duration_ms,
)

_EPSILON = 1e-9
_SIMPSON_STEPS = 16


def _ordered_points(curve: SpeedCurve | None) -> list[SpeedPoint]:
    if curve is None or len(curve.points) < 2:
        return [
            SpeedPoint(at=0.0, speed=1.0),
            SpeedPoint(at=1.0, speed=1.0),
        ]
    return sorted(curve.points, key=lambda point: point.at)


def speed_at(curve: SpeedCurve | None, progress: float) -> float:
    """Relative speed at normalized clip progress, with per-segment easing."""
    p = max(0.0, min(1.0, progress))
    points = _ordered_points(curve)
    if p <= points[0].at:
        return points[0].speed
    if p >= points[-1].at:
        return points[-1].speed
    for index in range(len(points) - 1):
        left = points[index]
        right = points[index + 1]
        if left.at <= p <= right.at:
            span = right.at - left.at
            if span <= _EPSILON:
                return right.speed
            eased = apply_easing((p - left.at) / span, left.easing)
            return left.speed + (right.speed - left.speed) * eased
    return points[-1].speed


def _segment_area(
    start_speed: float,
    end_speed: float,
    easing: KeyframeEasing,
    length: float,
    upto: float | None = None,
) -> float:
    """Integral of the eased speed ramp over ``[0, upto]`` in curve space.

    ``length`` is the full segment length and is what the easing fraction is
    measured against; ``upto`` lets us integrate only the first part of it.
    """
    if length <= 0:
        return 0.0
    limit = length if upto is None else max(0.0, min(length, upto))
    if limit <= 0:
        return 0.0
    steps = _SIMPSON_STEPS
    step = limit / steps
    total = 0.0
    for index in range(steps + 1):
        u = step * index
        eased = apply_easing(u / length, easing)
        value = start_speed + (end_speed - start_speed) * eased
        weight = 1 if index in (0, steps) else (4 if index % 2 else 2)
        total += weight * value
    return total * step / 3.0


def curve_area(curve: SpeedCurve | None) -> float:
    points = _ordered_points(curve)
    total = 0.0
    for index in range(len(points) - 1):
        left = points[index]
        right = points[index + 1]
        total += _segment_area(
            left.speed,
            right.speed,
            left.easing,
            right.at - left.at,
        )
    return total if total > _EPSILON else 1.0


def curve_progress(curve: SpeedCurve | None, progress: float) -> float:
    """Fraction of the source clip consumed at normalized timeline progress."""
    p = max(0.0, min(1.0, progress))
    points = _ordered_points(curve)
    consumed = 0.0
    for index in range(len(points) - 1):
        left = points[index]
        right = points[index + 1]
        if p <= left.at:
            break
        if p >= right.at:
            consumed += _segment_area(
                left.speed,
                right.speed,
                left.easing,
                right.at - left.at,
            )
            continue
        consumed += _segment_area(
            left.speed,
            right.speed,
            left.easing,
            right.at - left.at,
            p - left.at,
        )
        break
    return max(0.0, min(1.0, consumed / curve_area(curve)))


def _curve_key(curve: SpeedCurve) -> tuple[tuple[float, float, str], ...]:
    return tuple(
        (point.at, point.speed, point.easing)
        for point in sorted(curve.points, key=lambda entry: entry.at)
    )


@lru_cache(maxsize=32)
def _progress_table(
    key: tuple[tuple[float, float, str], ...],
) -> tuple[np.ndarray, np.ndarray]:
    curve = SpeedCurve(
        points=[
            SpeedPoint(at=at, speed=speed, easing=easing)
            for at, speed, easing in key
        ]
    )
    grid = np.linspace(0.0, 1.0, 1025, dtype=np.float64)
    values = np.asarray(
        [curve_progress(curve, float(point)) for point in grid],
        dtype=np.float64,
    )
    return grid, values


def curve_progress_array(
    curve: SpeedCurve | None, progresses: np.ndarray
) -> np.ndarray:
    """Vectorized ``curve_progress`` for audio resampling."""
    clipped = np.clip(np.asarray(progresses, dtype=np.float64), 0.0, 1.0)
    if curve is None:
        return clipped
    grid, values = _progress_table(_curve_key(curve))
    return np.interp(clipped, grid, values)


def edge_speed(curve: SpeedCurve | None, *, start: bool) -> float:
    """Speed used when a transition reads handles outside the clip range."""
    return speed_at(curve, 0.0 if start else 1.0)


def source_position_ms(
    item: ClipItem,
    local_ms: float,
    duration_ms: float,
) -> float:
    """Map clip-local timeline milliseconds to asset milliseconds.

    With no curve this is the historical linear ``in + local * speed``. Handles
    outside the clip keep advancing at the curve's edge speed so transitions
    can read material beyond the in/out points.
    """
    base_speed = item.speed if item.speed > 0 else 1.0
    if item.speed_curve is None:
        return item.source.in_ms + local_ms * base_speed
    duration = max(1.0, duration_ms)
    if local_ms < 0:
        rate = (
            base_speed
            * edge_speed(item.speed_curve, start=True)
            / curve_area(item.speed_curve)
        )
        return item.source.in_ms + local_ms * rate
    if local_ms > duration:
        rate = (
            base_speed
            * edge_speed(item.speed_curve, start=False)
            / curve_area(item.speed_curve)
        )
        return item.source.out_ms + (local_ms - duration) * rate
    progress = curve_progress(item.speed_curve, local_ms / duration)
    return item.source.in_ms + (item.source.out_ms - item.source.in_ms) * progress


def timeline_local_ms(item: ClipItem, source_ms: float) -> float:
    """Inverse of ``source_position_ms`` for transcript/subtitle alignment."""
    base_speed = item.speed if item.speed > 0 else 1.0
    duration = float(max(1, item_timeline_duration_ms(item)))
    if item.speed_curve is None:
        return (source_ms - item.source.in_ms) / base_speed
    if source_ms <= item.source.in_ms:
        rate = (
            base_speed
            * edge_speed(item.speed_curve, start=True)
            / curve_area(item.speed_curve)
        )
        return (source_ms - item.source.in_ms) / max(rate, 0.01)
    if source_ms >= item.source.out_ms:
        rate = (
            base_speed
            * edge_speed(item.speed_curve, start=False)
            / curve_area(item.speed_curve)
        )
        return duration + (source_ms - item.source.out_ms) / max(rate, 0.01)
    span = max(1, item.source.out_ms - item.source.in_ms)
    target = max(0.0, min(1.0, (source_ms - item.source.in_ms) / span))
    low, high = 0.0, 1.0
    for _ in range(40):
        middle = (low + high) / 2
        if curve_progress(item.speed_curve, middle) < target:
            low = middle
        else:
            high = middle
    return (low + high) / 2 * duration


def _interpolate_point(curve: SpeedCurve, at: float) -> tuple[float, KeyframeEasing]:
    points = _ordered_points(curve)
    if at <= points[0].at:
        return points[0].speed, points[0].easing
    if at >= points[-1].at:
        return points[-1].speed, points[-1].easing
    for index in range(len(points) - 1):
        left = points[index]
        right = points[index + 1]
        if left.at <= at <= right.at:
            span = right.at - left.at
            if span <= _EPSILON:
                return right.speed, left.easing
            eased = apply_easing((at - left.at) / span, left.easing)
            return (
                left.speed + (right.speed - left.speed) * eased,
                left.easing,
            )
    return points[-1].speed, points[-1].easing


def slice_speed_curve(
    curve: SpeedCurve | None, progress: float
) -> tuple[SpeedCurve | None, SpeedCurve | None]:
    """Split a curve at normalized progress and renormalize both halves."""
    if curve is None:
        return None, None
    p = max(_EPSILON, min(1.0 - _EPSILON, progress))
    points = _ordered_points(curve)
    boundary_speed, boundary_easing = _interpolate_point(curve, p)

    left_points = [
        SpeedPoint(at=point.at, speed=point.speed, easing=point.easing)
        for point in points
        if point.at < p - _EPSILON
    ]
    left_points.append(
        SpeedPoint(at=p, speed=boundary_speed, easing=boundary_easing)
    )
    right_points = [
        SpeedPoint(at=p, speed=boundary_speed, easing=boundary_easing)
    ]
    right_points.extend(
        SpeedPoint(at=point.at, speed=point.speed, easing=point.easing)
        for point in points
        if point.at > p + _EPSILON
    )

    left = SpeedCurve(
        points=[
            SpeedPoint(
                at=max(0.0, min(1.0, (point.at - points[0].at) / p)),
                speed=point.speed,
                easing=point.easing,
            )
            for point in left_points
        ]
    )
    right = SpeedCurve(
        points=[
            SpeedPoint(
                at=max(0.0, min(1.0, (point.at - p) / (1.0 - p))),
                speed=point.speed,
                easing=point.easing,
            )
            for point in right_points
        ]
    )
    return left, right