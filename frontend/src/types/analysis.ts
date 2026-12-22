export type EngineStatus =
  | 'queued'
  | 'running'
  | 'succeeded'
  | 'partial'
  | 'failed'
  | 'canceled'

export type IndexStatus = 'pending' | 'indexing' | 'ready' | 'failed'

export type AnalysisWarning = string | Record<string, unknown>

export interface AnalysisRun {
  run_id: string
  media_id: string
  media_file_name: string
  engine_status: EngineStatus
  index_status: IndexStatus
  stage: string | null
  progress: number
  message: string | null
  elapsed_seconds: number
  warnings: AnalysisWarning[]
  error: string | null
  is_active: boolean
  reused_from_run_id?: string | null
  detail_available: boolean
  index_available: boolean
  created_at: string
  started_at: string | null
  finished_at: string | null
}

export interface AnalysisSpan {
  start_ms: number | null
  end_ms: number | null
}

export type AnalysisBatchAction = 'started' | 'reindexed' | 'skipped' | 'failed'

export interface AnalysisBatchItem {
  media_id: string
  media_file_name: string
  action: AnalysisBatchAction
  message: string | null
}

export interface AnalysisBatchResponse {
  total: number
  started: number
  reindexed: number
  skipped: number
  failed: number
  items: AnalysisBatchItem[]
}

export interface AnalysisOverall {
  title?: string
  one_line_summary?: string
  summary?: string
  content_type?: string
  tone?: string[]
  keywords?: string[]
  main_subjects?: Array<{ name?: string; scene_ids?: string[] }>
  locations?: Array<{ name?: string; scene_ids?: string[] }>
}

export interface AnalysisScene {
  scene_id: string
  status?: string
  span?: AnalysisSpan
  summary?: string
  tags?: string[]
  narrative_role?: string
  highlight?: boolean
  detail_ref?: string
}

export interface AnalysisIndex {
  schema_version?: string
  source_video?: string
  media_type?: string
  duration_ms?: number | null
  status?: string
  overall?: AnalysisOverall
  scenes?: AnalysisScene[]
  stats?: {
    scene_count?: number
    utterance_count?: number
    audio_event_count?: number
    key_moment_count?: number
  }
  truncated?: Record<string, boolean>
}

export interface RetrievalResult {
  run_id: string
  media_id: string
  media_file_name: string
  kind: string
  ref: string
  scene_id: string | null
  span: AnalysisSpan
  score: number
  text: string
  metadata: Record<string, unknown>
}

export interface RetrievalResponse {
  query: string
  results: RetrievalResult[]
}

export interface AnalysisSearchRequest {
  query: string
  media_id?: string
  kinds?: string[]
  start_ms?: number
  end_ms?: number
  top_k?: number
}

export interface AnalysisSpanRead {
  start_ms: number
  end_ms: number
}

export interface AssetCardStructure {
  role: string | null
  span: AnalysisSpanRead
  summary: string
}

export interface AssetCardHighlight {
  span: AnalysisSpanRead
  title: string
  reason: string | null
}

export interface AssetCardStats {
  scene_count: number
  utterance_count: number
  key_moment_count: number
  audio_event_count: number
}

export interface AssetCard {
  asset_id: string
  name: string
  duration_ms: number | null
  analysis_status: string
  title: string
  one_line: string
  content_type: string
  tone: string[]
  keywords: string[]
  structure: AssetCardStructure[]
  highlights: AssetCardHighlight[]
  stats: AssetCardStats
}

export interface AssetCardsResponse {
  cards: AssetCard[]
  omitted: number
  truncated: boolean
}

export interface AssetCardsQuery {
  ids?: string[]
  max_chars?: number
}

export interface AnalysisWindowScene {
  scene_id: string | null
  ref: string
  span: AnalysisSpanRead
  summary: string
  narrative_role: string | null
  tags: string[]
  usable_ranges: AnalysisSpanRead[]
}

export interface AnalysisWindowMoment {
  moment_id: string | null
  ref: string
  span: AnalysisSpanRead
  title: string
  reason: string | null
}

export interface AnalysisWindowUtterance {
  utterance_id: string | null
  ref: string
  span: AnalysisSpanRead
  text: string
}

