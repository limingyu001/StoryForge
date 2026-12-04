<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'

import {
  isClipItem,
  isTextItem,
  type EditingAsset,
  type EditingItem,
  type EditingMarker,
  type EditingSequence,
  type EditingTrack,
  type EditingTrackState,
} from '@/types/editing'
import { formatDuration, msToPx, pxToMs, snapToFrame } from '@/utils/time'

const props = defineProps<{
  sequence: EditingSequence
  assetsById: Record<string, EditingAsset>
  playheadMs: number
  pxPerSecond: number
  scrollMs: number
  selectedItemId: string | null
  selectedTransitionId: string | null
  disabled: boolean
  warnings: string[]
}>()

const emit = defineEmits<{
  (event: 'select-item', itemId: string): void
  (event: 'select-transition', transitionId: string): void
  (event: 'select-marker', markerId: string): void
  (event: 'set-playhead', ms: number): void
  (event: 'scroll', ms: number): void
  (event: 'add-asset', payload: { assetId: string; timelineStartMs: number }): void
  (event: 'move-item', payload: { itemId: string; timelineStartMs: number }): void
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
}>()

type DragMode = 'move' | 'trim-left' | 'trim-right'

interface ItemGhost {
  start?: number
  duration?: number
  inMs?: number
  outMs?: number
}

interface DragState {
  mode: DragMode
  item: EditingItem
  track: EditingTrack
  startX: number
  originStart: number
  originDuration: number
  originIn: number
  originOut: number
  moved: boolean
  minDelta: number
  maxDelta: number
  snapStart: number
  snapEnd: number
}

const RULER_STEPS = [1, 2, 5, 10, 15, 30, 60, 120, 300]
const MIN_TIMELINE_SECONDS = 30
const DRAG_THRESHOLD_PX = 3

const scrollEl = ref<HTMLDivElement | null>(null)
const ghosts = reactive<Record<string, ItemGhost>>({})

let dragState: DragState | null = null
let ghostTimer: number | undefined

const fps = computed(() => props.sequence.format.fps)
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
  if (isTextItem(item)) return ghost?.duration ?? item.duration_ms
  const inMs = ghost?.inMs ?? item.source.in_ms
  const outMs = ghost?.outMs ?? item.source.out_ms
  return Math.max(0, Math.round((outMs - inMs) / item.speed))
}

function itemStyle(item: EditingItem): Record<string, string> {
  return {
    left: `${msToPx(ghostStart(item), props.pxPerSecond)}px`,
    width: `${Math.max(msToPx(ghostDuration(item), props.pxPerSecond), 2)}px`,
  }
}

function itemLabel(item: EditingItem): string {
  if (isTextItem(item)) return item.text.content
  return props.assetsById[item.source.asset_id]?.name ?? '片段'
}

function itemWarning(item: EditingItem): string | null {
  return (
    props.warnings.find(
      (warning) => warning.includes(item.id) && warning.includes('字幕'),
    ) ?? null
  )
}

function itemClass(item: EditingItem): Record<string, boolean> {
  return {
    'clip--selected': item.id === props.selectedItemId,
    'clip--linked':
      Boolean(selectedGroupId.value) && item.linked_group_id === selectedGroupId.value,
    'clip--muted': !item.enabled,
    'clip--audio': item.kind === 'clip' && props.sequence.tracks.some(
      (track) => track.type === 'audio' && track.items.some((entry) => entry.id === item.id),
    ),
    'clip--text': item.kind === 'text',
  }
}

function trackItems(track: EditingTrack): EditingItem[] {
  return track.items
}

