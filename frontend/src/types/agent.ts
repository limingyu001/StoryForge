export interface AgentSelection {
  item_ids: string[]
  asset_ids: string[]
  time_range?: { start_ms: number; end_ms: number } | null
}

export interface AgentSession {
  session_id: string
  project_id: string
  status: string
  active_draft_id: string | null
  current_turn_id: string | null
  state: Record<string, unknown>
  created_at?: string | null
  updated_at?: string | null
}

export interface AgentTurn {
  turn_id: string
  project_id: string
  session_id: string | null
  status: string
  stage: string | null
  draft_id: string | null
  input: Record<string, unknown>
  result: Record<string, unknown>
  error_code: string | null
  error_message: string | null
  tokens_in: number
  tokens_out: number
  cost_usd: number
  model: string
  prompt_version: string
  started_at: string | null
  finished_at: string | null
  updated_at: string | null
}

export interface AgentEvent {
  seq: number
  turn_id: string
  event: string
  from_state: string
  to_state: string
  payload: Record<string, unknown>
  at: string | null
}

export interface AgentEventsResponse {
  turn_id: string
  status: string
  events: AgentEvent[]
}

export interface AgentMessagePayload {
  text: string
  client_message_id?: string
  selection?: AgentSelection | null
  playhead_ms?: number | null
  mode_hint?: 'storyboard' | 'shots_list' | 'instruction' | null
}

export interface AgentTurnAccepted {
  turn_id: string
  session_id: string
  status: string
  duplicate: boolean
}

export interface AgentArtifact {
  artifact_id: string
  session_id: string
  project_id: string
  kind: string
  status: string
  base_editing_revision: number
  base_sequence_revision: number | null
  payload: Record<string, unknown>
  report: Record<string, unknown>
  human_summary: string
  created_at: string | null
  updated_at: string | null
  applied_at: string | null
}

export interface AgentDraftItem {
  id: string
  kind: 'clip' | 'text' | 'overlay'
  track_id: string
  track_type: 'video' | 'audio' | 'subtitle' | 'overlay'
  start_ms: number
  end_ms: number
  duration_ms: number
  speed: number
  enabled: boolean
  asset_id: string | null
  source_in_ms: number | null
  source_out_ms: number | null
  beat_id: string | null
  text_preview: string | null
  text_role: string | null
  effect_types: string[]
  created_by: string | null
  updated_by: string | null
  user_modified: boolean
}

export interface AgentDraftTrack {
  id: string
  type: 'video' | 'audio' | 'subtitle' | 'overlay'
  name: string
  index: number
  state: { locked: boolean; muted: boolean; solo: boolean; hidden: boolean }
  items: AgentDraftItem[]
}

export interface AgentDraftTimeline {
  sequence_id: string
  sequence_revision: number
  total_duration_ms: number
  page: number
  page_size: number
  total: number
  has_more: boolean
  tracks: AgentDraftTrack[]
  warnings: string[]
  draft_revision: number | null
}

export interface AgentKeepDraftResult {
  draft_id: string
  project_id: string
  kept: boolean
  committed: boolean
  revision: number
  sequence_revision: number | null
  changed_item_ids: string[]
  warnings: string[]
  issues: string[]
}

export interface AgentStoryboardBeat {
  id: string
  order: number
  purpose: string
  narrative_role?: string | null
  duration_target_ms: number
  duration_range_ms: number[]
  preferred_asset_ids: string[]
  locked_asset_ids: string[]
  must_include: string[]
  must_avoid: string[]
  notes?: string | null
}