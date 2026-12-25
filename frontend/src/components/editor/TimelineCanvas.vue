<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'

import { getWaveform } from '@/api/projects'
import EditorContextMenu, {
  type ContextMenuItem,
} from '@/components/editor/EditorContextMenu.vue'
import { useMediaProxyStatuses } from '@/composables/useMediaProxyStatuses'
import {
  isClipItem,
  isOverlayItem,
  isTextItem,
  type EditingAsset,
  type EditingItem,
  type EditingMarker,
  type EditingSequence,
  type EditingTrack,
  type EditingTrackState,
  type EditingTransition,
  type SpeechInterval,
  type TrackType,
  type TransitionCatalogEntry,
} from '@/types/editing'
import { transformKeyframeTimes } from '@/utils/keyframes'
import {
  clipDurationForRange,
  clipTimelineDurationMs,
} from '@/utils/speedCurve'
import { cachedThumbnail, DEFAULT_THUMBNAIL_WIDTH, loadThumbnail } from '@/utils/thumbnail'
import {
  clipFrameAspect,
  clipFrameCount,
  clipFrameTimes,
} from '@/utils/timelineFrames'
import { formatDuration, msToPx, pxToMs, snapToFrame } from '@/utils/time'

const props = defineProps<{
  projectId: string
  sequence: EditingSequence
  assetsById: Record<string, EditingAsset>
  transitionCatalog?: TransitionCatalogEntry[]
  playheadMs: number
  pxPerSecond: number
  scrollMs: number
  selectedItemId: string | null
  selectedItemIds: string[]
  selectedTransitionId: string | null
  disabled: boolean
  /** Preview mode: allow playhead/zoom/scroll, block every edit. */
  readonly?: boolean
  warnings: string[]
  speechIntervals?: SpeechInterval[]
  hasClipboard?: boolean
  /** Recording in progress: ignore playhead clicks/drags until recording ends. */
  recordingLocked?: boolean
}>()

const editDisabled = computed(() => props.disabled || Boolean(props.readonly))

const proxy = useMediaProxyStatuses(() => props.projectId)
const { previewUrlFor, statuses: proxyStatuses } = proxy
const proxyVersion = computed(() => {
  return Object.values(proxyStatuses.value)
    .map((status) => `${status.media_id}:${status.status}:${status.revision ?? ''}`)
    .sort()
    .join('|')
})

const emit = defineEmits<{
  (event: 'select-item', itemId: string): void
  (event: 'select-item-only', itemId: string): void
  (event: 'toggle-select', itemId: string): void
  (event: 'select-items', payload: { itemIds: string[]; additive: boolean }): void
  (event: 'select-transition', transitionId: string): void
  (event: 'select-marker', markerId: string): void
  (event: 'set-playhead', ms: number): void
  (event: 'scroll', ms: number): void
  (event: 'add-asset', payload: { assetId: string; timelineStartMs: number; trackId?: string }): void
  (
    event: 'move-items',
    payload: {
      moves: Array<{ itemId: string; timelineStartMs: number }>
    },
  ): void
  (event: 'delete-item', itemId: string): void
  (event: 'split-item-at', payload: { itemId: string; atMs: number }): void
  (event: 'unlink-item', itemId: string): void
  (event: 'delete-marker', markerId: string): void
  (event: 'delete-transition', transitionId: string): void
  (event: 'add-marker-at', ms: number): void
  (event: 'fit-timeline'): void
  (event: 'show-shortcuts'): void
  (event: 'undo'): void
  (event: 'copy-selection'): void
  (event: 'paste-at-playhead'): void
  (event: 'duplicate-selection'): void
  (event: 'zoom-at', payload: { anchorMs: number; viewportX: number; pxPerSecond: number }): void
  (event: 'playhead-drag-start'): void
  (event: 'playhead-drag-end'): void
  (
    event: 'trim-item',
    payload: {
      itemId: string
      timelineStartMs: number
      sourceInMs?: number
      sourceOutMs?: number
      durationMs?: number
    },
  ): void
  (event: 'update-track', payload: { trackId: string; state: EditingTrackState }): void
  (event: 'add-track', type: TrackType): void
  (event: 'delete-track', trackId: string): void
  (
    event: 'move-item-to-track',
    payload: {
      itemId: string
      trackId: string
      timelineStartMs?: number
      followupMoves?: Array<{
        itemId: string
        trackId: string
        timelineStartMs: number
      }>
    },
  ): void
}>()

type DragMode = 'move' | 'trim-left' | 'trim-right'

interface ItemGhost {
  start?: number
  duration?: number
  inMs?: number
  outMs?: number
}

interface MovingItem {
  id: string
  item: EditingItem
  track: EditingTrack
  start: number
  duration: number
}

/** 视频轨片段上的一条缩略图条：每格对应素材里的一帧。 */
interface ClipFrameStrip {
  key: string
  frames: Array<string | null>
}

interface DragState {
  mode: DragMode
  item: EditingItem
  track: EditingTrack
  startX: number
  startY: number
  originStart: number
  originDuration: number
  originIn: number
  originOut: number
  moved: boolean
  minDelta: number
  maxDelta: number
  snapStart: number
  snapEnd: number
  moving: MovingItem[]
  targetTrackId: string | null
  targetTrackValid: boolean
}

interface MarqueeState {
  active: boolean
  startX: number
  startY: number
  currentX: number
  currentY: number
  baseline: string[]
  lastSignature: string
}

const marquee = reactive<MarqueeState>({
  active: false,
  startX: 0,
  startY: 0,
  currentX: 0,
  currentY: 0,
  baseline: [],
  lastSignature: '',
})

const marqueeStyle = computed(() => ({
  left: `${Math.min(marquee.startX, marquee.currentX)}px`,
  top: `${Math.min(marquee.startY, marquee.currentY)}px`,
  width: `${Math.abs(marquee.currentX - marquee.startX)}px`,
  height: `${Math.abs(marquee.currentY - marquee.startY)}px`,
}))

const RULER_STEPS = [1, 2, 5, 10, 15, 30, 60, 120, 300]
const MIN_TIMELINE_SECONDS = 30
const DRAG_THRESHOLD_PX = 3

const scrollEl = ref<HTMLDivElement | null>(null)
const headsEl = ref<HTMLDivElement | null>(null)
const headScrollTop = ref(0)
const ghosts = reactive<Record<string, ItemGhost>>({})
const dragTargetTrackId = ref<string | null>(null)
const dragTargetValid = ref(false)

let dragState: DragState | null = null
let ghostTimer: number | undefined

const clipStrips = ref<Record<string, ClipFrameStrip>>({})
/** 缩放停稳后的 pxPerSecond：缩略图条按它算格数，拖动缩放时不会每变一点就重新取帧。 */
const settledPxPerSecond = ref(props.pxPerSecond)
let frameRescaleTimer: number | undefined
const menuVisible = ref(false)
const menuX = ref(0)
const menuY = ref(0)
const menuItems = ref<ContextMenuItem[]>([])
const menuAction = ref<((id: string) => void) | null>(null)

let playheadDragging = false
const playheadActive = ref(false)
let wheelTarget: HTMLDivElement | null = null
let headsWheelTarget: HTMLDivElement | null = null

const fps = computed(() => props.sequence.format.fps)

const WAVEFORM_POINTS = 1200
const waveformImages = ref<Record<string, string>>({})
const waveformPending = new Set<string>()

const audioWaveformSources = computed<Record<string, string>>(() => {
  const sources: Record<string, string> = {}
  for (const track of props.sequence.tracks) {
    if (track.type !== 'audio') continue
    for (const item of track.items) {
      if (!isClipItem(item)) continue
      const asset = props.assetsById[item.source.asset_id]
      if (!asset?.media_id) continue
      sources[item.id] = `${asset.media_id}:${asset.size_bytes ?? 0}`
    }
  }
  return sources
})

const waveformSignature = computed(() =>
  Array.from(new Set(Object.values(audioWaveformSources.value)))
    .sort()
    .join('|'),
)

function waveformBackground(peaks: number[]): string {
  if (!peaks.length) return ''
  const width = 1000
  const height = 60
  const center = height / 2
  const step = width / peaks.length
  const bars = peaks
    .map((peak, index) => {
      const barHeight = Math.max(1, Math.round(peak * (height - 8)))
      const x = (index * step).toFixed(2)
      const barWidth = Math.max(0.6, step * 0.8).toFixed(2)
      const y = (center - barHeight / 2).toFixed(2)
      return `<rect x="${x}" y="${y}" width="${barWidth}" height="${barHeight}" rx="0.4"/>`
    })
    .join('')
  const svg =
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${width} ${height}" preserveAspectRatio="none">` +
    `<g fill="rgba(35, 28, 22, 0.42)">${bars}</g></svg>`
  return `url("data:image/svg+xml,${encodeURIComponent(svg)}")`
}

async function ensureWaveforms(): Promise<void> {
  const keys = Array.from(
    new Set(Object.values(audioWaveformSources.value)),
  )
  for (const key of keys) {
    if (waveformImages.value[key] || waveformPending.has(key)) continue
    const mediaId = key.split(':')[0]
    if (!mediaId) continue
    waveformPending.add(key)
    try {
      const result = await getWaveform(
        props.projectId,
        mediaId,
        WAVEFORM_POINTS,
      )
      waveformImages.value = {
        ...waveformImages.value,
        [key]: waveformBackground(result.peaks),
      }
    } catch {
      // Waveforms are decorative; keep the clip usable when extraction fails.
    } finally {
      waveformPending.delete(key)
    }
  }
}

watch(
  waveformSignature,
  () => void ensureWaveforms(),
  { immediate: true },
)

function clipWaveform(item: EditingItem): string {
  const key = audioWaveformSources.value[item.id]
  return key ? waveformImages.value[key] ?? '' : ''
}

const speechBands = computed(() =>
  (props.speechIntervals ?? []).map((interval, index) => ({
    key: `${interval.start_ms}-${interval.end_ms}-${index}`,
    left: msToPx(interval.start_ms, props.pxPerSecond),
    width: Math.max(
      2,
      msToPx(interval.end_ms - interval.start_ms, props.pxPerSecond),
    ),
  })),
)

