import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  CENTER_STAGE_MIN_WIDTH,
  EDITOR_LAYOUT_GAP,
  EDITOR_LAYOUT_STORAGE_KEY,
  LEFT_PANEL_MIN_WIDTH,
  RIGHT_PANEL_MIN_WIDTH,
  TIMELINE_MAIN_MIN_HEIGHT,
  TIMELINE_MIN_HEIGHT,
  clampLeftPanelWidth,
  clampRightPanelWidth,
  clampTimelinePanelHeight,
  editorLayoutStyle,
  emptyEditorPanelSizes,
  readEditorPanelSizes,
  writeEditorPanelSizes,
} from '@/utils/editorDock'

function memoryStorage(): Storage {
  const store = new Map<string, string>()
  return {
    get length() {
      return store.size
    },
    clear: () => store.clear(),
    getItem: (key: string) => store.get(key) ?? null,
    key: (index: number) => Array.from(store.keys())[index] ?? null,
    removeItem: (key: string) => void store.delete(key),
    setItem: (key: string, value: string) => void store.set(key, String(value)),
  }
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('editor panel size persistence', () => {
  it('round-trips left / right / timeline sizes through localStorage', () => {
    vi.stubGlobal('localStorage', memoryStorage())
    writeEditorPanelSizes({ left: 380, right: 410, timeline: 260 })
    expect(readEditorPanelSizes()).toEqual({ left: 380, right: 410, timeline: 260 })
  })

  it('clears the record when everything is reset to defaults', () => {
    const storage = memoryStorage()
    vi.stubGlobal('localStorage', storage)
    writeEditorPanelSizes({ left: 380, right: 410, timeline: 260 })
    writeEditorPanelSizes(emptyEditorPanelSizes())
    expect(storage.getItem(EDITOR_LAYOUT_STORAGE_KEY)).toBeNull()
    expect(readEditorPanelSizes()).toEqual(emptyEditorPanelSizes())
  })

  it('falls back to defaults when the stored value is corrupted', () => {
    const storage = memoryStorage()
    vi.stubGlobal('localStorage', storage)
    storage.setItem(EDITOR_LAYOUT_STORAGE_KEY, '{not-json')
    expect(readEditorPanelSizes()).toEqual(emptyEditorPanelSizes())
    storage.setItem(EDITOR_LAYOUT_STORAGE_KEY, JSON.stringify({ left: -5, right: 'x', timeline: 300 }))
    expect(readEditorPanelSizes()).toEqual({ left: null, right: null, timeline: 300 })
  })
})

describe('editor panel size clamping', () => {
  const width = 1400
  const height = 700

  it('keeps the left panel above its minimum and leaves the center stage room', () => {
    expect(clampLeftPanelWidth(100, width, 340)).toBe(LEFT_PANEL_MIN_WIDTH)
    expect(clampLeftPanelWidth(600, width, 340)).toBe(600)
    const max = width - 340 - CENTER_STAGE_MIN_WIDTH - EDITOR_LAYOUT_GAP * 2
    expect(clampLeftPanelWidth(5000, width, 340)).toBe(max)
  })

  it('keeps the right panel above its minimum and leaves the center stage room', () => {
    expect(clampRightPanelWidth(100, width, 300)).toBe(RIGHT_PANEL_MIN_WIDTH)
    expect(clampRightPanelWidth(900, width, 300)).toBe(
      width - 300 - CENTER_STAGE_MIN_WIDTH - EDITOR_LAYOUT_GAP * 2,
    )
  })

  it('keeps the timeline between its minimum and the space left under the preview', () => {
    expect(clampTimelinePanelHeight(20, height)).toBe(TIMELINE_MIN_HEIGHT)
    expect(clampTimelinePanelHeight(300, height)).toBe(300)
    expect(clampTimelinePanelHeight(9999, height)).toBe(
      height - EDITOR_LAYOUT_GAP - TIMELINE_MAIN_MIN_HEIGHT,
    )
  })
})

describe('editor layout grid template', () => {
  it('uses the CSS defaults until the user drags a splitter', () => {
    expect(editorLayoutStyle(emptyEditorPanelSizes(), 1400, 700)).toEqual({})
  })

  it('builds fixed side columns plus a flexible center and a fixed timeline row', () => {
    expect(
      editorLayoutStyle({ left: 400, right: 380, timeline: 300 }, 1400, 700),
    ).toEqual({
      gridTemplateColumns: '400px minmax(0, 1fr) 380px',
      gridTemplateRows: 'minmax(0, 1fr) 300px',
    })
  })

  it('shrinks both side panels proportionally when restored on a smaller viewport', () => {
    // 可用宽度 = 1400 - 2*10 - 360(预览区最小) = 1020；左/右下限 240/300，余量 160/690 按 480 的预算等比例收缩
    const style = editorLayoutStyle({ left: 400, right: 990, timeline: 9999 }, 1400, 700)
    expect(style.gridTemplateColumns).toBe('330px minmax(0, 1fr) 690px')
    expect(style.gridTemplateRows).toBe('minmax(0, 1fr) 470px')
  })

  it('waits for a measured container before applying fixed sizes', () => {
    expect(editorLayoutStyle({ left: 400, right: 380, timeline: 300 }, 0, 0)).toEqual({})
  })
})
