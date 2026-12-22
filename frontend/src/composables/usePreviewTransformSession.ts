import { computed, onBeforeUnmount, ref, shallowRef } from 'vue'

import type {
  EditingItem,
  ItemTransform,
  TransformProperty,
} from '@/types/editing'
import {
  clampTransformValue,
  type EvaluatedTransform,
} from '@/utils/keyframes'
import {
  clampNumber,
  computeMoveSnap,
  normalizedAngleDelta,
  radialScaleFromPointers,
  rotateVector,
  rotationFromPointers,
  type PreviewFormat,
  type PreviewFrameMetrics,
  type PreviewPoint,
  type ProjectBox,
  type SnapGuide,
} from '@/utils/previewInteractionGeometry'
import {
  applyPreviewTransformCommit,
  changedPropertiesForMode,
  type PreviewManipulationMode,
} from '@/utils/previewTransformCommit'

export interface PreviewTransformTarget {
  itemId: string
  kind: EditingItem['kind']
  item: EditingItem
  trackId: string
  trackIndex: number
  zIndex: number
  order: number
  editable: boolean
  hint: string
  /** Unscaled, unrotated content size in project pixels. */
  baseWidth: number
  baseHeight: number
  /** Preview-only text animation factors applied on top of base transform. */
  animationOffsetY: number
  animationScale: number
  /** Text left/right anchor visual-centre offset; 0 for editable targets. */
  centerOffsetX: number
  localMs: number
  inside: boolean
  base: EvaluatedTransform
}

export interface PreviewCommitPayload {
  target: PreviewTransformTarget
  mode: PreviewManipulationMode
  preview: EvaluatedTransform
  transform: ItemTransform
}

export interface PreviewTransformSessionOptions {
  getSnapTargets: (excludeItemId: string) => ProjectBox[]
  onCommit: (payload: PreviewCommitPayload) => Promise<boolean>
}

export interface StartPreviewGestureInput {
  event: PointerEvent
  target: PreviewTransformTarget
  mode: PreviewManipulationMode
  frame: PreviewFrameMetrics
  format: PreviewFormat
}

const DRAG_THRESHOLD_PX = 3
const SNAP_THRESHOLD_PX = 7

interface PinchBaseline {
  pointerIds: [number, number]
  midpoint: PreviewPoint
  distance: number
  vector: PreviewPoint
  base: EvaluatedTransform
  centerClient: PreviewPoint
}

interface SessionState {
  pointerId: number
  mode: PreviewManipulationMode
  target: PreviewTransformTarget
  frame: PreviewFrameMetrics
  format: PreviewFormat
  startClient: PreviewPoint
  centerClient: PreviewPoint
  startBase: EvaluatedTransform
  initialBase: EvaluatedTransform
  startVisual: EvaluatedTransform
  preview: EvaluatedTransform
  touchedProperties: TransformProperty[]
  moved: boolean
  snapTargets: ProjectBox[]
  pinch: PinchBaseline | null
}

export function visualTransformFromBase(
  target: Pick<
    PreviewTransformTarget,
    'animationOffsetY' | 'animationScale' | 'centerOffsetX'
  >,
  base: EvaluatedTransform,
): EvaluatedTransform {
  return {
    ...base,
    x: base.x + target.centerOffsetX,
    y: base.y + target.animationOffsetY,
    scale: base.scale * target.animationScale,
  }
}

function changedFromStart(
  preview: EvaluatedTransform,
  start: EvaluatedTransform,
  properties: TransformProperty[],
): boolean {
  return properties.some(
    (property) => Math.abs(preview[property] - start[property]) > 1e-6,
  )
}

