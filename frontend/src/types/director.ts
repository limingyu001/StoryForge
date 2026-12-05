export type DirectorJobStatus =
  | 'queued'
  | 'loading'
  | 'briefing'
  | 'planning'
  | 'scripting'
  | 'validating'
  | 'repairing'
  | 'awaiting_review'
  | 'completed'
  | 'failed'
  | 'cancelled'

export type DirectorStructure =
  | 'chaptered'
  | 'chronological'
  | 'three_act'
  | 'hook_first'
  | 'montage'

export type DirectorRole = 'hook' | 'build' | 'turn' | 'payoff' | 'outro'

export interface DirectorIntent {
  raw_text: string
  target_duration_ms: number
  must_keep: string[]
  must_avoid: string[]
  platform: 'bilibili' | 'youtube' | 'generic' | 'douyin'
  aspect_ratio: '16:9' | '9:16' | '1:1'
  language: string
  style_hint: string[]
  music: 'auto' | 'none' | 'library'
}

export interface DirectorPolicy {
  hitl?: boolean
  dry_run?: boolean
  narrative_preset?:
    | 'auto'
    | 'three_act'
    | 'chronological'
    | 'chaptered'
    | 'hook_first'
  short_source_action?: 'fail_fast' | 'clamp_to_source'
  review_timeout_action?: string
}

export interface DirectorCreatePayload {
  index?: Record<string, unknown>
  intent?: Partial<DirectorIntent>
  policy?: DirectorPolicy
  execute?: boolean
  background?: boolean
}

export interface DirectorJob {
  id: string
  project_id: string
  status: DirectorJobStatus
  degraded: boolean
  error_code: string | null
  error_message: string | null
  attempts: number
  repair_count: number
  revision_count: number
  cost_usd: number
  tokens_in: number
  tokens_out: number
  model: string
  input_hash: string
  has_plan: boolean
  started_at: string | null
  finished_at: string | null
  updated_at: string | null
}

export interface DirectorProgress {
  job_id: string
  status: DirectorJobStatus
  elapsed_seconds: number
  media_count: number
  scene_count: number
  moment_count: number
  utterance_count: number
  source_duration_ms: number
  structure_ready: boolean
  acts_done: number
  acts_total: number
  shots_done: number
  validation_ready: boolean
  current_act: string | null
  updated_at: string | null
}

export interface DirectorAct {
  act_id: string
  purpose: string
  target_ms: number
  media_ids: string[]
  scene_ids: string[]
}

export interface DirectorStory {
  structure: DirectorStructure
  logline: string
  acts: DirectorAct[]
}

export interface DirectorEvidenceRefs {
  scene_ids: string[]
  moment_ids: string[]
  utterance_ids: string[]
}

export interface DirectorShot {
  shot_id: string
  shot_key?: string
  act_id: string
  source: {
    media_id: string
    in_ms: number
    out_ms: number
  }
  role: DirectorRole
  purpose: string
  evidence_refs: DirectorEvidenceRefs
  speed: number
  transition_in: 'cut' | 'fade' | 'dissolve' | 'whip'
  transition_ms: number
  framing: {
    mode: 'original' | 'crop_center' | 'kenburns'
    scale: number
  }
  subtitle: {
    text: string
    style: string
    position: string
    in_offset_ms: number
    out_offset_ms: number
  } | null
  audio: {
    keep_native: boolean
    native_gain_db: number
    music_cue_id: string | null
    duck_db: number
  }
  confidence: number
  uncertain_reason: string | null
}

export interface DirectorMusicCue {
  cue_id: string
  asset_id: string | null
  act_id: string | null
  in_ms: number
  out_ms: number
  gain_db: number
  fade_in_ms: number
  fade_out_ms: number
  mood: string
}

export interface DirectorAudioPlan {
  mode: 'native_only' | 'music_over' | 'music_only' | 'ducked_mix'
  music_cues: DirectorMusicCue[]
  native_policy: {
    keep_dialogue: boolean
    mute_original: boolean
    normalize_lufs: number
  }
  silence_ranges: Array<{
    start_ms: number
    end_ms: number
    reason: string
  }>
}

export interface DirectorSelfCheck {
  coverage: number
  media_balance: Record<string, number>
  highlights_used: number
  act_balance: Record<string, number>
  warnings: string[]
  unused_top: string[]
}

export interface DirectorProvenance {
  model: string
  prompt_version: string
  tokens_in: number
  tokens_out: number
  cost_usd: number
  elapsed_ms: number
  attempts: number
  repair_attempts: number
  input_hash: string
  index_hash: string
}

export interface DirectorPlan {
  schema_version: string
  job_id: string
  project_id: string
  session_id?: string
  plan_revision?: number
  parent_plan_revision?: number | null
  revision_reason?: string
  status: 'ok' | 'degraded'
  degraded_reason: string | null
  brief: DirectorIntent & { assumptions: string[] }
  story: DirectorStory
  shots: DirectorShot[]
  audio_plan: DirectorAudioPlan
  render_spec: {
    width: number
    height: number
    fps: number
    total_duration_ms: number
    aspect_ratio: string
  }
  self_check: DirectorSelfCheck
  provenance: DirectorProvenance
}