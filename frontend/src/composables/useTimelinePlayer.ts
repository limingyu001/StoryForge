import { nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'

import { getMediaContentUrl } from '@/api/projects'
import {
  isClipItem,
  type EditingAsset,
  type EditingClipItem,
  type EditingItem,
  type EditingSequence,
  type EditingTrack,
} from '@/types/editing'

const VIDEO_SLOT_COUNT = 2
const AUDIO_SLOT_COUNT = 4
const PLAYHEAD_EMIT_INTERVAL_MS = 30
const MEDIA_DRIFT_SECONDS = 0.22
const PRELOAD_WINDOW_MS = 6000

export interface TimelinePlayerOptions {
  projectId: () => string
  sequence: () => EditingSequence | null
  assetsById: () => Record<string, EditingAsset>
  playheadMs: () => number
  onPlayhead: (ms: number) => void
  onError?: (message: string) => void
}

interface VideoSlotState {
  itemId: string | null
  assetId: string | null
  src: string
  ready: boolean
  seekSeconds: number | null
  error: string
}

interface AudioSlotState {
  element: HTMLAudioElement
  itemId: string | null
  assetId: string | null
  src: string
  seekSeconds: number | null
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value))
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

export function useTimelinePlayer(options: TimelinePlayerOptions) {
  const isPlaying = ref(false)
  const videoSlots = reactive<VideoSlotState[]>(
    Array.from({ length: VIDEO_SLOT_COUNT }, () => ({
      itemId: null,
      assetId: null,
      src: '',
      ready: false,
      seekSeconds: null,
      error: '',
    })),
  )
  const visibleVideoIndex = ref(-1)

  const videoElements: Array<HTMLVideoElement | null> = Array.from(
    { length: VIDEO_SLOT_COUNT },
    () => null,
  )
  const audioSlots: AudioSlotState[] = []

  let frameHandle = 0
  let clockBaseMs = 0
  let clockBasePerf = 0
  let lastEmittedMs = 0

  // --- Lookups -------------------------------------------------------------

  const videoTrack = (): EditingTrack | null =>
    options.sequence()?.tracks.find((track) => track.type === 'video') ?? null

  const audioTracks = (): EditingTrack[] =>
    options.sequence()?.tracks.filter((track) => track.type === 'audio') ?? []

  const durationMs = (): number => Math.max(0, options.sequence()?.duration_ms ?? 0)

  function itemById(itemId: string | null): EditingItem | null {
    if (!itemId) return null
    for (const track of options.sequence()?.tracks ?? []) {
      const found = track.items.find((item) => item.id === itemId)
      if (found) return found
    }
    return null
  }

  function clipAt(track: EditingTrack, timeMs: number): EditingClipItem | null {
    for (const item of track.items) {
      if (
        isClipItem(item) &&
        item.enabled &&
        timeMs >= item.timeline_start_ms &&
        timeMs < item.timeline_end_ms
      ) {
        return item
      }
    }
    return null
  }

  function activeVideoItem(): EditingClipItem | null {
    const track = videoTrack()
    if (!track || track.state.hidden) return null
    return clipAt(track, options.playheadMs())
  }

  function nextVideoItem(item: EditingClipItem): EditingClipItem | null {
    const track = videoTrack()
    if (!track) return null
    const index = track.items.findIndex((entry) => entry.id === item.id)
    if (index < 0) return null
    for (let cursor = index + 1; cursor < track.items.length; cursor += 1) {
      const candidate = track.items[cursor]
      if (isClipItem(candidate) && candidate.enabled) return candidate
    }
    return null
  }

  function sourceSeconds(item: EditingClipItem, timeMs: number): number {
    const speed = item.speed > 0 ? item.speed : 1
    const sourceMs =
      item.source.in_ms + (timeMs - item.timeline_start_ms) * speed
    return clamp(sourceMs, item.source.in_ms, item.source.out_ms) / 1000
  }

  function mediaUrlFor(item: EditingClipItem): string {
    const asset = options.assetsById()[item.source.asset_id]
    if (!asset?.media_id) return ''
    return getMediaContentUrl(options.projectId(), asset.media_id)
  }

  function audioVolume(item: EditingClipItem): number {
    const gainDb = effectNumber(item, 'audio_gain', 'gain_db', 0)
    return clamp(Math.pow(10, gainDb / 20), 0, 1)
  }

  function videoOpacity(item: EditingClipItem): number {
    return clamp(effectNumber(item, 'opacity', 'opacity', 1), 0, 1)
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

  // --- Video ---------------------------------------------------------------

  function setVideoEl(index: number, element: unknown): void {
    const el = element instanceof HTMLVideoElement ? element : null
    videoElements[index] = el
    const slot = videoSlots[index]
    if (el && slot.src && el.dataset.timelineSrc !== slot.src) {
      el.dataset.timelineSrc = slot.src
      el.src = slot.src
      el.load()
    }
  }

  function handleVideoMetadata(index: number): void {
    const slot = videoSlots[index]
    const el = videoElements[index]
    if (!el || !slot.itemId || el.dataset.timelineSrc !== slot.src) return
    const item = itemById(slot.itemId)
    if (!item || !isClipItem(item)) return
    const desired = sourceSeconds(item, options.playheadMs())
    el.currentTime = clamp(desired, 0, Math.max(0, (el.duration || desired) - 0.02))
    slot.seekSeconds = null
  }

  function handleVideoCanPlay(index: number): void {
    const slot = videoSlots[index]
    const el = videoElements[index]
    if (!slot.itemId || !el || el.dataset.timelineSrc !== slot.src) return
    slot.ready = true
    const item = itemById(slot.itemId)
    if (!item || !isClipItem(item)) return
    const active = activeVideoItem()
    if (active?.id !== item.id) return
    visibleVideoIndex.value = index
    if (isPlaying.value) void playVideoElement(index)
  }

  function handleVideoError(index: number): void {
    const slot = videoSlots[index]
    slot.error = '浏览器可能放不了这个视频，试试 MP4（H.264）格式吧。'
    options.onError?.(slot.error)
  }

  async function playVideoElement(index: number): Promise<void> {
    const el = videoElements[index]
    if (!el) return
    try {
      await el.play()
    } catch {
      // Autoplay rejection is transient; the next user gesture retries.
    }
  }

  function pauseOtherVideos(exceptIndex: number): void {
    videoSlots.forEach((_slot, index) => {
      if (index === exceptIndex) return
      const el = videoElements[index]
      if (el && !el.paused) el.pause()
    })
  }

  function canContinueSlot(index: number, item: EditingClipItem): boolean {
    const slot = videoSlots[index]
    const el = videoElements[index]
    if (!slot.assetId || slot.assetId !== item.source.asset_id) return false
    if (!el || el.readyState < 1) return false
    const desired = sourceSeconds(item, options.playheadMs())
    return Math.abs(el.currentTime - desired) < 0.5
  }

  function chooseVideoSlot(): number {
    const visible = visibleVideoIndex.value
    if (visible === 0) return 1
    if (visible === 1) return 0
    const free = videoSlots.findIndex((slot) => slot.itemId === null)
    return free >= 0 ? free : 0
  }

  function assignVideoSlot(
    index: number,
    item: EditingClipItem,
    timeMs: number,
    force: boolean,
  ): void {
    const slot = videoSlots[index]
    const el = videoElements[index]
    const url = mediaUrlFor(item)
    const desired = sourceSeconds(item, timeMs)

    slot.itemId = item.id
    slot.assetId = item.source.asset_id
    slot.error = ''
    if (!url) {
      slot.ready = false
      slot.src = ''
      if (el) el.removeAttribute('src')
      return
    }

    const sameSource =
      slot.src === url && el !== null && el.readyState >= 1
    if (!sameSource) {
      slot.src = url
      slot.ready = false
      slot.seekSeconds = desired
      if (el) {
        el.pause()
        el.dataset.timelineSrc = url
        el.src = url
        el.load()
      }
      return
    }
    if (el && (force || Math.abs(el.currentTime - desired) > 0.05)) {
      el.currentTime = desired
    }
  }

  function syncVideoElement(
    index: number,
    item: EditingClipItem,
    timeMs: number,
    force: boolean,
  ): void {
    const el = videoElements[index]
    if (!el || el.readyState < 1) return
    const desired = sourceSeconds(item, timeMs)
    el.muted = true
    el.style.setProperty('--video-opacity', String(videoOpacity(item)))
    if (isPlaying.value) {
      if (force || Math.abs(el.currentTime - desired) > MEDIA_DRIFT_SECONDS) {
        el.currentTime = desired
      }
      if (el.paused) void playVideoElement(index)
    } else {
      if (!el.paused) el.pause()
      if (force || Math.abs(el.currentTime - desired) > 0.05) {
        el.currentTime = desired
      }
    }
  }

  function preloadNextVideo(item: EditingClipItem, timeMs: number): void {
    if (item.timeline_end_ms - timeMs > PRELOAD_WINDOW_MS) return
    const next = nextVideoItem(item)
    if (!next) return
    if (videoSlots.some((slot) => slot.itemId === next.id)) return
    const index = visibleVideoIndex.value === 0 ? 1 : 0
    if (videoSlots[index].itemId === item.id) return
    assignVideoSlot(index, next, next.timeline_start_ms, false)
  }

  function syncVideo(timeMs: number, force: boolean): void {
    const item = activeVideoItem()
    if (!item) {
      videoSlots.forEach((_slot, index) => {
        const el = videoElements[index]
        if (el && !el.paused) el.pause()
      })
      visibleVideoIndex.value = -1
      return
    }

    let index = videoSlots.findIndex((slot) => slot.itemId === item.id)
    if (index < 0) {
      const visible = visibleVideoIndex.value
      if (visible >= 0 && canContinueSlot(visible, item)) {
        videoSlots[visible].itemId = item.id
        index = visible
      }
    }
    if (index < 0) {
      index = chooseVideoSlot()
      assignVideoSlot(index, item, timeMs, force)
    }

    const slot = videoSlots[index]
    if (slot.ready) {
      if (visibleVideoIndex.value !== index) visibleVideoIndex.value = index
      syncVideoElement(index, item, timeMs, force)
      pauseOtherVideos(index)
    } else {
      pauseOtherVideos(index)
      const el = videoElements[index]
      const desired = sourceSeconds(item, timeMs)
      if (el && el.readyState >= 1 && slot.seekSeconds !== null) {
        el.currentTime = desired
        slot.seekSeconds = null
      }
    }
    preloadNextVideo(item, timeMs)
  }

  // --- Audio ---------------------------------------------------------------

  function createAudioSlot(): AudioSlotState {
    const element = new Audio()
    element.preload = 'auto'
    const slot: AudioSlotState = {
      element,
      itemId: null,
      assetId: null,
      src: '',
      seekSeconds: null,
    }
    element.addEventListener('loadedmetadata', () => {
      const target = slot.seekSeconds
      if (target === null) return
      element.currentTime = clamp(target, 0, Math.max(0, element.duration - 0.02))
      slot.seekSeconds = null
    })
    element.addEventListener('error', () => {
      if (slot.src) options.onError?.('音频轨加载失败，检查素材是否还在。')
    })
    return slot
  }

  function ensureAudioSlots(): void {
    while (audioSlots.length < AUDIO_SLOT_COUNT) {
      audioSlots.push(createAudioSlot())
    }
  }

  function assignAudioSlot(
    slot: AudioSlotState,
    item: EditingClipItem,
    timeMs: number,
    force: boolean,
  ): void {
    const el = slot.element
    const url = mediaUrlFor(item)
    const desired = sourceSeconds(item, timeMs)
    slot.itemId = item.id
    slot.assetId = item.source.asset_id

    if (!url) {
      el.pause()
      el.removeAttribute('src')
      slot.src = ''
      return
    }
    if (slot.src !== url) {
      slot.src = url
      slot.seekSeconds = desired
      el.src = url
      el.load()
      return
    }
    if (el.readyState >= 1 && (force || Math.abs(el.currentTime - desired) > 0.25)) {
      el.currentTime = desired
    }
  }

  function syncAudioElement(
    slot: AudioSlotState,
    item: EditingClipItem,
    timeMs: number,
    force: boolean,
  ): void {
    const el = slot.element
    const desired = sourceSeconds(item, timeMs)
    el.volume = audioVolume(item)
    el.muted = false
    if (isPlaying.value) {
      if (el.readyState >= 1 && (force || Math.abs(el.currentTime - desired) > 0.3)) {
        el.currentTime = desired
      }
      if (el.paused) {
        void el.play().catch(() => undefined)
      }
    } else {
      if (!el.paused) el.pause()
      if (el.readyState >= 1 && (force || Math.abs(el.currentTime - desired) > 0.05)) {
        el.currentTime = desired
      }
    }
  }

  function audioContinuation(
    slot: AudioSlotState,
    item: EditingClipItem,
  ): boolean {
    if (slot.assetId !== item.source.asset_id) return false
    if (slot.element.readyState < 1) return false
    const desired = sourceSeconds(item, options.playheadMs())
    return Math.abs(slot.element.currentTime - desired) < 0.5
  }

  function syncAudio(timeMs: number, force: boolean): void {
    ensureAudioSlots()
    const tracks = audioTracks()
    const anySolo = tracks.some((track) => track.state.solo)
    const active = new Map<
      string,
      { item: EditingClipItem; track: EditingTrack }
    >()

    for (const track of tracks) {
      if (track.state.muted) continue
      if (anySolo && !track.state.solo) continue
      const item = clipAt(track, timeMs)
      if (item) active.set(item.id, { item, track })
    }

    const assigned = new Set<AudioSlotState>()
    for (const [itemId, entry] of active) {
      let slot = audioSlots.find((candidate) => candidate.itemId === itemId)
      if (!slot) {
        slot = audioSlots.find(
          (candidate) =>
            !assigned.has(candidate) &&
            candidate.itemId !== null &&
            audioContinuation(candidate, entry.item),
        )
      }
      if (!slot) {
        slot = audioSlots.find((candidate) => candidate.itemId === null)
      }
      if (!slot) {
        slot = audioSlots.find(
          (candidate) =>
            !assigned.has(candidate) &&
            !active.has(candidate.itemId ?? ''),
        )
      }
      if (!slot) continue
      assigned.add(slot)
      assignAudioSlot(slot, entry.item, timeMs, force)
      syncAudioElement(slot, entry.item, timeMs, force)
    }

    for (const slot of audioSlots) {
      if (assigned.has(slot)) continue
      if (!slot.element.paused) slot.element.pause()
      slot.itemId = null
      slot.assetId = null
    }
  }

  function pauseMedia(): void {
    videoSlots.forEach((_slot, index) => {
      const el = videoElements[index]
      if (el && !el.paused) el.pause()
    })
    for (const slot of audioSlots) {
      if (!slot.element.paused) slot.element.pause()
    }
  }

  function syncMedia(timeMs: number, force: boolean): void {
    syncVideo(timeMs, force)
    syncAudio(timeMs, force)
  }

  function resetPlayer(): void {
    isPlaying.value = false
    if (frameHandle) {
      cancelAnimationFrame(frameHandle)
      frameHandle = 0
    }
    visibleVideoIndex.value = -1
    videoSlots.forEach((slot, index) => {
      slot.itemId = null
      slot.assetId = null
      slot.src = ''
      slot.ready = false
      slot.seekSeconds = null
      const el = videoElements[index]
      if (el) {
        el.pause()
        el.removeAttribute('src')
        el.dataset.timelineSrc = ''
        el.load()
      }
    })
    for (const slot of audioSlots) {
      slot.element.pause()
      slot.element.removeAttribute('src')
      slot.itemId = null
      slot.assetId = null
      slot.src = ''
      slot.seekSeconds = null
    }
  }

  // --- Reactivity ----------------------------------------------------------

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

  watch(
    () => options.projectId(),
    () => {
      resetPlayer()
      void nextTick(() => syncMedia(options.playheadMs(), true))
    },
  )

  onMounted(() => {
    void nextTick(() => {
      syncMedia(options.playheadMs(), true)
    })
  })

  onBeforeUnmount(() => {
    isPlaying.value = false
    if (frameHandle) cancelAnimationFrame(frameHandle)
    frameHandle = 0
    pauseMedia()
  })

  return {
    isPlaying,
    videoSlots,
    visibleVideoIndex,
    setVideoEl,
    handleVideoMetadata,
    handleVideoCanPlay,
    handleVideoError,
    activeVideoItem,
    durationMs,
    play,
    pause,
    toggle,
  }
}