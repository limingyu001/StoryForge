<script setup lang="ts">
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  reactive,
  ref,
  watch,
  type CSSProperties,
} from 'vue'
import { ElMessage } from 'element-plus'
import { VideoPause, VideoPlay } from '@element-plus/icons-vue'

import EditorContextMenu, {
  type ContextMenuItem,
} from '@/components/editor/EditorContextMenu.vue'
import LutImageCanvas from '@/components/editor/LutImageCanvas.vue'
import LutVideoCanvas from '@/components/editor/LutVideoCanvas.vue'
import PreviewInteractionLayer, {
  type InteractionBox,
  type InteractionGuide,
} from '@/components/editor/PreviewInteractionLayer.vue'
import {
  usePreviewTransformSession,
  visualTransformFromBase,
} from '@/composables/usePreviewTransformSession'
import type { PreviewTransformTarget } from '@/composables/usePreviewTransformSession'
import { useMediaProxyStatuses } from '@/composables/useMediaProxyStatuses'
import { useTimelinePlayer } from '@/composables/useTimelinePlayer'
import { useEditingStore } from '@/stores/editing'
import { renderArtText } from '@/api/editing'
import {
  isClipItem,
  isOverlayItem,
  isTextItem,
  type EditingAsset,
  type EditingClipItem,
  type EditingFont,
  type EditingOverlayItem,
  type EditingSequence,
  type EditingTextItem,
  type EditingTextStyle,
  type TextVisualStyle,
} from '@/types/editing'
import { cssFontFamily } from '@/utils/fonts'
import {
  buildFilterPlan,
  type FilterColorOperation,
  type ItemFilterPlan,
} from '@/utils/filterPipeline'
import {
  clampTransformValue,
  evaluateTransform,
  type EvaluatedTransform,
} from '@/utils/keyframes'
import { overlayImageTransform } from '@/utils/previewGeometry'
import {
  artTextContentSize,
  overlayContentSize,
  pointInOrientedBox,
  videoContentSize,
  type OrientedBox,
  type PreviewFrameMetrics,
  type PreviewPoint,
  type ProjectBox,
} from '@/utils/previewInteractionGeometry'
import {
  applyPreviewTransformCommit,
  type PreviewManipulationMode,
} from '@/utils/previewTransformCommit'
import { evaluateTextAnimation } from '@/utils/textAnimation'
import { formatTimecode } from '@/utils/time'

const props = defineProps<{
  projectId: string
  playheadMs: number
  fps: number
  sequence: EditingSequence | null
  assetsById: Record<string, EditingAsset>
  fonts: EditingFont[]
  textStyles: EditingTextStyle[]
  defaultStyleId: string | null
  draftMode?: boolean
  conflict?: boolean
  recordingLocked?: boolean
}>()

const emit = defineEmits<{
  (event: 'update-playhead', ms: number): void
  (event: 'seek-playhead', ms: number): void
  (event: 'show-shortcuts'): void
  (event: 'update:playing', value: boolean): void
}>()

const playbackError = ref('')
const editing = useEditingStore()

const proxy = useMediaProxyStatuses(() => props.projectId)
const {
  statusFor: proxyStatusFor,
  previewUrlFor,
  retry: retryProxy,
  refresh: refreshProxy,
  statuses: proxyStatuses,
  error: proxyError,
  hasLoaded: proxyHasLoaded,
  isRetrying: isProxyRetrying,
} = proxy

const proxySourceVersion = computed(() => {
  const statuses = proxyStatuses.value
  return Object.values(statuses)
    .map((status) => `${status.media_id}:${status.status}:${status.revision ?? ''}`)
    .sort()
    .join('|')
})

const fontsById = computed<Record<string, EditingFont>>(() =>
  Object.fromEntries(props.fonts.map((font) => [font.id, font])),
)

const artTextUrls = ref<Record<string, string>>({})
const artTextPending = new Set<string>()
const artTextFailed = new Set<string>()

function artTextKey(item: EditingOverlayItem): string {
  const content = item.overlay.art_text
  if (!content) return ''
  const slots = Object.fromEntries(
    Object.entries(content.slots).sort(([a], [b]) => a.localeCompare(b)),
  )
  return `${props.projectId}:${content.template_asset_id}:${JSON.stringify(slots)}`
}

async function ensureArtTextImage(item: EditingOverlayItem): Promise<void> {
  const content = item.overlay.art_text
  if (!content) return
  const key = artTextKey(item)
  if (
    !key ||
    artTextUrls.value[key] ||
    artTextPending.has(key) ||
    artTextFailed.has(key)
  ) {
    return
  }
  artTextPending.add(key)
  try {
    const blob = await renderArtText(props.projectId, {
      template_asset_id: content.template_asset_id,
      slots: content.slots,
      width: props.sequence?.format.width ?? 1920,
    })
    artTextUrls.value = {
      ...artTextUrls.value,
      [key]: URL.createObjectURL(blob),
    }
  } catch {
    // Avoid re-requesting a failing render every animation frame.
    artTextFailed.add(key)
  } finally {
    artTextPending.delete(key)
  }
}

const activeOverlayEntries = computed<
  Array<{ item: EditingOverlayItem; trackIndex: number }>
>(() => {
  const sequence = props.sequence
  if (!sequence) return []
  const entries: Array<{ item: EditingOverlayItem; trackIndex: number }> = []
  for (const track of sequence.tracks) {
    if (track.type !== 'overlay' || track.state.hidden) continue
    for (const entry of track.items) {
      if (
        !isOverlayItem(entry) ||
        !entry.enabled ||
        props.playheadMs < entry.timeline_start_ms ||
        props.playheadMs >= entry.timeline_end_ms
      ) {
        continue
      }
      entries.push({ item: entry, trackIndex: track.index })
    }
  }
  return entries
})

watch(
  activeOverlayEntries,
  (entries) => {
    for (const entry of entries) {
      if (entry.item.overlay.art_text) {
        void ensureArtTextImage(entry.item)
      }
    }
  },
  { immediate: true },
)

const filterPlans = computed<Record<string, ItemFilterPlan>>(() => {
  const sequence = props.sequence
  if (!sequence) return {}
  const plans: Record<string, ItemFilterPlan> = {}
  for (const track of sequence.tracks) {
    for (const item of track.items) {
      if (track.type === 'video' && isClipItem(item) && item.enabled) {
        const plan = buildFilterPlan(
          item,
          editing.effectCatalog,
          frameScale.value,
        )
        if (plan) plans[item.id] = plan
      } else if (
        track.type === 'overlay' &&
        isOverlayItem(item) &&
        item.enabled
      ) {
        const plan = buildFilterPlan(
          item,
          editing.effectCatalog,
          frameScale.value,
        )
        if (plan) plans[item.id] = plan
      }
    }
  }
  return plans
})

const filterDefinitions = computed(() =>
  Object.values(filterPlans.value).filter(
    (plan) => plan.svgPrimitives.length > 0,
  ),
)

const filterIds = computed(
  () => new Set(filterDefinitions.value.map((entry) => entry.itemId)),
)

function planForItem(itemId: string | null): ItemFilterPlan | null {
  if (!itemId) return null
  return filterPlans.value[itemId] ?? null
}

function slotFilterStyle(slot: { itemId: string | null }): CSSProperties {
  if (!slot.itemId || !filterIds.value.has(slot.itemId)) return {}
  return { filter: `url(#sf-filter-${slot.itemId})` }
}

const {
  isPlaying,
  loadingFrame,
  videoSlots,
  setVideoEl,
  handleVideoMetadata,
  handleVideoCanPlay,
  handleVideoError,
  activeVideoItem,
  durationMs,
  play: playTimeline,
  pause,
  toggle: toggleTimeline,
  getPositionMs,
  setMonitorMuted,
} = useTimelinePlayer({
  projectId: () => props.projectId,
  sequence: () => props.sequence,
  assetsById: () => props.assetsById,
  mediaUrl: (asset) => {
    if (!asset.media_id) return ''
    if (asset.type === 'video') return previewUrlFor(asset.media_id)
    return previewUrlFor(asset.media_id, asset.type)
  },
  sourceVersion: () => proxySourceVersion.value,
  transitionCatalog: () => editing.transitionCatalog,
  playheadMs: () => props.playheadMs,
  frameScale: () => frameScale.value,
  transformOverride: (itemId) => overrideTransform(itemId),
  projectWidth: () => props.sequence?.format.width ?? 1920,
  onPlayhead: (ms) => emit('update-playhead', ms),
  onError: (message) => {
    playbackError.value = message
  },
})

