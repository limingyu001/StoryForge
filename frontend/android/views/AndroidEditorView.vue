<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { apiClient, extractErrorMessage } from '@/api/client'
import { useProjectStore } from '@/stores/projects'

import { getMobileSettings, type MobileModelSettings } from '../api'
import {
  getAssetLibraryIndex,
  importLibraryAssetFromIndex,
  isLibraryAssetImported,
  libraryAssetSubtitle,
  libraryContentUrl,
  searchLibraryLocally,
  uploadProjectFont as uploadProjectFontApi,
  type LibraryAsset,
  type LibraryIndexResponse,
} from '../library'
import { libraryFontCss, projectFontCss } from '../fonts'
import {
  recordingPreviewUrl,
  saveRecording,
  synthesizeTts,
  type NativeRecordingState,
  type SavedRecordingResult,
  type TtsPayload,
} from '../audioStudio'
import WaveformCanvas from '../components/WaveformCanvas.vue'
import {
  AUDIO_BITRATE_KBPS,
  EXPORT_BITRATE_PRESETS,
  EXPORT_QUALITY_OPTIONS,
  clampExportRange,
  estimateExportBytes,
  formatMbps,
  resolveVideoBitrateKbps,
  type ExportQuality,
} from '../exportOptions'
import {
  BASE_SPEED_MAX,
  BASE_SPEED_MIN,
  SPEED_EASING_LABELS,
  SPEED_MAX_POINTS_UI,
  SPEED_MIN,
  SPEED_MAX_UI,
  SPEED_PRESETS,
  addCurvePoint,
  clampBaseSpeed,
  clampPointSpeed,
  cloneCurve,
  curveArea,
  curveDurationMs,
  defaultSpeedCurve,
  realtimeSpeedHint,
  removeCurvePoint,
  speedAt,
  type SpeedCurve,
  type SpeedEasing,
  type SpeedPoint,
  type SpeedPreset,
} from '../speedCurve'
import {
  ENVELOPE_EASING_OPTIONS,
  buildDuckingEnvelope,
  isConstantEnvelope,
  validateEnvelopePoints,
  type AudioEnvelopePoint,
} from '../audioEnvelope'
import {
  TRANSFORM_LABELS,
  TRANSFORM_LIMITS,
  TRANSFORM_PROPERTIES,
  evaluateTransform,
  identityTransform,
  keyframeAt,
  removeKeyframe,
  upsertKeyframe,
  type AnchorPoint,
  type ItemTransform,
  type KeyframeEasing,
  type TransformKeyframe,
  type TransformProperty,
} from '../transformKeyframes'
import {
  createCheckpoint,
  createVersion,
  deleteCheckpoint,
  deleteVersion,
  getChanges,
  listCheckpoints,
  listVersions,
  restoreCheckpoint,
  restoreVersion,
  type ChangeRecord,
  type SnapshotSource,
  type VersionEntry,
} from '../versions'

interface SpeechIntervalsResponse {
  sequence_id?: string
  intervals: { start_ms: number; end_ms: number }[]
  warnings?: string[]
}

interface FilterParamSpec {
  name: string
  label: string
  min: number
  max: number
  default: number
}

interface FilterCatalogEntry {
  type: string
  label: string
  description?: string
  params: FilterParamSpec[]
}

interface TextStylePreset {
  id: string
  name: string
  description?: string
  style?: Record<string, any>
}

interface TextStyleDraft {
  font_family: string
  font_asset_id: string | null
  font_size: number
  font_weight: number
  font_italic: boolean
  fill_color: string
  fill_opacity_pct: number
  stroke_color: string
  stroke_width: number
  stroke_opacity_pct: number
  shadow_color: string
  shadow_opacity_pct: number
  shadow_blur: number
  shadow_offset_x: number
  shadow_offset_y: number
  bg_color: string
  bg_opacity_pct: number
  bg_padding: number
  alignment: 'left' | 'center' | 'right'
  anchor: 'left' | 'center' | 'right'
  line_height: number
  max_chars_per_line: number
  safe_width_pct: number
  safe_height_pct: number
  x_pct: number
  y_pct: number
}

interface WorkbenchEffect {
  id: string
  type: string
  enabled: boolean
  params?: Record<string, number>
}

interface OverlayTransformValue {
  x?: number
  y?: number
  scale?: number
  rotation?: number
  opacity?: number
  anchor?: string
  keyframes?: Partial<Record<TransformProperty, TransformKeyframe[]>>
  [key: string]: any
}

interface WorkbenchItem {
  id: string
  kind: string
  track_id: string
  track_type?: string
  timeline_start_ms: number
  duration_ms: number
  end_ms: number
  enabled: boolean
  beat_id?: string
  name?: string
  provenance?: { created_by?: string; updated_by?: string | null }
  asset_id?: string
  asset_name?: string
  asset_type?: string
  asset_duration_ms?: number | null
  media_id?: string | null
  source_in_ms?: number
  source_out_ms?: number
  speed?: number
  speed_curve?: SpeedCurve | null
  fade_in_ms?: number
  fade_out_ms?: number
  audio_envelope?: AudioEnvelopePoint[] | null
  audio_gain_db?: number | null
  volume?: number
  muted?: boolean
  content?: string
  role?: string
  style?: Record<string, any>
  fit?: string
  blend_mode?: string
  transform?: OverlayTransformValue
  effects?: WorkbenchEffect[]
  art_text?: { template_asset_id: string; slots?: Record<string, string> } | null
  linked_group_id?: string | null
  shot_id?: string
}

interface WorkbenchTrack {
  id: string
  type: string
  name: string
  index: number
  state?: { muted?: boolean; locked?: boolean; hidden?: boolean; solo?: boolean }
  item_count: number
  items: WorkbenchItem[]
}

interface StoryboardBeat {
  id?: string
  order?: number
  purpose?: string
  narrative_role?: string | null
  duration_target_ms?: number
  duration_range_ms?: number[]
  preferred_asset_ids?: string[]
  locked_asset_ids?: string[]
  must_include?: string[]
  must_avoid?: string[]
  notes?: string | null
  [key: string]: any
}

interface StoryboardCandidateRef {
  asset_id: string
  in_ms: number
  out_ms: number
  score?: number | null
  reason?: string | null
}

interface StoryboardShot {
  id?: string
  order?: number
  intent?: string
  duration_target_ms?: number
  duration_range_ms?: number[]
  must_include?: string[]
  must_avoid?: string[]
  candidate_refs?: StoryboardCandidateRef[]
  status?: string
  notes?: string | null
  created_at?: string
  updated_at?: string
  [key: string]: any
}

interface StoryboardLandingBeat {
  beat_id?: string
  order?: number
  status?: string
  actual_duration_ms?: number
  target_duration_ms?: number
  range_ms?: number[]
  [key: string]: any
}

interface StoryboardLandingShot {
  shot_id?: string
  order?: number
  status?: string
  actual_duration_ms?: number
  target_duration_ms?: number
  [key: string]: any
}

interface StoryboardLanding {
  storyboard_id?: string
  storyboard_revision?: number
  mode?: string
  beats?: StoryboardLandingBeat[]
  shots?: StoryboardLandingShot[]
  orphan_item_ids?: string[]
}

interface StoryboardView {
  id: string
  name?: string
  revision?: number
  status?: string
  mode?: string
  brief?: string
  platform?: string
  target_duration_ms?: number
  duration_range_ms?: number[]
  constraints?: Record<string, any>
  beats?: StoryboardBeat[]
  shots?: StoryboardShot[]
  approved_by?: string | null
  approved_at?: string | null
  issues?: string[]
  warnings?: string[]
  landing?: StoryboardLanding
  [key: string]: any
}

interface StoryboardCatalog {
  modes?: { value: string; label: string }[]
  statuses?: string[]
  shot_statuses?: string[]
  narrative_roles?: string[]
}

interface WorkbenchLinkedGroup {
  id: string
  type?: string
  item_ids?: string[]
  created_at?: string
  [key: string]: any
}

interface StoryboardBeatForm {
  id: string
  purpose: string
  narrative_role: string
  targetSec: number | string
  lowSec: number | string
  highSec: number | string
  notes: string
}

interface StoryboardShotForm {
  id: string
  intent: string
  targetSec: number | string
  lowSec: number | string
  highSec: number | string
  status: string
  notes: string
  candidateAssetId: string
  candidateInSec: number | string
  candidateOutSec: number | string
}

interface StoryboardForm {
  id: string
  name: string
  brief: string
  platform: string
  mode: string
  targetSec: number | string
  lowSec: number | string
  highSec: number | string
  beats: StoryboardBeatForm[]
  shots: StoryboardShotForm[]
}

interface WorkbenchMarker {
  id: string
  time_ms: number
  name: string
  color: string
  note?: string | null
  item_id?: string | null
  created_at?: string
}

interface WorkbenchAsset {
  asset_id: string
  media_id?: string | null
  name: string
  type: string
  duration_ms?: number | null
  analysis_status?: string
  library?: Record<string, any> | null
  art_text?: Record<string, any> | null
  tags?: string[]
}

interface ProjectFont {
  id: string
  name: string
  family: string
  relative_path?: string
  format: string
  size_bytes?: number
  sha256?: string
  library?: Record<string, any> | null
  license?: string | null
  attribution?: string | null
}

interface ArtTextTemplateMeta {
  template?: boolean
  canvas?: { width?: number; height?: number }
  slots?: Array<{ id: string; label?: string; original?: string; font_family?: string; font_size?: number }>
  families?: string[]
  fonts?: Array<{ family?: string; missing?: boolean; project_font_family?: string }>
  warnings?: string[]
}

interface WorkbenchTransition {
  id: string
  track_id: string
  from_item_id: string
  to_item_id: string
  type: string
  duration_ms: number
  alignment?: string
  params?: { curve?: string }
  created_at?: string
}

interface TransitionCatalogOption {
  value: string
  label: string
}

interface TransitionCatalogParam {
  name: string
  label?: string
  type: string
  default?: string
  options?: TransitionCatalogOption[]
}

interface TransitionCatalogType {
  type: string
  label: string
  track_types?: string[]
  default_duration_ms: number
  min_duration_ms: number
  max_duration_ms: number
  default_alignment?: string
  alignments?: string[]
  params?: TransitionCatalogParam[]
}

interface TransitionCatalog {
  types?: TransitionCatalogType[]
}

interface TransitionCut {
  key: string
  role: 'in' | 'out'
  from: WorkbenchItem
  to: WorkbenchItem
  existing: WorkbenchTransition | null
  spec: TransitionCatalogType | null
  type: string
}

interface WorkbenchState {
  project_id: string
  name: string
  revision: number
  updated_at: string
  is_draft: boolean
  draft_id: string | null
  duration_ms: number
  orientation: string
  agent_busy: boolean
  locked: boolean
  lock_reason?: string | null
  can_undo: boolean
  can_redo: boolean
  undo_count: number
  redo_count: number
  active_draft_id?: string | null
  builtin_bgm_asset_id: string
  filter_catalog?: FilterCatalogEntry[]
  text_style_presets?: TextStylePreset[]
  speed_curve_presets?: SpeedPreset[]
  overlay_catalog?: OverlayCatalog
  transform_catalog?: TransformCatalog
  transition_catalog?: TransitionCatalog
  storyboard_catalog?: StoryboardCatalog
  storyboards?: StoryboardView[]
  sequence: {
    id: string
    name: string
    revision: number
    duration_ms: number
    locked: boolean
    tracks: WorkbenchTrack[]
    markers?: WorkbenchMarker[]
    storyboard_ref?: { id: string; revision: number } | null
    storyboard?: StoryboardView | null
    linked_groups?: WorkbenchLinkedGroup[]
    format?: any
    transitions?: WorkbenchTransition[]
  } | null
  assets: WorkbenchAsset[]
  fonts?: ProjectFont[]
  counts: { video_clips: number; audio_clips: number; text_items: number; overlay_items?: number; items: number }
}

interface OverlayOption {
  value: string
  label: string
}

interface OverlayCatalog {
  fit_modes?: OverlayOption[]
  blend_modes?: OverlayOption[]
  default_duration_ms?: number
}

interface TransformCatalogProperty {
  value: string
  label: string
  min: number
  max: number
  step: number
}

interface TransformCatalogEasing {
  value: string
  label: string
}

interface TransformCatalog {
  properties?: TransformCatalogProperty[]
  easings?: TransformCatalogEasing[]
  max_keyframes?: number
}

type TransformDraft = ItemTransform

interface OverlayDraft {
  itemId: string
  fit: string
  blend_mode: string
  start_ms: number
  duration_ms: number
  transform: {
    x: number
    y: number
    scale: number
    rotation: number
    opacity: number
    anchor: string
  }
}

interface AgentMessage {
  id: string
  role: string
  text: string
  structured?: Record<string, any>
  created_at: string
}

interface AgentTurn {
  turn_id: string
  status: string
  stage: string | null
  draft_id: string | null
  result?: Record<string, any>
  error_code?: string | null
  error_message?: string | null
}

interface AgentEvent {
  seq: number
  event: string
  from_state?: string
  to_state?: string
  payload?: Record<string, any>
}

interface RenderJob {
  render_id: string
  project_id: string
  status: string
  progress: number
  message: string
  draft_id?: string | null
  file_url?: string | null
  file_size_bytes?: number | null
  duration_ms?: number | null
  width?: number | null
  height?: number | null
  video_encoder?: string | null
  audio_encoder?: string | null
  error?: string | null
  error_code?: string | null
  warnings?: string[]
  created_at: string
  finished_at?: string | null
  quality?: string
  video_bitrate_kbps?: number | null
  fps?: number | null
  start_ms?: number
  end_ms?: number | null
  timeline_duration_ms?: number | null
  cover_mode?: string | null
  cover_url?: string | null
  cover_path?: string | null
  estimated_size_bytes?: number | null
}

interface TrimState {
  itemId: string
  edge: 'left' | 'right'
  kind: 'clip' | 'text' | 'overlay'
  trackType: string
  startX: number
  origIn: number
  origOut: number
  origStart: number
  origDuration: number
  origEnd: number
  speed: number
  assetDuration: number
  mainVideo: boolean
  isImage: boolean
  prevLimitMs: number
  nextLimitMs: number | null
  previewStartMs: number
  previewDurationMs: number
  newValue: number
}

interface ReorderState {
  itemId: string
  pointerId: number
  startX: number
  startY: number
  active: boolean
  beforeOrder: string[]
  targetIndex: number
}

interface PinchState {
  dist: number
  pxPerSec: number
  focalTimeMs: number
  focalX: number
}

interface KeyframeDragState {
  pointerId: number
  prop: TransformProperty
  index: number
  rectLeft: number
  rectWidth: number
  duration: number
  minAt: number
  maxAt: number
  startAt: number
  currentAt: number
  moved: boolean
}

type SheetName = 'ai' | 'export' | 'media' | 'music' | 'recording' | 'tts' | 'text' | 'text-style' | 'speed' | 'volume' | 'filter' | 'sticker' | 'overlay' | 'transform' | 'transition' | 'track' | 'markers' | 'versions' | 'library' | 'storyboard' | 'item' | null
type RippleScope = 'track' | 'all' | 'linked'

type MarkerColor = 'yellow' | 'green' | 'blue' | 'red' | 'purple'
type TrackStateKey = 'muted' | 'solo' | 'hidden' | 'locked'

interface MarkerDraftForm {
  name: string
  color: MarkerColor
  note: string
  timeSec: number | string
}

interface VersionConfirmState {
  kind: 'version' | 'checkpoint'
  id: string
  name: string
  mode: 'restore' | 'delete'
  source?: string
  createdAt?: string
  revision?: number
}

interface ItemEditDraft {
  startSec: number | string
  inSec: number | string
  outSec: number | string
  durationSec: number | string
}

const route = useRoute()
const router = useRouter()
const store = useProjectStore()
const projectId = computed(() => String(route.params.projectId || ''))
const project = computed(() =>
  store.currentProject && store.currentProject.id === projectId.value ? store.currentProject : null,
)
const nativeBridge = () => (window as any).SFNative

const wb = ref<WorkbenchState | null>(null)
const loading = ref(true)
const loadError = ref('')
const actionError = ref('')
const notice = ref('')
const settings = ref<MobileModelSettings | null>(null)
const selectedId = ref<string | null>(null)
const opBusy = ref(false)
const draftBusy = ref(false)
const activeSheet = ref<SheetName>(null)
const sheetRef = ref<HTMLElement | null>(null)
const sheetBodyRef = ref<HTMLElement | null>(null)
const sheetViewportHeight = ref(typeof window !== 'undefined' ? window.innerHeight : 800)
const sheetViewportTop = ref(0)
const sheetDragOffset = ref(0)

const previewHostRef = ref<HTMLDivElement | null>(null)
const viewportRef = ref<HTMLDivElement | null>(null)
const scrollRef = ref<HTMLDivElement | null>(null)
const currentMs = ref(0)
const playing = ref(false)
const previewAttached = ref(false)
const previewError = ref('')
const pxPerSec = ref(52)
const scrollLeft = ref(0)
const viewportWidth = ref(360)
const snapGuideMs = ref<number | null>(null)
const trimState = ref<TrimState | null>(null)
const reorderingId = ref<string | null>(null)
const reorderTargetIndex = ref<number | null>(null)

const textEdit = ref({ itemId: '', content: '', startSec: 0, endSec: 3 })
const speedDraft = ref(1)
const speedMode = ref<'uniform' | 'curve'>('uniform')
const speedCurveDraft = ref<SpeedCurve | null>(null)
const speedPointIndex = ref(0)
let speedDragIndex: number | null = null
const volumeDraft = ref(100)
const mutedDraft = ref(false)
const fadeInDraft = ref(0)
const fadeOutDraft = ref(0)
const audioGainDraft = ref(0)
const envelopeEnabledDraft = ref(false)
const envelopeDraft = ref<AudioEnvelopePoint[]>([])
const envelopeError = ref('')
const duckDbDraft = ref(-12)
const duckAttackDraft = ref(200)
const duckReleaseDraft = ref(400)
const duckingBusy = ref(false)
const duckWarning = ref('')
const editingItemId = ref('')
const trackSheetId = ref<string | null>(null)
const markerDraft = ref<MarkerDraftForm>({ name: '', color: 'yellow', note: '', timeSec: 0 })
const markerEditId = ref<string | null>(null)
const markerEditDraft = ref<MarkerDraftForm>({ name: '', color: 'yellow', note: '', timeSec: 0 })
const versions = ref<VersionEntry[]>([])
const checkpoints = ref<VersionEntry[]>([])
const changes = ref<ChangeRecord[]>([])
const versionsBusy = ref(false)
const versionsLoading = ref(false)
const versionsError = ref('')
const versionName = ref('')
const versionDescription = ref('')
const versionSource = ref<SnapshotSource>('formal')
const checkpointName = ref('')
const versionConfirm = ref<VersionConfirmState | null>(null)
const copiedItemId = ref<string | null>(null)
const copiedItemLabel = ref('')
const deleteMode = ref<'ripple' | 'lift'>('ripple')
const rippleScope = ref<RippleScope>('track')
const storyboardSelectedId = ref<string | null>(null)
const storyboardForm = ref<StoryboardForm | null>(null)
const storyboardNew = ref<{ name: string; mode: string; brief: string }>({ name: '手动故事板', mode: 'beats', brief: '' })
const storyboardBusy = ref(false)
const itemDraft = ref<ItemEditDraft>({ startSec: 0, inSec: 0, outSec: 0, durationSec: 0 })
const moveTargetTrackId = ref('')
const filterDraft = ref<Record<string, Record<string, number>>>({})
const textStyleEdit = ref<{ itemId: string; presetId: string | null; draft: TextStyleDraft }>({
  itemId: '',
  presetId: null,
  draft: defaultTextStyleDraft(),
})
const overlayDraft = ref<OverlayDraft>({
  itemId: '',
  fit: 'contain',
  blend_mode: 'normal',
  start_ms: 0,
  duration_ms: 3000,
  transform: { x: 0, y: 0, scale: 1, rotation: 0, opacity: 1, anchor: 'center' },
})
const overlayArtTextDraft = ref<Record<string, string>>({})
const libraryIndex = ref<LibraryIndexResponse | null>(null)
const libraryLoading = ref(false)
const libraryError = ref('')
const libraryType = ref('')
const libraryQuery = ref('')
const libraryPage = ref(1)
const libraryImportingId = ref('')
const libraryAddingId = ref('')
const libraryFontInput = ref<HTMLInputElement | null>(null)
const libraryFontUploading = ref(false)
const transformDraft = ref<TransformDraft>(identityTransform())
const transformActiveProp = ref<TransformProperty>('x')
const selectedKeyframeAt = ref<number | null>(null)
const transformEasing = ref<KeyframeEasing>('linear')
const transitionDrafts = ref<Record<string, { duration_ms: number; curve: string }>>({})
const kfTrackRef = ref<HTMLElement | null>(null)
const kfDragMs = ref<number | null>(null)
const kfDragIndex = ref<number | null>(null)

const TTS_TEXT_MAX = 2000
const TTS_STYLE_MAX = 500
const TTS_VOICES = [
  { value: 'mimo_default', label: '默认音色（中/英）' },
  { value: '冰糖', label: '冰糖 中文女声' },
  { value: '茉莉', label: '茉莉 中文女声' },
  { value: '苏打', label: '苏打 中文男声' },
  { value: '白桦', label: '白桦 中文男声' },
  { value: 'Mia', label: 'Mia 英文女声' },
  { value: 'Chloe', label: 'Chloe 英文女声' },
  { value: 'Milo', label: 'Milo 英文男声' },
  { value: 'Dean', label: 'Dean 英文男声' },
] as const
const RECORDING_WAVE_BARS = 48
const recordingState = ref<NativeRecordingState | null>(null)
const recordingBridgeMissing = ref(false)
const recordingError = ref('')
const recordingName = ref('')
const recordingStartMs = ref(0)
const recordingSaving = ref(false)
const recordingActionBusy = ref(false)
const recordingStopping = ref(false)
const recordingSavedResult = ref<SavedRecordingResult | null>(null)
const ttsText = ref('')
const ttsVoice = ref('mimo_default')
const ttsStyle = ref('')
const ttsBusy = ref(false)
const ttsError = ref('')
const ttsNeedsSettings = ref(false)
const ttsStartMs = ref(0)
const ttsFromTextItemId = ref<string | null>(null)
let ttsRequestSeq = 0

const sessionId = ref('')
const messages = ref<AgentMessage[]>([])
const inputText = ref('')
const sending = ref(false)
const turn = ref<AgentTurn | null>(null)
const steps = ref<AgentEvent[]>([])
const lastSeq = ref(0)

const renderJob = ref<RenderJob | null>(null)
const renderJobs = ref<RenderJob[]>([])
const renderHistorySelected = ref<RenderJob | null>(null)
const deleteRenderBusyId = ref('')
const renderError = ref('')
const renderBusy = ref(false)
const exportQuality = ref<ExportQuality>('standard')
const exportBitrateMode = ref<'auto' | number>('auto')
const exportRangeEnabled = ref(false)
const exportRangeStartSec = ref(0)
const exportRangeEndSec = ref(0)
const exportCoverMode = ref<'none' | 'frame' | 'image'>('none')
const exportCoverFrameMode = ref<'first' | 'playhead'>('first')
const exportCoverAssetId = ref('')
const exportCoverId = ref('')
const exportCoverPreviewUrl = ref('')
const exportCoverError = ref('')
const coverUploadBusy = ref(false)
const coverFileInputRef = ref<HTMLInputElement | null>(null)

let pollTimer: ReturnType<typeof setInterval> | null = null
let polling = false
let renderPollTimer: ReturnType<typeof setInterval> | null = null
let renderPolling = false
let previewPlayTimer: ReturnType<typeof setInterval> | null = null
let previewWatchTimer: ReturnType<typeof setInterval> | null = null
let recordingPollTimer: ReturnType<typeof setInterval> | null = null
let playbackRaf: number | null = null
let playAnchorPosMs = 0
let playAnchorPerfMs = 0
let lastPlaybackUiSyncMs = 0
const PLAYBACK_SYNC_MS = 100
const PLAYBACK_UI_SYNC_MS = 100
let rebuildTimer: ReturnType<typeof setTimeout> | null = null
let scrubTimer: ReturnType<typeof setTimeout> | null = null
let endScrubTimer: ReturnType<typeof setTimeout> | null = null
let scrollRaf: number | null = null
let scrollRafValue = 0
let programmaticScroll = false
let programmaticTimer: ReturnType<typeof setTimeout> | null = null
let pendingSeekMs: number | null = null
let seekRaf: number | null = null
let longPressTimer: ReturnType<typeof setTimeout> | null = null
let resizeTimer: ReturnType<typeof setTimeout> | null = null
let noticeTimer: ReturnType<typeof setTimeout> | null = null
let suppressClickUntil = 0
let reorderState: ReorderState | null = null
let pinchState: PinchState | null = null
let keyframeDrag: KeyframeDragState | null = null
let keyframeSuppressClickUntil = 0
let transformGestureBusy = false
let lastPreviewGestureEnabled: boolean | null = null
let resizeObserver: ResizeObserver | null = null
let sheetDragStartY = 0
let sheetDragPointerId: number | null = null

const suggestions = [
  '按分析结果剪一个 15 秒左右的成片，并加上字幕',
  '按精确镜头表剪：只用分析好的视频，从头开始剪 10 秒',
  '删掉第一个片段',
]

const tracks = computed<WorkbenchTrack[]>(() => wb.value?.sequence?.tracks ?? [])
const trackRank = (type: string) => (type === 'video' ? 0 : type === 'audio' ? 2 : 1)
const orderedTracks = computed(() =>
  [...tracks.value].sort((a, b) => trackRank(a.type) - trackRank(b.type) || a.index - b.index),
)
const videoTrack = computed(() => tracks.value.find((t) => t.type === 'video') ?? null)
const textTracks = computed(() => tracks.value.filter((t) => t.type === 'subtitle' || t.type === 'overlay'))
const videoItems = computed(() => videoTrack.value?.items ?? [])
const textItems = computed(() => textTracks.value.flatMap((t) => t.items))
const allItems = computed(() => tracks.value.flatMap((t) => t.items))
const selectedItem = computed(() => allItems.value.find((i) => i.id === selectedId.value) ?? null)
const mediaAssets = computed(() => (wb.value?.assets ?? []).filter((a) => a.type === 'video' || a.type === 'image'))
const audioAssets = computed(() => (wb.value?.assets ?? []).filter((a) => a.type === 'audio'))
const imageAssets = computed(() =>
  (wb.value?.assets ?? []).filter(
    (a) => a.type === 'image' && !/\.gif(\?|$)/i.test((a.name || '').trim()),
  ),
)
const projectFonts = computed<ProjectFont[]>(() => wb.value?.fonts ?? [])
const artTextTemplates = computed(() =>
  (wb.value?.assets ?? []).filter((a) => a.type === 'art_text'),
)
const librarySource = computed<'online' | 'offline'>(() =>
  libraryIndex.value?.source === 'online' ? 'online' : 'offline',
)
const libraryTypes = computed(() =>
  (libraryIndex.value?.types ?? []).filter(
    (t) =>
      t.importable !== false &&
      ['bgm', 'sfx', 'fonts', 'art_text', 'overlays'].includes(t.type) &&
      t.asset_count > 0,
  ),
)
const libraryResult = computed(() =>
  searchLibraryLocally(libraryIndex.value?.assets ?? [], {
    type: libraryType.value,
    query: libraryQuery.value,
    page: libraryPage.value,
    pageSize: 6,
  }),
)
const textStyleFontPreview = computed(() => {
  const draft = textStyleEdit.value.draft
  const font = draft.font_asset_id
    ? projectFonts.value.find((entry) => entry.id === draft.font_asset_id)
    : null
  return font
    ? projectFontCss(font, projectId.value, draft.font_family || 'Noto Sans SC')
    : `"${draft.font_family || 'Noto Sans SC'}", sans-serif`
})
const overlayArtTextTemplate = computed<WorkbenchAsset | null>(() => {
  const templateId = overlayEditingItem.value?.art_text?.template_asset_id
  if (!templateId) return null
  return (wb.value?.assets ?? []).find((entry) => entry.asset_id === templateId) ?? null
})
const overlayArtTextMeta = computed<ArtTextTemplateMeta>(() =>
  (overlayArtTextTemplate.value?.art_text || {}) as ArtTextTemplateMeta,
)
const overlayFitOptions = computed<OverlayOption[]>(() =>
  wb.value?.overlay_catalog?.fit_modes?.length
    ? wb.value.overlay_catalog.fit_modes
    : [
        { value: 'contain', label: '完整放入' },
        { value: 'cover', label: '填满裁切' },
        { value: 'original', label: '原始大小' },
      ],
)
const overlayBlendOptions = computed<OverlayOption[]>(() =>
  wb.value?.overlay_catalog?.blend_modes?.length
    ? wb.value.overlay_catalog.blend_modes
    : [
        { value: 'normal', label: '正常' },
        { value: 'multiply', label: '正片叠底' },
        { value: 'screen', label: '滤色' },
        { value: 'overlay', label: '叠加' },
      ],
)
const overlayDefaultDurationMs = computed(() => Number(wb.value?.overlay_catalog?.default_duration_ms) || 3000)
const hasVideoClips = computed(() => videoItems.value.some((i) => i.kind === 'clip' && i.enabled))
const durationMs = computed(() => Math.max(0, wb.value?.duration_ms ?? 0))
const timelineMs = computed(() => Math.max(1000, durationMs.value))
const pxPerMs = computed(() => pxPerSec.value / 1000)
const sidePad = computed(() => viewportWidth.value / 2)
const contentWidthPx = computed(() => {
  const markerMaxMs = (wb.value?.sequence?.markers ?? []).reduce(
    (max, marker) => Math.max(max, Number(marker?.time_ms) || 0),
    0,
  )
  return viewportWidth.value + Math.max(timelineMs.value, markerMaxMs) * pxPerMs.value
})
const visibleStartMs = computed(() => Math.max(0, (scrollLeft.value - sidePad.value) / pxPerMs.value))
const visibleEndMs = computed(() => Math.min(timelineMs.value, (scrollLeft.value + viewportWidth.value - sidePad.value) / pxPerMs.value))
const TICK_STEPS = [100, 200, 500, 1000, 2000, 5000, 10000, 15000, 30000, 60000, 120000, 300000, 600000]
const tickStepMs = computed(() => TICK_STEPS.find((s) => s * pxPerMs.value >= 58) ?? 600000)
const ticks = computed(() => {
  const step = tickStepMs.value
  const result: { ms: number; left: number; label: string }[] = []
  const start = Math.max(0, Math.floor(visibleStartMs.value / step) * step)
  const end = Math.min(timelineMs.value, visibleEndMs.value)
  for (let t = start; t <= end + step && result.length < 90; t += step) {
    if (t > timelineMs.value + step) break
    result.push({ ms: t, left: sidePad.value + t * pxPerMs.value, label: rulerLabel(t, step) })
  }
  return result
})
const snapGuideLeftPx = computed<number | null>(() => {
  if (snapGuideMs.value === null) return null
  const x = sidePad.value + snapGuideMs.value * pxPerMs.value - scrollLeft.value
  return x >= 0 && x <= viewportWidth.value ? x : null
})

const turnActive = computed(() => !!turn.value && ['queued', 'running'].includes(turn.value.status))
const renderActive = computed(() => !!renderJob.value && ['queued', 'running'].includes(renderJob.value.status))
const editLocked = computed(() => !!(wb.value?.locked || wb.value?.agent_busy || turnActive.value || renderActive.value))
const canEditNow = computed(() => !editLocked.value && !opBusy.value && !!wb.value)
const lockMessage = computed(() => {
  if (wb.value?.locked || wb.value?.agent_busy) return wb.value?.lock_reason || 'AI 导演/剪辑正在执行，手动编辑已锁定'
  if (turnActive.value) return 'AI 导演/剪辑正在执行，手动编辑已锁定'
  if (renderActive.value) return '正在导出，编辑已暂时锁定'
  return ''
})
const canSplitSelected = computed(() => {
  const item = selectedItem.value
  if (!item || item.kind !== 'clip') return false
  const t = Math.round(currentMs.value)
  return t > item.timeline_start_ms + 25 && t < item.timeline_start_ms + item.duration_ms - 25
})
const renderFileUrl = computed(() => {
  const job = renderJob.value
  if (!job || job.status !== 'succeeded' || !job.file_url) return ''
  return `${job.file_url}?v=${encodeURIComponent(job.finished_at || job.render_id)}`
})
function statusLabelOf(status: string): string {
  if (status === 'queued') return '排队中'
  if (status === 'running') return '导出中'
  if (status === 'succeeded') return '导出完成'
  if (status === 'failed') return '导出失败'
  if (status === 'cancelled') return '已取消'
  return status || '未知'
}
const renderStatusLabel = computed(() => statusLabelOf(renderJob.value?.status || ''))
const exportWidth = computed(() =>
  wb.value?.orientation === 'portrait' || wb.value?.orientation === 'square' ? 720 : 1280,
)
const exportHeight = computed(() => (wb.value?.orientation === 'portrait' ? 1280 : 720))
const exportFps = computed(() => {
  const fps = Number(wb.value?.sequence?.format?.fps)
  return Number.isFinite(fps) && fps >= 1 && fps <= 120 ? Math.round(fps) : 30
})
const exportBitrateKbps = computed(() =>
  resolveVideoBitrateKbps(
    exportQuality.value,
    exportWidth.value,
    exportHeight.value,
    exportFps.value,
    exportBitrateMode.value === 'auto' ? null : Number(exportBitrateMode.value),
  ),
)
const exportRangeResolved = computed(() =>
  clampExportRange(
    Math.round(Number(exportRangeStartSec.value || 0) * 1000),
    Math.round(Number(exportRangeEndSec.value || 0) * 1000),
    durationMs.value,
  ),
)
const exportEffectiveStartMs = computed(() =>
  exportRangeEnabled.value ? exportRangeResolved.value.startMs : 0,
)
const exportEffectiveEndMs = computed(() =>
  exportRangeEnabled.value ? exportRangeResolved.value.endMs : durationMs.value,
)
const exportEffectiveDurationMs = computed(() =>
  Math.max(0, exportEffectiveEndMs.value - exportEffectiveStartMs.value),
)
const exportEstimatedBytes = computed(() =>
  estimateExportBytes(exportEffectiveDurationMs.value, exportBitrateKbps.value),
)
const exportRangeValid = computed(
  () => !exportRangeEnabled.value || exportRangeResolved.value.valid,
)
const exportPlayheadMs = computed(() => Math.max(0, Math.round(currentMs.value)))
const exportCoverTimeMs = computed(() =>
  exportCoverFrameMode.value === 'playhead' ? exportPlayheadMs.value : 0,
)
const exportCoverReady = computed(() => exportCoverMode.value !== 'image' || !!exportCoverId.value)
const exportQualityLabel = computed(() => (exportQuality.value === 'high' ? '高质量' : '标准'))
const exportRangeLabel = computed(() => {
  if (!exportRangeEnabled.value) return '整条'
  return `${formatClock(exportEffectiveStartMs.value)}–${formatClock(exportEffectiveEndMs.value)}`
})
const canStartExport = computed(
  () =>
    hasVideoClips.value &&
    !renderBusy.value &&
    !renderActive.value &&
    !editLocked.value &&
    exportRangeValid.value &&
    exportEffectiveDurationMs.value > 0 &&
    exportCoverReady.value,
)
const sheetTitle = computed(() => {
  switch (activeSheet.value) {
    case 'ai':
      return 'AI 导演 / 剪辑'
    case 'export':
      return '导出 720p'
    case 'media':
      return '添加素材到主轨'
    case 'music':
      return '添加音乐 / BGM'
    case 'recording':
      return '录音'
    case 'tts':
      return '配音'
    case 'text':
      return '编辑文字'
    case 'text-style':
      return '文字样式'
    case 'speed':
      return '变速'
    case 'volume':
      return '音频增强'
    case 'filter':
      return '滤镜与调色'
    case 'sticker':
      return '添加贴纸'
    case 'overlay':
      return selectedItem.value?.art_text ? '编辑艺术字' : '编辑贴纸'
    case 'transform':
      return '变换'
    case 'transition':
      return '转场'
    case 'storyboard':
      return '分镜故事板'
    case 'track':
      return '轨道状态'
    case 'markers':
      return '时间线标记'
    case 'versions':
      return '版本与检查点'
    case 'library':
      return '素材库'
    case 'item':
      return '条目操作'
    default:
      return ''
  }
})
const filterCatalog = computed<FilterCatalogEntry[]>(() => wb.value?.filter_catalog ?? [])
const textStylePresets = computed<TextStylePreset[]>(() => wb.value?.text_style_presets ?? [])
function filterSpecOf(type: string): FilterCatalogEntry | null {
  return filterCatalog.value.find((spec) => spec.type === type) ?? null
}
const selectedFilterEffects = computed<WorkbenchEffect[]>(() => {
  const item = selectedItem.value
  if (!item || item.kind !== 'clip' || item.track_type !== 'video') return []
  return Array.isArray(item.effects) ? item.effects : []
})
const addableFilters = computed<FilterCatalogEntry[]>(() => {
  const existing = new Set(selectedFilterEffects.value.map((effect) => effect.type))
  return filterCatalog.value.filter((spec) => !existing.has(spec.type))
})
const sheetMaskStyle = computed(() => ({
  top: Math.max(0, sheetViewportTop.value) + 'px',
  height: Math.max(0, sheetViewportHeight.value) + 'px',
}))
const sheetStyle = computed(() => {
  const vh = Math.max(1, sheetViewportHeight.value)
  const isCompact =
    activeSheet.value === 'filter' ||
    activeSheet.value === 'text-style' ||
    activeSheet.value === 'speed' ||
    activeSheet.value === 'volume' ||
    activeSheet.value === 'sticker' ||
    activeSheet.value === 'overlay' ||
    activeSheet.value === 'transform' ||
    activeSheet.value === 'transition' ||
    activeSheet.value === 'library'
  return {
    // Filter/style/speed sheets stay below the preview host so the live native preview remains visible above them.
    maxHeight: Math.round(isCompact ? Math.min(vh * 0.42, 380) : Math.min(vh * 0.82, 680)) + 'px',
    transform: sheetDragOffset.value > 0 ? 'translateY(' + sheetDragOffset.value + 'px)' : undefined,
  }
})

function formatClock(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000))
  const minutes = Math.floor(total / 60)
  const seconds = total % 60
  return `${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`
}

function rulerLabel(ms: number, step: number): string {
  if (step < 1000) return `${(ms / 1000).toFixed(1)}s`
  return formatClock(ms)
}

function formatBytes(bytes: number): string {
  if (!bytes) return '0 B'
  if (bytes >= 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MB`
  return `${(bytes / 1024).toFixed(0)} KB`
}

function clampTime(ms: number): number {
  return Math.max(0, Math.min(Math.max(0, durationMs.value), ms))
}

function errText(error: unknown): string {
  const anyError = error as any
  const detail = anyError?.response?.data?.detail
  if (detail && typeof detail === 'object' && typeof detail.message === 'string') {
    return detail.code ? `${detail.message}` : detail.message
  }
  if (typeof detail === 'string' && detail.trim()) return detail
  return extractErrorMessage(error)
}

async function apiGet<T>(url: string): Promise<T> {
  const { data } = await apiClient.get<T>(url)
  return data
}

async function apiPost<T>(url: string, body?: unknown): Promise<T> {
  const { data } = await apiClient.post<T>(url, body ?? {})
  return data
}

function showNotice(message: string) {
  notice.value = message
  if (noticeTimer) clearTimeout(noticeTimer)
  noticeTimer = setTimeout(() => {
    notice.value = ''
  }, 2800)
}

// --- workbench state ----------------------------------------------------------------------

function applyWorkbench(next: WorkbenchState) {
  wb.value = next
  if (selectedId.value && !next.sequence?.tracks?.some((t) => t.items.some((i) => i.id === selectedId.value))) {
    selectedId.value = null
  }
  if (activeSheet.value === 'filter') syncFilterDraft()
  if (activeSheet.value === 'transition') syncTransitionDrafts()
  const max = Math.max(0, next.duration_ms)
  if (currentMs.value > max) currentMs.value = max
  void nextTick(() => {
    measureViewport()
    if (!playing.value) alignScrollTo(currentMs.value)
    if (previewAttached.value) previewUpdateRect()
  })
  schedulePreviewRebuild()
}

async function loadWorkbench(): Promise<boolean> {
  if (!projectId.value) return false
  try {
    const state = await apiGet<WorkbenchState>(`/projects/${encodeURIComponent(projectId.value)}/workbench`)
    applyWorkbench(state)
    loadError.value = ''
    return true
  } catch (error) {
    loadError.value = errText(error)
    return false
  }
}

async function applyOp(op: string, extra: Record<string, any> = {}): Promise<boolean> {
  if (!wb.value || opBusy.value) return false
  if (op !== 'undo' && op !== 'redo' && editLocked.value) {
    actionError.value = lockMessage.value || '当前已锁定，无法编辑'
    return false
  }
  if ((op === 'undo' || op === 'redo') && editLocked.value) {
    actionError.value = lockMessage.value || '当前已锁定，无法编辑'
    return false
  }
  opBusy.value = true
  actionError.value = ''
  try {
    pausePlayback()
    const body: Record<string, any> = { op, ...extra }
    if (wb.value.draft_id) body.draft_id = wb.value.draft_id
    const next = await apiPost<WorkbenchState>(`/projects/${encodeURIComponent(projectId.value)}/editing/ops`, body)
    applyWorkbench(next)
    return true
  } catch (error) {
    actionError.value = errText(error)
    void loadWorkbench()
    return false
  } finally {
    opBusy.value = false
  }
}

// --- preview native bridge ---------------------------------------------------------------

function parsePreviewState(): any | null {
  try {
    const raw = nativeBridge()?.previewGetState?.()
    if (!raw) return null
    return JSON.parse(String(raw))
  } catch {
    return null
  }
}

function handlePreviewProblem(message: string) {
  previewError.value = message || '预览失败'
  stopPreviewTimers()
  playing.value = false
  if (previewAttached.value) {
    nativeBridge()?.detachPreview?.()
    previewAttached.value = false
  }
}

function readPreviewState() {
  const st = parsePreviewState()
  if (st && st.error) handlePreviewProblem(String(st.error))
  return st
}

function stopPlaybackRaf() {
  if (playbackRaf !== null) {
    cancelAnimationFrame(playbackRaf)
    playbackRaf = null
  }
}

function playbackLivePosition(now = performance.now()): number {
  if (!playing.value) return currentMs.value
  return clampTime(playAnchorPosMs + Math.max(0, now - playAnchorPerfMs))
}

function syncPlaybackClock(st: any, now: number) {
  if (!st || typeof st.positionMs !== 'number') return
  const rawPos = Number(st.positionMs) || 0
  const age = st.isPlaying ? Math.max(0, Number(st.positionAgeMs) || 0) : 0
  playAnchorPosMs = clampTime(rawPos + age)
  playAnchorPerfMs = now
}

// Drives the centered timeline continuously from the last native clock anchor. The native side
// only publishes its position every ~80ms, so the rAF loop extrapolates between samples and
// re-anchors on every poll; Vue reactive state is refreshed at 10Hz so the 60fps scroll never
// re-renders the whole workbench.
function startPlaybackRaf() {
  if (playbackRaf !== null) return
  const tick = (now: number) => {
    playbackRaf = null
    if (!playing.value) return
    const pos = playbackLivePosition(now)
    const el = scrollRef.value
    if (el) {
      const target = Math.max(0, Math.min(maxScroll(), pos * pxPerMs.value))
      if (Math.abs(el.scrollLeft - target) > 0.01) el.scrollLeft = target
    }
    if (now - lastPlaybackUiSyncMs >= PLAYBACK_UI_SYNC_MS) {
      lastPlaybackUiSyncMs = now
      currentMs.value = pos
      if (el) scrollLeft.value = el.scrollLeft
    }
    playbackRaf = requestAnimationFrame(tick)
  }
  playbackRaf = requestAnimationFrame(tick)
}

function startPreviewPolling() {
  stopPreviewTimers()
  const now = performance.now()
  syncPlaybackClock(readPreviewState(), now)
  lastPlaybackUiSyncMs = now
  startPlaybackRaf()
  previewPlayTimer = setInterval(() => {
    if (!playing.value) return
    const sampleNow = performance.now()
    const st = readPreviewState()
    if (!st) return
    if (st.stateName === 'ENDED' || (st.durationMs > 0 && st.positionMs >= st.durationMs - 40 && !st.isPlaying)) {
      playing.value = false
      stopPreviewTimers()
      const endPos = Number(st.durationMs) > 0 ? Number(st.durationMs) : currentMs.value
      setPlayhead(clampTime(endPos))
      startPreviewWatch()
      return
    }
    syncPlaybackClock(st, sampleNow)
  }, PLAYBACK_SYNC_MS)
}

function startPreviewWatch() {
  if (previewWatchTimer) clearInterval(previewWatchTimer)
  previewWatchTimer = setInterval(() => {
    if (!previewAttached.value || playing.value) return
    const st = readPreviewState()
    if (st && st.durationMs > 0 && durationMs.value === 0) {
      // state only; playhead driven by user/timeline
    }
  }, 500)
}

function stopPreviewTimers() {
  if (previewPlayTimer) clearInterval(previewPlayTimer)
  previewPlayTimer = null
  if (previewWatchTimer) clearInterval(previewWatchTimer)
  previewWatchTimer = null
  stopPlaybackRaf()
}

function measureViewport() {
  const el = scrollRef.value
  if (!el) return
  const w = el.clientWidth
  if (w > 0 && Math.abs(w - viewportWidth.value) > 0.5) {
    const oldCenterMs = currentMs.value
    viewportWidth.value = w
    void nextTick(() => alignScrollTo(oldCenterMs))
  }
}

function measurePreviewRect(): { left: number; top: number; width: number; height: number } | null {
  const el = previewHostRef.value
  if (!el) return null
  const r = el.getBoundingClientRect()
  if (r.width < 20 || r.height < 20) return null
  return { left: r.left, top: r.top, width: r.width, height: r.height }
}

function stopPreviewTimersAndDetach() {
  stopPreviewTimers()
  playing.value = false
  try {
    nativeBridge()?.detachPreview?.()
  } catch {
    // ignore
  }
  previewAttached.value = false
}

function sheetBlocksPreview(): boolean {
  return (
    !!activeSheet.value &&
    activeSheet.value !== 'filter' &&
    activeSheet.value !== 'text-style' &&
    activeSheet.value !== 'speed' &&
    activeSheet.value !== 'volume' &&
    activeSheet.value !== 'sticker' &&
    activeSheet.value !== 'overlay' &&
    activeSheet.value !== 'transform' &&
    activeSheet.value !== 'transition'
  )
}

function attachPreviewNow() {
  if (sheetBlocksPreview() || !wb.value) return
  const bridge = nativeBridge()
  if (!bridge || typeof bridge.attachPreview !== 'function') {
    previewError.value = '当前环境不支持原生预览'
    return
  }
  const rect = measurePreviewRect()
  if (!rect) return
  previewError.value = ''
  try {
    bridge.attachPreview(projectId.value, wb.value.draft_id || '', Math.round(currentMs.value), rect.left, rect.top, rect.width, rect.height)
    previewAttached.value = true
    startPreviewWatch()
    setTimeout(() => {
      if (previewAttached.value && !activeSheet.value) readPreviewState()
    }, 700)
  } catch (error) {
    previewError.value = '启动预览失败'
  }
}

function syncPreviewAttachment(force = false) {
  if (!wb.value) return
  if (sheetBlocksPreview()) {
    if (previewAttached.value) stopPreviewTimersAndDetach()
    return
  }
  if (force && previewAttached.value) stopPreviewTimersAndDetach()
  if (!previewAttached.value) {
    void nextTick(() => attachPreviewNow())
  } else {
    schedulePreviewRebuild(0)
  }
}

function schedulePreviewRebuild(delay = 220) {
  if (rebuildTimer) clearTimeout(rebuildTimer)
  rebuildTimer = setTimeout(() => {
    rebuildTimer = null
    if (!previewAttached.value || !wb.value || sheetBlocksPreview()) return
    try {
      nativeBridge()?.previewRebuild?.(projectId.value, wb.value.draft_id || '', Math.round(currentMs.value))
    } catch {
      // native will report error through state
    }
  }, delay)
}

function retryPreview() {
  previewError.value = ''
  if (activeSheet.value) {
    closeSheet()
    return
  }
  stopPreviewTimersAndDetach()
  void nextTick(() => attachPreviewNow())
}

function previewUpdateRect() {
  if (!previewAttached.value) return
  const rect = measurePreviewRect()
  if (!rect) return
  try {
    nativeBridge()?.updatePreviewRect?.(rect.left, rect.top, rect.width, rect.height)
  } catch {
    // ignore
  }
}

// --- playback / scroll -------------------------------------------------------------------

function maxScroll(): number {
  const el = scrollRef.value
  if (!el) return 0
  return Math.max(0, el.scrollWidth - el.clientWidth)
}

function alignScrollTo(ms: number) {
  const el = scrollRef.value
  if (!el) return
  const target = Math.max(0, Math.min(maxScroll(), ms * pxPerMs.value))
  programmaticScroll = true
  if (Math.abs(el.scrollLeft - target) > 0.5) el.scrollLeft = target
  scrollLeft.value = el.scrollLeft
  if (programmaticTimer) clearTimeout(programmaticTimer)
  programmaticTimer = setTimeout(() => {
    programmaticScroll = false
  }, 90)
}

function setPlayhead(ms: number, scroll = true) {
  currentMs.value = clampTime(ms)
  if (scroll) alignScrollTo(currentMs.value)
}

function startPlaying() {
  if (!hasVideoClips.value || !previewAttached.value) return
  try {
    const now = performance.now()
    playAnchorPosMs = currentMs.value
    playAnchorPerfMs = now
    lastPlaybackUiSyncMs = now
    nativeBridge()?.previewPlay?.()
    playing.value = true
    startPreviewPolling()
  } catch {
    previewError.value = '播放失败'
  }
}

function pausePlayback(seekBack = true) {
  const wasPlaying = playing.value
  const stopAt = wasPlaying ? playbackLivePosition(performance.now()) : currentMs.value
  try {
    nativeBridge()?.previewPause?.()
  } catch {
    // ignore
  }
  playing.value = false
  stopPreviewTimers()
  if (previewAttached.value) startPreviewWatch()
  if (wasPlaying && seekBack) {
    const st = parsePreviewState()
    let target = stopAt
    if (st && typeof st.positionMs === 'number' && !st.error) {
      const live = Number(st.positionMs) + (st.isPlaying ? Number(st.positionAgeMs || 0) : 0)
      if (Number.isFinite(live) && Math.abs(live - stopAt) < 300) target = live
    }
    setPlayhead(clampTime(target))
  }
}

function togglePlay() {
  if (!hasVideoClips.value) return
  if (playing.value) {
    pausePlayback()
    return
  }
  if (!previewAttached.value) {
    previewError.value = ''
    attachPreviewNow()
    setTimeout(() => {
      if (previewAttached.value) startPlaying()
    }, 650)
    return
  }
  startPlaying()
}

function pauseIfPlayingForGesture() {
  if (playing.value) {
    pausePlayback(false)
  }
}

function scheduleScrub(ms: number) {
  pendingSeekMs = ms
  if (seekRaf !== null) return
  seekRaf = requestAnimationFrame(() => {
    seekRaf = null
    const target = pendingSeekMs
    pendingSeekMs = null
    if (target === null || !previewAttached.value) return
    try {
      nativeBridge()?.previewSeek?.(Math.round(target))
    } catch {
      // ignore
    }
  })
}

function endScrubSoon() {
  if (endScrubTimer) clearTimeout(endScrubTimer)
  endScrubTimer = setTimeout(() => {
    endScrubTimer = null
    if (!previewAttached.value || playing.value || trimState.value) return
    try {
      nativeBridge()?.previewSeek?.(Math.round(currentMs.value))
      nativeBridge()?.previewSetScrubbing?.(false)
    } catch {
      // ignore
    }
  }, 180)
}

function onScroll() {
  const el = scrollRef.value
  if (!el) return
  // During playback the rAF loop owns scrollLeft and refreshes reactive state at 10Hz; ignoring
  // scroll events here avoids a full Vue re-render on every animation frame.
  if (playing.value) return
  scrollRafValue = el.scrollLeft
  if (scrollRaf !== null) return
  scrollRaf = requestAnimationFrame(() => {
    scrollRaf = null
    scrollLeft.value = scrollRafValue
    if (programmaticScroll || playing.value) return
    const t = clampTime(scrollRafValue / pxPerMs.value)
    if (Math.abs(t - currentMs.value) < 1) return
    currentMs.value = t
    scheduleScrub(t)
    endScrubSoon()
  })
}

function touchDistance(touches: TouchList): number {
  if (touches.length < 2) return 0
  const a = touches[0]
  const b = touches[1]
  return Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY)
}

function onScrollTouchStart(ev: TouchEvent) {
  pauseIfPlayingForGesture()
  if (ev.touches.length === 2) {
    const el = scrollRef.value
    if (!el) return
    const rect = el.getBoundingClientRect()
    const midX = (ev.touches[0].clientX + ev.touches[1].clientX) / 2 - rect.left
    const contentX = el.scrollLeft + midX
    const focalTime = (contentX - sidePad.value) / pxPerMs.value
    pinchState = {
      dist: Math.max(1, touchDistance(ev.touches)),
      pxPerSec: pxPerSec.value,
      focalTimeMs: clampTime(focalTime),
      focalX: midX,
    }
  }
}

function onScrollTouchMove(ev: TouchEvent) {
  if (reorderState?.active) {
    ev.preventDefault()
    return
  }
  if (pinchState && ev.touches.length === 2) {
    ev.preventDefault()
    const dist = touchDistance(ev.touches)
    const scale = dist / Math.max(1, pinchState.dist)
    const next = Math.max(8, Math.min(360, pinchState.pxPerSec * scale))
    if (Math.abs(next - pxPerSec.value) > 0.2) {
      const focal = pinchState.focalTimeMs
      const focalX = pinchState.focalX
      pxPerSec.value = next
      void nextTick(() => {
        const el = scrollRef.value
        if (!el) return
        const target = Math.max(0, Math.min(maxScroll(), sidePad.value + focal * pxPerMs.value - focalX))
        programmaticScroll = true
        el.scrollLeft = target
        scrollLeft.value = el.scrollLeft
        if (programmaticTimer) clearTimeout(programmaticTimer)
        programmaticTimer = setTimeout(() => {
          programmaticScroll = false
        }, 90)
      })
    }
  }
}

function onScrollTouchEnd(ev: TouchEvent) {
  if (ev.touches.length < 2) pinchState = null
  if (ev.touches.length === 0) {
    endScrubSoon()
  }
}

function zoomBy(factor: number) {
  const next = Math.max(8, Math.min(360, pxPerSec.value * factor))
  if (Math.abs(next - pxPerSec.value) < 0.01) return
  pxPerSec.value = next
  void nextTick(() => alignScrollTo(currentMs.value))
}

watch(pxPerSec, () => {
  snapGuideMs.value = null
  void nextTick(() => alignScrollTo(currentMs.value))
})

// --- thumbnails / layout helpers ---------------------------------------------------------

function thumbUrl(assetId: string | undefined, timeMs: number): string {
  if (!assetId) return ''
  return `/api/projects/${encodeURIComponent(projectId.value)}/assets/${encodeURIComponent(assetId)}/thumbnail?t_ms=${Math.round(timeMs)}&h=160`
}

function clipThumbUrls(item: WorkbenchItem): string[] {
  if (!item.asset_id) return []
  if (item.asset_type === 'image') return [thumbUrl(item.asset_id, 0)]
  const widthPx = item.duration_ms * pxPerMs.value
  const count = Math.max(1, Math.min(8, Math.ceil(widthPx / 72)))
  const inMs = item.source_in_ms ?? 0
  const outMs = item.source_out_ms ?? item.duration_ms
  const urls: string[] = []
  for (let i = 0; i < count; i++) {
    const ratio = (i + 0.5) / count
    urls.push(thumbUrl(item.asset_id, Math.round(inMs + (outMs - inMs) * ratio)))
  }
  return urls
}

function effectiveDuration(item: WorkbenchItem): number {
  const trim = trimState.value
  if (trim && trim.itemId === item.id) return trim.previewDurationMs
  return item.duration_ms
}

function itemStartForDisplay(item: WorkbenchItem): number {
  const trim = trimState.value
  if (trim && trim.itemId === item.id) return trim.previewStartMs
  return item.timeline_start_ms
}

function itemLeftPx(item: WorkbenchItem): number {
  return sidePad.value + itemStartForDisplay(item) * pxPerMs.value
}

function itemWidthPx(item: WorkbenchItem): number {
  return Math.max(4, effectiveDuration(item) * pxPerMs.value)
}

function itemStyle(item: WorkbenchItem) {
  return {
    left: `${itemLeftPx(item)}px`,
    width: `${itemWidthPx(item)}px`,
  }
}

function trackShortLabel(track: WorkbenchTrack): string {
  if (track.name) return track.name.slice(0, 4)
  if (track.type === 'video') return 'V1'
  if (track.type === 'audio') return 'A1'
  if (track.type === 'subtitle') return 'S1'
  return 'O1'
}

// --- selection / operations --------------------------------------------------------------

function onItemClick(item: WorkbenchItem) {
  if (Date.now() < suppressClickUntil) return
  selectedId.value = item.id
}

function clearSelection() {
  selectedId.value = null
}

function activeItem(): WorkbenchItem | null {
  return selectedItem.value
}

async function doSplit() {
  const item = activeItem()
  if (!item || item.kind !== 'clip' || !canSplitSelected.value) return
  await applyOp('split', { item_id: item.id, at_ms: Math.round(currentMs.value) })
}

// --- P15 basic editing long tail: track state, markers, copy/paste, precise move/trim/delete ---

const MARKER_COLORS: { value: MarkerColor; label: string }[] = [
  { value: 'yellow', label: '黄' },
  { value: 'green', label: '绿' },
  { value: 'blue', label: '蓝' },
  { value: 'red', label: '红' },
  { value: 'purple', label: '紫' },
]
const TRACK_STATE_OPTIONS: { key: TrackStateKey; label: string; hint: string }[] = [
  { key: 'muted', label: '静音', hint: '静音后该轨条目在时间线上暗显。' },
  { key: 'solo', label: '独奏', hint: '存在独奏音频轨时，仅独奏且未静音的音频轨可听。' },
  { key: 'hidden', label: '隐藏', hint: '隐藏后该轨条目在时间线上暗显。' },
  { key: 'locked', label: '锁定', hint: '锁定后该轨条目不可编辑或移动，可随时在此解锁。' },
]
const DELETE_MODE_OPTIONS: { value: 'ripple' | 'lift'; label: string }[] = [
  { value: 'ripple', label: '波纹删除' },
  { value: 'lift', label: '留空删除' },
]
const RIPPLE_SCOPE_OPTIONS: { value: RippleScope; label: string }[] = [
  { value: 'track', label: '本轨' },
  { value: 'all', label: '全部轨' },
  { value: 'linked', label: '联动' },
]

function trackTypeLabel(type: string): string {
  if (type === 'video') return '视频'
  if (type === 'audio') return '音频'
  if (type === 'subtitle') return '字幕'
  if (type === 'overlay') return '叠加'
  return type || '轨道'
}

function trackStateBadges(track: WorkbenchTrack): { key: TrackStateKey; label: string }[] {
  const state = track.state ?? {}
  const badges: { key: TrackStateKey; label: string }[] = []
  if (state.muted) badges.push({ key: 'muted', label: '静' })
  if (state.solo) badges.push({ key: 'solo', label: '独' })
  if (state.hidden) badges.push({ key: 'hidden', label: '隐' })
  if (state.locked) badges.push({ key: 'locked', label: '锁' })
  return badges
}

const audioSoloActive = computed(() => tracks.value.some((track) => track.type === 'audio' && !!track.state?.solo))

function isTrackDimmed(track: WorkbenchTrack): boolean {
  const state = track.state ?? {}
  if (state.muted || state.hidden) return true
  if (audioSoloActive.value && track.type === 'audio' && !state.solo) return true
  return false
}

const trackSheetTrack = computed<WorkbenchTrack | null>(
  () => tracks.value.find((track) => track.id === trackSheetId.value) ?? null,
)

function openTrackSheet(track: WorkbenchTrack) {
  trackSheetId.value = track.id
  actionError.value = ''
  openSheet('track')
}

async function toggleTrackState(key: TrackStateKey) {
  const track = trackSheetTrack.value
  if (!track || !canEditNow.value) return
  actionError.value = ''
  const current = Boolean(track.state?.[key])
  const ok = await applyOp('track_state', { track_id: track.id, [key]: !current })
  if (ok) {
    const label = TRACK_STATE_OPTIONS.find((opt) => opt.key === key)?.label ?? key
    showNotice(`${track.name || trackShortLabel(track)}：${label}已${current ? '关闭' : '开启'}`)
  }
}

// --- P19 storyboards ----------------------------------------------------------------------

const storyboards = computed<StoryboardView[]>(() => wb.value?.storyboards ?? [])
const storyboardSelected = computed<StoryboardView | null>(
  () => storyboards.value.find((board) => board.id === storyboardSelectedId.value) ?? null,
)
const boundStoryboardId = computed(() => wb.value?.sequence?.storyboard_ref?.id || '')
const storyboardAssetOptions = computed(() =>
  (wb.value?.assets ?? []).filter((asset) => asset.type === 'video' || asset.type === 'image'),
)
const STORYBOARD_NARRATIVE_ROLES: { value: string; label: string }[] = [
  { value: '', label: '无' },
  { value: 'hook', label: '开场钩子' },
  { value: 'build', label: '铺垫' },
  { value: 'turn', label: '转折' },
  { value: 'payoff', label: '高潮回报' },
  { value: 'outro', label: '收尾' },
]
const STORYBOARD_SHOT_STATUSES: { value: string; label: string }[] = [
  { value: 'draft', label: '草稿' },
  { value: 'approved', label: '已批准' },
  { value: 'rejected', label: '已拒绝' },
]

function storyboardModeLabel(mode?: string): string {
  return mode === 'beats' ? '段落' : '镜头'
}
function storyboardStatusLabel(status?: string): string {
  const map: Record<string, string> = { draft: '草稿', approved: '已批准', rejected: '已拒绝', archived: '已归档' }
  return map[status || 'draft'] || status || '草稿'
}
function storyboardShotStatusLabel(status?: string): string {
  const map: Record<string, string> = { draft: '草稿', approved: '已批准', rejected: '已拒绝' }
  return map[status || 'draft'] || status || '草稿'
}
function secFromMs(ms?: number | null): number {
  return Math.round(Number(ms) || 0) / 1000
}
function storyboardLandingForBeat(index: number, formId: string): StoryboardLandingBeat | null {
  const list = storyboardSelected.value?.landing?.beats ?? []
  if (formId) {
    const matched = list.find((entry) => entry.beat_id === formId)
    if (matched) return matched
  }
  return list[index] ?? null
}
function storyboardLandingForShot(formId: string): StoryboardLandingShot | null {
  const list = storyboardSelected.value?.landing?.shots ?? []
  return list.find((entry) => entry.shot_id === formId) ?? null
}
function landingStatusLabel(status?: string): string {
  if (status === 'landed') return '已落地'
  if (status === 'deviation') return '时长偏离'
  if (status === 'missing') return '未落地'
  return '未落地'
}

function syncStoryboardForm(board: StoryboardView | null) {
  if (!board) {
    storyboardForm.value = null
    return
  }
  const toSec = (value: unknown) => secFromMs(Number(value) || 0)
  const beats = [...(board.beats ?? [])]
    .sort((a, b) => (a.order ?? 0) - (b.order ?? 0))
    .map((beat) => ({
      id: beat.id || '',
      purpose: beat.purpose || '',
      narrative_role: beat.narrative_role || '',
      targetSec: toSec(beat.duration_target_ms ?? 0),
      lowSec: toSec(beat.duration_range_ms?.[0] ?? 0),
      highSec: toSec(beat.duration_range_ms?.[1] ?? 0),
      notes: beat.notes || '',
    }))
  const shots = [...(board.shots ?? [])]
    .sort((a, b) => (a.order ?? 0) - (b.order ?? 0))
    .map((shot) => {
      const ref = (shot.candidate_refs ?? [])[0]
      return {
        id: shot.id || '',
        intent: shot.intent || '',
        targetSec: toSec(shot.duration_target_ms),
        lowSec: toSec(shot.duration_range_ms?.[0] ?? 0),
        highSec: toSec(shot.duration_range_ms?.[1] ?? 0),
        status: shot.status || 'draft',
        notes: shot.notes || '',
        candidateAssetId: ref?.asset_id || '',
        candidateInSec: toSec(ref?.in_ms ?? 0),
        candidateOutSec: toSec(ref?.out_ms ?? 0),
      }
    })
  storyboardForm.value = {
    id: board.id,
    name: board.name || '',
    brief: board.brief || '',
    platform: board.platform || '',
    mode: board.mode || 'shots',
    targetSec: toSec(board.target_duration_ms ?? 0),
    lowSec: toSec(board.duration_range_ms?.[0] ?? 0),
    highSec: toSec(board.duration_range_ms?.[1] ?? 0),
    beats,
    shots,
  }
}

function selectStoryboard(boardId: string) {
  storyboardSelectedId.value = boardId
  syncStoryboardForm(storyboards.value.find((board) => board.id === boardId) ?? null)
}

function openStoryboardSheet() {
  actionError.value = ''
  const list = storyboards.value
  const preferred = storyboardSelectedId.value && list.some((b) => b.id === storyboardSelectedId.value)
    ? storyboardSelectedId.value
    : (boundStoryboardId.value && list.some((b) => b.id === boundStoryboardId.value) ? boundStoryboardId.value : list[0]?.id || '')
  if (preferred) selectStoryboard(preferred)
  else {
    storyboardSelectedId.value = null
    storyboardForm.value = null
  }
  if (!storyboardNew.value.name) storyboardNew.value = { name: '手动故事板', mode: 'beats', brief: '' }
  openSheet('storyboard')
}

async function createStoryboardFromForm() {
  if (!canEditNow.value || storyboardBusy.value) return
  actionError.value = ''
  const name = storyboardNew.value.name.trim()
  if (!name) {
    actionError.value = '请输入故事板名称'
    return
  }
  const mode = storyboardNew.value.mode === 'shots' ? 'shots' : 'beats'
  const before = new Set(storyboards.value.map((board) => board.id))
  const payload: Record<string, any> = {
    name,
    mode,
    brief: storyboardNew.value.brief || '',
    target_duration_ms: mode === 'beats' ? 6000 : 3000,
    duration_range_ms: mode === 'beats' ? [4000, 8000] : [1000, 5000],
  }
  if (mode === 'beats') {
    payload.beats = [
      { order: 1, purpose: '开场', narrative_role: 'hook', duration_target_ms: 3000, duration_range_ms: [2000, 4000] },
      { order: 2, purpose: '收尾', narrative_role: 'outro', duration_target_ms: 3000, duration_range_ms: [2000, 4000] },
    ]
  }
  storyboardBusy.value = true
  try {
    const ok = await applyOp('create_storyboard', payload)
    if (ok) {
      const created = storyboards.value.find((board) => !before.has(board.id))
      if (created) {
        storyboardSelectedId.value = created.id
        syncStoryboardForm(created)
        showNotice(`已新建${storyboardModeLabel(created.mode)}故事板`)
      }
    }
  } finally {
    storyboardBusy.value = false
  }
}

async function saveStoryboardHeader() {
  const form = storyboardForm.value
  if (!form || !canEditNow.value || storyboardBusy.value) return
  actionError.value = ''
  const name = form.name.trim()
  if (!name) {
    actionError.value = '故事板名称不能为空'
    return
  }
  const targetMs = parseSecondsInput(form.targetSec, '目标时长', true)
  if (targetMs === null) return
  const lowMs = parseSecondsInput(form.lowSec, '总时长下限', true)
  if (lowMs === null) return
  const highMs = parseSecondsInput(form.highSec, '总时长上限', true)
  if (highMs === null) return
  if (lowMs > highMs) {
    actionError.value = '总时长下限不能大于上限'
    return
  }
  storyboardBusy.value = true
  try {
    const ok = await applyOp('update_storyboard', {
      storyboard_id: form.id,
      name,
      brief: form.brief || '',
      platform: form.platform || '',
      target_duration_ms: targetMs,
      duration_range_ms: [lowMs, highMs],
    })
    if (ok) {
      syncStoryboardForm(storyboards.value.find((b) => b.id === form.id) ?? null)
      showNotice('已保存故事板信息')
    }
  } finally {
    storyboardBusy.value = false
  }
}

function addBeatForm() {
  const form = storyboardForm.value
  if (!form) return
  form.beats.push({ id: '', purpose: '新段落', narrative_role: '', targetSec: 3, lowSec: 2, highSec: 4, notes: '' })
}
function removeBeatForm(index: number) {
  const form = storyboardForm.value
  if (!form || form.beats.length <= 1) {
    actionError.value = 'beats 模式至少需要保留一个段落'
    return
  }
  form.beats.splice(index, 1)
}
function moveBeatForm(index: number, delta: number) {
  const form = storyboardForm.value
  if (!form) return
  const target = index + delta
  if (target < 0 || target >= form.beats.length) return
  const [entry] = form.beats.splice(index, 1)
  form.beats.splice(target, 0, entry)
}

async function saveStoryboardBeats() {
  const form = storyboardForm.value
  if (!form || form.mode !== 'beats' || !canEditNow.value || storyboardBusy.value) return
  actionError.value = ''
  const beats: Record<string, any>[] = []
  for (let index = 0; index < form.beats.length; index += 1) {
    const beat = form.beats[index]
    const purpose = beat.purpose.trim()
    if (!purpose) {
      actionError.value = `第 ${index + 1} 个段落缺少目的`
      return
    }
    const targetMs = parseSecondsInput(beat.targetSec, `第 ${index + 1} 个段落目标时长`, true)
    if (targetMs === null) return
    const lowMs = parseSecondsInput(beat.lowSec, `第 ${index + 1} 个段落范围下限`, false)
    if (lowMs === null) return
    const highMs = parseSecondsInput(beat.highSec, `第 ${index + 1} 个段落范围上限`, true)
    if (highMs === null) return
    if (lowMs > highMs) {
      actionError.value = `第 ${index + 1} 个段落范围下限不能大于上限`
      return
    }
    const entry: Record<string, any> = {
      order: index + 1,
      purpose,
      duration_target_ms: targetMs,
      duration_range_ms: [lowMs, highMs],
    }
    if (beat.id) entry.id = beat.id
    if (beat.narrative_role) entry.narrative_role = beat.narrative_role
    if (beat.notes.trim()) entry.notes = beat.notes.trim()
    beats.push(entry)
  }
  storyboardBusy.value = true
  try {
    const ok = await applyOp('update_storyboard', { storyboard_id: form.id, beats })
    if (ok) {
      syncStoryboardForm(storyboards.value.find((b) => b.id === form.id) ?? null)
      showNotice('已保存段落列表')
    }
  } finally {
    storyboardBusy.value = false
  }
}

async function addShotQuick() {
  const form = storyboardForm.value
  if (!form || form.mode !== 'shots' || !canEditNow.value || storyboardBusy.value) return
  actionError.value = ''
  storyboardBusy.value = true
  try {
    const ok = await applyOp('add_shot', {
      storyboard_id: form.id,
      intent: '新镜头',
      duration_target_ms: 3000,
      duration_range_ms: [2000, 4000],
      status: 'draft',
    })
    if (ok) {
      syncStoryboardForm(storyboards.value.find((b) => b.id === form.id) ?? null)
      showNotice('已添加镜头')
    }
  } finally {
    storyboardBusy.value = false
  }
}

function buildShotPayload(shot: StoryboardShotForm): Record<string, any> | null {
  const targetMs = parseSecondsInput(shot.targetSec, '镜头目标时长', false)
  if (targetMs === null) return null
  const lowMs = parseSecondsInput(shot.lowSec, '镜头范围下限', true)
  if (lowMs === null) return null
  const highMs = parseSecondsInput(shot.highSec, '镜头范围上限', true)
  if (highMs === null) return null
  if (lowMs > highMs) {
    actionError.value = '镜头范围下限不能大于上限'
    return null
  }
  const refs: StoryboardCandidateRef[] = []
  if (shot.candidateAssetId) {
    const inMs = parseSecondsInput(shot.candidateInSec, '候选入点', true)
    if (inMs === null) return null
    const outMs = parseSecondsInput(shot.candidateOutSec, '候选出点', false)
    if (outMs === null) return null
    if (outMs <= inMs) {
      actionError.value = '候选出点必须大于入点'
      return null
    }
    refs.push({ asset_id: shot.candidateAssetId, in_ms: inMs, out_ms: outMs })
  }
  const payload: Record<string, any> = {
    intent: shot.intent.trim(),
    duration_target_ms: targetMs,
    duration_range_ms: [lowMs, highMs],
    status: shot.status || 'draft',
    candidate_refs: refs,
  }
  if (shot.notes.trim()) payload.notes = shot.notes.trim()
  return payload
}

async function saveShotForm(shot: StoryboardShotForm) {
  const form = storyboardForm.value
  if (!form || !shot.id || !canEditNow.value || storyboardBusy.value) return
  actionError.value = ''
  const payload = buildShotPayload(shot)
  if (!payload) return
  storyboardBusy.value = true
  try {
    const ok = await applyOp('update_shot', {
      storyboard_id: form.id,
      shot_id: shot.id,
      ...payload,
    })
    if (ok) {
      syncStoryboardForm(storyboards.value.find((b) => b.id === form.id) ?? null)
      showNotice('已保存镜头')
    }
  } finally {
    storyboardBusy.value = false
  }
}

async function deleteShotForm(shot: StoryboardShotForm) {
  const form = storyboardForm.value
  if (!form || !shot.id || !canEditNow.value || storyboardBusy.value) return
  actionError.value = ''
  storyboardBusy.value = true
  try {
    const ok = await applyOp('delete_shot', { storyboard_id: form.id, shot_id: shot.id })
    if (ok) {
      syncStoryboardForm(storyboards.value.find((b) => b.id === form.id) ?? null)
      showNotice('已删除镜头')
    }
  } finally {
    storyboardBusy.value = false
  }
}

async function approveStoryboard() {
  const form = storyboardForm.value
  if (!form || !canEditNow.value || storyboardBusy.value) return
  actionError.value = ''
  storyboardBusy.value = true
  try {
    const ok = await applyOp('approve_storyboard', { storyboard_id: form.id })
    if (ok) {
      syncStoryboardForm(storyboards.value.find((b) => b.id === form.id) ?? null)
      showNotice('已批准故事板')
    }
  } finally {
    storyboardBusy.value = false
  }
}

async function bindStoryboard() {
  const form = storyboardForm.value
  if (!form || !canEditNow.value || storyboardBusy.value) return
  actionError.value = ''
  storyboardBusy.value = true
  try {
    const ok = await applyOp('bind_storyboard', { storyboard_id: form.id })
    if (ok) {
      syncStoryboardForm(storyboards.value.find((b) => b.id === form.id) ?? null)
      showNotice('已绑定到时间线')
    }
  } finally {
    storyboardBusy.value = false
  }
}

// --- P19 track management / linked groups -------------------------------------------------

const trackSheetCanDelete = computed(() => {
  const track = trackSheetTrack.value
  if (!track) return false
  if ((track.item_count ?? 0) > 0) return false
  if (track.state?.locked) return false
  if (track.type === 'overlay') return true
  return tracks.value.filter((entry) => entry.type === track.type).length > 1
})

async function deleteTrackFromSheet() {
  const track = trackSheetTrack.value
  if (!track || !canEditNow.value || !trackSheetCanDelete.value) return
  actionError.value = ''
  const name = track.name || trackShortLabel(track)
  const ok = await applyOp('delete_track', { track_id: track.id })
  if (ok) {
    showNotice(`已删除空轨 ${name}`)
    if (activeSheet.value === 'track') closeSheet()
  }
}

async function addEmptyTrack(type: 'video' | 'audio' | 'subtitle' | 'overlay') {
  if (!canEditNow.value) return
  actionError.value = ''
  const before = new Set(tracks.value.map((track) => track.id))
  const ok = await applyOp('add_track', { type })
  if (ok) {
    const added = tracks.value.find((track) => !before.has(track.id) && track.type === type)
    showNotice(`已新建${trackTypeLabel(type)}轨道${added ? ' ' + (added.name || trackShortLabel(added)) : ''}`)
  }
}

const itemLinkedGroup = computed<WorkbenchLinkedGroup | null>(() => {
  const groupId = itemSheetItem.value?.linked_group_id
  if (!groupId) return null
  return (wb.value?.sequence?.linked_groups ?? []).find((group) => group.id === groupId) ?? null
})
const itemLinkedTwin = computed<WorkbenchItem | null>(() => {
  const item = itemSheetItem.value
  const group = itemLinkedGroup.value
  if (!item || !group) return null
  const twinId = (group.item_ids ?? []).find((id) => id !== item.id)
  if (!twinId) return null
  return allItems.value.find((entry) => entry.id === twinId) ?? null
})
const itemCanCreateLinkedAudio = computed(() => {
  const item = itemSheetItem.value
  if (!item || item.kind !== 'clip' || item.track_type !== 'video') return false
  return (item.asset_type || 'video') === 'video'
})

async function createLinkedAudioForItem() {
  const item = itemSheetItem.value
  if (!item || !canEditNow.value) return
  actionError.value = ''
  const ok = await applyOp('create_linked_audio', { item_id: item.id })
  if (ok) {
    syncItemDraft()
    showNotice('已创建联动音频并建立联动组')
  }
}

async function unlinkLinkedGroupForItem() {
  const item = itemSheetItem.value
  const groupId = item?.linked_group_id
  if (!item || !groupId || !canEditNow.value) return
  actionError.value = ''
  const ok = await applyOp('unlink_group', { group_id: groupId })
  if (ok) {
    syncItemDraft()
    showNotice('已解除联动组')
  }
}

// --- markers ------------------------------------------------------------------------------

const markers = computed<WorkbenchMarker[]>(() =>
  [...(wb.value?.sequence?.markers ?? [])].sort((a, b) => (Number(a.time_ms) || 0) - (Number(b.time_ms) || 0)),
)

function normalizeMarkerColor(value: unknown): MarkerColor {
  return MARKER_COLORS.some((opt) => opt.value === value) ? (value as MarkerColor) : 'yellow'
}

function markerLeftPx(marker: WorkbenchMarker): number {
  return sidePad.value + Math.max(0, Number(marker.time_ms) || 0) * pxPerMs.value
}

function markerTimeLabel(ms: number): string {
  const safe = Math.max(0, Number(ms) || 0)
  return `${formatClock(safe)} · ${(safe / 1000).toFixed(2)}s`
}

function parseSecondsInput(value: unknown, label: string, allowZero = true): number | null {
  if (value === null || value === undefined) {
    actionError.value = `请输入${label}`
    return null
  }
  const raw = String(value).trim()
  if (raw === '') {
    actionError.value = `请输入${label}`
    return null
  }
  const parsed = Number(raw)
  if (!Number.isFinite(parsed)) {
    actionError.value = `${label}必须是有效数字`
    return null
  }
  if (parsed < 0) {
    actionError.value = `${label}不能小于 0`
    return null
  }
  if (!allowZero && parsed <= 0) {
    actionError.value = `${label}必须大于 0`
    return null
  }
  return Math.round(parsed * 1000)
}

function validateMarkerName(raw: string, required: boolean): string | null {
  const name = String(raw || '').trim()
  if (required && !name) {
    actionError.value = '标记名称不能为空'
    return null
  }
  if (name.length > 80) {
    actionError.value = '标记名称不能超过 80 个字'
    return null
  }
  return name
}

function openMarkersSheet() {
  markerDraft.value = {
    name: '',
    color: 'yellow',
    note: '',
    timeSec: Math.round(currentMs.value) / 1000,
  }
  markerEditId.value = null
  actionError.value = ''
  openSheet('markers')
}

function jumpToMarker(marker: WorkbenchMarker) {
  const target = clampTime(Number(marker.time_ms) || 0)
  if (activeSheet.value) closeSheet()
  if (playing.value) pausePlayback(false)
  setPlayhead(target, true)
  scheduleScrub(target)
  endScrubSoon()
  void nextTick(() => alignScrollTo(target))
  showNotice(`已跳转到标记「${marker.name || '标记'}」`)
}

function markerAddPayload(timeMs: number, name: string): Record<string, any> {
  const payload: Record<string, any> = {
    time_ms: timeMs,
    color: normalizeMarkerColor(markerDraft.value.color),
  }
  if (name) payload.name = name
  const note = markerDraft.value.note.trim()
  if (note) payload.note = note
  return payload
}

async function addMarkerAtPlayhead() {
  if (!canEditNow.value) return
  actionError.value = ''
  const name = validateMarkerName(markerDraft.value.name, false)
  if (name === null) return
  const ok = await applyOp('add_marker', markerAddPayload(Math.round(currentMs.value), name))
  if (ok) {
    markerDraft.value = {
      name: '',
      color: markerDraft.value.color,
      note: '',
      timeSec: Math.round(currentMs.value) / 1000,
    }
    showNotice('已在播放头添加标记')
  }
}

async function addMarkerAtTime() {
  if (!canEditNow.value) return
  actionError.value = ''
  const name = validateMarkerName(markerDraft.value.name, false)
  if (name === null) return
  const timeMs = parseSecondsInput(markerDraft.value.timeSec, '标记时间', true)
  if (timeMs === null) return
  const ok = await applyOp('add_marker', markerAddPayload(timeMs, name))
  if (ok) showNotice(`已添加标记 ${formatClock(timeMs)}`)
}

function startEditMarker(marker: WorkbenchMarker) {
  markerEditId.value = marker.id
  markerEditDraft.value = {
    name: marker.name || '',
    color: normalizeMarkerColor(marker.color),
    note: marker.note || '',
    timeSec: Math.round(Number(marker.time_ms) || 0) / 1000,
  }
  actionError.value = ''
}

function cancelEditMarker() {
  markerEditId.value = null
  actionError.value = ''
}

async function saveEditMarker(marker: WorkbenchMarker) {
  if (!canEditNow.value) return
  actionError.value = ''
  const name = validateMarkerName(markerEditDraft.value.name, true)
  if (!name) return
  const timeMs = parseSecondsInput(markerEditDraft.value.timeSec, '标记时间', true)
  if (timeMs === null) return
  const note = markerEditDraft.value.note.trim()
  const ok = await applyOp('update_marker', {
    marker_id: marker.id,
    name,
    color: normalizeMarkerColor(markerEditDraft.value.color),
    note: note ? note : null,
    time_ms: timeMs,
  })
  if (ok) {
    markerEditId.value = null
    showNotice('已更新标记')
  }
}

async function removeMarker(marker: WorkbenchMarker) {
  if (!canEditNow.value) return
  actionError.value = ''
  const ok = await applyOp('remove_marker', { marker_id: marker.id })
  if (ok) {
    if (markerEditId.value === marker.id) markerEditId.value = null
    showNotice('已删除标记')
  }
}

// --- P17 versions / checkpoints / recent changes ------------------------------------------

const hasActiveDraft = computed(() => !!(wb.value?.is_draft && wb.value?.draft_id))
const recentChanges = computed(() =>
  [...changes.value].sort((a, b) => Number(b.revision) - Number(a.revision)).slice(0, 12),
)

function snapshotSourceLabel(source?: string | null): string {
  if (source === 'draft') return '草稿'
  if (source === 'formal') return '正式'
  return source || '正式'
}

function formatVersionTime(value?: string | null): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', { hour12: false })
}

function activeSnapshotSource(): SnapshotSource {
  return hasActiveDraft.value && versionSource.value === 'draft' ? 'draft' : 'formal'
}

function resetVersionPanelState() {
  versions.value = []
  checkpoints.value = []
  changes.value = []
  versionConfirm.value = null
  versionsError.value = ''
}

async function loadVersionPanel() {
  if (!projectId.value) return
  versionsLoading.value = true
  versionsError.value = ''
  try {
    const [versionList, checkpointList, feed] = await Promise.all([
      listVersions(projectId.value),
      listCheckpoints(projectId.value),
      getChanges(projectId.value, 0, 100),
    ])
    versions.value = versionList
    checkpoints.value = checkpointList
    changes.value = feed.changes || []
  } catch (error) {
    versionsError.value = errText(error)
  } finally {
    versionsLoading.value = false
  }
}

function openVersionsSheet() {
  resetVersionPanelState()
  versionName.value = ''
  versionDescription.value = ''
  checkpointName.value = ''
  versionSource.value = hasActiveDraft.value ? 'draft' : 'formal'
  openSheet('versions')
  void loadVersionPanel()
}

function setVersionConfirm(
  kind: 'version' | 'checkpoint',
  entry: VersionEntry,
  mode: 'restore' | 'delete',
) {
  versionsError.value = ''
  versionConfirm.value = {
    kind,
    id: entry.id,
    name: entry.name || (kind === 'version' ? '未命名版本' : '检查点'),
    mode,
    source: entry.source,
    createdAt: entry.created_at,
    revision: entry.revision,
  }
}

function askVersionRestore(entry: VersionEntry) {
  setVersionConfirm('version', entry, 'restore')
}

function askVersionDelete(entry: VersionEntry) {
  setVersionConfirm('version', entry, 'delete')
}

function askCheckpointRestore(entry: VersionEntry) {
  setVersionConfirm('checkpoint', entry, 'restore')
}

function askCheckpointDelete(entry: VersionEntry) {
  setVersionConfirm('checkpoint', entry, 'delete')
}

function cancelVersionConfirm() {
  versionConfirm.value = null
}

async function createVersionFromPanel() {
  if (!canEditNow.value || versionsBusy.value) return
  const name = versionName.value.trim()
  if (!name) {
    versionsError.value = '请填写版本名称'
    return
  }
  if (name.length > 120) {
    versionsError.value = '版本名称不能超过 120 个字'
    return
  }
  versionsBusy.value = true
  versionsError.value = ''
  try {
    await createVersion(projectId.value, {
      name,
      description: versionDescription.value.trim() || null,
      source: activeSnapshotSource(),
    })
    versionName.value = ''
    versionDescription.value = ''
    showNotice('版本已保存')
    await loadVersionPanel()
  } catch (error) {
    versionsError.value = errText(error)
  } finally {
    versionsBusy.value = false
  }
}

async function createCheckpointFromPanel() {
  if (!canEditNow.value || versionsBusy.value) return
  const name = checkpointName.value.trim()
  if (name.length > 120) {
    versionsError.value = '检查点名称不能超过 120 个字'
    return
  }
  versionsBusy.value = true
  versionsError.value = ''
  try {
    await createCheckpoint(projectId.value, {
      ...(name ? { name } : {}),
      session_id: 'android',
      source: activeSnapshotSource(),
    })
    checkpointName.value = ''
    showNotice('检查点已保存')
    await loadVersionPanel()
  } catch (error) {
    versionsError.value = errText(error)
  } finally {
    versionsBusy.value = false
  }
}

async function confirmVersionAction() {
  const confirm = versionConfirm.value
  if (!confirm || versionsBusy.value || !canEditNow.value) return
  const label = confirm.kind === 'version' ? '版本' : '检查点'
  versionsBusy.value = true
  versionsError.value = ''
  try {
    if (confirm.mode === 'restore') {
      if (confirm.kind === 'version') await restoreVersion(projectId.value, confirm.id)
      else await restoreCheckpoint(projectId.value, confirm.id)
      versionConfirm.value = null
      selectedId.value = null
      showNotice(`已恢复「${confirm.name}」，恢复前状态已存为检查点`)
      await loadWorkbench()
      await loadVersionPanel()
    } else {
      if (confirm.kind === 'version') await deleteVersion(projectId.value, confirm.id)
      else await deleteCheckpoint(projectId.value, confirm.id)
      versionConfirm.value = null
      showNotice(`已删除${label}「${confirm.name}」`)
      await loadVersionPanel()
    }
  } catch (error) {
    versionConfirm.value = null
    versionsError.value = errText(error)
  } finally {
    versionsBusy.value = false
  }
}

watch(
  () => [wb.value?.is_draft, wb.value?.draft_id] as const,
  () => {
    if (!hasActiveDraft.value && versionSource.value === 'draft') versionSource.value = 'formal'
  },
)

// --- item actions: copy/paste, precise time, trim, cross-track move, ripple delete --------

function itemDisplayLabel(item: WorkbenchItem): string {
  if (item.asset_name) return item.asset_name
  if (item.name) return item.name
  if (item.content) return item.content
  if (item.kind === 'text') return '文字'
  if (item.kind === 'overlay') return '贴纸'
  if (item.kind === 'clip' && item.track_type === 'audio') return '音频'
  return '片段'
}

function itemKindLabel(item: WorkbenchItem): string {
  if (item.kind === 'clip') return item.track_type === 'audio' || item.asset_type === 'audio' ? '音频片段' : '视频片段'
  if (item.kind === 'text') return '文字'
  if (item.kind === 'overlay') return '贴纸'
  return item.kind || '条目'
}

function itemTrackOf(item: WorkbenchItem): WorkbenchTrack | null {
  return tracks.value.find((track) => track.id === item.track_id) ?? null
}

function itemTrackLabel(item: WorkbenchItem): string {
  const track = itemTrackOf(item)
  return track ? track.name || trackShortLabel(track) : item.track_id
}

const itemSheetItem = computed<WorkbenchItem | null>(() => {
  const id = editingItemId.value || selectedId.value || ''
  if (!id) return null
  return allItems.value.find((item) => item.id === id) ?? null
})
const itemSheetLabel = computed(() => (itemSheetItem.value ? itemDisplayLabel(itemSheetItem.value) : ''))
const itemSheetKindLabel = computed(() => (itemSheetItem.value ? itemKindLabel(itemSheetItem.value) : ''))
const itemSheetTrackLabel = computed(() => (itemSheetItem.value ? itemTrackLabel(itemSheetItem.value) : ''))
const itemSheetTrackTypeLabel = computed(() => {
  const item = itemSheetItem.value
  if (!item) return ''
  return trackTypeLabel(item.track_type || itemTrackOf(item)?.type || '')
})
const itemTrackLocked = computed(() => {
  const item = itemSheetItem.value
  return !!item && !!itemTrackOf(item)?.state?.locked
})

function compatibleMoveTrackTypes(item: WorkbenchItem): string[] {
  if (item.kind === 'clip') {
    // Linked audio twins reference a video asset but live on an audio track (PC semantics).
    const audio = item.track_type === 'audio' || (!item.track_type && item.asset_type === 'audio')
    return [audio ? 'audio' : 'video']
  }
  if (item.kind === 'text') return ['subtitle', 'overlay']
  if (item.kind === 'overlay') return ['overlay']
  return []
}

function firstVisibleVideoTrackId(): string {
  return (
    [...tracks.value]
      .filter((track) => track.type === 'video' && !track.state?.hidden)
      .sort((a, b) => (a.index ?? 0) - (b.index ?? 0))[0]?.id ?? ''
  )
}

function compatibleMoveTracks(item: WorkbenchItem | null): WorkbenchTrack[] {
  if (!item) return []
  const types = compatibleMoveTrackTypes(item)
  const isVideoClip = item.kind === 'clip' && item.track_type === 'video'
  const firstVideoId = isVideoClip ? firstVisibleVideoTrackId() : ''
  return tracks.value.filter((track) => {
    if (!types.includes(track.type) || track.id === item.track_id) return false
    if (isVideoClip) return track.id === firstVideoId
    return true
  })
}

const itemMoveTracks = computed(() => compatibleMoveTracks(itemSheetItem.value))
const itemIsVideoClip = computed(() => {
  const item = itemSheetItem.value
  return !!item && item.kind === 'clip' && item.track_type === 'video'
})

function newTrackTypeForItem(item: WorkbenchItem): 'video' | 'audio' | 'subtitle' | 'overlay' {
  if (item.kind === 'clip') return item.track_type === 'video' ? 'video' : 'audio'
  if (item.kind === 'text') return 'subtitle'
  return 'overlay'
}

const itemNewTrackType = computed<'video' | 'audio' | 'subtitle' | 'overlay'>(() => {
  const item = itemSheetItem.value
  return item ? newTrackTypeForItem(item) : 'video'
})

function syncItemDraft(item: WorkbenchItem | null = itemSheetItem.value) {
  if (!item) return
  const sec = (ms: number | undefined | null) => Math.round(Number(ms) || 0) / 1000
  itemDraft.value = {
    startSec: sec(item.timeline_start_ms),
    inSec: sec(item.source_in_ms ?? 0),
    outSec: sec(item.source_out_ms ?? (item.source_in_ms ?? 0) + (item.duration_ms ?? 0)),
    durationSec: sec(item.duration_ms),
  }
  const targets = compatibleMoveTracks(item)
  moveTargetTrackId.value = targets[0]?.id ?? ''
}

function openItemSheet(item: WorkbenchItem | null = selectedItem.value) {
  if (!item) return
  editingItemId.value = item.id
  actionError.value = ''
  syncItemDraft(item)
  openSheet('item')
}

function copyItemToClipboard(item: WorkbenchItem | null = selectedItem.value) {
  if (!item) return
  copiedItemId.value = item.id
  copiedItemLabel.value = itemDisplayLabel(item)
  showNotice(`已复制「${copiedItemLabel.value}」，可粘贴到播放头`)
}

async function pasteAtPlayhead() {
  if (!canEditNow.value) return
  const sourceId = copiedItemId.value
  if (!sourceId) {
    actionError.value = '剪贴板为空，请先复制一个条目'
    return
  }
  if (!allItems.value.some((item) => item.id === sourceId)) {
    actionError.value = '已复制的条目已不存在，请重新复制'
    copiedItemId.value = null
    copiedItemLabel.value = ''
    return
  }
  actionError.value = ''
  const before = new Set(allItems.value.map((item) => item.id))
  const ok = await applyOp('paste', {
    source_item_id: sourceId,
    placement: 'at',
    timeline_start_ms: Math.round(currentMs.value),
  })
  if (!ok) return
  const added = allItems.value.find((item) => !before.has(item.id))
  if (added) {
    selectedId.value = added.id
    if (activeSheet.value === 'item') {
      editingItemId.value = added.id
      syncItemDraft(added)
    }
  }
  showNotice(`已粘贴到播放头 ${formatClock(currentMs.value)}`)
}

async function duplicateItem(placement: 'after' | 'end', item: WorkbenchItem | null) {
  if (!item || !canEditNow.value) return
  actionError.value = ''
  const before = new Set(allItems.value.map((entry) => entry.id))
  const ok = await applyOp('duplicate', { item_id: item.id, placement })
  if (!ok) return
  const added = allItems.value.find((entry) => !before.has(entry.id))
  if (added) {
    selectedId.value = added.id
    if (activeSheet.value === 'item') {
      editingItemId.value = added.id
      syncItemDraft(added)
    }
  }
  showNotice(placement === 'end' ? '已复制到末尾' : '已复制到后')
}

async function doDuplicate() {
  const item = activeSheet.value === 'item' ? itemSheetItem.value : selectedItem.value
  await duplicateItem('after', item)
}

async function duplicateToEnd() {
  await duplicateItem('end', itemSheetItem.value)
}

function currentActionItem(): WorkbenchItem | null {
  return activeSheet.value === 'item' ? itemSheetItem.value : selectedItem.value
}

async function doDelete() {
  const item = currentActionItem()
  if (!item || !canEditNow.value) return
  actionError.value = ''
  const ok = await applyOp('delete', {
    item_id: item.id,
    mode: deleteMode.value,
    ripple_scope: rippleScope.value,
  })
  if (ok) {
    selectedId.value = null
    if (activeSheet.value === 'item') closeSheet()
  }
}

async function applyItemStartTime() {
  const item = itemSheetItem.value
  if (!item || !canEditNow.value) return
  actionError.value = ''
  const startMs = parseSecondsInput(itemDraft.value.startSec, '起始时间', true)
  if (startMs === null) return
  const ok = await applyOp('move', { item_id: item.id, timeline_start_ms: startMs })
  if (ok) {
    syncItemDraft()
    showNotice('已更新起始时间')
  }
}

async function applyItemTrim() {
  const item = itemSheetItem.value
  if (!item || item.kind !== 'clip' || !canEditNow.value) return
  actionError.value = ''
  const inMs = parseSecondsInput(itemDraft.value.inSec, '源入点', true)
  if (inMs === null) return
  const outMs = parseSecondsInput(itemDraft.value.outSec, '源出点', true)
  if (outMs === null) return
  if (outMs <= inMs) {
    actionError.value = '源出点必须大于源入点'
    return
  }
  const assetDuration = Number(item.asset_duration_ms)
  if (Number.isFinite(assetDuration) && assetDuration > 0) {
    if (inMs >= assetDuration) {
      actionError.value = '源入点必须小于素材时长'
      return
    }
    if (outMs > assetDuration) {
      actionError.value = '源出点不能超过素材时长'
      return
    }
  }
  const origIn = Math.round(item.source_in_ms ?? 0)
  const origOut = Math.round(item.source_out_ms ?? (item.source_in_ms ?? 0) + (item.duration_ms ?? 0))
  const inChanged = inMs !== origIn
  const outChanged = outMs !== origOut
  if (!inChanged && !outChanged) {
    showNotice('源入点/源出点未修改')
    return
  }
  let payload: Record<string, any>
  if (inChanged && outChanged) payload = { item_id: item.id, in_ms: inMs, out_ms: outMs }
  else if (inChanged) payload = { item_id: item.id, in_ms: inMs, edge: 'left' }
  else payload = { item_id: item.id, out_ms: outMs, edge: 'right' }
  const ok = await applyOp('trim', payload)
  if (ok) {
    syncItemDraft()
    showNotice('已更新裁剪入出点')
  }
}

async function applyItemDuration() {
  const item = itemSheetItem.value
  if (!item || (item.kind !== 'text' && item.kind !== 'overlay') || !canEditNow.value) return
  actionError.value = ''
  const durationMs = parseSecondsInput(itemDraft.value.durationSec, '时长', false)
  if (durationMs === null) return
  if (durationMs < 100) {
    actionError.value = '时长至少 0.1 秒（100ms）'
    return
  }
  const ok =
    item.kind === 'text'
      ? await applyOp('update_text', { item_id: item.id, duration_ms: durationMs })
      : await applyOp('update_overlay', { item_id: item.id, duration_ms: durationMs })
  if (ok) {
    syncItemDraft()
    showNotice(item.kind === 'text' ? '已更新文字时长' : '已更新贴纸时长')
  }
}

async function moveItemToTrack() {
  const item = itemSheetItem.value
  if (!item || !canEditNow.value) return
  actionError.value = ''
  const targetId = moveTargetTrackId.value
  if (!targetId || !itemMoveTracks.value.some((track) => track.id === targetId)) {
    actionError.value = '请选择兼容的目标轨道'
    return
  }
  const ok = await applyOp('move', { item_id: item.id, track_id: targetId })
  if (ok) {
    syncItemDraft()
    showNotice('已移动到目标轨道')
  }
}

async function createTrackAndMove() {
  const item = itemSheetItem.value
  if (!item || !canEditNow.value) return
  actionError.value = ''
  const type = newTrackTypeForItem(item)
  const beforeIds = new Set(tracks.value.map((track) => track.id))
  const added = await applyOp('add_track', { type })
  if (!added) return
  const newTrack =
    tracks.value.find((track) => !beforeIds.has(track.id) && track.type === type) ??
    [...tracks.value].reverse().find((track) => !beforeIds.has(track.id)) ??
    null
  if (!newTrack) {
    actionError.value = '已新建轨道，但未能定位新轨道，请刷新后重试'
    return
  }
  const moved = await applyOp('move', { item_id: item.id, track_id: newTrack.id })
  if (moved) {
    syncItemDraft()
    showNotice(`已新建${trackTypeLabel(newTrack.type)}轨道并移动条目`)
  } else {
    const detail = actionError.value || '请检查轨道锁定或冲突'
    actionError.value = `已新建${trackTypeLabel(newTrack.type)}轨道，但移动条目失败：${detail}`
  }
}

const speedEditingItem = computed(() => {
  const id = editingItemId.value
  if (!id) return null
  return allItems.value.find((i) => i.id === id) ?? null
})
const speedSourceDurationMs = computed(() => {
  const item = speedEditingItem.value
  if (!item) return 0
  const outMs = item.source_out_ms ?? item.duration_ms ?? 0
  const inMs = item.source_in_ms ?? 0
  return Math.max(0, outMs - inMs)
})
const speedDraftValue = computed(() => {
  const value = Number(speedDraft.value)
  return Number.isFinite(value) ? clampBaseSpeed(value) : 1
})
const speedActiveCurve = computed<SpeedCurve | null>(() =>
  speedMode.value === 'curve' ? speedCurveDraft.value : null,
)
const speedDraftDurationMs = computed(() =>
  curveDurationMs(speedSourceDurationMs.value, speedDraftValue.value, speedActiveCurve.value),
)
const speedCurveAverage = computed(() =>
  speedCurveDraft.value ? curveArea(speedCurveDraft.value) : 1,
)
const speedCurvePoints = computed<SpeedPoint[]>(() => speedCurveDraft.value?.points ?? [])
const speedSelectedPoint = computed<SpeedPoint | null>(
  () => speedCurvePoints.value[speedPointIndex.value] ?? null,
)
const speedSelectedPointIsEdge = computed(
  () => speedPointIndex.value <= 0 || speedPointIndex.value >= speedCurvePoints.value.length - 1,
)
const speedSelectedPointIsLast = computed(
  () => speedPointIndex.value === speedCurvePoints.value.length - 1,
)
const speedRealtimeHint = computed(() => realtimeSpeedHint(speedDraftValue.value, speedActiveCurve.value))
const speedEasingOptions = Object.entries(SPEED_EASING_LABELS) as [SpeedEasing, string][]

const ENV_CHART_WIDTH = 300
const ENV_CHART_HEIGHT = 104
const ENV_CHART_PAD_X = 10
const ENV_CHART_PAD_Y = 10
const audioSheetItem = computed<WorkbenchItem | null>(() => {
  const id = editingItemId.value
  if (id) {
    const hit = allItems.value.find((item) => item.id === id)
    if (hit) return hit
  }
  return selectedItem.value
})
const audioIsAudioTrack = computed(() => audioSheetItem.value?.track_type === 'audio')
const audioEnvelopeDuration = computed(() => Math.max(1, Math.round(audioSheetItem.value?.duration_ms ?? 0)))
const envelopeChartDots = computed(() => {
  const duration = audioEnvelopeDuration.value
  const innerW = ENV_CHART_WIDTH - ENV_CHART_PAD_X * 2
  const innerH = ENV_CHART_HEIGHT - ENV_CHART_PAD_Y * 2
  return [...envelopeDraft.value]
    .sort((left, right) => left.at_ms - right.at_ms)
    .map((point) => ({
      x: ENV_CHART_PAD_X + Math.min(1, Math.max(0, point.at_ms / duration)) * innerW,
      y: ENV_CHART_PAD_Y + (Math.min(60, Math.max(0, -point.gain_db)) / 60) * innerH,
    }))
})
const envelopeChartPath = computed(() =>
  envelopeChartDots.value
    .map((dot, index) => (index === 0 ? 'M' : 'L') + dot.x.toFixed(1) + ' ' + dot.y.toFixed(1))
    .join(' '),
)
const envelopeChartGuides = computed(() =>
  [0, -20, -40, -60].map((db) => ({
    db,
    y: ENV_CHART_PAD_Y + (-db / 60) * (ENV_CHART_HEIGHT - ENV_CHART_PAD_Y * 2),
  })),
)

const SPEED_CHART_WIDTH = 300
const SPEED_CHART_HEIGHT = 140
const SPEED_CHART_PAD_X = 18
const SPEED_CHART_PAD_Y = 16
const SPEED_CHART_MAX = 10

function speedChartX(at: number): number {
  return SPEED_CHART_PAD_X + at * (SPEED_CHART_WIDTH - SPEED_CHART_PAD_X * 2)
}
function speedChartY(speed: number): number {
  const clamped = Math.min(SPEED_CHART_MAX, Math.max(SPEED_MIN, speed))
  const ratio = Math.log(clamped / SPEED_MIN) / Math.log(SPEED_CHART_MAX / SPEED_MIN)
  return SPEED_CHART_PAD_Y + (1 - ratio) * (SPEED_CHART_HEIGHT - SPEED_CHART_PAD_Y * 2)
}
function speedAtFromChartX(x: number): number {
  return Math.min(1, Math.max(0, (x - SPEED_CHART_PAD_X) / (SPEED_CHART_WIDTH - SPEED_CHART_PAD_X * 2)))
}
function speedFromChartY(y: number): number {
  const ratio = 1 - (y - SPEED_CHART_PAD_Y) / (SPEED_CHART_HEIGHT - SPEED_CHART_PAD_Y * 2)
  return clampPointSpeed(SPEED_MIN * (SPEED_CHART_MAX / SPEED_MIN) ** ratio)
}
const speedRateLabels = computed(() =>
  [8, 4, 2, 1, 0.5, 0.25, 0.1].map((speed) => ({ speed, y: speedChartY(speed) })),
)
const speedChartPath = computed(() => {
  if (!speedCurveDraft.value) return ''
  const samples: string[] = []
  for (let index = 0; index <= 80; index += 1) {
    const at = index / 80
    const x = speedChartX(at)
    const y = speedChartY(speedAt(speedCurveDraft.value, at))
    samples.push(`${index === 0 ? 'M' : 'L'}${x.toFixed(2)},${y.toFixed(2)}`)
  }
  return samples.join(' ')
})

function openSpeed(item: WorkbenchItem | null) {
  if (!item) return
  editingItemId.value = item.id
  speedDraft.value = clampBaseSpeed(item.speed ?? 1)
  const curve = cloneCurve(item.speed_curve ?? null)
  speedCurveDraft.value = curve
  speedMode.value = curve ? 'curve' : 'uniform'
  speedPointIndex.value = 0
  speedDragIndex = null
  openSheet('speed')
}

function setSpeedMode(mode: 'uniform' | 'curve') {
  if (!canEditNow.value) return
  if (mode === 'curve' && !speedCurveDraft.value) speedCurveDraft.value = defaultSpeedCurve()
  speedMode.value = mode
  if (mode === 'curve') {
    const count = speedCurveDraft.value?.points.length ?? 0
    if (speedPointIndex.value >= count) speedPointIndex.value = Math.max(0, count - 1)
  }
}

function setSpeedPreset(preset: SpeedPreset) {
  if (!canEditNow.value) return
  speedCurveDraft.value = cloneCurve(preset.curve) || defaultSpeedCurve()
  speedMode.value = 'curve'
  speedPointIndex.value = 0
}

function resetSpeedCurve() {
  if (!canEditNow.value) return
  speedCurveDraft.value = defaultSpeedCurve()
  speedMode.value = 'curve'
  speedPointIndex.value = 0
}

function isSpeedPresetActive(preset: SpeedPreset): boolean {
  const current = speedCurveDraft.value
  if (!current || current.points.length !== preset.curve.points.length) return false
  return current.points.every((point, index) => {
    const other = preset.curve.points[index]
    return (
      Math.abs(point.at - other.at) < 1e-4 &&
      Math.abs(point.speed - other.speed) < 1e-3 &&
      point.easing === other.easing
    )
  })
}

function updateSpeedCurvePoint(index: number, patch: Partial<SpeedPoint>) {
  const curve = speedCurveDraft.value
  if (!curve || index < 0 || index >= curve.points.length) return
  speedCurveDraft.value = {
    ...curve,
    points: curve.points.map((point, pointIndex) =>
      pointIndex === index ? { ...point, ...patch } : { ...point },
    ),
  }
}

function setSelectedPointSpeed(value: number) {
  if (!Number.isFinite(value)) return
  updateSpeedCurvePoint(speedPointIndex.value, { speed: clampPointSpeed(value) })
}

function setSelectedPointAtPct(value: number) {
  const curve = speedCurveDraft.value
  const index = speedPointIndex.value
  if (!curve || !Number.isFinite(value) || index <= 0 || index >= curve.points.length - 1) return
  const previous = curve.points[index - 1]?.at ?? 0
  const next = curve.points[index + 1]?.at ?? 1
  const at = Math.min(next - 0.01, Math.max(previous + 0.01, Math.min(0.98, Math.max(0.02, value / 100))))
  updateSpeedCurvePoint(index, { at: Number(at.toFixed(4)) })
}

function setSelectedPointEasing(easing: SpeedEasing) {
  if (speedSelectedPointIsLast.value) return
  updateSpeedCurvePoint(speedPointIndex.value, { easing })
}

function addSpeedPointAt(at: number, speedOverride?: number) {
  if (!canEditNow.value) return
  const curve = cloneCurve(speedCurveDraft.value) || defaultSpeedCurve()
  if (curve.points.length >= SPEED_MAX_POINTS_UI) return
  const clampedAt = Math.min(0.98, Math.max(0.02, at))
  const next = addCurvePoint(curve, clampedAt)
  const points = next.points.map((point) => ({ ...point })).sort((a, b) => a.at - b.at)
  let index = points.findIndex((point) => Math.abs(point.at - clampedAt) < 0.015)
  if (index < 0) {
    index = points.reduce(
      (best, point, pointIndex) =>
        Math.abs(point.at - clampedAt) < Math.abs(points[best].at - clampedAt) ? pointIndex : best,
      0,
    )
  }
  if (speedOverride !== undefined) points[index] = { ...points[index], speed: clampPointSpeed(speedOverride) }
  speedCurveDraft.value = { ...next, points }
  speedMode.value = 'curve'
  speedPointIndex.value = index
}

function addSpeedPoint() {
  const curve = cloneCurve(speedCurveDraft.value) || defaultSpeedCurve()
  if (curve.points.length >= SPEED_MAX_POINTS_UI) return
  const sorted = [...curve.points].sort((a, b) => a.at - b.at)
  let bestAt = 0.5
  let bestGap = -1
  for (let index = 0; index < sorted.length - 1; index += 1) {
    const gap = sorted[index + 1].at - sorted[index].at
    if (gap > bestGap) {
      bestGap = gap
      bestAt = (sorted[index].at + sorted[index + 1].at) / 2
    }
  }
  if (bestGap < 0.02) return
  addSpeedPointAt(bestAt)
}

function removeSpeedPoint() {
  const curve = cloneCurve(speedCurveDraft.value)
  if (!curve) return
  const next = removeCurvePoint(curve, speedPointIndex.value)
  if (next === curve) return
  speedCurveDraft.value = next
  speedPointIndex.value = Math.max(0, Math.min(speedPointIndex.value - 1, next.points.length - 1))
}

function beginSpeedPointDrag(index: number, event: PointerEvent) {
  if (!canEditNow.value) return
  event.stopPropagation()
  event.preventDefault()
  speedPointIndex.value = index
  speedDragIndex = index
  const svg = (event.currentTarget as SVGElement).ownerSVGElement
  try {
    svg?.setPointerCapture?.(event.pointerId)
  } catch {
    // ignore
  }
}

function onSpeedChartPointerMove(event: PointerEvent) {
  if (speedDragIndex === null || !speedCurveDraft.value || !canEditNow.value) return
  const svg = event.currentTarget as SVGSVGElement | null
  if (!svg) return
  const bounds = svg.getBoundingClientRect()
  if (bounds.width <= 0 || bounds.height <= 0) return
  const x = ((event.clientX - bounds.left) / bounds.width) * SPEED_CHART_WIDTH
  const y = ((event.clientY - bounds.top) / bounds.height) * SPEED_CHART_HEIGHT
  const index = speedDragIndex
  const curve = speedCurveDraft.value
  const point = curve.points[index]
  if (!point) return
  let at = speedAtFromChartX(x)
  if (index === 0) at = 0
  else if (index === curve.points.length - 1) at = 1
  else {
    const previous = curve.points[index - 1]?.at ?? 0
    const next = curve.points[index + 1]?.at ?? 1
    at = Math.min(next - 0.01, Math.max(previous + 0.01, at))
  }
  updateSpeedCurvePoint(index, {
    at: Number(at.toFixed(4)),
    speed: clampPointSpeed(speedFromChartY(y)),
  })
}

function endSpeedPointDrag() {
  speedDragIndex = null
}

function onSpeedChartDoubleClick(event: MouseEvent) {
  if (!canEditNow.value) return
  const svg = event.currentTarget as SVGSVGElement | null
  if (!svg) return
  const bounds = svg.getBoundingClientRect()
  if (bounds.width <= 0 || bounds.height <= 0) return
  const x = ((event.clientX - bounds.left) / bounds.width) * SPEED_CHART_WIDTH
  const y = ((event.clientY - bounds.top) / bounds.height) * SPEED_CHART_HEIGHT
  addSpeedPointAt(speedAtFromChartX(x), speedFromChartY(y))
}

function clampAudioValue(value: number, minimum: number, maximum: number): number {
  return Math.min(maximum, Math.max(minimum, value))
}

function audioDbForVolume(volume: number, muted: boolean): number {
  if (muted || !Number.isFinite(volume) || volume <= 0.0001) return -60
  return Math.round(clampAudioValue(20 * Math.log10(volume), -60, 0) * 10) / 10
}

function defaultEnvelopeDraft(): AudioEnvelopePoint[] {
  const duration = audioEnvelopeDuration.value
  const db = audioDbForVolume(Number(volumeDraft.value) / 100, mutedDraft.value)
  return [
    { at_ms: 0, gain_db: db, easing: 'linear' },
    { at_ms: duration, gain_db: db, easing: 'linear' },
  ]
}

/** Returns envelope points only when they are user automation rather than the P5 constant mirror. */
function customEnvelopePoints(item: WorkbenchItem): AudioEnvelopePoint[] | null {
  const env = item.audio_envelope
  if (!Array.isArray(env) || env.length < 2) return null
  if (env.length === 2 && isConstantEnvelope(env, item.volume ?? 1, !!item.muted)) return null
  return env
}

function itemHasAudioGain(item: WorkbenchItem): boolean {
  return Math.abs(Number(item.audio_gain_db ?? 0)) > 0.05
}

function openVolume(item: WorkbenchItem | null) {
  if (!item) return
  editingItemId.value = item.id
  volumeDraft.value = Math.round((item.volume ?? 1) * 100)
  mutedDraft.value = !!item.muted
  fadeInDraft.value = Math.max(0, Math.round(Number(item.fade_in_ms ?? 0)))
  fadeOutDraft.value = Math.max(0, Math.round(Number(item.fade_out_ms ?? 0)))
  const rawGain = Number(item.audio_gain_db ?? 0)
  audioGainDraft.value = Number.isFinite(rawGain)
    ? Math.round(clampAudioValue(rawGain, -60, 0) * 10) / 10
    : 0
  const rawEnv = Array.isArray(item.audio_envelope)
    ? item.audio_envelope
        .map((point) => ({
          ...point,
          at_ms: Math.max(0, Math.round(Number(point.at_ms) || 0)),
          gain_db: Math.round(clampAudioValue(Number(point.gain_db) || 0, -60, 0) * 10) / 10,
          easing: point.easing || 'linear',
        }))
        .sort((left, right) => left.at_ms - right.at_ms)
    : []
  const custom = rawEnv.length >= 2 && !(rawEnv.length === 2 && isConstantEnvelope(rawEnv, item.volume ?? 1, !!item.muted))
  envelopeEnabledDraft.value = custom
  envelopeDraft.value = rawEnv.length >= 2 ? rawEnv : defaultEnvelopeDraft()
  envelopeError.value = ''
  duckDbDraft.value = -12
  duckAttackDraft.value = 200
  duckReleaseDraft.value = 400
  duckWarning.value = ''
  actionError.value = ''
  openSheet('volume')
}

function onEnvelopeToggle(event: Event) {
  const checked = !!(event.target as HTMLInputElement | null)?.checked
  envelopeEnabledDraft.value = checked
  envelopeError.value = ''
  if (checked && envelopeDraft.value.length < 2) envelopeDraft.value = defaultEnvelopeDraft()
}

function resetEnvelopeFlat() {
  envelopeDraft.value = defaultEnvelopeDraft()
  envelopeError.value = ''
}

function addEnvelopePointAtPlayhead() {
  if (envelopeDraft.value.length >= 64) {
    envelopeError.value = '包络点最多 64 个'
    return
  }
  const duration = audioEnvelopeDuration.value
  const item = audioSheetItem.value
  const desired = clampAudioValue(
    Math.round(currentMs.value - (item?.timeline_start_ms ?? 0)),
    0,
    duration,
  )
  const used = new Set(envelopeDraft.value.map((point) => point.at_ms))
  let free: number | null = used.has(desired) ? null : desired
  if (free === null) {
    for (let delta = 1; delta <= duration; delta += 1) {
      if (desired + delta <= duration && !used.has(desired + delta)) {
        free = desired + delta
        break
      }
      if (desired - delta >= 0 && !used.has(desired - delta)) {
        free = desired - delta
        break
      }
    }
  }
  if (free === null) {
    envelopeError.value = '没有可用的时间点'
    return
  }
  const next = [...envelopeDraft.value, { at_ms: free, gain_db: 0, easing: 'linear' }]
  next.sort((left, right) => left.at_ms - right.at_ms)
  envelopeDraft.value = next
  envelopeError.value = ''
}

function onEnvelopeGainInput(index: number, event: Event) {
  const point = envelopeDraft.value[index]
  if (!point) return
  const value = Math.round(clampAudioValue(readRangeNumber(event), -60, 0) * 10) / 10
  const next = envelopeDraft.value.map((entry, i) => (i === index ? { ...entry, gain_db: value } : entry))
  envelopeDraft.value = next
  envelopeError.value = ''
}

function onEnvelopeAtChange(index: number, event: Event) {
  const point = envelopeDraft.value[index]
  const input = event.target as HTMLInputElement | null
  if (!point) return
  const duration = audioEnvelopeDuration.value
  const raw = Number(input?.value)
  const at = Math.round(clampAudioValue(Number.isFinite(raw) ? raw : point.at_ms, 0, duration))
  if (envelopeDraft.value.some((entry, i) => i !== index && entry.at_ms === at)) {
    if (input) input.value = String(point.at_ms)
    envelopeError.value = '包络点时间不能重复'
    return
  }
  const next = envelopeDraft.value.map((entry, i) => (i === index ? { ...entry, at_ms: at } : entry))
  next.sort((left, right) => left.at_ms - right.at_ms)
  envelopeDraft.value = next
  envelopeError.value = ''
}

function onEnvelopeEasingChange(index: number, event: Event) {
  const value = (event.target as HTMLSelectElement | null)?.value || 'linear'
  envelopeDraft.value = envelopeDraft.value.map((entry, i) =>
    i === index ? { ...entry, easing: value } : entry,
  )
  envelopeError.value = ''
}

function removeEnvelopePoint(index: number) {
  if (envelopeDraft.value.length <= 2) {
    envelopeError.value = '至少保留两个包络点'
    return
  }
  envelopeDraft.value = envelopeDraft.value.filter((_, i) => i !== index)
  envelopeError.value = ''
}

async function applyDuckingToDraft() {
  const item = audioSheetItem.value
  if (!item || !audioIsAudioTrack.value || duckingBusy.value) return
  duckingBusy.value = true
  envelopeError.value = ''
  duckWarning.value = ''
  try {
    const query = wb.value?.draft_id ? '?draft_id=' + encodeURIComponent(wb.value.draft_id) : ''
    const data = await apiGet<SpeechIntervalsResponse>(
      '/projects/' + encodeURIComponent(projectId.value) + '/workbench/speech-intervals' + query,
    )
    const result = buildDuckingEnvelope(
      data.intervals || [],
      item.timeline_start_ms,
      item.duration_ms,
      {
        gainDb: Number(duckDbDraft.value) || -12,
        attackMs: Number(duckAttackDraft.value),
        releaseMs: Number(duckReleaseDraft.value),
      },
    )
    if (!result.envelope.length) {
      envelopeError.value = result.warning || '当前音频片段范围内没有对白区间'
      return
    }
    const validation = validateEnvelopePoints(result.envelope, item.duration_ms)
    if (validation) {
      envelopeError.value = validation
      return
    }
    envelopeEnabledDraft.value = true
    envelopeDraft.value = result.envelope.map((point) => ({ ...point }))
    duckWarning.value = [result.warning, ...(data.warnings || [])].filter(Boolean).join('；')
    showNotice('已生成 ' + result.envelope.length + ' 个包络点，点「应用音频」生效')
  } catch (error) {
    envelopeError.value = extractErrorMessage(error) || '读取对白区间失败'
  } finally {
    duckingBusy.value = false
  }
}

async function applySpeed() {
  const id = editingItemId.value
  if (!id) return
  const speed = clampBaseSpeed(Number(speedDraft.value) || 1)
  let curvePayload: SpeedCurve | null = null
  if (speedMode.value === 'curve') {
    const baseCurve = cloneCurve(speedCurveDraft.value) || defaultSpeedCurve()
    const points = baseCurve.points
      .map((point) => ({
        ...point,
        at: Number.isFinite(Number(point.at)) ? Number(point.at) : 0,
        speed: Number.isFinite(Number(point.speed))
          ? Math.min(10, Math.max(0.1, Number(point.speed)))
          : 1,
        easing: point.easing || 'linear',
      }))
      .sort((a, b) => a.at - b.at)
    if (points.length < 2) {
      actionError.value = '速度曲线至少需要两个控制点'
      return
    }
    points[0] = { ...points[0], at: 0 }
    points[points.length - 1] = { ...points[points.length - 1], at: 1 }
    for (let index = 1; index < points.length; index += 1) {
      if (points[index].at <= points[index - 1].at) {
        points[index] = {
          ...points[index],
          at: Math.min(1, Number((points[index - 1].at + 0.01).toFixed(4))),
        }
      }
    }
    if (points[points.length - 1].at !== 1) {
      points[points.length - 1] = { ...points[points.length - 1], at: 1 }
    }
    curvePayload = { ...baseCurve, points }
  }
  const ok = await applyOp('speed', { item_id: id, speed, speed_curve: curvePayload })
  if (ok) {
    closeSheet()
    showNotice(curvePayload ? '已应用变速曲线' : '已应用变速')
  }
}

async function applyVolume() {
  const item = audioSheetItem.value
  const id = editingItemId.value || item?.id || ''
  if (!id || !item) return
  const isAudioTrack = item.track_type === 'audio'
  const duration = Math.max(1, Math.round(item.duration_ms))
  const volume = clampAudioValue(Math.round(Number(volumeDraft.value) || 0), 0, 100) / 100
  const gainDb = Math.round(
    clampAudioValue(Number.isFinite(Number(audioGainDraft.value)) ? Number(audioGainDraft.value) : 0, -60, 0) * 10,
  ) / 10
  actionError.value = ''
  envelopeError.value = ''
  const payload: Record<string, any> = {
    item_id: id,
    volume: isAudioTrack && envelopeEnabledDraft.value ? 1 : volume,
    muted: mutedDraft.value,
    audio_gain_db: Math.abs(gainDb) < 0.05 ? null : gainDb,
  }
  if (isAudioTrack) {
    const fadeIn = Math.max(0, Math.round(Number(fadeInDraft.value) || 0))
    const fadeOut = Math.max(0, Math.round(Number(fadeOutDraft.value) || 0))
    if (fadeIn + fadeOut > duration) {
      actionError.value = '淡入和淡出总时长不能超过片段时长'
      return
    }
    payload.fade_in_ms = fadeIn
    payload.fade_out_ms = fadeOut
    if (envelopeEnabledDraft.value) {
      const points = envelopeDraft.value
        .map((point) => ({
          ...point,
          at_ms: Math.round(Number(point.at_ms) || 0),
          gain_db: Math.round(clampAudioValue(Number(point.gain_db) || 0, -60, 0) * 10) / 10,
          easing: point.easing || 'linear',
        }))
        .sort((left, right) => left.at_ms - right.at_ms)
      const validation = validateEnvelopePoints(points, duration)
      if (validation) {
        envelopeError.value = validation
        return
      }
      payload.audio_envelope = points
    } else {
      payload.audio_envelope = null
    }
  }
  const ok = await applyOp('audio', payload)
  if (ok) {
    closeSheet()
    showNotice(isAudioTrack ? '已应用音频增强' : '已应用音量')
  }
}

// --- filters -----------------------------------------------------------------------------

function syncFilterDraft(item: WorkbenchItem | null = selectedItem.value) {
  const next: Record<string, Record<string, number>> = {}
  const effects = item?.effects ?? []
  for (const effect of effects) {
    if (!effect || typeof effect.type !== 'string') continue
    const spec = filterSpecOf(effect.type)
    if (!spec) continue
    const values: Record<string, number> = {}
    for (const param of spec.params) {
      const current = effect.params?.[param.name]
      values[param.name] = typeof current === 'number' && Number.isFinite(current) ? current : param.default
    }
    next[effect.id] = values
  }
  filterDraft.value = next
}

function filterParamValue(effect: WorkbenchEffect, param: FilterParamSpec): number {
  const draft = filterDraft.value[effect.id]?.[param.name]
  if (typeof draft === 'number' && Number.isFinite(draft)) return draft
  const current = effect.params?.[param.name]
  if (typeof current === 'number' && Number.isFinite(current)) return current
  return param.default
}

function filterLabel(type: string): string {
  return filterSpecOf(type)?.label || type
}

function filterParamsOf(type: string): FilterParamSpec[] {
  return filterSpecOf(type)?.params ?? []
}

function filterStep(param: FilterParamSpec): number {
  return param.name === 'temperature' ? 1 : 0.05
}

function formatFilterValue(value: number): string {
  if (Math.abs(value) >= 10) return String(Math.round(value))
  return (Math.round(value * 100) / 100).toFixed(2)
}

function setFilterDraft(effectId: string, name: string, value: number) {
  const previous = filterDraft.value[effectId] || {}
  filterDraft.value = { ...filterDraft.value, [effectId]: { ...previous, [name]: value } }
}

function readRangeNumber(event: Event): number {
  const target = event.target as HTMLInputElement | null
  return Number(target?.value ?? 0)
}

function onFilterInput(effect: WorkbenchEffect, param: FilterParamSpec, event: Event) {
  setFilterDraft(effect.id, param.name, readRangeNumber(event))
}

async function onFilterChange(effect: WorkbenchEffect, param: FilterParamSpec, event: Event) {
  const item = selectedItem.value
  if (!item || item.kind !== 'clip') return
  const value = Math.max(param.min, Math.min(param.max, readRangeNumber(event)))
  setFilterDraft(effect.id, param.name, value)
  await applyOp('filter_update', { item_id: item.id, effect_id: effect.id, params: { [param.name]: value } })
}

function onFilterToggle(effect: WorkbenchEffect, event: Event) {
  const target = event.target as HTMLInputElement | null
  void toggleFilter(effect, !!target?.checked)
}

function openFilterSheet(item: WorkbenchItem | null) {
  if (!item || item.kind !== 'clip' || item.track_type !== 'video') return
  editingItemId.value = item.id
  syncFilterDraft(item)
  openSheet('filter')
}

async function addFilter(type: string) {
  const item = selectedItem.value
  if (!item || item.kind !== 'clip') return
  const ok = await applyOp('filter_add', { item_id: item.id, type })
  if (ok && activeSheet.value === 'filter') syncFilterDraft()
}

async function toggleFilter(effect: WorkbenchEffect, enabled: boolean) {
  const item = selectedItem.value
  if (!item || item.kind !== 'clip') return
  await applyOp('filter_update', { item_id: item.id, effect_id: effect.id, enabled })
}

async function removeFilter(effect: WorkbenchEffect) {
  const item = selectedItem.value
  if (!item || item.kind !== 'clip') return
  await applyOp('filter_remove', { item_id: item.id, effect_id: effect.id })
  if (activeSheet.value === 'filter') syncFilterDraft()
}

const textAlignOptions = [
  { value: 'left', label: '左对齐' },
  { value: 'center', label: '居中' },
  { value: 'right', label: '右对齐' },
] as const
const textAnchorOptions = [
  { value: 'left', label: '左' },
  { value: 'center', label: '中' },
  { value: 'right', label: '右' },
] as const
const textWeightOptions = [
  { value: 300, label: '细' },
  { value: 400, label: '常规' },
  { value: 600, label: '半粗' },
  { value: 700, label: '粗' },
  { value: 800, label: '特粗' },
] as const

function safeEditorColor(value: unknown, fallback: string): string {
  return typeof value === 'string' && /^#[0-9a-fA-F]{6}$/.test(value) ? value : fallback
}

function clampStyleNumber(value: unknown, fallback: number, min: number, max: number): number {
  const parsed = typeof value === 'number' ? value : Number(value)
  if (!Number.isFinite(parsed)) return fallback
  return Math.max(min, Math.min(max, parsed))
}

function mergeStyleDeep(base: Record<string, any>, patch: Record<string, any>): Record<string, any> {
  const out: Record<string, any> = { ...(base || {}) }
  for (const [key, value] of Object.entries(patch || {})) {
    const existing = out[key]
    if (
      value &&
      typeof value === 'object' &&
      !Array.isArray(value) &&
      existing &&
      typeof existing === 'object' &&
      !Array.isArray(existing)
    ) {
      out[key] = mergeStyleDeep(existing, value)
    } else {
      out[key] = value
    }
  }
  return out
}

function defaultTextStyleDraft(): TextStyleDraft {
  return draftFromStyle({}, 'subtitle')
}

function draftFromStyle(style: Record<string, any> | undefined, role: string): TextStyleDraft {
  const s = style || {}
  const font = s.font || {}
  const fill = s.fill || {}
  const stroke = s.stroke || {}
  const shadow = s.shadow || {}
  const background = s.background || {}
  const position = s.position || {}
  const safeArea = s.safe_area || {}
  const alignment = ['left', 'center', 'right'].includes(String(s.alignment)) ? String(s.alignment) : 'center'
  const anchor = ['left', 'center', 'right'].includes(String(position.anchor)) ? String(position.anchor) : 'center'
  const defaultY = role === 'title' ? 15 : role === 'subtitle' ? 82 : 50
  return {
    font_family: typeof font.family === 'string' && font.family.trim() ? font.family : 'Noto Sans SC',
    font_asset_id: typeof font.asset_id === 'string' && /^fnt_[a-f0-9]{12}$/.test(font.asset_id) ? font.asset_id : null,
    font_size: clampStyleNumber(font.size_px, 54, 1, 400),
    font_weight: Math.round(clampStyleNumber(font.weight, 600, 100, 900)),
    font_italic: !!font.italic,
    fill_color: safeEditorColor(fill.color, '#FFFFFF'),
    fill_opacity_pct: Math.round(clampStyleNumber(fill.opacity, 1, 0, 1) * 100),
    stroke_color: safeEditorColor(stroke.color, '#000000'),
    stroke_width: Math.round(clampStyleNumber(stroke.width_px, 4, 0, 40)),
    stroke_opacity_pct: Math.round(clampStyleNumber(stroke.opacity, 0.9, 0, 1) * 100),
    shadow_color: safeEditorColor(shadow.color, '#000000'),
    shadow_opacity_pct: Math.round(clampStyleNumber(shadow.opacity, 0, 0, 1) * 100),
    shadow_blur: clampStyleNumber(shadow.blur_px, 6, 0, 64),
    shadow_offset_x: clampStyleNumber(shadow.offset_x_px, 0, -64, 64),
    shadow_offset_y: clampStyleNumber(shadow.offset_y_px, 2, -64, 64),
    bg_color: safeEditorColor(background.color, '#000000'),
    bg_opacity_pct: Math.round(clampStyleNumber(background.opacity, 0, 0, 1) * 100),
    bg_padding: Math.round(clampStyleNumber(background.padding_px, 0, 0, 80)),
    alignment: alignment as 'left' | 'center' | 'right',
    anchor: anchor as 'left' | 'center' | 'right',
    line_height: clampStyleNumber(s.line_height, 1.25, 0.8, 2.5),
    max_chars_per_line: Math.round(clampStyleNumber(s.max_chars_per_line, 18, 1, 100)),
    safe_width_pct: clampStyleNumber(safeArea.width_pct, 90, 50, 100),
    safe_height_pct: clampStyleNumber(safeArea.height_pct, 90, 10, 100),
    x_pct: clampStyleNumber(position.x_pct, 50, 0, 100),
    y_pct: clampStyleNumber(position.y_pct, defaultY, 0, 100),
  }
}

function draftToStylePatch(draft: TextStyleDraft): Record<string, any> {
  return {
    font: {
      family: draft.font_family || 'Noto Sans SC',
      asset_id: draft.font_asset_id || null,
      size_px: Math.round(clampStyleNumber(draft.font_size, 54, 8, 400)),
      weight: Math.round(clampStyleNumber(draft.font_weight, 600, 100, 900)),
      italic: !!draft.font_italic,
    },
    fill: {
      color: safeEditorColor(draft.fill_color, '#FFFFFF'),
      opacity: clampStyleNumber(draft.fill_opacity_pct, 100, 0, 100) / 100,
    },
    stroke: {
      color: safeEditorColor(draft.stroke_color, '#000000'),
      width_px: Math.round(clampStyleNumber(draft.stroke_width, 4, 0, 40)),
      opacity: clampStyleNumber(draft.stroke_opacity_pct, 90, 0, 100) / 100,
    },
    shadow: {
      color: safeEditorColor(draft.shadow_color, '#000000'),
      opacity: clampStyleNumber(draft.shadow_opacity_pct, 0, 0, 100) / 100,
      blur_px: clampStyleNumber(draft.shadow_blur, 6, 0, 64),
      offset_x_px: clampStyleNumber(draft.shadow_offset_x, 0, -64, 64),
      offset_y_px: clampStyleNumber(draft.shadow_offset_y, 2, -64, 64),
    },
    background: {
      color: safeEditorColor(draft.bg_color, '#000000'),
      opacity: clampStyleNumber(draft.bg_opacity_pct, 0, 0, 100) / 100,
      padding_px: Math.round(clampStyleNumber(draft.bg_padding, 0, 0, 80)),
    },
    position: {
      anchor: draft.anchor,
      x_pct: clampStyleNumber(draft.x_pct, 50, 0, 100),
      y_pct: clampStyleNumber(draft.y_pct, 82, 0, 100),
    },
    alignment: draft.alignment,
    line_height: clampStyleNumber(draft.line_height, 1.25, 0.8, 2.5),
    max_chars_per_line: Math.round(clampStyleNumber(draft.max_chars_per_line, 18, 1, 100)),
    safe_area: {
      width_pct: clampStyleNumber(draft.safe_width_pct, 90, 50, 100),
      height_pct: clampStyleNumber(draft.safe_height_pct, 90, 10, 100),
    },
  }
}

function openTextStyle(item: WorkbenchItem | null) {
  if (!item || item.kind !== 'text') return
  editingItemId.value = item.id
  textStyleEdit.value = {
    itemId: item.id,
    presetId: null,
    draft: draftFromStyle(item.style, item.role || 'subtitle'),
  }
  openSheet('text-style')
}

function selectTextStylePreset(spec: TextStylePreset) {
  const item = selectedItem.value
  if (!item || item.kind !== 'text') return
  const merged = mergeStyleDeep(item.style || {}, spec.style || {})
  textStyleEdit.value = {
    itemId: item.id,
    presetId: spec.id,
    draft: draftFromStyle(merged, item.role || 'subtitle'),
  }
}

async function applyTextStyle() {
  const item = selectedItem.value
  if (!item || item.kind !== 'text' || textStyleEdit.value.itemId !== item.id) return
  const patch = draftToStylePatch(textStyleEdit.value.draft)
  const ok = await applyOp('update_text', { item_id: item.id, text_style: patch })
  if (!ok) return
  const updated = selectedItem.value
  if (updated && updated.id === item.id) {
    textStyleEdit.value.draft = draftFromStyle(updated.style, updated.role || 'subtitle')
  }
  showNotice('已应用文字样式')
}

function openTextEdit(item: WorkbenchItem | null) {
  if (!item) return
  editingItemId.value = item.id
  textEdit.value = {
    itemId: item.id,
    content: item.content || '',
    startSec: Number((item.timeline_start_ms / 1000).toFixed(2)),
    endSec: Number(((item.timeline_start_ms + item.duration_ms) / 1000).toFixed(2)),
  }
  openSheet('text')
}

async function saveTextEdit() {
  const id = textEdit.value.itemId
  if (!id) return
  const content = textEdit.value.content.trim()
  if (!content) {
    actionError.value = '文字内容不能为空'
    return
  }
  const startMs = Math.max(0, Math.round(Number(textEdit.value.startSec) * 1000))
  const endMs = Math.round(Number(textEdit.value.endSec) * 1000)
  if (!Number.isFinite(startMs) || !Number.isFinite(endMs) || endMs <= startMs) {
    actionError.value = '结束时间必须大于开始时间'
    return
  }
  const ok = await applyOp('update_text', { item_id: id, content, start_ms: startMs, duration_ms: endMs - startMs })
  if (ok) closeSheet()
}

function findFreeTextStart(preferred: number): number {
  const dur = 2500
  let start = Math.max(0, Math.round(preferred))
  const items = textItems.value
  for (let guard = 0; guard < 40; guard++) {
    const hit = items.find(
      (it) => it.kind === 'text' && start < it.timeline_start_ms + it.duration_ms && start + dur > it.timeline_start_ms,
    )
    if (!hit) return start
    start = hit.timeline_start_ms + hit.duration_ms
  }
  return start
}

async function addTextQuick() {
  if (!canEditNow.value) return
  const before = new Set(allItems.value.map((i) => i.id))
  const start = findFreeTextStart(currentMs.value)
  const ok = await applyOp('add_text', { content: '点击编辑文字', start_ms: start, duration_ms: 2500 })
  if (ok) {
    const added = allItems.value.find((i) => !before.has(i.id))
    if (added) {
      selectedId.value = added.id
      void nextTick(() => openTextEdit(added))
    }
  }
}

// --- overlays (P10 stickers) --------------------------------------------------------------

const overlayEditingItem = computed<WorkbenchItem | null>(() => {
  const id = editingItemId.value || selectedItem.value?.id || ''
  if (!id) return null
  return allItems.value.find((item) => item.id === id) ?? null
})

function overlayFitLabel(value?: string): string {
  return overlayFitOptions.value.find((opt) => opt.value === (value || 'contain'))?.label || value || '完整放入'
}

function overlayBlendLabel(value?: string): string {
  return overlayBlendOptions.value.find((opt) => opt.value === (value || 'normal'))?.label || value || '正常'
}

function openStickerSheet() {
  if (!canEditNow.value) return
  openSheet('sticker')
}

function findFreeOverlayStart(preferred: number, duration: number): number {
  let start = Math.max(0, Math.round(preferred))
  const items = tracks.value.filter((t) => t.type === 'overlay').flatMap((t) => t.items)
  for (let guard = 0; guard < 40; guard += 1) {
    const hit = items.find(
      (it) => it.kind === 'overlay' && it.enabled !== false && start < it.timeline_start_ms + it.duration_ms && start + duration > it.timeline_start_ms,
    )
    if (!hit) return start
    start = hit.timeline_start_ms + hit.duration_ms
  }
  return start
}

async function addStickerAsset(asset: WorkbenchAsset) {
  if (!canEditNow.value) return
  actionError.value = ''
  const before = new Set(allItems.value.map((item) => item.id))
  const duration = overlayDefaultDurationMs.value
  const start = findFreeOverlayStart(currentMs.value, duration)
  const ok = await applyOp('add_overlay', {
    asset_id: asset.asset_id,
    start_ms: start,
    duration_ms: duration,
    fit: 'contain',
    blend_mode: 'normal',
  })
  if (!ok) return
  const added = allItems.value.find((item) => !before.has(item.id) && item.kind === 'overlay')
  if (added) selectedId.value = added.id
  closeSheet()
  showNotice('已添加贴纸')
}

function syncOverlayDraft(item: WorkbenchItem | null) {
  if (!item || item.kind !== 'overlay') return
  const t = item.transform || {}
  const num = (value: unknown, fallback: number) => {
    const parsed = Number(value)
    return Number.isFinite(parsed) ? parsed : fallback
  }
  overlayDraft.value = {
    itemId: item.id,
    fit: item.fit || 'contain',
    blend_mode: item.blend_mode || 'normal',
    start_ms: Math.max(0, Math.round(item.timeline_start_ms)),
    duration_ms: Math.max(1, Math.round(item.duration_ms)),
    transform: {
      x: num(t.x, 0),
      y: num(t.y, 0),
      scale: Math.max(0.01, Math.min(10, num(t.scale, 1))),
      rotation: num(t.rotation, 0),
      opacity: Math.max(0, Math.min(1, num(t.opacity, 1))),
      anchor: typeof t.anchor === 'string' ? t.anchor : 'center',
    },
  }
  syncOverlayArtTextDraft(item)
}

function openOverlaySheet(item: WorkbenchItem | null) {
  if (!item || item.kind !== 'overlay') return
  editingItemId.value = item.id
  syncOverlayDraft(item)
  openSheet('overlay')
}

async function applyOverlay() {
  const item = overlayEditingItem.value
  if (!item || item.kind !== 'overlay') return
  actionError.value = ''
  const startMs = Math.max(0, Math.round(Number(overlayDraft.value.start_ms) || 0))
  const durationMs = Math.round(Number(overlayDraft.value.duration_ms) || 0)
  if (durationMs < 100) {
    actionError.value = '贴纸时长至少 100ms'
    return
  }
  const fit = overlayFitOptions.value.some((opt) => opt.value === overlayDraft.value.fit)
    ? overlayDraft.value.fit
    : 'contain'
  const blend = overlayBlendOptions.value.some((opt) => opt.value === overlayDraft.value.blend_mode)
    ? overlayDraft.value.blend_mode
    : 'normal'
  const clamp = (value: unknown, fallback: number, min: number, max: number) => {
    const parsed = Number(value)
    if (!Number.isFinite(parsed)) return fallback
    return Math.max(min, Math.min(max, parsed))
  }
  const t = overlayDraft.value.transform
  const transform = {
    anchor: typeof t.anchor === 'string' ? t.anchor : 'center',
    x: clamp(t.x, 0, -100000, 100000),
    y: clamp(t.y, 0, -100000, 100000),
    scale: clamp(t.scale, 1, 0.01, 10),
    rotation: clamp(t.rotation, 0, -3600, 3600),
    opacity: clamp(t.opacity, 1, 0, 1),
  }
  const payload: Record<string, any> = {
    item_id: item.id,
    start_ms: startMs,
    duration_ms: durationMs,
    fit,
    blend_mode: blend,
    transform,
  }
  if (item.art_text) {
    payload.art_text = {
      template_asset_id: item.art_text.template_asset_id,
      slots: { ...overlayArtTextDraft.value },
    }
  }
  const ok = await applyOp('update_overlay', payload)
  if (ok) {
    closeSheet()
    showNotice(item.art_text ? '已应用艺术字设置' : '已应用贴纸设置')
  }
}

// --- P18 art text / project fonts / offline+online asset library ------------------------

function syncOverlayArtTextDraft(item: WorkbenchItem | null) {
  const next: Record<string, string> = {}
  const art = item?.art_text
  if (art) {
    const template = (wb.value?.assets ?? []).find((entry) => entry.asset_id === art.template_asset_id)
    const meta = (template?.art_text || {}) as ArtTextTemplateMeta
    for (const slot of meta.slots || []) {
      const existing = art.slots?.[slot.id]
      next[slot.id] = typeof existing === 'string' ? existing : slot.original || ''
    }
    for (const [key, value] of Object.entries(art.slots || {})) {
      if (!(key in next) && typeof value === 'string') next[key] = value
    }
  }
  overlayArtTextDraft.value = next
}

async function addArtTextOverlay(template: WorkbenchAsset) {
  if (!canEditNow.value) return
  actionError.value = ''
  const meta = (template.art_text || {}) as ArtTextTemplateMeta
  const slots: Record<string, string> = {}
  for (const slot of meta.slots || []) slots[slot.id] = slot.original || ''
  const duration = overlayDefaultDurationMs.value
  const start = findFreeOverlayStart(currentMs.value, duration)
  const before = new Set(allItems.value.map((item) => item.id))
  const ok = await applyOp('add_overlay', {
    art_text: { template_asset_id: template.asset_id, slots },
    start_ms: start,
    duration_ms: duration,
    fit: 'contain',
    blend_mode: 'normal',
  })
  if (!ok) return
  const added = allItems.value.find((item) => !before.has(item.id) && item.kind === 'overlay')
  if (added) selectedId.value = added.id
  closeSheet()
  showNotice('已添加艺术字')
}

function previewUrlForProjectAsset(asset: WorkbenchAsset): string {
  if (!asset.media_id) return ''
  return `/api/projects/${encodeURIComponent(projectId.value)}/media/${encodeURIComponent(asset.media_id)}/content`
}

function libraryAssetImported(asset: LibraryAsset): boolean {
  return isLibraryAssetImported(asset, wb.value?.assets ?? [], projectFonts.value)
}

function findImportedWorkbenchAsset(asset: LibraryAsset): WorkbenchAsset | undefined {
  if (asset.type === 'fonts') return undefined
  return (wb.value?.assets ?? []).find((entry) => entry.library?.asset_id === asset.id)
}

async function loadLibraryIndex(refresh = false) {
  libraryLoading.value = true
  libraryError.value = ''
  try {
    libraryIndex.value = await getAssetLibraryIndex(refresh)
    libraryPage.value = 1
  } catch (error) {
    libraryIndex.value = null
    libraryError.value = errText(error)
  } finally {
    libraryLoading.value = false
  }
}

function openLibrarySheet(type = '') {
  libraryType.value = type
  libraryQuery.value = ''
  libraryPage.value = 1
  libraryError.value = ''
  openSheet('library')
  void loadLibraryIndex(false)
}

function selectLibraryType(type: string) {
  libraryType.value = type
  libraryPage.value = 1
}

function libraryPreviewUrl(asset: LibraryAsset): string {
  return libraryContentUrl(asset.id, librarySource.value)
}

function libraryFontPreview(asset: LibraryAsset): string {
  return libraryFontCss(asset, librarySource.value)
}

async function importLibraryAssetAction(asset: LibraryAsset) {
  if (!canEditNow.value || libraryImportingId.value) return
  libraryImportingId.value = asset.id
  libraryError.value = ''
  actionError.value = ''
  try {
    const result = await importLibraryAssetFromIndex(projectId.value, asset, librarySource.value)
    const refreshed = await loadWorkbench()
    if (!refreshed) throw new Error('导入后刷新工程失败')
    if (result.already_imported) showNotice('该素材已在项目中')
    else if (asset.type === 'fonts') showNotice('已导入字体，可在文字样式中选择')
    else showNotice('已导入素材，可点击「添加」放入时间线')
  } catch (error) {
    libraryError.value = errText(error)
  } finally {
    libraryImportingId.value = ''
  }
}

async function addLibraryAssetToTimeline(asset: LibraryAsset) {
  if (!canEditNow.value || libraryAddingId.value) return
  libraryAddingId.value = asset.id
  libraryError.value = ''
  try {
    const projectAsset = findImportedWorkbenchAsset(asset)
    if (!projectAsset) {
      libraryError.value = '请先导入素材'
      return
    }
    if (asset.type === 'art_text') await addArtTextOverlay(projectAsset)
    else if (asset.type === 'overlays') await addStickerAsset(projectAsset)
    else if (asset.type === 'bgm' || asset.type === 'sfx') await addMusicAsset(projectAsset)
  } catch (error) {
    libraryError.value = errText(error)
  } finally {
    libraryAddingId.value = ''
  }
}

async function onLibraryFontFile(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file || !canEditNow.value) return
  libraryFontUploading.value = true
  libraryError.value = ''
  try {
    const result = await uploadProjectFontApi(projectId.value, file, file.name)
    const refreshed = await loadWorkbench()
    if (!refreshed) throw new Error('导入后刷新工程失败')
    showNotice(result.already_imported ? '字体已在项目中' : '已导入项目字体，可在文字样式中选择')
  } catch (error) {
    libraryError.value = errText(error)
  } finally {
    libraryFontUploading.value = false
  }
}

const systemFontFamilies = ['Noto Sans SC', 'sans-serif', 'serif', 'monospace'] as const

function selectSystemFont(family: string) {
  textStyleEdit.value.draft.font_family = family
  textStyleEdit.value.draft.font_asset_id = null
}

function selectProjectFont(font: ProjectFont) {
  textStyleEdit.value.draft.font_family = font.family || font.name
  textStyleEdit.value.draft.font_asset_id = font.id
}

// --- transforms / keyframes (P11) -------------------------------------------------------

const DEFAULT_TRANSFORM_EASINGS: { value: KeyframeEasing; label: string }[] = [
  { value: 'linear', label: '线性' },
  { value: 'ease_in', label: '缓入' },
  { value: 'ease_out', label: '缓出' },
  { value: 'ease_in_out', label: '缓入缓出' },
]
const TRANSFORM_INPUT_STEPS: Record<TransformProperty, number> = {
  x: 1,
  y: 1,
  scale: 0.01,
  rotation: 1,
  opacity: 0.01,
}
const TRANSFORM_SLIDER_RANGES: Record<TransformProperty, [number, number]> = {
  x: [-1920, 1920],
  y: [-1080, 1080],
  scale: [0.01, 10],
  rotation: [-360, 360],
  opacity: [0, 1],
}
const TRANSFORM_ANCHORS: AnchorPoint[] = ['center', 'top_left', 'top_right', 'bottom_left', 'bottom_right']
const TRANSFORM_GESTURE_PROPERTIES: TransformProperty[] = ['x', 'y', 'scale', 'rotation']
const TRANSFORM_TRACK_INSET_PX = 12
const PREVIEW_TRANSFORM_EVENT = 'sf-preview-transform'

interface PreviewTransformDetail {
  phase?: string
  dx?: number
  dy?: number
  scale?: number
  rotation?: number
}

function isTransformableItem(item: WorkbenchItem | null | undefined): boolean {
  if (!item) return false
  if (item.kind === 'text' || item.kind === 'overlay') return true
  return item.kind === 'clip' && item.track_type === 'video'
}

function itemHasTransformKeyframes(item: WorkbenchItem): boolean {
  const keyframes = item.transform?.keyframes
  if (!keyframes || typeof keyframes !== 'object') return false
  return Object.values(keyframes).some((frames) => Array.isArray(frames) && frames.length > 0)
}

function isKeyframeEasing(value: unknown): value is KeyframeEasing {
  return value === 'linear' || value === 'ease_in' || value === 'ease_out' || value === 'ease_in_out'
}

function finiteNumber(value: unknown, fallback: number): number {
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : fallback
}

const transformEditingItem = computed<WorkbenchItem | null>(() => {
  const id = editingItemId.value || selectedItem.value?.id || ''
  if (!id) return null
  return allItems.value.find((item) => item.id === id) ?? null
})

// --- transitions (P12) -------------------------------------------------------------------

const transitionTypes = computed<TransitionCatalogType[]>(() => wb.value?.transition_catalog?.types ?? [])
const transitionSelectedClip = computed<WorkbenchItem | null>(() => {
  const item = selectedItem.value
  return item && item.kind === 'clip' ? item : null
})

function transitionSpecOf(type: string): TransitionCatalogType | null {
  return transitionTypes.value.find((spec) => spec.type === type) ?? null
}

function transitionDefaultType(trackType?: string): string {
  return trackType === 'audio' ? 'audio_crossfade' : 'cross_dissolve'
}

function transitionDefaultCurve(type: string): string {
  const spec = transitionSpecOf(type)
  const param = spec?.params?.find((p) => p.name === 'curve')
  return param?.default ?? (type === 'audio_crossfade' ? 'equal_power' : 'linear')
}

function transitionCurveOptions(type: string): TransitionCatalogOption[] {
  const spec = transitionSpecOf(type)
  const param = spec?.params?.find((p) => p.name === 'curve')
  if (param?.options?.length) return param.options
  return type === 'audio_crossfade'
    ? [{ value: 'linear', label: '线性' }, { value: 'equal_power', label: '等功率' }]
    : [{ value: 'linear', label: '线性' }, { value: 'ease_in_out', label: '缓入缓出' }]
}

const transitionCuts = computed<TransitionCut[]>(() => {
  const item = transitionSelectedClip.value
  if (!item) return []
  const tracks = wb.value?.sequence?.tracks ?? []
  const track = tracks.find((t) => t.id === item.track_id) ?? tracks.find((t) => t.type === item.track_type)
  if (!track) return []
  const siblings = track.items
    .filter((other) => other.kind === 'clip')
    .slice()
    .sort((a, b) => a.timeline_start_ms - b.timeline_start_ms)
  const transitions = wb.value?.sequence?.transitions ?? []
  const cuts: TransitionCut[] = []
  const type = transitionDefaultType(item.track_type)
  const prev = siblings.find((other) => other.id !== item.id && other.timeline_start_ms + other.duration_ms === item.timeline_start_ms)
  if (prev) {
    const existing = transitions.find((t) => t.from_item_id === prev.id && t.to_item_id === item.id) ?? null
    cuts.push({
      key: prev.id + '->' + item.id,
      role: 'in',
      from: prev,
      to: item,
      existing,
      spec: transitionSpecOf(existing?.type ?? type),
      type: existing?.type ?? type,
    })
  }
  const next = siblings.find((other) => other.id !== item.id && other.timeline_start_ms === item.timeline_start_ms + item.duration_ms)
  if (next) {
    const existing = transitions.find((t) => t.from_item_id === item.id && t.to_item_id === next.id) ?? null
    cuts.push({
      key: item.id + '->' + next.id,
      role: 'out',
      from: item,
      to: next,
      existing,
      spec: transitionSpecOf(existing?.type ?? type),
      type: existing?.type ?? type,
    })
  }
  return cuts
})

const transitionCountForSelected = computed(() => {
  const item = selectedItem.value
  if (!item) return 0
  return (wb.value?.sequence?.transitions ?? []).filter(
    (t) => t.from_item_id === item.id || t.to_item_id === item.id,
  ).length
})

function transitionInto(item: WorkbenchItem): WorkbenchTransition | null {
  return (wb.value?.sequence?.transitions ?? []).find((t) => t.to_item_id === item.id) ?? null
}

function syncTransitionDrafts(): void {
  const drafts: Record<string, { duration_ms: number; curve: string }> = {}
  for (const cut of transitionCuts.value) {
    const spec = cut.spec
    const type = cut.type
    drafts[cut.key] = {
      duration_ms: cut.existing?.duration_ms ?? spec?.default_duration_ms ?? (type === 'audio_crossfade' ? 250 : 500),
      curve: cut.existing?.params?.curve ?? spec?.params?.find((p) => p.name === 'curve')?.default ?? transitionDefaultCurve(type),
    }
  }
  transitionDrafts.value = drafts
}

function openTransitionSheet(item: WorkbenchItem | null): void {
  if (!item || item.kind !== 'clip' || !canEditNow.value) return
  editingItemId.value = item.id
  actionError.value = ''
  syncTransitionDrafts()
  openSheet('transition')
}

function onTransitionDurationInput(key: string, event: Event): void {
  const value = Number((event.target as HTMLInputElement | null)?.value)
  const draft = transitionDrafts.value[key]
  if (!draft || !Number.isFinite(value)) return
  draft.duration_ms = Math.round(value)
}

function onTransitionCurveChange(key: string, event: Event): void {
  const value = (event.target as HTMLSelectElement | null)?.value
  const draft = transitionDrafts.value[key]
  if (!draft || !value) return
  draft.curve = value
}

async function addTransitionForCut(cut: TransitionCut): Promise<void> {
  if (!canEditNow.value) return
  const draft = transitionDrafts.value[cut.key]
  const duration = Math.round(Number(draft?.duration_ms ?? cut.spec?.default_duration_ms ?? 500))
  const curve = draft?.curve ?? cut.spec?.params?.find((p) => p.name === 'curve')?.default ?? transitionDefaultCurve(cut.type)
  const ok = await applyOp('add_transition', {
    from_item_id: cut.from.id,
    to_item_id: cut.to.id,
    type: cut.type,
    duration_ms: duration,
    alignment: cut.spec?.default_alignment ?? 'center',
    params: { curve },
  })
  if (ok) {
    syncTransitionDrafts()
    showNotice('已添加转场')
  }
}

async function updateTransitionForCut(cut: TransitionCut): Promise<void> {
  if (!canEditNow.value || !cut.existing) return
  const draft = transitionDrafts.value[cut.key]
  const duration = Math.round(Number(draft?.duration_ms ?? cut.existing.duration_ms))
  const curve = draft?.curve ?? cut.existing.params?.curve ?? transitionDefaultCurve(cut.existing.type)
  const ok = await applyOp('update_transition', {
    transition_id: cut.existing.id,
    duration_ms: duration,
    params: { curve },
  })
  if (ok) {
    syncTransitionDrafts()
    showNotice('已更新转场')
  }
}

async function removeTransitionForCut(cut: TransitionCut): Promise<void> {
  if (!canEditNow.value || !cut.existing) return
  const ok = await applyOp('remove_transition', { transition_id: cut.existing.id })
  if (ok) {
    syncTransitionDrafts()
    showNotice('已删除转场')
  }
}

const transformCatalog = computed<TransformCatalog | null>(() => wb.value?.transform_catalog ?? null)
const maxTransformKeyframes = computed(() => {
  const raw = Number(transformCatalog.value?.max_keyframes)
  return Number.isFinite(raw) && raw > 0 ? Math.round(raw) : 200
})
const transformDurationMs = computed(() =>
  Math.max(0, Math.round(Number(transformEditingItem.value?.duration_ms) || 0)),
)

function transformPropertyBounds(prop: TransformProperty): { min: number; max: number; step: number } {
  const entry = transformCatalog.value?.properties?.find((item) => item && item.value === prop)
  const fallback = TRANSFORM_LIMITS[prop]
  const min = finiteNumber(entry?.min, fallback[0])
  const max = finiteNumber(entry?.max, fallback[1])
  const step = finiteNumber(entry?.step, TRANSFORM_INPUT_STEPS[prop])
  return {
    min: Math.min(min, max),
    max: Math.max(min, max),
    step: step > 0 ? step : TRANSFORM_INPUT_STEPS[prop],
  }
}

function transformPropertyLabel(prop: TransformProperty): string {
  const entry = transformCatalog.value?.properties?.find((item) => item && item.value === prop)
  return entry?.label || TRANSFORM_LABELS[prop]
}

function transformPropertyStep(prop: TransformProperty): number {
  return transformPropertyBounds(prop).step
}

function transformSliderBounds(prop: TransformProperty): { min: number; max: number } {
  const bounds = transformPropertyBounds(prop)
  const [sliderMin, sliderMax] = TRANSFORM_SLIDER_RANGES[prop]
  const min = Math.max(bounds.min, sliderMin)
  const max = Math.min(bounds.max, sliderMax)
  return max >= min ? { min, max } : { min: bounds.min, max: bounds.max }
}

function clampTransformProp(prop: TransformProperty, value: number): number {
  const bounds = transformPropertyBounds(prop)
  return Math.min(bounds.max, Math.max(bounds.min, value))
}

function roundTransformValue(value: number): number {
  return Math.round(value * 10000) / 10000
}

function displayTransformValue(value: number): number {
  return Math.round(value * 100) / 100
}

function transformLocalForItem(item: WorkbenchItem): number {
  const duration = Math.max(0, Math.round(Number(item.duration_ms) || 0))
  return Math.max(0, Math.min(duration, Math.round(currentMs.value - item.timeline_start_ms)))
}

function playheadInsideItem(item: WorkbenchItem): boolean {
  return currentMs.value >= item.timeline_start_ms && currentMs.value <= item.timeline_start_ms + item.duration_ms
}

const transformLocalMs = computed(() => {
  const item = transformEditingItem.value
  return item ? transformLocalForItem(item) : 0
})

const playheadInTransformItem = computed(() => {
  const item = transformEditingItem.value
  return item ? playheadInsideItem(item) : false
})

const transformEvaluated = computed(() => evaluateTransform(transformDraft.value, transformLocalMs.value))

function transformDisplayValue(prop: TransformProperty): number {
  return displayTransformValue(clampTransformProp(prop, transformEvaluated.value[prop]))
}

function cloneTransformDraft(draft: ItemTransform): TransformDraft {
  const keyframes: Partial<Record<TransformProperty, TransformKeyframe[]>> = {}
  for (const prop of TRANSFORM_PROPERTIES) {
    const frames = draft.keyframes?.[prop]
    if (frames && frames.length) keyframes[prop] = frames.map((frame) => ({ ...frame }))
  }
  return {
    x: draft.x,
    y: draft.y,
    scale: draft.scale,
    rotation: draft.rotation,
    opacity: draft.opacity,
    anchor: draft.anchor,
    keyframes,
  }
}

function normalizeTransformDraft(item: WorkbenchItem): TransformDraft {
  const raw = (item.transform ?? {}) as OverlayTransformValue
  const rawKeyframes: Record<string, unknown> =
    raw.keyframes && typeof raw.keyframes === 'object' ? (raw.keyframes as Record<string, unknown>) : {}
  const duration = Math.max(0, Math.round(Number(item.duration_ms) || 0))
  const keyframes: Partial<Record<TransformProperty, TransformKeyframe[]>> = {}
  for (const prop of TRANSFORM_PROPERTIES) {
    const list = rawKeyframes[prop]
    if (!Array.isArray(list)) continue
    const frames: TransformKeyframe[] = []
    for (const entry of list) {
      if (!entry || typeof entry !== 'object') continue
      const record = entry as Record<string, unknown>
      const at = Math.round(finiteNumber(record.at_ms, NaN))
      const value = finiteNumber(record.value, NaN)
      if (!Number.isFinite(at) || at < 0 || at > duration || !Number.isFinite(value)) continue
      const easing: KeyframeEasing = isKeyframeEasing(record.easing) ? record.easing : 'linear'
      frames.push({ at_ms: at, value: clampTransformProp(prop, value), easing })
    }
    frames.sort((a, b) => a.at_ms - b.at_ms)
    const deduped: TransformKeyframe[] = []
    for (const frame of frames) {
      if (deduped.length && frame.at_ms <= deduped[deduped.length - 1].at_ms) continue
      deduped.push(frame)
    }
    if (deduped.length) keyframes[prop] = deduped
  }
  const anchor =
    typeof raw.anchor === 'string' && (TRANSFORM_ANCHORS as string[]).includes(raw.anchor)
      ? (raw.anchor as AnchorPoint)
      : 'center'
  return {
    x: clampTransformProp('x', finiteNumber(raw.x, 0)),
    y: clampTransformProp('y', finiteNumber(raw.y, 0)),
    scale: clampTransformProp('scale', finiteNumber(raw.scale, 1)),
    rotation: clampTransformProp('rotation', finiteNumber(raw.rotation, 0)),
    opacity: clampTransformProp('opacity', finiteNumber(raw.opacity, 1)),
    anchor,
    keyframes,
  }
}

function initTransformDraft(item: WorkbenchItem, keepUi = false): void {
  const next = normalizeTransformDraft(item)
  transformDraft.value = next
  if (!keepUi) {
    transformActiveProp.value = 'x'
    selectedKeyframeAt.value = null
    transformEasing.value = 'linear'
    return
  }
  if (selectedKeyframeAt.value !== null) {
    const frames = next.keyframes[transformActiveProp.value] ?? []
    if (!frames.some((frame) => frame.at_ms === selectedKeyframeAt.value)) selectedKeyframeAt.value = null
  }
}

function openTransformSheet(item: WorkbenchItem | null): void {
  if (!item || !isTransformableItem(item) || !canEditNow.value) return
  cancelKeyframeDrag()
  editingItemId.value = item.id
  actionError.value = ''
  initTransformDraft(item)
  openSheet('transform')
}

function transformFrameCount(prop: TransformProperty): number {
  return transformDraft.value.keyframes[prop]?.length ?? 0
}

function transformHasFrames(prop: TransformProperty): boolean {
  return transformFrameCount(prop) > 0
}

function transformFramesAtLimit(prop: TransformProperty): boolean {
  return transformFrameCount(prop) >= maxTransformKeyframes.value
}

function transformHasFrameAtPlayhead(prop: TransformProperty): boolean {
  const item = transformEditingItem.value
  if (!item || !playheadInsideItem(item)) return false
  return !!keyframeAt(transformDraft.value, prop, transformLocalForItem(item))
}

const activeTransformFrames = computed<TransformKeyframe[]>(
  () => transformDraft.value.keyframes[transformActiveProp.value] ?? [],
)

const selectedKeyframe = computed<TransformKeyframe | null>(() => {
  const at = selectedKeyframeAt.value
  if (at === null) return null
  return activeTransformFrames.value.find((frame) => frame.at_ms === at) ?? null
})

const transformFramesAtLimitAny = computed(() =>
  TRANSFORM_PROPERTIES.some((prop) => transformFrameCount(prop) >= maxTransformKeyframes.value),
)

const transformEasingOptions = computed<{ value: KeyframeEasing; label: string }[]>(() => {
  const list = transformCatalog.value?.easings
  if (Array.isArray(list) && list.length) {
    const options: { value: KeyframeEasing; label: string }[] = []
    for (const entry of list) {
      if (!entry || !isKeyframeEasing(entry.value)) continue
      const fallback = DEFAULT_TRANSFORM_EASINGS.find((item) => item.value === entry.value)
      options.push({ value: entry.value, label: entry.label || fallback?.label || entry.value })
    }
    if (options.length) return options
  }
  return DEFAULT_TRANSFORM_EASINGS
})

function transformTrackPosition(ms: number): string {
  const duration = transformDurationMs.value
  const inset = TRANSFORM_TRACK_INSET_PX
  const ratio = duration > 0 ? Math.min(1, Math.max(0, ms / duration)) : 0
  return `calc(${inset}px + ${(ratio * 100).toFixed(3)}% - ${(ratio * inset * 2).toFixed(2)}px)`
}

function seekPlayheadToItemLocal(atMs: number): void {
  const item = transformEditingItem.value
  if (!item) return
  const local = Math.max(0, Math.min(transformDurationMs.value, Math.round(atMs)))
  if (playing.value) pausePlayback(false)
  setPlayhead(clampTime(item.timeline_start_ms + local), true)
  scheduleScrub(currentMs.value)
  endScrubSoon()
}

function setTransformPropertyValue(prop: TransformProperty, rawValue: number): boolean {
  if (!canEditNow.value || !Number.isFinite(rawValue)) return false
  const item = transformEditingItem.value
  if (!item) return false
  const value = roundTransformValue(clampTransformProp(prop, rawValue))
  const draft = cloneTransformDraft(transformDraft.value)
  const local = transformLocalForItem(item)
  const inItem = playheadInsideItem(item)
  const existing = keyframeAt(draft, prop, local)
  const frames = draft.keyframes[prop] ?? []
  if (frames.length > 0 && inItem) {
    if (!existing && frames.length >= maxTransformKeyframes.value) {
      showNotice(`每个属性最多 ${maxTransformKeyframes.value} 个关键帧`)
      return false
    }
    const easing = existing ? existing.easing : transformEasing.value
    transformDraft.value = upsertKeyframe(draft, prop, local, value, easing)
    return true
  }
  if (prop === 'x') draft.x = value
  else if (prop === 'y') draft.y = value
  else if (prop === 'scale') draft.scale = value
  else if (prop === 'rotation') draft.rotation = value
  else draft.opacity = value
  transformDraft.value = draft
  return true
}

function onTransformRangeInput(prop: TransformProperty, event: Event): void {
  const target = event.target as HTMLInputElement | null
  if (!target) return
  const accepted = setTransformPropertyValue(prop, Number(target.value))
  if (!accepted) target.value = String(transformDisplayValue(prop))
}

function onTransformNumberChange(prop: TransformProperty, event: Event): void {
  const target = event.target as HTMLInputElement | null
  if (!target) return
  const raw = Number(target.value)
  if (Number.isFinite(raw)) setTransformPropertyValue(prop, raw)
  target.value = String(transformDisplayValue(prop))
}

function toggleKeyframeAtPlayhead(prop: TransformProperty): void {
  if (!canEditNow.value) return
  const item = transformEditingItem.value
  if (!item) return
  if (!playheadInsideItem(item)) {
    showNotice('把播放头移到条目时长内')
    return
  }
  const local = transformLocalForItem(item)
  const draft = cloneTransformDraft(transformDraft.value)
  const existing = keyframeAt(draft, prop, local)
  if (existing) {
    transformDraft.value = removeKeyframe(draft, prop, local)
    if (transformActiveProp.value === prop && selectedKeyframeAt.value === existing.at_ms) {
      selectedKeyframeAt.value = null
    }
    return
  }
  const frames = draft.keyframes[prop] ?? []
  if (frames.length >= maxTransformKeyframes.value) {
    showNotice(`每个属性最多 ${maxTransformKeyframes.value} 个关键帧`)
    return
  }
  const value = roundTransformValue(clampTransformProp(prop, transformEvaluated.value[prop]))
  transformDraft.value = upsertKeyframe(draft, prop, local, value, transformEasing.value)
  transformActiveProp.value = prop
  selectedKeyframeAt.value = local
}

function selectTransformProperty(prop: TransformProperty): void {
  if (!canEditNow.value) return
  if (transformActiveProp.value === prop) return
  transformActiveProp.value = prop
  selectedKeyframeAt.value = null
}

function selectKeyframeAt(prop: TransformProperty, at: number): void {
  if (!canEditNow.value) return
  if (Date.now() < keyframeSuppressClickUntil) return
  const frame = keyframeAt(transformDraft.value, prop, at)
  if (!frame) return
  transformActiveProp.value = prop
  selectedKeyframeAt.value = frame.at_ms
  if (isKeyframeEasing(frame.easing)) transformEasing.value = frame.easing
  seekPlayheadToItemLocal(frame.at_ms)
}

function setTransformEasing(easing: KeyframeEasing): void {
  if (!canEditNow.value) return
  transformEasing.value = easing
  const frame = selectedKeyframe.value
  if (!frame) return
  const prop = transformActiveProp.value
  const draft = cloneTransformDraft(transformDraft.value)
  const frames = draft.keyframes[prop]
  const index = frames ? frames.findIndex((entry) => entry.at_ms === frame.at_ms) : -1
  if (!frames || index < 0) return
  frames[index] = { ...frames[index], easing }
  transformDraft.value = draft
}

function onSelectedKeyframeValueChange(event: Event): void {
  const input = event.target as HTMLInputElement | null
  const prop = transformActiveProp.value
  const frame = selectedKeyframe.value
  if (!input) return
  if (!frame || !canEditNow.value) {
    input.value = frame ? String(displayTransformValue(frame.value)) : ''
    return
  }
  const raw = Number(input.value)
  if (!Number.isFinite(raw)) {
    input.value = String(displayTransformValue(frame.value))
    return
  }
  const value = roundTransformValue(clampTransformProp(prop, raw))
  const draft = cloneTransformDraft(transformDraft.value)
  const frames = draft.keyframes[prop]
  const index = frames ? frames.findIndex((entry) => entry.at_ms === frame.at_ms) : -1
  if (!frames || index < 0) {
    input.value = String(displayTransformValue(frame.value))
    return
  }
  frames[index] = { ...frames[index], value }
  transformDraft.value = draft
  input.value = String(displayTransformValue(value))
}

function onSelectedKeyframeAtChange(event: Event): void {
  const input = event.target as HTMLInputElement | null
  const prop = transformActiveProp.value
  const frame = selectedKeyframe.value
  if (!input) return
  if (!frame || !canEditNow.value) {
    input.value = frame ? String(frame.at_ms) : ''
    return
  }
  const raw = Number(input.value)
  if (!Number.isFinite(raw)) {
    input.value = String(frame.at_ms)
    return
  }
  const draft = cloneTransformDraft(transformDraft.value)
  const frames = draft.keyframes[prop]
  const index = frames ? frames.findIndex((entry) => entry.at_ms === frame.at_ms) : -1
  if (!frames || index < 0) {
    input.value = String(frame.at_ms)
    return
  }
  const duration = transformDurationMs.value
  const prev = index > 0 ? frames[index - 1].at_ms : null
  const next = index < frames.length - 1 ? frames[index + 1].at_ms : null
  const minAt = prev !== null ? prev + 1 : 0
  const maxAt = next !== null ? next - 1 : duration
  const at = Math.max(0, Math.min(duration, Math.max(minAt, Math.min(Math.round(raw), maxAt))))
  if (at === frame.at_ms) {
    input.value = String(frame.at_ms)
    return
  }
  frames[index] = { ...frames[index], at_ms: at }
  frames.sort((a, b) => a.at_ms - b.at_ms)
  transformDraft.value = draft
  selectedKeyframeAt.value = at
  input.value = String(at)
  seekPlayheadToItemLocal(at)
}

function deleteSelectedKeyframe(): void {
  if (!canEditNow.value) return
  const frame = selectedKeyframe.value
  if (!frame) return
  const prop = transformActiveProp.value
  transformDraft.value = removeKeyframe(cloneTransformDraft(transformDraft.value), prop, frame.at_ms)
  selectedKeyframeAt.value = null
}

function cleanupKeyframeDragListeners(): void {
  window.removeEventListener('pointermove', onKeyframeDragMove)
  window.removeEventListener('pointerup', onKeyframeDragEnd)
  window.removeEventListener('pointercancel', onKeyframeDragEnd)
}

function cancelKeyframeDrag(): void {
  cleanupKeyframeDragListeners()
  keyframeDrag = null
  kfDragIndex.value = null
  kfDragMs.value = null
}

function beginKeyframeDrag(event: PointerEvent, index: number): void {
  if (!canEditNow.value) return
  if (event.pointerType === 'mouse' && event.button !== 0) return
  const item = transformEditingItem.value
  const track = kfTrackRef.value
  const prop = transformActiveProp.value
  const frames = transformDraft.value.keyframes[prop] ?? []
  const frame = frames[index]
  if (!item || !track || !frame) return
  event.preventDefault()
  event.stopPropagation()
  const rect = track.getBoundingClientRect()
  if (rect.width <= 0 || rect.height <= 0) return
  const duration = transformDurationMs.value
  const rawMin = index > 0 ? frames[index - 1].at_ms + 1 : 0
  const rawMax = index < frames.length - 1 ? frames[index + 1].at_ms - 1 : duration
  const minAt = Math.max(0, Math.min(duration, Math.min(rawMin, rawMax)))
  const maxAt = Math.max(minAt, Math.min(duration, Math.max(rawMin, rawMax)))
  keyframeDrag = {
    pointerId: event.pointerId,
    prop,
    index,
    rectLeft: rect.left,
    rectWidth: rect.width,
    duration,
    minAt,
    maxAt,
    startAt: frame.at_ms,
    currentAt: frame.at_ms,
    moved: false,
  }
  kfDragIndex.value = index
  kfDragMs.value = frame.at_ms
  selectedKeyframeAt.value = frame.at_ms
  if (isKeyframeEasing(frame.easing)) transformEasing.value = frame.easing
  seekPlayheadToItemLocal(frame.at_ms)
  window.addEventListener('pointermove', onKeyframeDragMove, { passive: false })
  window.addEventListener('pointerup', onKeyframeDragEnd)
  window.addEventListener('pointercancel', onKeyframeDragEnd)
}

function onKeyframeDragMove(event: PointerEvent): void {
  const drag = keyframeDrag
  if (!drag || event.pointerId !== drag.pointerId) return
  event.preventDefault()
  const usable = Math.max(1, drag.rectWidth - TRANSFORM_TRACK_INSET_PX * 2)
  const ratio = Math.min(1, Math.max(0, (event.clientX - drag.rectLeft - TRANSFORM_TRACK_INSET_PX) / usable))
  const at = Math.max(
    drag.minAt,
    Math.min(drag.maxAt, Math.max(0, Math.min(drag.duration, Math.round(ratio * drag.duration)))),
  )
  if (at !== drag.startAt) drag.moved = true
  drag.currentAt = at
  kfDragMs.value = at
}

function onKeyframeDragEnd(event: PointerEvent): void {
  const drag = keyframeDrag
  if (!drag || event.pointerId !== drag.pointerId) return
  cleanupKeyframeDragListeners()
  keyframeDrag = null
  kfDragIndex.value = null
  kfDragMs.value = null
  keyframeSuppressClickUntil = Date.now() + 250
  if (event.type === 'pointercancel' || !canEditNow.value) return
  if (!drag.moved || drag.currentAt === drag.startAt) return
  const item = transformEditingItem.value
  if (!item) return
  const draft = cloneTransformDraft(transformDraft.value)
  const frames = draft.keyframes[drag.prop]
  const frame = frames ? frames[drag.index] : undefined
  if (!frames || !frame) return
  frames[drag.index] = { ...frame, at_ms: drag.currentAt }
  frames.sort((a, b) => a.at_ms - b.at_ms)
  draft.keyframes[drag.prop] = frames
  transformDraft.value = draft
  transformActiveProp.value = drag.prop
  selectedKeyframeAt.value = drag.currentAt
  seekPlayheadToItemLocal(drag.currentAt)
}

function onKeyframeTrackClick(event: MouseEvent): void {
  if (!canEditNow.value) return
  const item = transformEditingItem.value
  const track = kfTrackRef.value
  if (!item || !track) return
  const rect = track.getBoundingClientRect()
  const usable = rect.width - TRANSFORM_TRACK_INSET_PX * 2
  if (usable <= 0) return
  const ratio = Math.min(1, Math.max(0, (event.clientX - rect.left - TRANSFORM_TRACK_INSET_PX) / usable))
  seekPlayheadToItemLocal(Math.round(ratio * transformDurationMs.value))
}

function resetTransformDraft(): void {
  if (!canEditNow.value) return
  cancelKeyframeDrag()
  transformDraft.value = identityTransform()
  selectedKeyframeAt.value = null
  transformEasing.value = 'linear'
  actionError.value = ''
}

function buildTransformPayload(draft: TransformDraft, durationMs: number): Record<string, unknown> {
  const keyframes: Record<string, TransformKeyframe[]> = {}
  const duration = Math.max(0, Math.round(finiteNumber(durationMs, 0)))
  for (const prop of TRANSFORM_PROPERTIES) {
    const frames = draft.keyframes[prop]
    if (!frames || !frames.length) continue
    const cleaned: TransformKeyframe[] = []
    for (const frame of [...frames].sort((a, b) => a.at_ms - b.at_ms)) {
      const at = Math.max(0, Math.round(frame.at_ms))
      if (at > duration) continue
      if (cleaned.length && at <= cleaned[cleaned.length - 1].at_ms) continue
      cleaned.push({
        at_ms: at,
        value: roundTransformValue(clampTransformProp(prop, frame.value)),
        easing: isKeyframeEasing(frame.easing) ? frame.easing : 'linear',
      })
    }
    if (cleaned.length) keyframes[prop] = cleaned
  }
  return {
    x: roundTransformValue(clampTransformProp('x', draft.x)),
    y: roundTransformValue(clampTransformProp('y', draft.y)),
    scale: roundTransformValue(clampTransformProp('scale', draft.scale)),
    rotation: roundTransformValue(clampTransformProp('rotation', draft.rotation)),
    opacity: roundTransformValue(clampTransformProp('opacity', draft.opacity)),
    anchor: (TRANSFORM_ANCHORS as string[]).includes(draft.anchor) ? draft.anchor : 'center',
    keyframes,
  }
}

async function submitTransformDraft(
  options: { close?: boolean; refresh?: boolean; keepUi?: boolean } = {},
): Promise<boolean> {
  const item = transformEditingItem.value
  if (!item || !isTransformableItem(item) || !canEditNow.value) return false
  const payload = buildTransformPayload(transformDraft.value, item.duration_ms)
  const ok = await applyOp('transform', { item_id: item.id, transform: payload })
  if (!ok) return false
  if (options.refresh) {
    const updated = allItems.value.find((entry) => entry.id === item.id) ?? null
    if (updated) initTransformDraft(updated, !!options.keepUi)
  }
  if (options.close) {
    closeSheet()
    showNotice('已应用变换')
  }
  return true
}

async function applyTransform(): Promise<void> {
  if (!canEditNow.value) return
  actionError.value = ''
  await submitTransformDraft({ close: true, refresh: true })
}

function isTransformGesturesAllowed(): boolean {
  const item = transformEditingItem.value
  return activeSheet.value === 'transform' && canEditNow.value && !!item && isTransformableItem(item)
}

function syncPreviewTransformGestures(): void {
  const enabled = isTransformGesturesAllowed()
  if (lastPreviewGestureEnabled === enabled) return
  lastPreviewGestureEnabled = enabled
  try {
    nativeBridge()?.setPreviewTransformGestures?.(enabled)
  } catch {
    // native 尚未实现预览手势时安全 no-op
  }
}

function resetPreviewTransformGestures(): void {
  lastPreviewGestureEnabled = null
  try {
    nativeBridge()?.setPreviewTransformGestures?.(false)
  } catch {
    // native 尚未实现预览手势时安全 no-op
  }
}

watch(
  [
    () => activeSheet.value,
    () => editingItemId.value,
    () => canEditNow.value,
    () => transformEditingItem.value?.id ?? '',
    () => (transformEditingItem.value ? isTransformableItem(transformEditingItem.value) : false),
  ],
  () => syncPreviewTransformGestures(),
)

async function handlePreviewTransformGesture(detail: PreviewTransformDetail): Promise<void> {
  if (transformGestureBusy) return
  if (!isTransformGesturesAllowed()) return
  const item = transformEditingItem.value
  if (!item) return
  if (!playheadInsideItem(item)) {
    showNotice('把播放头移到条目时长内再用手势调整')
    return
  }
  const format = wb.value?.sequence?.format as { width?: number; height?: number } | undefined
  const rawWidth = finiteNumber(format?.width, 1920)
  const rawHeight = finiteNumber(format?.height, 1080)
  const formatWidth = rawWidth > 0 ? rawWidth : 1920
  const formatHeight = rawHeight > 0 ? rawHeight : 1080
  const dx = finiteNumber(detail.dx, 0) * formatWidth
  const dy = finiteNumber(detail.dy, 0) * formatHeight
  const rawScale = finiteNumber(detail.scale, 1)
  const scaleFactor = rawScale > 0 ? rawScale : 1
  const rotationDelta = finiteNumber(detail.rotation, 0)
  const local = transformLocalForItem(item)
  const previous = cloneTransformDraft(transformDraft.value)
  const evaluated = evaluateTransform(previous, local)
  const targets: Record<TransformProperty, number> = {
    x: evaluated.x + dx,
    y: evaluated.y + dy,
    scale: evaluated.scale * scaleFactor,
    rotation: evaluated.rotation + rotationDelta,
    opacity: evaluated.opacity,
  }
  let working = cloneTransformDraft(previous)
  for (const prop of TRANSFORM_GESTURE_PROPERTIES) {
    const target = roundTransformValue(clampTransformProp(prop, targets[prop]))
    const frames = working.keyframes[prop] ?? []
    if (frames.length > 0) {
      const existing = frames.find((frame) => Math.abs(frame.at_ms - local) < 1) ?? null
      if (!existing && frames.length >= maxTransformKeyframes.value) {
        showNotice(`每个属性最多 ${maxTransformKeyframes.value} 个关键帧`)
        return
      }
      working = upsertKeyframe(working, prop, local, target, existing ? existing.easing : transformEasing.value)
    } else if (prop === 'x') {
      working.x = target
    } else if (prop === 'y') {
      working.y = target
    } else if (prop === 'scale') {
      working.scale = target
    } else if (prop === 'rotation') {
      working.rotation = target
    }
  }
  transformGestureBusy = true
  transformDraft.value = working
  try {
    const ok = await submitTransformDraft({ close: false, refresh: true, keepUi: true })
    if (!ok) transformDraft.value = previous
  } finally {
    transformGestureBusy = false
  }
}

function onPreviewTransformEvent(event: Event): void {
  const detail = (event as CustomEvent<PreviewTransformDetail | null>).detail
  if (!detail || detail.phase !== 'end') return
  void handlePreviewTransformGesture(detail)
}

// --- trim handles ------------------------------------------------------------------------

function neighborEdgeCandidates(excludeId: string): number[] {
  const list: number[] = [currentMs.value]
  for (const track of tracks.value) {
    for (const it of track.items) {
      if (it.id === excludeId) continue
      list.push(it.timeline_start_ms, it.timeline_start_ms + it.duration_ms)
    }
  }
  return list
}

function snapTime(value: number, excludeId: string): number {
  const threshold = 10 / pxPerMs.value
  let best: number | null = null
  let bestDiff = threshold
  for (const candidate of neighborEdgeCandidates(excludeId)) {
    const diff = Math.abs(candidate - value)
    if (diff <= bestDiff) {
      best = candidate
      bestDiff = diff
    }
  }
  snapGuideMs.value = best
  return best === null ? value : best
}

function clampRange(value: number, low: number, high: number): number {
  if (high < low) return low
  return Math.max(low, Math.min(high, value))
}

function startTrim(ev: PointerEvent, item: WorkbenchItem, edge: 'left' | 'right') {
  if (!canEditNow.value) return
  ev.stopPropagation()
  ev.preventDefault()
  pausePlayback()
  selectedId.value = item.id
  const kind: 'clip' | 'text' | 'overlay' = item.kind === 'text' ? 'text' : item.kind === 'overlay' ? 'overlay' : 'clip'
  const track =
    tracks.value.find((t) => t.id === item.track_id) ||
    tracks.value.find((t) => t.items.some((i) => i.id === item.id)) ||
    null
  const origStart = item.timeline_start_ms
  const origDuration = item.duration_ms
  const origEnd = origStart + origDuration
  const baseSpeed = (item.speed ?? 1) > 0 ? (item.speed ?? 1) : 1
  const speed = baseSpeed * (item.speed_curve ? curveArea(item.speed_curve) : 1)
  const isClip = kind === 'clip'
  const isImage = isClip && item.asset_type === 'image'
  const siblings = (track?.items ?? []).filter((i) => i.id !== item.id && i.kind === item.kind && i.enabled !== false)
  const prevEnds = siblings.filter((i) => i.timeline_start_ms < origStart).map((i) => i.timeline_start_ms + i.duration_ms)
  const nextStarts = siblings.filter((i) => i.timeline_start_ms >= origEnd).map((i) => i.timeline_start_ms)
  const prevLimitMs = Math.max(0, ...(prevEnds.length ? prevEnds : [0]))
  const nextLimitMs = nextStarts.length ? Math.min(...nextStarts) : null
  const mainVideo = !!track && track.type === 'video' && videoTrack.value?.id === track.id
  let origIn = item.source_in_ms ?? 0
  let origOut = item.source_out_ms ?? origDuration
  let assetDuration: number
  if (isImage) {
    // Image clips only change timeline duration; source out mirrors that duration.
    origIn = 0
    origOut = Math.max(origDuration, 100)
    const assetDur = Number(item.asset_duration_ms)
    assetDuration = Math.max(origDuration, assetDur > 0 ? assetDur : origDuration)
  } else if (isClip) {
    origOut = Math.max(origIn + 100, item.source_out_ms ?? origDuration)
    assetDuration = item.asset_duration_ms ?? Math.max(origOut, origIn + 100)
  } else {
    assetDuration = Math.max(origDuration, 1000)
  }
  trimState.value = {
    itemId: item.id,
    edge,
    kind,
    trackType: item.track_type || track?.type || '',
    startX: ev.clientX,
    origIn,
    origOut,
    origStart,
    origDuration,
    origEnd,
    speed,
    assetDuration,
    mainVideo,
    isImage,
    prevLimitMs,
    nextLimitMs,
    previewStartMs: origStart,
    previewDurationMs: origDuration,
    newValue: edge === 'left' ? (isImage ? origDuration : origIn) : isImage ? origDuration : origOut,
  }
  window.addEventListener('pointermove', onTrimMove, { passive: false })
  window.addEventListener('pointerup', onTrimEnd)
  window.addEventListener('pointercancel', onTrimEnd)
}

function onTrimMove(ev: PointerEvent) {
  const t = trimState.value
  if (!t) return
  ev.preventDefault()
  const rawDeltaMs = (ev.clientX - t.startX) / pxPerMs.value

  if (t.kind === 'text' || t.kind === 'overlay') {
    if (t.edge === 'left') {
      let newStart = clampRange(t.origStart + rawDeltaMs, t.prevLimitMs, t.origEnd - 100)
      newStart = clampRange(snapTime(Math.round(newStart), t.itemId), t.prevLimitMs, t.origEnd - 100)
      trimState.value = { ...t, previewStartMs: newStart, previewDurationMs: t.origEnd - newStart, newValue: newStart }
    } else {
      const maxEnd = t.nextLimitMs !== null ? Math.min(t.nextLimitMs, t.origStart + 3600000) : t.origStart + 3600000
      let newEnd = clampRange(t.origEnd + rawDeltaMs, t.origStart + 100, maxEnd)
      newEnd = clampRange(snapTime(Math.round(newEnd), t.itemId), t.origStart + 100, maxEnd)
      trimState.value = { ...t, previewStartMs: t.origStart, previewDurationMs: newEnd - t.origStart, newValue: newEnd }
    }
    return
  }

  if (t.isImage) {
    if (t.edge === 'left') {
      // Right edge pinned; dragging left may only extend into the gap before this clip.
      const lower = Math.max(t.prevLimitMs, t.origEnd - Math.max(100, t.assetDuration))
      const upper = t.origEnd - 100
      let newStart = clampRange(t.origStart + rawDeltaMs, lower, upper)
      newStart = clampRange(snapTime(Math.round(newStart), t.itemId), lower, upper)
      const newDur = Math.max(100, Math.round(t.origEnd - newStart))
      trimState.value = { ...t, previewStartMs: t.origEnd - newDur, previewDurationMs: newDur, newValue: newDur }
    } else {
      const upperEnd = t.origStart + Math.max(100, t.assetDuration)
      const maxEnd = t.nextLimitMs !== null && !t.mainVideo ? Math.min(upperEnd, t.nextLimitMs) : upperEnd
      let newEnd = clampRange(t.origEnd + rawDeltaMs, t.origStart + 100, maxEnd)
      newEnd = clampRange(snapTime(Math.round(newEnd), t.itemId), t.origStart + 100, maxEnd)
      const newDur = Math.max(100, Math.round(newEnd - t.origStart))
      trimState.value = { ...t, previewStartMs: t.origStart, previewDurationMs: newDur, newValue: newDur }
    }
    return
  }

  if (t.edge === 'right') {
    // Left edge pinned; the clip end follows the pointer (main-track clips ripple what follows).
    const maxOut = Math.max(t.origIn + 100, t.assetDuration)
    const maxEndTimeline = t.origStart + Math.ceil((maxOut - t.origIn) / t.speed)
    let maxEnd = maxEndTimeline
    if (t.nextLimitMs !== null && !t.mainVideo) maxEnd = Math.min(maxEnd, t.nextLimitMs)
    const minEnd = t.origStart + Math.max(1, Math.ceil(100 / t.speed))
    let newEnd = clampRange(t.origEnd + rawDeltaMs, minEnd, Math.max(minEnd, maxEnd))
    newEnd = clampRange(snapTime(Math.round(newEnd), t.itemId), minEnd, Math.max(minEnd, maxEnd))
    const newDur = Math.max(1, Math.round(newEnd - t.origStart))
    let newOut = Math.round(t.origIn + newDur * t.speed)
    newOut = clampRange(newOut, t.origIn + 1, maxOut)
    const actualDur = Math.max(1, Math.ceil((newOut - t.origIn) / t.speed))
    trimState.value = { ...t, previewStartMs: t.origStart, previewDurationMs: actualDur, newValue: newOut }
  } else {
    // Right edge pinned; the clip start follows the pointer and source in moves with it.
    const fullDur = Math.max(1, Math.ceil(t.origOut / t.speed))
    const minRemain = Math.min(100, Math.max(1, t.origOut - 1))
    const minDur = Math.max(1, Math.ceil(minRemain / t.speed))
    const lower = Math.max(t.prevLimitMs, t.origEnd - fullDur)
    const upper = t.origEnd - minDur
    let newStart = clampRange(t.origStart + rawDeltaMs, lower, Math.max(lower, upper))
    newStart = clampRange(snapTime(Math.round(newStart), t.itemId), lower, Math.max(lower, upper))
    const deltaStart = newStart - t.origStart
    let newIn = Math.round(t.origIn + deltaStart * t.speed)
    newIn = clampRange(newIn, 0, Math.max(0, t.origOut - 1))
    const newDur = Math.max(1, Math.ceil((t.origOut - newIn) / t.speed))
    trimState.value = { ...t, previewStartMs: t.origEnd - newDur, previewDurationMs: newDur, newValue: newIn }
  }
}

function onTrimEnd(ev: PointerEvent) {
  window.removeEventListener('pointermove', onTrimMove)
  window.removeEventListener('pointerup', onTrimEnd)
  window.removeEventListener('pointercancel', onTrimEnd)
  const t = trimState.value
  trimState.value = null
  snapGuideMs.value = null
  if (!t) return
  const moved = Math.abs(ev.clientX - t.startX) >= 2
  if (!moved) return
  if (t.kind === 'text' || t.kind === 'overlay') {
    const op = t.kind === 'overlay' ? 'update_overlay' : 'update_text'
    if (t.edge === 'left') {
      if (Math.round(t.newValue) === t.origStart) return
      void applyOp(op, {
        item_id: t.itemId,
        start_ms: Math.round(t.newValue),
        duration_ms: Math.max(80, Math.round(t.previewDurationMs)),
      })
    } else {
      if (Math.round(t.newValue) === t.origEnd) return
      void applyOp(op, {
        item_id: t.itemId,
        start_ms: t.origStart,
        duration_ms: Math.max(80, Math.round(t.newValue - t.origStart)),
      })
    }
    return
  }
  if (t.isImage) {
    if (Math.round(t.newValue) === t.origDuration) return
    void applyOp('trim', {
      item_id: t.itemId,
      edge: t.edge,
      duration_ms: Math.max(100, Math.round(t.newValue)),
    })
    return
  }
  if (t.edge === 'right') {
    if (Math.round(t.newValue) === t.origOut) return
    void applyOp('trim', { item_id: t.itemId, out_ms: Math.round(t.newValue), edge: 'right' })
  } else {
    if (Math.round(t.newValue) === t.origIn) return
    void applyOp('trim', { item_id: t.itemId, in_ms: Math.round(t.newValue), edge: 'left' })
  }
}

// --- long-press reorder ------------------------------------------------------------------

function onClipPointerDown(ev: PointerEvent, item: WorkbenchItem, track: WorkbenchTrack) {
  if (!canEditNow.value || track.type !== 'video' || item.kind !== 'clip') return
  if (ev.pointerType === 'mouse' && ev.button !== 0) return
  if (trimState.value) return
  const order = videoItems.value.map((i) => i.id)
  const idx = order.indexOf(item.id)
  if (idx < 0) return
  reorderState = {
    itemId: item.id,
    pointerId: ev.pointerId,
    startX: ev.clientX,
    startY: ev.clientY,
    active: false,
    beforeOrder: order,
    targetIndex: idx,
  }
  if (longPressTimer) clearTimeout(longPressTimer)
  longPressTimer = setTimeout(() => {
    longPressTimer = null
    if (reorderState && !reorderState.active) {
      reorderState.active = true
      reorderingId.value = reorderState.itemId
      reorderTargetIndex.value = reorderState.targetIndex
      selectedId.value = reorderState.itemId
      try {
        scrollRef.value?.setPointerCapture?.(reorderState.pointerId)
      } catch {
        // ignore
      }
    }
  }, 420)
}

function cancelReorder() {
  if (longPressTimer) clearTimeout(longPressTimer)
  longPressTimer = null
  reorderState = null
  reorderingId.value = null
  reorderTargetIndex.value = null
}

function onGlobalPointerMove(ev: PointerEvent) {
  if (trimState.value) return
  if (!reorderState) return
  if (!reorderState.active) {
    if (Math.hypot(ev.clientX - reorderState.startX, ev.clientY - reorderState.startY) > 8) cancelReorder()
    return
  }
  ev.preventDefault()
  const pointerTime = clientXToTime(ev.clientX)
  const items = videoItems.value
  let idx = 0
  for (const id of reorderState.beforeOrder) {
    const it = items.find((x) => x.id === id)
    if (!it) continue
    const center = it.timeline_start_ms + it.duration_ms / 2
    if (pointerTime > center) idx += 1
  }
  idx = Math.max(0, Math.min(reorderState.beforeOrder.length - 1, idx))
  reorderState.targetIndex = idx
  reorderTargetIndex.value = idx
}

function onGlobalPointerUp() {
  if (!reorderState) return
  const st = reorderState
  const wasActive = st.active
  const targetIndex = st.targetIndex
  const beforeOrder = st.beforeOrder
  const itemId = st.itemId
  cancelReorder()
  if (!wasActive) return
  suppressClickUntil = Date.now() + 350
  const order = beforeOrder.filter((id) => id !== itemId)
  order.splice(Math.max(0, Math.min(order.length, targetIndex)), 0, itemId)
  if (order.join('|') !== beforeOrder.join('|')) {
    void applyOp('reorder', { ordered_ids: order })
  }
}

function clientXToTime(clientX: number): number {
  const el = scrollRef.value
  if (!el) return currentMs.value
  const rect = el.getBoundingClientRect()
  const x = clientX - rect.left
  return clampTime((el.scrollLeft + x - sidePad.value) / pxPerMs.value)
}

// --- sheets / media ----------------------------------------------------------------------

function updateSheetViewport() {
  const vv = (window as any).visualViewport
  if (vv && Number(vv.height) > 0) {
    sheetViewportHeight.value = Math.round(Number(vv.height))
    sheetViewportTop.value = Math.max(0, Math.round(Number(vv.offsetTop) || 0))
  } else {
    sheetViewportHeight.value = Math.max(0, window.innerHeight)
    sheetViewportTop.value = 0
  }
}

function handleSheetViewportChange() {
  updateSheetViewport()
}

function handleSheetFocusIn() {
  if (!activeSheet.value) return
  window.setTimeout(() => {
    updateSheetViewport()
    const active = document.activeElement as HTMLElement | null
    if (active && sheetRef.value?.contains(active)) {
      active.scrollIntoView?.({ block: 'nearest' })
    }
  }, 260)
}

function startSheetDrag(ev: PointerEvent) {
  sheetDragStartY = ev.clientY
  sheetDragPointerId = ev.pointerId
  try {
    ;(ev.currentTarget as HTMLElement).setPointerCapture?.(ev.pointerId)
  } catch {
    // ignore
  }
}

function onSheetDrag(ev: PointerEvent) {
  if (sheetDragPointerId !== ev.pointerId) return
  const delta = ev.clientY - sheetDragStartY
  sheetDragOffset.value = delta > 0 ? delta : 0
}

function endSheetDrag(ev: PointerEvent) {
  if (sheetDragPointerId !== ev.pointerId) return
  sheetDragPointerId = null
  const shouldClose = sheetDragOffset.value > 72
  sheetDragOffset.value = 0
  if (shouldClose) closeSheet()
}

function openSheet(name: Exclude<SheetName, null>) {
  updateSheetViewport()
  sheetDragOffset.value = 0
  sheetDragPointerId = null
  activeSheet.value = name
  syncPreviewAttachment()
  if (name === 'recording') initRecordingSheet()
  if (name === 'ai') {
    void refreshMessages()
      .then(() => {
        void nextTick(() => {
          const body = sheetBodyRef.value
          if (body) body.scrollTop = body.scrollHeight
        })
      })
      .catch(() => undefined)
  }
  if (name === 'export') {
    initExportForm()
    void loadRenders()
  }
}

function closeSheet() {
  if (activeSheet.value === 'recording' && recordingSaving.value) return
  cancelKeyframeDrag()
  sheetDragOffset.value = 0
  sheetDragPointerId = null
  if (activeSheet.value === 'recording') cleanupRecordingOnClose()
  else if (activeSheet.value === 'tts') cleanupTtsOnClose()
  else if (activeSheet.value === 'versions') versionConfirm.value = null
  activeSheet.value = null
  actionError.value = ''
  if (previewAttached.value) refreshPreviewRectSoon()
  syncPreviewAttachment()
}

function refreshPreviewRectSoon() {
  void nextTick(() => {
    if (previewAttached.value) previewUpdateRect()
    scheduleResizeSync()
  })
}

watch(
  [() => wb.value?.is_draft, () => wb.value?.draft_id, () => editLocked.value, actionError, notice],
  () => refreshPreviewRectSoon(),
)

function openAiSheet() {
  openSheet('ai')
}

function openExportSheet() {
  if (!hasVideoClips.value) return
  openSheet('export')
}

function openMediaSheet() {
  if (!canEditNow.value) return
  openSheet('media')
}

function openMusicSheet() {
  if (!canEditNow.value) return
  openSheet('music')
}

async function addMediaAsset(asset: WorkbenchAsset) {
  if (!canEditNow.value) return
  const before = new Set(allItems.value.map((i) => i.id))
  const ok = await applyOp('add_media', { asset_id: asset.asset_id, start_ms: Math.round(currentMs.value) })
  if (ok) {
    const added = allItems.value.find((i) => !before.has(i.id))
    if (added) selectedId.value = added.id
    closeSheet()
  }
}

async function addMusicBuiltin() {
  if (!canEditNow.value) return
  const before = new Set(allItems.value.map((i) => i.id))
  const ok = await applyOp('add_music', { kind: 'builtin_bgm', start_ms: Math.round(currentMs.value) })
  if (ok) {
    const added = allItems.value.find((i) => !before.has(i.id))
    if (added) selectedId.value = added.id
    closeSheet()
  }
}

async function addMusicAsset(asset: WorkbenchAsset) {
  if (!canEditNow.value) return
  const before = new Set(allItems.value.map((i) => i.id))
  const ok = await applyOp('add_music', { kind: 'asset', asset_id: asset.asset_id, start_ms: Math.round(currentMs.value) })
  if (ok) {
    const added = allItems.value.find((i) => !before.has(i.id))
    if (added) selectedId.value = added.id
    closeSheet()
  }
}

// --- P16 recording / TTS -----------------------------------------------------------------

function clamp01(value: number): number {
  if (!Number.isFinite(value)) return 0
  return Math.max(0, Math.min(1, value))
}

function defaultRecordingName(date = new Date()): string {
  const pad = (n: number) => String(n).padStart(2, '0')
  return `录音-${date.getFullYear()}${pad(date.getMonth() + 1)}${pad(date.getDate())}-${pad(date.getHours())}${pad(date.getMinutes())}${pad(date.getSeconds())}`
}

function normalizeRecordingState(raw: any): NativeRecordingState {
  const peaks = Array.isArray(raw?.peaks)
    ? raw.peaks.map((peak: unknown) => clamp01(Number(peak))).slice(-RECORDING_WAVE_BARS)
    : []
  const permission = ['granted', 'denied', 'permanently_denied', 'unknown'].includes(raw?.permission)
    ? (raw.permission as NativeRecordingState['permission'])
    : 'unknown'
  const numberOrZero = (value: unknown) => {
    const num = Number(value)
    return Number.isFinite(num) && num > 0 ? num : 0
  }
  return {
    state: typeof raw?.state === 'string' && raw.state ? raw.state : 'idle',
    recording_id: typeof raw?.recording_id === 'string' && raw.recording_id ? raw.recording_id : null,
    elapsed_ms: numberOrZero(raw?.elapsed_ms),
    duration_ms: numberOrZero(raw?.duration_ms),
    level: clamp01(Number(raw?.level)),
    peaks,
    size_bytes: numberOrZero(raw?.size_bytes),
    sample_rate: numberOrZero(raw?.sample_rate) || 48000,
    channels: numberOrZero(raw?.channels) || 1,
    max_duration_ms: numberOrZero(raw?.max_duration_ms) || 600000,
    error: typeof raw?.error === 'string' && raw.error ? raw.error : null,
    warning: typeof raw?.warning === 'string' && raw.warning ? raw.warning : null,
    permission,
    can_ask_again: raw?.can_ask_again === true,
  }
}

function parseRecordingState(raw: unknown): NativeRecordingState | null {
  let value: any = raw
  if (typeof raw === 'string') {
    const text = raw.trim()
    if (!text) return null
    try {
      value = JSON.parse(text)
    } catch {
      return null
    }
  }
  if (!value || typeof value !== 'object') return null
  return normalizeRecordingState(value)
}

const recordingPhase = computed(() => recordingState.value?.state || 'idle')
const recordingElapsedMs = computed(() => {
  const st = recordingState.value
  if (!st) return 0
  if (st.state === 'recording') return st.elapsed_ms || st.duration_ms || 0
  return st.duration_ms || st.elapsed_ms || 0
})
const recordingLevelPct = computed(() => Math.round(clamp01(Number(recordingState.value?.level) || 0) * 100))
const recordingPeaks = computed<number[]>(() => {
  const bars = new Array<number>(RECORDING_WAVE_BARS).fill(6)
  const recent = (recordingState.value?.peaks ?? []).slice(-RECORDING_WAVE_BARS)
  const offset = RECORDING_WAVE_BARS - recent.length
  recent.forEach((peak, index) => {
    bars[offset + index] = Math.max(6, Math.min(100, Math.round(clamp01(Number(peak)) * 100)))
  })
  return bars
})
const recordingHasTake = computed(() => {
  const st = recordingState.value
  if (!st?.recording_id) return false
  if (st.state === 'stopped') return true
  return st.state === 'interrupted' && (st.duration_ms > 0 || st.elapsed_ms > 0)
})
const recordingPreviewSrc = computed(() => {
  const id = recordingState.value?.recording_id
  return recordingHasTake.value && id ? recordingPreviewUrl(id) : ''
})
const recordingPermissionBlocked = computed(() => {
  const st = recordingState.value
  if (!st) return false
  return (
    st.state === 'permission_denied' ||
    st.permission === 'permanently_denied' ||
    (st.permission === 'denied' && !st.can_ask_again)
  )
})
const recordingCanAskAgain = computed(() => {
  const st = recordingState.value
  if (!st) return false
  return st.permission !== 'permanently_denied' && st.can_ask_again
})
const recordingPermissionMessage = computed(() => {
  const st = recordingState.value
  return st?.error || '需要麦克风权限才能录音'
})
const recordingWarning = computed(() => {
  const st = recordingState.value
  if (!st) return ''
  if (st.warning) return st.warning
  if (st.state === 'interrupted') return '录音被系统中断（如来电或其他应用占用麦克风）'
  return ''
})
const recordingNativeError = computed(() => {
  const st = recordingState.value
  return st?.state === 'error' ? st.error || '录音出错，请重新尝试' : ''
})
const recordingStatusLabel = computed(() => {
  switch (recordingPhase.value) {
    case 'requesting_permission':
      return '等待麦克风授权'
    case 'starting':
      return '正在启动录音'
    case 'recording':
      return '正在录音'
    case 'stopped':
      return '录音完成'
    case 'permission_denied':
      return '未获得麦克风权限'
    case 'error':
      return '录音出错'
    case 'interrupted':
      return '录音被中断'
    default:
      return '准备录音'
  }
})
const recordingMaxSeconds = computed(() => Math.round((recordingState.value?.max_duration_ms || 600000) / 1000))
const recordingFormatLabel = computed(() => {
  const st = recordingState.value
  const khz = Math.round((st?.sample_rate || 48000) / 1000)
  const channels = st?.channels || 1
  return `${khz} kHz · ${channels === 1 ? '单声道' : channels + ' 声道'}`
})
const recordingSizeBytes = computed(() => Math.max(0, Number(recordingState.value?.size_bytes) || 0))
const recordingCanOperate = computed(
  () => canEditNow.value && !recordingSaving.value && !recordingActionBusy.value && !recordingBridgeMissing.value,
)
const recordingCanSave = computed(() => canEditNow.value && !recordingSaving.value && recordingHasTake.value)
const recordingStopAllowed = computed(
  () => !recordingStopping.value && !recordingSaving.value && !recordingBridgeMissing.value,
)

function setRecordingState(next: NativeRecordingState) {
  recordingState.value = next
  if (recordingStopping.value && ['stopped', 'error', 'interrupted', 'permission_denied', 'idle'].includes(next.state)) {
    recordingStopping.value = false
  }
}

function pollRecordingState() {
  const bridge = nativeBridge()
  if (!bridge || typeof bridge.getRecordingState !== 'function') return
  try {
    const parsed = parseRecordingState(bridge.getRecordingState())
    if (parsed) setRecordingState(parsed)
  } catch {
    // Ignore transient bridge errors while polling; explicit actions surface errors.
  }
}

function shouldPollRecordingState(): boolean {
  if (recordingStopping.value) return true
  return ['requesting_permission', 'starting', 'recording'].includes(recordingPhase.value)
}

function stopRecordingPolling() {
  if (recordingPollTimer) clearInterval(recordingPollTimer)
  recordingPollTimer = null
}

function startRecordingPolling() {
  stopRecordingPolling()
  recordingPollTimer = setInterval(() => {
    if (activeSheet.value !== 'recording') {
      stopRecordingPolling()
      return
    }
    if (!shouldPollRecordingState()) return
    pollRecordingState()
  }, 100)
}

function initRecordingSheet() {
  stopRecordingPolling()
  recordingState.value = null
  recordingError.value = ''
  recordingSavedResult.value = null
  recordingSaving.value = false
  recordingActionBusy.value = false
  recordingStopping.value = false
  recordingStartMs.value = Math.max(0, Math.round(currentMs.value))
  recordingName.value = defaultRecordingName()
  const bridge = nativeBridge()
  const available =
    !!bridge && typeof bridge.startRecording === 'function' && typeof bridge.getRecordingState === 'function'
  recordingBridgeMissing.value = !available
  if (!available) {
    recordingError.value = '当前环境不支持原生录音，可使用配音或添加已有音频'
    return
  }
  pollRecordingState()
  startRecordingPolling()
}

function openRecordingSheet() {
  if (!canEditNow.value) return
  openSheet('recording')
}

function startNativeRecording() {
  if (!canEditNow.value || recordingActionBusy.value || recordingSaving.value) return
  const bridge = nativeBridge()
  if (!bridge || typeof bridge.startRecording !== 'function') {
    recordingBridgeMissing.value = true
    recordingError.value = '当前环境不支持原生录音，可使用配音或添加已有音频'
    return
  }
  recordingActionBusy.value = true
  recordingError.value = ''
  recordingSavedResult.value = null
  recordingStopping.value = false
  try {
    const parsed = parseRecordingState(bridge.startRecording())
    if (parsed) setRecordingState(parsed)
    else pollRecordingState()
  } catch (error) {
    recordingError.value =
      error instanceof Error && error.message ? error.message : '无法开始录音，请检查麦克风权限或稍后重试'
  } finally {
    recordingActionBusy.value = false
  }
}

function stopNativeRecording() {
  if (!recordingStopAllowed.value) return
  const bridge = nativeBridge()
  if (!bridge || typeof bridge.stopRecording !== 'function') {
    recordingError.value = '当前环境不支持原生录音'
    return
  }
  recordingError.value = ''
  try {
    const parsed = parseRecordingState(bridge.stopRecording())
    if (parsed) {
      recordingStopping.value = !['stopped', 'error', 'interrupted', 'permission_denied', 'idle'].includes(parsed.state)
      setRecordingState(parsed)
    } else {
      recordingStopping.value = true
    }
  } catch {
    recordingError.value = '停止录音失败，请重试'
  }
}

function rerecordNative() {
  if (!canEditNow.value || recordingActionBusy.value || recordingSaving.value) return
  const bridge = nativeBridge()
  const oldId = recordingState.value?.recording_id || ''
  recordingError.value = ''
  recordingStopping.value = false
  recordingSavedResult.value = null
  if (oldId) {
    try {
      if (bridge && typeof bridge.cancelRecording === 'function') bridge.cancelRecording(oldId)
    } catch {
      // Best-effort cleanup of the discarded take.
    }
  }
  recordingState.value = null
  startNativeRecording()
}

async function saveRecordingAndInsert() {
  if (!canEditNow.value || recordingSaving.value) return
  const st = recordingState.value
  const recordingId = st?.recording_id || ''
  if (!recordingId) {
    recordingError.value = '没有可保存的录音，请先录音'
    return
  }
  const name = recordingName.value.trim()
  if (!name) {
    recordingError.value = '录音名称不能为空'
    return
  }
  recordingError.value = ''
  recordingSaving.value = true
  try {
    let saved = recordingSavedResult.value
    if (!saved) {
      saved = await saveRecording(projectId.value, { recording_id: recordingId, name })
      recordingSavedResult.value = saved
    }
    const before = new Set(allItems.value.map((i) => i.id))
    const ok = await applyOp('add_audio', {
      asset_id: saved.asset_id,
      start_ms: Math.max(0, Math.round(recordingStartMs.value)),
      duration_ms: saved.duration_ms,
    })
    if (!ok) {
      recordingError.value =
        (actionError.value ? actionError.value + '；' : '') +
        '录音已保存为项目素材，但插入音频轨失败，可关闭后手动添加该素材'
      return
    }
    const added = allItems.value.find((i) => !before.has(i.id))
    if (added) selectedId.value = added.id
    try {
      const bridge = nativeBridge()
      if (bridge && typeof bridge.cancelRecording === 'function') bridge.cancelRecording(recordingId)
    } catch {
      // Temp take already moved into the project; cleanup is best effort.
    }
    recordingSaving.value = false
    recordingState.value = null
    closeSheet()
    showNotice(`录音已插入音频轨（${(Number(saved.duration_ms || 0) / 1000).toFixed(1)} 秒）`)
  } catch (error) {
    recordingError.value = error instanceof Error && error.message ? error.message : extractErrorMessage(error)
  } finally {
    recordingSaving.value = false
  }
}

function openRecordingAppSettings() {
  const bridge = nativeBridge()
  try {
    if (bridge && typeof bridge.openAppSettings === 'function') {
      bridge.openAppSettings()
    } else {
      recordingError.value = '当前环境无法打开系统设置，请手动在系统设置中开启麦克风权限'
    }
  } catch {
    recordingError.value = '无法打开系统设置，请手动在系统设置中开启麦克风权限'
  }
}

function cleanupRecordingOnClose() {
  stopRecordingPolling()
  const st = recordingState.value
  const recordingId = st?.recording_id || ''
  try {
    if (st && !recordingSaving.value) {
      const bridge = nativeBridge()
      if (bridge && typeof bridge.cancelRecording === 'function') bridge.cancelRecording(recordingId)
    }
  } catch {
    // Ignore native cleanup failures when closing the sheet.
  }
  recordingState.value = null
  recordingError.value = ''
  recordingSavedResult.value = null
  recordingStopping.value = false
  recordingActionBusy.value = false
  recordingName.value = ''
}

function handlePageUnload() {
  if (recordingSaving.value) return
  const st = recordingState.value
  if (!st) return
  try {
    const bridge = nativeBridge()
    if (bridge && typeof bridge.cancelRecording === 'function') bridge.cancelRecording(st.recording_id || '')
  } catch {
    // Best effort before page unload.
  }
}

function openTtsSheet(fromSelectedText = false) {
  if (!canEditNow.value) return
  const item = fromSelectedText ? selectedItem.value : null
  const fromText = item && item.kind === 'text' ? item : null
  ttsRequestSeq += 1
  ttsBusy.value = false
  ttsError.value = ''
  ttsNeedsSettings.value = false
  ttsText.value = fromText ? (fromText.content || '').trim().slice(0, TTS_TEXT_MAX) : ''
  ttsVoice.value = 'mimo_default'
  ttsStyle.value = ''
  ttsStartMs.value = fromText
    ? Math.max(0, Math.round(fromText.timeline_start_ms))
    : Math.max(0, Math.round(currentMs.value))
  ttsFromTextItemId.value = fromText ? fromText.id : null
  openSheet('tts')
}

function cleanupTtsOnClose() {
  ttsRequestSeq += 1
  ttsBusy.value = false
  ttsError.value = ''
  ttsNeedsSettings.value = false
  ttsFromTextItemId.value = null
}

async function generateTts() {
  if (!canEditNow.value || ttsBusy.value) return
  const text = ttsText.value.trim()
  if (!text) {
    ttsError.value = '请输入要朗读的文字'
    return
  }
  if (text.length > TTS_TEXT_MAX) {
    ttsError.value = `朗读文字最多 ${TTS_TEXT_MAX} 字`
    return
  }
  const style = ttsStyle.value.trim()
  if (style.length > TTS_STYLE_MAX) {
    ttsError.value = `风格描述最多 ${TTS_STYLE_MAX} 字`
    return
  }
  const payload: TtsPayload = { text, voice: ttsVoice.value }
  if (style) payload.style = style
  const token = ++ttsRequestSeq
  ttsBusy.value = true
  ttsError.value = ''
  ttsNeedsSettings.value = false
  try {
    const result = await synthesizeTts(projectId.value, payload)
    if (token !== ttsRequestSeq || activeSheet.value !== 'tts') return
    const before = new Set(allItems.value.map((i) => i.id))
    const ok = await applyOp('add_audio', {
      asset_id: result.asset_id,
      start_ms: Math.max(0, Math.round(ttsStartMs.value)),
      duration_ms: result.duration_ms,
    })
    if (token !== ttsRequestSeq || activeSheet.value !== 'tts') return
    if (!ok) {
      ttsError.value = actionError.value || '配音已生成，但插入音频轨失败'
      return
    }
    const added = allItems.value.find((i) => !before.has(i.id))
    if (added) selectedId.value = added.id
    closeSheet()
    showNotice(`配音已插入音频轨（${(Number(result.duration_ms || 0) / 1000).toFixed(1)} 秒）`)
  } catch (error) {
    if (token !== ttsRequestSeq) return
    ttsError.value = error instanceof Error && error.message ? error.message : extractErrorMessage(error)
    const status = (error as any)?.status
    ttsNeedsSettings.value = status === 503 || ttsError.value.includes('未配置')
  } finally {
    if (token === ttsRequestSeq) ttsBusy.value = false
  }
}

function openSettingsFromTts() {
  closeSheet()
  void router.push({ name: 'settings' })
}

// --- AI director -------------------------------------------------------------------------

function isTerminal(status: string): boolean {
  return ['completed', 'failed', 'cancelled'].includes(status)
}

function stopPolling() {
  if (pollTimer) clearInterval(pollTimer)
  pollTimer = null
}

function startPolling() {
  stopPolling()
  pollTimer = setInterval(() => {
    void pollOnce()
  }, 1200)
}

async function pollOnce() {
  const current = turn.value
  if (!current || polling) return
  polling = true
  try {
    const job = await apiGet<AgentTurn>(`/projects/${projectId.value}/agent/turns/${current.turn_id}`)
    turn.value = job
    const ev = await apiGet<{ events: AgentEvent[] }>(
      `/projects/${projectId.value}/agent/turns/${current.turn_id}/events?since_seq=${lastSeq.value}`,
    )
    for (const item of ev.events) {
      lastSeq.value = Math.max(lastSeq.value, item.seq)
      steps.value = [...steps.value, item]
    }
    if (isTerminal(job.status)) {
      stopPolling()
      if (job.status === 'failed') actionError.value = job.error_message || 'AI 任务失败'
      if (job.status === 'cancelled') showNotice('已取消本次 AI 任务')
      await refreshMessages().catch(() => undefined)
      await loadWorkbench()
    }
  } catch {
    // keep polling on transient errors
  } finally {
    polling = false
  }
}

async function refreshMessages() {
  if (!sessionId.value) return
  const data = await apiGet<{
    session_id: string
    active_draft_id: string | null
    current_turn_id: string | null
    messages: AgentMessage[]
  }>(`/projects/${projectId.value}/agent/sessions/${sessionId.value}/messages`)
  messages.value = data.messages
}

async function initAgentSession() {
  if (!projectId.value) return
  try {
    const session = await apiPost<{ session_id: string; active_draft_id: string | null; current_turn_id: string | null }>(
      `/projects/${projectId.value}/agent/sessions`,
    )
    sessionId.value = session.session_id
    await refreshMessages()
    const data = await apiGet<{ current_turn_id: string | null }>(
      `/projects/${projectId.value}/agent/sessions/${session.session_id}/messages`,
    )
    if (data.current_turn_id) {
      const job = await apiGet<AgentTurn>(`/projects/${projectId.value}/agent/turns/${data.current_turn_id}`)
      if (!isTerminal(job.status)) {
        turn.value = job
        steps.value = []
        lastSeq.value = 0
        const ev = await apiGet<{ events: AgentEvent[] }>(
          `/projects/${projectId.value}/agent/turns/${job.turn_id}/events?since_seq=0`,
        )
        for (const item of ev.events) {
          lastSeq.value = Math.max(lastSeq.value, item.seq)
          steps.value = [...steps.value, item]
        }
        startPolling()
      }
    }
  } catch {
    // AI chat unavailable does not block manual editing
  }
}

async function sendAi() {
  const text = inputText.value.trim()
  if (!text || sending.value || turnActive.value || !sessionId.value) return
  if (wb.value?.is_draft) {
    const ok = window.confirm('发送给 AI 会以正式时间线重新出草稿并替换当前草稿（含手动修改），继续吗？')
    if (!ok) return
  }
  actionError.value = ''
  sending.value = true
  const clientMessageId = `c${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`
  try {
    pausePlayback()
    const res = await apiPost<{ turn_id: string; session_id: string; status: string; duplicate: boolean }>(
      `/projects/${projectId.value}/agent/sessions/${sessionId.value}/messages`,
      { text, client_message_id: clientMessageId },
    )
    inputText.value = ''
    steps.value = []
    lastSeq.value = 0
    turn.value = { turn_id: res.turn_id, status: res.status, stage: null, draft_id: null }
    messages.value = [
      ...messages.value,
      { id: `local-${clientMessageId}`, role: 'user', text, created_at: new Date().toISOString() },
    ]
    startPolling()
  } catch (error) {
    actionError.value = errText(error)
    void loadWorkbench()
  } finally {
    sending.value = false
  }
}

async function cancelTurn() {
  const current = turn.value
  if (!current || !turnActive.value) return
  try {
    turn.value = await apiPost<AgentTurn>(`/projects/${projectId.value}/agent/turns/${current.turn_id}/cancel`)
    showNotice('已请求取消，等待任务停止…')
  } catch (error) {
    actionError.value = errText(error)
  }
}

function roleLabel(role: string): string {
  return role === 'user' ? '你' : '导演'
}

function turnStatusText(current: AgentTurn | null): string {
  if (!current) return ''
  if (current.status === 'queued') return '排队中…'
  if (current.status === 'running') return current.stage === 'editor' ? '剪辑执行中…' : '导演思考中…'
  if (current.status === 'completed') return '已完成'
  if (current.status === 'failed') return '失败'
  if (current.status === 'cancelled') return '已取消'
  return current.status
}

function eventText(ev: AgentEvent): string {
  const p = ev.payload || {}
  switch (ev.event) {
    case 'turn.started':
      return '开始处理你的消息'
    case 'director.step':
      return `导演第 ${p.step ?? '?'} 步：${p.action === 'tool' ? `调用 ${p.tool || '工具'}` : p.action === 'emit' ? `产出 ${p.tool || '产物'}` : p.action || '决策'}`
    case 'director.tool':
      return `导演调用 ${p.tool || '工具'} · ${p.ok ? '成功' : '失败'}`
    case 'draft.updated':
      return `草稿已更新（第 ${p.revision ?? '?'} 版）`
    case 'subtitles.generated':
      return `生成字幕 ${p.created ?? 0} 条`
    case 'draft.ready':
      return `草稿就绪：${p.summary || ''}`
    case 'turn.completed':
      return '任务完成'
    case 'turn.failed':
      return `任务失败：${p.error_message || p.error_code || ''}`
    case 'turn.cancelled':
      return '任务已取消'
    default:
      return ev.event
  }
}

async function keepDraft() {
  const did = wb.value?.draft_id || wb.value?.active_draft_id
  if (!did || draftBusy.value) return
  draftBusy.value = true
  actionError.value = ''
  try {
    pausePlayback()
    await apiPost(`/projects/${projectId.value}/agent/drafts/${did}/keep`)
    showNotice('已保留并写入正式时间线')
    selectedId.value = null
    await loadWorkbench()
    if (sessionId.value) await refreshMessages().catch(() => undefined)
  } catch (error) {
    actionError.value = errText(error)
  } finally {
    draftBusy.value = false
  }
}

async function discardDraft() {
  const did = wb.value?.draft_id || wb.value?.active_draft_id
  if (!did || draftBusy.value) return
  draftBusy.value = true
  actionError.value = ''
  try {
    pausePlayback()
    await apiPost(`/projects/${projectId.value}/agent/drafts/${did}/discard`)
    showNotice('已丢弃草稿，恢复正式时间线')
    selectedId.value = null
    await loadWorkbench()
    if (sessionId.value) await refreshMessages().catch(() => undefined)
  } catch (error) {
    actionError.value = errText(error)
  } finally {
    draftBusy.value = false
  }
}

// --- export ------------------------------------------------------------------------------

function stopRenderPolling() {
  if (renderPollTimer) clearInterval(renderPollTimer)
  renderPollTimer = null
}

function startRenderPolling() {
  if (renderPollTimer) return
  renderPollTimer = setInterval(() => {
    void pollRenderOnce()
  }, 1000)
}

function upsertRenderJob(job: RenderJob) {
  const index = renderJobs.value.findIndex((entry) => entry.render_id === job.render_id)
  if (index >= 0) renderJobs.value.splice(index, 1, job)
  else renderJobs.value.unshift(job)
  renderJobs.value.sort(
    (a, b) =>
      (b.created_at || '').localeCompare(a.created_at || '') ||
      b.render_id.localeCompare(a.render_id),
  )
  if (renderHistorySelected.value?.render_id === job.render_id) {
    renderHistorySelected.value = job
  }
}

async function pollRenderOnce() {
  const current = renderJob.value
  if (!current || renderPolling) return
  renderPolling = true
  try {
    const job = await apiGet<RenderJob>(`/projects/${projectId.value}/renders/${current.render_id}`)
    renderJob.value = job
    upsertRenderJob(job)
    if (!['queued', 'running'].includes(job.status)) {
      stopRenderPolling()
      if (job.status === 'failed') renderError.value = job.error || '导出失败'
      if (job.status === 'cancelled') showNotice('已取消导出')
      if (job.status === 'succeeded') {
        showNotice(`导出完成：${job.width || ''}×${job.height || ''} · ${formatBytes(job.file_size_bytes || 0)}`)
      }
    }
  } catch {
    // keep polling on transient errors
  } finally {
    renderPolling = false
  }
}

async function loadRenders() {
  try {
    const jobs = await apiGet<RenderJob[]>(`/projects/${projectId.value}/renders`)
    renderJobs.value = jobs
    if (jobs.length) {
      const latest = jobs[0]
      if (!renderJob.value || renderJob.value.render_id !== latest.render_id) renderJob.value = latest
      if (renderHistorySelected.value) {
        const refreshed = jobs.find((entry) => entry.render_id === renderHistorySelected.value?.render_id)
        renderHistorySelected.value = refreshed || null
      }
      if (['queued', 'running'].includes(latest.status)) startRenderPolling()
    } else {
      renderJob.value = null
      renderHistorySelected.value = null
    }
  } catch {
    // ignore
  }
}

function initExportForm() {
  exportQuality.value = 'standard'
  exportBitrateMode.value = 'auto'
  exportRangeEnabled.value = false
  exportRangeStartSec.value = 0
  exportRangeEndSec.value = Number((Math.max(0, durationMs.value) / 1000).toFixed(3))
  exportCoverMode.value = 'none'
  exportCoverFrameMode.value = 'first'
  exportCoverAssetId.value = ''
  exportCoverId.value = ''
  exportCoverPreviewUrl.value = ''
  exportCoverError.value = ''
  renderHistorySelected.value = null
  renderError.value = ''
}

function setExportCoverMode(mode: 'none' | 'frame' | 'image', frameMode: 'first' | 'playhead' = 'first') {
  if (renderActive.value) return
  exportCoverMode.value = mode
  if (mode === 'frame') exportCoverFrameMode.value = frameMode
  if (mode !== 'image') exportCoverPreviewUrl.value = ''
  exportCoverError.value = ''
}

function coverUploadUrl(coverId: string): string {
  return `/api/projects/${encodeURIComponent(projectId.value)}/renders/covers/${encodeURIComponent(coverId)}/file`
}

function applyCoverId(coverId: string, assetId = '') {
  exportCoverId.value = coverId
  exportCoverAssetId.value = assetId
  exportCoverMode.value = 'image'
  exportCoverPreviewUrl.value = `${coverUploadUrl(coverId)}?v=${Date.now()}`
  exportCoverError.value = ''
}

async function pickProjectCover(asset: WorkbenchAsset) {
  if (coverUploadBusy.value || renderActive.value) return
  coverUploadBusy.value = true
  exportCoverError.value = ''
  try {
    const result = await apiPost<{ cover_id: string }>(
      `/projects/${projectId.value}/renders/covers/from-asset`,
      { asset_id: asset.asset_id },
    )
    applyCoverId(result.cover_id, asset.asset_id)
  } catch (error) {
    exportCoverError.value = errText(error)
  } finally {
    coverUploadBusy.value = false
  }
}

function chooseCoverFile() {
  if (coverUploadBusy.value || renderActive.value) return
  coverFileInputRef.value?.click()
}

async function onCoverFileChange(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file || coverUploadBusy.value) return
  coverUploadBusy.value = true
  exportCoverError.value = ''
  try {
    const form = new FormData()
    form.append('file', file)
    const { data } = await apiClient.post<{ cover_id: string }>(
      `/projects/${projectId.value}/renders/covers`,
      form,
    )
    applyCoverId(data.cover_id)
  } catch (error) {
    exportCoverError.value = errText(error)
  } finally {
    coverUploadBusy.value = false
  }
}

function useRangeStartFromPlayhead() {
  const endSec = Number(exportRangeEndSec.value) || 0
  const startSec = Math.min(currentMs.value / 1000, Math.max(0, endSec - 0.001))
  exportRangeStartSec.value = Number(startSec.toFixed(3))
  exportRangeEnabled.value = true
}

function useRangeEndFromPlayhead() {
  const startSec = Number(exportRangeStartSec.value) || 0
  const endSec = Math.max(currentMs.value / 1000, startSec + 0.001)
  exportRangeEndSec.value = Number(endSec.toFixed(3))
  exportRangeEnabled.value = true
}

function renderRangeText(job: RenderJob): string {
  const start = Number(job.start_ms || 0)
  const end = job.end_ms == null ? null : Number(job.end_ms)
  const total = job.timeline_duration_ms == null ? null : Number(job.timeline_duration_ms)
  if (start <= 0 && (end == null || total == null || end >= total)) return '整条'
  if (end == null) return `${formatClock(start)}–结尾`
  return `${formatClock(start)}–${formatClock(end)}`
}

function renderJobFileSrc(job: RenderJob): string {
  if (!job.file_url) return ''
  return `${job.file_url}?v=${encodeURIComponent(job.finished_at || job.render_id)}`
}

function renderJobCoverSrc(job: RenderJob): string {
  if (!job.cover_url) return ''
  return `${job.cover_url}?v=${encodeURIComponent(job.finished_at || job.render_id)}`
}

function viewRenderJob(job: RenderJob) {
  renderHistorySelected.value =
    renderHistorySelected.value?.render_id === job.render_id ? null : job
}

function shareRenderJob(job: RenderJob) {
  const bridge = nativeBridge()
  if (!bridge || typeof bridge.shareRender !== 'function') {
    showNotice('当前环境不支持系统分享')
    return
  }
  try {
    const result = String(bridge.shareRender(projectId.value, job.render_id) || '')
    showNotice(result === 'ok' ? '已打开系统分享面板' : result || '分享失败')
  } catch (error) {
    showNotice('分享失败：' + (error instanceof Error ? error.message : String(error)))
  }
}

function saveRenderJob(job: RenderJob) {
  const bridge = nativeBridge()
  if (!bridge || typeof bridge.saveRenderToGallery !== 'function') {
    showNotice('当前环境不支持保存到相册')
    return
  }
  try {
    const result = String(bridge.saveRenderToGallery(projectId.value, job.render_id) || '')
    showNotice(result === 'ok' ? '已保存到相册 Movies/StoryForge' : result || '保存失败')
  } catch (error) {
    showNotice('保存失败：' + (error instanceof Error ? error.message : String(error)))
  }
}

async function deleteRenderJob(job: RenderJob) {
  if (deleteRenderBusyId.value) return
  if (job.status === 'queued' || job.status === 'running') return
  deleteRenderBusyId.value = job.render_id
  renderError.value = ''
  try {
    await apiClient.delete(`/projects/${projectId.value}/renders/${job.render_id}`)
    renderJobs.value = renderJobs.value.filter((entry) => entry.render_id !== job.render_id)
    if (renderHistorySelected.value?.render_id === job.render_id) {
      renderHistorySelected.value = null
    }
    if (renderJob.value?.render_id === job.render_id) {
      stopRenderPolling()
      renderJob.value = renderJobs.value[0] || null
    }
    showNotice('已删除导出记录')
  } catch (error) {
    renderError.value = errText(error)
  } finally {
    deleteRenderBusyId.value = ''
  }
}

async function startExport() {
  const state = wb.value
  if (!state || renderBusy.value || renderActive.value || !hasVideoClips.value) return
  if (editLocked.value && !renderActive.value) return
  if (!exportRangeValid.value) {
    renderError.value = '导出区间的结束时间必须大于开始时间'
    return
  }
  if (!exportCoverReady.value) {
    renderError.value = '请先选择封面图片素材或从相册上传'
    return
  }
  renderBusy.value = true
  renderError.value = ''
  actionError.value = ''
  try {
    pausePlayback()
    const body: Record<string, any> = {
      bgm: false,
      subtitles: true,
      quality: exportQuality.value,
      fps: exportFps.value,
    }
    if (exportBitrateMode.value !== 'auto') body.video_bitrate_kbps = Number(exportBitrateMode.value)
    if (state.draft_id) body.draft_id = state.draft_id
    if (exportRangeEnabled.value) {
      body.start_ms = exportRangeResolved.value.startMs
      body.end_ms = exportRangeResolved.value.endMs
    }
    if (exportCoverMode.value === 'frame') {
      body.cover = { mode: 'frame', time_ms: exportCoverTimeMs.value }
    } else if (exportCoverMode.value === 'image') {
      body.cover = { mode: 'image', cover_id: exportCoverId.value }
    }
    const job = await apiPost<RenderJob>(`/projects/${projectId.value}/renders`, body)
    renderJob.value = job
    upsertRenderJob(job)
    startRenderPolling()
  } catch (error) {
    renderError.value = errText(error)
  } finally {
    renderBusy.value = false
  }
}

async function cancelExport() {
  const current = renderJob.value
  if (!current || !renderActive.value) return
  try {
    renderJob.value = await apiPost<RenderJob>(`/projects/${projectId.value}/renders/${current.render_id}/cancel`)
  } catch (error) {
    renderError.value = errText(error)
  }
}

// --- lifecycle ---------------------------------------------------------------------------

function goBack() {
  void router.push({ name: 'project-detail', params: { projectId: projectId.value } })
}

function scheduleResizeSync() {
  if (resizeTimer) clearTimeout(resizeTimer)
  resizeTimer = setTimeout(() => {
    resizeTimer = null
    measureViewport()
    if (previewAttached.value) previewUpdateRect()
  }, 120)
}

function handleResume() {
  measureViewport()
  if (previewAttached.value) previewUpdateRect()
  if (playing.value) {
    const st = parsePreviewState()
    if (st && !st.isPlaying) {
      playing.value = false
      stopPreviewTimers()
      if (typeof st.positionMs === 'number') setPlayhead(Number(st.positionMs) || 0)
      startPreviewWatch()
    } else if (st) {
      syncPlaybackClock(st, performance.now())
    }
  }
  if (turnActive.value) void pollOnce()
  else void refreshMessages().catch(() => undefined)
  if (activeSheet.value === 'recording') pollRecordingState()
  void loadWorkbench()
}

watch(projectId, (next, prev) => {
  if (!next || next === prev) return
  selectedId.value = null
  wb.value = null
  loadError.value = ''
  currentMs.value = 0
  stopPreviewTimersAndDetach()
  void (async () => {
    loading.value = true
    await loadWorkbench()
    loading.value = false
    await nextTick()
    measureViewport()
    alignScrollTo(0)
    syncPreviewAttachment(true)
    void initAgentSession()
    void loadRenders()
  })()
})

onMounted(() => {
  window.addEventListener('storyforge:resume', handleResume)
  window.addEventListener('beforeunload', handlePageUnload)
  window.addEventListener(PREVIEW_TRANSFORM_EVENT, onPreviewTransformEvent)
  window.addEventListener('pointermove', onGlobalPointerMove, { passive: false })
  window.addEventListener('pointerup', onGlobalPointerUp)
  window.addEventListener('pointercancel', onGlobalPointerUp)
  window.addEventListener('resize', scheduleResizeSync)
  window.addEventListener('orientationchange', scheduleResizeSync)
  window.addEventListener('resize', handleSheetViewportChange)
  window.addEventListener('focusin', handleSheetFocusIn)
  ;(window as any).visualViewport?.addEventListener?.('resize', handleSheetViewportChange)
  ;(window as any).visualViewport?.addEventListener?.('scroll', handleSheetViewportChange)
  if (projectId.value) void store.loadProject(projectId.value)
  void getMobileSettings()
    .then((value) => {
      settings.value = value
    })
    .catch(() => undefined)
  void (async () => {
    loading.value = true
    await loadWorkbench()
    loading.value = false
    await nextTick()
    measureViewport()
    alignScrollTo(currentMs.value)
    const scrollEl = scrollRef.value
    if (scrollEl) {
      scrollEl.addEventListener('touchstart', onScrollTouchStart, { passive: true })
      scrollEl.addEventListener('touchmove', onScrollTouchMove, { passive: false })
      scrollEl.addEventListener('touchend', onScrollTouchEnd, { passive: true })
      scrollEl.addEventListener('touchcancel', onScrollTouchEnd, { passive: true })
    }
    if (previewHostRef.value && typeof ResizeObserver !== 'undefined') {
      resizeObserver = new ResizeObserver(() => scheduleResizeSync())
      resizeObserver.observe(previewHostRef.value)
    }
    syncPreviewAttachment(true)
    void initAgentSession()
    void loadRenders()
  })()
})

onBeforeUnmount(() => {
  cleanupRecordingOnClose()
  cleanupTtsOnClose()
  stopRecordingPolling()
  window.removeEventListener('beforeunload', handlePageUnload)
  stopPolling()
  stopRenderPolling()
  stopPreviewTimers()
  if (rebuildTimer) clearTimeout(rebuildTimer)
  if (scrubTimer) clearTimeout(scrubTimer)
  if (endScrubTimer) clearTimeout(endScrubTimer)
  if (scrollRaf !== null) cancelAnimationFrame(scrollRaf)
  if (seekRaf !== null) cancelAnimationFrame(seekRaf)
  if (longPressTimer) clearTimeout(longPressTimer)
  if (resizeTimer) clearTimeout(resizeTimer)
  if (noticeTimer) clearTimeout(noticeTimer)
  if (programmaticTimer) clearTimeout(programmaticTimer)
  cancelReorder()
  cancelKeyframeDrag()
  resetPreviewTransformGestures()
  window.removeEventListener('storyforge:resume', handleResume)
  window.removeEventListener(PREVIEW_TRANSFORM_EVENT, onPreviewTransformEvent)
  window.removeEventListener('pointermove', onGlobalPointerMove)
  window.removeEventListener('pointerup', onGlobalPointerUp)
  window.removeEventListener('pointercancel', onGlobalPointerUp)
  window.removeEventListener('resize', scheduleResizeSync)
  window.removeEventListener('orientationchange', scheduleResizeSync)
  window.removeEventListener('resize', handleSheetViewportChange)
  window.removeEventListener('focusin', handleSheetFocusIn)
  ;(window as any).visualViewport?.removeEventListener?.('resize', handleSheetViewportChange)
  ;(window as any).visualViewport?.removeEventListener?.('scroll', handleSheetViewportChange)
  window.removeEventListener('pointermove', onTrimMove)
  window.removeEventListener('pointerup', onTrimEnd)
  window.removeEventListener('pointercancel', onTrimEnd)
  resizeObserver?.disconnect()
  resizeObserver = null
  const scrollEl = scrollRef.value
  if (scrollEl) {
    scrollEl.removeEventListener('touchstart', onScrollTouchStart)
    scrollEl.removeEventListener('touchmove', onScrollTouchMove)
    scrollEl.removeEventListener('touchend', onScrollTouchEnd)
    scrollEl.removeEventListener('touchcancel', onScrollTouchEnd)
  }
  stopPreviewTimersAndDetach()
})
</script>

<template>
  <div class="android-page editor-page workbench">
    <header class="wb-topbar">
      <button type="button" class="wb-icon-btn" aria-label="返回" @click="goBack">←</button>
      <div class="wb-top-title">
        <span class="wb-title-text">{{ project?.name || wb?.name || 'AI 剪辑' }}</span>
        <span class="wb-draft-badge" :class="{ 'is-draft': wb?.is_draft }">{{ wb?.is_draft ? '草稿' : '正式' }}</span>
      </div>
      <div class="wb-top-actions">
        <button type="button" class="wb-top-btn" :class="{ 'is-running': turnActive }" @click="openAiSheet">
          {{ turnActive ? 'AI 执行中…' : 'AI 剪辑' }}
        </button>
        <button type="button" class="wb-top-btn is-accent" :disabled="!hasVideoClips" @click="openExportSheet">导出</button>
      </div>
    </header>

    <div v-if="editLocked" class="wb-lock-banner">
      <span class="wb-lock-dot"></span>
      <span>{{ lockMessage }}</span>
    </div>

    <div v-if="wb?.is_draft && wb.draft_id" class="wb-draft-bar">
      <span>当前为草稿（已自动保存，未写入正式时间线）</span>
      <div class="wb-draft-actions">
        <button type="button" class="wb-mini-btn is-accent" :disabled="draftBusy || turnActive" @click="keepDraft">保留到时间线</button>
        <button type="button" class="wb-mini-btn" :disabled="draftBusy || turnActive" @click="discardDraft">丢弃</button>
      </div>
    </div>

    <div v-if="actionError || notice" class="wb-message" :class="{ 'is-error': !!actionError }">
      <span>{{ actionError || notice }}</span>
      <button type="button" class="wb-message-close" @click="actionError = ''; notice = ''">×</button>
    </div>

    <div v-if="loading && !wb" class="wb-loading">
      <div class="android-spinner"></div>
      <span>正在读取时间线…</span>
    </div>
    <div v-else-if="loadError && !wb" class="wb-loading">
      <span class="wb-load-error">{{ loadError }}</span>
      <button type="button" class="wb-mini-btn" @click="loadWorkbench">重试</button>
    </div>

    <template v-else-if="wb">
      <section class="wb-preview-stage">
        <div ref="previewHostRef" class="wb-preview-host">
          <div v-if="previewError" class="wb-preview-error">
            <p>{{ previewError }}</p>
            <button type="button" class="wb-mini-btn is-accent" @click="retryPreview">重试预览</button>
          </div>
          <div v-else-if="!previewAttached" class="wb-preview-placeholder">
            <span>{{ activeSheet && activeSheet !== 'filter' ? '预览已暂停（关闭面板后恢复）' : '正在准备预览…' }}</span>
          </div>
          <div v-else class="wb-preview-fallback-bg"></div>
        </div>
        <div class="wb-transport">
          <button type="button" class="wb-play-btn" :disabled="!hasVideoClips" @click="togglePlay">
            {{ playing ? '暂停' : '播放' }}
          </button>
          <span class="wb-time">{{ formatClock(currentMs) }} / {{ formatClock(durationMs) }}</span>
          <span class="wb-transport-hint">{{ playing ? '播放中 · 时间线自动跟随' : '拖动时间线预览画面' }}</span>
        </div>
      </section>

      <section class="wb-timeline-area">
        <div class="wb-timeline-head">
          <span class="wb-timeline-title">时间线</span>
          <span class="wb-timeline-hint">双指缩放 · 长按片段拖动排序</span>
          <span v-if="audioSoloActive" class="wb-timeline-solo-hint">独奏中</span>
          <button type="button" class="wb-timeline-markers-btn" @click="openMarkersSheet">标记{{ markers.length ? `(${markers.length})` : '' }}</button>
          <div class="wb-zoom">
            <button type="button" class="wb-zoom-btn" aria-label="缩小" @click="zoomBy(0.8)">−</button>
            <span class="wb-zoom-val">{{ Math.round(pxPerSec) }}px/s</span>
            <button type="button" class="wb-zoom-btn" aria-label="放大" @click="zoomBy(1.25)">＋</button>
          </div>
        </div>

        <div
          ref="viewportRef"
          class="wb-timeline-viewport"
          @contextmenu.prevent
        >
          <div ref="scrollRef" class="wb-timeline-scroll" @scroll="onScroll">
            <div class="wb-timeline-content" :style="{ width: contentWidthPx + 'px' }">
              <div class="wb-ruler-row">
                <div
                  v-for="tick in ticks"
                  :key="tick.ms"
                  class="wb-tick"
                  :style="{ left: tick.left + 'px' }"
                >
                  <span class="wb-tick-label">{{ tick.label }}</span>
                </div>
                <button
                  v-for="marker in markers"
                  :key="marker.id"
                  type="button"
                  class="wb-marker-flag"
                  :class="'is-marker-' + normalizeMarkerColor(marker.color)"
                  :style="{ left: markerLeftPx(marker) + 'px' }"
                  :title="`${marker.name || '标记'} · ${markerTimeLabel(marker.time_ms)}`"
                  :aria-label="`跳转到标记 ${marker.name || '标记'}`"
                  @click.stop="jumpToMarker(marker)"
                ></button>
              </div>

              <div v-for="track in orderedTracks" :key="track.id" class="wb-track-row" :class="'is-' + track.type">
                <div
                  class="wb-track-label"
                  :class="{
                    'is-locked': !!track.state?.locked,
                    'is-muted': !!track.state?.muted,
                    'is-solo': !!track.state?.solo,
                    'is-hidden': !!track.state?.hidden,
                  }"
                  role="button"
                  tabindex="0"
                  :title="`${track.name || trackShortLabel(track)} · 点击设置轨道状态`"
                  :aria-label="`轨道 ${track.name || trackShortLabel(track)} 状态设置`"
                  @click.stop="openTrackSheet(track)"
                  @keydown.enter.prevent="openTrackSheet(track)"
                  @keydown.space.prevent="openTrackSheet(track)"
                >
                  <span class="wb-track-label-text">{{ trackShortLabel(track) }}</span>
                  <span v-if="trackStateBadges(track).length" class="wb-track-label-badges">
                    <span
                      v-for="badge in trackStateBadges(track)"
                      :key="badge.key"
                      class="wb-track-label-badge"
                      :class="'is-' + badge.key"
                    >{{ badge.label }}</span>
                  </span>
                </div>
                <div class="wb-track-lane" :class="{ 'is-reordering': !!reorderingId }">
                  <template v-for="item in track.items" :key="item.id">
                    <div
                      v-if="item.kind === 'clip' && track.type === 'video'"
                      class="wb-clip wb-video-clip"
                      :class="{
                        'is-selected': selectedId === item.id,
                        'is-dim': !item.enabled || isTrackDimmed(track),
                        'is-reordering': reorderingId === item.id,
                        'is-trimming': trimState?.itemId === item.id,
                      }"
                      :style="itemStyle(item)"
                      @click.stop="onItemClick(item)"
                      @pointerdown="onClipPointerDown($event, item, track)"
                    >
                      <div class="wb-thumbs">
                        <div
                          v-for="(url, idx) in clipThumbUrls(item)"
                          :key="idx"
                          class="wb-thumb"
                          :style="{ backgroundImage: `url(${url})` }"
                        ></div>
                      </div>
                      <div class="wb-clip-shade"></div>
                      <div class="wb-clip-meta">
                        <span class="wb-clip-name">{{ item.asset_name || item.name || '片段' }}</span>
                        <span v-if="item.linked_group_id" class="wb-badge">联动</span>
                        <span v-if="(item.effects?.length ?? 0) > 0" class="wb-badge">滤镜{{ (item.effects?.length ?? 0) > 1 ? (item.effects?.length ?? 0) : '' }}</span>
                        <span v-if="item.speed_curve" class="wb-badge">曲线{{ (item.speed ?? 1) !== 1 ? ' ' + item.speed + '×' : '' }}</span>
                        <span v-else-if="(item.speed ?? 1) !== 1" class="wb-badge">{{ item.speed }}×</span>
                        <span v-if="item.muted" class="wb-badge">静音</span>
                        <span v-else-if="(item.volume ?? 1) < 0.999" class="wb-badge">{{ Math.round((item.volume ?? 1) * 100) }}%</span>
                        <span v-if="itemHasAudioGain(item)" class="wb-badge">增益 {{ item.audio_gain_db }}dB</span>
                        <span v-if="itemHasTransformKeyframes(item)" class="wb-badge">关键帧</span>
                        <span v-if="transitionInto(item)" class="wb-badge">转场 {{ transitionInto(item)?.duration_ms }}ms</span>
                      </div>
                      <template v-if="selectedId === item.id && canEditNow">
                        <div class="wb-trim-handle is-left" data-trim-handle @pointerdown.stop.prevent="startTrim($event, item, 'left')"></div>
                        <div class="wb-trim-handle is-right" data-trim-handle @pointerdown.stop.prevent="startTrim($event, item, 'right')"></div>
                      </template>
                    </div>

                    <div
                      v-else-if="item.kind === 'text'"
                      class="wb-text-item"
                      :class="{ 'is-selected': selectedId === item.id, 'is-title': item.role === 'title', 'is-dim': isTrackDimmed(track) }"
                      :style="itemStyle(item)"
                      @click.stop="onItemClick(item)"
                    >
                      <span class="wb-text-content">{{ item.content || '文字' }}</span>
                      <span v-if="itemHasTransformKeyframes(item)" class="wb-badge wb-text-kf-badge">关键帧</span>
                      <template v-if="selectedId === item.id && canEditNow">
                        <div class="wb-trim-handle is-left" data-trim-handle @pointerdown.stop.prevent="startTrim($event, item, 'left')"></div>
                        <div class="wb-trim-handle is-right" data-trim-handle @pointerdown.stop.prevent="startTrim($event, item, 'right')"></div>
                      </template>
                    </div>

                    <div
                      v-else-if="item.kind === 'overlay'"
                      class="wb-overlay-item"
                      :class="{ 'is-selected': selectedId === item.id, 'is-dim': !item.enabled || isTrackDimmed(track) }"
                      :style="itemStyle(item)"
                      @click.stop="onItemClick(item)"
                    >
                      <div
                        v-if="item.asset_id"
                        class="wb-overlay-thumb"
                        :style="{ backgroundImage: `url(${thumbUrl(item.asset_id, 0)})` }"
                      ></div>
                      <div class="wb-clip-meta">
                        <span class="wb-clip-name">{{ item.asset_name || item.name || '贴纸' }}</span>
                        <span class="wb-badge">{{ overlayFitLabel(item.fit) }}</span>
                        <span v-if="(item.blend_mode || 'normal') !== 'normal'" class="wb-badge">{{ overlayBlendLabel(item.blend_mode) }}</span>
                        <span v-if="itemHasTransformKeyframes(item)" class="wb-badge">关键帧</span>
                      </div>
                      <template v-if="selectedId === item.id && canEditNow">
                        <div class="wb-trim-handle is-left" data-trim-handle @pointerdown.stop.prevent="startTrim($event, item, 'left')"></div>
                        <div class="wb-trim-handle is-right" data-trim-handle @pointerdown.stop.prevent="startTrim($event, item, 'right')"></div>
                      </template>
                    </div>

                    <div
                      v-else-if="item.kind === 'clip' && track.type === 'audio'"
                      class="wb-audio-clip"
                      :class="{
                        'is-selected': selectedId === item.id,
                        'is-dim': item.muted || (item.volume ?? 1) <= 0.001 || isTrackDimmed(track),
                        'is-trimming': trimState?.itemId === item.id,
                      }"
                      :style="itemStyle(item)"
                      @click.stop="onItemClick(item)"
                    >
                      <div class="wb-wave-wrap">
                        <WaveformCanvas
                          v-if="item.asset_id"
                          :project-id="projectId"
                          :asset-id="item.asset_id"
                          :source-in-ms="item.source_in_ms ?? 0"
                          :source-out-ms="item.source_out_ms ?? item.duration_ms"
                          :asset-duration-ms="item.asset_duration_ms ?? 12000"
                          :width-px="itemWidthPx(item)"
                          :height-px="30"
                          :envelope="customEnvelopePoints(item)"
                          :envelope-duration-ms="item.duration_ms"
                        />
                      </div>
                      <div class="wb-clip-meta">
                        <span class="wb-clip-name">{{ item.asset_name || '音频' }}</span>
                        <span v-if="item.linked_group_id" class="wb-badge">联动</span>
                        <span v-if="customEnvelopePoints(item)" class="wb-badge">包络</span>
                        <span v-if="item.muted" class="wb-badge">静音</span>
                        <span v-else-if="!customEnvelopePoints(item)" class="wb-badge">{{ Math.round((item.volume ?? 1) * 100) + '%' }}</span>
                        <span v-if="itemHasAudioGain(item)" class="wb-badge">增益 {{ item.audio_gain_db }}dB</span>
                        <span v-if="transitionInto(item)" class="wb-badge">转场 {{ transitionInto(item)?.duration_ms }}ms</span>
                      </div>
                      <template v-if="selectedId === item.id && canEditNow">
                        <div class="wb-trim-handle is-left" data-trim-handle @pointerdown.stop.prevent="startTrim($event, item, 'left')"></div>
                        <div class="wb-trim-handle is-right" data-trim-handle @pointerdown.stop.prevent="startTrim($event, item, 'right')"></div>
                      </template>
                    </div>
                  </template>
                </div>
              </div>
            </div>
          </div>

          <div class="wb-playhead" aria-hidden="true"><span class="wb-playhead-cap"></span></div>
          <div v-if="snapGuideLeftPx !== null" class="wb-snap-guide" :style="{ left: snapGuideLeftPx + 'px' }"></div>
          <div v-if="!(wb.counts?.items ?? 0)" class="wb-empty-hint">时间线为空 · 点下方「添加素材」或让 AI 剪辑</div>
        </div>
      </section>

      <footer class="wb-toolbar">
        <template v-if="!selectedItem">
          <button type="button" class="wb-tool-btn" :disabled="!canEditNow" @click="openMediaSheet">添加素材</button>
          <button type="button" class="wb-tool-btn" :disabled="!canEditNow" @click="addTextQuick">添加文字</button>
          <button type="button" class="wb-tool-btn" :disabled="!canEditNow" @click="openStickerSheet">贴纸</button>
          <button type="button" class="wb-tool-btn" :disabled="!canEditNow" @click="openMusicSheet">添加音乐</button>
          <button type="button" class="wb-tool-btn" :disabled="!canEditNow" @click="openRecordingSheet">录音</button>
          <button type="button" class="wb-tool-btn" :disabled="!canEditNow" @click="openTtsSheet(false)">配音</button>
          <button
            type="button"
            class="wb-tool-btn"
            :disabled="!canEditNow || !copiedItemId"
            :title="copiedItemId ? `粘贴 ${copiedItemLabel || '条目'} 到播放头` : '先选中条目并点「复制」'"
            @click="pasteAtPlayhead"
          >粘贴到播放头</button>
          <button type="button" class="wb-tool-btn" :disabled="!canEditNow || !wb.can_undo" @click="applyOp('undo')">撤销{{ wb.undo_count ? `(${wb.undo_count})` : '' }}</button>
          <button type="button" class="wb-tool-btn" :disabled="!canEditNow || !wb.can_redo" @click="applyOp('redo')">重做{{ wb.redo_count ? `(${wb.redo_count})` : '' }}</button>
          <button type="button" class="wb-tool-btn" :disabled="!canEditNow" @click="openLibrarySheet('')">素材库</button>
          <button type="button" class="wb-tool-btn" @click="openStoryboardSheet">分镜</button>
          <button type="button" class="wb-tool-btn" @click="openVersionsSheet">版本</button>
        </template>
        <template v-else-if="selectedItem.kind === 'text'">
          <button type="button" class="wb-tool-btn is-primary" :disabled="!canEditNow" @click="openTextEdit(selectedItem)">编辑文字</button>
          <button type="button" class="wb-tool-btn" :disabled="!canEditNow" @click="openTextStyle(selectedItem)">样式</button>
          <button type="button" class="wb-tool-btn" :disabled="!canEditNow" @click="openTtsSheet(true)">配音</button>
          <button type="button" class="wb-tool-btn" :disabled="!canEditNow" @click="openTransformSheet(selectedItem)">变换</button>
          <button type="button" class="wb-tool-btn" @click="copyItemToClipboard(selectedItem)">复制</button>
          <button type="button" class="wb-tool-btn" :disabled="!canEditNow || !copiedItemId" @click="pasteAtPlayhead">粘贴到播放头</button>
          <button type="button" class="wb-tool-btn" @click="openItemSheet(selectedItem)">操作</button>
          <button type="button" class="wb-tool-btn is-danger" :disabled="!canEditNow" @click="doDelete">删除</button>
          <button type="button" class="wb-tool-btn" @click="clearSelection">取消选择</button>
        </template>
        <template v-else-if="selectedItem.kind === 'overlay'">
          <button type="button" class="wb-tool-btn is-primary" :disabled="!canEditNow" @click="openOverlaySheet(selectedItem)">{{ selectedItem.art_text ? '编辑艺术字' : '编辑贴纸' }}</button>
          <button type="button" class="wb-tool-btn" :disabled="!canEditNow" @click="openTransformSheet(selectedItem)">变换</button>
          <button type="button" class="wb-tool-btn" @click="copyItemToClipboard(selectedItem)">复制</button>
          <button type="button" class="wb-tool-btn" :disabled="!canEditNow || !copiedItemId" @click="pasteAtPlayhead">粘贴到播放头</button>
          <button type="button" class="wb-tool-btn" @click="openItemSheet(selectedItem)">操作</button>
          <button type="button" class="wb-tool-btn is-danger" :disabled="!canEditNow" @click="doDelete">删除</button>
          <button type="button" class="wb-tool-btn" @click="clearSelection">取消选择</button>
        </template>
        <template v-else>
          <button type="button" class="wb-tool-btn is-primary" :disabled="!canEditNow || !canSplitSelected" @click="doSplit">分割</button>
          <button type="button" class="wb-tool-btn is-danger" :disabled="!canEditNow" @click="doDelete">删除</button>
          <button type="button" class="wb-tool-btn" :disabled="!canEditNow" @click="doDuplicate">复制到后</button>
          <button type="button" class="wb-tool-btn" @click="copyItemToClipboard(selectedItem)">复制</button>
          <button type="button" class="wb-tool-btn" :disabled="!canEditNow || !copiedItemId" @click="pasteAtPlayhead">粘贴到播放头</button>
          <button v-if="selectedItem.kind === 'clip' && selectedItem.track_type === 'video'" type="button" class="wb-tool-btn" :disabled="!canEditNow" @click="openFilterSheet(selectedItem)">滤镜{{ selectedFilterEffects.length ? '（' + selectedFilterEffects.length + '）' : '' }}</button>
          <button v-if="selectedItem.kind === 'clip' && selectedItem.track_type === 'video'" type="button" class="wb-tool-btn" :disabled="!canEditNow" @click="openTransformSheet(selectedItem)">变换</button>
          <button type="button" class="wb-tool-btn" :disabled="!canEditNow" @click="openSpeed(selectedItem)">变速</button>
          <button type="button" class="wb-tool-btn" :disabled="!canEditNow" @click="openVolume(selectedItem)">音频{{ selectedItem.muted ? '（静音）' : customEnvelopePoints(selectedItem) ? '（包络）' : '' }}</button>
          <button type="button" class="wb-tool-btn" :disabled="!canEditNow" @click="openTransitionSheet(selectedItem)">转场{{ transitionCountForSelected ? '（' + transitionCountForSelected + '）' : '' }}</button>
          <button type="button" class="wb-tool-btn" @click="openItemSheet(selectedItem)">操作</button>
          <button type="button" class="wb-tool-btn" @click="clearSelection">取消选择</button>
        </template>
      </footer>
    </template>

    <!-- Bottom sheets (teleported over the app chrome; native preview is detached while open) -->
    <Teleport to="body">
      <div
        v-if="activeSheet"
        class="wb-sheet-mask"
        :style="sheetMaskStyle"
        @click.self="closeSheet"
      >
        <div
          ref="sheetRef"
          class="wb-sheet"
          :class="['wb-sheet-' + activeSheet, { 'is-dragging': sheetDragOffset > 0 }]"
          :style="sheetStyle"
          role="dialog"
          aria-modal="true"
        >
          <div
            class="wb-sheet-grab"
            aria-hidden="true"
            @pointerdown.prevent="startSheetDrag"
            @pointermove.prevent="onSheetDrag"
            @pointerup="endSheetDrag"
            @pointercancel="endSheetDrag"
          >
            <span></span>
          </div>
          <div class="wb-sheet-head">
            <h3>{{ sheetTitle }}</h3>
            <button type="button" class="wb-sheet-close" aria-label="关闭面板" @click="closeSheet">关闭</button>
          </div>
          <div ref="sheetBodyRef" class="wb-sheet-body">
              <template v-if="activeSheet === 'ai'">
<div v-if="wb?.is_draft && wb.draft_id" class="wb-sheet-draft">
            <span>当前有未处理的草稿；发送新消息会以正式时间线重新出草稿。</span>
            <div class="wb-draft-actions">
              <button type="button" class="wb-mini-btn is-accent" :disabled="draftBusy || turnActive" @click="keepDraft">保留草稿</button>
              <button type="button" class="wb-mini-btn" :disabled="draftBusy || turnActive" @click="discardDraft">丢弃</button>
            </div>
          </div>
          <div v-if="messages.length" class="wb-chat-list">
            <div v-for="msg in messages" :key="msg.id" class="wb-chat-row" :class="{ 'is-user': msg.role === 'user' }">
              <span class="wb-chat-role">{{ roleLabel(msg.role) }}</span>
              <div class="wb-chat-bubble">
                <p class="wb-chat-text">{{ msg.text }}</p>
                <ul v-if="msg.structured?.type === 'question' && Array.isArray(msg.structured?.question?.options)" class="wb-question-options">
                  <li v-for="(opt, i) in msg.structured.question.options" :key="i">{{ opt }}</li>
                </ul>
              </div>
            </div>
          </div>
          <div v-else class="wb-chat-suggestions">
            <p class="wb-sheet-note">可以直接点一句试试：</p>
            <button v-for="(s, idx) in suggestions" :key="idx" type="button" class="wb-suggestion" @click="inputText = s">{{ s }}</button>
          </div>
          <div v-if="turn && (turnActive || steps.length)" class="wb-turn-panel">
            <div class="wb-turn-head">
              <span class="wb-turn-status">{{ turnActive ? '' : '' }}{{ turnStatusText(turn) }}</span>
              <button v-if="turnActive" type="button" class="wb-mini-btn is-danger" @click="cancelTurn">取消</button>
            </div>
            <details v-if="steps.length" class="wb-steps" :open="turnActive">
              <summary>执行过程（{{ steps.length }}）</summary>
              <ol class="wb-step-list">
                <li v-for="ev in steps" :key="ev.seq">{{ eventText(ev) }}</li>
              </ol>
            </details>
          </div>
              </template>

              <template v-else-if="activeSheet === 'export'">
          <p class="wb-sheet-note">
            导出当前工作台所见的时间线{{ wb?.is_draft ? '（草稿快照）' : '（正式时间线）' }}；H.264 + AAC {{ AUDIO_BITRATE_KBPS }} kbps，{{ exportWidth }}×{{ exportHeight }}。
          </p>
          <div class="wb-export-section">
            <div class="wb-export-title">
              <strong>画质与码率</strong>
              <span>{{ exportWidth }}×{{ exportHeight }} · {{ exportFps }} fps</span>
            </div>
            <div class="wb-chip-row">
              <button
                v-for="option in EXPORT_QUALITY_OPTIONS"
                :key="option.value"
                type="button"
                class="wb-chip"
                :class="{ 'is-active': exportQuality === option.value }"
                :disabled="renderActive"
                @click="exportQuality = option.value"
              >
                {{ option.label }}（自动 {{ formatMbps(resolveVideoBitrateKbps(option.value, exportWidth, exportHeight, exportFps, null)) }}）
              </button>
            </div>
            <div class="wb-chip-row">
              <button
                type="button"
                class="wb-chip"
                :class="{ 'is-active': exportBitrateMode === 'auto' }"
                :disabled="renderActive"
                @click="exportBitrateMode = 'auto'"
              >
                自动码率
              </button>
              <button
                v-for="kbps in EXPORT_BITRATE_PRESETS"
                :key="kbps"
                type="button"
                class="wb-chip"
                :class="{ 'is-active': exportBitrateMode === kbps }"
                :disabled="renderActive"
                @click="exportBitrateMode = kbps"
              >
                {{ formatMbps(kbps) }}
              </button>
            </div>
            <p class="wb-export-summary">
              {{ exportQualityLabel }} · {{ formatMbps(exportBitrateKbps) }} · {{ exportRangeLabel }} · 预计 {{ formatBytes(exportEstimatedBytes) }}
            </p>
          </div>
          <div class="wb-export-section">
            <div class="wb-export-title">
              <strong>导出区间</strong>
              <span>输出时长 {{ formatClock(exportEffectiveDurationMs) }}</span>
            </div>
            <div class="wb-chip-row">
              <button
                type="button"
                class="wb-chip"
                :class="{ 'is-active': !exportRangeEnabled }"
                :disabled="renderActive"
                @click="exportRangeEnabled = false"
              >
                整条（{{ formatClock(durationMs) }}）
              </button>
              <button
                type="button"
                class="wb-chip"
                :class="{ 'is-active': exportRangeEnabled }"
                :disabled="renderActive"
                @click="exportRangeEnabled = true"
              >
                区间导出
              </button>
            </div>
            <div v-if="exportRangeEnabled" class="wb-export-range">
              <label>
                <span>开始（秒）</span>
                <input v-model.number="exportRangeStartSec" type="number" min="0" :max="durationMs / 1000" step="0.1" inputmode="decimal" />
              </label>
              <label>
                <span>结束（秒）</span>
                <input v-model.number="exportRangeEndSec" type="number" min="0" :max="durationMs / 1000" step="0.1" inputmode="decimal" />
              </label>
              <div class="wb-chip-row">
                <button type="button" class="wb-chip" @click="useRangeStartFromPlayhead">从播放头开始</button>
                <button type="button" class="wb-chip" @click="useRangeEndFromPlayhead">到播放头结束</button>
              </div>
              <p v-if="!exportRangeValid" class="wb-sheet-error">
                结束时间必须大于开始时间（{{ formatClock(exportEffectiveStartMs) }}–{{ formatClock(exportEffectiveEndMs) }}）
              </p>
            </div>
          </div>
          <div class="wb-export-section">
            <div class="wb-export-title">
              <strong>封面</strong>
              <span>导出完成后生成 cover.jpg</span>
            </div>
            <div class="wb-chip-row">
              <button
                type="button"
                class="wb-chip"
                :class="{ 'is-active': exportCoverMode === 'none' }"
                :disabled="renderActive"
                @click="setExportCoverMode('none')"
              >
                不设置
              </button>
              <button
                type="button"
                class="wb-chip"
                :class="{ 'is-active': exportCoverMode === 'frame' && exportCoverFrameMode === 'first' }"
                :disabled="renderActive"
                @click="setExportCoverMode('frame', 'first')"
              >
                首帧
              </button>
              <button
                type="button"
                class="wb-chip"
                :class="{ 'is-active': exportCoverMode === 'frame' && exportCoverFrameMode === 'playhead' }"
                :disabled="renderActive"
                @click="setExportCoverMode('frame', 'playhead')"
              >
                当前播放头（{{ formatClock(exportPlayheadMs) }}）
              </button>
              <button
                type="button"
                class="wb-chip"
                :class="{ 'is-active': exportCoverMode === 'image' }"
                :disabled="renderActive"
                @click="setExportCoverMode('image')"
              >
                素材图
              </button>
            </div>
            <p v-if="exportCoverMode === 'frame'" class="wb-export-hint">
              将从成片 {{ formatClock(exportCoverTimeMs) }} 处抽取画面，按 {{ exportWidth }}×{{ exportHeight }} 裁切并保存为 JPEG。
            </p>
            <div v-if="exportCoverMode === 'image'" class="wb-export-cover-pick">
              <p class="wb-export-hint">从项目图片素材选择，或从相册上传 JPG / PNG / WebP（≤ 32 MB）。</p>
              <div v-if="imageAssets.length" class="wb-cover-grid">
                <button
                  v-for="asset in imageAssets"
                  :key="asset.asset_id"
                  type="button"
                  class="wb-cover-asset"
                  :class="{ 'is-active': exportCoverAssetId === asset.asset_id }"
                  :disabled="coverUploadBusy || renderActive"
                  @click="pickProjectCover(asset)"
                >
                  <div class="wb-cover-thumb" :style="{ backgroundImage: `url(${thumbUrl(asset.asset_id, 0)})` }"></div>
                  <span>{{ asset.name }}</span>
                </button>
              </div>
              <p v-else class="wb-export-hint">项目还没有图片素材。</p>
              <div class="wb-chip-row">
                <button type="button" class="wb-chip" :disabled="coverUploadBusy || renderActive" @click="chooseCoverFile">
                  {{ coverUploadBusy ? '处理中…' : '从相册选择图片' }}
                </button>
              </div>
              <input ref="coverFileInputRef" type="file" accept="image/jpeg,image/png,image/webp" class="wb-hidden-input" @change="onCoverFileChange" />
              <p v-if="exportCoverError" class="wb-sheet-error">{{ exportCoverError }}</p>
              <div v-if="exportCoverPreviewUrl" class="wb-export-cover-preview">
                <img :src="exportCoverPreviewUrl" alt="封面预览" />
                <span>已选封面，导出时按成片画幅中心裁切</span>
              </div>
            </div>
          </div>
          <div class="wb-sheet-actions">
            <button type="button" class="wb-mini-btn is-accent" :disabled="!canStartExport" @click="startExport">
              {{ renderBusy ? '提交中…' : renderActive ? '导出中…' : exportRangeEnabled ? '开始导出区间' : '开始导出 720p' }}
            </button>
            <button v-if="renderActive" type="button" class="wb-mini-btn is-danger" @click="cancelExport">取消导出</button>
          </div>
          <p v-if="renderError" class="wb-sheet-error">{{ renderError }}</p>
          <div v-if="renderJob" class="wb-render-status">
            <div class="wb-render-head">
              <span class="wb-render-badge" :class="'is-' + renderJob.status">{{ renderStatusLabel }}</span>
              <span class="wb-render-msg">{{ renderJob.message || renderJob.error_code || '' }}</span>
              <span v-if="renderJob.status === 'running'" class="wb-render-pct">{{ renderJob.progress }}%</span>
            </div>
            <div v-if="renderActive" class="wb-render-progress">
              <div class="wb-render-bar" :style="{ width: Math.max(0, Math.min(100, renderJob.progress)) + '%' }"></div>
            </div>
            <div v-if="renderJob.status === 'succeeded'" class="wb-render-meta">
              <span>{{ renderJob.width || '?' }}×{{ renderJob.height || '?' }}</span>
              <span v-if="renderJob.fps">{{ renderJob.fps }} fps</span>
              <span v-if="renderJob.video_bitrate_kbps">{{ formatMbps(renderJob.video_bitrate_kbps) }}</span>
              <span>{{ renderRangeText(renderJob) }}</span>
              <span>{{ formatClock(renderJob.duration_ms || 0) }}</span>
              <span>{{ formatBytes(renderJob.file_size_bytes || 0) }}</span>
              <span v-if="renderJob.video_encoder">{{ renderJob.video_encoder }}</span>
              <span v-if="renderJob.cover_url">封面已生成</span>
            </div>
            <p v-if="renderJob.error" class="wb-sheet-error">{{ renderJob.error }}{{ renderJob.error_code ? '（' + renderJob.error_code + '）' : '' }}</p>
            <ul v-if="(renderJob.warnings || []).length" class="wb-render-warnings">
              <li v-for="(w, i) in renderJob.warnings" :key="i">{{ w }}</li>
            </ul>
            <video v-if="renderFileUrl" class="wb-render-video" :src="renderFileUrl" controls playsinline preload="metadata"></video>
            <div v-if="renderJob.status === 'succeeded'" class="wb-history-actions">
              <button type="button" class="wb-mini-btn" @click="shareRenderJob(renderJob)">分享</button>
              <button type="button" class="wb-mini-btn" @click="saveRenderJob(renderJob)">保存到相册</button>
            </div>
          </div>
          <div v-if="renderJobs.length" class="wb-export-history">
            <div class="wb-export-title">
              <strong>导出历史（{{ renderJobs.length }}）</strong>
              <span>回看 / 分享 / 保存 / 删除</span>
            </div>
            <div v-for="job in renderJobs" :key="job.render_id" class="wb-history-card">
              <div class="wb-history-top">
                <div
                  v-if="renderJobCoverSrc(job)"
                  class="wb-history-cover"
                  :style="{ backgroundImage: `url(${renderJobCoverSrc(job)})` }"
                ></div>
                <div v-else class="wb-history-cover is-empty">无封面</div>
                <div class="wb-history-info">
                  <div class="wb-render-head">
                    <span class="wb-render-badge" :class="'is-' + job.status">{{ statusLabelOf(job.status) }}</span>
                    <span class="wb-render-msg">{{ job.message || job.error_code || job.render_id }}</span>
                    <span class="wb-render-pct">{{ formatClock(job.duration_ms || 0) }}</span>
                  </div>
                  <div class="wb-render-meta">
                    <span>{{ job.width || '?' }}×{{ job.height || '?' }}</span>
                    <span v-if="job.fps">{{ job.fps }} fps</span>
                    <span v-if="job.video_bitrate_kbps">{{ formatMbps(job.video_bitrate_kbps) }}</span>
                    <span>{{ renderRangeText(job) }}</span>
                    <span v-if="job.file_size_bytes">{{ formatBytes(job.file_size_bytes) }}</span>
                    <span>{{ job.created_at ? job.created_at.replace('T', ' ').slice(0, 16) : '' }}</span>
                  </div>
                  <p v-if="job.error" class="wb-sheet-error">{{ job.error }}{{ job.error_code ? '（' + job.error_code + '）' : '' }}</p>
                  <ul v-if="(job.warnings || []).length" class="wb-render-warnings">
                    <li v-for="(w, i) in job.warnings" :key="i">{{ w }}</li>
                  </ul>
                  <div class="wb-history-actions">
                    <button v-if="job.status === 'succeeded'" type="button" class="wb-mini-btn" @click="viewRenderJob(job)">
                      {{ renderHistorySelected?.render_id === job.render_id ? '收起' : '回看' }}
                    </button>
                    <button v-if="job.status === 'succeeded'" type="button" class="wb-mini-btn" @click="shareRenderJob(job)">分享</button>
                    <button v-if="job.status === 'succeeded'" type="button" class="wb-mini-btn" @click="saveRenderJob(job)">保存</button>
                    <button
                      type="button"
                      class="wb-mini-btn is-danger"
                      :disabled="deleteRenderBusyId === job.render_id || ['queued', 'running'].includes(job.status)"
                      @click="deleteRenderJob(job)"
                    >
                      {{ deleteRenderBusyId === job.render_id ? '删除中…' : '删除' }}
                    </button>
                  </div>
                  <video
                    v-if="renderHistorySelected?.render_id === job.render_id && job.status === 'succeeded'"
                    class="wb-render-video"
                    :src="renderJobFileSrc(job)"
                    controls
                    playsinline
                    preload="metadata"
                  ></video>
                </div>
              </div>
            </div>
          </div>
              </template>

              <template v-else-if="activeSheet === 'library'">
                <div class="wb-lib-bar">
                  <input
                    v-model="libraryQuery"
                    class="wb-input"
                    type="search"
                    placeholder="本地搜索名称/标签/描述"
                    @input="libraryPage = 1"
                  />
                  <button type="button" class="wb-mini-btn" :disabled="libraryLoading" @click="loadLibraryIndex(true)">
                    {{ libraryLoading ? '刷新中…' : '刷新索引' }}
                  </button>
                </div>
                <p class="wb-sheet-note">检索与分页在客户端本地完成；素材库服务端只提供索引与素材流。</p>
                <div v-if="libraryIndex?.degraded && libraryIndex?.message" class="wb-library-banner is-warn">
                  {{ libraryIndex?.message }}（当前使用随包离线素材库）
                </div>
                <div v-else-if="libraryIndex?.source === 'online'" class="wb-library-banner is-ok">
                  在线素材库已连接 · 共 {{ libraryIndex.asset_count }} 项{{ libraryIndex.index_from_cache ? ' · ETag 缓存命中' : '' }}
                </div>
                <div class="wb-style-chips wb-library-types">
                  <button
                    type="button"
                    class="wb-chip"
                    :class="{ 'is-active': libraryType === '' }"
                    @click="selectLibraryType('')"
                  >全部</button>
                  <button
                    v-for="t in libraryTypes"
                    :key="t.type"
                    type="button"
                    class="wb-chip"
                    :class="{ 'is-active': libraryType === t.type }"
                    @click="selectLibraryType(t.type)"
                  >{{ t.display_name }} {{ t.asset_count }}</button>
                </div>
                <p v-if="libraryError" class="wb-sheet-error">{{ libraryError }}</p>
                <div v-if="libraryLoading && !libraryIndex" class="wb-sheet-empty">正在读取素材库索引…</div>
                <div v-else-if="!libraryResult.items.length" class="wb-sheet-empty">没有匹配的素材</div>
                <div v-else class="wb-media-grid wb-library-grid">
                  <div v-for="asset in libraryResult.items" :key="asset.id" class="wb-media-card wb-library-card">
                    <div class="wb-media-thumb wb-library-thumb">
                      <img
                        v-if="asset.type === 'overlays' || asset.type === 'art_text'"
                        :src="libraryPreviewUrl(asset)"
                        :alt="asset.name"
                        loading="lazy"
                      />
                      <audio
                        v-else-if="asset.type === 'bgm' || asset.type === 'sfx'"
                        :src="libraryPreviewUrl(asset)"
                        controls
                        preload="none"
                      ></audio>
                      <span
                        v-else
                        class="wb-library-font-sample"
                        :style="{ fontFamily: libraryFontPreview(asset) }"
                      >字体 Aa 123</span>
                    </div>
                    <div class="wb-media-info">
                      <span class="wb-media-name">{{ asset.name }}</span>
                      <span class="wb-media-sub">{{ libraryAssetSubtitle(asset) }}</span>
                      <span v-if="asset.description" class="wb-media-sub wb-library-desc">{{ asset.description }}</span>
                    </div>
                    <div class="wb-library-actions">
                      <button
                        v-if="!libraryAssetImported(asset)"
                        type="button"
                        class="wb-mini-btn is-accent"
                        :disabled="!canEditNow || libraryImportingId === asset.id"
                        @click="importLibraryAssetAction(asset)"
                      >{{ libraryImportingId === asset.id ? '导入中…' : (asset.type === 'fonts' ? '导入字体' : '导入') }}</button>
                      <template v-else>
                        <span class="wb-badge">已导入</span>
                        <button
                          v-if="asset.type !== 'fonts'"
                          type="button"
                          class="wb-mini-btn"
                          :disabled="!canEditNow || libraryAddingId === asset.id"
                          @click="addLibraryAssetToTimeline(asset)"
                        >{{ libraryAddingId === asset.id ? '添加中…' : (asset.type === 'art_text' ? '添加艺术字' : asset.type === 'overlays' ? '添加贴纸' : '加入音频轨') }}</button>
                        <span v-else class="wb-media-sub">在文字样式里选择</span>
                      </template>
                    </div>
                  </div>
                </div>
                <div class="wb-library-pager">
                  <button
                    type="button"
                    class="wb-mini-btn"
                    :disabled="libraryResult.page <= 1"
                    @click="libraryPage = Math.max(1, libraryResult.page - 1)"
                  >上一页</button>
                  <span>第 {{ libraryResult.page }} / {{ libraryResult.pageCount }} 页 · 共 {{ libraryResult.total }} 项</span>
                  <button
                    type="button"
                    class="wb-mini-btn"
                    :disabled="libraryResult.page >= libraryResult.pageCount"
                    @click="libraryPage = Math.min(libraryResult.pageCount, libraryResult.page + 1)"
                  >下一页</button>
                </div>
                <div class="wb-style-section">
                  <div class="wb-style-section-title">本机字体文件</div>
                  <p class="wb-sheet-note">支持 TTF/OTF（≤20MB）；导入后出现在文字样式的项目字体中。</p>
                  <div class="wb-sheet-actions" style="justify-content: flex-start">
                    <input
                      ref="libraryFontInput"
                      type="file"
                      accept=".ttf,.otf,font/ttf,font/otf"
                      style="display: none"
                      @change="onLibraryFontFile"
                    />
                    <button
                      type="button"
                      class="wb-mini-btn"
                      :disabled="!canEditNow || libraryFontUploading"
                      @click="libraryFontInput?.click()"
                    >{{ libraryFontUploading ? '上传中…' : '选择字体文件' }}</button>
                  </div>
                </div>
              </template>

              <template v-else-if="activeSheet === 'media'">
<p class="wb-sheet-note">从项目已导入素材中选择，将插入到播放头位置（{{ formatClock(currentMs) }}）。</p>
          <div v-if="!mediaAssets.length" class="wb-sheet-empty">项目还没有可用素材，请先在「素材」页导入视频或图片。</div>
          <div v-else class="wb-media-grid">
            <button v-for="asset in mediaAssets" :key="asset.asset_id" type="button" class="wb-media-card" @click="addMediaAsset(asset)">
              <div
                class="wb-media-thumb"
                :style="{ backgroundImage: `url(${thumbUrl(asset.asset_id, 0)})` }"
              ></div>
              <div class="wb-media-info">
                <span class="wb-media-name">{{ asset.name }}</span>
                <span class="wb-media-sub">{{ asset.type === 'image' ? '图片' : '视频' }} · {{ formatClock(asset.duration_ms || 0) }}</span>
              </div>
            </button>
          </div>
              </template>

              <template v-else-if="activeSheet === 'music'">
<p class="wb-sheet-note">内置 BGM 会加入音频轨，可在时间线上裁剪、调音量或静音。</p>
          <div class="wb-sheet-actions" style="justify-content:flex-start;margin-bottom:8px">
            <button type="button" class="wb-mini-btn" :disabled="!canEditNow" @click="openLibrarySheet('bgm')">从素材库导入音乐/音效</button>
          </div>
          <div class="wb-music-list">
            <button type="button" class="wb-music-card" @click="addMusicBuiltin">
              <span class="wb-music-icon">♪</span>
              <span class="wb-music-info">
                <strong>内置 BGM（免版权）</strong>
                <em>12 秒 · 自动贴合当前时间线长度</em>
              </span>
            </button>
            <button v-for="asset in audioAssets" :key="asset.asset_id" type="button" class="wb-music-card" @click="addMusicAsset(asset)">
              <span class="wb-music-icon">♪</span>
              <span class="wb-music-info">
                <strong>{{ asset.name }}</strong>
                <em>{{ formatClock(asset.duration_ms || 0) }}</em>
              </span>
            </button>
          </div>
              </template>

              <template v-else-if="activeSheet === 'recording'">
                <p class="wb-sheet-note">
                  录音会保存为项目音频素材并插入到音频轨，起点为打开面板时的播放头位置（{{ formatClock(recordingStartMs) }}）。
                </p>

                <div v-if="recordingBridgeMissing" class="wb-rec-card">
                  <p class="wb-rec-error">{{ recordingError || '当前环境不支持原生录音，可使用配音或添加已有音频' }}</p>
                  <p class="wb-sheet-note">无法录音时仍可使用「配音」或添加已有音频素材。</p>
                </div>

                <template v-else>
                  <div class="wb-rec-card">
                    <div class="wb-rec-status-row">
                      <span class="wb-rec-dot" :class="{ 'is-live': recordingPhase === 'recording' }"></span>
                      <strong class="wb-rec-status">{{ recordingStatusLabel }}</strong>
                      <span class="wb-rec-timer">{{ formatClock(recordingElapsedMs) }}</span>
                    </div>

                    <template v-if="recordingPhase === 'recording'">
                      <div class="wb-rec-meter">
                        <div class="wb-rec-level" :style="{ width: recordingLevelPct + '%' }"></div>
                      </div>
                      <div class="wb-rec-wave" aria-hidden="true">
                        <span
                          v-for="(peak, idx) in recordingPeaks"
                          :key="idx"
                          class="wb-rec-bar"
                          :style="{ height: peak + '%' }"
                        ></span>
                      </div>
                      <p class="wb-rec-meta">最长 {{ recordingMaxSeconds }} 秒 · {{ recordingFormatLabel }}</p>
                    </template>

                    <p v-if="recordingWarning" class="wb-rec-warn">{{ recordingWarning }}</p>
                    <p v-if="recordingError" class="wb-sheet-error">{{ recordingError }}</p>

                    <template v-if="recordingPermissionBlocked">
                      <p class="wb-rec-warn">{{ recordingPermissionMessage }}</p>
                      <p class="wb-sheet-note">
                        {{
                          recordingCanAskAgain
                            ? '可以重新授权，或在系统设置中开启麦克风权限。'
                            : '麦克风权限已被拒绝，请到系统设置中开启录音权限。'
                        }}
                      </p>
                      <div class="wb-sheet-actions">
                        <button type="button" class="wb-mini-btn" @click="openRecordingAppSettings">去设置</button>
                        <button
                          v-if="recordingCanAskAgain"
                          type="button"
                          class="wb-mini-btn is-accent"
                          :disabled="!recordingCanOperate"
                          @click="startNativeRecording"
                        >
                          重新授权
                        </button>
                      </div>
                      <p class="wb-sheet-note">无法录音时仍可使用「配音」或添加已有音频素材。</p>
                    </template>

                    <template v-else-if="recordingPhase === 'idle'">
                      <p class="wb-sheet-note">点击开始后系统会请求麦克风权限，录音过程中请保持在本页面。</p>
                      <div class="wb-sheet-actions">
                        <button
                          type="button"
                          class="wb-mini-btn is-accent"
                          :disabled="!recordingCanOperate"
                          @click="startNativeRecording"
                        >
                          开始录音
                        </button>
                      </div>
                    </template>

                    <template
                      v-else-if="recordingPhase === 'requesting_permission' || recordingPhase === 'starting'"
                    >
                      <p class="wb-sheet-note">
                        {{ recordingPhase === 'requesting_permission' ? '正在请求麦克风权限…' : '正在启动录音…' }}
                      </p>
                      <div class="wb-sheet-actions">
                        <button type="button" class="wb-mini-btn" @click="closeSheet">取消</button>
                      </div>
                    </template>

                    <template v-else-if="recordingPhase === 'recording'">
                      <div class="wb-sheet-actions">
                        <button
                          type="button"
                          class="wb-mini-btn is-danger"
                          :disabled="!recordingStopAllowed"
                          @click="stopNativeRecording"
                        >
                          {{ recordingStopping ? '正在停止…' : '停止录音' }}
                        </button>
                      </div>
                    </template>

                    <template v-else-if="recordingPhase === 'error'">
                      <p class="wb-rec-error">{{ recordingNativeError }}</p>
                      <p class="wb-sheet-note">无法录音时仍可使用「配音」或添加已有音频素材。</p>
                      <div class="wb-sheet-actions">
                        <button
                          type="button"
                          class="wb-mini-btn is-accent"
                          :disabled="!recordingCanOperate"
                          @click="startNativeRecording"
                        >
                          重新录音
                        </button>
                      </div>
                    </template>

                    <template v-else-if="recordingPhase === 'stopped' && !recordingHasTake">
                      <p class="wb-sheet-note">录音已结束，但没有生成可保存的录音文件，请重录。</p>
                      <div class="wb-sheet-actions">
                        <button
                          type="button"
                          class="wb-mini-btn is-accent"
                          :disabled="!recordingCanOperate"
                          @click="startNativeRecording"
                        >
                          重新录音
                        </button>
                      </div>
                    </template>

                    <template v-else-if="recordingPhase === 'interrupted' && !recordingHasTake">
                      <p class="wb-sheet-note">
                        录音被系统中断，未生成可用录音。可重新录音，或使用「配音」/添加已有音频素材。
                      </p>
                      <div class="wb-sheet-actions">
                        <button
                          type="button"
                          class="wb-mini-btn is-accent"
                          :disabled="!recordingCanOperate"
                          @click="startNativeRecording"
                        >
                          重新录音
                        </button>
                      </div>
                    </template>

                    <template v-if="recordingHasTake">
                      <p class="wb-rec-meta">
                        时长 {{ formatClock(recordingElapsedMs) }} · {{ formatBytes(recordingSizeBytes) }} ·
                        已就绪，可试听后保存
                      </p>
                      <audio
                        v-if="recordingPreviewSrc"
                        class="wb-rec-audio"
                        controls
                        preload="metadata"
                        :src="recordingPreviewSrc"
                      ></audio>
                      <label class="wb-field-label">录音名称</label>
                      <input
                        v-model="recordingName"
                        class="wb-input"
                        type="text"
                        maxlength="100"
                        placeholder="输入录音名称"
                        :disabled="recordingSaving"
                      />
                      <div class="wb-sheet-actions">
                        <button
                          type="button"
                          class="wb-mini-btn is-accent"
                          :disabled="!recordingCanSave"
                          @click="saveRecordingAndInsert"
                        >
                          {{ recordingSaving ? '保存中…' : '保存并插入音频轨' }}
                        </button>
                        <button
                          type="button"
                          class="wb-mini-btn"
                          :disabled="!recordingCanOperate || recordingSaving"
                          @click="rerecordNative"
                        >
                          重录
                        </button>
                      </div>
                      <p class="wb-sheet-note">
                        保存后会在当前播放头位置（{{ formatClock(recordingStartMs) }}）插入音频轨。
                      </p>
                    </template>
                  </div>
                </template>
              </template>

              <template v-else-if="activeSheet === 'tts'">
                <p class="wb-sheet-note">
                  生成的配音会保存为项目音频素材，并插入到音频轨起点 {{ formatClock(ttsStartMs) }}。需先在「设置 →
                  模型服务」配置 TTS 模型（MiMo mimo-v2.5-tts 与 API Key）。
                </p>
                <p v-if="editLocked" class="wb-rec-warn">{{ lockMessage || '当前已锁定，暂时无法生成配音' }}</p>
                <label class="wb-field-label">朗读文字（{{ ttsText.length }}/{{ TTS_TEXT_MAX }}）</label>
                <textarea
                  v-model="ttsText"
                  class="wb-textarea"
                  rows="4"
                  :maxlength="TTS_TEXT_MAX"
                  placeholder="输入要朗读的文字，最多 2000 字"
                  :disabled="ttsBusy"
                ></textarea>
                <label class="wb-field-label">音色</label>
                <div class="wb-chip-row wb-tts-voices">
                  <button
                    v-for="voice in TTS_VOICES"
                    :key="voice.value"
                    type="button"
                    class="wb-chip"
                    :class="{ 'is-active': ttsVoice === voice.value }"
                    :disabled="ttsBusy"
                    @click="ttsVoice = voice.value"
                  >
                    {{ voice.label }}
                  </button>
                </div>
                <label class="wb-field-label">风格（可选，{{ ttsStyle.length }}/{{ TTS_STYLE_MAX }}）</label>
                <input
                  v-model="ttsStyle"
                  class="wb-input"
                  type="text"
                  :maxlength="TTS_STYLE_MAX"
                  placeholder="如「温柔」「开心」可选风格"
                  :disabled="ttsBusy"
                />
                <p v-if="ttsFromTextItemId" class="wb-sheet-note">
                  已按所选文字预填内容，插入位置为文字起点 {{ formatClock(ttsStartMs) }}。
                </p>
                <p v-if="ttsError" class="wb-sheet-error">{{ ttsError }}</p>
                <div class="wb-sheet-actions">
                  <button
                    type="button"
                    class="wb-mini-btn is-accent"
                    :disabled="!canEditNow || ttsBusy || !ttsText.trim()"
                    @click="generateTts"
                  >
                    {{ ttsBusy ? '配音生成中…' : '生成配音并插入' }}
                  </button>
                  <button v-if="ttsNeedsSettings" type="button" class="wb-mini-btn" @click="openSettingsFromTts">
                    去设置
                  </button>
                  <button type="button" class="wb-mini-btn" @click="closeSheet">取消</button>
                </div>
                <p v-if="ttsBusy" class="wb-sheet-note">正在请求 TTS 服务，通常需要数秒，请耐心等待…</p>
              </template>

              <template v-else-if="activeSheet === 'text'">
<label class="wb-field-label">内容</label>
          <textarea v-model="textEdit.content" class="wb-textarea" rows="2" maxlength="500"></textarea>
          <div class="wb-field-row">
            <div>
              <label class="wb-field-label">开始（秒）</label>
              <input v-model.number="textEdit.startSec" class="wb-input" type="number" step="0.05" min="0" />
            </div>
            <div>
              <label class="wb-field-label">结束（秒）</label>
              <input v-model.number="textEdit.endSec" class="wb-input" type="number" step="0.05" min="0.1" />
            </div>
          </div>
          <div class="wb-sheet-actions">
            <button type="button" class="wb-mini-btn is-accent" :disabled="!canEditNow" @click="saveTextEdit">保存字幕</button>
            <button type="button" class="wb-mini-btn" @click="closeSheet">取消</button>
          </div>
              </template>

              <template v-else-if="activeSheet === 'sticker'">
                <p class="wb-sheet-note">
                  选择项目里的静态图片或艺术字模板加入叠加轨 O1（默认 {{ overlayDefaultDurationMs }}ms，从播放头附近空位开始；GIF 与视频叠加暂不支持）。
                </p>
                <div class="wb-sheet-actions" style="justify-content:flex-start;margin-bottom:8px">
                  <button type="button" class="wb-mini-btn" :disabled="!canEditNow" @click="openLibrarySheet('overlays')">从素材库导入贴纸/艺术字</button>
                  <button type="button" class="wb-mini-btn" :disabled="!canEditNow" @click="openLibrarySheet('art_text')">打开艺术字素材库</button>
                </div>
                <div v-if="artTextTemplates.length" class="wb-style-section">
                  <div class="wb-style-section-title">艺术字模板</div>
                  <div class="wb-media-grid">
                    <button
                      v-for="tpl in artTextTemplates"
                      :key="tpl.asset_id"
                      type="button"
                      class="wb-media-card"
                      :disabled="!canEditNow"
                      @click="addArtTextOverlay(tpl)"
                    >
                      <div class="wb-media-thumb wb-lib-artthumb">
                        <img v-if="previewUrlForProjectAsset(tpl)" :src="previewUrlForProjectAsset(tpl)" :alt="tpl.name" />
                      </div>
                      <div class="wb-media-info">
                        <span class="wb-media-name">{{ tpl.name }}</span>
                        <span class="wb-media-sub">艺术字 · {{ overlayDefaultDurationMs }}ms</span>
                      </div>
                    </button>
                  </div>
                </div>
                <div v-if="!imageAssets.length" class="wb-sheet-empty">项目还没有可用图片素材，请先在「素材」页导入 PNG/JPEG/WebP 图片。</div>
                <div v-else class="wb-media-grid">
                  <button
                    v-for="asset in imageAssets"
                    :key="asset.asset_id"
                    type="button"
                    class="wb-media-card"
                    :disabled="!canEditNow"
                    @click="addStickerAsset(asset)"
                  >
                    <div class="wb-media-thumb" :style="{ backgroundImage: `url(${thumbUrl(asset.asset_id, 0)})` }"></div>
                    <div class="wb-media-info">
                      <span class="wb-media-name">{{ asset.name }}</span>
                      <span class="wb-media-sub">图片贴纸 · {{ overlayDefaultDurationMs }}ms</span>
                    </div>
                  </button>
                </div>
              </template>

              <template v-else-if="activeSheet === 'overlay'">
                <p v-if="!overlayEditingItem || overlayEditingItem.kind !== 'overlay'" class="wb-sheet-empty">请先在时间线选择一个贴纸条目。</p>
                <template v-else>
                  <p class="wb-sheet-note">
                    已选：{{ overlayEditingItem.asset_name || overlayEditingItem.name || '贴纸' }} · 调整后点「应用」，上方预览立即更新
                  </p>
                  <div v-if="overlayEditingItem.art_text" class="wb-style-section">
                    <div class="wb-style-section-title">艺术字内容（每槽位最多 80 字）</div>
                    <div v-for="slot in overlayArtTextMeta.slots || []" :key="slot.id" class="wb-style-row wb-arttext-slot">
                      <span>{{ slot.label || slot.id }}</span>
                      <input
                        v-model="overlayArtTextDraft[slot.id]"
                        class="wb-input"
                        type="text"
                        maxlength="80"
                        :placeholder="slot.original || ''"
                        :disabled="!canEditNow"
                      />
                    </div>
                    <p v-if="(overlayArtTextMeta.warnings || []).length" class="wb-sheet-note">
                      {{ (overlayArtTextMeta.warnings || []).join('；') }}
                    </p>
                  </div>
                  <div v-if="!overlayEditingItem.art_text" class="wb-style-section">
                    <div class="wb-style-section-title">适配</div>
                    <div class="wb-chip-row">
                      <button
                        v-for="opt in overlayFitOptions"
                        :key="opt.value"
                        type="button"
                        class="wb-chip"
                        :class="{ 'is-active': overlayDraft.fit === opt.value }"
                        :disabled="!canEditNow"
                        @click="overlayDraft.fit = opt.value"
                      >{{ opt.label }}</button>
                    </div>
                  </div>
                  <div class="wb-style-section">
                    <div class="wb-style-section-title">混合模式</div>
                    <div class="wb-chip-row">
                      <button
                        v-for="opt in overlayBlendOptions"
                        :key="opt.value"
                        type="button"
                        class="wb-chip"
                        :class="{ 'is-active': overlayDraft.blend_mode === opt.value }"
                        :disabled="!canEditNow"
                        @click="overlayDraft.blend_mode = opt.value"
                      >{{ opt.label }}</button>
                    </div>
                  </div>
                  <div class="wb-style-section">
                    <div class="wb-style-section-title">时间</div>
                    <div class="wb-style-row">
                      <span>开始 ms</span>
                      <input v-model.number="overlayDraft.start_ms" class="wb-number-input" type="number" min="0" step="100" :disabled="!canEditNow" />
                      <span>时长 ms</span>
                      <input v-model.number="overlayDraft.duration_ms" class="wb-number-input" type="number" min="100" step="100" :disabled="!canEditNow" />
                    </div>
                  </div>
                  <div class="wb-style-section">
                    <div class="wb-style-section-title">变换</div>
                    <div class="wb-style-row">
                      <span>位置 X</span>
                      <input v-model.number="overlayDraft.transform.x" class="wb-range" type="range" min="-1920" max="1920" step="1" :disabled="!canEditNow" />
                      <em>{{ Math.round(Number(overlayDraft.transform.x) || 0) }}</em>
                    </div>
                    <div class="wb-style-row">
                      <span>位置 Y</span>
                      <input v-model.number="overlayDraft.transform.y" class="wb-range" type="range" min="-1080" max="1080" step="1" :disabled="!canEditNow" />
                      <em>{{ Math.round(Number(overlayDraft.transform.y) || 0) }}</em>
                    </div>
                    <div class="wb-style-row">
                      <span>缩放</span>
                      <input v-model.number="overlayDraft.transform.scale" class="wb-range" type="range" min="0.01" max="10" step="0.01" :disabled="!canEditNow" />
                      <em>{{ Number(overlayDraft.transform.scale || 1).toFixed(2) }}×</em>
                    </div>
                    <div class="wb-style-row">
                      <span>旋转</span>
                      <input v-model.number="overlayDraft.transform.rotation" class="wb-range" type="range" min="-360" max="360" step="1" :disabled="!canEditNow" />
                      <em>{{ Math.round(Number(overlayDraft.transform.rotation) || 0) }}°</em>
                    </div>
                    <div class="wb-style-row">
                      <span>不透明度</span>
                      <input v-model.number="overlayDraft.transform.opacity" class="wb-range" type="range" min="0" max="1" step="0.01" :disabled="!canEditNow" />
                      <em>{{ Math.round(Number(overlayDraft.transform.opacity ?? 1) * 100) }}%</em>
                    </div>
                  </div>
                  <p v-if="actionError" class="wb-sheet-error">{{ actionError }}</p>
                  <div class="wb-sheet-actions">
                    <button type="button" class="wb-mini-btn is-accent" :disabled="!canEditNow" @click="applyOverlay">应用</button>
                    <button type="button" class="wb-mini-btn" @click="closeSheet">取消</button>
                  </div>
                </template>
              </template>

              <template v-else-if="activeSheet === 'transform'">
                <p v-if="!transformEditingItem || !isTransformableItem(transformEditingItem)" class="wb-sheet-empty">请先在时间线选择一个可变换的视频片段、文字或贴纸条目。</p>
                <template v-else>
                  <p class="wb-sheet-note">
                    已选：{{ transformEditingItem.asset_name || transformEditingItem.name || transformEditingItem.content || '条目' }} · 播放头 {{ transformLocalMs }} / {{ transformDurationMs }} ms · 菱形按钮在当前播放头添加/删除该属性关键帧
                  </p>
                  <p v-if="!playheadInTransformItem" class="wb-sheet-note wb-transform-hint">把播放头移到条目时长内，才能添加/删除关键帧。</p>
                  <div class="wb-style-section">
                    <div class="wb-style-section-title">变换属性</div>
                    <div
                      v-for="prop in TRANSFORM_PROPERTIES"
                      :key="prop"
                      class="wb-transform-row"
                      :class="{ 'is-active': transformActiveProp === prop }"
                    >
                      <button
                        type="button"
                        class="wb-kf-toggle"
                        :class="{ 'is-on': transformHasFrames(prop), 'is-here': transformHasFrameAtPlayhead(prop) }"
                        :disabled="!canEditNow || !playheadInTransformItem || (!transformHasFrameAtPlayhead(prop) && transformFramesAtLimit(prop))"
                        :aria-label="transformHasFrameAtPlayhead(prop) ? '删除当前关键帧' : '在当前播放头添加关键帧'"
                        :title="transformHasFrameAtPlayhead(prop) ? '删除当前关键帧' : '在当前播放头添加关键帧'"
                        @click="toggleKeyframeAtPlayhead(prop)"
                      >{{ transformHasFrames(prop) ? '◆' : '◇' }}</button>
                      <button
                        type="button"
                        class="wb-transform-label"
                        :disabled="!canEditNow"
                        @click="selectTransformProperty(prop)"
                      >{{ transformPropertyLabel(prop) }}</button>
                      <input
                        class="wb-range wb-transform-range"
                        type="range"
                        :min="transformSliderBounds(prop).min"
                        :max="transformSliderBounds(prop).max"
                        :step="transformPropertyStep(prop)"
                        :value="transformDisplayValue(prop)"
                        :disabled="!canEditNow"
                        @input="onTransformRangeInput(prop, $event)"
                      />
                      <input
                        class="wb-transform-number"
                        type="number"
                        :min="transformPropertyBounds(prop).min"
                        :max="transformPropertyBounds(prop).max"
                        :step="transformPropertyStep(prop)"
                        :value="transformDisplayValue(prop)"
                        :disabled="!canEditNow"
                        @change="onTransformNumberChange(prop, $event)"
                      />
                    </div>
                    <p v-if="transformFramesAtLimitAny" class="wb-sheet-note wb-transform-hint">每个属性最多 {{ maxTransformKeyframes }} 个关键帧。</p>
                  </div>

                  <div class="wb-style-section">
                    <div class="wb-style-section-title">
                      关键帧 · {{ transformPropertyLabel(transformActiveProp) }}（{{ activeTransformFrames.length }} / {{ maxTransformKeyframes }}）
                    </div>
                    <div class="wb-chip-row wb-kf-prop-tabs">
                      <button
                        v-for="prop in TRANSFORM_PROPERTIES"
                        :key="prop"
                        type="button"
                        class="wb-chip wb-kf-prop-chip"
                        :class="{ 'is-active': transformActiveProp === prop }"
                        :disabled="!canEditNow"
                        @click="selectTransformProperty(prop)"
                      >{{ transformPropertyLabel(prop) }}<span v-if="transformFrameCount(prop)"> · {{ transformFrameCount(prop) }}</span></button>
                    </div>
                    <div
                      ref="kfTrackRef"
                      class="wb-kf-track"
                      :class="{ 'is-disabled': !canEditNow }"
                      @click.self="onKeyframeTrackClick"
                    >
                      <div class="wb-kf-track-playhead" :style="{ left: transformTrackPosition(transformLocalMs) }"></div>
                      <button
                        v-for="(frame, index) in activeTransformFrames"
                        :key="frame.at_ms"
                        type="button"
                        class="wb-kf-diamond"
                        :class="{ 'is-selected': selectedKeyframeAt === frame.at_ms, 'is-dragging': kfDragIndex === index && kfDragMs !== null }"
                        :style="{ left: transformTrackPosition(kfDragIndex === index && kfDragMs !== null ? kfDragMs : frame.at_ms) }"
                        :disabled="!canEditNow"
                        :aria-label="'关键帧 ' + frame.at_ms + ' ms'"
                        @pointerdown="beginKeyframeDrag($event, index)"
                        @click.stop="selectKeyframeAt(transformActiveProp, frame.at_ms)"
                      >◆</button>
                    </div>
                    <p v-if="!activeTransformFrames.length" class="wb-kf-empty">该属性还没有关键帧；把播放头移到条目时长内，点上方菱形按钮或调整数值即可添加。</p>
                    <template v-else>
                      <div class="wb-kf-editor-row">
                        <span class="wb-kf-editor-label">时间 ms</span>
                        <input
                          class="wb-transform-number wb-kf-number"
                          type="number"
                          min="0"
                          :max="transformDurationMs"
                          step="1"
                          :value="selectedKeyframe ? selectedKeyframe.at_ms : ''"
                          :disabled="!canEditNow || !selectedKeyframe"
                          @change="onSelectedKeyframeAtChange"
                        />
                        <span class="wb-kf-editor-label">数值</span>
                        <input
                          class="wb-transform-number wb-kf-number"
                          type="number"
                          :min="transformPropertyBounds(transformActiveProp).min"
                          :max="transformPropertyBounds(transformActiveProp).max"
                          :step="transformPropertyStep(transformActiveProp)"
                          :value="selectedKeyframe ? displayTransformValue(selectedKeyframe.value) : ''"
                          :disabled="!canEditNow || !selectedKeyframe"
                          @change="onSelectedKeyframeValueChange"
                        />
                        <button
                          type="button"
                          class="wb-mini-btn is-danger"
                          :disabled="!canEditNow || !selectedKeyframe"
                          @click="deleteSelectedKeyframe"
                        >删除</button>
                      </div>
                      <p v-if="!selectedKeyframe" class="wb-kf-empty">点时间条上的菱形选中一个关键帧后，可修改时间、数值与缓动。</p>
                    </template>
                    <div class="wb-kf-easing-row">
                      <span class="wb-kf-editor-label">缓动</span>
                      <div class="wb-chip-row wb-kf-easing-chips">
                        <button
                          v-for="opt in transformEasingOptions"
                          :key="opt.value"
                          type="button"
                          class="wb-chip"
                          :class="{ 'is-active': transformEasing === opt.value }"
                          :disabled="!canEditNow"
                          @click="setTransformEasing(opt.value)"
                        >{{ opt.label }}</button>
                      </div>
                    </div>
                    <p class="wb-sheet-note wb-kf-easing-hint">{{ selectedKeyframe ? '缓动作用于当前选中关键帧' : '缓动用于新增关键帧' }}（插值使用左侧帧的缓动）</p>
                  </div>

                  <p v-if="actionError" class="wb-sheet-error">{{ actionError }}</p>
                  <div class="wb-sheet-actions">
                    <button type="button" class="wb-mini-btn" :disabled="!canEditNow" @click="resetTransformDraft">重置</button>
                    <button type="button" class="wb-mini-btn" @click="closeSheet">取消</button>
                    <button type="button" class="wb-mini-btn is-accent" :disabled="!canEditNow || opBusy" @click="applyTransform">应用</button>
                  </div>
                </template>
              </template>

              <template v-else-if="activeSheet === 'transition'">
                <p v-if="!transitionSelectedClip" class="wb-sheet-empty">请先在时间线选择一个视频或音频片段。</p>
                <template v-else>
                  <p class="wb-sheet-note">
                    已选：{{ transitionSelectedClip.asset_name || transitionSelectedClip.name || '片段' }} · 视频叠化仅导出生效，预览保持硬切；音频交叉淡化在导出混音中生效。
                  </p>
                  <p v-if="!transitionCuts.length" class="wb-sheet-empty">该片段所在轨道没有首尾相接的相邻片段。</p>
                  <div v-for="cut in transitionCuts" :key="cut.key" class="wb-style-section">
                    <div class="wb-style-section-title">
                      {{ cut.role === 'in' ? '前切点' : '后切点' }} · {{ cut.from.asset_name || cut.from.name || '片段' }} → {{ cut.to.asset_name || cut.to.name || '片段' }}
                    </div>
                    <p v-if="!cut.spec" class="wb-sheet-note">缺少转场目录，无法编辑。</p>
                    <template v-else>
                      <p class="wb-sheet-note">
                        {{ cut.spec.label }} · {{ cut.existing ? '已有转场 ' + cut.existing.duration_ms + ' ms' : '尚未添加' }} · 允许 {{ cut.spec.min_duration_ms }}–{{ cut.spec.max_duration_ms }} ms
                      </p>
                      <div class="wb-kf-editor-row">
                        <span class="wb-kf-editor-label">时长 ms</span>
                        <input
                          class="wb-transform-number wb-kf-number"
                          type="number"
                          :min="cut.spec.min_duration_ms"
                          :max="cut.spec.max_duration_ms"
                          step="10"
                          :value="transitionDrafts[cut.key]?.duration_ms ?? cut.spec.default_duration_ms"
                          :disabled="!canEditNow"
                          @input="onTransitionDurationInput(cut.key, $event)"
                        />
                        <span class="wb-kf-editor-label">曲线</span>
                        <select
                          class="wb-transform-number wb-kf-number"
                          :value="transitionDrafts[cut.key]?.curve ?? transitionDefaultCurve(cut.type)"
                          :disabled="!canEditNow"
                          @change="onTransitionCurveChange(cut.key, $event)"
                        >
                          <option v-for="opt in transitionCurveOptions(cut.type)" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
                        </select>
                      </div>
                      <div class="wb-sheet-actions">
                        <button
                          v-if="!cut.existing"
                          type="button"
                          class="wb-mini-btn is-accent"
                          :disabled="!canEditNow"
                          @click="addTransitionForCut(cut)"
                        >添加转场</button>
                        <template v-else>
                          <button
                            type="button"
                            class="wb-mini-btn is-accent"
                            :disabled="!canEditNow"
                            @click="updateTransitionForCut(cut)"
                          >应用修改</button>
                          <button
                            type="button"
                            class="wb-mini-btn is-danger"
                            :disabled="!canEditNow"
                            @click="removeTransitionForCut(cut)"
                          >删除转场</button>
                        </template>
                      </div>
                    </template>
                  </div>
                </template>
              </template>

              <template v-else-if="activeSheet === 'text-style'">
                <p v-if="!selectedItem || selectedItem.kind !== 'text'" class="wb-sheet-empty">请先在时间线选择一个文字/字幕条目。</p>
                <template v-else>
                  <p class="wb-sheet-note">
                    已选：{{ selectedItem.content || '文字' }} · 调整后点「应用」，上方预览立即更新
                  </p>
                  <div class="wb-style-section">
                    <div class="wb-style-section-title">样式模板</div>
                    <div class="wb-style-presets">
                      <button
                        v-for="preset in textStylePresets"
                        :key="preset.id"
                        type="button"
                        class="wb-style-preset"
                        :class="{ 'is-active': textStyleEdit.presetId === preset.id }"
                        :disabled="!canEditNow"
                        @click="selectTextStylePreset(preset)"
                      >
                        <strong>{{ preset.name }}</strong>
                        <span>{{ preset.description || '' }}</span>
                      </button>
                    </div>
                  </div>
                  <div class="wb-style-section">
                    <div class="wb-style-section-title">字体与填充</div>
                    <div class="wb-style-row">
                      <span>字体预览</span>
                      <div class="wb-font-preview" :style="{ fontFamily: textStyleFontPreview }">字体 Aa 123</div>
                    </div>
                    <div class="wb-style-row">
                      <span>系统字体</span>
                      <div class="wb-style-chips">
                        <button
                          v-for="fam in systemFontFamilies"
                          :key="fam"
                          type="button"
                          class="wb-chip"
                          :class="{ 'is-active': !textStyleEdit.draft.font_asset_id && textStyleEdit.draft.font_family === fam }"
                          :disabled="!canEditNow"
                          @click="selectSystemFont(fam)"
                        >{{ fam }}</button>
                      </div>
                    </div>
                    <div v-if="projectFonts.length" class="wb-style-row">
                      <span>项目字体</span>
                      <div class="wb-style-chips">
                        <button
                          v-for="font in projectFonts"
                          :key="font.id"
                          type="button"
                          class="wb-chip"
                          :class="{ 'is-active': textStyleEdit.draft.font_asset_id === font.id }"
                          :style="{ fontFamily: projectFontCss(font, projectId, font.family) }"
                          :disabled="!canEditNow"
                          @click="selectProjectFont(font)"
                        >{{ font.name || font.family }}</button>
                      </div>
                    </div>
                    <div class="wb-style-row">
                      <span>字体库</span>
                      <div class="wb-style-chips">
                        <button type="button" class="wb-mini-btn" :disabled="!canEditNow" @click="openLibrarySheet('fonts')">打开字体素材库 / 导入</button>
                      </div>
                    </div>
                    <div class="wb-style-row">
                      <span>字号</span>
                      <input v-model.number="textStyleEdit.draft.font_size" class="wb-range" type="range" min="8" max="200" step="1" :disabled="!canEditNow" />
                      <em>{{ textStyleEdit.draft.font_size }}px</em>
                    </div>
                    <div class="wb-style-row">
                      <span>粗细</span>
                      <div class="wb-style-chips">
                        <button
                          v-for="opt in textWeightOptions"
                          :key="opt.value"
                          type="button"
                          class="wb-chip"
                          :class="{ 'is-active': textStyleEdit.draft.font_weight === opt.value }"
                          :disabled="!canEditNow"
                          @click="textStyleEdit.draft.font_weight = opt.value"
                        >{{ opt.label }}</button>
                      </div>
                    </div>
                    <div class="wb-style-row">
                      <span>填充色</span>
                      <input v-model="textStyleEdit.draft.fill_color" class="wb-color-input" type="color" :disabled="!canEditNow" />
                      <input v-model.number="textStyleEdit.draft.fill_opacity_pct" class="wb-range" type="range" min="0" max="100" step="1" :disabled="!canEditNow" />
                      <em>{{ textStyleEdit.draft.fill_opacity_pct }}%</em>
                    </div>
                  </div>
                  <div class="wb-style-section">
                    <div class="wb-style-section-title">描边</div>
                    <div class="wb-style-row">
                      <span>描边色</span>
                      <input v-model="textStyleEdit.draft.stroke_color" class="wb-color-input" type="color" :disabled="!canEditNow" />
                      <input v-model.number="textStyleEdit.draft.stroke_width" class="wb-range" type="range" min="0" max="40" step="1" :disabled="!canEditNow" />
                      <em>宽 {{ textStyleEdit.draft.stroke_width }}</em>
                    </div>
                    <div class="wb-style-row">
                      <span>描边透明</span>
                      <input v-model.number="textStyleEdit.draft.stroke_opacity_pct" class="wb-range" type="range" min="0" max="100" step="1" :disabled="!canEditNow" />
                      <em>{{ textStyleEdit.draft.stroke_opacity_pct }}%</em>
                    </div>
                  </div>
                  <div class="wb-style-section">
                    <div class="wb-style-section-title">阴影</div>
                    <div class="wb-style-row">
                      <span>阴影色</span>
                      <input v-model="textStyleEdit.draft.shadow_color" class="wb-color-input" type="color" :disabled="!canEditNow" />
                      <input v-model.number="textStyleEdit.draft.shadow_opacity_pct" class="wb-range" type="range" min="0" max="100" step="1" :disabled="!canEditNow" />
                      <em>{{ textStyleEdit.draft.shadow_opacity_pct }}%</em>
                    </div>
                    <div class="wb-style-row">
                      <span>模糊</span>
                      <input v-model.number="textStyleEdit.draft.shadow_blur" class="wb-range" type="range" min="0" max="64" step="1" :disabled="!canEditNow" />
                      <em>{{ textStyleEdit.draft.shadow_blur }}</em>
                    </div>
                    <div class="wb-style-row">
                      <span>水平偏移</span>
                      <input v-model.number="textStyleEdit.draft.shadow_offset_x" class="wb-range" type="range" min="-64" max="64" step="1" :disabled="!canEditNow" />
                      <em>{{ textStyleEdit.draft.shadow_offset_x }}</em>
                    </div>
                    <div class="wb-style-row">
                      <span>垂直偏移</span>
                      <input v-model.number="textStyleEdit.draft.shadow_offset_y" class="wb-range" type="range" min="-64" max="64" step="1" :disabled="!canEditNow" />
                      <em>{{ textStyleEdit.draft.shadow_offset_y }}</em>
                    </div>
                  </div>
                  <div class="wb-style-section">
                    <div class="wb-style-section-title">背景</div>
                    <div class="wb-style-row">
                      <span>背景色</span>
                      <input v-model="textStyleEdit.draft.bg_color" class="wb-color-input" type="color" :disabled="!canEditNow" />
                      <input v-model.number="textStyleEdit.draft.bg_opacity_pct" class="wb-range" type="range" min="0" max="100" step="1" :disabled="!canEditNow" />
                      <em>{{ textStyleEdit.draft.bg_opacity_pct }}%</em>
                    </div>
                    <div class="wb-style-row">
                      <span>内边距</span>
                      <input v-model.number="textStyleEdit.draft.bg_padding" class="wb-range" type="range" min="0" max="80" step="1" :disabled="!canEditNow" />
                      <em>{{ textStyleEdit.draft.bg_padding }}</em>
                    </div>
                  </div>
                  <div class="wb-style-section">
                    <div class="wb-style-section-title">排版</div>
                    <div class="wb-style-row">
                      <span>对齐</span>
                      <div class="wb-style-chips">
                        <button
                          v-for="opt in textAlignOptions"
                          :key="opt.value"
                          type="button"
                          class="wb-chip"
                          :class="{ 'is-active': textStyleEdit.draft.alignment === opt.value }"
                          :disabled="!canEditNow"
                          @click="textStyleEdit.draft.alignment = opt.value"
                        >{{ opt.label }}</button>
                      </div>
                    </div>
                    <div class="wb-style-row">
                      <span>锚点</span>
                      <div class="wb-style-chips">
                        <button
                          v-for="opt in textAnchorOptions"
                          :key="opt.value"
                          type="button"
                          class="wb-chip"
                          :class="{ 'is-active': textStyleEdit.draft.anchor === opt.value }"
                          :disabled="!canEditNow"
                          @click="textStyleEdit.draft.anchor = opt.value"
                        >{{ opt.label }}</button>
                      </div>
                    </div>
                    <div class="wb-style-row">
                      <span>行高</span>
                      <input v-model.number="textStyleEdit.draft.line_height" class="wb-range" type="range" min="0.8" max="2.2" step="0.05" :disabled="!canEditNow" />
                      <em>{{ Number(textStyleEdit.draft.line_height).toFixed(2) }}</em>
                    </div>
                    <div class="wb-style-row">
                      <span>安全区宽</span>
                      <input v-model.number="textStyleEdit.draft.safe_width_pct" class="wb-range" type="range" min="50" max="100" step="1" :disabled="!canEditNow" />
                      <em>{{ textStyleEdit.draft.safe_width_pct }}%</em>
                    </div>
                  </div>
                  <p v-if="actionError" class="wb-sheet-error">{{ actionError }}</p>
                  <div class="wb-sheet-actions">
                    <button type="button" class="wb-mini-btn is-accent" :disabled="!canEditNow" @click="applyTextStyle">应用</button>
                    <button type="button" class="wb-mini-btn" @click="closeSheet">取消</button>
                  </div>
                </template>
              </template>

              <template v-else-if="activeSheet === 'speed'">
                <template v-if="!speedEditingItem || speedEditingItem.kind !== 'clip'">
                  <p class="wb-sheet-empty">请先在时间线选择一个视频或音频片段。</p>
                </template>
                <template v-else>
                  <p class="wb-sheet-note">
                    已选：{{ speedEditingItem.asset_name || speedEditingItem.name || '片段' }} · 原素材 {{ formatClock(speedSourceDurationMs) }}
                  </p>
                  <div class="wb-speed-modes" role="tablist" aria-label="变速方式">
                    <button
                      type="button"
                      class="wb-speed-mode"
                      :class="{ 'is-active': speedMode === 'uniform' }"
                      data-speed-mode="uniform"
                      :disabled="!canEditNow"
                      @click="setSpeedMode('uniform')"
                    >匀速</button>
                    <button
                      type="button"
                      class="wb-speed-mode"
                      :class="{ 'is-active': speedMode === 'curve' }"
                      data-speed-mode="curve"
                      :disabled="!canEditNow"
                      @click="setSpeedMode('curve')"
                    >曲线</button>
                  </div>
                  <div class="wb-style-row">
                    <span>{{ speedMode === 'curve' ? '整体倍速' : '倍速' }}</span>
                    <input
                      v-model.number="speedDraft"
                      class="wb-range"
                      type="range"
                      :min="BASE_SPEED_MIN"
                      :max="BASE_SPEED_MAX"
                      step="0.05"
                      data-speed-base
                      :disabled="!canEditNow"
                    />
                    <em>{{ speedDraftValue.toFixed(2) }}×</em>
                  </div>
                  <div class="wb-chip-row">
                    <button
                      v-for="v in [0.5, 0.75, 1, 1.5, 2]"
                      :key="v"
                      type="button"
                      class="wb-chip"
                      :class="{ 'is-active': Math.abs(speedDraftValue - v) < 0.001 }"
                      :disabled="!canEditNow"
                      @click="speedDraft = v"
                    >{{ v }}×</button>
                  </div>
                  <div class="wb-speed-duration" data-speed-duration>
                    <span>片段时长 <em>{{ (speedDraftDurationMs / 1000).toFixed(2) }}s</em></span>
                    <span v-if="speedMode === 'curve'">平均 {{ (speedDraftValue * speedCurveAverage).toFixed(2) }}× · {{ speedRealtimeHint }}</span>
                    <span v-else>0.25×–4×，后续片段自动跟随</span>
                  </div>
                  <template v-if="speedMode === 'curve' && speedCurveDraft">
                    <div class="wb-speed-presets">
                      <button
                        v-for="preset in SPEED_PRESETS"
                        :key="preset.id"
                        type="button"
                        class="wb-chip"
                        :class="{ 'is-active': isSpeedPresetActive(preset) }"
                        :data-speed-preset="preset.id"
                        :disabled="!canEditNow"
                        @click="setSpeedPreset(preset)"
                      >{{ preset.label }}</button>
                      <button type="button" class="wb-chip" :disabled="!canEditNow" @click="resetSpeedCurve">重置</button>
                    </div>
                    <svg
                      class="wb-speed-chart"
                      viewBox="0 0 300 140"
                      role="img"
                      aria-label="速度曲线编辑"
                      data-speed-chart
                      @pointermove="onSpeedChartPointerMove"
                      @pointerup="endSpeedPointDrag"
                      @pointercancel="endSpeedPointDrag"
                      @pointerleave="endSpeedPointDrag"
                      @dblclick="onSpeedChartDoubleClick"
                    >
                      <rect x="1" y="1" width="298" height="138" rx="8" class="wb-speed-chart-bg" />
                      <line
                        v-for="label in speedRateLabels"
                        :key="label.speed"
                        :x1="SPEED_CHART_PAD_X"
                        :x2="SPEED_CHART_WIDTH - SPEED_CHART_PAD_X"
                        :y1="label.y"
                        :y2="label.y"
                        class="wb-speed-chart-grid"
                      />
                      <text
                        v-for="label in speedRateLabels"
                        :key="'label-' + label.speed"
                        :x="2"
                        :y="label.y + 3"
                        class="wb-speed-chart-label"
                      >{{ label.speed }}×</text>
                      <path :d="speedChartPath" class="wb-speed-chart-curve" />
                      <circle
                        v-for="(point, index) in speedCurvePoints"
                        :key="index + '-' + point.at"
                        :cx="speedChartX(point.at)"
                        :cy="speedChartY(point.speed)"
                        :r="index === speedPointIndex ? 5.5 : 4"
                        class="wb-speed-chart-point"
                        :class="{ 'is-selected': index === speedPointIndex }"
                        :data-speed-point-index="index"
                        @pointerdown="beginSpeedPointDrag(index, $event)"
                        @click.stop="speedPointIndex = index"
                      />
                    </svg>
                    <p class="wb-speed-hint">双击图表加点、拖动圆点调整；最多 {{ SPEED_MAX_POINTS_UI }} 个控制点，曲线平均倍速决定片段总时长。</p>
                    <div class="wb-speed-point-head">
                      <span>控制点 {{ speedPointIndex + 1 }} / {{ speedCurvePoints.length }}</span>
                      <div class="wb-speed-point-actions">
                        <button
                          type="button"
                          class="wb-mini-btn"
                          :disabled="!canEditNow || speedCurvePoints.length >= SPEED_MAX_POINTS_UI"
                          @click="addSpeedPoint"
                        >添加控制点</button>
                        <button
                          type="button"
                          class="wb-mini-btn is-danger"
                          :disabled="!canEditNow || speedSelectedPointIsEdge"
                          @click="removeSpeedPoint"
                        >删除控制点</button>
                      </div>
                    </div>
                    <template v-if="speedSelectedPoint">
                      <div class="wb-style-row">
                        <span>位置</span>
                        <input
                          class="wb-range"
                          type="range"
                          min="1"
                          max="99"
                          step="1"
                          :value="Math.round(speedSelectedPoint.at * 100)"
                          :disabled="!canEditNow || speedSelectedPointIsEdge"
                          @input="setSelectedPointAtPct(readRangeNumber($event))"
                        />
                        <em>{{ Math.round(speedSelectedPoint.at * 100) }}%</em>
                      </div>
                      <div class="wb-style-row">
                        <span>速度</span>
                        <input
                          class="wb-range"
                          type="range"
                          :min="SPEED_MIN"
                          :max="SPEED_MAX_UI"
                          step="0.05"
                          :value="speedSelectedPoint.speed"
                          :disabled="!canEditNow"
                          @input="setSelectedPointSpeed(readRangeNumber($event))"
                        />
                        <em>{{ Number(speedSelectedPoint.speed).toFixed(2) }}×</em>
                      </div>
                      <div class="wb-style-row">
                        <span>缓动</span>
                        <div class="wb-style-chips">
                          <button
                            v-for="[key, label] in speedEasingOptions"
                            :key="key"
                            type="button"
                            class="wb-chip"
                            :class="{ 'is-active': speedSelectedPoint.easing === key }"
                            :disabled="!canEditNow || speedSelectedPointIsLast"
                            @click="setSelectedPointEasing(key)"
                          >{{ label }}</button>
                        </div>
                      </div>
                    </template>
                    <p class="wb-speed-summary">
                      曲线平均 {{ speedCurveAverage.toFixed(2) }}× · 整体 {{ (speedDraftValue * speedCurveAverage).toFixed(2) }}× · {{ speedRealtimeHint }}
                    </p>
                  </template>
                  <p v-if="actionError" class="wb-sheet-error">{{ actionError }}</p>
                  <div class="wb-sheet-actions">
                    <button type="button" class="wb-mini-btn is-accent" :disabled="!canEditNow" @click="applySpeed">应用变速</button>
                    <button type="button" class="wb-mini-btn" @click="closeSheet">取消</button>
                  </div>
                </template>
              </template>

              <template v-else-if="activeSheet === 'volume'">
                <p v-if="!audioSheetItem || audioSheetItem.kind !== 'clip'" class="wb-sheet-empty">请先在时间线选择一个片段。</p>
                <template v-else>
                  <p class="wb-sheet-note">
                    已选：{{ audioSheetItem.asset_name || audioSheetItem.name || '片段' }} · {{ audioIsAudioTrack ? '音频增强（预览保持可见）' : '视频原声音量' }}
                  </p>
                  <div class="wb-style-section">
                    <div class="wb-style-section-title">基础音量与增益</div>
                    <div class="wb-style-row">
                      <span>音量</span>
                      <input
                        v-model.number="volumeDraft"
                        class="wb-range"
                        type="range"
                        min="0"
                        max="100"
                        step="1"
                        :disabled="mutedDraft || (audioIsAudioTrack && envelopeEnabledDraft)"
                      />
                      <em>{{ volumeDraft }}%</em>
                    </div>
                    <div v-if="audioIsAudioTrack && envelopeEnabledDraft" class="wb-sheet-note wb-audio-hint">自定义包络使用绝对增益，音量在包络点中设置。</div>
                    <div class="wb-style-row">
                      <span>静音</span>
                      <div class="wb-style-chips">
                        <button
                          type="button"
                          class="wb-chip"
                          :class="{ 'is-active': mutedDraft }"
                          :disabled="!canEditNow"
                          @click="mutedDraft = !mutedDraft"
                        >
                          {{ mutedDraft ? '已静音（点击取消）' : '静音' }}
                        </button>
                      </div>
                    </div>
                    <div class="wb-style-row">
                      <span>增益</span>
                      <input
                        class="wb-range"
                        type="range"
                        min="-60"
                        max="0"
                        step="0.5"
                        :value="audioGainDraft"
                        :disabled="!canEditNow"
                        @input="audioGainDraft = Math.round(readRangeNumber($event) * 10) / 10"
                      />
                      <em>{{ Number(audioGainDraft).toFixed(1) }} dB</em>
                    </div>
                  </div>

                  <template v-if="audioIsAudioTrack">
                    <div class="wb-style-section">
                      <div class="wb-style-section-title">淡入 / 淡出</div>
                      <div class="wb-style-row">
                        <span>淡入</span>
                        <input
                          class="wb-range"
                          type="range"
                          :min="0"
                          :max="audioEnvelopeDuration"
                          step="10"
                          :value="fadeInDraft"
                          :disabled="!canEditNow"
                          @input="fadeInDraft = Math.round(readRangeNumber($event))"
                        />
                        <em>{{ fadeInDraft }} ms</em>
                      </div>
                      <div class="wb-style-row">
                        <span>淡出</span>
                        <input
                          class="wb-range"
                          type="range"
                          :min="0"
                          :max="audioEnvelopeDuration"
                          step="10"
                          :value="fadeOutDraft"
                          :disabled="!canEditNow"
                          @input="fadeOutDraft = Math.round(readRangeNumber($event))"
                        />
                        <em>{{ fadeOutDraft }} ms</em>
                      </div>
                    </div>

                    <div class="wb-style-section">
                      <div class="wb-style-section-title">音量包络（2–64 点）</div>
                      <div class="wb-style-row">
                        <span>自定义</span>
                        <label class="wb-switch">
                          <input
                            type="checkbox"
                            :checked="envelopeEnabledDraft"
                            :disabled="!canEditNow"
                            @change="onEnvelopeToggle"
                          />
                          <span>{{ envelopeEnabledDraft ? '启用包络' : '使用基础音量' }}</span>
                        </label>
                        <button
                          type="button"
                          class="wb-mini-btn"
                          :disabled="!canEditNow || !envelopeEnabledDraft"
                          @click="resetEnvelopeFlat"
                        >拉平</button>
                      </div>
                      <template v-if="envelopeEnabledDraft">
                        <svg class="wb-speed-chart wb-env-chart" viewBox="0 0 300 104" role="img" aria-label="音量包络图">
                          <rect x="1" y="1" width="298" height="102" rx="8" class="wb-speed-chart-bg" />
                          <template v-for="guide in envelopeChartGuides" :key="guide.db">
                            <line
                              :x1="ENV_CHART_PAD_X"
                              :x2="ENV_CHART_WIDTH - ENV_CHART_PAD_X"
                              :y1="guide.y"
                              :y2="guide.y"
                              class="wb-speed-chart-grid"
                            />
                            <text :x="2" :y="guide.y + 3" class="wb-speed-chart-label">{{ guide.db }}dB</text>
                          </template>
                          <path :d="envelopeChartPath" class="wb-speed-chart-curve" />
                          <circle
                            v-for="(dot, index) in envelopeChartDots"
                            :key="index"
                            :cx="dot.x"
                            :cy="dot.y"
                            r="4"
                            class="wb-speed-chart-point is-selected"
                          />
                        </svg>
                        <div class="wb-env-point-list">
                          <div v-for="(point, index) in envelopeDraft" :key="index + '-' + point.at_ms" class="wb-env-point-row">
                            <span class="wb-env-index">{{ index + 1 }}</span>
                            <input
                              class="wb-env-time"
                              type="number"
                              min="0"
                              :max="audioEnvelopeDuration"
                              step="10"
                              :value="point.at_ms"
                              :disabled="!canEditNow"
                              @change="onEnvelopeAtChange(index, $event)"
                            />
                            <input
                              class="wb-range wb-env-gain-range"
                              type="range"
                              min="-60"
                              max="0"
                              step="0.5"
                              :value="point.gain_db"
                              :disabled="!canEditNow"
                              @input="onEnvelopeGainInput(index, $event)"
                            />
                            <em class="wb-env-gain">{{ Number(point.gain_db).toFixed(1) }} dB</em>
                            <select
                              class="wb-env-select"
                              :value="point.easing || 'linear'"
                              :disabled="!canEditNow"
                              @change="onEnvelopeEasingChange(index, $event)"
                            >
                              <option v-for="opt in ENVELOPE_EASING_OPTIONS" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
                            </select>
                            <button
                              type="button"
                              class="wb-mini-btn is-danger wb-env-del"
                              :disabled="!canEditNow || envelopeDraft.length <= 2"
                              @click="removeEnvelopePoint(index)"
                            >删</button>
                          </div>
                        </div>
                        <div class="wb-style-row">
                          <button
                            type="button"
                            class="wb-mini-btn"
                            :disabled="!canEditNow || envelopeDraft.length >= 64"
                            @click="addEnvelopePointAtPlayhead"
                          >在播放头加点（{{ envelopeDraft.length }}/64）</button>
                        </div>
                      </template>
                    </div>

                    <div class="wb-style-section">
                      <div class="wb-style-section-title">按对白闪避</div>
                      <div class="wb-style-row">
                        <span>压低</span>
                        <input v-model.number="duckDbDraft" class="wb-range" type="range" min="-60" max="-1" step="1" :disabled="!canEditNow" />
                        <em>{{ duckDbDraft }} dB</em>
                      </div>
                      <div class="wb-style-row">
                        <span>提前</span>
                        <input v-model.number="duckAttackDraft" class="wb-range" type="range" min="0" max="1000" step="50" :disabled="!canEditNow" />
                        <em>{{ duckAttackDraft }} ms</em>
                      </div>
                      <div class="wb-style-row">
                        <span>恢复</span>
                        <input v-model.number="duckReleaseDraft" class="wb-range" type="range" min="0" max="1000" step="50" :disabled="!canEditNow" />
                        <em>{{ duckReleaseDraft }} ms</em>
                      </div>
                      <div class="wb-style-row">
                        <button
                          type="button"
                          class="wb-mini-btn"
                          :disabled="!canEditNow || duckingBusy"
                          @click="applyDuckingToDraft"
                        >{{ duckingBusy ? '读取对白…' : '按字幕生成包络' }}</button>
                        <span class="wb-sheet-note wb-audio-hint">默认 -12 dB / 200 / 400 ms，最多 15 段</span>
                      </div>
                      <p v-if="duckWarning" class="wb-sheet-note wb-audio-warn">{{ duckWarning }}</p>
                    </div>
                  </template>
                  <p v-else class="wb-sheet-note wb-audio-hint">视频片段仅支持基础音量与 audio_gain；淡入淡出、包络和对白闪避请对音频轨片段使用。</p>
                  <p v-if="actionError" class="wb-sheet-error">{{ actionError }}</p>
                  <p v-if="envelopeError" class="wb-sheet-error">{{ envelopeError }}</p>
                  <p class="wb-sheet-note">
                    已选增益 {{ Number(audioGainDraft).toFixed(1) }} dB · 音量 {{ volumeDraft }}%{{ mutedDraft ? ' · 静音' : '' }}{{ audioIsAudioTrack && envelopeEnabledDraft ? ' · 包络 ' + envelopeDraft.length + ' 点' : '' }}
                  </p>
                  <div class="wb-sheet-actions">
                    <button type="button" class="wb-mini-btn is-accent" :disabled="!canEditNow" @click="applyVolume">应用音频</button>
                    <button type="button" class="wb-mini-btn" @click="closeSheet">取消</button>
                  </div>
                </template>
              </template>

              <template v-else-if="activeSheet === 'filter'">
                <p v-if="!selectedItem || selectedItem.kind !== 'clip' || selectedItem.track_type !== 'video'" class="wb-sheet-empty">请先在时间线选择一个视频片段。</p>
                <template v-else>
                  <p class="wb-sheet-note">
                    已选：{{ selectedItem.asset_name || selectedItem.name || '片段' }} · 滤镜按列表顺序叠加（{{ selectedFilterEffects.length }} 个）
                  </p>
                  <div v-if="selectedFilterEffects.length" class="wb-filter-active-list">
                    <div v-for="effect in selectedFilterEffects" :key="effect.id" class="wb-filter-card">
                      <div class="wb-filter-card-head">
                        <div class="wb-filter-title">
                          <strong>{{ filterLabel(effect.type) }}</strong>
                          <span v-if="!filterSpecOf(effect.type)" class="wb-filter-unsupported">PC 滤镜，暂不支持在手机上调整</span>
                        </div>
                        <div class="wb-filter-card-actions">
                          <label v-if="filterSpecOf(effect.type)" class="wb-switch">
                            <input type="checkbox" :checked="effect.enabled !== false" :disabled="!canEditNow" @change="onFilterToggle(effect, $event)" />
                            <span>{{ effect.enabled !== false ? '启用' : '关闭' }}</span>
                          </label>
                          <button type="button" class="wb-mini-btn is-danger" :disabled="!canEditNow" @click="removeFilter(effect)">移除</button>
                        </div>
                      </div>
                      <template v-if="filterSpecOf(effect.type)">
                        <div v-for="param in filterParamsOf(effect.type)" :key="param.name" class="wb-filter-param">
                          <div class="wb-filter-param-head">
                            <span>{{ param.label }}</span>
                            <span class="wb-filter-val">{{ formatFilterValue(filterParamValue(effect, param)) }}</span>
                          </div>
                          <input
                            class="wb-range"
                            type="range"
                            :min="param.min"
                            :max="param.max"
                            :step="filterStep(param)"
                            :value="filterParamValue(effect, param)"
                            :disabled="!canEditNow || effect.enabled === false"
                            @input="onFilterInput(effect, param, $event)"
                            @change="onFilterChange(effect, param, $event)"
                          />
                        </div>
                      </template>
                    </div>
                  </div>
                  <p v-else class="wb-filter-empty">还没有滤镜，点下方预设即可添加；调整时上方预览保持实时更新。</p>
                  <div v-if="addableFilters.length" class="wb-filter-add">
                    <button v-for="spec in addableFilters" :key="spec.type" type="button" class="wb-filter-add-btn" :disabled="!canEditNow" @click="addFilter(spec.type)">
                      <strong>{{ spec.label }}</strong>
                      <span>{{ spec.description || '' }}</span>
                    </button>
                  </div>
                  <p v-else-if="filterCatalog.length" class="wb-filter-empty">全部内置滤镜都已添加到该片段。</p>
                </template>
              </template>

              <template v-else-if="activeSheet === 'storyboard'">
                <p class="wb-sheet-note">手动创建/编辑故事板（复用 storyboards[]，保留未知字段）；批准后可绑定到时间线。段落模式按 beat 落地时长对账，镜头模式按候选区间编辑。</p>
                <p v-if="editLocked" class="wb-sheet-note wb-sheet-warn">{{ lockMessage }}</p>
                <p v-if="actionError" class="wb-sheet-error is-sticky">{{ actionError }}</p>
                <div class="wb-style-section">
                  <div class="wb-style-section-title">新建故事板</div>
                  <label class="wb-field-label">名称</label>
                  <input v-model="storyboardNew.name" class="wb-input" type="text" maxlength="120" :disabled="!canEditNow" />
                  <label class="wb-field-label">模式</label>
                  <div class="wb-chip-row">
                    <button type="button" class="wb-chip" :class="{ 'is-active': storyboardNew.mode === 'beats' }" :disabled="!canEditNow" @click="storyboardNew.mode = 'beats'">段落 beats</button>
                    <button type="button" class="wb-chip" :class="{ 'is-active': storyboardNew.mode === 'shots' }" :disabled="!canEditNow" @click="storyboardNew.mode = 'shots'">镜头 shots</button>
                  </div>
                  <label class="wb-field-label">简述（可选）</label>
                  <input v-model="storyboardNew.brief" class="wb-input" type="text" maxlength="600" :disabled="!canEditNow" />
                  <div class="wb-sheet-actions">
                    <button type="button" class="wb-mini-btn is-accent" :disabled="!canEditNow || storyboardBusy" @click="createStoryboardFromForm">新建故事板</button>
                  </div>
                </div>

                <div class="wb-style-section">
                  <div class="wb-style-section-title">故事板列表（{{ storyboards.length }}）</div>
                  <p v-if="!storyboards.length" class="wb-sheet-empty">还没有故事板。</p>
                  <div v-else class="wb-chip-row">
                    <button
                      v-for="board in storyboards"
                      :key="board.id"
                      type="button"
                      class="wb-chip"
                      :class="{ 'is-active': storyboardSelectedId === board.id }"
                      @click="selectStoryboard(board.id)"
                    >{{ board.name || '故事板' }} · {{ storyboardModeLabel(board.mode) }} · {{ storyboardStatusLabel(board.status) }}{{ boundStoryboardId === board.id ? ' · 已绑定' : '' }}</button>
                  </div>
                </div>

                <template v-if="storyboardForm && storyboardSelected">
                  <div class="wb-style-section">
                    <div class="wb-style-section-title">故事板信息 · {{ storyboardSelected.id }} · r{{ storyboardSelected.revision }}</div>
                    <p class="wb-sheet-note">
                      状态：{{ storyboardStatusLabel(storyboardSelected.status) }} · 模式：{{ storyboardModeLabel(storyboardSelected.mode) }}{{ storyboardSelected.approved_at ? ' · 批准于 ' + storyboardSelected.approved_at : '' }} · 绑定：{{ boundStoryboardId === storyboardSelected.id ? '当前时间线' : '未绑定' }}
                    </p>
                    <label class="wb-field-label">名称</label>
                    <input v-model="storyboardForm.name" class="wb-input" type="text" maxlength="120" :disabled="!canEditNow || storyboardBusy" />
                    <label class="wb-field-label">简述</label>
                    <input v-model="storyboardForm.brief" class="wb-input" type="text" maxlength="600" :disabled="!canEditNow || storyboardBusy" />
                    <div class="wb-field-row">
                      <div>
                        <label class="wb-field-label">目标时长（秒）</label>
                        <input v-model.number="storyboardForm.targetSec" class="wb-input" type="number" min="0" step="0.1" :disabled="!canEditNow || storyboardBusy" />
                      </div>
                      <div>
                        <label class="wb-field-label">总范围下限（秒）</label>
                        <input v-model.number="storyboardForm.lowSec" class="wb-input" type="number" min="0" step="0.1" :disabled="!canEditNow || storyboardBusy" />
                      </div>
                      <div>
                        <label class="wb-field-label">总范围上限（秒）</label>
                        <input v-model.number="storyboardForm.highSec" class="wb-input" type="number" min="0" step="0.1" :disabled="!canEditNow || storyboardBusy" />
                      </div>
                    </div>
                    <div class="wb-sheet-actions">
                      <button type="button" class="wb-mini-btn is-accent" :disabled="!canEditNow || storyboardBusy" @click="saveStoryboardHeader">保存基础信息</button>
                      <button type="button" class="wb-mini-btn" :disabled="!canEditNow || storyboardBusy || (storyboardSelected.issues?.length ?? 0) > 0" @click="approveStoryboard">批准故事板</button>
                      <button type="button" class="wb-mini-btn" :disabled="!canEditNow || storyboardBusy || storyboardSelected.status !== 'approved'" @click="bindStoryboard">绑定到时间线</button>
                    </div>
                    <div v-if="(storyboardSelected.issues?.length ?? 0) > 0" class="wb-story-messages">
                      <p v-for="(issue, idx) in storyboardSelected.issues" :key="'issue-' + idx" class="wb-sheet-error">校验问题：{{ issue }}</p>
                    </div>
                    <div v-if="(storyboardSelected.warnings?.length ?? 0) > 0" class="wb-story-messages">
                      <p v-for="(warning, idx) in storyboardSelected.warnings" :key="'warning-' + idx" class="wb-sheet-warn">提示：{{ warning }}</p>
                    </div>
                  </div>

                  <div v-if="storyboardForm.mode === 'beats'" class="wb-style-section">
                    <div class="wb-style-section-title">段落列表（{{ storyboardForm.beats.length }}）</div>
                    <div v-for="(beat, index) in storyboardForm.beats" :key="beat.id || ('new-beat-' + index)" class="wb-story-card">
                      <div class="wb-story-card-head">
                        <strong>段落 {{ index + 1 }}{{ beat.id ? ' · ' + beat.id : ' · 未保存' }}</strong>
                        <span v-if="storyboardLandingForBeat(index, beat.id)" class="wb-badge">{{ landingStatusLabel(storyboardLandingForBeat(index, beat.id)?.status) }} · {{ Math.round(storyboardLandingForBeat(index, beat.id)?.actual_duration_ms ?? 0) }}ms</span>
                      </div>
                      <label class="wb-field-label">目的</label>
                      <input v-model="beat.purpose" class="wb-input" type="text" maxlength="120" :disabled="!canEditNow || storyboardBusy" />
                      <label class="wb-field-label">叙事角色</label>
                      <div class="wb-chip-row">
                        <button v-for="opt in STORYBOARD_NARRATIVE_ROLES" :key="opt.value" type="button" class="wb-chip" :class="{ 'is-active': beat.narrative_role === opt.value }" :disabled="!canEditNow || storyboardBusy" @click="beat.narrative_role = opt.value">{{ opt.label }}</button>
                      </div>
                      <div class="wb-field-row">
                        <div>
                          <label class="wb-field-label">目标（秒）</label>
                          <input v-model.number="beat.targetSec" class="wb-input" type="number" min="0" step="0.1" :disabled="!canEditNow || storyboardBusy" />
                        </div>
                        <div>
                          <label class="wb-field-label">范围下限</label>
                          <input v-model.number="beat.lowSec" class="wb-input" type="number" min="0.1" step="0.1" :disabled="!canEditNow || storyboardBusy" />
                        </div>
                        <div>
                          <label class="wb-field-label">范围上限</label>
                          <input v-model.number="beat.highSec" class="wb-input" type="number" min="0.1" step="0.1" :disabled="!canEditNow || storyboardBusy" />
                        </div>
                      </div>
                      <label class="wb-field-label">备注（可选）</label>
                      <input v-model="beat.notes" class="wb-input" type="text" maxlength="300" :disabled="!canEditNow || storyboardBusy" />
                      <div class="wb-sheet-actions">
                        <button type="button" class="wb-mini-btn" :disabled="!canEditNow || storyboardBusy || index === 0" @click="moveBeatForm(index, -1)">上移</button>
                        <button type="button" class="wb-mini-btn" :disabled="!canEditNow || storyboardBusy || index === storyboardForm.beats.length - 1" @click="moveBeatForm(index, 1)">下移</button>
                        <button type="button" class="wb-mini-btn is-danger" :disabled="!canEditNow || storyboardBusy" @click="removeBeatForm(index)">删除</button>
                      </div>
                    </div>
                    <div class="wb-sheet-actions">
                      <button type="button" class="wb-mini-btn" :disabled="!canEditNow || storyboardBusy" @click="addBeatForm">添加段落</button>
                      <button type="button" class="wb-mini-btn is-accent" :disabled="!canEditNow || storyboardBusy" @click="saveStoryboardBeats">保存段落列表</button>
                    </div>
                    <p class="wb-sheet-note">段落 order 按当前顺序自动编号；已有段落 id 与未知字段会保留；范围总和必须与故事板总范围相交。</p>
                  </div>

                  <div v-else class="wb-style-section">
                    <div class="wb-style-section-title">镜头列表（{{ storyboardForm.shots.length }}）</div>
                    <p v-if="!storyboardForm.shots.length" class="wb-sheet-empty">还没有镜头，点下方「添加镜头」。</p>
                    <div v-for="(shot, index) in storyboardForm.shots" :key="shot.id || ('shot-' + index)" class="wb-story-card">
                      <div class="wb-story-card-head">
                        <strong>镜头 {{ index + 1 }} · {{ shot.id || '未保存' }}</strong>
                        <span class="wb-badge">{{ storyboardShotStatusLabel(shot.status) }} · {{ landingStatusLabel(storyboardLandingForShot(shot.id)?.status) }} · {{ Math.round(storyboardLandingForShot(shot.id)?.actual_duration_ms ?? 0) }}ms</span>
                      </div>
                      <label class="wb-field-label">意图</label>
                      <input v-model="shot.intent" class="wb-input" type="text" maxlength="300" :disabled="!canEditNow || storyboardBusy" />
                      <div class="wb-field-row">
                        <div>
                          <label class="wb-field-label">目标（秒）</label>
                          <input v-model.number="shot.targetSec" class="wb-input" type="number" min="0.1" step="0.1" :disabled="!canEditNow || storyboardBusy" />
                        </div>
                        <div>
                          <label class="wb-field-label">范围下限</label>
                          <input v-model.number="shot.lowSec" class="wb-input" type="number" min="0" step="0.1" :disabled="!canEditNow || storyboardBusy" />
                        </div>
                        <div>
                          <label class="wb-field-label">范围上限</label>
                          <input v-model.number="shot.highSec" class="wb-input" type="number" min="0" step="0.1" :disabled="!canEditNow || storyboardBusy" />
                        </div>
                      </div>
                      <label class="wb-field-label">状态</label>
                      <div class="wb-chip-row">
                        <button v-for="opt in STORYBOARD_SHOT_STATUSES" :key="opt.value" type="button" class="wb-chip" :class="{ 'is-active': shot.status === opt.value }" :disabled="!canEditNow || storyboardBusy" @click="shot.status = opt.value">{{ opt.label }}</button>
                      </div>
                      <label class="wb-field-label">候选区间（可选，单个；选择素材后填写秒数）</label>
                      <select v-model="shot.candidateAssetId" class="wb-input" :disabled="!canEditNow || storyboardBusy">
                        <option value="">无候选</option>
                        <option v-for="asset in storyboardAssetOptions" :key="asset.asset_id" :value="asset.asset_id">{{ asset.name }}{{ asset.duration_ms ? ' · ' + (asset.duration_ms / 1000).toFixed(1) + 's' : '' }}</option>
                      </select>
                      <div v-if="shot.candidateAssetId" class="wb-field-row">
                        <div>
                          <label class="wb-field-label">候选入点（秒）</label>
                          <input v-model.number="shot.candidateInSec" class="wb-input" type="number" min="0" step="0.05" :disabled="!canEditNow || storyboardBusy" />
                        </div>
                        <div>
                          <label class="wb-field-label">候选出点（秒）</label>
                          <input v-model.number="shot.candidateOutSec" class="wb-input" type="number" min="0.05" step="0.05" :disabled="!canEditNow || storyboardBusy" />
                        </div>
                      </div>
                      <label class="wb-field-label">备注（可选）</label>
                      <input v-model="shot.notes" class="wb-input" type="text" maxlength="300" :disabled="!canEditNow || storyboardBusy" />
                      <div class="wb-sheet-actions">
                        <button type="button" class="wb-mini-btn is-accent" :disabled="!canEditNow || storyboardBusy || !shot.id" @click="saveShotForm(shot)">保存镜头</button>
                        <button type="button" class="wb-mini-btn is-danger" :disabled="!canEditNow || storyboardBusy || !shot.id" @click="deleteShotForm(shot)">删除镜头</button>
                      </div>
                    </div>
                    <div class="wb-sheet-actions">
                      <button type="button" class="wb-mini-btn is-accent" :disabled="!canEditNow || storyboardBusy" @click="addShotQuick">添加镜头</button>
                    </div>
                    <p class="wb-sheet-note">镜头支持意图、时长范围、状态、备注与单个候选素材区间；删除后剩余镜头自动重新编号。</p>
                  </div>
                </template>
              </template>

              <template v-else-if="activeSheet === 'track'">
                <p v-if="!trackSheetTrack" class="wb-sheet-empty">轨道已不存在，请关闭面板后重试。</p>
                <template v-else>
                  <p class="wb-sheet-note">
                    轨道：{{ trackSheetTrack.name || trackShortLabel(trackSheetTrack) }} · 类型：{{ trackTypeLabel(trackSheetTrack.type) }} · 点击下方开关切换轨道状态
                  </p>
                  <p v-if="editLocked" class="wb-sheet-note wb-sheet-warn">{{ lockMessage }}</p>
                  <p v-if="trackSheetTrack.state?.locked" class="wb-sheet-note">该轨道已锁定：轨道上的条目不可编辑或移动，可随时在这里解锁。</p>
                  <p v-if="audioSoloActive" class="wb-sheet-note">当前有音频轨处于独奏：仅独奏且未静音的音频轨可听。</p>
                  <p v-if="actionError" class="wb-sheet-error is-sticky">{{ actionError }}</p>
                  <div class="wb-style-section">
                    <div class="wb-style-section-title">轨道开关</div>
                    <div class="wb-chip-row">
                      <button
                        v-for="opt in TRACK_STATE_OPTIONS"
                        :key="opt.key"
                        type="button"
                        class="wb-chip"
                        :class="{ 'is-active': !!trackSheetTrack.state?.[opt.key] }"
                        :disabled="!canEditNow"
                        @click="toggleTrackState(opt.key)"
                      >{{ opt.label }} · {{ trackSheetTrack.state?.[opt.key] ? '开' : '关' }}</button>
                    </div>
                    <p class="wb-sheet-note">静音/隐藏/独奏：存在独奏音频轨时，仅独奏且未静音的音频轨可听，其余音频轨条目暗显。锁定轨仍可在此解锁。</p>
                  </div>
                  <div class="wb-style-section">
                    <div class="wb-style-section-title">轨道管理</div>
                    <div class="wb-chip-row">
                      <button type="button" class="wb-chip" :disabled="!canEditNow" @click="addEmptyTrack('video')">新建视频轨</button>
                      <button type="button" class="wb-chip" :disabled="!canEditNow" @click="addEmptyTrack('audio')">新建音频轨</button>
                      <button type="button" class="wb-chip" :disabled="!canEditNow" @click="addEmptyTrack('subtitle')">新建字幕轨</button>
                      <button type="button" class="wb-chip" :disabled="!canEditNow" @click="addEmptyTrack('overlay')">新建叠加轨</button>
                    </div>
                    <p class="wb-sheet-note">新建空轨不会自动移动条目；视频/图片片段仍受多视频轨叠层挂账限制，只能位于首个可见视频轨。</p>
                    <div class="wb-sheet-actions">
                      <button type="button" class="wb-mini-btn is-danger" :disabled="!canEditNow || !trackSheetCanDelete" @click="deleteTrackFromSheet">删除此空轨</button>
                    </div>
                    <p class="wb-sheet-note">仅可删除空轨道且不能删除最后一条同类轨（叠加轨除外）；删除后同类型轨道 index 自动重排。</p>
                  </div>
                </template>
              </template>

              <template v-else-if="activeSheet === 'markers'">
                <p class="wb-sheet-note">标记会按时间显示在时间线刻度尺上；点击小旗或列表「跳转」可定位播放头。</p>
                <p v-if="actionError" class="wb-sheet-error is-sticky">{{ actionError }}</p>
                <div class="wb-style-section">
                  <div class="wb-style-section-title">添加标记</div>
                  <label class="wb-field-label">名称（最多 80 字，留空默认「标记」）</label>
                  <input
                    v-model="markerDraft.name"
                    class="wb-input"
                    type="text"
                    maxlength="80"
                    placeholder="例如：片头 / 高光 / 待删"
                    :disabled="!canEditNow"
                  />
                  <label class="wb-field-label">颜色</label>
                  <div class="wb-chip-row">
                    <button
                      v-for="opt in MARKER_COLORS"
                      :key="opt.value"
                      type="button"
                      class="wb-chip"
                      :class="['is-marker-' + opt.value, { 'is-active': markerDraft.color === opt.value }]"
                      :disabled="!canEditNow"
                      @click="markerDraft.color = opt.value"
                    >{{ opt.label }}</button>
                  </div>
                  <label class="wb-field-label">备注（可选）</label>
                  <input
                    v-model="markerDraft.note"
                    class="wb-input"
                    type="text"
                    maxlength="200"
                    placeholder="备注"
                    :disabled="!canEditNow"
                  />
                  <div class="wb-field-row">
                    <div>
                      <label class="wb-field-label">精确时间（秒，播放头 {{ (Math.round(currentMs) / 1000).toFixed(2) }}s）</label>
                      <input
                        v-model.number="markerDraft.timeSec"
                        class="wb-input"
                        type="number"
                        min="0"
                        step="0.05"
                        inputmode="decimal"
                        :disabled="!canEditNow"
                      />
                    </div>
                  </div>
                  <div class="wb-sheet-actions">
                    <button type="button" class="wb-mini-btn is-accent" :disabled="!canEditNow" @click="addMarkerAtPlayhead">在播放头添加</button>
                    <button type="button" class="wb-mini-btn" :disabled="!canEditNow" @click="addMarkerAtTime">按时间添加</button>
                  </div>
                  <p class="wb-sheet-note">「在播放头添加」使用当前播放头时间（{{ formatClock(currentMs) }}）与上面的名称/颜色/备注；「按时间添加」使用精确时间输入框。</p>
                </div>
                <div class="wb-style-section">
                  <div class="wb-style-section-title">已有标记（{{ markers.length }}）</div>
                  <p v-if="!markers.length" class="wb-sheet-empty">还没有标记，点上方按钮在播放头添加。</p>
                  <div v-else class="wb-marker-list">
                    <div v-for="marker in markers" :key="marker.id" class="wb-marker-row">
                      <div class="wb-marker-row-main">
                        <span class="wb-marker-dot" :class="'is-marker-' + normalizeMarkerColor(marker.color)"></span>
                        <div class="wb-marker-info">
                          <div class="wb-marker-line">
                            <strong class="wb-marker-name">{{ marker.name || '标记' }}</strong>
                            <span class="wb-marker-time">{{ markerTimeLabel(marker.time_ms) }}</span>
                          </div>
                          <p v-if="marker.note" class="wb-marker-note">{{ marker.note }}</p>
                        </div>
                      </div>
                      <div class="wb-marker-actions">
                        <button type="button" class="wb-mini-btn" @click="jumpToMarker(marker)">跳转</button>
                        <button type="button" class="wb-mini-btn" :disabled="!canEditNow" @click="startEditMarker(marker)">编辑</button>
                        <button type="button" class="wb-mini-btn is-danger" :disabled="!canEditNow" @click="removeMarker(marker)">删除</button>
                      </div>
                      <div v-if="markerEditId === marker.id" class="wb-marker-edit">
                        <label class="wb-field-label">名称</label>
                        <input v-model="markerEditDraft.name" class="wb-input" type="text" maxlength="80" :disabled="!canEditNow" />
                        <label class="wb-field-label">颜色</label>
                        <div class="wb-chip-row">
                          <button
                            v-for="opt in MARKER_COLORS"
                            :key="opt.value"
                            type="button"
                            class="wb-chip"
                            :class="['is-marker-' + opt.value, { 'is-active': markerEditDraft.color === opt.value }]"
                            :disabled="!canEditNow"
                            @click="markerEditDraft.color = opt.value"
                          >{{ opt.label }}</button>
                        </div>
                        <label class="wb-field-label">备注</label>
                        <input v-model="markerEditDraft.note" class="wb-input" type="text" maxlength="200" placeholder="留空可清除备注" :disabled="!canEditNow" />
                        <div class="wb-field-row">
                          <div>
                            <label class="wb-field-label">时间（秒）</label>
                            <input
                              v-model.number="markerEditDraft.timeSec"
                              class="wb-input"
                              type="number"
                              min="0"
                              step="0.05"
                              inputmode="decimal"
                              :disabled="!canEditNow"
                            />
                          </div>
                        </div>
                        <div class="wb-sheet-actions">
                          <button type="button" class="wb-mini-btn is-accent" :disabled="!canEditNow" @click="saveEditMarker(marker)">保存</button>
                          <button type="button" class="wb-mini-btn" @click="cancelEditMarker">取消</button>
                        </div>
                      </div>
                    </div>
                  </div>
                </div>
              </template>

              <template v-else-if="activeSheet === 'versions'">
                <p class="wb-sheet-note">
                  当前工作状态：<span class="wb-badge wb-version-badge" :class="{ 'is-draft': hasActiveDraft }">{{ hasActiveDraft ? '草稿' : '正式' }}</span>
                  · {{ hasActiveDraft ? '恢复会写入当前草稿（正式时间线不变）' : '恢复会覆盖正式时间线（旧正式自动备份）' }}
                </p>
                <p v-if="!canEditNow" class="wb-sheet-note wb-sheet-warn">{{ lockMessage || '当前已锁定，暂不能创建、恢复或删除快照' }}</p>
                <p v-if="versionsError" class="wb-sheet-error is-sticky">{{ versionsError }}</p>

                <div v-if="versionConfirm" class="wb-version-confirm">
                  <template v-if="versionConfirm.mode === 'restore'">
                    <div class="wb-version-confirm-title">确认恢复{{ versionConfirm.kind === 'version' ? '版本' : '检查点' }}？</div>
                    <div class="wb-version-confirm-row"><span>名称</span><strong>{{ versionConfirm.name }}</strong></div>
                    <div class="wb-version-confirm-row"><span>类型</span><span>{{ versionConfirm.kind === 'version' ? '版本' : '检查点' }}</span></div>
                    <div class="wb-version-confirm-row"><span>来源</span><span>{{ snapshotSourceLabel(versionConfirm.source) }}</span></div>
                    <div class="wb-version-confirm-row"><span>创建时间</span><span>{{ formatVersionTime(versionConfirm.createdAt) }}</span></div>
                    <div class="wb-version-confirm-row"><span>快照 revision</span><span>{{ versionConfirm.revision ?? '—' }}</span></div>
                    <p class="wb-version-confirm-text">
                      {{ hasActiveDraft
                        ? '恢复会用该快照覆盖当前草稿并清空草稿的撤销/重做历史；正式时间线不受影响。恢复前会自动把当前状态保存为检查点，可在检查点列表恢复。'
                        : '恢复会用该快照覆盖当前正式时间线并清空相关历史；旧正式文档会备份到 revisions。恢复前会自动把当前状态保存为检查点，可在检查点列表恢复。' }}
                    </p>
                    <div class="wb-sheet-actions">
                      <button type="button" class="wb-mini-btn is-accent" :disabled="!canEditNow || versionsBusy" @click="confirmVersionAction">确认恢复</button>
                      <button type="button" class="wb-mini-btn" @click="cancelVersionConfirm">取消</button>
                    </div>
                  </template>
                  <template v-else>
                    <div class="wb-version-confirm-title">删除这个{{ versionConfirm.kind === 'version' ? '版本' : '检查点' }}？</div>
                    <p class="wb-version-confirm-text">仅移除快照文件与记录，当前时间线不受影响。</p>
                    <div class="wb-sheet-actions">
                      <button type="button" class="wb-mini-btn is-danger" :disabled="!canEditNow || versionsBusy" @click="confirmVersionAction">确认删除</button>
                      <button type="button" class="wb-mini-btn" @click="cancelVersionConfirm">取消</button>
                    </div>
                  </template>
                </div>

                <div class="wb-style-section">
                  <div class="wb-style-section-title">快照来源</div>
                  <div class="wb-version-source-row">
                    <template v-if="hasActiveDraft">
                      <button
                        type="button"
                        class="wb-version-source-btn"
                        :class="{ 'is-active': versionSource === 'draft' }"
                        :disabled="!canEditNow || versionsBusy"
                        @click="versionSource = 'draft'"
                      >当前草稿</button>
                      <button
                        type="button"
                        class="wb-version-source-btn"
                        :class="{ 'is-active': versionSource === 'formal' }"
                        :disabled="!canEditNow || versionsBusy"
                        @click="versionSource = 'formal'"
                      >正式时间线</button>
                    </template>
                    <span v-else class="wb-version-source-static">正式时间线</span>
                  </div>
                  <p class="wb-sheet-note">
                    这是创建版本/检查点时的快照来源：当前将保存「{{ activeSnapshotSource() === 'draft' ? '当前草稿' : '正式时间线' }}」。
                  </p>
                </div>

                <div class="wb-style-section">
                  <div class="wb-style-section-title">创建版本</div>
                  <label class="wb-field-label">版本名称</label>
                  <input
                    v-model="versionName"
                    class="wb-input"
                    type="text"
                    maxlength="120"
                    placeholder="版本名，比如：粗剪 v1"
                    :disabled="!canEditNow || versionsBusy"
                  />
                  <label class="wb-field-label">描述（可选）</label>
                  <input
                    v-model="versionDescription"
                    class="wb-input"
                    type="text"
                    maxlength="200"
                    placeholder="备注这个版本的内容"
                    :disabled="!canEditNow || versionsBusy"
                  />
                  <div class="wb-sheet-actions">
                    <button type="button" class="wb-mini-btn is-accent" :disabled="!canEditNow || versionsBusy" @click="createVersionFromPanel">创建版本</button>
                  </div>
                </div>

                <div class="wb-style-section">
                  <div class="wb-style-section-title">版本（{{ versions.length }}）</div>
                  <p v-if="versionsLoading && !versions.length" class="wb-sheet-empty">加载中…</p>
                  <p v-else-if="!versions.length" class="wb-sheet-empty">还没有命名版本。先保存一个粗剪版本。</p>
                  <div v-else class="wb-version-list">
                    <div v-for="entry in versions" :key="entry.id" class="wb-version-row">
                      <div class="wb-version-row-head">
                        <strong class="wb-version-name">{{ entry.name }}</strong>
                        <span class="wb-badge wb-version-badge" :class="{ 'is-draft': entry.source === 'draft' }">{{ snapshotSourceLabel(entry.source) }}</span>
                      </div>
                      <p class="wb-version-meta">版本 {{ entry.revision }} · {{ formatVersionTime(entry.created_at) }}</p>
                      <p v-if="entry.description" class="wb-version-desc">{{ entry.description }}</p>
                      <div class="wb-version-actions">
                        <button type="button" class="wb-mini-btn is-accent" :disabled="!canEditNow || versionsBusy" @click="askVersionRestore(entry)">恢复</button>
                        <button type="button" class="wb-mini-btn is-danger" :disabled="!canEditNow || versionsBusy" @click="askVersionDelete(entry)">删除</button>
                      </div>
                    </div>
                  </div>
                </div>

                <div class="wb-style-section">
                  <div class="wb-style-section-title">检查点（{{ checkpoints.length }}）</div>
                  <label class="wb-field-label">检查点名称（可选，留空自动命名）</label>
                  <input
                    v-model="checkpointName"
                    class="wb-input"
                    type="text"
                    maxlength="120"
                    placeholder="检查点名，比如：AI 改稿前"
                    :disabled="!canEditNow || versionsBusy"
                  />
                  <div class="wb-sheet-actions">
                    <button type="button" class="wb-mini-btn is-accent" :disabled="!canEditNow || versionsBusy" @click="createCheckpointFromPanel">创建检查点</button>
                  </div>
                  <p class="wb-sheet-note">检查点 7 天后自动过期，每个会话最多保留 20 个。</p>
                  <p v-if="!checkpoints.length" class="wb-sheet-empty">还没有检查点。</p>
                  <div v-else class="wb-version-list">
                    <div v-for="entry in checkpoints" :key="entry.id" class="wb-version-row">
                      <div class="wb-version-row-head">
                        <strong class="wb-version-name">{{ entry.name }}</strong>
                        <span class="wb-badge wb-version-badge" :class="{ 'is-draft': entry.source === 'draft' }">{{ snapshotSourceLabel(entry.source) }}</span>
                        <span v-if="entry.reason === 'pre_restore'" class="wb-badge wb-version-badge is-auto">恢复前自动</span>
                      </div>
                      <p class="wb-version-meta">{{ formatVersionTime(entry.created_at) }}</p>
                      <p v-if="entry.expires_at" class="wb-version-meta">过期：{{ formatVersionTime(entry.expires_at) }}</p>
                      <div class="wb-version-actions">
                        <button type="button" class="wb-mini-btn is-accent" :disabled="!canEditNow || versionsBusy" @click="askCheckpointRestore(entry)">恢复</button>
                        <button type="button" class="wb-mini-btn is-danger" :disabled="!canEditNow || versionsBusy" @click="askCheckpointDelete(entry)">删除</button>
                      </div>
                    </div>
                  </div>
                </div>

                <div class="wb-style-section">
                  <div class="wb-version-section-head">
                    <div class="wb-style-section-title">最近变更</div>
                    <button type="button" class="wb-mini-btn" :disabled="versionsLoading || versionsBusy" @click="loadVersionPanel">刷新</button>
                  </div>
                  <p v-if="!recentChanges.length" class="wb-sheet-empty">还没有变更记录。</p>
                  <div v-else class="wb-change-list">
                    <div v-for="change in recentChanges" :key="change.revision" class="wb-change-row">
                      <div class="wb-change-main">
                        <span class="wb-change-summary">#{{ change.revision }} {{ change.summary }}</span>
                        <span class="wb-badge wb-version-badge" :class="{ 'is-draft': change.scope === 'draft' }">{{ snapshotSourceLabel(change.scope) }}</span>
                      </div>
                      <p class="wb-version-meta">{{ change.actor || 'user' }} · {{ formatVersionTime(change.at) }}</p>
                    </div>
                  </div>
                </div>
              </template>

              <template v-else-if="activeSheet === 'item'">
                <p v-if="!itemSheetItem" class="wb-sheet-empty">条目已不存在，请关闭面板后重新选择。</p>
                <template v-else>
                  <p class="wb-sheet-note">
                    已选：{{ itemSheetLabel }} · {{ itemSheetKindLabel }} · 当前轨：{{ itemSheetTrackLabel }}（{{ itemSheetTrackTypeLabel }}）
                  </p>
                  <p v-if="itemTrackLocked" class="wb-sheet-note wb-sheet-warn">当前轨道已锁定：移动/裁剪等操作可能被后端拒绝，请先在轨道设置解锁。</p>
                  <p v-if="editLocked" class="wb-sheet-note wb-sheet-warn">{{ lockMessage }}</p>
                  <p v-if="actionError" class="wb-sheet-error is-sticky">{{ actionError }}</p>

                  <div class="wb-style-section">
                    <div class="wb-style-section-title">联动组</div>
                    <template v-if="itemSheetItem.kind === 'clip'">
                      <template v-if="itemSheetItem.linked_group_id">
                        <p class="wb-sheet-note">
                          已联动：{{ itemSheetItem.linked_group_id }}<span v-if="itemLinkedTwin"> · 另一端：{{ itemDisplayLabel(itemLinkedTwin) }}（{{ itemTrackLabel(itemLinkedTwin) }}）</span>
                        </p>
                        <p class="wb-sheet-note">联动片段会同步移动/裁剪/变速/分割/删除；视频片段内嵌原声自动静音，由联动音频轨片段输出。</p>
                        <div class="wb-sheet-actions">
                          <button type="button" class="wb-mini-btn is-danger" :disabled="!canEditNow" @click="unlinkLinkedGroupForItem">解除联动</button>
                        </div>
                      </template>
                      <template v-else-if="itemCanCreateLinkedAudio">
                        <p class="wb-sheet-note">为当前视频片段在同素材同区间创建音频轨联动副本（音频轨输出原声，视频片段内嵌原声自动静音）。</p>
                        <div class="wb-sheet-actions">
                          <button type="button" class="wb-mini-btn is-accent" :disabled="!canEditNow" @click="createLinkedAudioForItem">创建联动音频</button>
                        </div>
                      </template>
                      <p v-else class="wb-sheet-note">联动组需由视频轨视频片段创建音频联动；当前片段不满足条件。</p>
                    </template>
                    <p v-else class="wb-sheet-note">联动组仅作用于视频/音频 clip 片段。</p>
                  </div>

                  <div class="wb-style-section">
                    <div class="wb-style-section-title">复制与粘贴</div>
                    <p class="wb-sheet-note">
                      剪贴板：{{ copiedItemId ? (copiedItemLabel || '条目') + '（粘贴到播放头 ' + formatClock(currentMs) + '）' : '为空，先点「复制」' }}
                    </p>
                    <div class="wb-sheet-actions">
                      <button type="button" class="wb-mini-btn" @click="copyItemToClipboard(itemSheetItem)">复制</button>
                      <button type="button" class="wb-mini-btn is-accent" :disabled="!canEditNow || !copiedItemId" @click="pasteAtPlayhead">粘贴到播放头</button>
                      <button type="button" class="wb-mini-btn" :disabled="!canEditNow" @click="doDuplicate">复制到后</button>
                      <button type="button" class="wb-mini-btn" :disabled="!canEditNow" @click="duplicateToEnd">复制到末尾</button>
                    </div>
                    <p class="wb-sheet-note">复制：只保存该条目到本地剪贴板；粘贴到播放头：放到当前播放头时间；复制到后：插入到当前条目之后并顺延后续片段；复制到末尾：放到兼容轨末尾。</p>
                  </div>

                  <div class="wb-style-section">
                    <div class="wb-style-section-title">精确时间</div>
                    <div class="wb-field-row">
                      <div>
                        <label class="wb-field-label">起始时间（秒）</label>
                        <input
                          v-model.number="itemDraft.startSec"
                          class="wb-input"
                          type="number"
                          min="0"
                          step="0.05"
                          inputmode="decimal"
                          :disabled="!canEditNow"
                        />
                      </div>
                    </div>
                    <div class="wb-sheet-actions">
                      <button type="button" class="wb-mini-btn is-accent" :disabled="!canEditNow" @click="applyItemStartTime">应用时间</button>
                    </div>
                    <template v-if="itemSheetItem.kind === 'clip'">
                      <div class="wb-field-row">
                        <div>
                          <label class="wb-field-label">源入点（秒）</label>
                          <input
                            v-model.number="itemDraft.inSec"
                            class="wb-input"
                            type="number"
                            min="0"
                            step="0.05"
                            inputmode="decimal"
                            :disabled="!canEditNow"
                          />
                        </div>
                        <div>
                          <label class="wb-field-label">源出点（秒）</label>
                          <input
                            v-model.number="itemDraft.outSec"
                            class="wb-input"
                            type="number"
                            min="0"
                            step="0.05"
                            inputmode="decimal"
                            :disabled="!canEditNow"
                          />
                        </div>
                      </div>
                      <div class="wb-sheet-actions">
                        <button type="button" class="wb-mini-btn is-accent" :disabled="!canEditNow" @click="applyItemTrim">应用裁剪</button>
                      </div>
                      <p class="wb-sheet-note">源入点/源出点仅对片段生效：可只改入点或只改出点，也可同时修改一次提交；源出点必须大于源入点且不超过素材时长。</p>
                    </template>
                    <template v-else-if="itemSheetItem.kind === 'text' || itemSheetItem.kind === 'overlay'">
                      <div class="wb-field-row">
                        <div>
                          <label class="wb-field-label">时长（秒）</label>
                          <input
                            v-model.number="itemDraft.durationSec"
                            class="wb-input"
                            type="number"
                            min="0.1"
                            step="0.1"
                            inputmode="decimal"
                            :disabled="!canEditNow"
                          />
                        </div>
                      </div>
                      <div class="wb-sheet-actions">
                        <button type="button" class="wb-mini-btn is-accent" :disabled="!canEditNow" @click="applyItemDuration">
                          {{ itemSheetItem.kind === 'text' ? '更新文字时长' : '更新贴纸时长' }}
                        </button>
                      </div>
                      <p class="wb-sheet-note">{{ itemSheetItem.kind === 'text' ? '文字' : '贴纸' }}时长最少 0.1 秒（100ms）。</p>
                    </template>
                  </div>

                  <div class="wb-style-section">
                    <div class="wb-style-section-title">跨轨移动</div>
                    <p class="wb-sheet-note">当前轨：{{ itemSheetTrackLabel }}（{{ itemSheetTrackTypeLabel }}）</p>
                    <template v-if="itemMoveTracks.length">
                      <div class="wb-chip-row">
                        <button
                          v-for="track in itemMoveTracks"
                          :key="track.id"
                          type="button"
                          class="wb-chip"
                          :class="{ 'is-active': moveTargetTrackId === track.id }"
                          :disabled="!canEditNow"
                          @click="moveTargetTrackId = track.id"
                        >{{ track.name || trackShortLabel(track) }}{{ track.state?.locked ? ' · 锁' : '' }}{{ track.state?.hidden ? ' · 隐' : '' }}</button>
                      </div>
                      <div class="wb-sheet-actions">
                        <button type="button" class="wb-mini-btn is-accent" :disabled="!canEditNow || !moveTargetTrackId" @click="moveItemToTrack">移动到该轨</button>
                      </div>
                    </template>
                    <p v-else class="wb-sheet-note">{{ itemIsVideoClip ? '多视频轨叠层合成已挂账（真机预览冻结），视频/图片片段仍只能位于首个可见视频轨。' : '没有其他兼容的目标轨道，可新建一条轨道并移动。' }}</p>
                    <div v-if="!itemIsVideoClip" class="wb-sheet-actions">
                      <button type="button" class="wb-mini-btn" :disabled="!canEditNow" @click="createTrackAndMove">
                        新建{{ trackTypeLabel(itemNewTrackType) }}轨并移动
                      </button>
                    </div>
                    <p class="wb-sheet-note">移动到锁定轨道会被后端拒绝并显示错误。</p>
                  </div>

                  <div class="wb-style-section">
                    <div class="wb-style-section-title">删除选项</div>
                    <div class="wb-chip-row">
                      <button
                        v-for="opt in DELETE_MODE_OPTIONS"
                        :key="opt.value"
                        type="button"
                        class="wb-chip"
                        :class="{ 'is-active': deleteMode === opt.value }"
                        @click="deleteMode = opt.value"
                      >{{ opt.label }}</button>
                    </div>
                    <div class="wb-chip-row">
                      <button
                        v-for="opt in RIPPLE_SCOPE_OPTIONS"
                        :key="opt.value"
                        type="button"
                        class="wb-chip"
                        :class="{ 'is-active': rippleScope === opt.value }"
                        :disabled="deleteMode !== 'ripple'"
                        @click="rippleScope = opt.value"
                      >波纹范围 · {{ opt.label }}</button>
                    </div>
                    <p class="wb-sheet-note">
                      {{ deleteMode === 'ripple' ? (rippleScope === 'all' ? '波纹删除：所有轨后续条目按被删时长前移，系统字幕由后端处理。' : rippleScope === 'linked' ? '联动波纹删除：本轨与联动片段所在轨的后续条目按各自被删时长前移，系统字幕由后端处理。' : '波纹删除：仅本轨后续条目按被删时长前移，系统字幕由后端处理。') : '留空删除：删除后保留空档，后续条目不前移。' }}
                    </p>
                    <div class="wb-sheet-actions">
                      <button type="button" class="wb-mini-btn is-danger" :disabled="!canEditNow" @click="doDelete">删除条目</button>
                    </div>
                  </div>
                </template>
              </template>

          </div>
          <div v-if="activeSheet === 'ai'" class="wb-composer">
            <textarea
              v-model="inputText"
              class="wb-textarea"
              rows="2"
              maxlength="20000"
              placeholder="告诉导演你想怎么剪，例如：按分析结果剪一个 15 秒左右的成片，并加上字幕"
              :disabled="!!turnActive"
              @keydown.enter.exact.prevent="sendAi"
            ></textarea>
            <button type="button" class="wb-mini-btn is-accent" :disabled="!!turnActive || sending || !inputText.trim()" @click="sendAi">
              {{ sending ? '发送中…' : turnActive ? '执行中…' : '发送' }}
            </button>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>

<style scoped>
.workbench {
  box-sizing: border-box;
  height: 100%;
  min-height: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: #111113;
  color: #f1ece1;
  position: relative;
  user-select: none;
  -webkit-user-select: none;
}

.wb-topbar {
  flex: none;
  height: 44px;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 0 10px;
  background: #1a1a1e;
  border-bottom: 1px solid rgba(255, 255, 255, 0.07);
}

.wb-icon-btn {
  width: 34px;
  height: 34px;
  border-radius: 10px;
  border: 1px solid rgba(255, 255, 255, 0.12);
  background: rgba(255, 255, 255, 0.05);
  color: #f1ece1;
  font-size: 18px;
  line-height: 1;
}

.wb-top-title {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 6px;
}

.wb-title-text {
  font-size: 14px;
  font-weight: 650;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.wb-draft-badge {
  flex: none;
  font-size: 10px;
  padding: 2px 7px;
  border-radius: 999px;
  background: rgba(46, 122, 75, 0.28);
  color: #8fe0ad;
}

.wb-draft-badge.is-draft {
  background: rgba(232, 176, 92, 0.24);
  color: #f4c87d;
}

.wb-top-actions {
  flex: none;
  display: flex;
  gap: 6px;
}

.wb-top-btn {
  height: 32px;
  padding: 0 10px;
  border-radius: 10px;
  border: 1px solid rgba(255, 255, 255, 0.14);
  background: rgba(255, 255, 255, 0.06);
  color: #f1ece1;
  font-size: 12px;
  font-weight: 600;
}

.wb-top-btn.is-accent {
  background: #e8b05c;
  border-color: #e8b05c;
  color: #1b1712;
}

.wb-top-btn.is-running {
  border-color: #e8b05c;
  color: #f4c87d;
}

.wb-top-btn:disabled {
  opacity: 0.4;
}

.wb-lock-banner {
  flex: none;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 12px;
  background: rgba(180, 60, 50, 0.35);
  color: #ffd7d2;
  font-size: 12px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.06);
}

.wb-lock-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #ff7b6f;
  box-shadow: 0 0 8px rgba(255, 123, 111, 0.8);
}

.wb-draft-bar {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 5px 10px;
  background: rgba(232, 176, 92, 0.14);
  color: #f4d6a4;
  font-size: 11px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.06);
}

.wb-draft-actions {
  flex: none;
  display: flex;
  gap: 6px;
}

.wb-mini-btn {
  height: 28px;
  padding: 0 10px;
  border-radius: 8px;
  border: 1px solid rgba(255, 255, 255, 0.16);
  background: rgba(255, 255, 255, 0.08);
  color: #f1ece1;
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
}

.wb-mini-btn.is-accent {
  background: #e8b05c;
  border-color: #e8b05c;
  color: #1b1712;
}

.wb-mini-btn.is-danger {
  border-color: rgba(255, 120, 110, 0.5);
  color: #ffb3ab;
}

.wb-mini-btn:disabled {
  opacity: 0.4;
}

.wb-message {
  position: absolute;
  top: 50px;
  left: 10px;
  right: 10px;
  z-index: 120;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 12px;
  border-radius: 10px;
  background: rgba(32, 86, 55, 0.95);
  color: #e7ffe9;
  font-size: 12px;
  box-shadow: 0 6px 18px rgba(0, 0, 0, 0.35);
}

.wb-message.is-error {
  background: rgba(126, 42, 35, 0.96);
  color: #ffe1dd;
}

.wb-message-close {
  border: 0;
  background: transparent;
  color: inherit;
  font-size: 16px;
  line-height: 1;
}

.wb-loading {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  color: #b8b4aa;
  font-size: 13px;
}

.wb-load-error {
  color: #ffb3ab;
  padding: 0 20px;
  text-align: center;
}

.wb-preview-stage {
  flex: 0 0 40%;
  min-height: 168px;
  display: flex;
  flex-direction: column;
  background: #0b0b0c;
  padding: 8px 10px 6px;
  box-sizing: border-box;
}

.wb-preview-host {
  flex: 1;
  min-height: 0;
  position: relative;
  border-radius: 10px;
  overflow: hidden;
  background: #000;
  display: flex;
  align-items: center;
  justify-content: center;
}

.wb-preview-fallback-bg {
  width: 100%;
  height: 100%;
  background: #000;
}

.wb-preview-placeholder,
.wb-preview-error {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 14px;
  text-align: center;
  color: #b8b4aa;
  font-size: 12px;
}

.wb-preview-error p {
  margin: 0;
  color: #ffb3ab;
  line-height: 1.45;
  word-break: break-word;
}

.wb-transport {
  flex: none;
  height: 42px;
  display: flex;
  align-items: center;
  gap: 10px;
  padding-top: 6px;
}

.wb-play-btn {
  height: 32px;
  min-width: 62px;
  padding: 0 14px;
  border-radius: 999px;
  border: 0;
  background: #e8b05c;
  color: #1b1712;
  font-size: 13px;
  font-weight: 700;
}

.wb-play-btn:disabled {
  opacity: 0.4;
}

.wb-time {
  font-size: 13px;
  font-variant-numeric: tabular-nums;
  color: #f1ece1;
}

.wb-transport-hint {
  flex: 1;
  min-width: 0;
  text-align: right;
  font-size: 11px;
  color: #8f8a80;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.wb-timeline-area {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  background: #17171a;
  border-top: 1px solid rgba(255, 255, 255, 0.07);
}

.wb-timeline-head {
  flex: none;
  height: 32px;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 0 10px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.05);
}

.wb-timeline-title {
  font-size: 12px;
  font-weight: 650;
  color: #ded9cf;
}

.wb-timeline-hint {
  flex: 1;
  min-width: 0;
  font-size: 10px;
  color: #7e7a72;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.wb-zoom {
  flex: none;
  display: flex;
  align-items: center;
  gap: 4px;
}

.wb-zoom-btn {
  width: 26px;
  height: 24px;
  border-radius: 7px;
  border: 1px solid rgba(255, 255, 255, 0.14);
  background: rgba(255, 255, 255, 0.06);
  color: #f1ece1;
  font-size: 14px;
  line-height: 1;
}

.wb-zoom-val {
  font-size: 10px;
  color: #8f8a80;
  min-width: 42px;
  text-align: center;
}

.wb-timeline-viewport {
  flex: 1;
  min-height: 0;
  position: relative;
  overflow: hidden;
  touch-action: pan-x;
}

.wb-timeline-scroll {
  position: absolute;
  inset: 0;
  overflow-x: auto;
  overflow-y: hidden;
  -webkit-overflow-scrolling: touch;
  scrollbar-width: none;
  touch-action: pan-x;
}

.wb-timeline-scroll::-webkit-scrollbar {
  display: none;
}

.wb-timeline-content {
  position: relative;
  height: 100%;
  min-height: 100%;
}

.wb-ruler-row {
  position: relative;
  height: 22px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.05);
}

.wb-tick {
  position: absolute;
  top: 0;
  bottom: 0;
  width: 1px;
  background: rgba(255, 255, 255, 0.12);
  pointer-events: none;
}

.wb-tick-label {
  position: absolute;
  top: 4px;
  left: 4px;
  font-size: 9px;
  color: #8c877d;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.wb-track-row {
  position: relative;
  border-bottom: 1px solid rgba(255, 255, 255, 0.05);
  box-sizing: border-box;
}

.wb-track-row.is-video {
  height: 68px;
  background: rgba(255, 255, 255, 0.015);
}

.wb-track-row.is-subtitle,
.wb-track-row.is-overlay {
  height: 38px;
}

.wb-track-row.is-audio {
  height: 56px;
}

.wb-track-label {
  position: sticky;
  left: 0;
  z-index: 8;
  display: inline-flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 2px;
  width: 38px;
  height: 100%;
  padding: 2px 0;
  font-size: 9px;
  font-weight: 700;
  color: #9b968c;
  background: rgba(23, 23, 26, 0.94);
  border-right: 1px solid rgba(255, 255, 255, 0.06);
  pointer-events: auto;
  cursor: pointer;
  user-select: none;
  -webkit-tap-highlight-color: transparent;
  box-sizing: border-box;
}

.wb-track-label:active {
  background: rgba(232, 176, 92, 0.18);
}

.wb-track-lane {
  position: absolute;
  left: 0;
  right: 0;
  top: 0;
  bottom: 0;
}

.wb-video-clip,
.wb-text-item,
.wb-overlay-item,
.wb-audio-clip {
  position: absolute;
  top: 4px;
  bottom: 4px;
  box-sizing: border-box;
  border-radius: 7px;
  border: 2px solid transparent;
  overflow: hidden;
  background: #2a2a30;
}

.wb-video-clip {
  background: #26262c;
}

.wb-clip.is-selected,
.wb-video-clip.is-selected,
.wb-text-item.is-selected,
.wb-overlay-item.is-selected,
.wb-audio-clip.is-selected {
  border-color: #ffcf70;
  box-shadow: 0 0 0 1px rgba(255, 207, 112, 0.35);
  z-index: 4;
}

.wb-video-clip.is-dim,
.wb-audio-clip.is-dim {
  opacity: 0.45;
}

.wb-video-clip.is-reordering {
  transform: scale(1.03);
  opacity: 0.85;
  z-index: 6;
}

.wb-thumbs {
  position: absolute;
  inset: 0;
  display: flex;
  pointer-events: none;
}

.wb-thumb {
  flex: 1;
  min-width: 0;
  height: 100%;
  background-size: cover;
  background-position: center;
  background-color: #1d1d21;
}

.wb-clip-shade {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  height: 22px;
  background: linear-gradient(180deg, transparent, rgba(0, 0, 0, 0.72));
  pointer-events: none;
}

.wb-clip-meta {
  position: absolute;
  left: 5px;
  right: 4px;
  bottom: 2px;
  display: flex;
  align-items: center;
  gap: 3px;
  pointer-events: none;
  z-index: 2;
}

.wb-clip-name {
  flex: 1;
  min-width: 0;
  font-size: 9px;
  color: #f5f1e8;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  text-shadow: 0 1px 2px rgba(0, 0, 0, 0.8);
}

.wb-badge {
  flex: none;
  font-size: 8px;
  line-height: 1.3;
  padding: 1px 4px;
  border-radius: 4px;
  background: rgba(0, 0, 0, 0.6);
  color: #ffdca3;
}

.wb-text-item {
  top: 5px;
  bottom: 5px;
  background: linear-gradient(180deg, #3d5f86, #2f4a6a);
  display: flex;
  align-items: center;
  padding: 0 8px;
}

.wb-text-item.is-title {
  background: linear-gradient(180deg, #7a5a2a, #5c421e);
}

.wb-text-content {
  font-size: 10px;
  color: #f5f1e8;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  pointer-events: none;
}

.wb-overlay-item {
  top: 4px;
  bottom: 4px;
  background: linear-gradient(180deg, #5a447a, #3f3159);
}

.wb-overlay-item.is-dim {
  opacity: 0.45;
}

.wb-overlay-item .wb-clip-meta {
  left: 38px;
}

.wb-overlay-thumb {
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  width: 34px;
  background-size: cover;
  background-position: center;
  background-color: #1d1d21;
  pointer-events: none;
}

.wb-number-input {
  width: 84px;
  height: 30px;
  border-radius: 8px;
  border: 1px solid rgba(255, 255, 255, 0.16);
  background: rgba(255, 255, 255, 0.06);
  color: #f1ece1;
  padding: 0 8px;
  font-size: 12px;
  box-sizing: border-box;
}

.wb-audio-clip {
  top: 4px;
  bottom: 4px;
  background: linear-gradient(180deg, #2f5a45, #234433);
}

.wb-wave-wrap {
  position: absolute;
  left: 2px;
  right: 2px;
  top: 2px;
  height: 30px;
  overflow: hidden;
  pointer-events: none;
}

.wb-trim-handle {
  position: absolute;
  top: 0;
  bottom: 0;
  width: 12px;
  z-index: 7;
  background: rgba(255, 207, 112, 0.92);
  display: flex;
  align-items: center;
  justify-content: center;
  touch-action: none;
}

.wb-trim-handle::after {
  content: '';
  width: 2px;
  height: 16px;
  border-radius: 2px;
  background: rgba(27, 23, 18, 0.75);
}

.wb-trim-handle.is-left {
  left: 0;
  border-radius: 5px 0 0 5px;
}

.wb-trim-handle.is-right {
  right: 0;
  border-radius: 0 5px 5px 0;
}

.wb-playhead {
  position: absolute;
  left: 50%;
  top: 0;
  bottom: 0;
  width: 2px;
  margin-left: -1px;
  background: #ffcf70;
  z-index: 20;
  pointer-events: none;
  box-shadow: 0 0 8px rgba(255, 207, 112, 0.55);
}

.wb-playhead-cap {
  position: absolute;
  top: 0;
  left: 50%;
  width: 12px;
  height: 12px;
  margin-left: -6px;
  border-radius: 3px 3px 8px 8px;
  background: #ffcf70;
}

.wb-snap-guide {
  position: absolute;
  top: 0;
  bottom: 0;
  width: 1px;
  background: rgba(108, 200, 255, 0.9);
  z-index: 19;
  pointer-events: none;
}

.wb-empty-hint {
  position: absolute;
  left: 50%;
  top: 52%;
  transform: translate(-50%, -50%);
  font-size: 11px;
  color: #969187;
  white-space: nowrap;
  pointer-events: none;
  z-index: 15;
}

.wb-toolbar {
  flex: none;
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 54px;
  padding: 6px 10px;
  overflow-x: auto;
  background: #1b1b1f;
  border-top: 1px solid rgba(255, 255, 255, 0.08);
  box-sizing: border-box;
  scrollbar-width: none;
}

.wb-toolbar::-webkit-scrollbar {
  display: none;
}

.wb-tool-btn {
  flex: none;
  height: 40px;
  padding: 0 12px;
  border-radius: 11px;
  border: 1px solid rgba(255, 255, 255, 0.12);
  background: rgba(255, 255, 255, 0.06);
  color: #f1ece1;
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
}

.wb-tool-btn.is-primary {
  background: #e8b05c;
  border-color: #e8b05c;
  color: #1b1712;
}

.wb-tool-btn.is-danger {
  border-color: rgba(255, 120, 110, 0.45);
  color: #ffb3ab;
}

.wb-tool-btn:disabled {
  opacity: 0.35;
}

/* Text style sheet */
.wb-style-section {
  margin-top: 10px;
  padding: 8px 10px 10px;
  border-radius: 12px;
  background: rgba(255, 255, 255, 0.04);
  border: 1px solid rgba(255, 255, 255, 0.06);
}

.wb-style-section-title {
  margin-bottom: 6px;
  font-size: 11px;
  font-weight: 650;
  letter-spacing: 0.04em;
  color: #cfc8ba;
}

.wb-style-presets {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 6px;
}

.wb-style-preset {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 8px 6px;
  border-radius: 10px;
  border: 1px solid rgba(255, 255, 255, 0.1);
  background: rgba(255, 255, 255, 0.05);
  color: #f5f1e8;
  text-align: left;
}

.wb-style-preset strong {
  font-size: 12px;
  font-weight: 650;
}

.wb-style-preset span {
  font-size: 9px;
  line-height: 1.35;
  color: #a9a397;
}

.wb-style-preset.is-active {
  border-color: #ffcf70;
  background: rgba(255, 207, 112, 0.14);
}

.wb-style-preset:disabled,
.wb-style-row input:disabled,
.wb-style-chips button:disabled {
  opacity: 0.45;
}

.wb-style-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 6px;
}

.wb-style-row > span {
  flex: none;
  width: 56px;
  font-size: 11px;
  color: #b7b2a8;
}

.wb-style-row .wb-range {
  flex: 1 1 auto;
  min-width: 0;
}

.wb-style-row > em {
  flex: none;
  min-width: 42px;
  text-align: right;
  font-style: normal;
  font-size: 11px;
  color: #f4d6a4;
}

.wb-color-input {
  flex: none;
  width: 32px;
  height: 26px;
  padding: 0;
  border: 1px solid rgba(255, 255, 255, 0.14);
  border-radius: 7px;
  background: transparent;
}

.wb-style-chips {
  display: flex;
  flex: 1 1 auto;
  flex-wrap: wrap;
  gap: 5px;
}

.wb-style-chips .wb-chip.is-active {
  border-color: #ffcf70;
  background: rgba(255, 207, 112, 0.18);
  color: #ffe2ae;
}

/* Transform & keyframes sheet */
.wb-text-kf-badge {
  flex: none;
  margin-left: 5px;
}

.wb-transform-hint {
  margin: 4px 0 0;
  color: #f4c87d;
}

.wb-transform-row {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 6px;
}

.wb-kf-toggle {
  flex: none;
  width: 28px;
  height: 30px;
  padding: 0;
  border-radius: 8px;
  border: 1px solid rgba(255, 255, 255, 0.16);
  background: rgba(255, 255, 255, 0.05);
  color: #8f8a80;
  font-size: 14px;
  line-height: 1;
}

.wb-kf-toggle.is-on {
  color: #ffcf70;
  border-color: rgba(255, 207, 112, 0.55);
}

.wb-kf-toggle.is-here {
  background: rgba(255, 207, 112, 0.24);
  color: #fff1cf;
}

.wb-kf-toggle:disabled {
  opacity: 0.4;
}

.wb-transform-label {
  flex: none;
  width: 46px;
  padding: 0;
  border: 0;
  background: transparent;
  color: #cfc8ba;
  font-size: 11px;
  text-align: left;
  white-space: nowrap;
}

.wb-transform-row.is-active .wb-transform-label {
  color: #ffe2ae;
}

.wb-transform-label:disabled {
  opacity: 0.5;
}

.wb-transform-range {
  flex: 1 1 auto;
  min-width: 0;
}

.wb-transform-number {
  flex: none;
  width: 62px;
  height: 28px;
  padding: 0 6px;
  border-radius: 8px;
  border: 1px solid rgba(255, 255, 255, 0.16);
  background: rgba(255, 255, 255, 0.06);
  color: #f1ece1;
  font-size: 11px;
  box-sizing: border-box;
  -moz-appearance: textfield;
  appearance: textfield;
}

.wb-transform-number::-webkit-inner-spin-button,
.wb-transform-number::-webkit-outer-spin-button {
  -webkit-appearance: none;
  margin: 0;
}

.wb-transform-number:disabled {
  opacity: 0.45;
}

.wb-kf-prop-tabs {
  margin-top: 4px;
  gap: 5px;
}

.wb-kf-prop-chip {
  height: 26px;
  padding: 0 9px;
  font-size: 11px;
}

.wb-kf-track {
  position: relative;
  height: 34px;
  margin-top: 10px;
  border-radius: 10px;
  border: 1px solid rgba(255, 255, 255, 0.1);
  background: rgba(255, 255, 255, 0.04);
}

.wb-kf-track.is-disabled {
  opacity: 0.6;
}

.wb-kf-track::before {
  content: '';
  position: absolute;
  left: 12px;
  right: 12px;
  top: 50%;
  height: 2px;
  margin-top: -1px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.14);
}

.wb-kf-track-playhead {
  position: absolute;
  top: 4px;
  bottom: 4px;
  width: 2px;
  margin-left: -1px;
  border-radius: 1px;
  background: #e8b05c;
  opacity: 0.85;
  pointer-events: none;
  z-index: 1;
}

.wb-kf-diamond {
  position: absolute;
  top: 50%;
  width: 24px;
  height: 24px;
  margin: 0;
  padding: 0;
  border: 0;
  border-radius: 50%;
  background: transparent;
  color: #c9a15a;
  font-size: 15px;
  line-height: 1;
  transform: translate(-50%, -50%);
  touch-action: none;
  z-index: 2;
}

.wb-kf-diamond.is-selected {
  color: #fff1cf;
  background: rgba(255, 207, 112, 0.2);
}

.wb-kf-diamond.is-dragging {
  color: #ffffff;
  background: rgba(255, 207, 112, 0.34);
}

.wb-kf-diamond:disabled {
  opacity: 0.45;
}

.wb-kf-empty {
  margin: 6px 0 0;
  font-size: 11px;
  line-height: 1.45;
  color: #9d988e;
}

.wb-kf-editor-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-top: 8px;
}

.wb-kf-editor-label {
  flex: none;
  font-size: 11px;
  color: #b7b2a8;
}

.wb-kf-number {
  width: 64px;
}

.wb-kf-easing-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-top: 8px;
}

.wb-kf-easing-chips {
  margin-top: 0;
  gap: 5px;
}

.wb-kf-easing-chips .wb-chip {
  height: 26px;
  padding: 0 9px;
  font-size: 11px;
}

.wb-kf-easing-hint {
  margin: 6px 0 0;
}

/* Filter sheet */
.wb-filter-active-list {
  margin-top: 8px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.wb-filter-card {
  padding: 8px 10px 10px;
  border-radius: 12px;
  border: 1px solid rgba(255, 255, 255, 0.1);
  background: #232328;
}

.wb-filter-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.wb-filter-title {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.wb-filter-title strong {
  font-size: 13px;
  font-weight: 650;
}

.wb-filter-unsupported {
  font-size: 10px;
  line-height: 1.35;
  color: #c9a15a;
}

.wb-filter-card-actions {
  flex: none;
  display: flex;
  align-items: center;
  gap: 6px;
}

.wb-switch {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11px;
  color: #cfcac0;
}

.wb-switch input {
  width: 16px;
  height: 16px;
  margin: 0;
  accent-color: #e8b05c;
}

.wb-filter-param {
  margin-top: 8px;
}

.wb-filter-param-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 2px;
  font-size: 11px;
  color: #c7c2b8;
}

.wb-filter-val {
  flex: none;
  color: #f4d6a4;
  font-variant-numeric: tabular-nums;
}

.wb-filter-empty {
  margin: 12px 0 6px;
  text-align: center;
  font-size: 12px;
  color: #9d988e;
}

.wb-filter-add {
  margin-top: 10px;
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
  gap: 8px;
}

.wb-filter-add-btn {
  width: 100%;
  min-height: 48px;
  padding: 8px 10px;
  border-radius: 10px;
  border: 1px solid rgba(255, 255, 255, 0.14);
  background: rgba(255, 255, 255, 0.05);
  color: #f1ece1;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 3px;
  text-align: left;
}

.wb-filter-add-btn strong {
  font-size: 12px;
  font-weight: 650;
}

.wb-filter-add-btn span {
  font-size: 10px;
  line-height: 1.4;
  color: #a8a399;
}

.wb-filter-add-btn:disabled {
  opacity: 0.4;
}

/* Bottom sheets (teleported to body so the app tab bar can never cover them) */
.wb-sheet-mask {
  position: fixed;
  left: 0;
  right: 0;
  top: 0;
  height: 100%;
  z-index: 200;
  background: rgba(0, 0, 0, 0.62);
  display: flex;
  align-items: flex-end;
  justify-content: center;
  box-sizing: border-box;
  padding-bottom: env(safe-area-inset-bottom, 0px);
}

.wb-sheet {
  width: 100%;
  max-width: 640px;
  max-height: 82vh;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  box-sizing: border-box;
  padding: 0;
  border-radius: 18px 18px 0 0;
  background: #1d1d21;
  color: #f1ece1;
  box-shadow: 0 -10px 32px rgba(0, 0, 0, 0.5);
  transition: transform 0.18s ease;
  will-change: transform;
}

.wb-sheet.is-dragging {
  transition: none;
}

.wb-sheet-grab {
  flex: none;
  height: 18px;
  display: flex;
  align-items: center;
  justify-content: center;
  touch-action: none;
  cursor: grab;
}

.wb-sheet-grab span {
  width: 38px;
  height: 4px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.28);
}

.wb-sheet-head {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 2px 14px 10px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.06);
}

.wb-sheet-body {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  -webkit-overflow-scrolling: touch;
  overscroll-behavior: contain;
  touch-action: pan-y;
  padding: 2px 14px 16px;
}

.wb-sheet-body::-webkit-scrollbar {
  width: 3px;
}

.wb-sheet-body::-webkit-scrollbar-thumb {
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.18);
}

.wb-sheet-head h3 {
  margin: 0;
  font-size: 15px;
  font-weight: 650;
}

.wb-sheet-close {
  height: 28px;
  padding: 0 10px;
  border-radius: 8px;
  border: 1px solid rgba(255, 255, 255, 0.16);
  background: rgba(255, 255, 255, 0.06);
  color: #f1ece1;
  font-size: 12px;
}

.wb-sheet-note {
  margin: 8px 0;
  font-size: 12px;
  line-height: 1.5;
  color: #b7b2a8;
}

.wb-sheet-error {
  margin: 8px 0 0;
  font-size: 12px;
  color: #ffb3ab;
  line-height: 1.45;
}

.wb-sheet-empty {
  padding: 18px 0;
  text-align: center;
  font-size: 12px;
  color: #9d988e;
}

.wb-sheet-actions {
  margin-top: 12px;
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.wb-sheet-draft {
  margin-top: 8px;
  padding: 8px 10px;
  border-radius: 10px;
  background: rgba(232, 176, 92, 0.14);
  color: #f4d6a4;
  font-size: 11px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

/* AI sheet */
.wb-chat-list {
  margin-top: 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.wb-chat-row {
  display: flex;
  gap: 6px;
  align-items: flex-start;
}

.wb-chat-row.is-user {
  flex-direction: row-reverse;
}

.wb-chat-role {
  flex: none;
  width: 28px;
  padding-top: 5px;
  font-size: 10px;
  color: #8f8a80;
  text-align: center;
}

.wb-chat-bubble {
  max-width: 82%;
  padding: 8px 10px;
  border-radius: 12px;
  background: #2a2a30;
  font-size: 12px;
  line-height: 1.5;
}

.wb-chat-row.is-user .wb-chat-bubble {
  background: rgba(232, 176, 92, 0.22);
}

.wb-chat-text {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
}

.wb-question-options {
  margin: 6px 0 0;
  padding-left: 18px;
  font-size: 11px;
  color: #b7b2a8;
}

.wb-chat-suggestions {
  margin-top: 10px;
  display: flex;
  flex-direction: column;
  gap: 7px;
  align-items: flex-start;
}

.wb-suggestion {
  text-align: left;
  padding: 7px 10px;
  border-radius: 10px;
  border: 1px dashed rgba(255, 255, 255, 0.18);
  background: transparent;
  color: #e7e2d8;
  font-size: 12px;
}

.wb-turn-panel {
  margin-top: 10px;
  padding: 8px 10px;
  border-radius: 10px;
  border: 1px solid rgba(255, 255, 255, 0.1);
  background: #232328;
}

.wb-turn-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.wb-turn-status {
  font-size: 12px;
  color: #e7e2d8;
}

.wb-steps {
  margin-top: 6px;
  font-size: 11px;
  color: #9d988e;
}

.wb-steps summary {
  cursor: pointer;
}

.wb-step-list {
  margin: 5px 0 0;
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.wb-composer {
  flex: none;
  margin-top: 0;
  display: flex;
  gap: 8px;
  align-items: flex-end;
  padding: 10px 14px calc(12px + env(safe-area-inset-bottom, 0px));
  border-top: 1px solid rgba(255, 255, 255, 0.08);
  background: #1d1d21;
}

.wb-textarea,
.wb-input {
  width: 100%;
  box-sizing: border-box;
  border-radius: 10px;
  border: 1px solid rgba(255, 255, 255, 0.16);
  background: #141416;
  color: #f1ece1;
  font: inherit;
  font-size: 13px;
  padding: 8px 10px;
}

.wb-textarea {
  resize: vertical;
  line-height: 1.45;
}

.wb-composer .wb-textarea {
  flex: 1;
  min-height: 46px;
}

.wb-field-label {
  display: block;
  margin: 10px 0 4px;
  font-size: 11px;
  color: #b7b2a8;
}

.wb-field-row {
  display: flex;
  gap: 10px;
}

.wb-field-row > div {
  flex: 1;
}

.wb-range {
  width: 100%;
  accent-color: #e8b05c;
}

.wb-chip-row {
  margin-top: 10px;
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.wb-chip {
  height: 30px;
  padding: 0 12px;
  border-radius: 999px;
  border: 1px solid rgba(255, 255, 255, 0.16);
  background: rgba(255, 255, 255, 0.06);
  color: #f1ece1;
  font-size: 12px;
}

/* Media / music / export */
.wb-media-grid {
  margin-top: 10px;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.wb-media-card {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px;
  border-radius: 10px;
  border: 1px solid rgba(255, 255, 255, 0.1);
  background: rgba(255, 255, 255, 0.04);
  color: #f1ece1;
  text-align: left;
}

.wb-media-thumb {
  flex: none;
  width: 52px;
  height: 38px;
  border-radius: 6px;
  background-size: cover;
  background-position: center;
  background-color: #111;
}

.wb-media-info {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.wb-media-name {
  font-size: 11px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.wb-media-sub {
  font-size: 9px;
  color: #9d988e;
}

.wb-music-list {
  margin-top: 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.wb-music-card {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border-radius: 12px;
  border: 1px solid rgba(255, 255, 255, 0.1);
  background: rgba(255, 255, 255, 0.04);
  color: #f1ece1;
  text-align: left;
}

.wb-music-icon {
  width: 30px;
  height: 30px;
  border-radius: 50%;
  background: rgba(232, 176, 92, 0.2);
  color: #e8b05c;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 15px;
}

.wb-music-info {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.wb-music-info strong {
  font-size: 12px;
}

.wb-music-info em {
  font-style: normal;
  font-size: 10px;
  color: #9d988e;
}

.wb-render-status {
  margin-top: 10px;
  padding: 10px 12px;
  border-radius: 12px;
  border: 1px solid rgba(255, 255, 255, 0.1);
  background: #232328;
}

.wb-render-head {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
}

.wb-render-badge {
  flex: none;
  padding: 2px 8px;
  border-radius: 999px;
  background: rgba(232, 176, 92, 0.2);
  color: #f4c87d;
  font-size: 11px;
}

.wb-render-badge.is-running,
.wb-render-badge.is-succeeded {
  background: rgba(46, 122, 75, 0.3);
  color: #8fe0ad;
}

.wb-render-badge.is-failed {
  background: rgba(180, 60, 50, 0.3);
  color: #ffb3ab;
}

.wb-render-msg {
  flex: 1;
  min-width: 0;
  color: #b7b2a8;
  overflow-wrap: anywhere;
}

.wb-render-pct {
  flex: none;
  font-size: 11px;
  color: #b7b2a8;
}

.wb-render-progress {
  margin-top: 8px;
  height: 6px;
  border-radius: 999px;
  background: rgba(232, 176, 92, 0.16);
  overflow: hidden;
}

.wb-render-bar {
  height: 100%;
  border-radius: 999px;
  background: #e8b05c;
  transition: width 0.3s ease;
}

.wb-render-meta {
  margin-top: 8px;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 11px;
  color: #cfc9be;
}

.wb-render-meta span {
  padding: 2px 7px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.07);
}

.wb-render-warnings {
  margin: 8px 0 0;
  padding-left: 16px;
  font-size: 11px;
  color: #b7b2a8;
}

.wb-render-video {
  display: block;
  width: 100%;
  max-height: 300px;
  margin-top: 10px;
  border-radius: 10px;
  background: #000;
}

.wb-export-section {
  margin-top: 12px;
  padding: 10px 12px;
  border-radius: 12px;
  border: 1px solid rgba(255, 255, 255, 0.1);
  background: rgba(255, 255, 255, 0.035);
}

.wb-export-title {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
  color: #f1ece1;
}

.wb-export-title span {
  font-size: 10px;
  color: #9d988e;
}

.wb-export-summary {
  margin: 10px 0 0;
  font-size: 11px;
  color: #cfc9be;
  line-height: 1.5;
}

.wb-export-range {
  margin-top: 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.wb-export-range label {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  font-size: 11px;
  color: #b7b2a8;
}

.wb-export-range input {
  width: 110px;
  height: 32px;
  padding: 0 8px;
  border-radius: 8px;
  border: 1px solid rgba(255, 255, 255, 0.16);
  background: rgba(0, 0, 0, 0.25);
  color: #f1ece1;
  font-size: 12px;
}

.wb-export-hint {
  margin: 8px 0 0;
  font-size: 11px;
  color: #9d988e;
  line-height: 1.5;
}

.wb-export-cover-pick {
  margin-top: 4px;
}

.wb-cover-grid {
  margin-top: 8px;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.wb-cover-asset {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px;
  border-radius: 10px;
  border: 1px solid rgba(255, 255, 255, 0.1);
  background: rgba(255, 255, 255, 0.04);
  color: #f1ece1;
  text-align: left;
  font-size: 11px;
  min-width: 0;
}

.wb-cover-asset span {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.wb-cover-asset.is-active {
  border-color: #e8b05c;
  background: rgba(232, 176, 92, 0.14);
  color: #f4c87d;
}

.wb-cover-thumb {
  flex: none;
  width: 52px;
  height: 38px;
  border-radius: 6px;
  background-size: cover;
  background-position: center;
  background-color: #111;
}

.wb-hidden-input {
  display: none;
}

.wb-export-cover-preview {
  margin-top: 10px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 10px;
  color: #9d988e;
}

.wb-export-cover-preview img {
  width: 100%;
  max-height: 180px;
  object-fit: cover;
  border-radius: 10px;
  background: #000;
}

.wb-export-history {
  margin-top: 16px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.wb-history-card {
  padding: 10px;
  border-radius: 12px;
  border: 1px solid rgba(255, 255, 255, 0.1);
  background: #232328;
}

.wb-history-top {
  display: flex;
  gap: 10px;
  align-items: flex-start;
}

.wb-history-cover {
  flex: none;
  width: 84px;
  height: 48px;
  border-radius: 8px;
  background-size: cover;
  background-position: center;
  background-color: #111;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 10px;
  color: #7d786f;
}

.wb-history-cover.is-empty {
  border: 1px dashed rgba(255, 255, 255, 0.14);
}

.wb-history-info {
  flex: 1;
  min-width: 0;
}

.wb-history-actions {
  margin-top: 8px;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.wb-history-actions a.wb-mini-btn {
  display: inline-flex;
  align-items: center;
  text-decoration: none;
  box-sizing: border-box;
}


/* Speed curve */
.wb-speed-modes {
  margin-top: 8px;
  display: flex;
  gap: 6px;
}

.wb-speed-mode {
  flex: 1;
  height: 32px;
  border-radius: 9px;
  border: 1px solid rgba(255, 255, 255, 0.16);
  background: rgba(255, 255, 255, 0.05);
  color: #cfc9be;
  font-size: 12px;
}

.wb-speed-mode.is-active {
  border-color: #e8b05c;
  color: #f4c87d;
  background: rgba(232, 176, 92, 0.14);
}

.wb-speed-duration {
  margin-top: 8px;
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 6px;
  font-size: 11px;
  color: #b7b2a8;
}

.wb-speed-duration em {
  font-style: normal;
  color: #f4c87d;
  font-weight: 600;
}

.wb-speed-presets {
  margin-top: 10px;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.wb-chip.is-active {
  border-color: #e8b05c;
  color: #f4c87d;
  background: rgba(232, 176, 92, 0.14);
}

.wb-chip:disabled,
.wb-speed-mode:disabled {
  opacity: 0.5;
}

.wb-speed-chart {
  display: block;
  width: 100%;
  height: auto;
  max-height: 170px;
  margin-top: 8px;
  touch-action: none;
  cursor: crosshair;
}

.wb-speed-chart-bg {
  fill: rgba(255, 255, 255, 0.04);
  stroke: rgba(255, 255, 255, 0.12);
}

.wb-speed-chart-grid {
  stroke: rgba(255, 255, 255, 0.1);
  stroke-dasharray: 2 3;
}

.wb-speed-chart-label {
  fill: #9d988e;
  font-family: ui-monospace, monospace;
  font-size: 8px;
}

.wb-speed-chart-curve {
  fill: none;
  stroke: #e8b05c;
  stroke-width: 2.2;
  stroke-linecap: round;
  stroke-linejoin: round;
}

.wb-speed-chart-point {
  fill: #1d1d21;
  stroke: #f4c87d;
  stroke-width: 2;
  cursor: grab;
}

.wb-speed-chart-point.is-selected {
  fill: #e8b05c;
  stroke: #fff3d6;
}

.wb-speed-hint {
  margin: 6px 0 0;
  font-size: 10px;
  line-height: 1.45;
  color: #9d988e;
}

.wb-speed-point-head {
  margin-top: 8px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 11px;
  color: #cfc9be;
}

.wb-speed-point-actions {
  display: flex;
  gap: 6px;
}

.wb-speed-point-actions .wb-mini-btn {
  height: 28px;
  padding: 0 10px;
  font-size: 11px;
}

.wb-speed-summary {
  margin: 8px 0 0;
  font-size: 11px;
  color: #e7e2d8;
}

/* P9 audio sheet */
.wb-env-chart {
  max-height: 132px;
  margin-top: 8px;
}

.wb-env-point-list {
  margin-top: 8px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.wb-env-point-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  padding: 6px;
  border-radius: 9px;
  background: rgba(255, 255, 255, 0.035);
  border: 1px solid rgba(255, 255, 255, 0.06);
}

.wb-env-index {
  flex: none;
  width: 18px;
  font-size: 10px;
  color: #a9a397;
  text-align: center;
}

.wb-env-time {
  flex: none;
  width: 64px;
  height: 28px;
  padding: 0 6px;
  border-radius: 7px;
  border: 1px solid rgba(255, 255, 255, 0.14);
  background: rgba(255, 255, 255, 0.06);
  color: #f1ece1;
  font-size: 11px;
}

.wb-env-gain-range {
  flex: 1 1 100px;
  min-width: 80px;
  width: auto;
}

.wb-env-gain {
  flex: none;
  min-width: 54px;
  text-align: right;
  font-style: normal;
  font-size: 10px;
  color: #f4d6a4;
}

.wb-env-select {
  flex: none;
  height: 28px;
  padding: 0 6px;
  border-radius: 7px;
  border: 1px solid rgba(255, 255, 255, 0.14);
  background: #242428;
  color: #f1ece1;
  font-size: 11px;
}

.wb-env-del {
  flex: none;
  height: 28px;
  padding: 0 8px;
  font-size: 11px;
}

.wb-audio-hint {
  margin: 4px 0 0;
  font-size: 11px;
}

.wb-audio-warn {
  margin: 6px 0 0;
  font-size: 11px;
  color: #ffd28a;
}



/* P19 storyboards / track management / linked groups */
.wb-story-card {
  margin-top: 8px;
  padding: 8px;
  border: 1px solid rgba(255, 255, 255, 0.1);
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.03);
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.wb-story-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 12px;
  color: #f1ece1;
}

.wb-story-messages {
  margin-top: 6px;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.wb-story-messages p {
  margin: 0;
  font-size: 11px;
}

/* P15 basic editing long tail */
.wb-track-label-text {
  line-height: 1.1;
  pointer-events: none;
}

.wb-track-label-badges {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 1px;
  max-width: 36px;
  line-height: 1;
  pointer-events: none;
}

.wb-track-label-badge {
  font-size: 7px;
  line-height: 1.2;
  padding: 0 2px;
  border-radius: 3px;
  background: rgba(255, 255, 255, 0.12);
  color: #e0dcd3;
}

.wb-track-label-badge.is-muted {
  background: rgba(143, 138, 128, 0.4);
  color: #eeeae1;
}

.wb-track-label-badge.is-solo {
  background: rgba(232, 176, 92, 0.4);
  color: #ffe2b0;
}

.wb-track-label-badge.is-hidden {
  background: rgba(106, 169, 255, 0.32);
  color: #d5e6ff;
}

.wb-track-label-badge.is-locked {
  background: rgba(255, 123, 111, 0.42);
  color: #ffd7d2;
}

.wb-text-item.is-dim {
  opacity: 0.45;
}

.wb-timeline-solo-hint {
  flex: none;
  padding: 1px 5px;
  border-radius: 4px;
  background: rgba(232, 176, 92, 0.2);
  color: #f4c87d;
  font-size: 9px;
  font-weight: 600;
  white-space: nowrap;
}

.wb-timeline-markers-btn {
  flex: none;
  height: 24px;
  padding: 0 8px;
  border-radius: 7px;
  border: 1px solid rgba(255, 255, 255, 0.14);
  background: rgba(255, 255, 255, 0.06);
  color: #f1ece1;
  font-size: 10px;
  font-weight: 600;
  white-space: nowrap;
  -webkit-tap-highlight-color: transparent;
}

.wb-timeline-markers-btn:active {
  background: rgba(255, 255, 255, 0.14);
}

.is-marker-yellow {
  --marker-color: #f2c94c;
}

.is-marker-green {
  --marker-color: #6fcf97;
}

.is-marker-blue {
  --marker-color: #6aa9ff;
}

.is-marker-red {
  --marker-color: #ff7b6f;
}

.is-marker-purple {
  --marker-color: #b58cff;
}

.wb-marker-flag {
  position: absolute;
  top: 1px;
  width: 16px;
  height: 20px;
  margin-left: -4px;
  padding: 0;
  border: 0;
  background: transparent;
  cursor: pointer;
  z-index: 4;
  touch-action: manipulation;
  -webkit-tap-highlight-color: transparent;
}

.wb-marker-flag::before {
  content: '';
  position: absolute;
  left: 3px;
  top: 1px;
  width: 10px;
  height: 11px;
  border-radius: 2px 3px 3px 2px;
  background: var(--marker-color, #f2c94c);
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.45);
}

.wb-marker-flag::after {
  content: '';
  position: absolute;
  left: 1px;
  top: 1px;
  width: 2px;
  height: 17px;
  border-radius: 1px;
  background: var(--marker-color, #f2c94c);
  opacity: 0.85;
}

.wb-chip[class*='is-marker-']::before {
  content: '';
  display: inline-block;
  width: 8px;
  height: 8px;
  margin-right: 5px;
  border-radius: 50%;
  background: var(--marker-color, #f2c94c);
  vertical-align: -1px;
}

.wb-marker-dot {
  flex: none;
  width: 10px;
  height: 10px;
  margin-top: 4px;
  border-radius: 50%;
  background: var(--marker-color, #f2c94c);
  box-shadow: 0 0 0 2px rgba(255, 255, 255, 0.06);
}

.wb-marker-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: 6px;
}

.wb-marker-row {
  padding: 8px 10px;
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.04);
  border: 1px solid rgba(255, 255, 255, 0.06);
}

.wb-marker-row-main {
  display: flex;
  align-items: flex-start;
  gap: 8px;
}

.wb-marker-info {
  flex: 1;
  min-width: 0;
}

.wb-marker-line {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
}

.wb-marker-name {
  min-width: 0;
  font-size: 12px;
  font-weight: 650;
  color: #f5f1e8;
  overflow-wrap: anywhere;
}

.wb-marker-time {
  flex: none;
  font-size: 10px;
  color: #b7b2a8;
  font-variant-numeric: tabular-nums;
}

.wb-marker-note {
  margin: 4px 0 0;
  font-size: 11px;
  line-height: 1.45;
  color: #b7b2a8;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

.wb-marker-actions {
  margin-top: 8px;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.wb-marker-edit {
  margin-top: 8px;
  padding-top: 6px;
  border-top: 1px solid rgba(255, 255, 255, 0.08);
}

.wb-sheet-error.is-sticky {
  position: sticky;
  top: 0;
  z-index: 6;
  margin: 8px 0 0;
  padding: 6px 8px;
  border-radius: 8px;
  background: rgba(126, 42, 35, 0.94);
  color: #ffe1dd;
}

.wb-sheet-warn {
  color: #ffd28a;
}

/* P16 recording & TTS sheets */
.wb-rec-card {
  margin-top: 10px;
  padding: 10px 12px;
  border-radius: 12px;
  border: 1px solid rgba(255, 255, 255, 0.1);
  background: rgba(255, 255, 255, 0.035);
}

.wb-rec-status-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.wb-rec-dot {
  flex: none;
  width: 9px;
  height: 9px;
  border-radius: 50%;
  background: #6f6a61;
}

.wb-rec-dot.is-live {
  background: #ff7b6f;
  box-shadow: 0 0 0 3px rgba(255, 123, 111, 0.22);
}

.wb-rec-status {
  font-size: 13px;
  font-weight: 650;
}

.wb-rec-timer {
  margin-left: auto;
  font-size: 18px;
  font-weight: 700;
  color: #f4d6a4;
  font-variant-numeric: tabular-nums;
  letter-spacing: 0.02em;
}

.wb-rec-meter {
  margin-top: 10px;
  height: 6px;
  border-radius: 999px;
  background: rgba(232, 176, 92, 0.16);
  overflow: hidden;
}

.wb-rec-level {
  height: 100%;
  border-radius: 999px;
  background: linear-gradient(90deg, #e8b05c, #ffcf70);
  transition: width 0.08s linear;
}

.wb-rec-wave {
  margin-top: 8px;
  height: 54px;
  display: flex;
  align-items: center;
  gap: 2px;
  overflow: hidden;
}

.wb-rec-bar {
  flex: 1 1 0;
  min-width: 2px;
  border-radius: 999px;
  background: linear-gradient(180deg, #ffcf70, #e8b05c);
  transition: height 0.08s linear;
}

.wb-rec-meta {
  margin: 8px 0 0;
  font-size: 11px;
  line-height: 1.45;
  color: #b7b2a8;
}

.wb-rec-warn {
  margin: 8px 0 0;
  font-size: 12px;
  line-height: 1.5;
  color: #ffd28a;
}

.wb-rec-error {
  margin: 8px 0 0;
  font-size: 12px;
  line-height: 1.5;
  color: #ffb3ab;
}

.wb-rec-audio {
  display: block;
  width: 100%;
  margin-top: 10px;
}

.wb-tts-voices {
  margin-top: 0;
}

.wb-tts-voices .wb-chip {
  height: 28px;
  padding: 0 10px;
  font-size: 11px;
}


/* P17 versions / checkpoints sheet */
.wb-version-badge {
  font-size: 10px;
  line-height: 1.35;
  padding: 2px 6px;
  border-radius: 6px;
  background: rgba(255, 255, 255, 0.1);
  color: #d8d3c8;
}

.wb-version-badge.is-draft {
  background: rgba(232, 176, 92, 0.2);
  color: #f4c87d;
}

.wb-version-badge.is-auto {
  background: rgba(120, 160, 255, 0.18);
  color: #b9cdff;
}

.wb-version-confirm {
  margin-top: 10px;
  padding: 10px 12px;
  border-radius: 12px;
  border: 1px solid rgba(232, 176, 92, 0.55);
  background: rgba(232, 176, 92, 0.12);
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.wb-version-confirm-title {
  font-size: 13px;
  font-weight: 700;
  color: #f6d9a8;
}

.wb-version-confirm-row {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  font-size: 12px;
  color: #cfc8ba;
}

.wb-version-confirm-row strong {
  min-width: 0;
  color: #f5f1e8;
  font-weight: 650;
  overflow-wrap: anywhere;
  text-align: right;
}

.wb-version-confirm-text {
  margin: 6px 0 0;
  font-size: 12px;
  line-height: 1.55;
  color: #ffe4bb;
}

.wb-version-confirm .wb-sheet-actions {
  margin-top: 8px;
}

.wb-version-confirm .wb-mini-btn {
  height: 34px;
  padding: 0 14px;
  font-size: 13px;
}

.wb-version-source-row {
  display: flex;
  gap: 6px;
  padding: 3px;
  border-radius: 10px;
  background: rgba(0, 0, 0, 0.28);
  border: 1px solid rgba(255, 255, 255, 0.08);
}

.wb-version-source-btn {
  flex: 1;
  min-height: 34px;
  padding: 0 10px;
  border-radius: 8px;
  border: 1px solid transparent;
  background: transparent;
  color: #cfc8ba;
  font-size: 12px;
  font-weight: 600;
}

.wb-version-source-btn.is-active {
  background: rgba(232, 176, 92, 0.18);
  border-color: rgba(232, 176, 92, 0.6);
  color: #f4c87d;
}

.wb-version-source-btn:disabled {
  opacity: 0.5;
}

.wb-version-source-static {
  flex: 1;
  min-height: 34px;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: 8px;
  background: rgba(232, 176, 92, 0.14);
  color: #f4c87d;
  font-size: 12px;
  font-weight: 600;
}

.wb-version-list,
.wb-change-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: 8px;
}

.wb-version-row,
.wb-change-row {
  padding: 8px 10px;
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.04);
  border: 1px solid rgba(255, 255, 255, 0.06);
}

.wb-version-row-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.wb-version-name {
  min-width: 0;
  flex: 1;
  font-size: 12px;
  font-weight: 650;
  color: #f5f1e8;
  overflow-wrap: anywhere;
}

.wb-version-meta {
  margin: 4px 0 0;
  font-size: 11px;
  color: #b7b2a8;
  font-variant-numeric: tabular-nums;
}

.wb-version-desc {
  margin: 4px 0 0;
  font-size: 11px;
  line-height: 1.45;
  color: #b7b2a8;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

.wb-version-actions {
  margin-top: 8px;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.wb-version-actions .wb-mini-btn {
  min-height: 32px;
  padding: 0 14px;
  font-size: 12px;
}

.wb-version-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.wb-version-section-head .wb-style-section-title {
  margin-bottom: 0;
}

.wb-version-section-head .wb-mini-btn {
  min-height: 30px;
  padding: 0 12px;
}

.wb-change-main {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.wb-change-summary {
  min-width: 0;
  flex: 1;
  font-size: 12px;
  line-height: 1.45;
  color: #f1ece1;
  overflow-wrap: anywhere;
}

.wb-lib-bar {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-bottom: 8px;
}

.wb-lib-bar .wb-input {
  flex: 1;
  min-width: 0;
}

.wb-library-banner {
  margin: 8px 0;
  padding: 8px 10px;
  border-radius: 10px;
  font-size: 11px;
  line-height: 1.45;
}

.wb-library-banner.is-warn {
  background: rgba(200, 138, 61, 0.18);
  color: #f3c98a;
  border: 1px solid rgba(200, 138, 61, 0.35);
}

.wb-library-banner.is-ok {
  background: rgba(46, 122, 75, 0.18);
  color: #a9e0bd;
  border: 1px solid rgba(46, 122, 75, 0.3);
}

.wb-library-types {
  margin: 8px 0;
  flex-wrap: wrap;
}

.wb-library-grid {
  margin-top: 8px;
}

.wb-library-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px;
  align-items: stretch;
  cursor: default;
}

.wb-library-thumb {
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  min-height: 84px;
  background: #151518;
  border-radius: 10px;
}

.wb-library-thumb img {
  width: 100%;
  height: 100%;
  object-fit: contain;
  display: block;
}

.wb-library-thumb audio {
  width: 100%;
}

.wb-lib-artthumb {
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  background: #151518;
  border-radius: 10px;
  min-height: 64px;
}

.wb-lib-artthumb img {
  max-height: 90px;
  width: 100%;
  object-fit: contain;
  display: block;
}

.wb-library-font-sample {
  font-size: 20px;
  line-height: 1.3;
  padding: 10px;
  color: #f1ece1;
  text-align: center;
}

.wb-library-desc {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.wb-library-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-top: 4px;
}

.wb-library-actions .wb-mini-btn {
  min-height: 30px;
  padding: 0 10px;
}

.wb-library-pager {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin: 10px 0;
  font-size: 11px;
  color: #b7b2a8;
}

.wb-arttext-slot {
  align-items: center;
}

.wb-arttext-slot .wb-input {
  flex: 1;
  min-width: 0;
}

.wb-font-preview {
  flex: 1;
  padding: 6px 10px;
  border-radius: 8px;
  background: #141416;
  color: #f1ece1;
  font-size: 18px;
  border: 1px solid rgba(255, 255, 255, 0.1);
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

@keyframes wb-spin-placeholder-keep {
  from { opacity: 1; }
  to { opacity: 1; }
}

@media (orientation: landscape) {
  .workbench {
    max-width: none;
  }

  .wb-preview-stage {
    flex: 0 0 48%;
    padding-left: 14%;
    padding-right: 14%;
  }

  .wb-track-row.is-video {
    height: 76px;
  }
}
</style>
