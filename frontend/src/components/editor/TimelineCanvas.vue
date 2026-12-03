<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'

import type {
  EditingAsset,
  EditingItem,
  EditingSequence,
  EditingTrack,
} from '@/types/editing'
import { formatDuration, msToPx, pxToMs, snapToFrame } from '@/utils/time'

const props = defineProps<{
  sequence: EditingSequence
  assetsById: Record<string, EditingAsset>
  playheadMs: number
  pxPerSecond: number
  selectedItemId: string | null
  disabled: boolean
}>()

const emit = defineEmits<{
  (event: 'select-item', itemId: string): void
  (event: 'set-playhead', ms: number): void
  (event: 'add-asset', payload: { assetId: string; timelineStartMs: number }): void
  (event: 'move-item', payload: { itemId: string; timelineStartMs: number }): void
  (
    event: 'trim-item',
    payload: {
      itemId: string
      timelineStartMs: number
      sourceInMs: number
      sourceOutMs: number
    },
  ): void
}>()

type DragMode = 'move' | 'trim-left' | 'trim-right'

interface ItemGhost {
  start?: number
  inMs?: number
  outMs?: number
}

interface DragState {
  mode: DragMode
  item: EditingItem
  track: EditingTrack
  startX: number
  originStart: number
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

function tickLabel(seconds: number): string {
  if (seconds < 60) return `${seconds}s`
  const minutes = Math.floor(seconds / 60)
  const rest = seconds % 60
  return `${minutes}:${String(rest).padStart(2, '0')}`
}

function ghostStart(item: EditingItem): number {
  return ghosts[item.id]?.start ?? item.timeline_start_ms
}

function ghostIn(item: EditingItem): number {
  return ghosts[item.id]?.inMs ?? item.source.in_ms
}

function ghostOut(item: EditingItem): number {
  return ghosts[item.id]?.outMs ?? item.source.out_ms
}

function itemDuration(item: EditingItem): number {
  const sourceDuration = ghostOut(item) - ghostIn(item)
  return Math.max(0, Math.round(sourceDuration / item.speed))
}


function itemStyle(item: EditingItem): Record<string, string> {
  return {
    left: `${msToPx(ghostStart(item), props.pxPerSecond)}px`,
    width: `${Math.max(msToPx(itemDuration(item), props.pxPerSecond), 2)}px`,
  }
}

function itemLabel(item: EditingItem): string {
  return props.assetsById[item.source.asset_id]?.name ?? '片段'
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
  if (props.disabled || event.button !== 0) return
  event.preventDefault()
  event.stopPropagation()
  emit('select-item', item.id)

  const asset = props.assetsById[item.source.asset_id]
  const assetDuration = asset?.duration_ms ?? null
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
  const maxStart = next
    ? Math.max(minStart, next.timeline_start_ms - item.duration_ms)
    : Number.POSITIVE_INFINITY

  let minDelta = Number.NEGATIVE_INFINITY
  let maxDelta = Number.POSITIVE_INFINITY

  if (mode === 'move') {
    minDelta = minStart - item.timeline_start_ms
    maxDelta = maxStart - item.timeline_start_ms
  } else if (mode === 'trim-left') {
    minDelta = Math.max(
      -item.source.in_ms,
      -item.timeline_start_ms,
      minStart - item.timeline_start_ms,
    )
    maxDelta = item.source.out_ms - item.source.in_ms - frameMs
  } else {
    minDelta = frameMs - (item.source.out_ms - item.source.in_ms)
    const gapLimit = next
      ? next.timeline_start_ms -
        item.timeline_start_ms -
        (item.source.out_ms - item.source.in_ms)
      : Number.POSITIVE_INFINITY
    const assetLimit =
      assetDuration === null ? Number.POSITIVE_INFINITY : assetDuration - item.source.out_ms
    maxDelta = Math.min(gapLimit, assetLimit)
  }

  dragState = {
    mode,
    item,
    track,
    startX: event.clientX,
    originStart: item.timeline_start_ms,
    originIn: item.source.in_ms,
    originOut: item.source.out_ms,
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
    ghosts[state.item.id] = {
      ...ghosts[state.item.id],
      start: Math.max(0, state.originStart + delta),
      inMs: state.originIn + delta,
    }
  } else {
    ghosts[state.item.id] = {
      ...ghosts[state.item.id],
      outMs: state.originOut + delta,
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
    const outMs = ghost.outMs ?? state.originOut
    if (outMs !== state.originOut) {
      emit('trim-item', {
        itemId: state.item.id,
        timelineStartMs: state.originStart,
        sourceInMs: state.originIn,
        sourceOutMs: outMs,
      })
    }
  }
  scheduleGhostClear()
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

onBeforeUnmount(() => {
  teardownDragListeners()
  if (ghostTimer !== undefined) window.clearTimeout(ghostTimer)
})
</script>

<template>
  <div class="timeline-shell" :class="{ 'timeline-shell--disabled': disabled }">
    <div class="track-heads">
      <div class="ruler-spacer"></div>
      <div
        v-for="track in sequence.tracks"
        :key="`head-${track.id}`"
        class="track-head"
        :class="`track-head--${track.type}`"
      >
        <span class="track-name">{{ track.name }}</span>
        <span class="track-type">
          {{ track.type === 'video' ? '画面' : track.type === 'audio' ? '声音' : '字幕' }}
        </span>
      </div>
    </div>

    <div
      ref="scrollEl"
      class="timeline-scroll"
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

        <div
          v-for="track in sequence.tracks"
          :key="track.id"
          class="lane"
          :class="`lane--${track.type}`"
          @pointerdown="onLanePointerDown"
        >
          <template v-if="track.type === 'video'">
            <div v-if="!track.items.length" class="lane-empty">
              时间线还是空的。把左边的素材拖到 V1。
            </div>
            <div
              v-for="item in track.items"
              :key="item.id"
              class="clip"
              :class="{
                'clip--selected': item.id === selectedItemId,
                'clip--muted': !item.enabled,
              }"
              :style="itemStyle(item)"
              @pointerdown.stop="startDrag($event, item, track, 'move')"
            >
              <span
                class="clip-handle clip-handle--left"
                @pointerdown.stop="startDrag($event, item, track, 'trim-left')"
              ></span>
              <span class="clip-title">{{ itemLabel(item) }}</span>
              <span class="clip-time">{{ formatDuration(itemDuration(item)) }}</span>
              <span
                class="clip-handle clip-handle--right"
                @pointerdown.stop="startDrag($event, item, track, 'trim-right')"
              ></span>
            </div>
          </template>
          <span v-else class="lane-hint">
            {{ track.type === 'audio' ? '音频轨在下一阶段开放。' : '字幕轨在下一阶段开放。' }}
          </span>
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
  width: 84px;
  flex: 0 0 84px;
  border-right: 1px solid var(--line);
  background: #fbfcfa;
}

.ruler-spacer {
  height: 30px;
  border-bottom: 1px solid var(--line);
  background: #ffffff;
}

.track-head {
  display: flex;
  height: 64px;
  align-items: flex-start;
  flex-direction: column;
  justify-content: center;
  gap: 2px;
  padding: 0 10px;
  border-bottom: 1px solid var(--line);
}

.track-head:last-child {
  border-bottom: 0;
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

.lane {
  position: relative;
  height: 64px;
  border-bottom: 1px solid var(--line);
  background: #f5f7f3;
}

.lane:last-of-type {
  border-bottom: 0;
}

.lane--audio,
.lane--subtitle {
  background: #f2f5f1;
}

.lane-empty,
.lane-hint {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  color: var(--faint);
  font-size: 11px;
  pointer-events: none;
}

.lane-hint {
  color: #b7c1ba;
  font-size: 10px;
}

.clip {
  position: absolute;
  top: 8px;
  display: flex;
  height: 48px;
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

.clip--selected {
  border-color: var(--ember);
  box-shadow: 0 0 0 1px var(--ember);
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