export interface AudioEnvelopePoint {
  at_ms: number
  gain_db: number
  easing?: string
  [key: string]: unknown
}

export const ENVELOPE_EASINGS = ['linear', 'ease_in', 'ease_out', 'ease_in_out'] as const

export const ENVELOPE_EASING_OPTIONS: { value: string; label: string }[] = [
  { value: 'linear', label: '线性' },
  { value: 'ease_in', label: '缓入' },
  { value: 'ease_out', label: '缓出' },
  { value: 'ease_in_out', label: '缓入缓出' },
]

const MIN_ENVELOPE_POINTS = 2
const MAX_ENVELOPE_POINTS = 64
const DUCKING_MAX_INTERVALS = Math.floor((MAX_ENVELOPE_POINTS - MIN_ENVELOPE_POINTS) / 4)
const DEFAULT_DUCK_GAIN_DB = -12
const DEFAULT_DUCK_ATTACK_MS = 200
const DEFAULT_DUCK_RELEASE_MS = 400
const GAIN_TOLERANCE_DB = 0.15

function clamp(value: number, minimum: number, maximum: number): number {
  return Math.min(maximum, Math.max(minimum, value))
}

function isValidEasing(easing: unknown): easing is (typeof ENVELOPE_EASINGS)[number] {
  return (
    typeof easing === 'string' &&
    (ENVELOPE_EASINGS as readonly string[]).includes(easing)
  )
}

function orderedEnvelopePoints(points: AudioEnvelopePoint[]): AudioEnvelopePoint[] {
  return [...points].sort((left, right) => left.at_ms - right.at_ms)
}

export function easeProgress(progress: number, easing: string): number {
  const t = clamp(progress, 0, 1)
  switch (easing) {
    case 'ease_in':
      return t * t * t
    case 'ease_out':
      return 1 - (1 - t) ** 3
    case 'ease_in_out':
      return t < 0.5 ? 4 * t * t * t : 1 - ((-2 * t + 2) ** 3) / 2
    default:
      return t
  }
}

export function fadeFactor(
  localMs: number,
  durationMs: number,
  fadeInMs: number,
  fadeOutMs: number,
): number {
  let factor = 1
  if (fadeInMs > 0 && localMs < fadeInMs) {
    factor *= clamp(localMs / fadeInMs, 0, 1)
  }
  if (fadeOutMs > 0) {
    const remaining = durationMs - localMs
    if (remaining < fadeOutMs) {
      factor *= clamp(remaining / fadeOutMs, 0, 1)
    }
  }
  return clamp(factor, 0, 1)
}

export function envelopeDbAt(
  localMs: number,
  points: AudioEnvelopePoint[] | null | undefined,
): number {
  if (!points || points.length === 0) return 0
  const ordered = orderedEnvelopePoints(points)
  const first = ordered[0]
  const last = ordered[ordered.length - 1]
  let gainDb: number
  if (localMs <= first.at_ms) {
    gainDb = first.gain_db
  } else if (localMs >= last.at_ms) {
    gainDb = last.gain_db
  } else {
    let index = 0
    while (index < ordered.length - 2 && ordered[index + 1].at_ms <= localMs) {
      index += 1
    }
    const left = ordered[index]
    const right = ordered[index + 1]
    const span = right.at_ms - left.at_ms
    const progress = span <= 0 ? 0 : (localMs - left.at_ms) / span
    const easing = isValidEasing(left.easing) ? left.easing : 'linear'
    const eased = easeProgress(progress, easing)
    gainDb = left.gain_db + (right.gain_db - left.gain_db) * eased
  }
  return gainDb
}

export function envelopeFactor(
  localMs: number,
  points: AudioEnvelopePoint[] | null | undefined,
): number {
  if (!points || points.length === 0) return 1
  return clamp(10 ** (envelopeDbAt(localMs, points) / 20), 0, 1)
}