export function usePreviewTransformSession(
  options: PreviewTransformSessionOptions,
) {
  const session = shallowRef<SessionState | null>(null)
  const guides = ref<SnapGuide[]>([])
  const committing = ref(false)

  const isActive = computed(() => Boolean(session.value))
  const activeMode = computed(() => session.value?.mode ?? null)
  const activeItemId = computed(() => session.value?.target.itemId ?? null)
  const previewOverride = computed<{
    itemId: string
    transform: EvaluatedTransform
  } | null>(() => {
    const current = session.value
    if (!current) return null
    return { itemId: current.target.itemId, transform: current.preview }
  })

  let pointerListenersAttached = false
  const activePointers = new Map<number, PreviewPoint>()

  function removeListeners(): void {
    if (!pointerListenersAttached) return
    pointerListenersAttached = false
    window.removeEventListener('pointermove', handlePointerMove)
    window.removeEventListener('pointerup', handlePointerUp)
    window.removeEventListener('pointercancel', handlePointerCancel)
    window.removeEventListener('blur', handleWindowBlur)
    window.removeEventListener('keydown', handleKeyDown, true)
  }

  function clearSession(): void {
    removeListeners()
    activePointers.clear()
    session.value = null
    guides.value = []
    committing.value = false
  }

  function cancel(): void {
    if (!session.value) return
    clearSession()
  }

  function handleWindowBlur(): void {
    cancel()
  }

  function handleKeyDown(event: KeyboardEvent): void {
    if (!session.value) return
    if (event.key === 'Escape') {
      event.preventDefault()
      event.stopImmediatePropagation()
      cancel()
      return
    }
    // While a gesture owns the preview, block editing shortcuts (undo,
    // delete, split, play, etc.) so the transient override cannot be torn
    // away from the persisted document underneath it.
    const key = event.key.toLowerCase()
    const commandKey = event.ctrlKey || event.metaKey
    const blockedCommand =
      commandKey && ['z', 'c', 'v', 'd'].includes(key)
    const blockedPlain = [' ', 'delete', 'backspace', 's', 'm', 'l', '?'].includes(
      key,
    )
    if (blockedCommand || (blockedPlain && !commandKey)) {
      event.preventDefault()
      event.stopImmediatePropagation()
    }
  }

  function handlePointerCancel(event: PointerEvent): void {
    if (!session.value) return
    if (
      event.pointerId !== session.value.pointerId &&
      !activePointers.has(event.pointerId)
    ) {
      return
    }
    cancel()
  }

  function startGesture(input: StartPreviewGestureInput): boolean {
    if (session.value || committing.value) return false
    const { event, target, mode, frame, format } = input
    if (!target.editable) return false
    if (event.pointerType === 'mouse' && event.button !== 0) return false
    if (!(frame.scale > 0) || !(frame.width > 0) || !(frame.height > 0)) return false

    const startBase: EvaluatedTransform = { ...target.base }
    const startVisual = visualTransformFromBase(target, startBase)
    const centerClient: PreviewPoint = {
      x: frame.left + frame.width / 2 + startVisual.x * frame.scale,
      y: frame.top + frame.height / 2 + startVisual.y * frame.scale,
    }
    activePointers.clear()
    activePointers.set(event.pointerId, {
      x: event.clientX,
      y: event.clientY,
    })
    session.value = {
      pointerId: event.pointerId,
      mode,
      target,
      frame,
      format,
      startClient: { x: event.clientX, y: event.clientY },
      centerClient,
      startBase,
      initialBase: startBase,
      startVisual,
      preview: startBase,
      touchedProperties: [],
      moved: false,
      snapTargets: mode === 'move' ? options.getSnapTargets(target.itemId) : [],
      pinch: null,
    }
    guides.value = []
    committing.value = false
    attachListeners()
    return true
  }

  function beginPinch(current: SessionState): void {
    const entries = Array.from(activePointers.entries())
    if (entries.length < 2) return
    const [firstId, first] = entries[0]
    const [secondId, second] = entries[1]
    const vector = { x: second.x - first.x, y: second.y - first.y }
    const midpoint = {
      x: (first.x + second.x) / 2,
      y: (first.y + second.y) / 2,
    }
    const base = { ...current.preview }
    const visual = visualTransformFromBase(current.target, base)
    const scale = current.frame.scale
    session.value = {
      ...current,
      pinch: {
        pointerIds: [firstId, secondId],
        midpoint,
        distance: Math.hypot(vector.x, vector.y),
        vector,
        base,
        centerClient: {
          x: current.frame.left + current.frame.width / 2 + visual.x * scale,
          y: current.frame.top + current.frame.height / 2 + visual.y * scale,
        },
      },
      moved: true,
    }
    guides.value = []
  }

  /** Track an additional touch pointer for pinch-zoom/pinch-rotate. */
  function addPointer(event: PointerEvent): boolean {
    const current = session.value
    if (!current || committing.value) return false
    if (event.pointerType !== 'touch' || current.mode !== 'move') return false
    if (activePointers.has(event.pointerId)) return false
    if (activePointers.size >= 2) return false
    activePointers.set(event.pointerId, {
      x: event.clientX,
      y: event.clientY,
    })
    if (activePointers.size === 2) beginPinch(current)
    return true
  }

  function resetSingleTouchAfterPinch(
    current: SessionState,
    remainingId: number,
    remaining: PreviewPoint,
  ): void {
    const preview = { ...current.preview }
    const visual = visualTransformFromBase(current.target, preview)
    const scale = current.frame.scale
    session.value = {
      ...current,
      pointerId: remainingId,
      startClient: remaining,
      startBase: preview,
      initialBase: current.initialBase,
      touchedProperties: current.touchedProperties,
      startVisual: visual,
      centerClient: {
        x: current.frame.left + current.frame.width / 2 + visual.x * scale,
        y: current.frame.top + current.frame.height / 2 + visual.y * scale,
      },
      pinch: null,
      moved: true,
    }
  }

  function attachListeners(): void {
    if (pointerListenersAttached) return
    pointerListenersAttached = true
    window.addEventListener('pointermove', handlePointerMove, { passive: false })
    window.addEventListener('pointerup', handlePointerUp)
    window.addEventListener('pointercancel', handlePointerCancel)
    window.addEventListener('blur', handleWindowBlur)
    window.addEventListener('keydown', handleKeyDown, true)
  }

  function handlePointerMove(event: PointerEvent): void {
    const current = session.value
    if (!current) return
    if (
      event.pointerId !== current.pointerId &&
      !activePointers.has(event.pointerId)
    ) {
      return
    }
    if (event.cancelable) event.preventDefault()

    if (activePointers.has(event.pointerId)) {
      activePointers.set(event.pointerId, {
        x: event.clientX,
        y: event.clientY,
      })
    }

    const pinch = current.pinch
    if (
      pinch &&
      activePointers.has(pinch.pointerIds[0]) &&
      activePointers.has(pinch.pointerIds[1])
    ) {
      const first = activePointers.get(pinch.pointerIds[0])!
      const second = activePointers.get(pinch.pointerIds[1])!
      const vector = { x: second.x - first.x, y: second.y - first.y }
      const midpoint = {
        x: (first.x + second.x) / 2,
        y: (first.y + second.y) / 2,
      }
      const distance = Math.hypot(vector.x, vector.y)
      const ratio = pinch.distance > 1e-6 ? distance / pinch.distance : 1
      const deltaDegrees =
        (normalizedAngleDelta(pinch.vector, vector) * 180) / Math.PI
      const scale = clampNumber(pinch.base.scale * ratio, 0.01, 10)
      const rotation = clampTransformValue(
        'rotation',
        pinch.base.rotation + deltaDegrees,
      )
      const offset = rotateVector(
        {
          x: (pinch.centerClient.x - pinch.midpoint.x) * ratio,
          y: (pinch.centerClient.y - pinch.midpoint.y) * ratio,
        },
        deltaDegrees,
      )
      const centerClient = {
        x: midpoint.x + offset.x,
        y: midpoint.y + offset.y,
      }
      const frameScale = current.frame.scale
      const visualX =
        (centerClient.x - (current.frame.left + current.frame.width / 2)) /
        frameScale
      const visualY =
        (centerClient.y - (current.frame.top + current.frame.height / 2)) /
        frameScale
      session.value = {
        ...current,
        preview: {
          ...pinch.base,
          x: clampTransformValue('x', visualX - current.target.centerOffsetX),
          y: clampTransformValue('y', visualY - current.target.animationOffsetY),
          scale,
          rotation,
        },
        touchedProperties: Array.from(
          new Set([
            ...current.touchedProperties,
            'x',
            'y',
            'scale',
            'rotation',
          ]),
        ),
        moved: true,
      }
      guides.value = []
      return
    }

    if (event.pointerId !== current.pointerId) return

    const dxScreen = event.clientX - current.startClient.x
    const dyScreen = event.clientY - current.startClient.y
    if (!current.moved && Math.hypot(dxScreen, dyScreen) < DRAG_THRESHOLD_PX) {
      return
    }

    const scale = current.frame.scale
    const dxProject = dxScreen / scale
    const dyProject = dyScreen / scale
    let nextPreview: EvaluatedTransform = { ...current.preview }
    let nextGuides: SnapGuide[] = []

    if (current.mode === 'move') {
      let visualX = current.startVisual.x + dxProject
      let visualY = current.startVisual.y + dyProject
      let lockX = false
      let lockY = false
      if (event.shiftKey) {
        if (Math.abs(dxProject) >= Math.abs(dyProject)) {
          lockY = true
          visualY = current.startVisual.y
        } else {
          lockX = true
          visualX = current.startVisual.x
        }
      }
      if (!(event.ctrlKey || event.metaKey)) {
        const snap = computeMoveSnap({
          box: {
            centerX: visualX,
            centerY: visualY,
            width: current.target.baseWidth * current.startVisual.scale,
            height: current.target.baseHeight * current.startVisual.scale,
            rotation: current.startVisual.rotation,
          },
          format: current.format,
          targets: current.snapTargets,
          threshold: SNAP_THRESHOLD_PX / scale,
          lockX,
          lockY,
        })
        visualX += snap.dx
        visualY += snap.dy
        nextGuides = snap.guides
      }
      nextPreview = {
        ...current.startBase,
        x: clampTransformValue(
          'x',
          visualX - current.target.centerOffsetX,
        ),
        y: clampTransformValue(
          'y',
          visualY - current.target.animationOffsetY,
        ),
      }
    } else if (current.mode === 'scale') {
      nextPreview = {
        ...current.startBase,
        scale: radialScaleFromPointers(
          current.startClient,
          { x: event.clientX, y: event.clientY },
          current.centerClient,
          current.startBase.scale,
          0.01,
          10,
        ),
      }
    } else {
      const rotation = rotationFromPointers(
        current.startClient,
        { x: event.clientX, y: event.clientY },
        current.centerClient,
        current.startBase.rotation,
        event.shiftKey ? 15 : 0,
      )
      nextPreview = {
        ...current.startBase,
        rotation: clampTransformValue('rotation', rotation),
      }
    }

    session.value = {
      ...current,
      preview: nextPreview,
      moved: true,
    }
    guides.value = nextGuides
  }

  async function handlePointerUp(event: PointerEvent): Promise<void> {
    const current = session.value
    if (!current) return
    if (
      event.pointerId !== current.pointerId &&
      !activePointers.has(event.pointerId)
    ) {
      return
    }
    activePointers.delete(event.pointerId)
    if (activePointers.size > 0) {
      const remaining = Array.from(activePointers.entries())[0]
      if (remaining) {
        resetSingleTouchAfterPinch(current, remaining[0], remaining[1])
      }
      return
    }
    if (!current.moved) {
      clearSession()
      return
    }
    removeListeners()
    guides.value = []

    const properties = Array.from(
      new Set([
        ...changedPropertiesForMode(current.mode),
        ...current.touchedProperties,
      ]),
    ) as TransformProperty[]
    if (!changedFromStart(current.preview, current.initialBase, properties)) {
      clearSession()
      return
    }
    const transform = applyPreviewTransformCommit(
      current.target.item.transform,
      current.target.localMs,
      current.preview,
      properties,
      { inside: current.target.inside },
    )
    committing.value = true
    const token = current
    try {
      await options.onCommit({
        target: current.target,
        mode: current.mode,
        preview: { ...current.preview },
        transform,
      })
    } finally {
      if (session.value === token) clearSession()
    }
  }

  onBeforeUnmount(cancel)

  return {
    isActive,
    isCommitting: committing,
    activeMode,
    activeItemId,
    guides,
    previewOverride,
    startGesture,
    addPointer,
    cancel,
  }
}
