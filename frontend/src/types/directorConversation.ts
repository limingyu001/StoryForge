export type DirectorSessionStatus = 'active' | 'archived'

export type DirectorArtifactKind = 'storyboard_revision' | 'detail_edit'

export type DirectorArtifactStatus =
  | 'draft'
  | 'awaiting_confirm'
  | 'awaiting_apply'
  | 'applying'
  | 'applied'
  | 'partial'
  | 'failed'
  | 'cancelled'
  | 'needs_clarification'
  | 'unsupported'
  | 'conflict'
  | 'rejected'

export type DirectorMessageMode = 'auto' | 'preview_only' | 'apply_directly'

export interface DirectorSession {
  id: string
  project_id: string
  plan_job_id: string
  status: DirectorSessionStatus
  active_plan_revision: number
  binding_ready: boolean
  first_cut_ready: boolean
  created_at: string | null
  updated_at: string | null
}

export interface DirectorTurnProgress {
  session_id: string
  client_message_id: string | null
  stage: string
  message: string
  elapsed_ms: number
  done: boolean
  error: string | null
}

export interface DirectorSelection {
  item_ids: string[]
  storyboard_shot_ids: string[]
  time_range_ms: number[] | null
  act_id: string | null
  description: string
}

export interface DirectorMessage {
  id: string
  session_id: string
  role: 'user' | 'director' | string
  text: string
  artifact_ids: string[]
  created_at: string | null
}

export interface DirectorArtifactTarget {
  type: string
  scope?: string | null
  act_id?: string | null
  shot_key?: string | null
  item_id?: string | null
  media_id?: string | null
  time_range_ms?: number[] | null
  description?: string
}

export interface DirectorDesiredOutcome {
  description?: string
  content?: string | null
  examples?: string[]
  must_keep?: string[]
  must_avoid?: string[]
}

export interface DirectorArtifactPayload {
  kind: DirectorArtifactKind
  schema_version?: string
  human_summary?: string
  warnings?: string[]
  intent?: {
    raw_text?: string
    summary?: string
    category?: string
    scope?: string
  }
  targets?: DirectorArtifactTarget[]
  desired_outcome?: DirectorDesiredOutcome
  constraints?: {
    preserve_shot_list?: boolean
    preserve_shot_order?: boolean
    preserve_total_duration?: boolean
    protect_user_edits?: boolean
    allowed_changes?: string[]
    forbidden_changes?: string[]
  }
  acceptance?: Array<{ check: string; note?: string }>
  affected_shot_keys?: string[]
  shots?: Array<{ shot_key?: string; shot_id?: string; act_id?: string; purpose?: string }>
  story?: {
    structure?: string
    logline?: string
    acts?: Array<{ act_id: string; purpose?: string; target_ms?: number }>
  }
  base?: {
    plan_job_id?: string
    plan_revision?: number
    editing_revision?: number
  }
}

export interface DirectorApplyReport {
  artifact_id?: string
  status?: string
  base_revision?: number
  new_revision?: number
  interpreted_as?: string
  shot_list_changed?: boolean
  shot_list_diff?: {
    added?: string[]
    removed?: string[]
    reordered?: string[]
    source_changed?: string[]
  }
  deviations?: Array<{
    op_id?: string
    target?: string
    requested?: Record<string, unknown>
    actual?: Record<string, unknown>
    reason?: string
  }>
  conflicts?: string[]
  warnings?: string[]
  total_duration_ms?: number
  undo_version_id?: string | null
  applied_at?: string | null
}

export interface DirectorArtifact {
  id: string
  session_id: string
  kind: DirectorArtifactKind
  status: DirectorArtifactStatus
  base_plan_revision: number
  base_editing_revision: number
  human_summary: string
  payload: DirectorArtifactPayload
  report: DirectorApplyReport | null
  created_at: string | null
  updated_at: string | null
  applied_at: string | null
}

export interface DirectorTurn {
  message: DirectorMessage
  artifacts: DirectorArtifact[]
  needs_clarification: boolean
  clarification_question: string | null
  status: DirectorArtifactStatus | string
}

export interface DirectorCapabilities {
  supported_detail_categories: string[]
  limits: Record<string, unknown>
  text_animations: string[]
  transition_types: string[]
  supports_dry_run: boolean
  supports_atomic_apply: boolean
}