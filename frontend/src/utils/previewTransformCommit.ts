import type {
  ItemTransform,
  TransformProperty,
} from '@/types/editing'
import {
  clampTransformValue,
  keyframeAt,
  upsertKeyframe,
  type EvaluatedTransform,
} from '@/utils/keyframes'

export type PreviewManipulationMode = 'move' | 'scale' | 'rotate'

export function changedPropertiesForMode(
  mode: PreviewManipulationMode,
): TransformProperty[] {
  if (mode === 'move') return ['x', 'y']
  if (mode === 'scale') return ['scale']
  return ['rotation']
}

/**
 * Apply one preview gesture to the persisted transform.
 *
 * Mirrors TransformInspector semantics: an animated property is edited at the
 * current playhead (upsert keyframe, preserving existing easing); a static
 * property is written directly. Properties are clamped to the same limits as
 * the inspector. Non-edited fields, including opacity and other keyframes, are
 * preserved.
 */
export type PreviewCommitValues = Pick<
  EvaluatedTransform,
  'x' | 'y' | 'scale' | 'rotation'
> & { opacity?: number }

export function applyPreviewTransformCommit(
  transform: ItemTransform,
  localMs: number,
  preview: PreviewCommitValues,
  properties: TransformProperty[],
  options: { inside?: boolean } = {},
): ItemTransform {
  const inside = options.inside ?? true
  const roundedMs = Math.max(0, Math.round(localMs))
  let next: ItemTransform = {
    ...transform,
    keyframes: { ...transform.keyframes },
  }
  for (const property of properties) {
    const value = clampTransformValue(
      property,
      preview[property] ?? transform[property],
    )
    const frames = next.keyframes[property] ?? []
    if (frames.length > 0) {
      if (!inside) continue
      const existing = keyframeAt(next, property, roundedMs)
      next = upsertKeyframe(
        next,
        property,
        roundedMs,
        value,
        existing?.easing ?? 'linear',
      )
    } else {
      next = { ...next, [property]: value }
    }
  }
  return next
}
