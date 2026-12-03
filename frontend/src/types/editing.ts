export type AssetAvailability = 'online' | 'offline'
export type AnalysisStatus = 'missing' | 'queued' | 'running' | 'ready' | 'failed'
export type SaveState = 'idle' | 'saving' | 'saved' | 'conflict' | 'error'

export interface EditingAsset {
  id: string
  type: 'video'
  name: string
  media_id: string | null
  size_bytes: number | null
  duration_ms: number | null
  width: number | null
  height: number | null
  fps: number | null
  has_audio: boolean | null
  availability: AssetAvailability
  analysis_status: AnalysisStatus
  tags: string[]
  rating: number | null
}

export interface EditingClipSource {
  asset_id: string
  in_ms: number
  out_ms: number
}

export interface EditingItem {
  id: string
  kind: 'clip'
  name: string | null
  timeline_start_ms: number
  timeline_end_ms: number
  duration_ms: number
  speed: number
  enabled: boolean
  source: EditingClipSource
}

export interface EditingTrackState {
  locked: boolean
  muted: boolean
  solo: boolean
  hidden: boolean
}

export interface EditingTrack {
  id: string
  type: 'video' | 'audio' | 'subtitle'
  name: string
  index: number
  state: EditingTrackState
  items: EditingItem[]
}

export interface EditingFormat {
  fps: number
  width: number
  height: number
  sample_rate: number
  color_space: string
}

export interface EditingSequence {
  id: string
  name: string
  revision: number
  locked: boolean
  duration_ms: number
  format: EditingFormat
  tracks: EditingTrack[]
  transitions: unknown[]
  markers: unknown[]
}

export interface EditingSettings {
  default_fps: number
  default_resolution: { width: number; height: number }
  audio_sample_rate: number
  color_space: string
  language: string
  frame_snap: boolean
}

export interface EditingProject {
  project_id: string
  project_name: string
  revision: number
  recovered_from: 'backup' | null
  settings: EditingSettings
  assets: EditingAsset[]
  sequences: EditingSequence[]
  warnings: string[]
}

export interface EditingMutationResponse {
  revision: number
  sequence: EditingSequence
  created_item: EditingItem | null
  updated_items: EditingItem[]
  deleted_item_id: string | null
  warnings: string[]
  idempotent_replay: boolean
  recovered_from: 'backup' | null
}

export interface AddClipPayload {
  asset_id: string
  track_id?: string | null
  timeline_start_ms?: number | null
  source_in_ms?: number
  source_out_ms?: number | null
  expected_revision: number
  idempotency_key?: string | null
}

export interface UpdateClipPayload {
  timeline_start_ms?: number | null
  source_in_ms?: number | null
  source_out_ms?: number | null
  enabled?: boolean | null
  expected_revision: number
  idempotency_key?: string | null
}

export interface SplitClipPayload {
  at_ms: number
  expected_revision: number
  idempotency_key?: string | null
}