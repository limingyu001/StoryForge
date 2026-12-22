<script setup lang="ts">
import { computed, ref } from 'vue'

import PreviewStage from '@/components/editor/PreviewStage.vue'
import PreviewTransportBar from '@/components/editor/shell/PreviewTransportBar.vue'
import type {
  EditingAsset,
  EditingFont,
  EditingSequence,
  EditingTextStyle,
} from '@/types/editing'

const props = defineProps<{
  projectId: string
  sequence: EditingSequence
  assetsById: Record<string, EditingAsset>
  fonts: EditingFont[]
  textStyles: EditingTextStyle[]
  defaultStyleId: string | null
  playheadMs: number
  fps: number
  sequenceFormatLabel: string
  draftMode: boolean
  draftRevision: number
  conflict: boolean
  recordingLocked?: boolean
  /** 竖屏剪辑工作台：预览区占满剩余高度（不加这块 ≤1023 的 23dvh 固定高度）。 */
  portrait?: boolean
}>()

const emit = defineEmits<{
  (event: 'update-playhead', ms: number): void
  (event: 'seek-playhead', ms: number): void
  (event: 'show-shortcuts'): void
  (event: 'update:playing', value: boolean): void
}>()

const previewRef = ref<InstanceType<typeof PreviewStage> | null>(null)
const playing = ref(false)

const tracks = computed(() => props.sequence.tracks)
const trackCount = computed(() => tracks.value.length)
const itemCount = computed(() =>
  tracks.value.reduce((total, track) => total + track.items.length, 0),
)
const durationMs = computed(() => Math.max(0, props.sequence.duration_ms))
const hint = computed(() =>
  props.draftMode
    ? 'AI 草稿预览'
    : props.conflict
      ? '冲突只读，刷新后继续'
      : '点选画面元素直接拖动 · 空格播放',
)

function togglePlayback(): void {
  previewRef.value?.togglePlayback()
}

function pausePlayback(): void {
  previewRef.value?.pausePlayback()
}

function playPlayback(): void {
  previewRef.value?.playPlayback()
}

function getPositionMs(): number {
  return previewRef.value?.getPositionMs() ?? props.playheadMs
}

function setMonitorMuted(muted: boolean): void {
  previewRef.value?.setMonitorMuted(muted)
}

function nudgeSelected(deltaX: number, deltaY: number): boolean {
  return previewRef.value?.nudgeSelected(deltaX, deltaY) ?? false
}

function cancelKeyboardNudge(): void {
  previewRef.value?.cancelKeyboardNudge?.()
}

function handlePlayingChange(value: boolean): void {
  playing.value = value
  emit('update:playing', value)
}

function handleScrub(ms: number): void {
  emit('seek-playhead', ms)
}

defineExpose({
  togglePlayback,
  playPlayback,
  pausePlayback,
  getPositionMs,
  setMonitorMuted,
  nudgeSelected,
  cancelKeyboardNudge,
})
</script>

<template>
  <div class="center-stage" :class="{ 'center-stage--portrait': portrait }">
    <header class="stage-head">
      <div class="stage-head__title">
        <span class="stage-kicker">SEQUENCE</span>
        <strong>{{ sequence.name }}</strong>
        <span class="stage-format">{{ sequenceFormatLabel }}</span>
      </div>
      <div class="stage-head__meta">
        <span class="stage-pill">{{ trackCount }} 轨</span>
        <span class="stage-pill">{{ itemCount }} 片段</span>
        <span v-if="draftMode" class="stage-pill stage-pill--draft">
          AI 草稿 r{{ draftRevision }} · 只读
        </span>
        <span v-else-if="conflict" class="stage-pill stage-pill--danger">冲突只读</span>
      </div>
    </header>

    <section class="preview-dock" aria-label="预览">
      <PreviewStage
        ref="previewRef"
        :project-id="projectId"
        :playhead-ms="playheadMs"
        :fps="fps"
        :sequence="sequence"
        :assets-by-id="assetsById"
        :fonts="fonts"
        :text-styles="textStyles"
        :default-style-id="defaultStyleId"
        :draft-mode="draftMode"
        :conflict="conflict"
        :recording-locked="Boolean(recordingLocked)"
        @update-playhead="emit('update-playhead', $event)"
        @seek-playhead="emit('seek-playhead', $event)"
        @show-shortcuts="emit('show-shortcuts')"
        @update:playing="handlePlayingChange"
      />
    </section>

    <PreviewTransportBar
      :playing="playing"
      :playhead-ms="playheadMs"
      :duration-ms="durationMs"
      :fps="fps"
      :hint="hint"
      :locked="Boolean(recordingLocked)"
      @toggle="togglePlayback"
      @scrub="handleScrub"
    />
  </div>