export interface AnalysisWindowAudioEvent {
  event_id: string | null
  ref: string
  span: AnalysisSpanRead
  label: string
}

export interface AnalysisWindowFrame {
  timestamp_ms: number
  ref: string
  description: string
  reason: string | null
}

export interface AnalysisWindowChange {
  change_id: string | null
  ref: string
  span: AnalysisSpanRead
  description: string
}

export interface AnalysisWindowResponse {
  asset_id: string
  run_id: string
  window: AnalysisSpanRead
  scenes: AnalysisWindowScene[]
  moments: AnalysisWindowMoment[]
  utterances: AnalysisWindowUtterance[]
  audio_events: AnalysisWindowAudioEvent[]
  frames: AnalysisWindowFrame[]
  changes: AnalysisWindowChange[]
  usable_ranges: AnalysisSpanRead[]
  truncated: boolean
}

export interface AnalysisWindowQuery {
  start_ms?: number
  end_ms?: number
  kinds?: string[]
  max_frames?: number
}

/** Full analysis detail document returned by GET /analysis/runs/{run_id}/detail. */
export interface AnalysisDetailMeta {
  source_video?: string
  duration_ms?: number
  has_audio?: boolean
  status?: string
  analyzed_at_utc?: string
  warnings?: AnalysisWarning[]
  models?: Record<string, string>
}

export interface AnalysisDetailEntity {
  name?: string
  description?: string
  scene_ids?: string[]
}

export interface AnalysisDetailNarrativeStep {
  name?: string
  span?: AnalysisSpan
  description?: string
}

export interface AnalysisDetailSuggestion {
  span?: AnalysisSpan
  suggestion?: string
  reason?: string
}

export interface AnalysisDetailOverall {
  title?: string
  one_line_summary?: string
  summary?: string
  content_type?: string
  tone?: string[]
  keywords?: string[]
  narrative_structure?: AnalysisDetailNarrativeStep[]
  main_subjects?: AnalysisDetailEntity[]
  locations?: AnalysisDetailEntity[]
  cross_modal_insights?: string[]
  editing_suggestions?: AnalysisDetailSuggestion[]
}

export interface AnalysisDetailScene {
  scene_id?: string
  status?: string
  span?: AnalysisSpan
  summary?: string
  tags?: string[]
  narrative_role?: string
  highlight?: boolean
  cross_modal?: string[]
  usable_ranges?: AnalysisSpan[]
  visual_change_ids?: string[]
  audio_event_ids?: string[]
  utterance_ids?: string[]
}

export interface AnalysisDetailMoment {
  moment_id?: string
  span?: AnalysisSpan
  title?: string
  description?: string
  reason?: string
  scene_id?: string
  modalities?: string[]
  detail_ref?: string
}

export interface AnalysisDetailUtterance {
  utterance_id?: string
  span?: AnalysisSpan
  text?: string
}

export interface AnalysisDetailAudioEvent {
  event_id?: string
  span?: AnalysisSpan
  label?: string
}

export interface AnalysisDetailFrame {
  timestamp_ms?: number
  ref?: string
  description?: string
  reason?: string
}

export interface AnalysisDetailChange {
  change_id?: string
  span?: AnalysisSpan
  description?: string
}

export interface AnalysisDetailVisualSegment {
  segment_id?: string
  span?: AnalysisSpan
  frames?: AnalysisDetailFrame[]
  changes?: AnalysisDetailChange[]
}

export interface AnalysisDetailDimensions {
  visual?: {
    segments?: AnalysisDetailVisualSegment[]
  }
  audio?: {
    events?: AnalysisDetailAudioEvent[]
  }
  speech?: {
    utterances?: AnalysisDetailUtterance[]
  }
}

export interface AnalysisDetail {
  schema_version?: string
  time_unit?: string
  meta?: AnalysisDetailMeta
  overall?: AnalysisDetailOverall
  scenes?: AnalysisDetailScene[]
  key_moments?: AnalysisDetailMoment[]
  dimensions?: AnalysisDetailDimensions
  timeline?: Array<Record<string, unknown>>
}