const videoElements = reactive<Record<number, HTMLVideoElement | null>>({})

function bindVideoElement(index: number, element: unknown): void {
  const video = element instanceof HTMLVideoElement ? element : null
  videoElements[index] = video
  setVideoEl(index, video)
}

const activeItem = computed(() => activeVideoItem())
const activeAsset = computed<EditingAsset | null>(() => {
  const item = activeItem.value
  if (!item) return null
  return props.assetsById[item.source.asset_id] ?? null
})
const duration = computed(() => Math.max(0, durationMs()))
const canPlay = computed(() => duration.value > 0)

type PreviewProxyState = 'none' | 'loading' | 'pending' | 'failed' | 'error' | 'ready'

const activeProxyStatus = computed(() => {
  const asset = activeAsset.value
  if (!asset || asset.type !== 'video' || !asset.media_id) return null
  if (asset.availability === 'offline') return null
  return proxyStatusFor(asset.media_id)
})

const activeProxyState = computed<PreviewProxyState>(() => {
  const asset = activeAsset.value
  if (!activeItem.value || !asset || asset.type !== 'video' || !asset.media_id) {
    return 'none'
  }
  if (asset.availability === 'offline') return 'none'
  const status = activeProxyStatus.value
  if (status?.status === 'failed') return 'failed'
  if (status?.status === 'direct' || status?.status === 'ready') return 'ready'
  // 状态接口失败时优先显示错误和重试，避免旧的 queued 状态卡住播放。
  if (proxyError.value) return 'error'
  if (status) return 'pending'
  if (!proxyHasLoaded.value) return 'loading'
  return 'error'
})

const proxyBlocked = computed(
  () => activeProxyState.value !== 'none' && activeProxyState.value !== 'ready',
)

const proxyProgress = computed<number | null>(() => {
  const value = activeProxyStatus.value?.progress
  if (typeof value !== 'number' || !Number.isFinite(value)) return null
  return Math.round(Math.min(100, Math.max(0, value)))
})

const proxyMessage = computed(() => {
  if (activeProxyState.value === 'failed') {
    return activeProxyStatus.value?.error || '预览代理生成失败，请重试。'
  }
  if (activeProxyState.value === 'error') {
    return proxyError.value || '暂时无法获取预览状态，请重试。'
  }
  if (activeProxyState.value === 'loading') return '正在检查预览状态…'
  if (activeProxyState.value === 'pending') return '预览代理生成中…'
  return ''
})

const proxyRetrying = computed(() => {
  const asset = activeAsset.value
  return Boolean(asset?.media_id && isProxyRetrying(asset.media_id))
})

async function handleProxyRetry(): Promise<void> {
  const asset = activeAsset.value
  if (!asset?.media_id) return
  playbackError.value = ''
  if (activeProxyStatus.value?.status === 'failed') {
    await retryProxy(asset.media_id)
  } else {
    await refreshProxy()
  }
}

function play(): void {
  if (proxyBlocked.value || !canPlay.value) return
  playTimeline()
}

function toggle(): void {
  if (isPlaying.value) {
    pause()
    return
  }
  if (proxyBlocked.value || !canPlay.value) return
  toggleTimeline()
}

watch(proxyBlocked, (blocked) => {
  if (blocked && isPlaying.value) pause()
})

const timelineEmpty = computed(
  () =>
    !props.sequence ||
    props.sequence.tracks.every((track) => track.items.length === 0),
)

const mediaUnavailable = computed(() => {
  const asset = activeAsset.value
  if (!activeItem.value) return false
  return !asset || asset.availability === 'offline' || !asset.media_id
})

interface TextLayer {
  key: string
  itemId: string
  content: string
  style: CSSProperties
  zIndex: number
}

function hexToRgba(hex: string, opacity: number): string {
  const value = hex.replace('#', '')
  if (!/^[0-9a-fA-F]{6}$/.test(value)) return `rgba(255,255,255,${opacity})`
  const red = Number.parseInt(value.slice(0, 2), 16)
  const green = Number.parseInt(value.slice(2, 4), 16)
  const blue = Number.parseInt(value.slice(4, 6), 16)
  return `rgba(${red}, ${green}, ${blue}, ${opacity})`
}

function effectiveTextStyle(item: EditingTextItem): TextVisualStyle | null {
  return (
    item.text.style ??
    props.textStyles.find((entry) => entry.id === item.text.style_id) ??
    props.textStyles.find((entry) => entry.id === props.defaultStyleId) ??
    props.textStyles[0] ??
    null
  )
}

function textLayerStyle(item: EditingTextItem): CSSProperties {
  const style = effectiveTextStyle(item)
  if (!style) return {}
  const localMs = props.playheadMs - item.timeline_start_ms
  const evaluated = evaluateTransform(item.transform, localMs)
  const override = overrideTransform(item.id)
  const transform = override ? { ...evaluated, ...override } : evaluated
  const animation = evaluateTextAnimation(
    style.animation,
    localMs,
    item.duration_ms,
  )
  const scaleFactor = frameScale.value
  const anchorTransform =
    style.position.anchor === 'left'
      ? 'translate(0, -50%)'
      : style.position.anchor === 'right'
        ? 'translate(-100%, -50%)'
        : 'translate(-50%, -50%)'
  const projectFont = style.font.asset_id
    ? fontsById.value[style.font.asset_id]
    : null
  const shadow = style.shadow
  const shadowValue =
    shadow.opacity > 0
      ? `${shadow.offset_x_px * scaleFactor}px ${shadow.offset_y_px * scaleFactor}px ${shadow.blur_px * scaleFactor}px ${hexToRgba(shadow.color, shadow.opacity)}`
      : 'none'
  return {
    // Text is positioned by the item transform; the style anchor is only
    // the block's left/center/right justification reference.
    left: '50%',
    top: '50%',
    // ``max-width`` alone is not enough for an absolutely positioned element
    // anchored at 50%: shrink-to-fit would only use the remaining 50% of the
    // frame, so 100% "safe width" still wrapped halfway. ``max-content``
    // makes the intrinsic text width the basis and lets max-width cap it at
    // the real frame width.
    width: 'max-content',
    maxWidth: `${style.safe_area.width_pct}%`,
    boxSizing: 'border-box',
    transform: `translate(${transform.x * scaleFactor}px, ${(transform.y + animation.offsetY) * scaleFactor}px) ${anchorTransform} rotate(${transform.rotation}deg) scale(${transform.scale * animation.scale})`,
    opacity: String(transform.opacity * animation.opacity),
    color: hexToRgba(style.fill.color, style.fill.opacity),
    fontSize: `${Math.max(10, Math.round(style.font.size_px * scaleFactor))}px`,
    fontWeight: String(style.font.weight),
    fontStyle: style.font.italic ? 'italic' : 'normal',
    fontFamily: cssFontFamily(projectFont, style.font.family, props.projectId),
    WebkitTextStroke: `${style.stroke.width_px * scaleFactor}px ${hexToRgba(style.stroke.color, style.stroke.opacity)}`,
    textShadow: shadowValue,
    background: hexToRgba(style.background.color, style.background.opacity),
    padding: `${style.background.padding_px * scaleFactor}px`,
    textAlign: style.alignment,
    lineHeight: String(style.line_height),
    whiteSpace: 'pre-wrap',
    overflowWrap: 'anywhere',
    willChange: 'transform, opacity',
  }
}

const textLayers = computed<TextLayer[]>(() => {
  const sequence = props.sequence
  if (!sequence) return []
  const tracks = sequence.tracks
    .filter((track) => track.type === 'subtitle' && !track.state.hidden)
    .sort((a, b) => a.index - b.index)
  const layers: TextLayer[] = []
  for (const track of tracks) {
    for (const entry of track.items) {
      if (
        !isTextItem(entry) ||
        !entry.enabled ||
        props.playheadMs < entry.timeline_start_ms ||
        props.playheadMs >= entry.timeline_end_ms
      ) {
        continue
      }
      layers.push({
        key: `${track.id}-${entry.id}`,
        itemId: entry.id,
        content: entry.text.content,
        style: textLayerStyle(entry),
        zIndex: 1000 + track.index * 10,
      })
    }
  }
  return layers
})