export function audioTimeGain(
  item: {
    timeline_start_ms: number
    duration_ms: number
    fade_in_ms?: number | null
    fade_out_ms?: number | null
    audio_envelope?: AudioEnvelopePoint[] | null
  },
  timelineMs: number,
): number {
  const localMs = timelineMs - item.timeline_start_ms
  return (
    fadeFactor(
      localMs,
      item.duration_ms,
      item.fade_in_ms ?? 0,
      item.fade_out_ms ?? 0,
    ) * envelopeFactor(localMs, item.audio_envelope)
  )
}

export function validateEnvelopePoints(
  points: AudioEnvelopePoint[],
  durationMs: number,
): string | null {
  if (
    !Array.isArray(points) ||
    points.length < MIN_ENVELOPE_POINTS ||
    points.length > MAX_ENVELOPE_POINTS
  ) {
    return '包络点需要 2–64 个'
  }
  let previousAt: number | null = null
  for (const point of points) {
    if (!point || typeof point !== 'object') return '包络点格式不合法'
    const atMs = point.at_ms
    if (typeof atMs !== 'number' || !Number.isInteger(atMs)) {
      return 'at_ms 必须为整数'
    }
    if (atMs < 0) return 'at_ms 不能小于 0'
    if (atMs > durationMs) return 'at_ms 不能超出片段时长'
    if (previousAt !== null && atMs <= previousAt) {
      return 'at_ms 必须严格递增'
    }
    const gainDb = point.gain_db
    if (
      typeof gainDb !== 'number' ||
      !Number.isFinite(gainDb) ||
      gainDb < -60 ||
      gainDb > 0
    ) {
      return 'gain_db 需在 -60..0 之间'
    }
    if (
      point.easing !== undefined &&
      point.easing !== null &&
      !isValidEasing(point.easing)
    ) {
      return 'easing 不合法'
    }
    previousAt = atMs
  }
  return null
}

export function normalizeEnvelopePoints(
  raw: AudioEnvelopePoint[],
  durationMs: number,
): AudioEnvelopePoint[] {
  const safeDuration = Number.isFinite(durationMs)
    ? Math.max(0, Math.round(durationMs))
    : 0
  const byTime = new Map<number, AudioEnvelopePoint>()
  for (const point of raw || []) {
    if (!point || typeof point !== 'object') continue
    const rawAt = Number(point.at_ms)
    const atMs = clamp(
      Math.round(Number.isFinite(rawAt) ? rawAt : 0),
      0,
      safeDuration,
    )
    const rawGain = Number(point.gain_db)
    const gainDb =
      Math.round(
        clamp(Number.isFinite(rawGain) ? rawGain : 0, -60, 0) * 10,
      ) / 10
    const easing = isValidEasing(point.easing) ? point.easing : 'linear'
    byTime.set(atMs, { ...point, at_ms: atMs, gain_db: gainDb, easing })
  }
  return Array.from(byTime.values()).sort((left, right) => left.at_ms - right.at_ms)
}

export function isConstantEnvelope(
  points: AudioEnvelopePoint[] | null | undefined,
  volume: number,
  muted: boolean,
): boolean {
  if (!Array.isArray(points) || points.length !== 2) return false
  const ordered = orderedEnvelopePoints(points)
  const first = ordered[0]
  const second = ordered[1]
  if (first.at_ms !== 0 || !(second.at_ms > 0)) return false
  const safeVolume = Number.isFinite(volume) ? volume : 0
  const targetDb =
    muted || safeVolume <= 0.0001 ? -60 : 20 * Math.log10(safeVolume)
  if (Math.abs(first.gain_db - second.gain_db) > GAIN_TOLERANCE_DB) {
    return false
  }
  return (
    Math.abs(first.gain_db - targetDb) <= GAIN_TOLERANCE_DB &&
    Math.abs(second.gain_db - targetDb) <= GAIN_TOLERANCE_DB
  )
}

