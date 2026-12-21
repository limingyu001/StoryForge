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

export type AssetSubTab = 'assets' | 'library' | 'storyboard' | 'transcript'

export const LEFT_CATEGORIES: ReadonlyArray<{ key: LeftCategory; label: string }> = [
  { key: 'assets', label: '素材' },
  { key: 'subtitle', label: '字幕' },
  { key: 'transition', label: '转场' },
]

export const ASSET_SUB_TABS: ReadonlyArray<{ key: AssetSubTab; label: string }> = [
  { key: 'assets', label: '素材池' },
  { key: 'library', label: '素材库' },
  { key: 'storyboard', label: '分镜' },
  { key: 'transcript', label: '转录' },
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