interface OverlayLayer {
  key: string
  src: string
  style: CSSProperties
  zIndex: number
  lutOps?: FilterColorOperation[]
}

const overlayLayers = computed<OverlayLayer[]>(() => {
  const layers: OverlayLayer[] = []
  const scaleFactor = frameScale.value
  for (const entry of activeOverlayEntries.value) {
    const item = entry.item
    const localMs = props.playheadMs - item.timeline_start_ms
    const evaluated = evaluateTransform(item.transform, localMs)
    const override = overrideTransform(item.id)
    const transform = override ? { ...evaluated, ...override } : evaluated
    const blendMode = item.blend_mode as CSSProperties['mixBlendMode']
    const plan = filterPlans.value[item.id]
    const filterValue =
      plan && plan.svgPrimitives.length > 0
        ? `url(#sf-filter-${item.id})`
        : undefined
    const lutOps = plan?.hasLut ? plan.colorOps : undefined
    if (item.overlay.art_text) {
      const key = artTextKey(item)
      const src = artTextUrls.value[key]
      if (!src) continue
      layers.push({
        key: `${item.id}:${key}`,
        src,
        zIndex: 500 + entry.trackIndex * 10,
        lutOps,
        style: {
          position: 'absolute',
          left: '50%',
          top: '50%',
          width: '100%',
          height: 'auto',
          transform: `translate(-50%, -50%) translate(${transform.x * scaleFactor}px, ${transform.y * scaleFactor}px) scale(${transform.scale}) rotate(${transform.rotation}deg)`,
          transformOrigin: 'center center',
          opacity: String(transform.opacity),
          mixBlendMode: blendMode,
          filter: filterValue,
          pointerEvents: 'none',
        },
      })
      continue
    }
    const assetId = item.overlay.asset_id
    const asset = assetId ? props.assetsById[assetId] : null
    if (!asset || asset.type === 'video' || !asset.media_id) continue
    layers.push({
      key: `${item.id}:${asset.media_id}`,
      src: previewUrlFor(asset.media_id, asset.type === 'art_text' ? 'image' : asset.type),
      zIndex: 500 + entry.trackIndex * 10,
      lutOps,
      style: {
        position: 'absolute',
        inset: 0,
        width: '100%',
        height: '100%',
        objectFit:
          item.overlay.fit === 'original' ? 'none' : item.overlay.fit,
        objectPosition: 'center',
        transform: overlayImageTransform(
          transform,
          scaleFactor,
          item.overlay.fit,
        ),
        transformOrigin: 'center center',
        opacity: String(transform.opacity),
        mixBlendMode: blendMode,
        filter: filterValue,
        pointerEvents: 'none',
      },
    })
  }
  return layers
})

onBeforeUnmount(() => {
  for (const url of Object.values(artTextUrls.value)) {
    URL.revokeObjectURL(url)
  }
})

function slotIsImage(slot: { assetId: string | null }): boolean {
  return Boolean(slot.assetId && props.assetsById[slot.assetId]?.type === 'image')
}

function slotLayerStyle(slot: {
  zIndex: number
  blendMode: string
  transitionStyle: CSSProperties
}): CSSProperties {
  return {
    zIndex: slot.zIndex,
    mixBlendMode: slot.blendMode as CSSProperties['mixBlendMode'],
    ...slot.transitionStyle,
  }
}

const progressPercent = computed(() => {
  if (duration.value <= 0) return 0
  return Math.min(100, Math.max(0, (props.playheadMs / duration.value) * 100))
})

// --- Frame sizing ---------------------------------------------------------

const stageRef = ref<HTMLDivElement | null>(null)
const stageWidth = ref(0)
const stageHeight = ref(0)
let stageObserver: ResizeObserver | null = null

const frameRef = ref<HTMLDivElement | null>(null)
const frameWidth = ref(0)
const frameHeight = ref(0)
const frameChrome = reactive({ left: 0, top: 0, width: 0, height: 0 })
const frameCursor = ref<'default' | 'move'>('default')
const measuredTextSizes = ref<Record<string, { width: number; height: number }>>({})
let frameObserver: ResizeObserver | null = null
let suppressFrameClick = false

const frameStyle = computed<CSSProperties>(() => {
  const width = props.sequence?.format.width ?? 1920
  const height = props.sequence?.format.height ?? 1080
  const aspectRatio = `${width} / ${height}`
  if (stageWidth.value > 0 && stageHeight.value > 0) {
    // Fit the whole frame inside the stage on both axes. Setting width: 100%
    // alone makes portrait/square projects overflow the preview vertically.
    const scale = Math.min(
      stageWidth.value / width,
      stageHeight.value / height,
    )
    return {
      width: `${Math.max(1, Math.floor(width * scale))}px`,
      height: `${Math.max(1, Math.floor(height * scale))}px`,
      aspectRatio,
    }
  }
  return { width: '100%', aspectRatio }
})

const frameScale = computed(() => {
  const designWidth = props.sequence?.format.width ?? 1920
  if (frameWidth.value > 0) return frameWidth.value / designWidth
  return 0.45
})

const frameInnerStyle: CSSProperties = { width: '100%', height: '100%' }

function syncFrameChrome(): void {
  const element = frameRef.value
  if (!element) return
  frameWidth.value = element.clientWidth
  frameHeight.value = element.clientHeight
  frameChrome.left = element.clientLeft
  frameChrome.top = element.clientTop
  frameChrome.width = element.clientWidth
  frameChrome.height = element.clientHeight
}

function getFrameMetrics(): PreviewFrameMetrics | null {
  const element = frameRef.value
  const format = props.sequence?.format
  if (!element || !format) return null
  const rect = element.getBoundingClientRect()
  const style = getComputedStyle(element)
  const borderLeft = Number.parseFloat(style.borderLeftWidth || '0') || 0
  const borderTop = Number.parseFloat(style.borderTopWidth || '0') || 0
  const width = element.clientWidth
  const height = element.clientHeight
  if (!(width > 0) || !(height > 0) || !(format.width > 0)) return null
  return {
    left: rect.left + borderLeft,
    top: rect.top + borderTop,
    width,
    height,
    scale: width / format.width,
  }
}

function measureTextLayers(): void {
  const root = frameRef.value
  if (!root) return
  const next: Record<string, { width: number; height: number }> = {}
  root.querySelectorAll<HTMLElement>('.text-overlay[data-item-id]').forEach((element) => {
    const itemId = element.dataset.itemId
    if (!itemId) return
    const width = element.offsetWidth
    const height = element.offsetHeight
    if (width > 0 && height > 0) next[itemId] = { width, height }
  })
  const previous = measuredTextSizes.value
  const keys = Object.keys(next)
  if (
    keys.length === Object.keys(previous).length &&
    keys.every(
      (key) =>
        previous[key] &&
        Math.abs(previous[key].width - next[key].width) < 0.5 &&
        Math.abs(previous[key].height - next[key].height) < 0.5,
    )
  ) {
    return
  }
  measuredTextSizes.value = next
}

const transitionItemIds = computed(() => {
  const ids = new Set<string>()
  for (const slot of videoSlots) {
    if (
      slot.visible &&
      slot.itemId &&
      Object.keys(slot.transitionStyle).length > 0
    ) {
      ids.add(slot.itemId)
    }
  }
  return ids
})