export function buildDuckingEnvelope(
  intervals: { start_ms: number; end_ms: number }[],
  clipStartMs: number,
  durationMs: number,
  options?: { gainDb?: number; attackMs?: number; releaseMs?: number },
): {
  envelope: AudioEnvelopePoint[]
  usedIntervals: number
  truncated: boolean
  warning: string
} {
  const clipStart = Number.isFinite(clipStartMs) ? clipStartMs : 0
  const duration = Number.isFinite(durationMs)
    ? Math.max(0, Math.round(durationMs))
    : 0
  const clipEnd = clipStart + duration
  const rawIntervals = Array.isArray(intervals) ? intervals : []
  const speech = rawIntervals
    .map((interval) => ({
      start: Math.max(clipStart, interval.start_ms) - clipStart,
      end: Math.min(clipEnd, interval.end_ms) - clipStart,
    }))
    .filter((interval) => interval.end > interval.start && interval.end > 0)
  if (!speech.length) {
    return {
      envelope: [],
      usedIntervals: 0,
      truncated: false,
      warning: '当前音频片段范围内没有对白区间',
    }
  }
  const warnings: string[] = []
  const truncated = speech.length > DUCKING_MAX_INTERVALS
  if (truncated) {
    warnings.push('对白区间过多，仅使用前 15 段生成包络')
    speech.splice(DUCKING_MAX_INTERVALS)
  }
  const rawAttack = options?.attackMs ?? DEFAULT_DUCK_ATTACK_MS
  const attack = Math.max(
    0,
    Math.round(Number.isFinite(rawAttack) ? rawAttack : DEFAULT_DUCK_ATTACK_MS),
  )
  const rawRelease = options?.releaseMs ?? DEFAULT_DUCK_RELEASE_MS
  const release = Math.max(
    0,
    Math.round(Number.isFinite(rawRelease) ? rawRelease : DEFAULT_DUCK_RELEASE_MS),
  )
  const rawGain = options?.gainDb ?? DEFAULT_DUCK_GAIN_DB
  const gain = clamp(
    Math.round(Number.isFinite(rawGain) ? rawGain : DEFAULT_DUCK_GAIN_DB),
    -60,
    0,
  )
  const points: AudioEnvelopePoint[] = []
  let usedIntervals = 0
  for (const interval of speech) {
    const start = clamp(Math.round(interval.start), 0, duration)
    const end = clamp(Math.round(interval.end), 0, duration)
    if (end <= start) continue
    usedIntervals += 1
    if (start > 0 && attack > 0) {
      points.push({
        at_ms: Math.max(0, start - attack),
        gain_db: 0,
        easing: 'ease_in_out',
      })
    }
    points.push({ at_ms: start, gain_db: gain, easing: 'ease_in_out' })
    points.push({ at_ms: end, gain_db: gain, easing: 'ease_in_out' })
    if (end < duration && release > 0) {
      points.push({
        at_ms: Math.min(duration, end + release),
        gain_db: 0,
        easing: 'ease_in_out',
      })
    }
  }
  const byTime = new Map<number, AudioEnvelopePoint>()
  for (const point of points) {
    byTime.set(point.at_ms, point)
  }
  if (!byTime.has(0)) {
    byTime.set(0, { at_ms: 0, gain_db: 0, easing: 'linear' })
  }
  if (!byTime.has(duration)) {
    byTime.set(duration, { at_ms: duration, gain_db: 0, easing: 'linear' })
  }
  const envelope = Array.from(byTime.values()).sort(
    (left, right) => left.at_ms - right.at_ms,
  )
  if (
    envelope.length < MIN_ENVELOPE_POINTS ||
    envelope.length > MAX_ENVELOPE_POINTS
  ) {
    warnings.push('生成的对白包络点数量不合法，请调整对白区间')
  }
  return {
    envelope,
    usedIntervals,
    truncated,
    warning: warnings.join('；'),
  }
}
