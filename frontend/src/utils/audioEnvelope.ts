import type { AudioEnvelopePoint, EditingClipItem } from '@/types/editing'

const EASINGS = ['linear', 'ease_in', 'ease_out', 'ease_in_out'] as const

function clamp(value: number, minimum: number, maximum: number): number {
  return Math.min(maximum, Math.max(minimum, value))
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

export function envelopeFactor(
  localMs: number,
  points: AudioEnvelopePoint[] | null | undefined,
): number {
  if (!points || points.length === 0) return 1
  const ordered = [...points].sort((left, right) => left.at_ms - right.at_ms)
  const first = ordered[0]
  const last = ordered[ordered.length - 1]
  let gainDb: number
  if (localMs <= first.at_ms) {
    gainDb = first.gain_db
  } else if (localMs >= last.at_ms) {
    gainDb = last.gain_db
  } else {
    let index = 0
    while (
      index < ordered.length - 2 &&
      ordered[index + 1].at_ms <= localMs
    ) {
      index += 1
    }
    const left = ordered[index]
    const right = ordered[index + 1]
    const span = right.at_ms - left.at_ms
    const progress = span <= 0 ? 0 : (localMs - left.at_ms) / span
    const easing = EASINGS.includes(left.easing) ? left.easing : 'linear'
    const eased = easeProgress(progress, easing)
    gainDb = left.gain_db + (right.gain_db - left.gain_db) * eased
  }
  return clamp(10 ** (gainDb / 20), 0, 1)
}

/**
 * Time-varying gain for one audio clip at a timeline position.
 *
 * Mirrors ``backend/app/rendering/audio_envelope.py``; preview and export must
 * apply exactly the same fade/envelope math.
 */
export function audioTimeGain(
  item: EditingClipItem,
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