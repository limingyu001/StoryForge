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
  duration_ms?: number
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