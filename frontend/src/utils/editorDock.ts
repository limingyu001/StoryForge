import { isClipItem, isTextItem } from '@/types/editing'
import type {
  EditingClipItem,
  EditingItem,
  EditingTextItem,
  EditingTrack,
  TrackType,
  TransitionCatalogEntry,
} from '@/types/editing'

/**
 * 剪辑页外壳的纯逻辑：左栏分类、右栏上下分块比值、转场卡片的可放置判定。
 * 这些规则同时被外壳组件和测试使用，所以集中放在这里，避免两处写法漂移。
 */

export type LeftCategory = 'assets' | 'subtitle' | 'transition'

export type AssetSubTab = 'assets' | 'library' | 'storyboard'

export const LEFT_CATEGORIES: ReadonlyArray<{ key: LeftCategory; label: string }> = [
  { key: 'assets', label: '素材' },
  { key: 'subtitle', label: '字幕' },
  { key: 'transition', label: '转场' },
]

export const ASSET_SUB_TABS: ReadonlyArray<{ key: AssetSubTab; label: string }> = [
  { key: 'assets', label: '素材池' },
  { key: 'library', label: '素材库' },
  { key: 'storyboard', label: '分镜' },
]

export const RIGHT_DOCK_STORAGE_KEY = 'storyforge.editor.rightDock.ratio'
export const RIGHT_DOCK_DEFAULT_RATIO = 0.45
export const RIGHT_DOCK_MIN_RATIO = 0.22
export const RIGHT_DOCK_MAX_RATIO = 0.78

export function clampDockRatio(
  value: unknown,
  fallback = RIGHT_DOCK_DEFAULT_RATIO,
): number {
  const numeric = typeof value === 'number' ? value : Number(value)
  if (!Number.isFinite(numeric)) return fallback
  const clamped = Math.min(
    RIGHT_DOCK_MAX_RATIO,
    Math.max(RIGHT_DOCK_MIN_RATIO, numeric),
  )
  return Math.round(clamped * 1000) / 1000
}

export function readDockRatio(
  key: string,
  fallback = RIGHT_DOCK_DEFAULT_RATIO,
): number {
  try {
    const raw = globalThis.localStorage?.getItem(key)
    if (raw === null || raw === undefined) return fallback
    return clampDockRatio(Number(raw), fallback)
  } catch {
    return fallback
  }
}

export function writeDockRatio(key: string, ratio: number): void {
  try {
    globalThis.localStorage?.setItem(key, String(clampDockRatio(ratio)))
  } catch {
    // 偏好写不进去不影响编辑，忽略即可。
  }
}

/** 右栏上下块的 flex-grow 只取决于比例，抽出来便于测试。 */
export function rightDockStyleFor(ratio: number): { flexGrow: number } {
  return { flexGrow: clampDockRatio(ratio) }
}

export function transitionEntriesForTrack(
  entries: readonly TransitionCatalogEntry[],
  trackType: TrackType | null,
): TransitionCatalogEntry[] {
  if (!trackType) return [...entries]
  return entries.filter((entry) => entry.track_types.includes(trackType))
}

export function transitionDurationLabel(entry: {
  min_duration_ms: number
  max_duration_ms: number
}): string {
  const seconds = (ms: number) => `${(Math.max(0, ms) / 1000).toFixed(1)}s`
  if (entry.min_duration_ms === entry.max_duration_ms) {
    return seconds(entry.min_duration_ms)
  }
  return `${seconds(entry.min_duration_ms)}–${seconds(entry.max_duration_ms)}`
}

export function nextItemOnTrack(
  track: EditingTrack | null,
  item: EditingItem | null,
): EditingItem | null {
  if (!track || !item) return null
  return (
    track.items
      .filter((entry) => entry.timeline_start_ms >= item.timeline_end_ms)
      .sort((a, b) => a.timeline_start_ms - b.timeline_start_ms)[0] ?? null
  )
}

export interface CutTarget {
  from: EditingClipItem
  to: EditingClipItem
}