const previewCandidates = computed<PreviewTransformTarget[]>(() => {
  const sequence = props.sequence
  if (!sequence) return []
  const format = sequence.format
  const sf = frameScale.value > 0 ? frameScale.value : 1
  const candidates: PreviewTransformTarget[] = []

  for (const track of sequence.tracks) {
    if (track.state.hidden) continue
    const trackLocked = Boolean(track.state.locked)

    if (track.type === 'video') {
      for (const entry of track.items) {
        if (
          !isClipItem(entry) ||
          !entry.enabled ||
          props.playheadMs < entry.timeline_start_ms ||
          props.playheadMs >= entry.timeline_end_ms
        ) {
          continue
        }
        const asset = props.assetsById[entry.source.asset_id] ?? null
        const size = videoContentSize(asset, format)
        const localMs = Math.max(0, props.playheadMs - entry.timeline_start_ms)
        const transitioning = transitionItemIds.value.has(entry.id)
        candidates.push({
          itemId: entry.id,
          kind: 'clip',
          item: entry,
          trackId: track.id,
          trackIndex: track.index,
          zIndex: 10 + track.index * 4,
          order: candidates.length,
          editable: !trackLocked && !transitioning,
          hint: trackLocked
            ? '所在轨道已锁定，无法直接编辑'
            : transitioning
              ? '转场期间暂不支持画面直接操控'
              : '',
          baseWidth: size.width,
          baseHeight: size.height,
          animationOffsetY: 0,
          animationScale: 1,
          centerOffsetX: 0,
          localMs,
          inside:
            props.playheadMs >= entry.timeline_start_ms &&
            props.playheadMs <= entry.timeline_end_ms,
          base: evaluateTransform(entry.transform, localMs),
        })
      }
      continue
    }

    if (track.type === 'overlay') {
      for (const entry of track.items) {
        if (
          !isOverlayItem(entry) ||
          !entry.enabled ||
          props.playheadMs < entry.timeline_start_ms ||
          props.playheadMs >= entry.timeline_end_ms
        ) {
          continue
        }
        let size = { width: format.width, height: format.height }
        if (entry.overlay.art_text) {
          const template =
            props.assetsById[entry.overlay.art_text.template_asset_id] ?? null
          size = artTextContentSize(template, format)
          if (!artTextUrls.value[artTextKey(entry)]) continue
        } else {
          const asset = entry.overlay.asset_id
            ? props.assetsById[entry.overlay.asset_id] ?? null
            : null
          if (!asset || asset.type === 'video' || !asset.media_id) continue
          size = overlayContentSize(asset, entry.overlay.fit, format)
        }
        const localMs = Math.max(0, props.playheadMs - entry.timeline_start_ms)
        candidates.push({
          itemId: entry.id,
          kind: 'overlay',
          item: entry,
          trackId: track.id,
          trackIndex: track.index,
          zIndex: 500 + track.index * 10,
          order: candidates.length,
          editable: !trackLocked,
          hint: trackLocked ? '所在轨道已锁定，无法直接编辑' : '',
          baseWidth: size.width,
          baseHeight: size.height,
          animationOffsetY: 0,
          animationScale: 1,
          centerOffsetX: 0,
          localMs,
          inside:
            props.playheadMs >= entry.timeline_start_ms &&
            props.playheadMs <= entry.timeline_end_ms,
          base: evaluateTransform(entry.transform, localMs),
        })
      }
      continue
    }

    if (track.type === 'subtitle') {
      for (const entry of track.items) {
        if (
          !isTextItem(entry) ||
          !entry.enabled ||
          props.playheadMs < entry.timeline_start_ms ||
          props.playheadMs >= entry.timeline_end_ms
        ) {
          continue
        }
        const style = effectiveTextStyle(entry)
        if (!style) continue
        const measured = measuredTextSizes.value[entry.id]
        const baseWidth = measured
          ? measured.width / sf
          : Math.max(1, (format.width * Math.min(style.safe_area.width_pct, 100)) / 200)
        const baseHeight = measured
          ? measured.height / sf
          : Math.max(1, style.font.size_px * 1.2)
        const localMs = Math.max(0, props.playheadMs - entry.timeline_start_ms)
        const base = evaluateTransform(entry.transform, localMs)
        const animation = evaluateTextAnimation(
          style.animation,
          localMs,
          entry.duration_ms,
        )
        const anchor = style.position.anchor
        const centerOffsetX =
          anchor === 'left'
            ? baseWidth / 2
            : anchor === 'right'
              ? -baseWidth / 2
              : 0
        const anchorHint =
          anchor === 'center'
            ? ''
            : '左右锚点文字暂不支持画面直接操控，请在右侧面板调整'
        candidates.push({
          itemId: entry.id,
          kind: 'text',
          item: entry,
          trackId: track.id,
          trackIndex: track.index,
          zIndex: 1000 + track.index * 10,
          order: candidates.length,
          editable: !trackLocked && anchor === 'center' && Boolean(measured),
          hint: trackLocked
            ? '所在轨道已锁定，无法直接编辑'
            : anchorHint || (!measured ? '正在测量文字边界…' : ''),
          baseWidth,
          baseHeight,
          animationOffsetY: animation.offsetY,
          animationScale: animation.scale,
          centerOffsetX,
          localMs,
          inside:
            props.playheadMs >= entry.timeline_start_ms &&
            props.playheadMs <= entry.timeline_end_ms,
          base,
        })
      }
    }
  }
  return candidates
})

function visualForTarget(
  target: PreviewTransformTarget,
  base: EvaluatedTransform = target.base,
): EvaluatedTransform {
  return visualTransformFromBase(target, base)
}

function projectBoxForTarget(
  target: PreviewTransformTarget,
  base: EvaluatedTransform = target.base,
): ProjectBox {
  const visual = visualForTarget(target, base)
  return {
    centerX: visual.x,
    centerY: visual.y,
    width: Math.max(0, target.baseWidth * visual.scale),
    height: Math.max(0, target.baseHeight * visual.scale),
    rotation: visual.rotation,
  }
}

function snapTargetsFor(excludeItemId: string): ProjectBox[] {
  return previewCandidates.value
    .filter((candidate) => candidate.itemId !== excludeItemId)
    .map((candidate) => projectBoxForTarget(candidate))
}

const {
  isActive: isTransformSessionActive,
  isCommitting: isTransformCommitting,
  guides: transformGuides,
  previewOverride: previewTransformOverride,
  startGesture: startPreviewGesture,
  addPointer: addTransformPointer,
  cancel: cancelTransformSession,
} = usePreviewTransformSession({
  getSnapTargets: snapTargetsFor,
  onCommit: async ({ target, transform }) => {
    try {
      const ok = await editing.commitPreviewTransform(target.itemId, transform)
      if (!ok && editing.error) ElMessage.error(editing.error)
      return ok
    } catch {
      ElMessage.error('变换提交失败，请重试')
      return false
    }
  },
})

interface KeyboardNudgeState {
  target: PreviewTransformTarget
  startBase: EvaluatedTransform
  preview: EvaluatedTransform
}

const keyboardNudge = ref<KeyboardNudgeState | null>(null)
const keyboardNudgeCommitting = ref(false)
let keyboardNudgeTimer: number | undefined

function activeTransformOverride(): {
  itemId: string
  transform: EvaluatedTransform
} | null {
  const pointerOverride = previewTransformOverride.value
  if (pointerOverride) return pointerOverride
  const nudge = keyboardNudge.value
  if (nudge) return { itemId: nudge.target.itemId, transform: nudge.preview }
  return null
}

function overrideTransform(
  itemId: string,
): Pick<EvaluatedTransform, 'x' | 'y' | 'scale' | 'rotation'> | null {
  const override = activeTransformOverride()
  if (!override || override.itemId !== itemId) return null
  const { x, y, scale, rotation } = override.transform
  return { x, y, scale, rotation }
}

/**
 * Video slots cache transformStyle inside the player, so reactive direct
 * manipulation overrides are applied at render time instead of waiting for
 * the next playhead/sequence sync.
 */
function slotDisplayTransformStyle(slot: {
  itemId: string | null
  transformStyle: CSSProperties
}): CSSProperties {
  const override = slot.itemId ? overrideTransform(slot.itemId) : null
  if (!override) return slot.transformStyle
  const scaleFactor = frameScale.value
  return {
    ...slot.transformStyle,
    transform: `translate(${override.x * scaleFactor}px, ${override.y * scaleFactor}px) rotate(${override.rotation}deg) scale(${override.scale})`,
  }
}

function clearKeyboardNudge(): void {
  if (keyboardNudgeTimer !== undefined) {
    window.clearTimeout(keyboardNudgeTimer)
    keyboardNudgeTimer = undefined
  }
  keyboardNudge.value = null
  keyboardNudgeCommitting.value = false
}

