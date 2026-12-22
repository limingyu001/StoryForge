<script setup lang="ts">
import { computed } from 'vue'

import RecordingBar from '@/components/editor/RecordingBar.vue'
import TimelineCanvas from '@/components/editor/TimelineCanvas.vue'
import TimelineToolbar from '@/components/editor/shell/TimelineToolbar.vue'
import type { RecordingBarBinding } from '@/composables/useRecordingSession'
import type {
  EditingAsset,
  EditingSequence,
  RippleMode,
  RippleScope,
  SpeechInterval,
  TrackType,
  TransitionCatalogEntry,
} from '@/types/editing'

const props = defineProps<{
  projectId: string
  sequence: EditingSequence
  assetsById: Record<string, EditingAsset>
  transitionCatalog: TransitionCatalogEntry[]
  playheadMs: number
  pxPerSecond: number
  scrollMs: number
  selectedItemId: string | null
  selectedItemIds: string[]
  selectedTransitionId: string | null
  disabled: boolean
  readonly: boolean
  warnings: string[]
  speechIntervals: SpeechInterval[]
  hasClipboard: boolean
  rippleMode: RippleMode
  rippleScope: RippleScope
  canSplit: boolean
  canDelete: boolean
  hasGroup: boolean
  zoomDisabled: boolean
  checking: boolean
  fps: number
  recordingBar?: RecordingBarBinding | null
  recordingLocked?: boolean
}>()

const emit = defineEmits<{
  (event: 'select-item', itemId: string): void
  (event: 'select-item-only', itemId: string): void
  (event: 'toggle-select', itemId: string): void
  (event: 'select-items', payload: { itemIds: string[]; additive: boolean }): void
  (event: 'select-transition', transitionId: string): void
  (event: 'set-playhead', ms: number): void
  (event: 'scroll', ms: number): void
  (event: 'add-asset', payload: { assetId: string; timelineStartMs: number; trackId?: string }): void
  (
    event: 'move-items',
    payload: { moves: Array<{ itemId: string; timelineStartMs: number }> },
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
  (event: 'update-track', payload: { trackId: string; state: EditingSequence['tracks'][number]['state'] }): void
  (event: 'add-track', type: TrackType): void
  (event: 'delete-track', trackId: string): void
  (
    event: 'move-item-to-track',
    payload: {
      itemId: string
      trackId: string
      timelineStartMs?: number
      followupMoves?: Array<{ itemId: string; trackId: string; timelineStartMs: number }>
    },
  ): void
  (event: 'update:rippleMode', value: RippleMode): void
  (event: 'update:rippleScope', value: RippleScope): void
  (event: 'split'): void
  (event: 'delete'): void
  (event: 'unlink'): void
  (event: 'create-text'): void
  (event: 'add-marker'): void
  (event: 'record'): void
  (event: 'check'): void
  (event: 'zoom-in'): void
  (event: 'zoom-out'): void
}>()

const selectedCount = computed(() => props.selectedItemIds.length)
</script>

<template>
  <section class="timeline-panel" aria-label="时间线">
    <RecordingBar v-if="recordingBar" v-bind="recordingBar" />
    <TimelineToolbar
      :disabled="disabled"
      :can-split="canSplit"
      :can-delete="canDelete"
      :has-group="hasGroup"
      :selected-count="selectedCount"
      :zoom-disabled="zoomDisabled"
      :checking="checking"
      :playhead-ms="playheadMs"
      :fps="fps"
      :px-per-second="pxPerSecond"
      :ripple-mode="rippleMode"
      :ripple-scope="rippleScope"
      :recording="Boolean(recordingLocked)"
      @undo="emit('undo')"
      @split="emit('split')"
      @delete="emit('delete')"
      @unlink="emit('unlink')"
      @create-text="emit('create-text')"
      @add-marker="emit('add-marker')"
      @record="emit('record')"
      @add-track="emit('add-track', $event)"
      @check="emit('check')"
      @update:ripple-mode="emit('update:rippleMode', $event)"
      @update:ripple-scope="emit('update:rippleScope', $event)"
      @zoom-in="emit('zoom-in')"
      @zoom-out="emit('zoom-out')"
      @fit="emit('fit-timeline')"
    />

    <div class="timeline-canvas-host">
      <TimelineCanvas
        :project-id="projectId"
        :sequence="sequence"
        :assets-by-id="assetsById"
        :transition-catalog="transitionCatalog"
        :playhead-ms="playheadMs"
        :px-per-second="pxPerSecond"
        :scroll-ms="scrollMs"
        :selected-item-id="selectedItemId"
        :selected-item-ids="selectedItemIds"
        :selected-transition-id="selectedTransitionId"
        :disabled="disabled && !readonly"
        :readonly="readonly"
        :warnings="warnings"
        :speech-intervals="speechIntervals"
        :has-clipboard="hasClipboard"
        :recording-locked="Boolean(recordingLocked)"
        @select-item="emit('select-item', $event)"
        @select-item-only="emit('select-item-only', $event)"
        @toggle-select="emit('toggle-select', $event)"
        @select-items="emit('select-items', $event)"
        @select-transition="emit('select-transition', $event)"
        @set-playhead="emit('set-playhead', $event)"
        @scroll="emit('scroll', $event)"
        @add-asset="emit('add-asset', $event)"
        @move-items="emit('move-items', $event)"
        @trim-item="emit('trim-item', $event)"
        @update-track="emit('update-track', $event)"
        @delete-item="emit('delete-item', $event)"
        @split-item-at="emit('split-item-at', $event)"
        @unlink-item="emit('unlink-item', $event)"
        @delete-marker="emit('delete-marker', $event)"
        @delete-transition="emit('delete-transition', $event)"
        @add-marker-at="emit('add-marker-at', $event)"
        @fit-timeline="emit('fit-timeline')"
        @show-shortcuts="emit('show-shortcuts')"
        @undo="emit('undo')"
        @copy-selection="emit('copy-selection')"
        @paste-at-playhead="emit('paste-at-playhead')"
        @duplicate-selection="emit('duplicate-selection')"
        @zoom-at="emit('zoom-at', $event)"
        @playhead-drag-start="emit('playhead-drag-start')"
        @add-track="emit('add-track', $event)"
        @delete-track="emit('delete-track', $event)"
        @move-item-to-track="emit('move-item-to-track', $event)"
      />
    </div>
  </section>
</template>

<style scoped>
.timeline-panel {
  display: flex;
  min-width: 0;
  min-height: 0;
  flex: 1 1 auto;
  flex-direction: column;
  overflow: hidden;
  background: var(--ed-surface);
}

.timeline-canvas-host {
  display: flex;
  min-height: 0;
  flex: 1 1 auto;
}

.timeline-canvas-host :deep(.timeline-shell) {
  height: auto;
  max-height: none;
  min-height: 0;
  flex: 1 1 auto;
  border: 0;
  border-radius: 0;
  background: var(--ed-surface);
}

@media (max-width: 1023px) {
  .timeline-canvas-host :deep(.track-heads) {
    width: 76px;
    flex-basis: 76px;
  }
}
</style>