const displayTracks = computed<EditingTrack[]>(() => {
  // Display in reverse composition order: the topmost layer (drawn last by
  // the renderer) is the first row. Within one type a higher index is drawn
  // later, so it appears above lower-index tracks.
  const byIndex = (a: EditingTrack, b: EditingTrack) => b.index - a.index
  const subtitle = props.sequence.tracks
    .filter((track) => track.type === 'subtitle')
    .sort(byIndex)
  const overlay = props.sequence.tracks
    .filter((track) => track.type === 'overlay')
    .sort(byIndex)
  const video = props.sequence.tracks
    .filter((track) => track.type === 'video')
    .sort(byIndex)
  const audio = props.sequence.tracks
    .filter((track) => track.type === 'audio')
    .sort(byIndex)
  return [...subtitle, ...overlay, ...video, ...audio]
})
const timelineSeconds = computed(() =>
  Math.max(props.sequence.duration_ms / 1000, MIN_TIMELINE_SECONDS),
)
const tickStep = computed(
  () => RULER_STEPS.find((step) => step * props.pxPerSecond >= 64) ?? 300,
)
const ticks = computed(() => {
  const step = tickStep.value
  const count = Math.ceil(timelineSeconds.value / step) + 1
  return Array.from({ length: count }, (_, index) => {
    const seconds = index * step
    return { seconds, left: seconds * props.pxPerSecond }
  })
})
const contentWidth = computed(() =>
  Math.max((timelineSeconds.value + 2) * props.pxPerSecond, 560),
)
const playheadX = computed(() => msToPx(props.playheadMs, props.pxPerSecond))

const selectedGroupId = computed(
  () =>
    props.sequence.tracks
      .flatMap((track) => track.items)
      .find((item) => item.id === props.selectedItemId)?.linked_group_id ?? null,
)

function tickLabel(seconds: number): string {
  if (seconds < 60) return `${seconds}s`
  const minutes = Math.floor(seconds / 60)
  const rest = seconds % 60
  return `${minutes}:${String(rest).padStart(2, '0')}`
}

function ghostStart(item: EditingItem): number {
  return ghosts[item.id]?.start ?? item.timeline_start_ms
}

function ghostDuration(item: EditingItem): number {
  const ghost = ghosts[item.id]
  if (isTextItem(item) || isOverlayItem(item)) {
    return ghost?.duration ?? item.duration_ms
  }
  const inMs = ghost?.inMs ?? item.source.in_ms
  const outMs = ghost?.outMs ?? item.source.out_ms
  return clipDurationForRange(item, inMs, outMs)
}

function itemStyle(item: EditingItem): Record<string, string> {
  return {
    left: `${msToPx(ghostStart(item), props.pxPerSecond)}px`,
    width: `${Math.max(msToPx(ghostDuration(item), props.pxPerSecond), 2)}px`,
  }
}

function itemLabel(item: EditingItem): string {
  if (isTextItem(item)) return item.text.content
  if (isOverlayItem(item)) {
    if (item.overlay.art_text) {
      const content = item.overlay.art_text
      const template =
        props.assetsById[content.template_asset_id]?.name ?? '艺术字'
      const first = Object.values(content.slots)[0]
      return first ? `${template} · ${first}` : template
    }
    return props.assetsById[item.overlay.asset_id ?? '']?.name ?? '叠加'
  }
  return props.assetsById[item.source.asset_id]?.name ?? '片段'
}

function itemWarning(item: EditingItem): string | null {
  return (
    props.warnings.find(
      (warning) => warning.includes(item.id) && warning.includes('字幕'),
    ) ?? null
  )
}

/** 落在音频轨上的片段：一律只看波形，不取缩略图（视频原声也一样）。 */
const audioItemIds = computed(() => {
  const ids = new Set<string>()
  for (const track of props.sequence.tracks) {
    if (track.type !== 'audio') continue
    for (const item of track.items) ids.add(item.id)
  }
  return ids
})

function clipAssetUrl(item: EditingItem): string {
  if (!isClipItem(item) || !props.projectId) return ''
  if (audioItemIds.value.has(item.id)) return ''
  const asset = props.assetsById[item.source.asset_id]
  if (!asset?.media_id || asset.type === 'audio') return ''
  return previewUrlFor(asset.media_id, asset.type === 'image' ? 'image' : asset.type)
}

const EMPTY_CLIP_FRAMES: Array<string | null> = []

function clipFrames(item: EditingItem): Array<string | null> {
  return clipStrips.value[item.id]?.frames ?? EMPTY_CLIP_FRAMES
}

function applyClipFrame(itemId: string, key: string, index: number, data: string): void {
  const current = clipStrips.value[itemId]
  if (!current || current.key !== key || current.frames[index] === data) return
  const frames = current.frames.slice()
  frames[index] = data
  clipStrips.value = { ...clipStrips.value, [itemId]: { key, frames } }
}

/**
 * 视频轨缩略图条：按片段当前像素宽度和素材比例算出格数（横屏一格约 89px，竖屏一格
 * 约 28px），沿素材入出点均匀取帧；每格按素材原始比例出图，竖屏整幅画面都能看到。
 * 音频轨不在这里处理——它们只显示波形。
 */
function ensureClipFrames(): void {
  if (!props.projectId) {
    if (Object.keys(clipStrips.value).length) clipStrips.value = {}
    return
  }
  const next: Record<string, ClipFrameStrip> = {}
  for (const track of props.sequence.tracks) {
    if (track.type !== 'video') continue
    for (const item of track.items) {
      if (!isClipItem(item)) continue
      const url = clipAssetUrl(item)
      if (!url) continue
      const asset = props.assetsById[item.source.asset_id]
      if (asset?.type === 'image') {
        next[item.id] = { key: url, frames: [url] }
        continue
      }
      const aspect = clipFrameAspect(asset)
      const widthPx = msToPx(ghostDuration(item), settledPxPerSecond.value)
      const count = clipFrameCount(widthPx, aspect)
      const times = clipFrameTimes(item.source.in_ms, item.source.out_ms, count)
      const key = `${url}|${times.map((seconds) => seconds.toFixed(3)).join(',')}`
      const existing = clipStrips.value[item.id]
      if (existing && existing.key === key) {
        next[item.id] = existing
        continue
      }
      const options = { nativeAspect: true }
      const frames = times.map((seconds) =>
        cachedThumbnail(url, seconds, 'seconds', DEFAULT_THUMBNAIL_WIDTH, options),
      )
      next[item.id] = { key, frames }
      times.forEach((seconds, index) => {
        if (frames[index]) return
        void loadThumbnail(url, seconds, 'seconds', DEFAULT_THUMBNAIL_WIDTH, options).then(
          (data) => {
            if (data) applyClipFrame(item.id, key, index, data)
          },
        )
      })
    }
  }
  clipStrips.value = next
}

function isItemSelected(item: EditingItem): boolean {
  if (props.selectedItemIds.length) return props.selectedItemIds.includes(item.id)
  return item.id === props.selectedItemId
}

function compatibleTrackType(
  item: EditingItem,
  currentTrack: EditingTrack,
): TrackType {
  if (isTextItem(item)) return 'subtitle'
  if (isOverlayItem(item)) return 'overlay'
  const asset = props.assetsById[item.source.asset_id]
  if (asset?.type === 'audio') return 'audio'
  return currentTrack.type === 'audio' ? 'audio' : 'video'
}

function moveTargets(item: EditingItem, currentTrack: EditingTrack): EditingTrack[] {
  const type = compatibleTrackType(item, currentTrack)
  return displayTracks.value.filter(
    (track) => track.type === type && track.id !== currentTrack.id,
  )
}

function trackHasRoomFor(track: EditingTrack, item: EditingItem): boolean {
  const start = item.timeline_start_ms
  const end = item.timeline_end_ms
  return !track.items.some(
    (entry) =>
      entry.id !== item.id &&
      entry.timeline_start_ms < end &&
      entry.timeline_end_ms > start,
  )
}

function intervalFits(
  track: EditingTrack,
  start: number,
  duration: number,
  excludedIds: Set<string>,
): boolean {
  const end = start + duration
  return !track.items.some(
    (entry) =>
      !excludedIds.has(entry.id) &&
      entry.timeline_start_ms < end &&
      entry.timeline_end_ms > start,
  )
}

function trackUnderPointer(event: PointerEvent): EditingTrack | null {
  const target = document.elementFromPoint(event.clientX, event.clientY)
  const lane = (target as HTMLElement | null)?.closest<HTMLElement>(
    '[data-track-id]',
  )
  const trackId = lane?.dataset.trackId
  if (!trackId) return null
  return props.sequence.tracks.find((track) => track.id === trackId) ?? null
}

function itemClass(item: EditingItem): Record<string, boolean> {
  return {
    'clip--selected': isItemSelected(item),
    'clip--linked':
      Boolean(selectedGroupId.value) && item.linked_group_id === selectedGroupId.value,
    'clip--muted': !item.enabled,
    'clip--audio': isClipItem(item) && audioItemIds.value.has(item.id),
    'clip--original-audio':
      isClipItem(item) &&
      audioItemIds.value.has(item.id) &&
      props.assetsById[item.source.asset_id]?.type === 'video',
    'clip--text': item.kind === 'text',
    'clip--overlay': item.kind === 'overlay',
    'clip--image': isClipItem(item) && clipFrames(item).length > 0,
  }
}

function trackItems(track: EditingTrack): EditingItem[] {
  return track.items
}

const TRANSITION_LABELS: Record<string, string> = {
  cross_dissolve: '叠化',
  slide: '滑动',
  wipe: '擦除',
  zoom_dissolve: '缩放',
  audio_crossfade: '音频淡化',
}

const transitionCatalogLabels = computed(
  () =>
    new Map(
      (props.transitionCatalog ?? []).map(
        (entry) => [entry.type, entry.label] as const,
      ),
    ),
)

function trackTransitions(track: EditingTrack) {
  return props.sequence.transitions
    .filter((transition) => transition.track_id === track.id)
    .map((transition) => {
      const toItem = track.items.find((item) => item.id === transition.to_item_id)
      const cut = toItem?.timeline_start_ms ?? 0
      const before =
        transition.alignment === 'center'
          ? transition.duration_ms / 2
          : transition.alignment === 'end'
            ? transition.duration_ms
            : 0
      const left = Math.max(0, cut - before)
      return {
        transition,
        left: msToPx(left, props.pxPerSecond),
        width: Math.max(msToPx(transition.duration_ms, props.pxPerSecond), 8),
        label:
          transitionCatalogLabels.value.get(transition.type) ??
          TRANSITION_LABELS[transition.type] ??
          transition.type,
        audio: track.type === 'audio',
      }
    })
}

