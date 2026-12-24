import type {
  LibraryAssetCard,
  LibraryHybridSearchParams,
  LibraryTypeInfo,
} from '@/types/assetLibrary'
import { formatDuration } from '@/utils/time'

export const CANONICAL_LIBRARY_TYPES: Array<Pick<LibraryTypeInfo, 'type' | 'display_name'>> = [
  { type: 'bgm', display_name: '背景音乐' },
  { type: 'sfx', display_name: '音效' },
  { type: 'fonts', display_name: '字体' },
  { type: 'art_text', display_name: '艺术字' },
  { type: 'filters', display_name: '滤镜' },
  { type: 'transitions', display_name: '转场' },
  { type: 'overlays', display_name: '视觉叠加' },
  { type: 'motion_graphics', display_name: '动态图形' },
]

export const LIBRARY_TYPE_LABELS: Record<string, string> = Object.fromEntries(
  CANONICAL_LIBRARY_TYPES.map((item) => [item.type, item.display_name]),
)

export const AUDIO_LIBRARY_TYPES = new Set(['bgm', 'sfx'])
export const EFFECT_LIBRARY_TYPES = new Set(['filters', 'transitions'])
export const VIDEO_LIBRARY_FORMATS = new Set(['mp4', 'mov', 'webm', 'm4v'])
export const IMPORTABLE_LIBRARY_TYPES = new Set([
  'bgm',
  'sfx',
  'fonts',
  'art_text',
  'filters',
  'transitions',
  'overlays',
  'motion_graphics',
])

export interface LibraryFilterInput {
  genre: string
  mood: string
  bpm: string
  bpmMin: string
  bpmMax: string
  durationMinSec: string
  durationMaxSec: string
}

export function emptyLibraryFilters(): LibraryFilterInput {
  return {
    genre: '',
    mood: '',
    bpm: '',
    bpmMin: '',
    bpmMax: '',
    durationMinSec: '',
    durationMaxSec: '',
  }
}

export function libraryTypeLabel(type: string, types: Array<Pick<LibraryTypeInfo, 'type' | 'display_name'>> = []): string {
  return (
    types.find((entry) => entry.type === type)?.display_name ??
    LIBRARY_TYPE_LABELS[type] ??
    type
  )
}

export function isAudioLibraryItem(item: Pick<LibraryAssetCard, 'type'>): boolean {
  return AUDIO_LIBRARY_TYPES.has(item.type)
}

export function isEffectLibraryItem(item: Pick<LibraryAssetCard, 'type'>): boolean {
  return EFFECT_LIBRARY_TYPES.has(item.type)
}

export function isVideoLibraryItem(item: Pick<LibraryAssetCard, 'type' | 'format'>): boolean {
  return (
    (item.type === 'overlays' || item.type === 'motion_graphics') &&
    VIDEO_LIBRARY_FORMATS.has((item.format ?? '').toLowerCase())
  )
}

export function parseFiniteNumber(value: string): number | undefined {
  const trimmed = value.trim()
  if (!trimmed) return undefined
  const parsed = Number(trimmed)
  return Number.isFinite(parsed) ? parsed : undefined
}

export function buildLibraryFilterParams(
  filters: LibraryFilterInput,
): Pick<
  LibraryHybridSearchParams,
  'genre' | 'mood' | 'bpm' | 'bpm_min' | 'bpm_max' | 'duration_min_ms' | 'duration_max_ms'
