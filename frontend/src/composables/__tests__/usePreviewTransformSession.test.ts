import { createRenderer, type App } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import {
  usePreviewTransformSession,
  type PreviewCommitPayload,
  type PreviewTransformTarget,
} from '@/composables/usePreviewTransformSession'
import { identityTransform } from '@/utils/keyframes'
import type { ProjectBox } from '@/utils/previewInteractionGeometry'

type Listener = (event: unknown) => unknown | Promise<unknown>

function createWindowStub() {
  const listeners = new Map<string, Set<Listener>>()
  return {
    addEventListener(type: string, listener: Listener) {
      if (!listeners.has(type)) listeners.set(type, new Set())
      listeners.get(type)?.add(listener)
    },
    removeEventListener(type: string, listener: Listener) {
      listeners.get(type)?.delete(listener)
    },
    async emit(type: string, event: unknown) {
      const results = Array.from(listeners.get(type) ?? []).map((listener) =>
        listener(event),
      )
      await Promise.all(results)
    },
    listenerCount(type: string) {
      return listeners.get(type)?.size ?? 0
    },
    clear() {
      listeners.clear()
    },
  }
}

type WindowStub = ReturnType<typeof createWindowStub>

function pointerEvent(
  type: string,
  x: number,
  y: number,
  overrides: Record<string, unknown> = {},
) {
  return {
    type,
    pointerId: 1,
    pointerType: 'mouse',
    button: 0,
    clientX: x,
    clientY: y,
    shiftKey: false,
    ctrlKey: false,
    metaKey: false,
    cancelable: true,
    preventDefault: vi.fn(),
    stopPropagation: vi.fn(),
    stopImmediatePropagation: vi.fn(),
    ...overrides,
  } as unknown as PointerEvent
}

function target(overrides: Partial<PreviewTransformTarget> = {}): PreviewTransformTarget {
  const item = {
    id: 'item-1',
    kind: 'overlay',
    transform: identityTransform(),
  } as unknown as PreviewTransformTarget['item']
  return {
    itemId: 'item-1',
    kind: 'overlay',
    item,
    trackId: 'track-1',
    trackIndex: 0,
    zIndex: 500,
    order: 0,
    editable: true,
    hint: '',
    baseWidth: 100,
    baseHeight: 100,
    animationOffsetY: 0,
    animationScale: 1,
    centerOffsetX: 0,
    localMs: 200,
    inside: true,
    base: { x: 0, y: 0, scale: 1, rotation: 0, opacity: 1 },
    ...overrides,
  }
}

const frame = { left: 100, top: 50, width: 800, height: 450, scale: 0.5 }
const format = { width: 1600, height: 900 }

function mountSession(options?: {
  snapTargets?: ProjectBox[]
  onCommit?: (payload: PreviewCommitPayload) => Promise<boolean>
}) {
  let api!: ReturnType<typeof usePreviewTransformSession>
  const onCommit = vi.fn(options?.onCommit ?? (async () => true))
  const renderer = createRenderer<Record<string, unknown>, Record<string, unknown>>({
    patchProp() {},
    insert() {},
    remove() {},
    createElement: () => ({}),
    createText: () => ({}),
    createComment: () => ({}),
    setText() {},
    setElementText() {},
    parentNode: () => null,
    nextSibling: () => null,
  })
  const root = {}
  const app: App = renderer.createApp({
    setup() {
      api = usePreviewTransformSession({
        getSnapTargets: () => options?.snapTargets ?? [],
        onCommit,
      })
      return () => null
    },
  })
  app.mount(root)
  return {
    get api() {
      return api
    },
    onCommit,
    unmount: () => app.unmount(),
  }
}