function itemKeyframeTimes(item: EditingItem): number[] {
  return transformKeyframeTimes(item.transform).map(
    (localMs) => item.timeline_start_ms + localMs,
  )
}

function timeAt(clientX: number): number {
  const element = scrollEl.value
  if (!element) return 0
  const rect = element.getBoundingClientRect()
  const contentX = clientX - rect.left + element.scrollLeft
  return Math.max(0, pxToMs(contentX, props.pxPerSecond))
}

function frameTimeAt(clientX: number): number {
  return snapToFrame(timeAt(clientX), fps.value)
}

function clampPlayhead(ms: number): number {
  return Math.max(
    0,
    Math.min(Math.round(ms), Math.round(timelineSeconds.value * 1000)),
  )
}

// --- Context menus -------------------------------------------------------

function openMenu(
  event: MouseEvent,
  items: ContextMenuItem[],
  action: (id: string) => void,
): void {
  event.preventDefault()
  event.stopPropagation()
  menuItems.value = items
  menuAction.value = action
  menuX.value = event.clientX
  menuY.value = event.clientY
  menuVisible.value = true
}

function closeMenu(): void {
  menuVisible.value = false
  menuAction.value = null
}

function handleMenuSelect(id: string): void {
  const action = menuAction.value
  closeMenu()
  action?.(id)
}

function openClipMenu(event: MouseEvent, item: EditingItem, track: EditingTrack): void {
  const inside =
    props.playheadMs > item.timeline_start_ms &&
    props.playheadMs < item.timeline_end_ms
  const locked = track.state.locked
  const multi =
    props.selectedItemIds.length > 1 && props.selectedItemIds.includes(item.id)
  const items: ContextMenuItem[] = [
    { id: 'seek-start', label: '把播放头放到片段起点' },
    {
      id: 'copy',
      label: multi
        ? `复制选中的 ${props.selectedItemIds.length} 个片段`
        : '复制片段',
      hint: 'Ctrl+C',
      disabled: editDisabled.value,
    },
    {
      id: 'duplicate',
      label: '复制到片段后面',
      hint: 'Ctrl+D',
      disabled: editDisabled.value || locked,
    },
    {
      id: 'paste',
      label: '粘贴到播放头',
      hint: 'Ctrl+V',
      disabled: editDisabled.value || !props.hasClipboard,
    },
    {
      id: 'split',
      label: '在播放头处分割',
      hint: 'S',
      disabled: editDisabled.value || locked || !inside,
    },
    {
      id: 'delete',
      label: multi
        ? `删除选中的 ${props.selectedItemIds.length} 个片段`
        : '删除片段',
      hint: 'Delete',
      danger: true,
      disabled: editDisabled.value || locked,
    },
  ]
  if (!multi) {
    const targets = moveTargets(item, track)
    if (targets.length) {
      items.push({ id: 'divider-move', divider: true })
      for (const target of targets) {
        const available = trackHasRoomFor(target, item)
        items.push({
          id: `move:${target.id}`,
          label: available
            ? `移动到 ${target.name}（轨道 ${target.index + 1}）`
            : `移动到 ${target.name}（该位置被占用）`,
          disabled: editDisabled.value || target.state.locked || !available,
        })
      }
    }
  }
  if (item.linked_group_id) {
    items.push(
      { id: 'divider-link', divider: true },
      {
        id: 'unlink',
        label: '解除音视频联动',
        hint: 'L',
        disabled: editDisabled.value,
      },
    )
  }
  openMenu(event, items, (id) => {
    if (id === 'seek-start') {
      emit('select-item-only', item.id)
      emit('set-playhead', item.timeline_start_ms)
    } else if (id === 'copy') {
      emit('copy-selection')
    } else if (id === 'duplicate') {
      emit('duplicate-selection')
    } else if (id === 'paste') {
      emit('paste-at-playhead')
    } else if (id === 'split') {
      emit('split-item-at', { itemId: item.id, atMs: props.playheadMs })
    } else if (id === 'delete') {
      emit('delete-item', item.id)
    } else if (id === 'unlink') {
      emit('unlink-item', item.id)
    } else if (id.startsWith('move:')) {
      emit('move-item-to-track', {
        itemId: item.id,
        trackId: id.slice('move:'.length),
      })
    }
  })
}

function trackPeers(track: EditingTrack): EditingTrack[] {
  return props.sequence.tracks.filter((entry) => entry.type === track.type)
}

function canDeleteTrack(track: EditingTrack): boolean {
  return (
    !editDisabled.value &&
    !track.state.locked &&
    !track.items.length &&
    (track.type === 'overlay' || trackPeers(track).length > 1)
  )
}

function deleteTrackLabel(track: EditingTrack): string {
  if (track.items.length) return '删除轨道（需先清空轨道）'
  if (track.state.locked) return '删除轨道（先解锁轨道）'
  if (trackPeers(track).length <= 1) return '删除轨道（同类型至少保留一条）'
  return '删除这条空轨道'
}

function openTrackMenu(event: MouseEvent, track: EditingTrack): void {
  const state = track.state
  const canDelete = canDeleteTrack(track)
  openMenu(
    event,
    [
      { id: 'locked', label: state.locked ? '解锁轨道' : '锁定轨道', disabled: editDisabled.value },
      { id: 'muted', label: state.muted ? '取消静音' : '静音轨道', disabled: editDisabled.value },
      { id: 'solo', label: state.solo ? '取消独奏' : '独奏轨道', disabled: editDisabled.value },
      { id: 'divider-visibility', divider: true },
      { id: 'hidden', label: state.hidden ? '显示轨道' : '隐藏轨道', disabled: editDisabled.value },
      { id: 'divider-tracks', divider: true },
      { id: 'add-video', label: '添加视频轨', disabled: editDisabled.value },
      { id: 'add-audio', label: '添加音频轨', disabled: editDisabled.value },
      { id: 'add-subtitle', label: '添加字幕轨', disabled: editDisabled.value },
      { id: 'add-overlay', label: '添加叠加轨', disabled: editDisabled.value },
      {
        id: 'delete-track',
        label: deleteTrackLabel(track),
        danger: true,
        disabled: !canDelete,
      },
    ],
    (id) => {
      if (id === 'locked' || id === 'muted' || id === 'solo' || id === 'hidden') {
        toggleTrackState(track, id as keyof EditingTrackState)
      } else if (id === 'add-video') {
        emit('add-track', 'video')
      } else if (id === 'add-audio') {
        emit('add-track', 'audio')
      } else if (id === 'add-subtitle') {
        emit('add-track', 'subtitle')
      } else if (id === 'add-overlay') {
        emit('add-track', 'overlay')
      } else if (id === 'delete-track') {
        emit('delete-track', track.id)
      }
    },
  )
}

function openLaneMenu(event: MouseEvent, track?: EditingTrack): void {
  const atMs = clampPlayhead(frameTimeAt(event.clientX))
  const items: ContextMenuItem[] = [
    { id: 'seek', label: '把播放头移到这里', hint: '点击' },
    { id: 'marker', label: '在这里添加标记', hint: 'M', disabled: editDisabled.value },
    {
      id: 'paste',
      label: '粘贴到播放头',
      hint: 'Ctrl+V',
      disabled: editDisabled.value || !props.hasClipboard,
    },
    { id: 'divider-actions', divider: true },
    { id: 'add-video', label: '添加视频轨', disabled: editDisabled.value },
    { id: 'add-audio', label: '添加音频轨', disabled: editDisabled.value },
    { id: 'add-subtitle', label: '添加字幕轨', disabled: editDisabled.value },
    { id: 'add-overlay', label: '添加叠加轨', disabled: editDisabled.value },
  ]
  if (track) {
    items.push(
      { id: 'divider-track', divider: true },
      {
        id: 'delete-track',
        label: deleteTrackLabel(track),
        danger: true,
        disabled: !canDeleteTrack(track),
      },
    )
  }
  items.push(
    { id: 'divider-more', divider: true },
    { id: 'undo', label: '撤销上一步操作', hint: 'Ctrl+Z', disabled: editDisabled.value },
    { id: 'fit', label: '让整条时间线适配窗口' },
    { id: 'shortcuts', label: '快捷键说明', hint: '?' },
  )
  openMenu(event, items, (id) => {
    if (id === 'seek') emit('set-playhead', atMs)
    else if (id === 'marker') emit('add-marker-at', atMs)
    else if (id === 'paste') emit('paste-at-playhead')
    else if (id === 'add-video') emit('add-track', 'video')
    else if (id === 'add-audio') emit('add-track', 'audio')
    else if (id === 'add-subtitle') emit('add-track', 'subtitle')
    else if (id === 'add-overlay') emit('add-track', 'overlay')
    else if (id === 'delete-track' && track) emit('delete-track', track.id)
    else if (id === 'undo') emit('undo')
    else if (id === 'fit') emit('fit-timeline')
    else if (id === 'shortcuts') emit('show-shortcuts')
  })
}

function openMarkerMenu(event: MouseEvent, marker: EditingMarker): void {
  openMenu(
    event,
    [
      { id: 'seek', label: '把播放头移到标记' },
      {
        id: 'delete',
        label: '删除标记',
        danger: true,
        disabled: editDisabled.value,
      },
    ],
    (id) => {
      if (id === 'seek') emit('set-playhead', marker.time_ms)
      else if (id === 'delete') emit('delete-marker', marker.id)
    },
  )
}

function openTransitionMenu(event: MouseEvent, transition: EditingTransition): void {
  openMenu(
    event,
    [
      {
        id: 'delete',
        label: '删除转场',
        danger: true,
        disabled: editDisabled.value,
      },
    ],
    (id) => {
      if (id === 'delete') emit('delete-transition', transition.id)
    },
  )
}

// --- Playhead drag -------------------------------------------------------

function onPlayheadDragMove(event: PointerEvent): void {
  if (!playheadDragging) return
  if (props.recordingLocked) return
  emit('set-playhead', clampPlayhead(frameTimeAt(event.clientX)))
}

