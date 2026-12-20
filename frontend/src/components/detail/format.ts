import type { AnalysisSpan, AnalysisSpanRead } from '@/types/analysis'

export function formatClock(ms: number): string {
  const totalSeconds = Math.max(0, ms) / 1000
  const minutes = Math.floor(totalSeconds / 60)
  const seconds = totalSeconds % 60
  const whole = Math.floor(seconds)
  const tenths = Math.floor((seconds - whole) * 10)
  const base = `${String(minutes).padStart(2, '0')}:${String(whole).padStart(2, '0')}`
  return tenths > 0 ? `${base}.${tenths}` : base
}

type SpanLike = AnalysisSpan | AnalysisSpanRead | null | undefined

export function formatSpan(span?: SpanLike): string {
  if (!span || span.start_ms == null) return '--:--'
  if (span.end_ms == null || span.end_ms <= span.start_ms) return formatClock(span.start_ms)
  return `${formatClock(span.start_ms)} - ${formatClock(span.end_ms)}`
}

export function formatDurationMs(ms: number | null | undefined): string {
  if (ms == null || !Number.isFinite(ms) || ms <= 0) return '—'
  return formatClock(ms)
}

export function formatElapsed(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds))
  const minutes = Math.floor(total / 60)
  const rest = total % 60
  return minutes > 0 ? `${minutes} 分 ${String(rest).padStart(2, '0')} 秒` : `${rest} 秒`
}

export function formatScore(score: number): string {
  if (!Number.isFinite(score)) return '—'
  return score.toFixed(3)
}

export interface SearchKindOption {
  value: string
  label: string
}

export const SEARCH_KIND_OPTIONS: SearchKindOption[] = [
  { value: 'overall', label: '整体摘要' },
  { value: 'scene', label: '场景' },
  { value: 'utterance', label: '对白' },
  { value: 'moment', label: '关键瞬间' },
  { value: 'frame', label: '画面' },
  { value: 'audio_event', label: '声音事件' },
  { value: 'change', label: '画面变化' },
]

const SEARCH_KIND_LABELS: Record<string, string> = Object.fromEntries(
  SEARCH_KIND_OPTIONS.map((option) => [option.value, option.label]),
)

export function kindLabel(kind: string): string {
  return SEARCH_KIND_LABELS[kind] ?? kind
}

export const MEDIA_TYPE_LABELS: Record<string, string> = {
  video: '视频',
  audio: '音频',
  image: '图片',
  art_text: '艺术字',
}

export function mediaTypeLabel(fileType: string | undefined): string {
  return fileType ? (MEDIA_TYPE_LABELS[fileType] ?? '其他') : '其他'
}