async function commitKeyboardNudge(): Promise<void> {
  const current = keyboardNudge.value
  if (!current) return
  if (keyboardNudgeTimer !== undefined) {
    window.clearTimeout(keyboardNudgeTimer)
    keyboardNudgeTimer = undefined
  }
  const token = current
  keyboardNudgeCommitting.value = true
  const transform = applyPreviewTransformCommit(
    current.target.item.transform,
    current.target.localMs,
    current.preview,
    ['x', 'y'],
    { inside: current.target.inside },
  )
  let ok = false
  try {
    ok = await editing.commitPreviewTransform(current.target.itemId, transform)
  } catch {
    ok = false
  } finally {
    if (keyboardNudge.value === token) {
      keyboardNudge.value = null
    }
    keyboardNudgeCommitting.value = false
  }
  if (!ok && editing.error) ElMessage.error(editing.error)
}

function nudgeSelected(deltaX: number, deltaY: number): boolean {
  if (
    !canManipulateSelected.value ||
    isTransformSessionActive.value ||
    keyboardNudgeCommitting.value ||
    editing.saving
  ) {
    return false
  }
  const target = selectedTarget.value
  if (!target || !target.editable) return false
  const current = keyboardNudge.value
  if (current && current.target.itemId !== target.itemId) clearKeyboardNudge()
  const base =
    current?.target.itemId === target.itemId
      ? current.preview
      : { ...target.base }
  const preview: EvaluatedTransform = {
    ...base,
    x: clampTransformValue('x', base.x + deltaX),
    y: clampTransformValue('y', base.y + deltaY),
  }
  keyboardNudge.value = {
    target,
    startBase:
      current?.target.itemId === target.itemId
        ? current.startBase
        : { ...target.base },
    preview,
  }
  if (keyboardNudgeTimer !== undefined) {
    window.clearTimeout(keyboardNudgeTimer)
  }
  keyboardNudgeTimer = window.setTimeout(() => {
    keyboardNudgeTimer = undefined
    void commitKeyboardNudge()
  }, 220)
  return true
}

const selectedTarget = computed<PreviewTransformTarget | null>(
  () =>
    previewCandidates.value.find(
      (candidate) => candidate.itemId === editing.selectedItemId,
    ) ?? null,
)

const selectedBase = computed<EvaluatedTransform | null>(() => {
  const target = selectedTarget.value
  if (!target) return null
  const override = activeTransformOverride()
  if (override && override.itemId === target.itemId) return override.transform
  return target.base
})

const interactionBox = computed<InteractionBox | null>(() => {
  const target = selectedTarget.value
  const base = selectedBase.value
  if (!target || !base) return null
  const visual = visualForTarget(target, base)
  const sf = frameScale.value
  if (!(sf > 0)) return null
  return {
    centerX: frameWidth.value / 2 + visual.x * sf,
    centerY: frameHeight.value / 2 + visual.y * sf,
    width: Math.max(1, target.baseWidth * visual.scale * sf),
    height: Math.max(1, target.baseHeight * visual.scale * sf),
    rotation: visual.rotation,
  }
})

const directEditBlockedReason = computed(() => {
  if (props.draftMode) return 'AI 草稿只读'
  if (props.conflict || editing.saveState === 'conflict') return '冲突只读，刷新后继续'
  if (props.recordingLocked || editing.recordingLocked) return '录制中不可编辑画面元素'
  if (editing.saving || isTransformCommitting.value) return '保存中…'
  return ''
})

const canManipulateSelected = computed(
  () =>
    !directEditBlockedReason.value &&
    !isPlaying.value &&
    Boolean(selectedTarget.value?.editable),
)

const visibleInteractionBox = computed<InteractionBox | null>(() =>
  isPlaying.value ? null : interactionBox.value,
)

const interactionHint = computed(() => {
  const target = selectedTarget.value
  if (!target || isPlaying.value) return ''
  if (isTransformCommitting.value || editing.saving) return '保存中…'
  if (directEditBlockedReason.value) return directEditBlockedReason.value
  if (!target.editable) return target.hint || '当前元素暂不支持画面直接操控'
  return ''
})

const interactionGuides = computed<InteractionGuide[]>(() => {
  const sf = frameScale.value
  if (!(sf > 0)) return []
  return transformGuides.value.map((guide, index) => ({
    axis: guide.axis,
    local:
      guide.axis === 'x'
        ? frameWidth.value / 2 + guide.position * sf
        : frameHeight.value / 2 + guide.position * sf,
    key: `${guide.axis}-${index}-${guide.position}`,
  }))
})

function targetBoxAt(
  target: PreviewTransformTarget,
  metrics: PreviewFrameMetrics,
): OrientedBox {
  const visual = visualForTarget(target)
  return {
    center: {
      x: metrics.width / 2 + visual.x * metrics.scale,
      y: metrics.height / 2 + visual.y * metrics.scale,
    },
    width: Math.max(1, target.baseWidth * visual.scale * metrics.scale),
    height: Math.max(1, target.baseHeight * visual.scale * metrics.scale),
    rotation: visual.rotation,
  }
}

function hitTargetsAt(
  clientX: number,
  clientY: number,
  paddingPx = 2,
): PreviewTransformTarget[] {
  const metrics = getFrameMetrics()
  if (!metrics) return []
  const point: PreviewPoint = {
    x: clientX - metrics.left,
    y: clientY - metrics.top,
  }
  return previewCandidates.value
    .filter((target) =>
      pointInOrientedBox(point, targetBoxAt(target, metrics), paddingPx),
    )
    .sort((left, right) => right.zIndex - left.zIndex || right.order - left.order)
}

function handleFramePointerDown(event: PointerEvent): void {
  suppressFrameClick = false
  if (editing.recordingLocked) return
  if (event.pointerType === 'mouse' && event.button !== 0) return
  if (isTransformSessionActive.value) {
    if (event.pointerType === 'touch') {
      event.preventDefault()
      event.stopPropagation()
      suppressFrameClick = true
      addTransformPointer(event)
    }
    return
  }
  if (keyboardNudge.value) return

  const hits = hitTargetsAt(
    event.clientX,
    event.clientY,
    event.pointerType === 'touch' ? 6 : 2,
  )
  if (!hits.length) return

  event.preventDefault()
  event.stopPropagation()
  suppressFrameClick = true

  if (event.altKey) {
    const currentIndex = hits.findIndex(
      (candidate) => candidate.itemId === editing.selectedItemId,
    )
    const next = hits[(currentIndex + 1) % hits.length]
    editing.selectItemOnly(next.itemId)
    return
  }

  const target = hits[0]
  if (isPlaying.value) {
    pause()
    editing.selectItemOnly(target.itemId)
    return
  }
  if (editing.selectedItemId !== target.itemId) {
    editing.selectItemOnly(target.itemId)
  }
  if (!canManipulateSelected.value || !target.editable) return
  const format = props.sequence?.format
  const metrics = getFrameMetrics()
  if (!format || !metrics) return
  startPreviewGesture({
    event,
    target,
    mode: 'move',
    frame: metrics,
    format,
  })
  frameCursor.value = 'default'
}

function handleFramePointerMove(event: PointerEvent): void {
  if (
    isTransformSessionActive.value ||
    isPlaying.value ||
    editing.recordingLocked ||
    event.pointerType === 'touch'
  ) {
    frameCursor.value = 'default'
    return
  }
  const hits = hitTargetsAt(event.clientX, event.clientY, 2)
  const top = hits[0]
  frameCursor.value =
    top && top.editable && !directEditBlockedReason.value ? 'move' : 'default'
}

function handleHandlePointerDown(payload: {
  mode: PreviewManipulationMode
  event: PointerEvent
}): void {
  if (isTransformSessionActive.value) {
    if (payload.event.pointerType === 'touch') {
      addTransformPointer(payload.event)
    }
    return
  }
  if (!canManipulateSelected.value || keyboardNudge.value) return
  const target = selectedTarget.value
  const format = props.sequence?.format
  if (!target || !format || !target.editable) return
  const metrics = getFrameMetrics()
  if (!metrics) return
  suppressFrameClick = true
  startPreviewGesture({
    event: payload.event,
    target,
    mode: payload.mode,
    frame: metrics,
    format,
  })
}

watch(
  () => [
    props.playheadMs,
    frameWidth.value,
    frameHeight.value,
    props.sequence?.id,
    props.sequence?.revision,
    props.fonts,
    props.textStyles,
  ],
  () => {
    void nextTick(measureTextLayers)
  },
  { immediate: true },
)