</template>

<style scoped>
.center-stage {
  display: flex;
  min-width: 0;
  min-height: 0;
  flex: 1 1 auto;
  flex-direction: column;
  overflow: hidden;
  background: var(--ed-stage);
  border: 1px solid var(--ed-line-strong);
  border-radius: 6px;
  box-shadow: 0 14px 30px -24px rgba(35, 28, 22, 0.8);
}

.stage-head {
  display: flex;
  min-width: 0;
  min-height: 32px;
  flex: 0 0 auto;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 0 12px;
  color: var(--paper-100);
  background: var(--ink-900);
  border-bottom: 1px solid #000;
}

.stage-head__title {
  display: flex;
  min-width: 0;
  align-items: baseline;
  gap: 8px;
}

.stage-kicker {
  color: rgba(246, 238, 221, 0.48);
  font-family: var(--font-mono);
  font-size: 8px;
  letter-spacing: 0.15em;
}

.stage-head__title strong {
  overflow: hidden;
  font-size: 12px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.stage-format {
  color: rgba(246, 238, 221, 0.6);
  font-family: var(--font-mono);
  font-size: 9px;
  white-space: nowrap;
}

.stage-head__meta {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 5px;
}

.stage-pill {
  padding: 1px 6px;
  color: rgba(246, 238, 221, 0.8);
  border: 1px solid rgba(246, 238, 221, 0.22);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 8px;
  white-space: nowrap;
}

.stage-pill--draft {
  color: var(--ink-900);
  background: var(--note-yellow);
  border-color: var(--note-yellow);
}

.stage-pill--danger {
  color: var(--paper-50);
  background: var(--thread-600);
  border-color: var(--thread-600);
}

.preview-dock {
  min-width: 0;
  min-height: 0;
  flex: 1 1 auto;
  overflow: visible;
  background: var(--ed-stage);
}

.preview-dock :deep(.preview-stage) {
  display: flex;
  height: 100%;
  min-height: 0;
  flex-direction: column;
  overflow: hidden;
  border: 0;
  border-radius: 0;
  background: var(--ed-stage);
}

.preview-dock :deep(.preview-head),
.preview-dock :deep(.transport),
.preview-dock :deep(.preview-foot) {
  display: none;
}

.preview-dock :deep(.video-stage) {
  position: relative;
  display: flex;
  height: auto !important;
  min-height: 0;
  flex: 1 1 auto;
  align-items: center;
  justify-content: center;
  overflow: visible;
  padding: 8px;
  background:
    radial-gradient(circle at 50% 44%, #2b241e 0%, var(--ed-stage) 68%) !important;
  border: 0 !important;
}

.preview-dock :deep(.preview-frame) {
  max-width: 100%;
  max-height: 100%;
  border: 0 !important;
  border-radius: 1px;
  box-shadow: 0 0 0 1px rgba(255, 250, 240, 0.1), 0 22px 44px rgba(0, 0, 0, 0.5);
}

.preview-dock :deep(.frame-play) {
  color: var(--paper-50) !important;
  background: var(--thread-600) !important;
  border: 1px solid rgba(255, 250, 240, 0.85) !important;
  border-radius: 999px !important;
}

@media (max-width: 1023px) {
  .center-stage {
    border: 0;
    border-bottom: 1px solid var(--ed-line-strong);
    border-radius: 0;
    box-shadow: none;
  }

  .preview-dock {
    height: 23dvh;
    min-height: 126px;
    flex: 0 0 auto;
  }

  /* 竖屏工作台自己控制预览高度：这里必须让出 flex: 1。 */
  .center-stage--portrait .preview-dock {
    height: auto;
    min-height: 0;
    flex: 1 1 auto;
  }

  .stage-head {
    padding: 0 8px;
  }

  .stage-kicker,
  .stage-format,
  .stage-head__meta .stage-pill:not(:last-child) {
    display: none;
  }

  .preview-dock :deep(.video-stage) {
    padding: 4px;
  }
}
</style>
