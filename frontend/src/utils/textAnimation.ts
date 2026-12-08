import type { TextAnimation } from '@/types/editing'

export interface TextAnimationState {
  opacity: number
  offsetY: number
  scale: number
}

const IDENTITY: TextAnimationState = { opacity: 1, offsetY: 0, scale: 1 }

function clamp(value: number, minimum: number, maximum: number): number {
  return Math.min(maximum, Math.max(minimum, value))
}

function ease(progress: number, easing: string): number {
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

/**
 * Evaluate one text animation at a clip-local position.
 *
 * Mirrors ``backend/app/rendering/text_render.py::evaluate_text_animation``.
 * Preview and export must render the same entrance/exit curve.
 */
export function evaluateTextAnimation(
  animation: TextAnimation | null | undefined,
  localMs: number,
  durationMs: number,
): TextAnimationState {
  if (!animation || animation.preset === 'none') return { ...IDENTITY }
  const duration = Math.max(0, Math.round(durationMs))
  if (duration <= 0) return { ...IDENTITY }

  let inMs = Math.min(animation.in_ms, duration)
  let outMs = Math.min(animation.out_ms, Math.max(0, duration - inMs))
  if (inMs + outMs > duration && inMs + outMs > 0) {
    const ratio = duration / (inMs + outMs)
    inMs = Math.floor(inMs * ratio)
    outMs = duration - inMs
  }

  const tIn = inMs <= 0 ? 1 : ease(localMs / inMs, animation.easing)
  const tOut =
    outMs <= 0 ? 1 : ease((duration - localMs) / outMs, animation.easing)
  const progress = Math.min(tIn, tOut)
  const distance = animation.distance_px

  switch (animation.preset) {
    case 'fade':
      return { opacity: progress, offsetY: 0, scale: 1 }
    case 'slide_up':
      return {
        opacity: progress,
        offsetY: distance * (1 - progress),
        scale: 1,
      }
    case 'slide_down':
      return {
        opacity: progress,
        offsetY: -distance * (1 - progress),
        scale: 1,
      }
    case 'pop':
      return { opacity: progress, offsetY: 0, scale: 0.85 + 0.15 * progress }
    default:
      return { ...IDENTITY }
  }
}