/** 选中片段能否与同轨紧邻的下一个片段组成合法切点（转场只能落在这种切点上）。 */
export function cutTargetForSelection(
  track: EditingTrack | null,
  item: EditingItem | null,
): CutTarget | null {
  if (!track || !item) return null
  if (track.type === 'subtitle') return null
  if (!isClipItem(item)) return null
  const next = nextItemOnTrack(track, item)
  if (!next || !isClipItem(next)) return null
  if (item.timeline_end_ms !== next.timeline_start_ms) return null
  return { from: item, to: next }
}

export function canApplyTransition(
  track: EditingTrack | null,
  item: EditingItem | null,
  entries: readonly TransitionCatalogEntry[],
): boolean {
  if (!cutTargetForSelection(track, item)) return false
  return transitionEntriesForTrack(entries, track?.type ?? null).length > 0
}

/** 字幕轨上的全部文字片段，按时间线顺序排列。 */
export function subtitleItemsForTracks(
  tracks: readonly EditingTrack[] | null | undefined,
): EditingTextItem[] {
  if (!tracks?.length) return []
  return tracks
    .filter((track) => track.type === 'subtitle')
    .flatMap((track) => track.items)
    .filter((item): item is EditingTextItem => isTextItem(item))
    .sort((a, b) => a.timeline_start_ms - b.timeline_start_ms)
}

/* ===== 工作台分栏拖拽：左栏宽度 / 右栏宽度 / 时间线高度 =====
   桌面端（>1023px）允许拖动三处分隔：左栏右缘、预览区右缘（右栏左缘）、时间线上缘。
   尺寸以像素持久化；拖动时按当前布局容器尺寸夹紧，保证预览区永远留得下。 */

export const EDITOR_LAYOUT_STORAGE_KEY = 'storyforge.editor.layout.sizes'
/** 与 EditorView 中 .editor-layout 的 gap 保持一致。 */
export const EDITOR_LAYOUT_GAP = 10
export const LEFT_PANEL_MIN_WIDTH = 240
export const CENTER_STAGE_MIN_WIDTH = 360
export const RIGHT_PANEL_MIN_WIDTH = 300
export const TIMELINE_MIN_HEIGHT = 160
/** 时间线上方至少要留出的高度（预览区 + 工具栏）。 */
export const TIMELINE_MAIN_MIN_HEIGHT = 220
/** 键盘方向键每次调整的像素。 */
export const LAYOUT_RESIZE_STEP = 16

export interface EditorPanelSizes {
  left: number | null
  right: number | null
  timeline: number | null
}

export function emptyEditorPanelSizes(): EditorPanelSizes {
  return { left: null, right: null, timeline: null }
}

function positiveOrNull(value: unknown): number | null {
  const numeric = typeof value === 'number' ? value : Number(value)
  return Number.isFinite(numeric) && numeric > 0 ? Math.round(numeric) : null
}

/** 读取上次拖好的分栏尺寸；没有记录或内容损坏时返回全 null（走 CSS 默认响应式尺寸）。 */
export function readEditorPanelSizes(): EditorPanelSizes {
  try {
    const raw = globalThis.localStorage?.getItem(EDITOR_LAYOUT_STORAGE_KEY)
    if (!raw) return emptyEditorPanelSizes()
    const parsed = JSON.parse(raw) as Record<string, unknown> | null
    if (!parsed || typeof parsed !== 'object') return emptyEditorPanelSizes()
    return {
      left: positiveOrNull(parsed.left),
      right: positiveOrNull(parsed.right),
      timeline: positiveOrNull(parsed.timeline),
    }
  } catch {
    return emptyEditorPanelSizes()
  }
}

export function writeEditorPanelSizes(sizes: EditorPanelSizes): void {
  try {
    if (sizes.left === null && sizes.right === null && sizes.timeline === null) {
      globalThis.localStorage?.removeItem(EDITOR_LAYOUT_STORAGE_KEY)
      return
    }
    globalThis.localStorage?.setItem(
      EDITOR_LAYOUT_STORAGE_KEY,
      JSON.stringify({
        left: sizes.left === null ? null : Math.round(sizes.left),
        right: sizes.right === null ? null : Math.round(sizes.right),
        timeline: sizes.timeline === null ? null : Math.round(sizes.timeline),
      }),
    )
  } catch {
    // 偏好写不进去不影响编辑，忽略即可。
  }
}

