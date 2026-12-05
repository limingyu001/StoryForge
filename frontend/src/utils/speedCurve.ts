import type {
  EditingClipItem,
  KeyframeEasing,
  SpeedCurve,
  SpeedPoint,
} from '@/types/editing'

const EPSILON = 1e-9
const SIMPSON_STEPS = 16

export const SPEED_MIN = 0.1
export const SPEED_MAX = 4

export const SPEED_EASING_LABELS: Record<KeyframeEasing, string> = {
  linear: '线性',
  ease_in: '缓入',
  ease_out: '缓出',
  ease_in_out: '缓入缓出',
}

export function applySpeedEasing(
  progress: number,
  easing: KeyframeEasing,
): number {
  const t = Math.min(1, Math.max(0, progress))
  if (easing === 'ease_in') return t * t * t
  if (easing === 'ease_out') return 1 - (1 - t) ** 3
  if (easing === 'ease_in_out') {
    return t < 0.5 ? 4 * t * t * t : 1 - ((-2 * t + 2) ** 3) / 2
  }
  return t
}

function orderedPoints(curve: SpeedCurve | null | undefined): SpeedPoint[] {
  if (!curve || curve.points.length < 2) {
    return [
      { at: 0, speed: 1, easing: 'linear' },
      { at: 1, speed: 1, easing: 'linear' },
    ]
  }
  return [...curve.points].sort((a, b) => a.at - b.at)
}

export function speedAt(
  curve: SpeedCurve | null | undefined,
  progress: number,
): number {
  const p = Math.min(1, Math.max(0, progress))
  const points = orderedPoints(curve)
  if (p <= points[0].at) return points[0].speed
  if (p >= points[points.length - 1].at) return points[points.length - 1].speed
  for (let index = 0; index < points.length - 1; index += 1) {
    const left = points[index]
    const right = points[index + 1]
    if (p >= left.at && p <= right.at) {
      const span = right.at - left.at
      if (span <= EPSILON) return right.speed
      const eased = applySpeedEasing((p - left.at) / span, left.easing)
      return left.speed + (right.speed - left.speed) * eased
    }
  }
  return points[points.length - 1].speed
}

function segmentArea(
  startSpeed: number,
  endSpeed: number,
  easing: KeyframeEasing,
  length: number,
  upto: number = length,
): number {
  if (length <= 0) return 0
  const limit = Math.max(0, Math.min(length, upto))
  if (limit <= 0) return 0
  const steps = SIMPSON_STEPS
  const step = limit / steps
  let total = 0
  for (let index = 0; index <= steps; index += 1) {
    const u = step * index
    const eased = applySpeedEasing(u / length, easing)
    const value = startSpeed + (endSpeed - startSpeed) * eased
    const weight = index === 0 || index === steps ? 1 : index % 2 === 1 ? 4 : 2
    total += weight * value
  }
  return (total * step) / 3
}

export function curveArea(curve: SpeedCurve | null | undefined): number {
  const points = orderedPoints(curve)
  let total = 0
  for (let index = 0; index < points.length - 1; index += 1) {
    const left = points[index]
    const right = points[index + 1]
    total += segmentArea(left.speed, right.speed, left.easing, right.at - left.at)
  }
  return total > EPSILON ? total : 1
}

/** Timeline duration for a clip's source range, speed and curve. */
export function clipDurationForRange(
  item: EditingClipItem,
  inMs: number,
  outMs: number,
): number {
  const sourceMs = Math.max(0, outMs - inMs)
  const speed = item.speed > 0 ? item.speed : 1
  const area = item.speed_curve ? curveArea(item.speed_curve) : 1
  return Math.max(0, Math.round(sourceMs / (speed * area)))
}

/** Timeline duration of a clip after applying its constant speed and curve. */
export function clipTimelineDurationMs(item: EditingClipItem): number {
  return clipDurationForRange(item, item.source.in_ms, item.source.out_ms)
}

export function curveProgress(
  curve: SpeedCurve | null | undefined,
  progress: number,
): number {
  const p = Math.min(1, Math.max(0, progress))
  const points = orderedPoints(curve)
  let consumed = 0
  for (let index = 0; index < points.length - 1; index += 1) {
    const left = points[index]
    const right = points[index + 1]
    if (p <= left.at) break
    if (p >= right.at) {
      consumed += segmentArea(left.speed, right.speed, left.easing, right.at - left.at)
      continue
    }
    consumed += segmentArea(
      left.speed,
      right.speed,
      left.easing,
      right.at - left.at,
      p - left.at,
    )
    break
  }
  return Math.min(1, Math.max(0, consumed / curveArea(curve)))
}

