export type AssetAvailability = 'online' | 'offline'
export type AnalysisStatus = 'missing' | 'queued' | 'running' | 'ready' | 'failed'
export type SaveState = 'idle' | 'saving' | 'saved' | 'conflict' | 'error'
export type RecoveredFrom = 'backup' | 'snapshot' | null
export type ItemKind = 'clip' | 'text' | 'overlay'
export type TextRole = 'subtitle' | 'title' | 'lower_third' | 'caption' | 'note'
export type TrackType = 'video' | 'audio' | 'subtitle' | 'overlay'
export type RippleMode = 'lift' | 'ripple'
export type RippleScope = 'linked' | 'track' | 'all_tracks'

export interface LibrarySource {
  asset_id: string
  type: string
  version?: string | null
  sha256?: string | null
  license?: string | null
  attribution?: string | null
}

export interface ArtTextSlotDefinition {
  id: string
  label: string
  original: string
  font_family: string
  font_size: number
  occurrences: number
}

export interface ArtTextFontBinding {
  family: string
  project_font_id?: string | null
  library_asset_id?: string | null
  missing?: boolean
}

export interface ArtTextTemplateMeta {
  template: boolean
  canvas: { width: number; height: number }
  slots: ArtTextSlotDefinition[]
  families: string[]
  fonts: ArtTextFontBinding[]
  warnings?: string[]
}

export interface EditingAsset {
  id: string
  type: 'video' | 'audio' | 'image' | 'art_text'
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
  library?: LibrarySource | null
  art_text?: ArtTextTemplateMeta | null
}

export interface EditingFont {
  id: string
  name: string
  family: string
  format: string
  size_bytes: number
  license?: string | null
  attribution?: string | null
  library?: LibrarySource | null
  content_url: string
}

export interface EditingClipSource {
  asset_id: string
  in_ms: number
  out_ms: number
}

export type TransformProperty = 'x' | 'y' | 'scale' | 'rotation' | 'opacity'
export type KeyframeEasing = 'linear' | 'ease_in' | 'ease_out' | 'ease_in_out'
export type AnchorPoint =
  | 'center'
  | 'top_left'
  | 'top_right'
  | 'bottom_left'
  | 'bottom_right'

export interface TransformKeyframe {
  at_ms: number
  value: number
  easing: KeyframeEasing
}

export interface ItemTransform {
  x: number
  y: number
  scale: number
  rotation: number
  opacity: number
  anchor: AnchorPoint
  keyframes: Partial<Record<TransformProperty, TransformKeyframe[]>>
}

export interface EditingItemBase {
  id: string
  kind: ItemKind
  name: string | null
  timeline_start_ms: number
  timeline_end_ms: number
  duration_ms: number
  speed: number
  enabled: boolean
  shot_id: string | null
  beat_id: string | null
  linked_group_id: string | null
  effects: EditingEffect[]
  transform: ItemTransform
}

export type BlendMode =
  | 'normal'
  | 'multiply'
  | 'screen'
  | 'overlay'
  | 'darken'
  | 'lighten'
  | 'color-dodge'
  | 'color-burn'
  | 'hard-light'
  | 'soft-light'
  | 'difference'
  | 'exclusion'

export interface SpeedPoint {
  at: number
  speed: number
  easing: KeyframeEasing
}

export interface SpeedCurve {
  points: SpeedPoint[]
}

export interface AudioEnvelopePoint {
  at_ms: number
  gain_db: number
  easing: KeyframeEasing
}

export interface EditingClipItem extends EditingItemBase {
  kind: 'clip'
  source: EditingClipSource
  blend_mode: BlendMode
  speed_curve: SpeedCurve | null
  fade_in_ms: number
  fade_out_ms: number
  audio_envelope: AudioEnvelopePoint[] | null
}

export type TextAnimationPreset =
  | 'none'
  | 'fade'
  | 'slide_up'
  | 'slide_down'
  | 'pop'

export interface TextAnimation {
  preset: TextAnimationPreset
  in_ms: number
  out_ms: number
  distance_px: number
  easing: KeyframeEasing
}

export interface TextVisualStyle {
  font: {
    family: string
    asset_id?: string | null
    size_px: number
    weight: number
    italic: boolean
  }
  fill: { color: string; opacity: number }
  stroke: { color: string; width_px: number; opacity: number }
  shadow: {
    color: string
    opacity: number
    blur_px: number
    offset_x_px: number
    offset_y_px: number
  }
  background: { color: string; opacity: number; padding_px: number }
  position: { x_pct: number; y_pct: number; anchor: 'center' | 'left' | 'right' }
  alignment: 'left' | 'center' | 'right'
  line_height: number
  max_chars_per_line: number
  safe_area: { width_pct: number; height_pct: number }
  animation: TextAnimation | null
}