function endPlayheadDrag(): void {
  if (!playheadDragging) return
  playheadDragging = false
  playheadActive.value = false
  document.body.style.removeProperty('user-select')
  window.removeEventListener('pointermove', onPlayheadDragMove)
  window.removeEventListener('pointerup', endPlayheadDrag)
  window.removeEventListener('pointercancel', endPlayheadDrag)
  emit('playhead-drag-end')
}

function startPlayheadDrag(event: PointerEvent): void {
  if (props.disabled || props.recordingLocked || event.button !== 0) return
  event.preventDefault()
  event.stopPropagation()
  playheadDragging = true
  playheadActive.value = true
  document.body.style.userSelect = 'none'
  window.addEventListener('pointermove', onPlayheadDragMove)
  window.addEventListener('pointerup', endPlayheadDrag)
  window.addEventListener('pointercancel', endPlayheadDrag)
  emit('playhead-drag-start')
  emit('set-playhead', clampPlayhead(frameTimeAt(event.clientX)))
}

// --- Zoom ----------------------------------------------------------------

function onWheel(event: WheelEvent): void {
  const element = scrollEl.value
  const rawDelta = event.deltaY !== 0 ? event.deltaY : event.deltaX
  if (!element || rawDelta === 0) return

  const delta = event.deltaMode === 1 ? rawDelta * 16 : rawDelta

  if (!event.ctrlKey && !event.metaKey) {
    event.preventDefault()
    if (event.deltaY === 0) {
      // Horizontal trackpad gesture: keep it horizontal.
      element.scrollLeft += delta
    } else if (event.shiftKey) {
      // Shift + wheel moves the timeline horizontally.
      element.scrollLeft += delta
    } else {
      // Plain wheel scrolls the track stack vertically.
      element.scrollTop += delta
    }
    return
  }

  if (props.disabled) return
  event.preventDefault()
  const rect = element.getBoundingClientRect()
  const viewportX = Math.min(
    Math.max(0, event.clientX - rect.left),
    element.clientWidth,
  )
  const anchorMs = props.scrollMs + pxToMs(viewportX, props.pxPerSecond)
  // Exponent-based so mouse notches and trackpad pinch events both feel right.
  const factor = Math.min(1.25, Math.max(0.8, Math.pow(1.0016, -delta)))
  emit('zoom-at', {
    anchorMs,
    viewportX,
    pxPerSecond: props.pxPerSecond * factor,
  })
}

function snapDelta(dx: number): number {
  const rawMs = pxToMs(dx, props.pxPerSecond)
  const frame = Math.round((rawMs * fps.value) / 1000)
  return Math.round((frame * 1000) / fps.value)
}

function clipsInRect(
  left: number,
  top: number,
  right: number,
  bottom: number,
): string[] {
  const container = scrollEl.value
  if (!container) return []
  const ids: string[] = []
  container.querySelectorAll<HTMLElement>('.clip[data-item-id]').forEach((element) => {
    const rect = element.getBoundingClientRect()
    if (
      rect.right < left ||
      rect.left > right ||
      rect.bottom < top ||
      rect.top > bottom
    ) {
      return
    }
    const itemId = element.dataset.itemId
    if (itemId) ids.push(itemId)
  })
  return ids
}

function onLanePointerDown(event: PointerEvent): void {
  if (props.disabled || props.recordingLocked || event.button !== 0) return
  if (
    event.target instanceof HTMLElement &&
    event.target.closest(
      '.clip, .marker-dot, .transition-bar, .playhead, .playhead-handle',
    )
  ) {
    return
  }
  event.preventDefault()

  const startX = event.clientX
  const startY = event.clientY
  const additive = event.ctrlKey || event.metaKey
  const baseline = additive ? [...props.selectedItemIds] : []
  const startTime = clampPlayhead(frameTimeAt(startX))
  let moved = false

  marquee.active = false
  marquee.startX = startX
  marquee.startY = startY
  marquee.currentX = startX
  marquee.currentY = startY
  marquee.baseline = baseline
  marquee.lastSignature = '__initial__'
  document.body.style.userSelect = 'none'

  const finish = (upEvent?: PointerEvent): void => {
    window.removeEventListener('pointermove', onMove)
    window.removeEventListener('pointerup', onUp)
    window.removeEventListener('pointercancel', onCancel)
    document.body.style.removeProperty('user-select')
    if (moved && upEvent) {
      marquee.currentX = upEvent.clientX
      marquee.currentY = upEvent.clientY
    }
    marquee.active = false
    if (!moved && !additive) {
      emit('set-playhead', startTime)
    }
  }

  const onMove = (moveEvent: PointerEvent): void => {
    if (
      !moved &&
      Math.hypot(moveEvent.clientX - startX, moveEvent.clientY - startY) < 4
    ) {
      return
    }
    moved = true
    marquee.active = true
    marquee.currentX = moveEvent.clientX
    marquee.currentY = moveEvent.clientY

    const left = Math.min(startX, moveEvent.clientX)
    const right = Math.max(startX, moveEvent.clientX)
    const top = Math.min(startY, moveEvent.clientY)
    const bottom = Math.max(startY, moveEvent.clientY)
    const next = Array.from(
      new Set([...baseline, ...clipsInRect(left, top, right, bottom)]),
    )
    const signature = next.join(',')
    if (signature === marquee.lastSignature) return
    marquee.lastSignature = signature
    emit('select-items', { itemIds: next, additive: false })
  }

  const onUp = (upEvent: PointerEvent): void => {
    if (moved) {
      marquee.currentX = upEvent.clientX
      marquee.currentY = upEvent.clientY
      const left = Math.min(startX, upEvent.clientX)
      const right = Math.max(startX, upEvent.clientX)
      const top = Math.min(startY, upEvent.clientY)
      const bottom = Math.max(startY, upEvent.clientY)
      emit('select-items', {
        itemIds: Array.from(
          new Set([...baseline, ...clipsInRect(left, top, right, bottom)]),
        ),
        additive: false,
      })
    }
    finish(upEvent)
  }

  const onCancel = (): void => {
    finish()
  }

  window.addEventListener('pointermove', onMove)
  window.addEventListener('pointerup', onUp)
  window.addEventListener('pointercancel', onCancel)
}

function applyScroll(): void {
  const element = scrollEl.value
  if (!element) return
  const target = msToPx(props.scrollMs, props.pxPerSecond)
  if (Math.abs(element.scrollLeft - target) > 1) {
    element.scrollLeft = target
  }
}

function onScroll(): void {
  const element = scrollEl.value
  if (!element) return
  headScrollTop.value = element.scrollTop
  emit('scroll', pxToMs(element.scrollLeft, props.pxPerSecond))
}

function onMarkerLaneClick(event: PointerEvent): void {
  if (props.disabled || props.recordingLocked || event.button !== 0) return
  emit('set-playhead', frameTimeAt(event.clientX))
}

function selectMarker(marker: EditingMarker): void {
  if (props.recordingLocked) return
  emit('select-marker', marker.id)
  emit('set-playhead', marker.time_ms)
}

function clearGhosts(): void {
  for (const key of Object.keys(ghosts)) delete ghosts[key]
}

function scheduleGhostClear(): void {
  if (ghostTimer !== undefined) window.clearTimeout(ghostTimer)
  ghostTimer = window.setTimeout(clearGhosts, 2000)
}

function teardownDragListeners(): void {
  window.removeEventListener('pointermove', onDragMove)
  window.removeEventListener('pointerup', onDragEnd)
  window.removeEventListener('pointercancel', onDragEnd)
  document.body.style.removeProperty('user-select')
}

function itemTimelineDuration(item: EditingItem): number {
  if (isTextItem(item) || isOverlayItem(item)) return item.duration_ms
  return clipTimelineDurationMs(item)
}

function findItemWithTrack(
  itemId: string,
): { item: EditingItem; track: EditingTrack } | null {
  for (const track of props.sequence.tracks) {
    const item = track.items.find((entry) => entry.id === itemId)
    if (item) return { item, track }
  }
  return null
}

function collectMovingItems(baseIds: string[]): MovingItem[] {
  const ids = new Set(baseIds)
  for (const itemId of [...ids]) {
    const found = findItemWithTrack(itemId)
    if (!found?.item.linked_group_id) continue
    const group = props.sequence.linked_groups.find(
      (entry) => entry.id === found.item.linked_group_id,
    )
    if (!group) continue
    for (const memberId of group.item_ids) ids.add(memberId)
  }

  const moving: MovingItem[] = []
  for (const itemId of ids) {
    const found = findItemWithTrack(itemId)
    if (!found) continue
    moving.push({
      id: itemId,
      item: found.item,
      track: found.track,
      start: found.item.timeline_start_ms,
      duration: itemTimelineDuration(found.item),
    })
  }
  return moving
}