export function speedAtPoint(
  curve: SpeedCurve | null | undefined,
  progress: number,
): { speed: number; easing: KeyframeEasing } {
  const p = Math.min(1, Math.max(0, progress))
  const points = orderedPoints(curve)
  if (p <= points[0].at) return { speed: points[0].speed, easing: points[0].easing }
  if (p >= points[points.length - 1].at) {
    const last = points[points.length - 1]
    return { speed: last.speed, easing: last.easing }
  }
  for (let index = 0; index < points.length - 1; index += 1) {
    const left = points[index]
    const right = points[index + 1]
    if (p >= left.at && p <= right.at) {
      const span = right.at - left.at
      if (span <= EPSILON) return { speed: right.speed, easing: left.easing }
      const eased = applySpeedEasing((p - left.at) / span, left.easing)
      return {
        speed: left.speed + (right.speed - left.speed) * eased,
        easing: left.easing,
      }
    }
  }
  return { speed: 1, easing: 'linear' }
}

/** Inverse of the curve mapping, for transcript/subtitle alignment. */
export function timelineLocalMs(item: EditingClipItem, sourceMs: number): number {
  const speed = item.speed > 0 ? item.speed : 1
  const duration = Math.max(1, item.duration_ms)
  if (!item.speed_curve) return (sourceMs - item.source.in_ms) / speed
  if (sourceMs <= item.source.in_ms) {
    const rate = speed * speedAt(item.speed_curve, 0)
    return (sourceMs - item.source.in_ms) / Math.max(rate, 0.01)
  }
  if (sourceMs >= item.source.out_ms) {
    const rate = speed * speedAt(item.speed_curve, 1)
    return duration + (sourceMs - item.source.out_ms) / Math.max(rate, 0.01)
  }
  const span = Math.max(1, item.source.out_ms - item.source.in_ms)
  const target = Math.min(
    1,
    Math.max(0, (sourceMs - item.source.in_ms) / span),
  )
  let low = 0
  let high = 1
  for (let index = 0; index < 40; index += 1) {
    const middle = (low + high) / 2
    if (curveProgress(item.speed_curve, middle) < target) low = middle
    else high = middle
  }
  return ((low + high) / 2) * duration
}

/** Instantaneous playback rate multiplier from the curve itself. */
export function playbackRateFactor(
  curve: SpeedCurve | null | undefined,
  progress: number,
): number {
  if (!curve) return 1
  return speedAt(curve, progress)
}

export function defaultSpeedCurve(): SpeedCurve {
  return {
    points: [
      { at: 0, speed: 1, easing: 'linear' },
      { at: 1, speed: 1, easing: 'linear' },
    ],
  }
}

export const SPEED_PRESETS: Array<{ label: string; curve: SpeedCurve }> = [
  {
    label: '匀速',
    curve: defaultSpeedCurve(),
  },
  {
    label: '慢入快出',
    curve: {
      points: [
        { at: 0, speed: 0.5, easing: 'ease_in_out' },
        { at: 0.5, speed: 1, easing: 'ease_in_out' },
        { at: 1, speed: 2, easing: 'linear' },
      ],
    },
  },
  {
    label: '快入慢出',
    curve: {
      points: [
        { at: 0, speed: 2, easing: 'ease_in_out' },
        { at: 0.5, speed: 1, easing: 'ease_in_out' },
        { at: 1, speed: 0.5, easing: 'linear' },
      ],
    },
  },
  {
    label: '慢-快-慢',
    curve: {
      points: [
        { at: 0, speed: 0.6, easing: 'ease_in_out' },
        { at: 0.35, speed: 1.8, easing: 'linear' },
        { at: 0.65, speed: 1.8, easing: 'ease_in_out' },
        { at: 1, speed: 0.6, easing: 'linear' },
      ],
    },
  },
]

export function clampSpeed(value: number): number {
  return Math.min(SPEED_MAX, Math.max(SPEED_MIN, Number(value.toFixed(2))))
}

export function withPointUpdated(
  curve: SpeedCurve,
  index: number,
  patch: Partial<SpeedPoint>,
): SpeedCurve {
  const points = curve.points.map((point, pointIndex) =>
    pointIndex === index ? { ...point, ...patch } : { ...point },
  )
  return { points }
}

export function addCurvePoint(curve: SpeedCurve, at: number): SpeedCurve {
  const clamped = Math.min(0.98, Math.max(0.02, at))
  const sampled = speedAtPoint(curve, clamped)
  const points = [
    ...curve.points,
    { at: clamped, speed: clampSpeed(sampled.speed), easing: sampled.easing },
  ].sort((a, b) => a.at - b.at)
  return { points }
}

export function removeCurvePoint(curve: SpeedCurve, index: number): SpeedCurve {
  if (index <= 0 || index >= curve.points.length - 1) return curve
  return { points: curve.points.filter((_, pointIndex) => pointIndex !== index) }
}