export interface EditingTextContent {
  content: string
  role: string
  style_id: string | null
  style: TextVisualStyle | null
  language: string
  speaker: string | null
  source_ref: { transcript_id: string; segment_id: string } | null
}

export interface EditingTextItem extends EditingItemBase {
  kind: 'text'
  text: EditingTextContent
}

export interface EditingArtTextContent {
  template_asset_id: string
  slots: Record<string, string>
}

export interface EditingOverlayContent {
  asset_id: string | null
  art_text: EditingArtTextContent | null
  fit: 'contain' | 'cover' | 'original'
}

export interface EditingOverlayItem extends EditingItemBase {
  kind: 'overlay'
  blend_mode: BlendMode
  overlay: EditingOverlayContent
}

export type EditingItem =
  | EditingClipItem
  | EditingTextItem
  | EditingOverlayItem

export function isClipItem(item: EditingItem | null | undefined): item is EditingClipItem {
  return Boolean(item && item.kind === 'clip')
}

export function isTextItem(item: EditingItem | null | undefined): item is EditingTextItem {
  return Boolean(item && item.kind === 'text')
}

export function isOverlayItem(
  item: EditingItem | null | undefined,
): item is EditingOverlayItem {
  return Boolean(item && item.kind === 'overlay')
}

export interface WaveformResponse {
  media_id: string
  points: number
  duration_ms: number | null
  peaks: number[]
  cached: boolean
  warnings: string[]
}

export interface SpeechInterval {
  start_ms: number
  end_ms: number
}

export interface SpeechIntervalsResponse {
  source: 'subtitle'
  intervals: SpeechInterval[]
  warnings: string[]
}

export interface EditingTrackState {
  locked: boolean
  muted: boolean
  solo: boolean
  hidden: boolean
}