function startDrag(
  event: PointerEvent,
  item: EditingItem,
  track: EditingTrack,
  mode: DragMode,
): void {
  if (editDisabled.value || event.button !== 0 || track.state.locked) return

  if (event.ctrlKey || event.metaKey) {
    event.preventDefault()
    event.stopPropagation()
    emit('toggle-select', item.id)
    return
  }

  event.preventDefault()
  event.stopPropagation()

  const multiSelected =
    props.selectedItemIds.length > 1 && props.selectedItemIds.includes(item.id)
  if (!multiSelected) emit('select-item', item.id)

  const moving =
    mode === 'move'
      ? collectMovingItems(multiSelected ? props.selectedItemIds : [item.id])
      : [
          {
            id: item.id,
            item,
            track,
            start: item.timeline_start_ms,
            duration: itemTimelineDuration(item),
          },
        ]
  const movingIds = new Set(moving.map((entry) => entry.id))

  const frameMs = 1000 / fps.value
  const originDuration = itemTimelineDuration(item)
  const originIn = isClipItem(item) ? item.source.in_ms : 0
  const originOut = isClipItem(item) ? item.source.out_ms : 0
  const assetDuration = isClipItem(item)
    ? props.assetsById[item.source.asset_id]?.duration_ms ?? null
    : null

  let minDelta = Number.NEGATIVE_INFINITY
  let maxDelta = Number.POSITIVE_INFINITY
  let snapStart = 0
  let snapEnd = Number.POSITIVE_INFINITY

  if (mode === 'move') {
    for (const entry of moving) {
      const siblings = entry.track.items.filter(
        (candidate) =>
          candidate.id !== entry.id && !movingIds.has(candidate.id),
      )
      const previous = siblings
        .filter(
          (candidate) => candidate.timeline_start_ms < entry.start,
        )
        .reduce<EditingItem | null>(
          (acc, candidate) =>
            acc === null || candidate.timeline_end_ms > acc.timeline_end_ms
              ? candidate
              : acc,
          null,
        )
      const next = siblings
        .filter((candidate) => candidate.timeline_start_ms > entry.start)
        .reduce<EditingItem | null>(
          (acc, candidate) =>
            acc === null || candidate.timeline_start_ms < acc.timeline_start_ms
              ? candidate
              : acc,
          null,
        )
      const minStart = previous ? previous.timeline_end_ms : 0
      const maxStart = next
        ? Math.max(minStart, next.timeline_start_ms - entry.duration)
        : Number.POSITIVE_INFINITY
      minDelta = Math.max(minDelta, minStart - entry.start, -entry.start)
      maxDelta = Math.min(maxDelta, maxStart - entry.start)
      if (entry.id === item.id) {
        snapStart = minStart
        snapEnd = maxStart
      }
    }
    if (maxDelta < minDelta) {
      minDelta = 0
      maxDelta = 0
    }
  } else if (mode === 'trim-left') {
    const siblings = track.items.filter((entry) => entry.id !== item.id)
    const previous = siblings
      .filter((entry) => entry.timeline_start_ms < item.timeline_start_ms)
      .reduce<EditingItem | null>(
        (acc, entry) =>
          acc === null || entry.timeline_end_ms > acc.timeline_end_ms ? entry : acc,
        null,
      )
    const minStart = previous ? previous.timeline_end_ms : 0
    minDelta = Math.max(
      -item.timeline_start_ms,
      minStart - item.timeline_start_ms,
      isClipItem(item) ? -item.source.in_ms : Number.NEGATIVE_INFINITY,
    )
    maxDelta = originDuration - frameMs
    snapStart = minStart
    snapEnd = Number.POSITIVE_INFINITY
  } else {
    const siblings = track.items.filter((entry) => entry.id !== item.id)
    const next = siblings
      .filter((entry) => entry.timeline_start_ms > item.timeline_start_ms)
      .reduce<EditingItem | null>(
        (acc, entry) =>
          acc === null || entry.timeline_start_ms < acc.timeline_start_ms
            ? entry
            : acc,
        null,
      )
    minDelta = frameMs - originDuration
    const gapLimit = next
      ? next.timeline_start_ms - item.timeline_start_ms - originDuration
      : Number.POSITIVE_INFINITY
    const assetLimit =
      assetDuration === null ? Number.POSITIVE_INFINITY : assetDuration - originOut
    maxDelta = Math.min(gapLimit, assetLimit)
    snapStart = 0
    snapEnd = Number.POSITIVE_INFINITY
  }

  dragState = {
    mode,
    item,
    track,
    startX: event.clientX,
    startY: event.clientY,
    originStart: item.timeline_start_ms,
    originDuration,
    originIn,
    originOut,
    moved: false,
    minDelta,
    maxDelta,
    snapStart,
    snapEnd,
    moving,
    targetTrackId: null,
    targetTrackValid: false,
  }

  window.addEventListener('pointermove', onDragMove)
  window.addEventListener('pointerup', onDragEnd)
  window.addEventListener('pointercancel', onDragEnd)
  document.body.style.userSelect = 'none'
}

function onDragMove(event: PointerEvent): void {
  const state = dragState
  if (!state) return
  const dx = event.clientX - state.startX
  const dy = event.clientY - state.startY
  if (
    !state.moved &&
    Math.hypot(dx, dy) < DRAG_THRESHOLD_PX
  ) {
    return
  }
  state.moved = true

  let delta = snapDelta(dx)
  delta = Math.max(state.minDelta, Math.min(state.maxDelta, delta))

  if (state.mode === 'move') {
    let primaryStart = state.originStart + delta
    const snapMs = pxToMs(8, props.pxPerSecond)
    if (Math.abs(primaryStart - state.snapStart) <= snapMs) {
      primaryStart = state.snapStart
    }
    if (
      Number.isFinite(state.snapEnd) &&
      Math.abs(primaryStart - state.snapEnd) <= snapMs
    ) {
      primaryStart = state.snapEnd
    }
    delta = primaryStart - state.originStart
    for (const entry of state.moving) {
      ghosts[entry.id] = {
        ...ghosts[entry.id],
        start: Math.max(0, entry.start + delta),
      }
    }

    const lane = trackUnderPointer(event)
    if (!lane || lane.id === state.track.id) {
      state.targetTrackId = null
      state.targetTrackValid = false
      dragTargetTrackId.value = null
      dragTargetValid.value = false
    } else {
      const movingIds = new Set(state.moving.map((entry) => entry.id))
      const compatible =
        lane.type === compatibleTrackType(state.item, state.track)
      const fits = intervalFits(
        lane,
        Math.max(0, primaryStart),
        state.originDuration,
        movingIds,
      )
      const valid = compatible && !lane.state.locked && fits
      state.targetTrackId = lane.id
      state.targetTrackValid = valid
      dragTargetTrackId.value = lane.id
      dragTargetValid.value = valid
    }
  } else if (state.mode === 'trim-left') {
    const nextDuration = state.originDuration - delta
    ghosts[state.item.id] = {
      ...ghosts[state.item.id],
      start: Math.max(0, state.originStart + delta),
      duration: nextDuration,
      inMs: isClipItem(state.item) ? state.originIn + delta : undefined,
    }
  } else if (isClipItem(state.item)) {
    ghosts[state.item.id] = {
      ...ghosts[state.item.id],
      outMs: state.originOut + delta,
    }
  } else {
    ghosts[state.item.id] = {
      ...ghosts[state.item.id],
      duration: state.originDuration + delta,
    }
  }
}

function onDragEnd(): void {
  const state = dragState
  teardownDragListeners()
  dragState = null
  dragTargetTrackId.value = null
  dragTargetValid.value = false
  if (!state || !state.moved) return

  const ghost = ghosts[state.item.id] ?? {}
  if (state.mode === 'move') {
    const start = Math.max(0, ghost.start ?? state.originStart)
    const delta = start - state.originStart
    const target = state.targetTrackId
      ? props.sequence.tracks.find((track) => track.id === state.targetTrackId) ??
        null
      : null
    const movingIds = new Set(state.moving.map((entry) => entry.id))
    const followupEntries = state.moving.filter(
      (entry) =>
        entry.id !== state.item.id &&
        Math.max(0, entry.start + delta) !== entry.start,
    )
    const followupMoves = followupEntries.map((entry) => ({
      itemId: entry.id,
      trackId: entry.track.id,
      timelineStartMs: Math.max(0, entry.start + delta),
    }))
    const followupsFit = followupEntries.every((entry) =>
      intervalFits(
        entry.track,
        Math.max(0, entry.start + delta),
        entry.duration,
        movingIds,
      ),
    )
    const targetFits =
      target !== null &&
      intervalFits(target, start, state.originDuration, movingIds)
    if (
      target !== null &&
      target.id !== state.track.id &&
      state.targetTrackValid &&
      targetFits &&
      followupsFit
    ) {
      emit('move-item-to-track', {
        itemId: state.item.id,
        trackId: target.id,
        timelineStartMs: start,
        followupMoves,
      })
    } else if (delta !== 0) {
      emit('move-items', {
        moves: state.moving.map((entry) => ({
          itemId: entry.id,
          timelineStartMs: Math.max(0, entry.start + delta),
        })),
      })
    }
  } else if (state.mode === 'trim-left') {
    const start = ghost.start ?? state.originStart
    if (isClipItem(state.item)) {
      const inMs = ghost.inMs ?? state.originIn
      if (start !== state.originStart || inMs !== state.originIn) {
        emit('trim-item', {
          itemId: state.item.id,
          timelineStartMs: start,
          sourceInMs: inMs,
          sourceOutMs: state.originOut,
        })
      }
    } else {
      const duration = ghost.duration ?? state.originDuration
      if (start !== state.originStart || duration !== state.originDuration) {
        emit('trim-item', {
          itemId: state.item.id,
          timelineStartMs: start,
          durationMs: duration,
        })
      }
    }
  } else if (isClipItem(state.item)) {
    const outMs = ghost.outMs ?? state.originOut
    if (outMs !== state.originOut) {
      emit('trim-item', {
        itemId: state.item.id,
        timelineStartMs: state.originStart,
        sourceInMs: state.originIn,
        sourceOutMs: outMs,
      })
    }
  } else {
    const duration = ghost.duration ?? state.originDuration
    if (duration !== state.originDuration) {
      emit('trim-item', {
        itemId: state.item.id,
        timelineStartMs: state.originStart,
        durationMs: duration,
      })
    }
  }
  scheduleGhostClear()
}

function toggleTrackState(
  track: EditingTrack,
  field: keyof EditingTrackState,
): void {
  if (editDisabled.value) return
  emit('update-track', {
    trackId: track.id,
    state: { ...track.state, [field]: !track.state[field] },
  })
}

function onDragOver(event: DragEvent): void {
  if (editDisabled.value || !event.dataTransfer) return
  if (Array.from(event.dataTransfer.types).includes('application/x-storyforge-asset')) {
    event.preventDefault()
    event.dataTransfer.dropEffect = 'copy'
  }
}

function onDrop(event: DragEvent, track?: EditingTrack): void {
  event.preventDefault()
  if (editDisabled.value || !event.dataTransfer) return
  const assetId = event.dataTransfer.getData('application/x-storyforge-asset')
  if (!assetId) return
  const startMs = frameTimeAt(event.clientX)
  let trackId = track?.id
  if (track) {
    const asset = props.assetsById[assetId]
    const expected =
      asset?.type === 'audio'
        ? 'audio'
        : asset?.type === 'art_text' || asset?.type === 'image'
          ? 'overlay'
          : 'video'
    if (track.type !== expected) return
    const duration =
      asset?.type === 'art_text' || asset?.type === 'image'
        ? 3000
        : (asset?.duration_ms ?? 5000)
    const hasRoom = track.items.every((item) => {
      const end = ghostStart(item) + ghostDuration(item)
      return startMs >= end || startMs + duration <= item.timeline_start_ms
    })
    if (!hasRoom) trackId = undefined
  }
  emit('add-asset', {
    assetId,
    timelineStartMs: startMs,
    trackId,
  })
}

