import type { CSSProperties } from 'vue'

import type {
  EditingTransition,
} from '@/types/editing'
import { applyEasing } from '@/utils/keyframes'

export interface TransitionWindow {
  startMs: number
  endMs: number
  cutMs: number
  progress: number
}

export function transitionWindow(
  transition: EditingTransition,
  fromEndMs: number,
  toStartMs: number,
  timeMs: number,
): TransitionWindow | null {
  const cut = toStartMs
  const duration = Math.max(1, transition.duration_ms)
  const before =
    transition.alignment === 'center'
      ? duration / 2
      : transition.alignment === 'end'
        ? duration
        : 0
  const after =
    transition.alignment === 'center'
      ? duration / 2
      : transition.alignment === 'start'
        ? duration
        : 0
  const startMs = Math.max(0, cut - before)
  const endMs = Math.min(fromEndMs + duration, cut + after)
  if (timeMs < startMs || timeMs >= endMs) return null
  return {
    startMs,
    endMs,
    cutMs: cut,
    progress: Math.min(1, Math.max(0, (timeMs - startMs) / (endMs - startMs))),
  }
}

export function transitionParam<T>(
  params: Record<string, unknown>,
  name: string,
  fallback: T,
): T {
  const value = params[name]
  return (value === undefined ? fallback : value) as T
}

function eased(params: Record<string, unknown>, progress: number): number {
  const curve = String(params.curve ?? 'linear')
  if (curve === 'ease_in_out') return applyEasing(progress, 'ease_in_out')
  return progress
}

function fade(value: number): CSSProperties {
  return { opacity: String(value) }
}

function slideStyles(
  progress: number,
  direction: string,
  fadeEnabled: boolean,
): { outgoing: CSSProperties; incoming: CSSProperties } {
  const incomingOffset = 1 - progress
  const outgoingOffset = -progress
  const incoming: CSSProperties = {}
  const outgoing: CSSProperties = {}
  if (direction === 'right') {
    incoming.transform = `translateX(${-incomingOffset * 100}%)`
    outgoing.transform = `translateX(${progress * 100}%)`
  } else if (direction === 'up') {
    incoming.transform = `translateY(${incomingOffset * 100}%)`
    outgoing.transform = `translateY(${outgoingOffset * 100}%)`
  } else if (direction === 'down') {
    incoming.transform = `translateY(${-incomingOffset * 100}%)`
    outgoing.transform = `translateY(${progress * 100}%)`
  } else {
    incoming.transform = `translateX(${incomingOffset * 100}%)`
    outgoing.transform = `translateX(${outgoingOffset * 100}%)`
  }
  if (fadeEnabled) {
    incoming.opacity = String(progress)
    outgoing.opacity = String(1 - progress)
  }
  return { outgoing, incoming }
}

export function wipeSoftnessPercent(
  softnessPx: number,
  projectWidth: number,
): number {
  const width = Math.max(1, projectWidth)
  return Math.max(0, softnessPx / width * 100)
}

function wipeStyles(
  progress: number,
  direction: string,
  softnessPx: number,
  projectWidth: number,
): { outgoing: CSSProperties; incoming: CSSProperties } {
  const outgoing: CSSProperties = {}
  const incoming: CSSProperties = {}
  const percent = Math.min(100, Math.max(0, progress * 100))
  const soft = Math.min(100, wipeSoftnessPercent(softnessPx, projectWidth))
  if (softnessPx > 0) {
    const stop = Math.min(100, percent + soft)
    let gradient: string
    if (direction === 'left') {
      gradient = `linear-gradient(to right, #000 0%, #000 ${percent}%, transparent ${stop}%, transparent 100%)`
    } else if (direction === 'up') {
      gradient = `linear-gradient(to top, #000 0%, #000 ${percent}%, transparent ${stop}%, transparent 100%)`
    } else if (direction === 'down') {
      gradient = `linear-gradient(to bottom, #000 0%, #000 ${percent}%, transparent ${stop}%, transparent 100%)`
    } else {
      gradient = `linear-gradient(to left, #000 0%, #000 ${percent}%, transparent ${stop}%, transparent 100%)`
    }
    incoming.maskImage = gradient
    incoming.WebkitMaskImage = gradient
  } else if (direction === 'left') {
    incoming.clipPath = `inset(0 ${100 - percent}% 0 0)`
  } else if (direction === 'up') {
    incoming.clipPath = `inset(${100 - percent}% 0 0 0)`
  } else if (direction === 'down') {
    incoming.clipPath = `inset(0 0 ${100 - percent}% 0)`
  } else {
    incoming.clipPath = `inset(0 0 0 ${100 - percent}%)`
  }
  return { outgoing, incoming }
}

export function transitionVisual(
  rendererKind: string,
  progress: number,
  params: Record<string, unknown>,
  projectWidth = 1920,
): { outgoing: CSSProperties; incoming: CSSProperties } {
  const p = eased(params, progress)
  if (rendererKind === 'dissolve') {
    return { outgoing: fade(1 - p), incoming: fade(p) }
  }
  if (rendererKind === 'slide') {
    return slideStyles(
      p,
      String(params.direction ?? 'left'),
      Boolean(params.fade ?? false),
    )
  }
  if (rendererKind === 'wipe') {
    return wipeStyles(
      p,
      String(params.direction ?? 'right'),
      Number(params.softness_px ?? 0),
      projectWidth,
    )
  }
  if (rendererKind === 'zoom_dissolve') {
    const zoomFrom = Number(params.zoom_from ?? 1.15)
    const incomingScale = zoomFrom + (1 - zoomFrom) * p
    return {
      outgoing: {
        opacity: String(1 - p),
        transform: `scale(${1 + p * 0.04})`,
      },
      incoming: {
        opacity: String(p),
        transform: `scale(${incomingScale})`,
      },
    }
  }
  return { outgoing: {}, incoming: {} }
}