watch(
  () => props.sequence?.revision,
  () => {
    if (isTransformSessionActive.value) cancelTransformSession()
    if (keyboardNudge.value) clearKeyboardNudge()
  },
)

watch(
  () => props.playheadMs,
  () => {
    if (isTransformSessionActive.value) cancelTransformSession()
    if (keyboardNudge.value) clearKeyboardNudge()
  },
)

watch(
  () => editing.selectedItemId,
  (itemId) => {
    if (
      isTransformSessionActive.value &&
      itemId !== selectedTarget.value?.itemId
    ) {
      cancelTransformSession()
    }
    if (keyboardNudge.value && itemId !== keyboardNudge.value.target.itemId) {
      clearKeyboardNudge()
    }
  },
)

watch(
  () => [props.draftMode, props.conflict],
  () => {
    if (props.draftMode || props.conflict) {
      if (isTransformSessionActive.value) cancelTransformSession()
      if (keyboardNudge.value) clearKeyboardNudge()
    }
  },
)

onMounted(() => {
  const stage = stageRef.value
  if (stage) {
    const rect = stage.getBoundingClientRect()
    const style = getComputedStyle(stage)
    stageWidth.value = Math.max(
      0,
      rect.width -
        Number.parseFloat(style.paddingLeft || '0') -
        Number.parseFloat(style.paddingRight || '0'),
    )
    stageHeight.value = Math.max(
      0,
      rect.height -
        Number.parseFloat(style.paddingTop || '0') -
        Number.parseFloat(style.paddingBottom || '0'),
    )
    stageObserver = new ResizeObserver((entries) => {
      const entry = entries[0]
      if (!entry) return
      stageWidth.value = entry.contentRect.width
      stageHeight.value = entry.contentRect.height
    })
    stageObserver.observe(stage)
  }

  const element = frameRef.value
  if (!element) return
  syncFrameChrome()
  frameObserver = new ResizeObserver((entries) => {
    const entry = entries[0]
    if (entry) {
      frameWidth.value = entry.contentRect.width
      frameHeight.value = entry.contentRect.height
    }
    syncFrameChrome()
  })
  frameObserver.observe(element)
  void nextTick(measureTextLayers)
  if (typeof document !== 'undefined' && document.fonts?.ready) {
    void document.fonts.ready.then(() => nextTick(measureTextLayers))
  }
})

onBeforeUnmount(() => {
  stageObserver?.disconnect()
  stageObserver = null
  frameObserver?.disconnect()
  frameObserver = null
  cancelTransformSession()
  clearKeyboardNudge()
})

watch(
  () => activeItem.value?.id,
  () => {
    playbackError.value = ''
  },
)

// --- Transport ------------------------------------------------------------

let resumeAfterScrub = false

function beginScrub(): void {
  if (editing.recordingLocked) return
  resumeAfterScrub = isPlaying.value
  if (isPlaying.value) pause()
}

function handleScrubInput(event: Event): void {
  if (editing.recordingLocked) return
  const target = event.target as HTMLInputElement | null
  if (!target) return
  emit('seek-playhead', Number(target.value))
}

function endScrub(): void {
  if (editing.recordingLocked) {
    resumeAfterScrub = false
    return
  }
  if (resumeAfterScrub) play()
  resumeAfterScrub = false
}

function handleFrameClick(): void {
  if (editing.recordingLocked) return
  if (suppressFrameClick) {
    suppressFrameClick = false
    return
  }
  if (editing.selectedItemId) editing.selectItemOnly(null)
}

function handleFramePlayClick(): void {
  if (editing.recordingLocked) return
  play()
}

function handleTransportToggle(): void {
  if (editing.recordingLocked) return
  toggle()
}

const menuVisible = ref(false)
const menuX = ref(0)
const menuY = ref(0)
const menuItems = ref<ContextMenuItem[]>([])

function openPreviewMenu(event: MouseEvent): void {
  event.preventDefault()
  event.stopPropagation()
  menuItems.value = [
    { id: 'toggle', label: isPlaying.value ? '暂停播放' : '播放时间线', hint: '空格', disabled: !canPlay.value || proxyBlocked.value || editing.recordingLocked },
    { id: 'restart', label: '回到时间线开头', disabled: !canPlay.value || editing.recordingLocked },
    { id: 'divider-help', divider: true },
    { id: 'shortcuts', label: '快捷键说明', hint: '?' },
  ]
  menuX.value = event.clientX
  menuY.value = event.clientY
  menuVisible.value = true
}

function closeMenu(): void {
  menuVisible.value = false
}

function handleMenuSelect(id: string): void {
  if (editing.recordingLocked) return
  if (id === 'toggle') {
    if (canPlay.value) toggle()
  } else if (id === 'restart') {
    pause()
    emit('seek-playhead', 0)
  } else if (id === 'shortcuts') {
    emit('show-shortcuts')
  }
}

function activeItemName(item: EditingClipItem | null): string {
  if (!item) return '空白画帧'
  return props.assetsById[item.source.asset_id]?.name ?? '未知素材'
}

watch(isPlaying, (value) => {
  emit('update:playing', value)
})

defineExpose({
  togglePlayback: toggle,
  playPlayback: play,
  pausePlayback: pause,
  getPositionMs,
  setMonitorMuted,
  isPlaying,
  nudgeSelected,
  cancelKeyboardNudge: clearKeyboardNudge,
})
</script>