watch(
  () => props.sequence.revision,
  () => clearGhosts(),
)

/** 缩放停稳后再按新宽度重排缩略图条，避免拖动缩放时每次变化都重新取帧。 */
const FRAME_RESCALE_DELAY_MS = 220

watch(
  () => [props.sequence, props.projectId, settledPxPerSecond.value, proxyVersion.value] as const,
  () => ensureClipFrames(),
  { immediate: true },
)

watch(
  () => props.pxPerSecond,
  (value) => {
    if (value === settledPxPerSecond.value) return
    if (frameRescaleTimer !== undefined) window.clearTimeout(frameRescaleTimer)
    frameRescaleTimer = window.setTimeout(() => {
      frameRescaleTimer = undefined
      settledPxPerSecond.value = props.pxPerSecond
    }, FRAME_RESCALE_DELAY_MS)
  },
)

watch(
  () => [props.scrollMs, props.pxPerSecond],
  () => {
    void nextTick(applyScroll)
  },
)

onMounted(() => {
  void nextTick(applyScroll)
  wheelTarget = scrollEl.value
  wheelTarget?.addEventListener('wheel', onWheel, { passive: false })
  headsWheelTarget = headsEl.value
  headsWheelTarget?.addEventListener('wheel', onWheel, { passive: false })
})

onBeforeUnmount(() => {
  teardownDragListeners()
  endPlayheadDrag()
  wheelTarget?.removeEventListener('wheel', onWheel)
  wheelTarget = null
  headsWheelTarget?.removeEventListener('wheel', onWheel)
  headsWheelTarget = null
  if (ghostTimer !== undefined) window.clearTimeout(ghostTimer)
  if (frameRescaleTimer !== undefined) window.clearTimeout(frameRescaleTimer)
})
</script>

<template>
  <div class="timeline-shell" :class="{ 'timeline-shell--disabled': disabled }">
    <div ref="headsEl" class="track-heads">
      <div class="track-heads-sticky">
        <div class="ruler-spacer"></div>
        <div class="marker-spacer">标记</div>
        <div v-if="speechBands.length" class="speech-spacer">对白</div>
      </div>
      <div class="track-heads-inner" :style="{ transform: `translateY(-${headScrollTop}px)` }">
      <div class="ruler-spacer"></div>
      <div class="marker-spacer">标记</div>
      <div v-if="speechBands.length" class="speech-spacer">对白</div>
      <div
        v-for="track in displayTracks"
        :key="`head-${track.id}`"
        class="track-head"
        :class="[`track-head--${track.type}`, { 'track-head--locked': track.state.locked }]"
        @contextmenu.stop.prevent="openTrackMenu($event, track)"
      >
        <span class="track-name">{{ track.name }}</span>
        <span class="track-type">
          {{ track.type === 'video' ? '画面' : track.type === 'audio' ? '声音' : track.type === 'overlay' ? '叠加' : '字幕' }}
        </span>
        <div class="track-buttons">
          <button
            type="button"
            title="锁定"
            :class="{ active: track.state.locked }"
            @click.stop="toggleTrackState(track, 'locked')"
          >
            L
          </button>
          <button
            type="button"
            title="静音"
            :class="{ active: track.state.muted }"
            @click.stop="toggleTrackState(track, 'muted')"
          >
            M
          </button>
          <button
            type="button"
            title="独奏"
            :class="{ active: track.state.solo }"
            @click.stop="toggleTrackState(track, 'solo')"
          >
            S
          </button>
          <button
            type="button"
            title="隐藏"
            :class="{ active: track.state.hidden }"
            @click.stop="toggleTrackState(track, 'hidden')"
          >
            H
          </button>
        </div>
      </div>
      </div>
    </div>

    <div
      ref="scrollEl"
      class="timeline-scroll"
      @scroll.passive="onScroll"
      @dragover="onDragOver"
      @drop="onDrop"
    >
      <div class="timeline-content" :style="{ width: `${contentWidth}px` }">
        <div class="ruler" @pointerdown="onLanePointerDown" @contextmenu.stop.prevent="openLaneMenu($event)">
          <span
            v-for="tick in ticks"
            :key="tick.seconds"
            class="tick"
            :style="{ left: `${tick.left}px` }"
          >
            <em>{{ tickLabel(tick.seconds) }}</em>
          </span>
          <div
            class="playhead-handle"
            :class="{ 'playhead-handle--active': playheadActive }"
            :style="{ left: `${playheadX}px` }"
            title="拖动播放头"
            @pointerdown.stop="startPlayheadDrag"
          >
            <span class="playhead-handle__tag" aria-hidden="true"></span>
            <span class="playhead-handle__stem" aria-hidden="true"></span>
          </div>
        </div>

        <div class="marker-lane" @pointerdown="onMarkerLaneClick" @contextmenu.stop.prevent="openLaneMenu($event)">
          <button
            v-for="marker in sequence.markers"
            :key="marker.id"
            type="button"
            class="marker-dot"
            :class="`marker-dot--${marker.color}`"
            :style="{ left: `${msToPx(marker.time_ms, pxPerSecond)}px` }"
            :title="marker.name"
            @pointerdown.stop="selectMarker(marker)"
            @contextmenu.stop.prevent="openMarkerMenu($event, marker)"
          >
            <span>{{ marker.name }}</span>
          </button>
        </div>

        <div v-if="speechBands.length" class="speech-lane">
          <span
            v-for="band in speechBands"
            :key="band.key"
            class="speech-band"
            :style="{ left: `${band.left}px`, width: `${band.width}px` }"
          ></span>
        </div>

        <div
          v-for="track in displayTracks"
          :key="track.id"
          class="lane"
          :data-track-id="track.id"
          :data-track-type="track.type"
          :class="[
            `lane--${track.type}`,
            {
              'lane--locked': track.state.locked,
              'lane--muted': track.state.muted,
              'lane--hidden': track.state.hidden,
              'lane--drop-target':
                dragTargetTrackId === track.id && dragTargetValid,
              'lane--drop-invalid':
                dragTargetTrackId === track.id && !dragTargetValid,
            },
          ]"
          @pointerdown="onLanePointerDown"
          @contextmenu.stop.prevent="openLaneMenu($event, track)"
          @dragover="onDragOver"
          @drop.stop="onDrop($event, track)"
        >
          <div
            v-if="!track.items.length"
            class="lane-empty"
          >
            <span>
              {{
                track.type === 'video'
                  ? '把视频素材拖到这条视频轨。'
                  : track.type === 'audio'
                    ? '把音频素材或联动音频拖到这条音轨。'
                    : '自定义文字或生成的字幕会出现在这里。'
              }}
            </span>
            <span v-if="canDeleteTrack(track)" class="lane-empty-hint">
              右键可删除这条空轨道
            </span>
          </div>

          <div
            v-for="item in trackItems(track)"
            :key="item.id"
            class="clip"
            :class="itemClass(item)"
            :style="itemStyle(item)"
            :data-item-id="item.id"
            @pointerdown.stop="startDrag($event, item, track, 'move')"
            @contextmenu.stop.prevent="openClipMenu($event, item, track)"
          >
            <div v-if="clipFrames(item).length" class="clip-thumb" aria-hidden="true">
              <span
                v-for="(frame, index) in clipFrames(item)"
                :key="`${item.id}-frame-${index}`"
                class="clip-frame"
                :style="frame ? { backgroundImage: `url('${frame}')` } : undefined"
              ></span>
            </div>
            <div
              v-if="clipWaveform(item)"
              class="clip-wave"
              :style="{ backgroundImage: clipWaveform(item) }"
              aria-hidden="true"
            ></div>
            <span
              class="clip-handle clip-handle--left"
              @pointerdown.stop="startDrag($event, item, track, 'trim-left')"
            ></span>
            <span class="clip-title">{{ itemLabel(item) }}</span>
            <span class="clip-time">
              {{ item.kind === 'text' ? '字幕 · ' : '' }}{{ formatDuration(ghostDuration(item)) }}
            </span>
            <template v-if="item.id === selectedItemId">
              <span
                v-for="keyframeMs in itemKeyframeTimes(item)"
                :key="`kf-${item.id}-${keyframeMs}`"
                class="keyframe-dot"
                :style="{ left: `${msToPx(keyframeMs - item.timeline_start_ms, pxPerSecond)}px` }"
                title="关键帧"
                @pointerdown.stop
                @click.stop="emit('set-playhead', keyframeMs)"
              ></span>
            </template>
            <span
              v-if="itemWarning(item)"
              class="clip-warning"
              :title="itemWarning(item) ?? undefined"
            ></span>
            <span
              class="clip-handle clip-handle--right"
              @pointerdown.stop="startDrag($event, item, track, 'trim-right')"
            ></span>
          </div>

          <button
            v-for="entry in trackTransitions(track)"
            :key="entry.transition.id"
            type="button"
            class="transition-bar"
            :class="{
              'transition-bar--selected': entry.transition.id === selectedTransitionId,
              'transition-bar--audio': entry.audio,
            }"
            :style="{ left: `${entry.left}px`, width: `${entry.width}px` }"
            :title="`${entry.label} · ${formatDuration(entry.transition.duration_ms)}`"
            @pointerdown.stop
            @click.stop="emit('select-transition', entry.transition.id)"
            @contextmenu.stop.prevent="openTransitionMenu($event, entry.transition)"
          >
            <span>{{ entry.label }}</span>
          </button>
        </div>

        <div
          class="playhead"
          :style="{ left: `${playheadX}px` }"
          @pointerdown.stop="startPlayheadDrag"
        >
        </div>
      </div>
    </div>

    <EditorContextMenu
      :visible="menuVisible"
      :x="menuX"
      :y="menuY"
      :items="menuItems"
      @select="handleMenuSelect"
      @close="closeMenu"
    />

    <Teleport to="body">
      <div v-if="marquee.active" class="marquee-box" :style="marqueeStyle"></div>
    </Teleport>
  </div>
</template>

<style scoped>
.timeline-shell {
  display: flex;
  overflow: hidden;
  min-height: 0;
  border: 1px solid var(--line);
  border-radius: 12px;
  background: #f5f7f3;
  -webkit-user-select: none;
  user-select: none;
}