describe('usePreviewTransformSession', () => {
  let windowStub: WindowStub
  let originalWindow: unknown

  beforeEach(() => {
    originalWindow = (globalThis as { window?: unknown }).window
    windowStub = createWindowStub()
    ;(globalThis as { window?: unknown }).window = windowStub
  })

  afterEach(() => {
    windowStub.clear()
    ;(globalThis as { window?: unknown }).window = originalWindow
  })

  it('moves locally and commits exactly once on pointerup', async () => {
    const { api, onCommit, unmount } = mountSession()
    const t = target()
    expect(
      api.startGesture({
        event: pointerEvent('pointerdown', 520, 275),
        target: t,
        mode: 'move',
        frame,
        format,
      }),
    ).toBe(true)
    expect(api.isActive.value).toBe(true)
    expect(windowStub.listenerCount('pointermove')).toBe(1)

    await windowStub.emit('pointermove', pointerEvent('pointermove', 620, 325))
    expect(api.previewOverride.value?.itemId).toBe('item-1')
    expect(api.previewOverride.value?.transform.x).toBeCloseTo(200, 6)
    expect(api.previewOverride.value?.transform.y).toBeCloseTo(100, 6)
    expect(onCommit).not.toHaveBeenCalled()

    await windowStub.emit('pointerup', pointerEvent('pointerup', 620, 325))
    await Promise.resolve()
    expect(onCommit).toHaveBeenCalledTimes(1)
    const payload = onCommit.mock.calls[0][0] as PreviewCommitPayload
    expect(payload.mode).toBe('move')
    expect(payload.transform.x).toBeCloseTo(200, 6)
    expect(payload.transform.y).toBeCloseTo(100, 6)
    expect(api.isActive.value).toBe(false)
    expect(windowStub.listenerCount('pointermove')).toBe(0)
    unmount()
  })

  it('does not commit when movement stays below the drag threshold', async () => {
    const { api, onCommit, unmount } = mountSession()
    api.startGesture({
      event: pointerEvent('pointerdown', 520, 275),
      target: target(),
      mode: 'move',
      frame,
      format,
    })
    await windowStub.emit('pointermove', pointerEvent('pointermove', 521, 275))
    await windowStub.emit('pointerup', pointerEvent('pointerup', 521, 275))
    expect(onCommit).not.toHaveBeenCalled()
    expect(api.isActive.value).toBe(false)
    unmount()
  })

  it('scales uniformly from the element centre', async () => {
    const { api, onCommit, unmount } = mountSession()
    api.startGesture({
      event: pointerEvent('pointerdown', 550, 275),
      target: target(),
      mode: 'scale',
      frame,
      format,
    })
    await windowStub.emit('pointermove', pointerEvent('pointermove', 600, 275))
    expect(api.previewOverride.value?.transform.scale).toBeCloseTo(2, 6)
    await windowStub.emit('pointerup', pointerEvent('pointerup', 600, 275))
    await Promise.resolve()
    expect(onCommit).toHaveBeenCalledTimes(1)
    expect((onCommit.mock.calls[0][0] as PreviewCommitPayload).transform.scale).toBeCloseTo(2, 6)
    unmount()
  })

  it('rotates clockwise and snaps to 15 degrees with Shift', async () => {
    const first = mountSession()
    first.api.startGesture({
      event: pointerEvent('pointerdown', 550, 275),
      target: target(),
      mode: 'rotate',
      frame,
      format,
    })
    await windowStub.emit('pointermove', pointerEvent('pointermove', 500, 325))
    expect(first.api.previewOverride.value?.transform.rotation).toBeCloseTo(90, 6)
    await windowStub.emit('pointerup', pointerEvent('pointerup', 500, 325))
    await Promise.resolve()
    expect((first.onCommit.mock.calls[0][0] as PreviewCommitPayload).transform.rotation).toBeCloseTo(90, 6)
    first.unmount()

    const second = mountSession()
    second.api.startGesture({
      event: pointerEvent('pointerdown', 550, 275),
      target: target(),
      mode: 'rotate',
      frame,
      format,
    })
    await windowStub.emit(
      'pointermove',
      pointerEvent('pointermove', 530, 274, { shiftKey: true }),
    )
    const snapped = second.api.previewOverride.value?.transform.rotation ?? Number.NaN
    expect(Math.abs(snapped % 15)).toBeLessThan(1e-6)
    second.api.cancel()
    second.unmount()
  })

  it('snaps a near-centre move to the frame centre unless Ctrl bypasses snapping', async () => {
    const { api, onCommit, unmount } = mountSession()
    api.startGesture({
      event: pointerEvent('pointerdown', 520, 275),
      target: target(),
      mode: 'move',
      frame,
      format,
    })
    await windowStub.emit('pointermove', pointerEvent('pointermove', 523, 275))
    expect(api.previewOverride.value?.transform.x).toBe(0)
    expect(api.guides.value).toContainEqual({ axis: 'x', position: 0 })

    await windowStub.emit(
      'pointermove',
      pointerEvent('pointermove', 523, 275, { ctrlKey: true }),
    )
    expect(api.previewOverride.value?.transform.x).toBeCloseTo(6, 6)
    expect(api.guides.value).toEqual([])
    await windowStub.emit('pointerup', pointerEvent('pointerup', 523, 275))
    await Promise.resolve()
    expect(onCommit).toHaveBeenCalledTimes(1)
    unmount()
  })

  it('cancels on Escape and pointercancel without committing', async () => {
    const { api, onCommit, unmount } = mountSession()
    api.startGesture({
      event: pointerEvent('pointerdown', 520, 275),
      target: target(),
      mode: 'move',
      frame,
      format,
    })
    await windowStub.emit('pointermove', pointerEvent('pointermove', 620, 325))
    const keyEvent = {
      key: 'Escape',
      preventDefault: vi.fn(),
      stopImmediatePropagation: vi.fn(),
    } as unknown as KeyboardEvent
    await windowStub.emit('keydown', keyEvent)
    expect(api.isActive.value).toBe(false)
    expect(keyEvent.stopImmediatePropagation).toHaveBeenCalled()
    await windowStub.emit('pointerup', pointerEvent('pointerup', 620, 325))
    expect(onCommit).not.toHaveBeenCalled()

    api.startGesture({
      event: pointerEvent('pointerdown', 520, 275),
      target: target(),
      mode: 'move',
      frame,
      format,
    })
    await windowStub.emit('pointermove', pointerEvent('pointermove', 620, 325))
    await windowStub.emit('pointercancel', pointerEvent('pointercancel', 620, 325))
    await windowStub.emit('pointerup', pointerEvent('pointerup', 620, 325))
    expect(onCommit).not.toHaveBeenCalled()
    expect(api.isActive.value).toBe(false)
    unmount()
  })

  it('combines two touch pointers into pinch scale, rotation and centroid translation', async () => {
    const { api, onCommit, unmount } = mountSession()
    const touch = (x: number, y: number, pointerId: number) =>
      pointerEvent('pointerdown', x, y, {
        pointerId,
        pointerType: 'touch',
        button: 0,
      })

    api.startGesture({
      event: touch(450, 275, 10),
      target: target(),
      mode: 'move',
      frame,
      format,
    })
    expect(api.addPointer(touch(550, 275, 11))).toBe(true)

    await windowStub.emit('pointermove', touch(650, 275, 11))
    expect(api.previewOverride.value?.transform.scale).toBeCloseTo(2, 6)
    expect(api.previewOverride.value?.transform.x).toBeCloseTo(100, 6)
    expect(api.previewOverride.value?.transform.y).toBeCloseTo(0, 6)

    await windowStub.emit('pointermove', touch(500, 175, 10))
    await windowStub.emit('pointermove', touch(500, 375, 11))
    expect(api.previewOverride.value?.transform.scale).toBeCloseTo(2, 6)
    expect(api.previewOverride.value?.transform.rotation).toBeCloseTo(90, 6)
    expect(api.previewOverride.value?.transform.x).toBeCloseTo(0, 6)
    expect(api.previewOverride.value?.transform.y).toBeCloseTo(0, 6)

    // Lifting one finger keeps the gesture alive with the remaining pointer.
    await windowStub.emit('pointerup', touch(500, 375, 11))
    expect(api.isActive.value).toBe(true)
    await windowStub.emit('pointermove', touch(500, 325, 10))
    expect(api.isActive.value).toBe(true)
    await windowStub.emit('pointerup', touch(500, 325, 10))
    await Promise.resolve()
    expect(onCommit).toHaveBeenCalledTimes(1)
    const payload = onCommit.mock.calls[0][0] as PreviewCommitPayload
    expect(payload.mode).toBe('move')
    expect(payload.transform.scale).toBeCloseTo(2, 6)
    expect(payload.transform.rotation).toBeCloseTo(90, 6)
    expect(api.isActive.value).toBe(false)
    unmount()
  })

  it('blocks undo shortcuts while a gesture is active and keeps the override until commit resolves', async () => {
    let resolveCommit!: (value: boolean) => void
    const { api, onCommit, unmount } = mountSession({
      onCommit: () =>
        new Promise<boolean>((resolve) => {
          resolveCommit = resolve
        }),
    })
    api.startGesture({
      event: pointerEvent('pointerdown', 520, 275),
      target: target(),
      mode: 'move',
      frame,
      format,
    })
    await windowStub.emit('pointermove', pointerEvent('pointermove', 620, 325))
    const undoEvent = {
      key: 'z',
      ctrlKey: true,
      metaKey: false,
      preventDefault: vi.fn(),
      stopImmediatePropagation: vi.fn(),
    } as unknown as KeyboardEvent
    await windowStub.emit('keydown', undoEvent)
    expect(undoEvent.preventDefault).toHaveBeenCalled()
    expect(api.isActive.value).toBe(true)

    const pendingUp = windowStub.emit('pointerup', pointerEvent('pointerup', 620, 325))
    await Promise.resolve()
    expect(api.isCommitting.value).toBe(true)
    expect(api.previewOverride.value?.transform.x).toBeCloseTo(200, 6)
    resolveCommit(true)
    await pendingUp
    expect(onCommit).toHaveBeenCalledTimes(1)
    expect(api.isActive.value).toBe(false)
    expect(api.previewOverride.value).toBeNull()
    unmount()
  })
})