> {
  const params: Pick<
    LibraryHybridSearchParams,
    'genre' | 'mood' | 'bpm' | 'bpm_min' | 'bpm_max' | 'duration_min_ms' | 'duration_max_ms'
  > = {}
  const genre = filters.genre.trim()
  const mood = filters.mood.trim()
  if (genre) params.genre = genre
  if (mood) params.mood = mood
  const bpm = parseFiniteNumber(filters.bpm)
  const bpmMin = parseFiniteNumber(filters.bpmMin)
  const bpmMax = parseFiniteNumber(filters.bpmMax)
  if (bpm !== undefined) params.bpm = bpm
  if (bpmMin !== undefined) params.bpm_min = bpmMin
  if (bpmMax !== undefined) params.bpm_max = bpmMax
  const durationMinSec = parseFiniteNumber(filters.durationMinSec)
  const durationMaxSec = parseFiniteNumber(filters.durationMaxSec)
  if (durationMinSec !== undefined && durationMinSec >= 0) {
    params.duration_min_ms = Math.round(durationMinSec * 1000)
  }
  if (durationMaxSec !== undefined && durationMaxSec >= 0) {
    params.duration_max_ms = Math.round(durationMaxSec * 1000)
  }
  return params
}

export function hasActiveLibraryFilters(filters: LibraryFilterInput): boolean {
  return Object.values(filters).some((value) => value.trim().length > 0)
}

export function importDisabledReason(
  item: Pick<LibraryAssetCard, 'type' | 'imported' | 'installed'>,
  projectId: string | null | undefined,
): string {
  if (!IMPORTABLE_LIBRARY_TYPES.has(item.type)) return '该类型暂不支持导入'
  if (item.installed && EFFECT_LIBRARY_TYPES.has(item.type)) return ''
  if (item.imported) return ''
  if (!projectId) return '未打开项目：请先从「我的项目」打开一个项目后再导入'
  return ''
}

export function importButtonLabel(
  item: Pick<LibraryAssetCard, 'type' | 'imported' | 'installed'>,
): string {
  if (item.installed && EFFECT_LIBRARY_TYPES.has(item.type)) return '已安装'
  if (item.imported) return '已导入'
  if (item.type === 'fonts') return '导入字体'
  if (item.type === 'art_text') return '导入艺术字模板'
  if (item.type === 'overlays') return '导入叠加素材'
  if (item.type === 'motion_graphics') return '导入动态图形'
  if (EFFECT_LIBRARY_TYPES.has(item.type)) return '安装到素材库'
  return '导入到当前项目'
}

const STRUCTURED_LABELS: Record<string, string> = {
  genre: '风格',
  bpm: 'BPM',
  mood: '情绪',
  duration_ms: '时长',
  family: '字体族',
  style: '字形',
  weight: '字重',
  manifest_category: '分类',
  manifest_schema: '规范',
  manifest_version: '版本',
  license: '授权',
  attribution: '署名',
}

const STRUCTURED_ORDER = [
  'genre',
  'mood',
  'bpm',
  'duration_ms',
  'family',
  'style',
  'weight',
  'manifest_category',
  'manifest_schema',
  'manifest_version',
]

const STRUCTURED_SKIP = new Set(['duration', 'license', 'attribution', 'manifest_id'])

export interface StructuredFact {
  key: string
  label: string
  value: string
}

function formatStructuredValue(key: string, value: unknown): string {
  if (value === null || value === undefined) return ''
  if (key === 'duration_ms' && typeof value === 'number') {
    return formatDuration(Math.round(value))
  }
  if (typeof value === 'number') {
    return Number.isInteger(value) ? String(value) : String(Number(value.toFixed(2)))
  }
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (typeof value === 'string') return value.trim()
  return ''
}

export function structuredFactEntries(
  structured: Record<string, unknown> | null | undefined,
): StructuredFact[] {
  if (!structured) return []
  const keys = Object.keys(structured).filter((key) => !STRUCTURED_SKIP.has(key))
  const ordered = [
    ...STRUCTURED_ORDER.filter((key) => keys.includes(key)),
    ...keys.filter((key) => !STRUCTURED_ORDER.includes(key)).sort(),
  ]
  const facts: StructuredFact[] = []
  for (const key of ordered) {
    const text = formatStructuredValue(key, structured[key])
    if (!text) continue
    facts.push({
      key,
      label: STRUCTURED_LABELS[key] ?? key,
      value: text,
    })
  }
  return facts
}
