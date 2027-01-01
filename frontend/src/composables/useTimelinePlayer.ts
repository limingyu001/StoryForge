import { nextTick, onBeforeUnmount, onMounted, reactive, ref, watch, type CSSProperties } from 'vue'

import { getMediaContentUrl } from '@/api/projects'
import {
  isClipItem,
  type EditingAsset,
  type EditingClipItem,
  type EditingItem,
  type EditingSequence,
  type EditingTrack,
  type EditingTransition,
  type TransitionCatalogEntry,
} from '@/types/editing'
import { audioTimeGain } from '@/utils/audioEnvelope'
import { evaluateTransform, type EvaluatedTransform } from '@/utils/keyframes'
import {
  curveProgress,
  playbackRateFactor,
  speedAt,
} from '@/utils/speedCurve'
import { VIDEO_TRANSFORM_ORIGIN } from '@/utils/previewGeometry'
import { transitionVisual, transitionWindow } from '@/utils/transitionPreview'

const VIDEO_SLOT_MIN = 4
const VIDEO_SLOT_MAX = 12
const PLAYHEAD_EMIT_INTERVAL_MS = 30
const MEDIA_DRIFT_SECONDS = 0.22
const AUDIO_DRIFT_SECONDS = 0.3
const PRELOAD_WINDOW_MS = 6000
const SLOT_GRACE_MS = 1500

const RENDERER_KIND: Record<string, string> = {
  cross_dissolve: 'dissolve',
  slide: 'slide',
  wipe: 'wipe',
  zoom_dissolve: 'zoom_dissolve',
  audio_crossfade: 'audio_crossfade',
}

export interface TimelinePlayerOptions {
  projectId: () => string
  sequence: () => EditingSequence | null
  assetsById: () => Record<string, EditingAsset>
  /** 解析时间线素材的预览地址；预览舞台用它接入代理 URL。 */
  mediaUrl?: (asset: EditingAsset) => string
  /** 响应式版本号；变化时刷新现有视频/音频槽位源（如代理就绪或 revision 变更）。 */
  sourceVersion?: () => string | number
  transitionCatalog?: () => TransitionCatalogEntry[]
  playheadMs: () => number
  frameScale?: () => number
  /** Transient direct-manipulation values keyed by item id; never persisted. */
  transformOverride?: (itemId: string) => Pick<
    EvaluatedTransform,
    'x' | 'y' | 'scale' | 'rotation'
  > | null
  projectWidth?: () => number
  onPlayhead: (ms: number) => void
  onError?: (message: string) => void
}

export interface VideoSlotState {
  id: number
  itemId: string | null
  assetId: string | null
  src: string
  ready: boolean
  seekSeconds: number | null
  desiredSeconds: number
  error: string
  visible: boolean
  zIndex: number
  transitionStyle: CSSProperties
  transformStyle: CSSProperties
  blendMode: string
  wantPlaying: boolean
  frozen: boolean
  speed: number
  lastUsedMs: number
}

interface AudioSlotState {
  element: HTMLAudioElement
  itemId: string | null
  assetId: string | null
  src: string
  seekSeconds: number | null
  gain: number
  lastUsedMs: number
}

interface VideoLayerDescriptor {
  item: EditingClipItem
  track: EditingTrack
  localMs: number
  sourceSeconds: number
  frozen: boolean
  zIndex: number
  transitionStyle: CSSProperties
  transformStyle: CSSProperties
  blendMode: string
}

interface AudioLayerDescriptor {
  item: EditingClipItem
  gain: number
  sourceSeconds: number
}

interface SourcePosition {
  seconds: number
  frozen: boolean
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value))
}

function setPlaybackRate(element: HTMLMediaElement, speed: number): void {
  const rate = clamp(speed, 0.25, 4)
  if (Math.abs(element.playbackRate - rate) < 0.001) return
  try {
    element.playbackRate = rate
  } catch {
    // Some browsers reject rates outside their supported range; the drift
    // correction loop keeps the media close enough to the master clock.
  }
}

function effectNumber(
  item: EditingClipItem,
  type: string,
  param: string,
  fallback: number,
): number {
  for (const effect of item.effects) {
    if (!effect.enabled || effect.type !== type) continue
    const value = effect.params[param]?.value
    if (typeof value === 'number' && Number.isFinite(value)) return value
  }
  return fallback
}