export function clampLeftPanelWidth(
  value: number,
  layoutWidth: number,
  rightWidth: number,
  gap = EDITOR_LAYOUT_GAP,
): number {
  if (!Number.isFinite(value)) return LEFT_PANEL_MIN_WIDTH
  const max = layoutWidth - rightWidth - CENTER_STAGE_MIN_WIDTH - gap * 2
  const upper = Math.max(LEFT_PANEL_MIN_WIDTH, max)
  return Math.round(Math.min(upper, Math.max(LEFT_PANEL_MIN_WIDTH, value)))
}

export function clampRightPanelWidth(
  value: number,
  layoutWidth: number,
  leftWidth: number,
  gap = EDITOR_LAYOUT_GAP,
): number {
  if (!Number.isFinite(value)) return RIGHT_PANEL_MIN_WIDTH
  const max = layoutWidth - leftWidth - CENTER_STAGE_MIN_WIDTH - gap * 2
  const upper = Math.max(RIGHT_PANEL_MIN_WIDTH, max)
  return Math.round(Math.min(upper, Math.max(RIGHT_PANEL_MIN_WIDTH, value)))
}

export function clampTimelinePanelHeight(
  value: number,
  layoutHeight: number,
  gap = EDITOR_LAYOUT_GAP,
): number {
  if (!Number.isFinite(value)) return TIMELINE_MIN_HEIGHT
  const max = layoutHeight - gap - TIMELINE_MAIN_MIN_HEIGHT
  const upper = Math.max(TIMELINE_MIN_HEIGHT, max)
  return Math.round(Math.min(upper, Math.max(TIMELINE_MIN_HEIGHT, value)))
}

/**
 * 把尺寸夹进当前布局容器后生成内联网格模板。
 * 三个尺寸任一缺失（用户没拖过）或容器还没测量出来时返回空对象，沿用 CSS 里的响应式列宽/行高。
 */
export function editorLayoutStyle(
  sizes: EditorPanelSizes,
  layoutWidth: number,
  layoutHeight: number,
  gap = EDITOR_LAYOUT_GAP,
): { gridTemplateColumns?: string; gridTemplateRows?: string } {
  if (sizes.left === null || sizes.right === null || sizes.timeline === null) return {}
  if (!(layoutWidth > 0) || !(layoutHeight > 0)) return {}
  const budget = layoutWidth - gap * 2 - CENTER_STAGE_MIN_WIDTH
  const minSum = LEFT_PANEL_MIN_WIDTH + RIGHT_PANEL_MIN_WIDTH
  let left = Math.max(LEFT_PANEL_MIN_WIDTH, sizes.left)
  let right = Math.max(RIGHT_PANEL_MIN_WIDTH, sizes.right)
  if (left + right > budget) {
    // 换了更小的屏幕：按左右各自高出下限的余量等比例收缩，而不是让一侧单独被压到最小。
    const slackLeft = left - LEFT_PANEL_MIN_WIDTH
    const slackRight = right - RIGHT_PANEL_MIN_WIDTH
    const slackBudget = Math.max(0, budget - minSum)
    const totalSlack = slackLeft + slackRight
    if (totalSlack > 0 && totalSlack > slackBudget) {
      const ratio = slackBudget / totalSlack
      left = LEFT_PANEL_MIN_WIDTH + slackLeft * ratio
      right = RIGHT_PANEL_MIN_WIDTH + slackRight * ratio
    }
  }
  const timeline = clampTimelinePanelHeight(sizes.timeline, layoutHeight, gap)
  return {
    gridTemplateColumns: `${Math.round(left)}px minmax(0, 1fr) ${Math.round(right)}px`,
    gridTemplateRows: `minmax(0, 1fr) ${timeline}px`,
  }
}

