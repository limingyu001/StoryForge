import type {
  ItemTransform,
  KeyframeEasing,
  TransformKeyframe,
  TransformProperty,
} from '@/types/editing'

export const TRANSFORM_PROPERTIES: TransformProperty[] = [
  'x',
  'y',
  'scale',
  'rotation',
  'opacity',
]

export const TRANSFORM_LIMITS: Record<TransformProperty, [number, number]> = {
  x: [-100000, 100000],
  y: [-100000, 100000],
  scale: [0.01, 10],
  rotation: [-3600, 3600],
  opacity: [0, 1],
}

export const TRANSFORM_LABELS: Record<TransformProperty, string> = {
  x: 'X 位置',
  y: 'Y 位置',
  scale: '缩放',
  rotation: '旋转',
  opacity: '透明度',
}

export function identityTransform(): ItemTransform {
  return {
    x: 0,
    y: 0,
    scale: 1,
    rotation: 0,
    opacity: 1,
    anchor: 'center',
    keyframes: {},
  }
}

export function applyEasing(progress: number, easing: KeyframeEasing): number {
  const t = Math.min(1, Math.max(0, progress))
  if (easing === 'ease_in') return t * t * t
  if (easing === 'ease_out') return 1 - (1 - t) ** 3
  if (easing === 'ease_in_out') {
    return t < 0.5 ? 4 * t * t * t : 1 - ((-2 * t + 2) ** 3) / 2
  }
  return t
}

export function evaluateNumber(
  base: number,
  frames: TransformKeyframe[] | undefined,
  localMs: number,
): number {
  if (!frames || frames.length === 0) return base
  const ordered = [...frames].sort((a, b) => a.at_ms - b.at_ms)
  if (localMs <= ordered[0].at_ms) return ordered[0].value
  if (localMs >= ordered[ordered.length - 1].at_ms) {
    return ordered[ordered.length - 1].value
  }
  for (let index = 0; index < ordered.length - 1; index += 1) {
    const left = ordered[index]
    const right = ordered[index + 1]
    if (localMs >= left.at_ms && localMs <= right.at_ms) {
      const span = right.at_ms - left.at_ms
      if (span <= 0) return right.value
      const progress = applyEasing((localMs - left.at_ms) / span, left.easing)
      return left.value + (right.value - left.value) * progress
    }
  }
  return ordered[ordered.length - 1].value
}

export interface EvaluatedTransform {
  x: number
  y: number
  scale: number
  rotation: number
  opacity: number
}

export function evaluateTransform(
  transform: ItemTransform | null | undefined,
  localMs: number,
): EvaluatedTransform {
  const source = transform ?? identityTransform()
  return {
    x: evaluateNumber(source.x, source.keyframes.x, localMs),
    y: evaluateNumber(source.y, source.keyframes.y, localMs),
    scale: evaluateNumber(source.scale, source.keyframes.scale, localMs),
    rotation: evaluateNumber(
      source.rotation,
      source.keyframes.rotation,
      localMs,
    ),
    opacity: evaluateNumber(source.opacity, source.keyframes.opacity, localMs),
  }
}

export function keyframeAt(
  transform: ItemTransform | null | undefined,
  property: TransformProperty,
  atMs: number,
): TransformKeyframe | null {
  const frames = transform?.keyframes[property]
  if (!frames) return null
  return frames.find((frame) => Math.abs(frame.at_ms - atMs) < 1) ?? null
}

export function upsertKeyframe(
  transform: ItemTransform,
  property: TransformProperty,
  atMs: number,
  value: number,
  easing: KeyframeEasing = 'linear',
): ItemTransform {
  const next: ItemTransform = {
    ...transform,
    keyframes: { ...transform.keyframes },
  }
  const frames = [...(next.keyframes[property] ?? [])]
  const rounded = Math.max(0, Math.round(atMs))
  const existingIndex = frames.findIndex(
    (frame) => Math.abs(frame.at_ms - rounded) < 1,
  )
  const frame: TransformKeyframe = { at_ms: rounded, value, easing }
  if (existingIndex >= 0) frames[existingIndex] = frame
  else frames.push(frame)
  next.keyframes[property] = frames.sort((a, b) => a.at_ms - b.at_ms)
  return next
}

export function removeKeyframe(
  transform: ItemTransform,
  property: TransformProperty,
  atMs: number,
): ItemTransform {
  const frames = (transform.keyframes[property] ?? []).filter(
    (frame) => Math.abs(frame.at_ms - atMs) >= 1,
  )
  const keyframes = { ...transform.keyframes }
  if (frames.length) keyframes[property] = frames
  else delete keyframes[property]
  return { ...transform, keyframes }
}

export function transformKeyframeTimes(transform: ItemTransform): number[] {
  const times = new Set<number>()
  for (const frames of Object.values(transform.keyframes)) {
    for (const frame of frames ?? []) times.add(frame.at_ms)
  }
  return [...times].sort((a, b) => a - b)
}

export function clampTransformValue(
  property: TransformProperty,
  value: number,
): number {
  const [min, max] = TRANSFORM_LIMITS[property]
  return Math.min(max, Math.max(min, value))
}