<template>
  <section class="preview-stage">
    <header class="preview-head">
      <div>
        <h2>时间线预览</h2>
        <p>多轨合成 · 实时预览画面、文字、转场与关键帧</p>
      </div>
      <span class="preview-badge">
        <el-icon>
          <VideoPause v-if="isPlaying" />
          <VideoPlay v-else />
        </el-icon>
        {{ isPlaying ? '播放中' : '已暂停' }}
        · {{ formatTimecode(playheadMs, fps) }}
      </span>
    </header>

    <div ref="stageRef" class="video-stage">
      <div class="preview-frame-host" :style="frameStyle">
      <div
        ref="frameRef"
        class="preview-frame"
        :style="[frameInnerStyle, { cursor: frameCursor }]"
        @pointerdown="handleFramePointerDown"
        @pointermove="handleFramePointerMove"
        @pointerleave="frameCursor = 'default'"
        @click="handleFrameClick"
        @contextmenu.stop.prevent="openPreviewMenu"
      >
        <svg class="preview-filter-defs" aria-hidden="true">
          <defs>
            <filter
              v-for="definition in filterDefinitions"
              :id="definition.filterId"
              :key="definition.filterId"
              color-interpolation-filters="sRGB"
              x="0"
              y="0"
              width="100%"
              height="100%"
            >
              <template
                v-for="primitive in definition.svgPrimitives"
                :key="primitive.id"
              >
                <feColorMatrix
                  v-if="primitive.kind === 'matrix'"
                  type="matrix"
                  :values="primitive.matrix"
                />
                <feComponentTransfer v-else-if="primitive.kind === 'curves'">
                  <feFuncR
                    type="table"
                    :tableValues="primitive.curveR ?? '0 1'"
                  />
                  <feFuncG
                    type="table"
                    :tableValues="primitive.curveG ?? '0 1'"
                  />
                  <feFuncB
                    type="table"
                    :tableValues="primitive.curveB ?? '0 1'"
                  />
                </feComponentTransfer>
                <feGaussianBlur
                  v-else-if="primitive.kind === 'blur'"
                  :stdDeviation="primitive.radius"
                />
                <feConvolveMatrix
                  v-else-if="primitive.kind === 'convolve'"
                  order="3"
                  :kernelMatrix="primitive.kernel"
                  preserveAlpha="true"
                />
              </template>
            </filter>
          </defs>
        </svg>

        <div
          v-for="(slot, index) in videoSlots"
          v-show="slot.visible"
          :key="`video-slot-${slot.id}`"
          class="video-layer"
          :style="slotLayerStyle(slot)"
        >
          <div
            class="video-transform"
            :style="[slotDisplayTransformStyle(slot), slotFilterStyle(slot)]"
          >
            <template v-if="slotIsImage(slot)">
              <LutImageCanvas
                v-if="planForItem(slot.itemId)?.hasLut"
                :src="slot.src"
                :ops="planForItem(slot.itemId)?.colorOps ?? []"
                :project-id="projectId"
                class="video-element"
              />
              <img
                v-else
                :src="slot.src"
                class="video-element"
                alt=""
                draggable="false"
              />
            </template>
            <template v-else>
              <video
                :ref="(el) => bindVideoElement(index, el)"
                class="video-element"
                muted
                playsinline
                preload="auto"
                @loadedmetadata="handleVideoMetadata(index)"
                @canplay="handleVideoCanPlay(index)"
                @error="handleVideoError(index)"
              ></video>
              <LutVideoCanvas
                v-if="planForItem(slot.itemId)?.hasLut"
                :video="videoElements[index] ?? null"
                :ops="planForItem(slot.itemId)?.colorOps ?? []"
                :project-id="projectId"
                :active="slot.visible"
              />
            </template>
          </div>
        </div>

        <template v-for="layer in overlayLayers" :key="layer.key">
          <LutImageCanvas
            v-if="layer.lutOps && layer.lutOps.length"
            :src="layer.src"
            :ops="layer.lutOps"
            :project-id="projectId"
            class="overlay-layer"
            :style="{ zIndex: layer.zIndex, ...layer.style }"
          />
          <img
            v-else
            :src="layer.src"
            class="overlay-layer"
            :style="{ zIndex: layer.zIndex, ...layer.style }"
            alt=""
            draggable="false"
          />
        </template>

        <div v-if="loadingFrame && !timelineEmpty && !proxyBlocked" class="frame-hint">正在加载画面…</div>

        <div v-else-if="mediaUnavailable && activeItem" class="frame-hint">
          当前画面素材离线，播放会跳过画面。
        </div>

        <div
          v-if="activeProxyState !== 'none' && activeProxyState !== 'ready'"
          class="proxy-status"
          :class="`proxy-status--${activeProxyState}`"
          role="status"
        >
          <template
            v-if="activeProxyState === 'pending' || activeProxyState === 'loading'"
          >
            <span class="proxy-status__spinner" aria-hidden="true"></span>
            <strong class="proxy-status__title">{{ proxyMessage }}</strong>
            <template v-if="proxyProgress !== null">
              <span class="proxy-status__detail">已完成 {{ proxyProgress }}%</span>
              <el-progress
                :percentage="proxyProgress"
                :show-text="false"
                :stroke-width="4"
              />
            </template>
          </template>
          <template v-else>
            <strong class="proxy-status__title">预览暂时不可用</strong>
            <span class="proxy-status__detail">{{ proxyMessage }}</span>
            <el-button
              size="small"
              type="primary"
              :loading="proxyRetrying"
              @click.stop="handleProxyRetry"
            >
              重试
            </el-button>
          </template>
        </div>

        <div v-if="timelineEmpty" class="frame-empty">
          <span class="empty-icon">
            <el-icon :size="22"><VideoPlay /></el-icon>
          </span>
          <h3>时间线还是空的</h3>
          <p>从左侧素材池把视频拖到任意视频轨，或用“加入时间线”。</p>
        </div>

        <div
          v-for="layer in textLayers"
          :key="layer.key"
          class="text-overlay"
          :data-item-id="layer.itemId"
          :style="{ zIndex: layer.zIndex, ...layer.style }"
        >
          {{ layer.content }}
        </div>

        <button
          v-if="!isPlaying && canPlay && !proxyBlocked && !timelineEmpty && previewCandidates.length === 0"
          type="button"
          class="frame-play"
          aria-label="播放时间线"
          @pointerdown.stop
          @click.stop="handleFramePlayClick"
        >
          <el-icon :size="22"><VideoPlay /></el-icon>
        </button>

        <div v-if="playbackError" class="playback-error">{{ playbackError }}</div>
      </div>

      <PreviewInteractionLayer
        :offset-x="frameChrome.left"
        :offset-y="frameChrome.top"
        :width="frameChrome.width"
        :height="frameChrome.height"
        :box="visibleInteractionBox"
        :editable="canManipulateSelected"
        :committing="isTransformCommitting"
        :hint="interactionHint"
        :guides="interactionGuides"
        @handle-pointerdown="handleHandlePointerDown"
      />
      </div>
    </div>

    <div class="transport">
      <button
        type="button"
        class="transport-play"
        :disabled="!canPlay || proxyBlocked || editing.recordingLocked"
        :aria-label="isPlaying ? '暂停' : '播放'"
        :title="isPlaying ? '暂停（空格）' : '播放（空格）'"
        @click="handleTransportToggle"
      >
        <el-icon :size="16">
          <VideoPause v-if="isPlaying" />
          <VideoPlay v-else />
        </el-icon>
      </button>

      <span class="transport-time">
        {{ formatTimecode(playheadMs, fps) }}
        <em>/ {{ formatTimecode(duration, fps) }}</em>
      </span>

      <input
        class="transport-scrub"
        type="range"
        min="0"
        :max="Math.max(1, duration)"
        step="1"
        :value="playheadMs"
        :disabled="!canPlay || editing.recordingLocked"
        :style="{ '--progress': `${progressPercent}%` }"
        aria-label="播放进度"
        @pointerdown="beginScrub"
        @input="handleScrubInput"
        @pointerup="endScrub"
        @pointercancel="endScrub"
        @change="endScrub"
      />

      <span class="transport-note">空格 播放/暂停</span>
    </div>

    <footer class="preview-foot">
      <span class="foot-name" :title="activeItemName(activeItem)">
        {{ activeItemName(activeItem) }}
      </span>
      <span v-if="timelineEmpty" class="foot-empty">时间线为空</span>
      <span class="foot-note">多轨合成 · 连续播放</span>
    </footer>

    <EditorContextMenu
      :visible="menuVisible"
      :x="menuX"
      :y="menuY"
      :items="menuItems"
      @select="handleMenuSelect"
      @close="closeMenu"
    />
  </section>
</template>

<style scoped>
.preview-stage {
  display: flex;
  flex-direction: column;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: 16px;
  background: #ffffff;
}

.preview-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 11px 14px;
  border-bottom: 1px solid var(--line);
}

.preview-head h2 {
  font-family: var(--font-display);
  font-size: 15px;
  font-weight: 700;
}

.preview-head p {
  margin-top: 1px;
  color: var(--faint);
  font-size: 10px;
}

.preview-badge {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 8px;
  border-radius: 999px;
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 9px;
  white-space: nowrap;
  background: var(--surface-soft);
}

.video-stage {
  display: flex;
  height: clamp(260px, 52vh, 620px);
  align-items: center;
  justify-content: center;
  padding: 10px;
  background: #121815;
}

.preview-frame-host {
  position: relative;
  z-index: 1;
  flex: 0 0 auto;
  max-width: 100%;
  max-height: 100%;
}

.preview-frame {
  position: relative;
  width: 100%;
  height: 100%;
  overflow: hidden;
  background: #0c110f;
  cursor: default;
  isolation: isolate;
  touch-action: none;
}

.preview-filter-defs {
  position: absolute;
  width: 0;
  height: 0;
  overflow: hidden;
  pointer-events: none;
}

.video-layer {
  position: absolute;
  inset: 0;
  pointer-events: none;
}

.video-transform {
  position: absolute;
  inset: 0;
}

.video-element {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: contain;
}

.frame-hint {
  position: absolute;
  top: 50%;
  left: 50%;
  z-index: 3;
  padding: 5px 10px;
  border-radius: 999px;
  color: #c8d4ce;
  font-size: 10px;
  white-space: nowrap;
  background: rgba(18, 24, 21, 0.72);
  transform: translate(-50%, -50%);
}

.frame-hint--top {
  top: 12px;
  transform: translateX(-50%);
}

.frame-empty {
  position: absolute;
  inset: 0;
  z-index: 2;
  display: flex;
  align-items: center;
  flex-direction: column;
  justify-content: center;
  padding: 24px;
  text-align: center;
}

.frame-empty .empty-icon {
  display: grid;
  width: 46px;
  height: 46px;
  margin-bottom: 10px;
  place-items: center;
  border-radius: 50%;
  color: var(--ember);
  background: #ffffff;
}

.frame-empty h3 {
  color: #e4ece7;
  font-family: var(--font-display);
  font-size: 16px;
  font-weight: 700;
}

.frame-empty p {
  max-width: 280px;
  margin-top: 4px;
  color: #98a8a0;
  font-size: 11px;
  line-height: 1.6;
}

