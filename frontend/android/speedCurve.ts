export type SpeedEasing = 'linear' | 'ease_in' | 'ease_out' | 'ease_in_out'

export interface SpeedPoint {
  at: number
  speed: number
  easing: SpeedEasing
  [key: string]: any
}

export interface SpeedCurve {
  points: SpeedPoint[]
  [key: string]: any
}

export interface SpeedPreset {
  id: string
  label: string
  description: string
  curve: SpeedCurve
}

const EPSILON = 1e-9
const SIMPSON_STEPS = 16

export const SPEED_MIN = 0.1
export const SPEED_MAX_UI = 10
export const SPEED_SCHEMA_MAX = 10
export const BASE_SPEED_MIN = 0.25
export const BASE_SPEED_MAX = 4
export const SPEED_MAX_POINTS_UI = 8

export const SPEED_EASING_LABELS: Record<SpeedEasing, string> = {
  linear: '线性',
  ease_in: '缓入',
  ease_out: '缓出',
  ease_in_out: '缓入缓出',
}

export function applySpeedEasing(progress: number, easing: SpeedEasing): number {
  const t = Math.min(1, Math.max(0, progress))
  if (easing === 'ease_in') return t * t * t
  if (easing === 'ease_out') return 1 - (1 - t) ** 3
  if (easing === 'ease_in_out') {
    return t < 0.5 ? 4 * t * t * t : 1 - ((-2 * t + 2) ** 3) / 2
  }
  return t
}

export function clampPointSpeed(value: number): number {
  const safe = Number.isFinite(value) ? value : 1
  return Math.min(SPEED_MAX_UI, Math.max(SPEED_MIN, Number(safe.toFixed(2))))
}

export function clampBaseSpeed(value: number): number {
  const safe = Number.isFinite(value) ? value : 1
  return Math.min(BASE_SPEED_MAX, Math.max(BASE_SPEED_MIN, Number(safe.toFixed(2))))
}

function orderedPoints(curve: SpeedCurve | null | undefined): SpeedPoint[] {
  if (!curve || !Array.isArray(curve.points) || curve.points.length < 2) {
    return [
      { at: 0, speed: 1, easing: 'linear' },
      { at: 1, speed: 1, easing: 'linear' },
    ]
  }
  return [...curve.points].sort((a, b) => Number(a.at) - Number(b.at))
}

export function speedAt(curve: SpeedCurve | null | undefined, progress: number): number {
  const p = Math.min(1, Math.max(0, progress))
  const points = orderedPoints(curve)
  if (p <= points[0].at) return Number(points[0].speed)
  if (p >= points[points.length - 1].at) return Number(points[points.length - 1].speed)
  for (let index = 0; index < points.length - 1; index += 1) {
    const left = points[index]
    const right = points[index + 1]
    if (p >= left.at && p <= right.at) {
      const span = right.at - left.at
      if (span <= EPSILON) return Number(right.speed)
      const eased = applySpeedEasing((p - left.at) / span, left.easing)
      return left.speed + (right.speed - left.speed) * eased
    }
  }
  return Number(points[points.length - 1].speed)
}

function segmentArea(
  startSpeed: number,
  endSpeed: number,
  easing: SpeedEasing,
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

export function curveProgress(curve: SpeedCurve | null | undefined, progress: number): number {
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
    consumed += segmentArea(left.speed, right.speed, left.easing, right.at - left.at, p - left.at)
    break
  }
  return Math.min(1, Math.max(0, consumed / curveArea(curve)))
}

export function defaultSpeedCurve(): SpeedCurve {
  return {
    points: [
      { at: 0, speed: 1, easing: 'linear' },
      { at: 1, speed: 1, easing: 'linear' },
    ],
  }
}

export const SPEED_PRESETS: SpeedPreset[] = [
  { id: 'uniform', label: '匀速', description: '保持 1× 匀速', curve: defaultSpeedCurve() },
  {
    id: 'slow_in_fast_out',
    label: '慢入快出',
    description: '开头慢、结尾快',
    curve: {
      points: [
        { at: 0, speed: 0.5, easing: 'ease_in_out' },
        { at: 0.5, speed: 1, easing: 'ease_in_out' },
        { at: 1, speed: 2, easing: 'linear' },
      ],
    },
  },
  {
    id: 'fast_in_slow_out',
    label: '快入慢出',
    description: '开头快、结尾慢',
    curve: {
      points: [
        { at: 0, speed: 2, easing: 'ease_in_out' },
        { at: 0.5, speed: 1, easing: 'ease_in_out' },
        { at: 1, speed: 0.5, easing: 'linear' },
      ],
    },
  },
  {
    id: 'slow_fast_slow',
    label: '慢-快-慢',
    description: '两头慢、中段快',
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

export function cloneCurve(curve: SpeedCurve | null | undefined): SpeedCurve | null {
  if (!curve || !Array.isArray(curve.points)) return null
  return {
    ...curve,
    points: curve.points.map((point) => ({ ...point })),
  }
}

export function addCurvePoint(curve: SpeedCurve, at: number): SpeedCurve {
  const clamped = Math.min(0.98, Math.max(0.02, at))
  const sampled = speedAt(curve, clamped)
  const ordered = orderedPoints(curve)
  let easing: SpeedEasing = 'linear'
  for (let index = 0; index < ordered.length - 1; index += 1) {
    if (ordered[index].at <= clamped && clamped <= ordered[index + 1].at) {
      easing = ordered[index].easing
      break
    }
  }
  const points = [
    ...curve.points,
    { at: clamped, speed: clampPointSpeed(sampled), easing },
  ].sort((a, b) => a.at - b.at)
  return { ...curve, points }
}

export function removeCurvePoint(curve: SpeedCurve, index: number): SpeedCurve {
  if (index <= 0 || index >= curve.points.length - 1) return curve
  return { ...curve, points: curve.points.filter((_, pointIndex) => pointIndex !== index) }
}

export function curveDurationMs(sourceMs: number, speed: number, curve: SpeedCurve | null | undefined): number {
  const safeSource = Math.max(0, sourceMs)
  const base = Math.max(0.01, speed)
  if (!curve) return Math.max(0, Math.ceil(safeSource / base))
  return Math.max(0, Math.floor(safeSource / (base * curveArea(curve)) + 0.5))
}

export function realtimeSpeedHint(speed: number, curve: SpeedCurve | null | undefined): string {
  if (!curve || !curve.points.length) return ''
  const speeds = curve.points.map((point) => Number(point.speed))
  const base = Math.max(0.01, speed)
  return `播放范围 ${(base * Math.min(...speeds)).toFixed(2)}× – ${(base * Math.max(...speeds)).toFixed(2)}×`
}