function trackTransitions(track: EditingTrack) {
  return props.sequence.transitions
    .filter((transition) => transition.track_id === track.id)
    .map((transition) => {
      const toItem = track.items.find((item) => item.id === transition.to_item_id)
      return { transition, left: msToPx(toItem?.timeline_start_ms ?? 0, props.pxPerSecond) }
    })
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

function snapDelta(dx: number): number {
  const rawMs = pxToMs(dx, props.pxPerSecond)
  const frame = Math.round((rawMs * fps.value) / 1000)
  return Math.round((frame * 1000) / fps.value)
}

function onLanePointerDown(event: PointerEvent): void {
  if (props.disabled) return
  emit(
    'set-playhead',
    Math.min(frameTimeAt(event.clientX), Math.round(timelineSeconds.value * 1000)),
  )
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
  emit('scroll', pxToMs(element.scrollLeft, props.pxPerSecond))
}

function onMarkerLaneClick(event: PointerEvent): void {
  if (props.disabled) return
  emit('set-playhead', frameTimeAt(event.clientX))
}

function selectMarker(marker: EditingMarker): void {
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

function startDrag(
  event: PointerEvent,
  item: EditingItem,
  track: EditingTrack,
  mode: DragMode,
): void {
  if (props.disabled || event.button !== 0 || track.state.locked) return
  event.preventDefault()
  event.stopPropagation()
  emit('select-item', item.id)

  const frameMs = 1000 / fps.value
  const siblings = track.items.filter((entry) => entry.id !== item.id)
  const previous = siblings
    .filter((entry) => entry.timeline_start_ms < item.timeline_start_ms)
    .reduce<EditingItem | null>(
      (acc, entry) =>
        acc === null || entry.timeline_end_ms > acc.timeline_end_ms ? entry : acc,
      null,
    )
  const next = siblings
    .filter((entry) => entry.timeline_start_ms > item.timeline_start_ms)
    .reduce<EditingItem | null>(
      (acc, entry) =>
        acc === null || entry.timeline_start_ms < acc.timeline_start_ms ? entry : acc,
      null,
    )
  const minStart = previous ? previous.timeline_end_ms : 0
  const originDuration = isTextItem(item)
    ? item.duration_ms
    : item.timeline_end_ms - item.timeline_start_ms
  const maxStart = next
    ? Math.max(minStart, next.timeline_start_ms - originDuration)
    : Number.POSITIVE_INFINITY

  let minDelta = Number.NEGATIVE_INFINITY
  let maxDelta = Number.POSITIVE_INFINITY
  const originIn = isClipItem(item) ? item.source.in_ms : 0
  const originOut = isClipItem(item) ? item.source.out_ms : 0
  const assetDuration =
    isClipItem(item)
      ? props.assetsById[item.source.asset_id]?.duration_ms ?? null
      : null

  if (mode === 'move') {
    minDelta = minStart - item.timeline_start_ms
    maxDelta = maxStart - item.timeline_start_ms
  } else if (mode === 'trim-left') {
    minDelta = Math.max(
      -item.timeline_start_ms,
      minStart - item.timeline_start_ms,
      isClipItem(item) ? -item.source.in_ms : Number.NEGATIVE_INFINITY,
    )
    maxDelta = originDuration - frameMs
  } else {
    minDelta = frameMs - originDuration
    const gapLimit = next
      ? next.timeline_start_ms - item.timeline_start_ms - originDuration
      : Number.POSITIVE_INFINITY
    const assetLimit =
      assetDuration === null ? Number.POSITIVE_INFINITY : assetDuration - originOut
    maxDelta = Math.min(gapLimit, assetLimit)
  }

  dragState = {
    mode,
    item,
    track,
    startX: event.clientX,
    originStart: item.timeline_start_ms,
    originDuration,
    originIn,
    originOut,
    moved: false,
    minDelta,
    maxDelta,
    snapStart: minStart,
    snapEnd: maxStart,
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
  if (!state.moved && Math.abs(dx) < DRAG_THRESHOLD_PX) return
  state.moved = true

  let delta = snapDelta(dx)
  delta = Math.max(state.minDelta, Math.min(state.maxDelta, delta))

  if (state.mode === 'move') {
    let start = state.originStart + delta
    const snapMs = pxToMs(8, props.pxPerSecond)
    if (Math.abs(start - state.snapStart) <= snapMs) start = state.snapStart
    if (Number.isFinite(state.snapEnd) && Math.abs(start - state.snapEnd) <= snapMs) {
      start = state.snapEnd
    }
    ghosts[state.item.id] = { ...ghosts[state.item.id], start: Math.max(0, start) }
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
  if (!state || !state.moved) return

  const ghost = ghosts[state.item.id] ?? {}
  if (state.mode === 'move') {
    const start = ghost.start ?? state.originStart
    if (start !== state.originStart) {
      emit('move-item', { itemId: state.item.id, timelineStartMs: start })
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
  if (props.disabled) return
  emit('update-track', {
    trackId: track.id,
    state: { ...track.state, [field]: !track.state[field] },
  })
}

function onDragOver(event: DragEvent): void {
  if (props.disabled || !event.dataTransfer) return
  if (Array.from(event.dataTransfer.types).includes('application/x-storyforge-asset')) {
    event.preventDefault()
    event.dataTransfer.dropEffect = 'copy'
  }
}

function onDrop(event: DragEvent): void {
  event.preventDefault()
  if (props.disabled || !event.dataTransfer) return
  const assetId = event.dataTransfer.getData('application/x-storyforge-asset')
  if (!assetId) return
  emit('add-asset', {
    assetId,
    timelineStartMs: frameTimeAt(event.clientX),
  })
}

watch(
  () => props.sequence.revision,
  () => clearGhosts(),
)

watch(
  () => [props.scrollMs, props.pxPerSecond],
  () => {
    void nextTick(applyScroll)
  },
)

onMounted(() => {
  void nextTick(applyScroll)
})

onBeforeUnmount(() => {
  teardownDragListeners()
  if (ghostTimer !== undefined) window.clearTimeout(ghostTimer)
})
</script>

<template>
  <div class="timeline-shell" :class="{ 'timeline-shell--disabled': disabled }">
    <div class="track-heads">
      <div class="ruler-spacer"></div>
      <div class="marker-spacer">标记</div>
      <div
        v-for="track in sequence.tracks"
        :key="`head-${track.id}`"
        class="track-head"
        :class="[`track-head--${track.type}`, { 'track-head--locked': track.state.locked }]"
      >
        <span class="track-name">{{ track.name }}</span>
        <span class="track-type">
          {{ track.type === 'video' ? '画面' : track.type === 'audio' ? '声音' : '字幕' }}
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

    <div
      ref="scrollEl"
      class="timeline-scroll"
      @scroll.passive="onScroll"
      @dragover="onDragOver"
      @drop="onDrop"
    >
      <div class="timeline-content" :style="{ width: `${contentWidth}px` }">
        <div class="ruler" @pointerdown="onLanePointerDown">
          <span
            v-for="tick in ticks"
            :key="tick.seconds"
            class="tick"
            :style="{ left: `${tick.left}px` }"
          >
            <em>{{ tickLabel(tick.seconds) }}</em>
          </span>
        </div>

        <div class="marker-lane" @pointerdown="onMarkerLaneClick">
          <button
            v-for="marker in sequence.markers"
            :key="marker.id"
            type="button"
            class="marker-dot"
            :class="`marker-dot--${marker.color}`"
            :style="{ left: `${msToPx(marker.time_ms, pxPerSecond)}px` }"
            :title="marker.name"
            @pointerdown.stop="selectMarker(marker)"
          >
            <span>{{ marker.name }}</span>
          </button>
        </div>

        <div
          v-for="track in sequence.tracks"
          :key="track.id"
          class="lane"
          :class="[
            `lane--${track.type}`,
            {
              'lane--locked': track.state.locked,
              'lane--muted': track.state.muted,
              'lane--hidden': track.state.hidden,
            },
          ]"
          @pointerdown="onLanePointerDown"
        >
          <div
            v-if="!track.items.length"
            class="lane-empty"
          >
            {{
              track.type === 'video'
                ? '时间线还是空的。把左边的素材拖到 V1。'
                : track.type === 'audio'
                  ? '视频加入时间线后会自动生成音频片段。'
                  : '字幕会出现在这里。'
            }}
          </div>

          <div
            v-for="item in trackItems(track)"
            :key="item.id"
            class="clip"
            :class="itemClass(item)"
            :style="itemStyle(item)"
            @pointerdown.stop="startDrag($event, item, track, 'move')"
          >
            <span
              class="clip-handle clip-handle--left"
              @pointerdown.stop="startDrag($event, item, track, 'trim-left')"
            ></span>
            <span class="clip-title">{{ itemLabel(item) }}</span>
            <span class="clip-time">
              {{ item.kind === 'text' ? '字幕 · ' : '' }}{{ formatDuration(ghostDuration(item)) }}
            </span>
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
            class="transition-dot"
            :class="{ 'transition-dot--selected': entry.transition.id === selectedTransitionId }"
            :style="{ left: `${entry.left}px` }"
            title="转场"
            @pointerdown.stop
            @click.stop="emit('select-transition', entry.transition.id)"
          >
            ◇
          </button>
        </div>

        <div class="playhead" :style="{ left: `${playheadX}px` }"></div>
      </div>
    </div>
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
}

.timeline-shell--disabled .clip {
  cursor: default;
}

.track-heads {
  width: 94px;
  flex: 0 0 94px;
  border-right: 1px solid var(--line);
  background: #fbfcfa;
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
  overflow-x: auto;
  overflow-y: hidden;
  flex: 1;
  min-width: 0;
}

.timeline-content {
  position: relative;
  min-height: 100%;
}

.ruler {
  position: relative;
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
  position: relative;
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
  background: #f2f5f1;
}

.lane--subtitle {
  background: #fbf8f1;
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

.lane-empty {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  color: var(--faint);
  font-size: 11px;
  pointer-events: none;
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

.clip--text {
  border-color: #ecdcbd;
  background: #fffaf0;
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
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--butter);
}

.clip-handle {
  position: absolute;
  top: 0;
  bottom: 0;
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

.transition-dot {
  position: absolute;
  top: 44px;
  z-index: 5;
  width: 18px;
  height: 18px;
  padding: 0;
  border: 1px solid var(--steel);
  border-radius: 50%;
  color: var(--steel);
  font-size: 10px;
  line-height: 1;
  cursor: pointer;
  background: #ffffff;
  transform: translateX(-50%);
}

.transition-dot--selected {
  color: #ffffff;
  background: var(--steel);
}

.playhead {
  position: absolute;
  top: 0;
  bottom: 0;
  z-index: 6;
  width: 1px;
  background: var(--steel);
  pointer-events: none;
}

.playhead::before {
  position: absolute;
  top: 0;
  left: -4px;
  width: 9px;
  height: 8px;
  border-radius: 2px;
  background: var(--steel);
  content: '';
}
</style>