.marquee-box {
  position: fixed;
  z-index: 2500;
  border: 1px solid var(--steel);
  background: rgba(108, 147, 179, 0.14);
  pointer-events: none;
}

.timeline-shell--disabled .clip {
  cursor: default;
}

.track-heads {
  position: relative;
  width: 94px;
  flex: 0 0 94px;
  overflow: hidden;
  border-right: 1px solid var(--line);
  background: #fbfcfa;
}

.track-heads-sticky {
  position: absolute;
  top: 0;
  right: 0;
  left: 0;
  z-index: 3;
  background: #fbfcfa;
}

.track-heads-inner {
  will-change: transform;
}

.ruler-spacer {
  height: 30px;
  border-bottom: 1px solid var(--line);
  background: #ffffff;
}

.marker-spacer {
  display: flex;
  height: 28px;
  align-items: center;
  padding: 0 10px;
  border-bottom: 1px solid var(--line);
  color: var(--faint);
  font-size: 9px;
  background: #ffffff;
}

.speech-spacer {
  display: flex;
  height: 20px;
  align-items: center;
  padding: 0 10px;
  border-bottom: 1px solid var(--line);
  color: var(--faint);
  font-size: 9px;
  background: #ffffff;
}

.speech-lane {
  position: sticky;
  top: 58px;
  z-index: 6;
  height: 20px;
  border-bottom: 1px solid var(--line);
  background: #fbfcfa;
}

.speech-band {
  position: absolute;
  top: 4px;
  bottom: 4px;
  border: 1px solid rgba(76, 140, 116, 0.48);
  border-radius: 3px;
  background: rgba(76, 140, 116, 0.24);
  pointer-events: none;
}

.track-head {
  display: flex;
  height: 72px;
  align-items: flex-start;
  flex-direction: column;
  justify-content: center;
  gap: 2px;
  padding: 0 8px;
  border-bottom: 1px solid var(--line);
}

.track-head:last-child {
  border-bottom: 0;
}

/* 音频轨没有画面缩略图，整轨压低，给时间线腾出更多轨道空间。 */
.track-head--audio {
  height: 46px;
  gap: 1px;
  padding: 0 6px;
}

.track-head--audio .track-name {
  font-size: 10px;
  line-height: 1.15;
}

.track-head--audio .track-type {
  font-size: 8px;
  line-height: 1.15;
}

.track-head--audio .track-buttons {
  gap: 1px;
  margin-top: 1px;
}

.track-head--audio .track-buttons button {
  width: 14px;
  height: 14px;
  font-size: 7px;
}

.track-head--locked {
  background: #f7f3ee;
}

.track-name {
  color: var(--text-soft);
  font-family: var(--font-mono);
  font-size: 11px;
  font-weight: 700;
}

.track-type {
  color: var(--faint);
  font-size: 9px;
}

.track-buttons {
  display: flex;
  gap: 2px;
  margin-top: 2px;
}

.track-buttons button {
  width: 16px;
  height: 16px;
  padding: 0;
  border: 1px solid var(--line);
  border-radius: 4px;
  color: var(--faint);
  font-size: 8px;
  line-height: 1;
  cursor: pointer;
  background: #ffffff;
}

.track-buttons button.active {
  border-color: var(--ember);
  color: #ffffff;
  background: var(--ember);
}

.timeline-scroll {
  overflow: auto;
  flex: 1;
  min-width: 0;
}

.timeline-content {
  position: relative;
  min-height: 100%;
}

.ruler {
  position: sticky;
  top: 0;
  z-index: 8;
  height: 30px;
  border-bottom: 1px solid var(--line);
  background: #ffffff;
  cursor: pointer;
}

.tick {
  position: absolute;
  top: 0;
  bottom: 0;
  width: 1px;
  border-left: 1px solid var(--line-strong);
  pointer-events: none;
}

.tick em {
  position: absolute;
  top: 5px;
  left: 5px;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 9px;
  font-style: normal;
  white-space: nowrap;
}

.marker-lane {
  position: sticky;
  top: 30px;
  z-index: 7;
  height: 28px;
  border-bottom: 1px solid var(--line);
  background: #fbfcfa;
  cursor: pointer;
}

.marker-dot {
  position: absolute;
  top: 7px;
  width: 7px;
  height: 14px;
  padding: 0;
  border: 1px solid #ffffff;
  border-radius: 3px;
  cursor: pointer;
  background: var(--butter);
}

.marker-dot span {
  position: absolute;
  top: 15px;
  left: 9px;
  display: none;
  padding: 1px 5px;
  border-radius: 4px;
  color: var(--text-soft);
  font-size: 9px;
  white-space: nowrap;
  background: #ffffff;
  box-shadow: var(--shadow-soft);
}

.marker-dot:hover span {
  display: block;
}

.marker-dot--green {
  background: #6aa87d;
}

.marker-dot--blue {
  background: var(--steel);
}

.marker-dot--red {
  background: var(--danger);
}

.marker-dot--purple {
  background: #8b7fc4;
}

.lane {
  position: relative;
  height: 72px;
  border-bottom: 1px solid var(--line);
  background: #f5f7f3;
}

.lane--audio {
  height: 46px;
  background: #f2f5f1;
}

.lane--subtitle {
  background: #fbf8f1;
}

.lane--overlay {
  background: #f7f3fb;
}

.lane--locked {
  background-image: repeating-linear-gradient(
    135deg,
    transparent,
    transparent 8px,
    rgba(38, 50, 45, 0.03) 8px,
    rgba(38, 50, 45, 0.03) 16px
  );
}

.lane--muted {
  opacity: 0.7;
}

.lane--hidden .clip {
  opacity: 0.35;
}

.lane--drop-target {
  background: #eef7f1;
  box-shadow: inset 0 0 0 2px rgba(64, 130, 98, 0.55);
}

.lane--drop-invalid {
  background: #fdf1ee;
  box-shadow: inset 0 0 0 2px rgba(181, 95, 84, 0.45);
}

.lane-empty {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  flex-direction: column;
  justify-content: center;
  gap: 2px;
  color: var(--faint);
  font-size: 11px;
  pointer-events: none;
}

.lane-empty-hint {
  color: var(--faint);
  font-size: 9px;
  opacity: 0.85;
}

.clip {
  position: absolute;
  top: 10px;
  display: flex;
  height: 52px;
  min-width: 2px;
  overflow: hidden;
  align-items: center;
  flex-direction: column;
  justify-content: center;
  padding: 0 10px;
  border: 1px solid var(--line-strong);
  border-radius: 8px;
  color: var(--text-soft);
  cursor: grab;
  background: #ffffff;
  box-shadow: 0 2px 6px rgba(38, 50, 45, 0.06);
  user-select: none;
}

.clip:active {
  cursor: grabbing;
}

.clip--audio {
  border-color: #c8d8e6;
  background: #f4f8fc;
}

.lane--audio .clip {
  top: 4px;
  height: 38px;
  padding: 0 8px;
}

.lane--audio .lane-empty {
  gap: 0;
  font-size: 10px;
}

/* 缩略图条：每格是一帧，按片段宽度横向铺满（不再平铺同一张图） */
.clip-thumb {
  position: absolute;
  inset: 0;
  display: flex;
  overflow: hidden;
  opacity: 0.5;
  pointer-events: none;
}

.clip-frame {
  min-width: 0;
  flex: 1 1 0;
  background-position: center;
  background-repeat: no-repeat;
  background-size: cover;
}

.clip-wave {
  position: absolute;
  inset: 0;
  z-index: 0;
  background-repeat: no-repeat;
  background-position: center;
  background-size: 100% 100%;
  opacity: 0.85;
  pointer-events: none;
}

.clip-title,
.clip-time {
  position: relative;
  z-index: 1;
}

.clip--image {
  color: #ffffff;
  border-color: rgba(255, 255, 255, 0.22);
  background: #1d2522;
}

.clip--image::after {
  position: absolute;
  inset: 0;
  background: linear-gradient(180deg, rgba(15, 22, 18, 0.18), rgba(15, 22, 18, 0.58));
  content: '';
  pointer-events: none;
}

.clip--audio.clip--image::after {
  background: linear-gradient(180deg, rgba(30, 58, 80, 0.2), rgba(30, 58, 80, 0.62));
}

.clip--image .clip-title,
.clip--image .clip-time {
  position: relative;
  z-index: 1;
  color: #ffffff;
  text-shadow: 0 1px 3px rgba(0, 0, 0, 0.6);
}

.clip--image .clip-time {
  color: rgba(255, 255, 255, 0.78);
}

.clip--text {
  border-color: #ecdcbd;
  background: #fffaf0;
}

.clip--overlay {
  border-color: #d9ccee;
  background: #faf6ff;
}

.clip--selected {
  border-color: var(--ember);
  box-shadow: 0 0 0 1px var(--ember);
}

.clip--linked {
  border-color: var(--steel);
  box-shadow: 0 0 0 1px var(--steel);
}

.clip--muted {
  opacity: 0.55;
}

.clip-title {
  max-width: 100%;
  overflow: hidden;
  font-size: 11px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.clip-time {
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 9px;
}

.clip-warning {
  position: absolute;
  top: 4px;
  right: 6px;
  z-index: 2;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--butter);
}

.clip-handle {
  position: absolute;
  top: 0;
  bottom: 0;
  z-index: 2;
  width: 8px;
  cursor: ew-resize;
  background: transparent;
  transition: background 120ms ease;
}

.clip-handle:hover {
  background: var(--ember-soft);
}

.clip-handle--left {
  left: 0;
}

.clip-handle--right {
  right: 0;
}

.transition-bar {
  position: absolute;
  top: 3px;
  z-index: 5;
  height: 15px;
  min-width: 8px;
  padding: 0 3px;
  overflow: hidden;
  border: 1px solid var(--steel);
  border-radius: 4px;
  color: var(--steel);
  font-size: 8px;
  line-height: 13px;
  white-space: nowrap;
  cursor: pointer;
  background: rgba(108, 147, 179, 0.16);
}

.transition-bar span {
  pointer-events: none;
}

.transition-bar--selected {
  color: #ffffff;
  background: var(--steel);
}