export interface EditingTrack {
  id: string
  type: TrackType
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

export interface EditingStoryboardRef {
  id: string
  revision: number
}

export interface EditingEffectParam {
  mode: 'static' | 'keyframes'
  value?: number | string | boolean | null
  keyframes?: Array<Record<string, unknown>>
  extrapolation?: string | null
}

export interface EditingEffect {
  id: string
  type: string
  enabled: boolean
  params: Record<string, EditingEffectParam>
}

export interface EditingTransition {
  id: string
  track_id: string
  from_item_id: string
  to_item_id: string
  type: string
  duration_ms: number
  alignment: 'center' | 'start' | 'end'
  params: Record<string, unknown>
}

export interface EditingLinkedGroup {
  id: string
  type: 'av'
  item_ids: string[]
}

export interface EditingMarker {
  id: string
  time_ms: number
  name: string
  color: 'yellow' | 'green' | 'blue' | 'red' | 'purple'
  note: string | null
  item_id: string | null
  created_at?: string
}

export interface EditingSequence {
  id: string
  name: string
  revision: number
  locked: boolean
  duration_ms: number
  storyboard_ref: EditingStoryboardRef | null
  format: EditingFormat
  tracks: EditingTrack[]
  transitions: EditingTransition[]
  linked_groups: EditingLinkedGroup[]
  markers: EditingMarker[]
}

export interface EditingSettings {
  default_fps: number
  default_resolution: { width: number; height: number }
  audio_sample_rate: number
  color_space: string
  language: string
  frame_snap: boolean
  default_text_style_id?: string | null
}

export type StoryboardStatus = 'draft' | 'approved' | 'rejected' | 'archived'
export type ShotStatus = 'draft' | 'approved' | 'rejected'
export type StoryboardMode = 'beats' | 'shots'
export type NarrativeRole = 'hook' | 'build' | 'turn' | 'payoff' | 'outro'

export interface EditingBeat {
  id: string
  order: number
  purpose: string
  narrative_role: NarrativeRole | null
  duration_target_ms: number
  duration_range_ms: [number, number]
  preferred_asset_ids: string[]
  locked_asset_ids: string[]
  must_include: string[]
  must_avoid: string[]
  notes: string | null
}

export interface EditingCandidateRef {
  asset_id: string
  in_ms: number
  out_ms: number
  score: number | null
  reason: string | null
}

export interface EditingShot {
  id: string
  order: number
  intent: string
  duration_target_ms: number
  duration_range_ms: [number, number]
  must_include: string[]
  must_avoid: string[]
  candidate_refs: EditingCandidateRef[]
  status: ShotStatus
  notes: string | null
  created_at?: string
  updated_at?: string
}

export interface EditingStoryboard {
  id: string
  name: string
  revision: number
  status: StoryboardStatus
  mode: StoryboardMode
  brief: string
  platform: string
  target_duration_ms: number
  duration_range_ms: [number, number]
  constraints: Record<string, unknown>
  beats: EditingBeat[]
  shots: EditingShot[]
  approved_by: string | null
  approved_at: string | null
  created_at?: string
  updated_at?: string
}

export interface EditingTextStyle extends TextVisualStyle {
  id: string
  name: string
}

export interface EditingTranscriptSegment {
  id: string
  start_ms: number
  end_ms: number
  text: string
  speaker: string | null
  confidence: number | null
  analysis_utterance_id: string | null
}

export interface EditingTranscript {
  id: string
  asset_id: string
  language: string
  source: 'analysis' | 'asr'
  analysis_run_id: string | null
  timebase: { unit: 'ms'; granularity: 'vad_segment' }
  revision: number
  segments: EditingTranscriptSegment[]
  created_at?: string
  updated_at?: string
}

export interface EditingDirectorBinding {
  session_id?: string | null
  plan_job_id?: string | null
  plan_revision?: number | null
  first_cut_at?: string | null
  shot_map?: Record<string, Record<string, unknown>>
  beat_map?: Record<string, Record<string, unknown>>
  applied_detail_instruction_ids?: string[]
}

export interface EditingProject {
  schema_version: string
  project_id: string
  project_name: string
  revision: number
  recovered_from: RecoveredFrom
  settings: EditingSettings
  assets: EditingAsset[]
  fonts: EditingFont[]
  sequences: EditingSequence[]
  storyboards: EditingStoryboard[]
  text_styles: EditingTextStyle[]
  transcripts: EditingTranscript[]
  director_binding?: EditingDirectorBinding | null
  warnings: string[]
}

export interface EditingMutationResponse {
  revision: number
  sequence: EditingSequence
  created_item: EditingItem | null
  created_items: EditingItem[]
  updated_items: EditingItem[]
  deleted_item_id: string | null
  deleted_item_ids: string[]
  warnings: string[]
  idempotent_replay: boolean
  recovered_from: RecoveredFrom
}

export interface EditingStoryboardMutationResponse {
  revision: number
  storyboard_revision: number
  storyboard: EditingStoryboard
  warnings: string[]
  idempotent_replay: boolean
  recovered_from: RecoveredFrom
}

export interface EditingTranscriptMutationResponse {
  revision: number
  transcript: EditingTranscript
  warnings: string[]
  idempotent_replay: boolean
}

export interface EditingSubtitleGenerateResponse {
  revision: number
  created_items: EditingItem[]
  updated_items: EditingItem[]
  deleted_item_ids: string[]
  warnings: string[]
  idempotent_replay: boolean
}

export interface EditingTextStyleMutationResponse {
  revision: number
  text_style: EditingTextStyle
  warnings: string[]
  idempotent_replay: boolean
}

export interface EditingVersionEntry {
  id: string
  name: string
  description: string | null
  revision: number
  sha256: string
  created_by: string
  created_at: string
  session_id: string | null
  expires_at: string | null
}

export interface EditingVersionCreateResponse {
  revision: number
  index_revision: number
  version: EditingVersionEntry
}

export interface EditingCheckpointCreateResponse {
  revision: number
  index_revision: number
  checkpoint: EditingVersionEntry
}

export interface EditingRestoreResponse {
  revision: number
  restored_from: { type: string; id: string; revision: number }
  warnings: string[]
}

export interface EditingChangeRecord {
  revision: number
  at: string
  actor: string
  transaction_id: string
  op: string
  summary: string
  ops: Array<Record<string, unknown>>
  changed: Array<{ path: string; old: unknown; new: unknown; actor?: string; at?: string }>
}

export interface EditingChangeFeed {
  since_revision: number
  current_revision: number
  changes: EditingChangeRecord[]
}

export interface EditingWorkspaceState {
  active_sequence_id?: string
  active_storyboard_id?: string | null
  playhead?: { sequence_id: string; time_ms: number }
  timeline_view?: {
    zoom_px_per_second?: number
    scroll_ms?: number
    track_heights?: Record<string, number>
    snap_enabled?: boolean
    ripple_mode?: 'off' | 'lift' | 'ripple'
  }
  selection?: { item_ids?: string[]; track_ids?: string[]; asset_ids?: string[] }
  panel_layout?: Record<string, number>
}

export interface EditingWorkspaceRead {
  client_id: string
  state: EditingWorkspaceState
  updated_at: string | null
}

export interface EditingReconcileShot {
  shot_id: string
  order: number
  status: 'landed' | 'missing' | 'deviation'
  item_ids: string[]
  actual_duration_ms: number
  target_duration_ms: number
  deviation_ms: number
  missing: boolean
}

export interface EditingReconcileBeat {
  beat_id: string
  order: number
  status: 'landed' | 'missing' | 'deviation'
  item_ids: string[]
  actual_duration_ms: number
  target_duration_ms: number
  range_ms: number[]
  deviation_ms: number
  missing: boolean
}

export interface EditingReconcileResponse {
  storyboard_id: string
  storyboard_revision: number
  sequence_id: string
  mode: StoryboardMode
  shots: EditingReconcileShot[]
  beats: EditingReconcileBeat[]
  orphan_item_ids: string[]
}

export interface EditingValidateResponse {
  valid: boolean
  issues: string[]
  warnings: string[]
}

export interface FilterSpatialDefinition {
  kind: 'gaussian_blur' | 'sharpen'
  param?: string | null
  radius?: number
  amount?: number
}

export interface FilterRendererDefinition {
  kind: 'color_pipeline'
  matrix?: Array<number | string> | null
  curves?: Partial<Record<'r' | 'g' | 'b', string>> | null
  lut_size?: number
  spatial?: FilterSpatialDefinition[]
  mix?: number
  mix_param?: string | null
}

export interface EffectParamDefinition {
  name: string
  label?: string
  type: 'number' | 'boolean' | 'enum' | 'string'
  default: number | string | boolean
  min?: number
  max?: number
  options?: string[]
}

export interface EffectCatalogEntry {
  type: string
  label: string
  description?: string
  author?: string
  version?: string
  category?: string
  tags?: string[]
  thumbnail?: string
  source?: 'builtin' | 'library'
  kind?: 'core' | 'filter'
  targets: string[]
  params: EffectParamDefinition[]
  supports_keyframes: boolean
  renderer?: FilterRendererDefinition | null
}

export interface EffectCatalogResponse {
  version?: string
  types: EffectCatalogEntry[]
  errors?: string[]
}

export interface TransitionParamDefinition {
  name: string
  label?: string
  type: 'number' | 'enum' | 'boolean' | 'string'
  default: number | string | boolean
  min?: number
  max?: number
  options?: string[]
}

export interface TransitionCatalogEntry {
  type: string
  label: string
  description?: string
  author?: string
  version?: string
  category?: string
  tags?: string[]
  thumbnail?: string
  source?: 'builtin' | 'library'
  track_types: TrackType[]
  renderer: { kind: string }
  default_duration_ms: number
  min_duration_ms: number
  max_duration_ms: number
  default_alignment: 'center' | 'start' | 'end'
  alignments: Array<'center' | 'start' | 'end'>
  params: TransitionParamDefinition[]
}

export interface TransitionCatalogResponse {
  version: string
  types: TransitionCatalogEntry[]
  errors?: string[]
}

export type RenderStatus = 'queued' | 'running' | 'completed' | 'failed'

export type CoverSelection =
  | { mode: 'frame'; time_ms: number }
  | { mode: 'image'; cover_id: string }

export type RenderQuality = 'draft' | 'standard' | 'high'

export interface RenderCreatePayload {
  cover?: CoverSelection | null
  width?: number
  height?: number
  fps?: number
  video_bitrate_kbps?: number
  quality?: RenderQuality
  start_ms?: number
  end_ms?: number
}

export interface RenderJob {
  job_id: string
  status: RenderStatus
  progress: number
  message: string
  error: string | null
  output: string | null
  cover: string | null
  cover_mode: 'frame' | 'image' | null
  revision: number
  width: number
  height: number
  fps: number
  video_bitrate_kbps?: number
  audio_bitrate_kbps?: number
  estimated_size_bytes?: number | null
  size_bytes?: number | null
  duration_ms: number
  timeline_duration_ms?: number | null
  start_ms?: number
  end_ms?: number | null
  quality?: RenderQuality
  created_at: string
  updated_at: string
}

export interface RenderListResponse {
  jobs: RenderJob[]
}

// --- Request payloads -----------------------------------------------------

export interface TTSSynthesisRequest {
  text: string
  voice?: string | null
  style?: string | null
}

export interface TTSSynthesisResult {
  media_id: string
  file_name: string
  duration_ms: number
  size_bytes: number
  voice: string
  model: string
}

export interface AddItemPayload {
  kind?: 'clip' | 'text' | 'overlay'
  asset_id?: string | null
  track_id?: string | null
  timeline_start_ms?: number | null
  source_in_ms?: number | null
  source_out_ms?: number | null
  link_audio?: boolean
  shot_id?: string | null
  beat_id?: string | null
  content?: string | null
  role?: TextRole
  style_id?: string | null
  text_style?: TextVisualStyle | null
  art_text?: EditingArtTextContent | null
  fit?: 'contain' | 'cover' | 'original'
  transform?: ItemTransform | null
  speed_curve?: SpeedCurve | null
  speed?: number | null
  blend_mode?: BlendMode | null
  duration_ms?: number | null
  language?: string | null
  speaker?: string | null
  name?: string | null
  enabled?: boolean
  effects?: EditingEffect[] | null
  fade_in_ms?: number
  fade_out_ms?: number
  audio_envelope?: AudioEnvelopePoint[] | null
  expected_revision: number
  idempotency_key?: string | null
}

export type AddClipPayload = AddItemPayload

export interface TransactionOperation {
  op: 'add_item' | 'update_item' | 'delete_item'
  item_id?: string | null
  payload?: Record<string, unknown>
}

export interface TransactionPayload {
  operations: TransactionOperation[]
  dry_run?: boolean
  sequence_id?: string | null
  expected_revision: number
  idempotency_key?: string | null
}

export interface AssetReplaceResponse {
  asset: EditingAsset
  affected_item_ids: string[]
  warnings: string[]
  clamped: boolean
}

export interface EditingTransactionResponse {
  revision: number
  sequence: EditingSequence | null
  created_items: EditingItem[]
  updated_items: EditingItem[]
  deleted_item_ids: string[]
  warnings: string[]
  dry_run: boolean
  valid: boolean
  issues: string[]
  idempotent_replay: boolean
}

export interface BatchMoveItemPayload {
  item_id: string
  timeline_start_ms: number
}

export interface BatchMovePayload {
  moves: BatchMoveItemPayload[]
  expected_revision: number
  idempotency_key?: string | null
}

export interface BatchDeletePayload {
  item_ids: string[]
  mode: RippleMode
  ripple_scope: RippleScope
  expected_revision: number
  idempotency_key?: string | null
}

export interface UpdateItemPayload {
  timeline_start_ms?: number | null
  source_in_ms?: number | null
  source_out_ms?: number | null
  speed?: number | null
  speed_curve?: SpeedCurve | null
  blend_mode?: BlendMode | null
  enabled?: boolean | null
  content?: string | null
  role?: TextRole | null
  style_id?: string | null
  text_style?: TextVisualStyle | null
  art_text?: EditingArtTextContent | null
  fit?: 'contain' | 'cover' | 'original'
  transform?: ItemTransform | null
  duration_ms?: number | null
  speaker?: string | null
  shot_id?: string | null
  beat_id?: string | null
  rationale?: string | null
  deviation_reason?: string | null
  fade_in_ms?: number | null
  fade_out_ms?: number | null
  audio_envelope?: AudioEnvelopePoint[] | null
  linked?: boolean
  expected_revision: number
  idempotency_key?: string | null
}

export type UpdateClipPayload = UpdateItemPayload

export interface SplitItemPayload {
  at_ms: number
  linked?: boolean
  expected_revision: number
  idempotency_key?: string | null
}

export type SplitClipPayload = SplitItemPayload

export interface UpdateTrackPayload {
  state: EditingTrackState
  expected_revision: number
  idempotency_key?: string | null
}

export interface AddTrackPayload {
  type: TrackType
  name?: string | null
  index?: number | null
  expected_revision: number
  idempotency_key?: string | null
}

export interface MoveToTrackPayload {
  track_id: string
  timeline_start_ms?: number | null
  expected_revision: number
  idempotency_key?: string | null
}

export interface LinkGroupPayload {
  item_ids: [string, string]
  expected_revision: number
  idempotency_key?: string | null
}

export interface AddEffectPayload {
  type: string
  params?: Record<string, EditingEffectParam>
  expected_revision: number
  idempotency_key?: string | null
}

export interface UpdateEffectPayload {
  enabled?: boolean | null
  params?: Record<string, EditingEffectParam> | null
  expected_revision: number
  idempotency_key?: string | null
}

export interface AddTransitionPayload {
  track_id: string
  from_item_id: string
  to_item_id: string
  type?: string | null
  duration_ms?: number | null
  alignment?: 'center' | 'start' | 'end' | null
  params?: Record<string, unknown>
  expected_revision: number
  idempotency_key?: string | null
}

export interface UpdateTransitionPayload {
  type?: string | null
  duration_ms?: number | null
  alignment?: 'center' | 'start' | 'end' | null
  params?: Record<string, unknown> | null
  expected_revision: number
  idempotency_key?: string | null
}

export interface AddMarkerPayload {
  time_ms: number
  name: string
  color: 'yellow' | 'green' | 'blue' | 'red' | 'purple'
  note?: string | null
  item_id?: string | null
  expected_revision: number
  idempotency_key?: string | null
}

export interface UpdateMarkerPayload {
  time_ms?: number | null
  name?: string | null
  color?: 'yellow' | 'green' | 'blue' | 'red' | 'purple' | null
  note?: string | null
  item_id?: string | null
  expected_revision: number
  idempotency_key?: string | null
}

export interface BeatInputPayload {
  id?: string | null
  order: number
  purpose: string
  narrative_role?: NarrativeRole | null
  duration_target_ms?: number
  duration_range_ms: [number, number]
  preferred_asset_ids?: string[]
  locked_asset_ids?: string[]
  must_include?: string[]
  must_avoid?: string[]
  notes?: string | null
}

export interface CreateStoryboardPayload {
  name: string
  brief?: string
  platform?: string
  mode?: StoryboardMode
  target_duration_ms?: number
  duration_range_ms?: [number, number]
  constraints?: Record<string, unknown>
  beats?: BeatInputPayload[]
  expected_revision: number
  idempotency_key?: string | null
}

export interface UpdateStoryboardPayload {
  name?: string
  brief?: string
  platform?: string
  mode?: StoryboardMode
  target_duration_ms?: number
  duration_range_ms?: [number, number]
  constraints?: Record<string, unknown>
  beats?: BeatInputPayload[]
  expected_revision: number
  idempotency_key?: string | null
}

export interface AddShotPayload {
  intent?: string
  duration_target_ms: number
  duration_range_ms?: [number, number]
  must_include?: string[]
  must_avoid?: string[]
  candidate_refs?: EditingCandidateRef[]
  status?: ShotStatus
  notes?: string | null
  expected_revision: number
  idempotency_key?: string | null
}

export interface UpdateShotPayload {
  intent?: string
  duration_target_ms?: number
  duration_range_ms?: [number, number]
  must_include?: string[]
  must_avoid?: string[]
  candidate_refs?: EditingCandidateRef[]
  status?: ShotStatus
  notes?: string | null
  expected_revision: number
  idempotency_key?: string | null
}

export interface BindStoryboardPayload {
  storyboard_id: string
  storyboard_revision?: number
  expected_revision: number
  idempotency_key?: string | null
}

export interface ImportTranscriptPayload {
  force?: boolean
  expected_revision?: number | null
  idempotency_key?: string | null
}

export interface UpdateSegmentPayload {
  text?: string
  start_ms?: number
  end_ms?: number
  speaker?: string
  expected_revision: number
  idempotency_key?: string | null
}

export interface GenerateSubtitlesPayload {
  transcript_id: string
  track_id?: string | null
  max_chars?: number
  max_cps?: number
  min_duration_ms?: number
  max_duration_ms?: number
  gap_ms?: number
  replace?: boolean
  expected_revision: number
  idempotency_key?: string | null
}

export interface UpdateTextStylePayload {
  name?: string
  font?: EditingTextStyle['font']
  fill?: EditingTextStyle['fill']
  stroke?: EditingTextStyle['stroke']
  shadow?: EditingTextStyle['shadow']
  background?: EditingTextStyle['background']
  position?: EditingTextStyle['position']
  alignment?: string
  line_height?: number
  max_chars_per_line?: number
  safe_area?: EditingTextStyle['safe_area']
  animation?: TextAnimation | null
  expected_revision?: number | null
  idempotency_key?: string | null
}

export interface CreateVersionPayload {
  name: string
  description?: string | null
  expected_index_revision?: number | null
}

export interface CreateCheckpointPayload {
  name?: string | null
  session_id?: string | null
  expected_index_revision?: number | null
}