function audioVolume(item: EditingClipItem): number {
  const gainDb = effectNumber(item, 'audio_gain', 'gain_db', 0)
  return clamp(Math.pow(10, gainDb / 20), 0, 1)
}

function videoEffectOpacity(item: EditingClipItem): number {
  return clamp(effectNumber(item, 'opacity', 'opacity', 1), 0, 1)
}

function transitionRendererKind(
  type: string,
  catalog: TransitionCatalogEntry[],
): string {
  return (
    catalog.find((entry) => entry.type === type)?.renderer?.kind ??
    RENDERER_KIND[type] ??
    type
  )
}

function transitionCurveGain(
  curve: string,
  progress: number,
  incoming: boolean,
): number {
  const p = clamp(progress, 0, 1)
  if (curve === 'equal_power') {
    return incoming ? Math.sqrt(p) : Math.sqrt(1 - p)
  }
  return incoming ? p : 1 - p
}

export function useTimelinePlayer(options: TimelinePlayerOptions) {
  const isPlaying = ref(false)
  const loadingFrame = ref(false)
  const mounted = ref(false)
  const videoSlots = reactive<VideoSlotState[]>(
    Array.from({ length: VIDEO_SLOT_MIN }, (_, index) => ({
      id: index,
      itemId: null,
      assetId: null,
      src: '',
      ready: false,
      seekSeconds: null,
      desiredSeconds: 0,
      error: '',
      visible: false,
      zIndex: 0,
      transitionStyle: {},
      transformStyle: {},
      blendMode: 'normal',
      wantPlaying: false,
      frozen: false,
      speed: 1,
      lastUsedMs: 0,
    })),
  )
  const videoElements: Array<HTMLVideoElement | null> = Array.from(
    { length: VIDEO_SLOT_MIN },
    () => null,
  )
  const audioSlots = new Map<string, AudioSlotState>()

  let activeItems: EditingClipItem[] = []
  let frameHandle = 0
  let clockBaseMs = 0
  let clockBasePerf = 0
  let lastEmittedMs = 0
  let slotSequence = VIDEO_SLOT_MIN
  let monitorMuted = false

  const sequence = (): EditingSequence | null => options.sequence()
  const durationMs = (): number => Math.max(0, sequence()?.duration_ms ?? 0)

  interface SequenceIndex {
    videoTracks: EditingTrack[]
    audioTracks: EditingTrack[]
    transitionsByTrack: Map<string, EditingTransition[]>
    itemsById: Map<string, EditingItem>
    trackItemIds: Map<string, Set<string>>
    positionsById: Map<string, number>
  }

  let indexedSequence: EditingSequence | null = null
  let sequenceIndexCache: SequenceIndex | null = null

  /**
   * The store replaces the sequence object on every edit, so a reference
   * check is enough to keep this index fresh. During playback the object is
   * stable, which removes per-frame filter/sort/scan work.
   */
  function sequenceIndex(): SequenceIndex {
    const current = sequence()
    if (current !== indexedSequence || sequenceIndexCache === null) {
      indexedSequence = current
      const tracks = current?.tracks ?? []
      const itemsById = new Map<string, EditingItem>()
      const trackItemIds = new Map<string, Set<string>>()
      const positionsById = new Map<string, number>()
      for (const track of tracks) {
        const ids = new Set<string>()
        track.items.forEach((item, index) => {
          itemsById.set(item.id, item)
          positionsById.set(item.id, index)
          ids.add(item.id)
        })
        trackItemIds.set(track.id, ids)
      }
      const transitionsByTrack = new Map<string, EditingTransition[]>()
      for (const transition of current?.transitions ?? []) {
        const list = transitionsByTrack.get(transition.track_id) ?? []
        list.push(transition)
        transitionsByTrack.set(transition.track_id, list)
      }
      sequenceIndexCache = {
        videoTracks: tracks
          .filter((track) => track.type === 'video' && !track.state.hidden)
          .sort((a, b) => a.index - b.index),
        audioTracks: tracks
          .filter((track) => track.type === 'audio' && !track.state.muted)
          .sort((a, b) => a.index - b.index),
        transitionsByTrack,
        itemsById,
        trackItemIds,
        positionsById,
      }
    }
    return sequenceIndexCache
  }

  function videoTracks(): EditingTrack[] {
    return sequenceIndex().videoTracks
  }

  function audioTracks(): EditingTrack[] {
    return sequenceIndex().audioTracks
  }

  function clipAt(track: EditingTrack, timeMs: number): EditingClipItem | null {
    // Track items are sorted by timeline_start_ms and never overlap on a
    // valid track, so the last start <= time is the only possible hit.
    const items = track.items
    let low = 0
    let high = items.length - 1
    let found = -1
    while (low <= high) {
      const middle = (low + high) >> 1
      if (items[middle].timeline_start_ms <= timeMs) {
        found = middle
        low = middle + 1
      } else {
        high = middle - 1
      }
    }
    if (found < 0) return null
    const item = items[found]
    if (
      isClipItem(item) &&
      item.enabled &&
      timeMs < item.timeline_end_ms
    ) {
      return item
    }
    return null
  }

  function nextClip(track: EditingTrack, item: EditingClipItem): EditingClipItem | null {
    const index = sequenceIndex().positionsById.get(item.id)
    if (index === undefined) return null
    for (let cursor = index + 1; cursor < track.items.length; cursor += 1) {
      const candidate = track.items[cursor]
      if (isClipItem(candidate) && candidate.enabled) return candidate
    }
    return null
  }

  function mediaUrlFor(item: EditingClipItem): string {
    const asset = options.assetsById()[item.source.asset_id]
    if (!asset?.media_id) return ''
    if (options.mediaUrl) return options.mediaUrl(asset)
    return getMediaContentUrl(options.projectId(), asset.media_id)
  }

  function sourcePosition(item: EditingClipItem, timeMs: number): SourcePosition {
    const speed = item.speed > 0 ? item.speed : 1
    const localMs = timeMs - item.timeline_start_ms
    const duration = Math.max(1, item.duration_ms)
    let desiredMs: number
    if (item.speed_curve) {
      if (localMs < 0) {
        desiredMs =
          item.source.in_ms +
          localMs * speed * speedAt(item.speed_curve, 0)
      } else if (localMs > duration) {
        desiredMs =
          item.source.out_ms +
          (localMs - duration) * speed * speedAt(item.speed_curve, 1)
      } else {
        const progress = curveProgress(item.speed_curve, localMs / duration)
        desiredMs =
          item.source.in_ms +
          (item.source.out_ms - item.source.in_ms) * progress
      }
    } else {
      desiredMs = item.source.in_ms + localMs * speed
    }
    let frozen = false
    if (desiredMs < 0) {
      desiredMs = 0
      frozen = true
    }
    const asset = options.assetsById()[item.source.asset_id]
    const assetDuration = asset?.duration_ms ?? null
    if (assetDuration !== null) {
      const upper = Math.max(0, assetDuration - 20)
      if (desiredMs > upper) {
        desiredMs = upper
        frozen = true
      }
    }
    return { seconds: desiredMs / 1000, frozen }
  }

  function itemPlaybackRate(item: EditingClipItem, timeMs: number): number {
    const speed = item.speed > 0 ? item.speed : 1
    const duration = Math.max(1, item.duration_ms)
    const progress = clamp(
      (timeMs - item.timeline_start_ms) / duration,
      0,
      1,
    )
    return clamp(speed * playbackRateFactor(item.speed_curve, progress), 0.25, 4)
  }

  function itemTransformStyle(item: EditingClipItem, localMs: number): CSSProperties {
    const evaluated = evaluateTransform(item.transform, localMs)
    const override = options.transformOverride?.(item.id)
    const values = override ? { ...evaluated, ...override } : evaluated
    const scaleFactor = options.frameScale?.() ?? 1
    const opacity = clamp(values.opacity * videoEffectOpacity(item), 0, 1)
    return {
      opacity: String(opacity),
      transform: `translate(${values.x * scaleFactor}px, ${values.y * scaleFactor}px) rotate(${values.rotation}deg) scale(${values.scale})`,
      transformOrigin: VIDEO_TRANSFORM_ORIGIN,
      willChange: 'transform, opacity',
    }
  }

  function activeTransition(
    track: EditingTrack,
    timeMs: number,
  ): {
    transition: EditingTransition
    fromItem: EditingClipItem
    toItem: EditingClipItem
    progress: number
  } | null {
    const index = sequenceIndex()
    const trackIds = index.trackItemIds.get(track.id)
    for (const transition of index.transitionsByTrack.get(track.id) ?? []) {
      if (
        !trackIds?.has(transition.from_item_id) ||
        !trackIds.has(transition.to_item_id)
      ) {
        continue
      }
      const fromItem = index.itemsById.get(transition.from_item_id)
      const toItem = index.itemsById.get(transition.to_item_id)
      if (!isClipItem(fromItem) || !isClipItem(toItem)) continue
      const window = transitionWindow(
        transition,
        fromItem.timeline_end_ms,
        toItem.timeline_start_ms,
        timeMs,
      )
      if (!window) continue
      return {
        transition,
        fromItem,
        toItem,
        progress: window.progress,
      }
    }
    return null
  }

  function trackVideoLayers(track: EditingTrack, timeMs: number): VideoLayerDescriptor[] {
    const transition = activeTransition(track, timeMs)
    if (transition) {
      const kind = transitionRendererKind(
        transition.transition.type,
        options.transitionCatalog?.() ?? [],
      )
      const visual = transitionVisual(
        kind,
        transition.progress,
        transition.transition.params ?? {},
        options.projectWidth?.() ?? 1920,
      )
      const baseZ = 10 + track.index * 4
      const fromLocal = timeMs - transition.fromItem.timeline_start_ms
      const toLocal = timeMs - transition.toItem.timeline_start_ms
      const fromPosition = sourcePosition(transition.fromItem, timeMs)
      const toPosition = sourcePosition(transition.toItem, timeMs)
      return [
        {
          item: transition.fromItem,
          track,
          localMs: fromLocal,
          sourceSeconds: fromPosition.seconds,
          frozen: fromPosition.frozen,
          zIndex: baseZ,
          transitionStyle: visual.outgoing,
          transformStyle: itemTransformStyle(transition.fromItem, fromLocal),
          blendMode: transition.fromItem.blend_mode || 'normal',
        },
        {
          item: transition.toItem,
          track,
          localMs: toLocal,
          sourceSeconds: toPosition.seconds,
          frozen: toPosition.frozen,
          zIndex: baseZ + 1,
          transitionStyle: visual.incoming,
          transformStyle: itemTransformStyle(transition.toItem, toLocal),
          blendMode: transition.toItem.blend_mode || 'normal',
        },
      ]
    }
    const item = clipAt(track, timeMs)
    if (!item) return []
    const position = sourcePosition(item, timeMs)
    return [
      {
        item,
        track,
        localMs: timeMs - item.timeline_start_ms,
        sourceSeconds: position.seconds,
        frozen: position.frozen,
        zIndex: 10 + track.index * 4,
        transitionStyle: {},
        transformStyle: itemTransformStyle(item, timeMs - item.timeline_start_ms),
        blendMode: item.blend_mode || 'normal',
      },
    ]
  }

  function preloadCandidates(timeMs: number): EditingClipItem[] {
    const candidates: EditingClipItem[] = []
    for (const track of videoTracks()) {
      const transition = activeTransition(track, timeMs)
      const current = transition?.toItem ?? clipAt(track, timeMs)
      if (!current) continue
      const next = nextClip(track, current)
      if (next && next.timeline_start_ms - timeMs <= PRELOAD_WINDOW_MS) {
        candidates.push(next)
      }
    }
    return candidates
  }

  function ensureSlotCapacity(): void {
    if (videoSlots.length >= VIDEO_SLOT_MAX) return
    const slot: VideoSlotState = {
      id: slotSequence,
      itemId: null,
      assetId: null,
      src: '',
      ready: false,
      seekSeconds: null,
      desiredSeconds: 0,
      error: '',
      visible: false,
      zIndex: 0,
      transitionStyle: {},
      transformStyle: {},
      blendMode: 'normal',
      wantPlaying: false,
      frozen: false,
      speed: 1,
      lastUsedMs: 0,
    }
    slotSequence += 1
    videoSlots.push(slot)
    videoElements.push(null)
  }

  function releaseSlot(index: number): void {
    const slot = videoSlots[index]
    const element = videoElements[index]
    if (element) {
      element.pause()
      element.removeAttribute('src')
      element.dataset.timelineSrc = ''
      element.load()
    }
    slot.itemId = null
    slot.assetId = null
    slot.src = ''
    slot.ready = false
    slot.seekSeconds = null
    slot.desiredSeconds = 0
    slot.visible = false
    slot.wantPlaying = false
    slot.frozen = false
    slot.speed = 1
    slot.transitionStyle = {}
    slot.transformStyle = {}
    slot.blendMode = 'normal'
  }

  function allocateSlot(itemId: string, timeMs: number): number {
    const existing = videoSlots.findIndex((slot) => slot.itemId === itemId)
    if (existing >= 0) return existing
    let free = videoSlots.findIndex((slot) => slot.itemId === null)
    if (free < 0 && videoSlots.length < VIDEO_SLOT_MAX) {
      ensureSlotCapacity()
      free = videoSlots.length - 1
    }
    if (free < 0) {
      free = videoSlots.findIndex(
        (slot) => !slot.visible && timeMs - slot.lastUsedMs > SLOT_GRACE_MS,
      )
    }
    if (free < 0) {
      free = videoSlots.findIndex((slot) => !slot.visible)
    }
    if (free < 0) return -1
    releaseSlot(free)
    return free
  }

  function isImageItem(item: EditingClipItem): boolean {
    return options.assetsById()[item.source.asset_id]?.type === 'image'
  }

  function applySlotSource(
    slot: VideoSlotState,
    index: number,
    item: EditingClipItem,
    desiredSeconds: number,
  ): void {
    const element = videoElements[index]
    const url = mediaUrlFor(item)
    slot.itemId = item.id
    slot.assetId = item.source.asset_id
    slot.desiredSeconds = desiredSeconds
    slot.error = ''
    if (!url) {
      slot.src = ''
      slot.ready = false
      if (element) {
        element.pause()
        element.removeAttribute('src')
      }
      return
    }
    // Still images are rendered by an <img> in the preview slot. Loading a
    // JPEG/PNG into a <video> element fails and never fires loadedmetadata.
    if (isImageItem(item)) {
      slot.src = url
      slot.ready = true
      slot.seekSeconds = null
      if (element) {
        element.pause()
        element.removeAttribute('src')
      }
      return
    }
    if (slot.src !== url) {
      slot.src = url
      slot.ready = false
      slot.seekSeconds = desiredSeconds
      if (element) {
        element.pause()
        element.dataset.timelineSrc = url
        element.src = url
        element.load()
      }
    }
  }

  function syncVideoElement(index: number, force: boolean): void {
    const slot = videoSlots[index]
    const element = videoElements[index]
    if (!element || !slot.ready) return
    if (slot.assetId && options.assetsById()[slot.assetId]?.type === 'image') return
    const desired = slot.seekSeconds ?? slot.desiredSeconds
    if (slot.seekSeconds !== null) {
      element.currentTime = clamp(
        desired,
        0,
        Math.max(0, (element.duration || desired) - 0.02),
      )
      slot.seekSeconds = null
    } else if (
      force ||
      Math.abs(element.currentTime - desired) > MEDIA_DRIFT_SECONDS
    ) {
      element.currentTime = clamp(
        desired,
        0,
        Math.max(0, (element.duration || desired) - 0.02),
      )
    }
    setPlaybackRate(element, slot.speed)
    if (slot.visible && slot.wantPlaying && !slot.frozen) {
      if (element.paused) {
        void element.play().catch(() => undefined)
      }
    } else if (!element.paused) {
      element.pause()
    }
  }

  function syncVideo(timeMs: number, force: boolean): void {
    const tracks = videoTracks()
    const descriptors: VideoLayerDescriptor[] = []
    for (const track of tracks) {
      descriptors.push(...trackVideoLayers(track, timeMs))
    }
    activeItems = descriptors.map((layer) => layer.item)
    const preloads = preloadCandidates(timeMs).filter(
      (item) => !descriptors.some((layer) => layer.item.id === item.id),
    )
    const keep = new Set<string>([
      ...descriptors.map((layer) => layer.item.id),
      ...preloads.map((item) => item.id),
    ])

    videoSlots.forEach((slot, index) => {
      if (
        slot.itemId &&
        !keep.has(slot.itemId) &&
        timeMs - slot.lastUsedMs > SLOT_GRACE_MS
      ) {
        releaseSlot(index)
      }
    })

    const used = new Set<number>()
    let loading = false
    for (const layer of descriptors) {
      const index = allocateSlot(layer.item.id, timeMs)
      if (index < 0) break
      used.add(index)
      const slot = videoSlots[index]
      slot.visible = true
      slot.zIndex = layer.zIndex
      slot.transitionStyle = layer.transitionStyle
      slot.transformStyle = layer.transformStyle
      slot.blendMode = layer.blendMode
      slot.frozen = layer.frozen
      slot.speed = itemPlaybackRate(layer.item, timeMs)
      slot.wantPlaying = isPlaying.value
      slot.lastUsedMs = timeMs
      applySlotSource(slot, index, layer.item, layer.sourceSeconds)
      syncVideoElement(index, force)
      if (!slot.ready && slot.src) loading = true
    }

    for (const item of preloads) {
      if (used.size >= VIDEO_SLOT_MAX) break
      const index = allocateSlot(item.id, timeMs)
      if (index < 0) continue
      if (used.has(index)) continue
      used.add(index)
      const slot = videoSlots[index]
      slot.visible = false
      slot.zIndex = 0
      slot.transitionStyle = {}
      slot.transformStyle = {}
      slot.blendMode = 'normal'
      slot.frozen = false
      slot.speed = 1
      slot.wantPlaying = false
      slot.lastUsedMs = timeMs
      applySlotSource(slot, index, item, item.source.in_ms / 1000)
      const element = videoElements[index]
      if (element && !element.paused) element.pause()
    }

    videoSlots.forEach((slot, index) => {
      if (used.has(index)) return
      slot.visible = false
      slot.wantPlaying = false
      const element = videoElements[index]
      if (element && !element.paused) element.pause()
    })
    loadingFrame.value = loading || (descriptors.length > 0 && used.size === 0)
  }

  // --- Audio ---------------------------------------------------------------

  function createAudioSlot(itemId: string): AudioSlotState {
    const element = new Audio()
    element.preload = 'auto'
    element.muted = monitorMuted
    const slot: AudioSlotState = {
      element,
      itemId,
      assetId: null,
      src: '',
      seekSeconds: null,
      gain: 1,
      lastUsedMs: 0,
    }
    element.addEventListener('loadedmetadata', () => {
      if (slot.seekSeconds === null) return
      element.currentTime = clamp(
        slot.seekSeconds,
        0,
        Math.max(0, element.duration - 0.02),
      )
      slot.seekSeconds = null
    })
    element.addEventListener('error', () => {
      if (slot.src) options.onError?.('音频轨加载失败，检查素材是否还在。')
    })
    return slot
  }

  function trackAudioLayers(track: EditingTrack, timeMs: number): AudioLayerDescriptor[] {
    const transition = activeTransition(track, timeMs)
    if (transition) {
      const curve = String(transition.transition.params?.curve ?? 'equal_power')
      return [
        {
          item: transition.fromItem,
          gain: transitionCurveGain(curve, transition.progress, false),
          sourceSeconds: sourcePosition(transition.fromItem, timeMs).seconds,
        },
        {
          item: transition.toItem,
          gain: transitionCurveGain(curve, transition.progress, true),
          sourceSeconds: sourcePosition(transition.toItem, timeMs).seconds,
        },
      ]
    }
    const item = clipAt(track, timeMs)
    if (!item) return []
    return [
      {
        item,
        gain: 1,
        sourceSeconds: sourcePosition(item, timeMs).seconds,
      },
    ]
  }

  function syncAudio(timeMs: number, force: boolean): void {
    const tracks = audioTracks()
    const anySolo = tracks.some((track) => track.state.solo)
    const descriptors: AudioLayerDescriptor[] = []
    for (const track of tracks) {
      if (anySolo && !track.state.solo) continue
      descriptors.push(
        ...trackAudioLayers(track, timeMs).filter(
          (entry) =>
            options.assetsById()[entry.item.source.asset_id]?.type !== 'image',
        ),
      )
    }
    const keep = new Set(descriptors.map((entry) => entry.item.id))
    for (const [itemId, slot] of audioSlots) {
      if (!keep.has(itemId) && timeMs - slot.lastUsedMs > SLOT_GRACE_MS) {
        slot.element.pause()
        slot.element.removeAttribute('src')
        audioSlots.delete(itemId)
      }
    }

    for (const descriptor of descriptors) {
      const { item } = descriptor
      let slot = audioSlots.get(item.id)
      if (!slot) {
        slot = createAudioSlot(item.id)
        audioSlots.set(item.id, slot)
      }
      slot.lastUsedMs = timeMs
      slot.gain = descriptor.gain * audioVolume(item) * audioTimeGain(item, timeMs)
      slot.assetId = item.source.asset_id
      setPlaybackRate(slot.element, itemPlaybackRate(item, timeMs))
      const url = mediaUrlFor(item)
      if (!url) {
        slot.element.pause()
        continue
      }
      if (slot.src !== url) {
        slot.src = url
        slot.seekSeconds = descriptor.sourceSeconds
        slot.element.src = url
        slot.element.load()
      } else if (slot.seekSeconds !== null) {
        slot.seekSeconds = descriptor.sourceSeconds
      }
      slot.element.volume = clamp(slot.gain, 0, 1)
      if (!isPlaying.value) {
        if (!slot.element.paused) slot.element.pause()
        if (
          slot.element.readyState >= 1 &&
          (force ||
            Math.abs(slot.element.currentTime - descriptor.sourceSeconds) >
              MEDIA_DRIFT_SECONDS)
        ) {
          slot.element.currentTime = descriptor.sourceSeconds
        }
        continue
      }
      if (
        slot.element.readyState >= 1 &&
        (force ||
          Math.abs(slot.element.currentTime - descriptor.sourceSeconds) >
            AUDIO_DRIFT_SECONDS)
      ) {
        slot.element.currentTime = descriptor.sourceSeconds
      }
      if (slot.element.paused) {
        void slot.element.play().catch(() => undefined)
      }
    }
  }

  function pauseMedia(): void {
    videoSlots.forEach((_slot, index) => {
      const element = videoElements[index]
      if (element && !element.paused) element.pause()
    })
    for (const slot of audioSlots.values()) {
      if (!slot.element.paused) slot.element.pause()
    }
  }

  function syncMedia(timeMs: number, force: boolean): void {
    syncVideo(timeMs, force)
    syncAudio(timeMs, force)
  }

  // --- Playhead clock ------------------------------------------------------

  function currentClockMs(): number {
    if (!isPlaying.value) return options.playheadMs()
    return clockBaseMs + (performance.now() - clockBasePerf)
  }

  function emitPlayhead(ms: number, force = false): void {
    const rounded = Math.max(0, Math.round(ms))
    if (!force && rounded - lastEmittedMs < PLAYHEAD_EMIT_INTERVAL_MS) return
    lastEmittedMs = rounded
    options.onPlayhead(rounded)
  }

  function loop(): void {
    if (!isPlaying.value) return
    const duration = durationMs()
    const timeMs = clockBaseMs + (performance.now() - clockBasePerf)
    if (timeMs >= duration) {
      syncMedia(duration, true)
      isPlaying.value = false
      frameHandle = 0
      emitPlayhead(duration, true)
      pauseMedia()
      return
    }
    emitPlayhead(timeMs)
    syncMedia(timeMs, false)
    frameHandle = requestAnimationFrame(loop)
  }

  function startClock(fromMs: number): void {
    clockBaseMs = fromMs
    clockBasePerf = performance.now()
    lastEmittedMs = fromMs
  }

  function play(): void {
    if (isPlaying.value) return
    const duration = durationMs()
    if (duration <= 0) return
    let fromMs = clamp(options.playheadMs(), 0, duration)
    if (fromMs >= duration - 1) {
      fromMs = 0
      options.onPlayhead(0)
    }
    isPlaying.value = true
    startClock(fromMs)
    syncMedia(fromMs, true)
    if (frameHandle) cancelAnimationFrame(frameHandle)
    frameHandle = requestAnimationFrame(loop)
  }

  function pause(): void {
    if (!isPlaying.value) return
    const exact = currentClockMs()
    isPlaying.value = false
    if (frameHandle) {
      cancelAnimationFrame(frameHandle)
      frameHandle = 0
    }
    emitPlayhead(exact, true)
    syncMedia(exact, true)
    pauseMedia()
  }

  function toggle(): void {
    if (isPlaying.value) pause()
    else play()
  }

  /** Exact playhead in milliseconds from the master clock (not the throttled store value). */
  function getPositionMs(): number {
    const duration = durationMs()
    const raw = currentClockMs()
    const bounded = duration > 0 ? clamp(raw, 0, duration) : Math.max(0, raw)
    return Math.max(0, Math.round(bounded))
  }

  /** Mute all audio slots (playback keeps running) and remember the state for new slots. */
  function setMonitorMuted(muted: boolean): void {
    monitorMuted = Boolean(muted)
    for (const slot of audioSlots.values()) {
      slot.element.muted = monitorMuted
    }
  }

  // --- Video refs ----------------------------------------------------------

  function setVideoEl(index: number, element: unknown): void {
    const el = element instanceof HTMLVideoElement ? element : null
    videoElements[index] = el
    const slot = videoSlots[index]
    if (!el) return
    el.muted = true
    if (slot.src && el.dataset.timelineSrc !== slot.src) {
      el.dataset.timelineSrc = slot.src
      el.src = slot.src
      el.load()
    }
  }

  function refreshLoadingState(): void {
    loadingFrame.value = videoSlots.some(
      (slot) => slot.visible && Boolean(slot.src) && !slot.ready,
    )
  }

  function handleVideoMetadata(index: number): void {
    const slot = videoSlots[index]
    const element = videoElements[index]
    if (!element || !slot.itemId || element.dataset.timelineSrc !== slot.src) return
    slot.ready = true
    if (slot.seekSeconds !== null) {
      element.currentTime = clamp(
        slot.seekSeconds,
        0,
        Math.max(0, (element.duration || slot.seekSeconds) - 0.02),
      )
      slot.seekSeconds = null
    }
    syncVideoElement(index, true)
    refreshLoadingState()
  }

  function handleVideoCanPlay(index: number): void {
    const slot = videoSlots[index]
    const element = videoElements[index]
    if (!element || !slot.itemId || element.dataset.timelineSrc !== slot.src) return
    slot.ready = true
    syncVideoElement(index, false)
    refreshLoadingState()
  }

  function handleVideoError(index: number): void {
    const slot = videoSlots[index]
    slot.error = '浏览器可能放不了这个视频，试试 MP4（H.264）格式吧。'
    options.onError?.(slot.error)
  }

  function activeVideoItem(): EditingClipItem | null {
    return activeItems.at(-1) ?? null
  }

  function resetPlayer(): void {
    isPlaying.value = false
    monitorMuted = false
    if (frameHandle) {
      cancelAnimationFrame(frameHandle)
      frameHandle = 0
    }
    videoSlots.forEach((_slot, index) => releaseSlot(index))
    for (const slot of audioSlots.values()) {
      slot.element.pause()
      slot.element.removeAttribute('src')
    }
    audioSlots.clear()
    activeItems = []
  }

  watch(
    () => options.playheadMs(),
    (value) => {
      if (isPlaying.value) {
        const expected = clockBaseMs + (performance.now() - clockBasePerf)
        if (Math.abs(value - expected) > 150) {
          startClock(value)
          syncMedia(value, true)
        }
        return
      }
      syncMedia(value, true)
    },
  )

  watch(
    () => options.sequence(),
    () => {
      syncMedia(options.playheadMs(), true)
    },
  )

  // 代理状态或 revision 变化后，重新解析素材源并让槽位加载新 URL。
  watch(
    () => (mounted.value ? (options.sourceVersion?.() ?? '') : ''),
    (version, previous) => {
      if (mounted.value && version !== previous) syncMedia(options.playheadMs(), true)
    },
  )

  // Video slots cache their CSS transform; a preview resize changes
  // frameScale without touching playheadMs or sequence. Guard the getter
  // until mount: PreviewStage defines frameScale after calling this composable.
  watch(
    () => (mounted.value ? (options.frameScale?.() ?? 1) : 0),
    () => {
      if (mounted.value) syncMedia(options.playheadMs(), true)
    },
  )

  watch(
    () => options.projectId(),
    () => {
      resetPlayer()
      void nextTick(() => syncMedia(options.playheadMs(), true))
    },
  )

  onMounted(() => {
    mounted.value = true
    void nextTick(() => {
      syncMedia(options.playheadMs(), true)
    })
  })

  onBeforeUnmount(() => {
    mounted.value = false
    isPlaying.value = false
    if (frameHandle) cancelAnimationFrame(frameHandle)
    frameHandle = 0
    pauseMedia()
  })

  return {
    isPlaying,
    loadingFrame,
    videoSlots,
    setVideoEl,
    handleVideoMetadata,
    handleVideoCanPlay,
    handleVideoError,
    activeVideoItem,
    durationMs,
    play,
    pause,
    toggle,
    getPositionMs,
    setMonitorMuted,
  }
}