.transition-bar--audio {
  border-color: var(--ember);
  color: var(--ember);
  background: rgba(76, 140, 116, 0.14);
}

.transition-bar--audio.transition-bar--selected {
  color: #ffffff;
  background: var(--ember);
}

.keyframe-dot {
  position: absolute;
  bottom: 2px;
  z-index: 6;
  width: 7px;
  height: 7px;
  border: 1px solid #ffffff;
  background: var(--butter);
  transform: translateX(-50%) rotate(45deg);
  cursor: pointer;
  box-shadow: 0 0 0 1px rgba(38, 50, 45, 0.25);
}

.playhead {
  position: absolute;
  top: 0;
  bottom: 0;
  z-index: 6;
  width: 1px;
  background: var(--steel);
  cursor: ew-resize;
}

/* Wider invisible hit area so the 1px line is easy to grab. */
.playhead::before {
  position: absolute;
  top: 0;
  bottom: 0;
  left: -5px;
  width: 11px;
  content: '';
}

/* 播放头顶部手柄：朱砂五边形标签（上宽下尖），落在标尺上方，z-index 高于标尺。
 * 它挂在 .ruler 内部（标尺 sticky），纵向滚动时跟着标尺一起停在顶部。 */
.playhead-handle {
  position: absolute;
  top: 0;
  z-index: 9;
  width: 28px;
  height: 30px;
  transform: translateX(-50%);
  cursor: ew-resize;
  touch-action: none;
}

/* 28px 宽整块可点：向上再扩 2px，保证触控热区足够大 */
.playhead-handle::before {
  position: absolute;
  top: -2px;
  right: 0;
  bottom: 0;
  left: 0;
  content: '';
}

.playhead-handle__tag {
  position: absolute;
  top: 1px;
  left: 1px;
  box-sizing: border-box;
  width: 26px;
  height: 16px;
  background: var(--thread-600);
  border-radius: 5px 5px 3px 3px;
  box-shadow: 0 1px 3px rgba(35, 28, 22, 0.3);
  transition:
    transform 120ms ease,
    filter 120ms ease,
    box-shadow 120ms ease;
}

/* 底部尖角指向竖线 */
.playhead-handle__tag::after {
  position: absolute;
  bottom: -6px;
  left: 50%;
  border-top: 7px solid var(--thread-600);
  border-right: 5px solid transparent;
  border-left: 5px solid transparent;
  content: '';
  transform: translateX(-50%);
}

/* 把手柄与下方 2px 竖线接起来：穿过 30px 标尺和 28px 标记道，
 * 终点正好落在 .playhead 竖线重新露出的位置。仅视觉，不接指针事件。 */
.playhead-handle__stem {
  position: absolute;
  top: 22px;
  left: 50%;
  width: 2px;
  height: 36px;
  background: var(--thread-600);
  transform: translateX(-50%);
  pointer-events: none;
}

.playhead-handle:hover .playhead-handle__tag,
.playhead-handle--active .playhead-handle__tag {
  filter: brightness(1.14);
  transform: scale(1.08);
  box-shadow: 0 2px 6px rgba(35, 28, 22, 0.42);
}
/* ===== Gether Bold UI 皮肤层（追加，靠后覆盖） =====
 * 时间线：轨道头墨黑、片段纸白描边、选中整块 acid、播放头 acid。
 * 只改颜色与描边，所有位置/尺寸计算仍由原有脚本驱动。
 */
.timeline-shell {
  --line: var(--bold-ink, #0a0a0a);
  --panel: var(--bold-panel, #fffdf4);
  --surface-soft: var(--bold-paper, #f3f0e4);
  --text: var(--bold-ink, #0a0a0a);
  --muted: var(--bold-muted, #5f5f57);
  --faint: #8a877b;
  --ember: var(--bold-ink, #0a0a0a);
  --font-display: var(--bold-display, "Unbounded", sans-serif);
  --font-mono: var(--bold-mono, "Courier New", monospace);

  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.timeline-shell--disabled {
  opacity: 0.6;
}

/* ---------- 标尺 ---------- */
.ruler {
  color: var(--bold-muted, #5f5f57);
  background: var(--bold-paper, #f3f0e4);
  border-bottom: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.06em;
}

.ruler-spacer {
  background: var(--bold-ink, #0a0a0a);
  border-right: 2px solid var(--bold-ink, #0a0a0a);
}

.tick {
  background: var(--bold-ink, #0a0a0a);
}

/* ---------- 轨道头 ---------- */
.track-heads,
.track-heads-inner {
  background: var(--bold-ink, #0a0a0a);
}

.track-head {
  color: var(--bold-paper, #f3f0e4);
  background: var(--bold-ink, #0a0a0a);
  border-right: 2px solid #2c2c28;
  border-bottom: 1px solid #2c2c28;
}

.track-head--locked {
  color: #8a877b;
  background: #131311;
}

.track-name {
  color: var(--bold-paper, #f3f0e4);
  font-family: var(--bold-display, sans-serif);
  font-size: 10px;
  font-weight: 900;
  letter-spacing: -0.01em;
}

.track-type {
  padding: 0 4px;
  color: var(--bold-acid-text, #b3c4ff);
  border: 1px solid #3a3a34;
  font-family: var(--bold-mono, monospace);
  font-size: 8px;
  font-weight: 800;
  letter-spacing: 0.1em;
  text-transform: uppercase;
}

.track-buttons :deep(button),
.track-head :deep(button) {
  color: var(--bold-paper, #f3f0e4);
  background: transparent;
  border: 1px solid #3a3a34;
  font-size: 10px;
  cursor: pointer;
}

.track-head :deep(button:hover) {
  background: #2c2c28;
}

/* ---------- 轨道内容 ---------- */
.timeline-content {
  background: var(--bold-paper, #f3f0e4);
}

.lane {
  background: var(--bold-paper, #f3f0e4);
  border-bottom: 1px solid #d8d5c8;
}

.lane--audio {
  background: #efece0;
}

.lane--subtitle,
.lane--overlay {
  background: #f7f4e9;
}

.lane--locked,
.lane--hidden {
  background: #e7e3d5;
}

.lane--muted {
  opacity: 0.65;
}

.lane--drop-target {
  background: color-mix(in srgb, var(--bold-acid, #6f8cff) 22%, transparent);
  box-shadow: inset 0 0 0 2px var(--bold-ink, #0a0a0a);
}

.lane--drop-invalid {
  background: color-mix(in srgb, var(--bold-red, #ff3b30) 14%, transparent);
}

.lane-empty-hint {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  letter-spacing: 0.1em;
}

/* ---------- 片段 ---------- */
.clip {
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.clip .clip-title {
  color: var(--bold-ink, #0a0a0a) !important;
  font-family: var(--bold-body, sans-serif);
  font-size: 10px;
  font-weight: 800;
}

.clip .clip-time {
  color: var(--bold-muted, #5f5f57) !important;
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 700;
}

.clip--audio {
  color: var(--bold-paper, #f3f0e4);
  background: #1b1b18;
}

.clip--audio .clip-title,
.clip--audio .clip-time {
  color: var(--bold-acid-text, #b3c4ff) !important;
}

.clip--selected .clip-title,
.clip--selected .clip-time {
  color: var(--bold-acid-ink, #080b20) !important;
}

.clip--audio .clip-wave {
  color: var(--bold-acid, #6f8cff);
  background: var(--bold-acid, #6f8cff);
}

.clip--text,
.clip--overlay {
  background: #efece0;
}

.clip--image {
  background: #f3f0e4;
}

.clip--muted {
  opacity: 0.55;
}

.clip--linked {
  box-shadow: inset 0 -3px 0 var(--bold-acid, #6f8cff);
}

.clip--selected {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  box-shadow: inset 0 0 0 2px var(--bold-ink, #0a0a0a);
}

.clip--selected .clip-title,
.clip--selected .clip-time {
  color: var(--bold-acid-ink, #080b20);
}

.clip-handle {
  background: var(--bold-ink, #0a0a0a);
}

.clip--selected .clip-handle {
  background: var(--bold-acid-ink, #080b20);
}

.clip-warning {
  color: #fff;
  background: var(--bold-red, #ff3b30);
  font-family: var(--bold-mono, monospace);
  font-size: 8px;
  font-weight: 800;
  letter-spacing: 0.08em;
}

.clip-thumb {
  background: #131311;
}

.keyframe-dot {
  background: var(--bold-acid, #6f8cff);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

/* ---------- 播放头 / 标记 / 转场 ---------- */
.playhead {
  width: 2px;
  background: var(--bold-acid, #6f8cff);
}

.playhead-handle__tag {
  background: var(--bold-acid, #6f8cff);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.playhead-handle__tag::after {
  border-top-color: var(--bold-acid, #6f8cff);
}

.playhead-handle__stem {
  background: var(--bold-acid, #6f8cff);
}

.marker-lane {
  background: var(--bold-ink, #0a0a0a);
}

.marker-dot,
.marker-dot--red,
.marker-dot--green,
.marker-dot--blue,
.marker-dot--purple {
  width: 8px;
  height: 8px;
  background: var(--bold-acid, #6f8cff);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.marker-dot--red {
  background: var(--bold-red, #ff3b30);
}

.marker-dot--green {
  background: #d9ff1f;
}

.marker-dot--blue {
  background: #6f8cff;
}

.marker-dot--purple {
  background: #c9a7ff;
}

.marker-spacer,
.speech-spacer {
  background: var(--bold-ink, #0a0a0a);
  border-right: 2px solid var(--bold-ink, #0a0a0a);
}

.transition-bar {
  background: var(--bold-ink, #0a0a0a);
  border: 2px solid var(--bold-acid, #6f8cff);
}

.transition-bar--audio {
  border-color: var(--bold-paper, #f3f0e4);
}

.transition-bar--selected {
  background: var(--bold-acid, #6f8cff);
  border-color: var(--bold-ink, #0a0a0a);
}

.speech-band {
  background: color-mix(in srgb, var(--bold-acid, #6f8cff) 30%, transparent);
  border-bottom: 2px solid var(--bold-ink, #0a0a0a);
}

.speech-lane {
  background: var(--bold-paper, #f3f0e4);
}

.marquee-box {
  background: color-mix(in srgb, var(--bold-acid, #6f8cff) 14%, transparent);
  border: 2px solid var(--bold-ink, #0a0a0a);
}</style>