.frame-play {
  position: absolute;
  top: 50%;
  left: 50%;
  z-index: 3;
  display: grid;
  width: 56px;
  height: 56px;
  padding: 0;
  border: 0;
  border-radius: 50%;
  opacity: 0;
  place-items: center;
  color: #1d2522;
  cursor: pointer;
  background: rgba(233, 169, 78, 0.94);
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.32);
  pointer-events: none;
  transform: translate(-50%, -50%);
  transition:
    opacity 140ms ease,
    transform 140ms ease,
    background 140ms ease;
}

.preview-frame:hover .frame-play {
  opacity: 1;
  pointer-events: auto;
}

.frame-play:hover {
  background: var(--butter);
  transform: translate(-50%, -50%) scale(1.05);
}

.overlay-layer {
  max-width: none;
  user-select: none;
  pointer-events: none;
}

.text-overlay {
  position: absolute;
  pointer-events: none;
}

.playback-error {
  position: absolute;
  right: 12px;
  bottom: 12px;
  left: 12px;
  z-index: 5;
  padding: 7px 10px;
  border-radius: 9px;
  color: #b55f54;
  font-size: 10px;
  text-align: center;
  background: #fdf4f2;
}

.transport {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 14px;
  border-top: 1px solid var(--line);
  background: #fbfcfa;
}

.transport-play {
  display: grid;
  width: 30px;
  height: 30px;
  flex: 0 0 auto;
  padding: 0;
  border: 1px solid #d8e4dc;
  border-radius: 50%;
  place-items: center;
  color: var(--ember-bright);
  cursor: pointer;
  background: #ffffff;
  transition: background 140ms ease, border-color 140ms ease;
}

.transport-play:hover:not(:disabled) {
  border-color: var(--ember);
  background: var(--ember-soft);
}

.transport-play:disabled {
  color: var(--faint);
  cursor: not-allowed;
}

.transport-time {
  flex: 0 0 auto;
  color: var(--text-soft);
  font-family: var(--font-mono);
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.02em;
}

.transport-time em {
  margin-left: 3px;
  color: var(--faint);
  font-style: normal;
  font-weight: 400;
}

.transport-scrub {
  display: block;
  width: 100%;
  min-width: 0;
  height: 4px;
  margin: 0;
  border-radius: 999px;
  outline: none;
  cursor: pointer;
  background: linear-gradient(
    to right,
    var(--ember) 0,
    var(--ember) var(--progress, 0%),
    #dfe8e2 var(--progress, 0%),
    #dfe8e2 100%
  );
  appearance: none;
}

.transport-scrub::-webkit-slider-thumb {
  width: 12px;
  height: 12px;
  border: 2px solid #ffffff;
  border-radius: 50%;
  background: var(--ember);
  box-shadow: 0 1px 4px rgba(38, 50, 45, 0.28);
  appearance: none;
}

.transport-scrub::-moz-range-thumb {
  width: 12px;
  height: 12px;
  border: 2px solid #ffffff;
  border-radius: 50%;
  background: var(--ember);
  box-shadow: 0 1px 4px rgba(38, 50, 45, 0.28);
}

.transport-scrub:disabled {
  cursor: not-allowed;
  opacity: 0.55;
}

.transport-note {
  flex: 0 0 auto;
  color: var(--faint);
  font-size: 9px;
  white-space: nowrap;
}

.preview-foot {
  display: flex;
  min-height: 34px;
  align-items: center;
  gap: 10px;
  padding: 7px 14px;
  border-top: 1px solid var(--line);
  color: var(--muted);
  font-size: 10px;
}

.foot-name {
  max-width: 60%;
  overflow: hidden;
  color: var(--text-soft);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.foot-empty {
  color: var(--faint);
}

.foot-note {
  margin-left: auto;
  color: var(--faint);
  font-size: 9px;
}

@media (max-width: 760px) {
  .transport-note {
    display: none;
  }
}
/* ===== Gether Bold UI 皮肤层（追加，靠后覆盖） ===== */
.preview-stage {
  --line: var(--bold-ink, #0a0a0a);
  --panel: var(--bold-panel, #fffdf4);
  --surface-soft: var(--bold-paper, #f3f0e4);
  --text: var(--bold-ink, #0a0a0a);
  --muted: var(--bold-muted, #5f5f57);
  --faint: #8a877b;
  --ember: var(--bold-ink, #0a0a0a);
  --font-display: var(--bold-display, "Unbounded", sans-serif);
  --font-mono: var(--bold-mono, "Courier New", monospace);
}

.preview-head {
  padding-bottom: 8px;
  border-bottom: 2px solid var(--bold-ink, #0a0a0a);
}

.preview-head h2,
.preview-head h3 {
  margin: 0;
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-display, sans-serif);
  font-size: 14px;
  font-weight: 900;
  letter-spacing: -0.02em;
}

.preview-badge {
  padding: 1px 6px;
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.1em;
  text-transform: uppercase;
}

/* 画面区：黑场 */
.video-stage,
.preview-frame {
  background: var(--bold-ink, #0a0a0a);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.frame-hint,
.frame-empty {
  color: var(--bold-acid-text, #b3c4ff);
  font-family: var(--bold-mono, monospace);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.1em;
  text-transform: uppercase;
}

.frame-play {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border: 2px solid var(--bold-paper, #f3f0e4);
}

.playback-error {
  color: #fff;
  background: var(--bold-red, #ff3b30);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-size: 11px;
  font-weight: 700;
}

/* 走带：墨黑条 */
.transport {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 10px;
  color: var(--bold-paper, #f3f0e4);
  background: var(--bold-ink, #0a0a0a);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.transport-play {
  display: grid;
  width: 30px;
  height: 30px;
  place-items: center;
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border: 2px solid var(--bold-paper, #f3f0e4);
  cursor: pointer;
}

.transport-play:disabled {
  color: #6f6d64;
  background: #3a3a34;
  border-color: #6f6d64;
  cursor: not-allowed;
}

.transport-time,
.transport-note {
  color: var(--bold-paper, #f3f0e4);
  font-family: var(--bold-mono, monospace);
  font-size: 10px;
  font-weight: 800;
  letter-spacing: 0.08em;
}

.transport-note {
  color: #b3b0a4;
  font-size: 9px;
}

.transport-scrub {
  flex: 1 1 auto;
  height: 8px;
  appearance: none;
  background: #3a3a34;
  border: 2px solid var(--bold-paper, #f3f0e4);
  cursor: pointer;
}

.transport-scrub::-webkit-slider-thumb {
  width: 12px;
  height: 18px;
  appearance: none;
  background: var(--bold-acid, #6f8cff);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.transport-scrub::-moz-range-thumb {
  width: 12px;
  height: 18px;
  background: var(--bold-acid, #6f8cff);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.transport-scrub:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

/* 底部信息 */
.preview-foot {
  align-items: center;
  gap: 10px;
  padding-top: 8px;
  border-top: 2px solid var(--bold-ink, #0a0a0a);
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.foot-name {
  color: var(--bold-ink, #0a0a0a);
  font-weight: 800;
}

.foot-empty,
.foot-note {
  color: var(--bold-muted, #5f5f57);
}

/* 文字叠加层保持原样，只统一内边距与描边视觉 */
.text-overlay {
  --overlay-outline: 0;
}

/* 预览代理生成中 / 失败占位 */
.proxy-status {
  position: absolute;
  inset: 0;
  z-index: 1500;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  padding: 24px;
  color: #f3f0e4;
  text-align: center;
  background: rgba(10, 10, 10, 0.86);
}

.proxy-status__title {
  color: #f3f0e4;
  font-family: var(--bold-body, sans-serif);
  font-size: 14px;
  font-weight: 800;
}

.proxy-status__detail {
  color: #b3c4ff;
  font-family: var(--bold-mono, monospace);
  font-size: 11px;
  line-height: 1.5;
  word-break: break-word;
}

.proxy-status :deep(.el-progress) {
  width: min(240px, 70%);
}

.proxy-status__spinner {
  width: 22px;
  height: 22px;
  border: 2px solid rgba(255, 255, 255, 0.25);
  border-top-color: #6f8cff;
  border-radius: 50%;
  animation: proxy-stage-spin 0.9s linear infinite;
}

@keyframes proxy-stage-spin {
  to {
    transform: rotate(360deg);
  }
}
</style>