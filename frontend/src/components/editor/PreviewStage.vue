<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch, type CSSProperties } from 'vue'
import { VideoPause, VideoPlay } from '@element-plus/icons-vue'

import EditorContextMenu, {
  type ContextMenuItem,
} from '@/components/editor/EditorContextMenu.vue'
import { useTimelinePlayer } from '@/composables/useTimelinePlayer'
import {
  isTextItem,
  type EditingAsset,
  type EditingClipItem,
  type EditingSequence,
  type EditingTextItem,
  type EditingTextStyle,
} from '@/types/editing'
import { formatTimecode } from '@/utils/time'

const props = defineProps<{
  projectId: string
  playheadMs: number
  fps: number
  sequence: EditingSequence | null
  assetsById: Record<string, EditingAsset>
  textStyles: EditingTextStyle[]
  defaultStyleId: string | null
}>()

const emit = defineEmits<{
  (event: 'update-playhead', ms: number): void
  (event: 'seek-playhead', ms: number): void
  (event: 'show-shortcuts'): void
}>()

const playbackError = ref('')

const {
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
} = useTimelinePlayer({
  projectId: () => props.projectId,
  sequence: () => props.sequence,
  assetsById: () => props.assetsById,
  playheadMs: () => props.playheadMs,
  onPlayhead: (ms) => emit('update-playhead', ms),
  onError: (message) => {
    playbackError.value = message
  },
})

const activeItem = computed(() => activeVideoItem())
const activeAsset = computed<EditingAsset | null>(() => {
  const item = activeItem.value
  if (!item) return null
  return props.assetsById[item.source.asset_id] ?? null
})
const duration = computed(() => Math.max(0, durationMs()))
const canPlay = computed(() => duration.value > 0)

const videoTrackHidden = computed(
  () =>
    props.sequence?.tracks.find((track) => track.type === 'video')?.state
      .hidden ?? false,
)

const subtitleTrack = computed(
  () => props.sequence?.tracks.find((track) => track.type === 'subtitle') ?? null,
)
const subtitleTrackHidden = computed(
  () => subtitleTrack.value?.state.hidden ?? false,
)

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

const loadingFrame = computed(
  () =>
    Boolean(activeItem.value) &&
    !videoTrackHidden.value &&
    !mediaUnavailable.value &&
    visibleVideoIndex.value < 0,
)

const activeOverlay = computed<EditingTextItem | null>(() => {
  if (subtitleTrackHidden.value) return null
  const track = subtitleTrack.value
  if (!track) return null
  return (
    track.items.find(
      (entry): entry is EditingTextItem =>
        isTextItem(entry) &&
        entry.enabled &&
        props.playheadMs >= entry.timeline_start_ms &&
        props.playheadMs < entry.timeline_end_ms,
    ) ?? null
  )
})

const progressPercent = computed(() => {
  if (duration.value <= 0) return 0
  return Math.min(100, Math.max(0, (props.playheadMs / duration.value) * 100))
})

// --- Frame sizing ---------------------------------------------------------

const frameRef = ref<HTMLDivElement | null>(null)
const frameWidth = ref(0)
let frameObserver: ResizeObserver | null = null

const frameStyle = computed<CSSProperties>(() => {
  const width = props.sequence?.format.width ?? 1920
  const height = props.sequence?.format.height ?? 1080
  return { aspectRatio: `${width} / ${height}` }
})

const frameScale = computed(() => {
  const designWidth = props.sequence?.format.width ?? 1920
  if (frameWidth.value > 0) return frameWidth.value / designWidth
  return 0.45
})

onMounted(() => {
  const element = frameRef.value
  if (!element) return
  frameWidth.value = element.clientWidth
  frameObserver = new ResizeObserver((entries) => {
    const entry = entries[0]
    if (entry) frameWidth.value = entry.contentRect.width
  })
  frameObserver.observe(element)
})

onBeforeUnmount(() => {
  frameObserver?.disconnect()
  frameObserver = null
})

watch(
  () => activeItem.value?.id,
  () => {
    playbackError.value = ''
  },
)

// --- Subtitle style -------------------------------------------------------

const overlayStyle = computed<CSSProperties>(() => {
  const overlay = activeOverlay.value
  const style =
    props.textStyles.find((entry) => entry.id === overlay?.text.style_id) ??
    props.textStyles.find((entry) => entry.id === props.defaultStyleId) ??
    props.textStyles[0]
  if (!style) return {}
  const anchorTransform =
    style.position.anchor === 'left'
      ? 'translate(0, -50%)'
      : style.position.anchor === 'right'
        ? 'translate(-100%, -50%)'
        : 'translate(-50%, -50%)'
  return {
    left: `${style.position.x_pct}%`,
    top: `${style.position.y_pct}%`,
    transform: anchorTransform,
    color: style.fill.color,
    opacity: String(style.fill.opacity),
    fontSize: `${Math.max(12, Math.round(style.font.size_px * frameScale.value))}px`,
    fontWeight: String(style.font.weight),
    fontStyle: style.font.italic ? 'italic' : 'normal',
    fontFamily: style.font.family,
    textShadow: `${style.stroke.width_px}px 0 ${style.stroke.color}, -${style.stroke.width_px}px 0 ${style.stroke.color}, 0 ${style.stroke.width_px}px ${style.stroke.color}, 0 -${style.stroke.width_px}px ${style.stroke.color}`,
    background: `rgba(0, 0, 0, ${style.background.opacity})`,
    padding: `${style.background.padding_px}px`,
    textAlign: style.alignment as CSSProperties['textAlign'],
    lineHeight: String(style.line_height),
  }
})

// --- Transport ------------------------------------------------------------

let resumeAfterScrub = false

function beginScrub(): void {
  resumeAfterScrub = isPlaying.value
  if (isPlaying.value) pause()
}

function handleScrubInput(event: Event): void {
  const target = event.target as HTMLInputElement | null
  if (!target) return
  emit('seek-playhead', Number(target.value))
}

function endScrub(): void {
  if (resumeAfterScrub) play()
  resumeAfterScrub = false
}

function handleFrameClick(): void {
  if (canPlay.value) toggle()
}

const menuVisible = ref(false)
const menuX = ref(0)
const menuY = ref(0)
const menuItems = ref<ContextMenuItem[]>([])

function openPreviewMenu(event: MouseEvent): void {
  event.preventDefault()
  event.stopPropagation()
  menuItems.value = [
    { id: 'toggle', label: isPlaying.value ? '暂停播放' : '播放时间线', hint: '空格', disabled: !canPlay.value },
    { id: 'restart', label: '回到时间线开头', disabled: !canPlay.value },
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

defineExpose({ togglePlayback: toggle, pausePlayback: pause })
</script>

<template>
  <section class="preview-stage">
    <header class="preview-head">
      <div>
        <h2>时间线预览</h2>
        <p>按时间线连续播放：画面来自 V1，声音来自 A1。</p>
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

    <div class="video-stage">
      <div
        ref="frameRef"
        class="preview-frame"
        :style="frameStyle"
        @click="handleFrameClick"
        @contextmenu.stop.prevent="openPreviewMenu"
      >
        <video
          v-for="(_slot, index) in videoSlots"
          :key="`video-${index}`"
          :ref="(el) => setVideoEl(index, el)"
          class="video-layer"
          :class="{ 'video-layer--visible': index === visibleVideoIndex }"
          muted
          playsinline
          preload="auto"
          @loadedmetadata="handleVideoMetadata(index)"
          @canplay="handleVideoCanPlay(index)"
          @error="handleVideoError(index)"
        ></video>

        <div v-if="loadingFrame" class="frame-hint">正在加载画面…</div>

        <div v-else-if="mediaUnavailable && activeItem" class="frame-hint">
          当前画面素材离线，播放会跳过画面。
        </div>

        <div v-else-if="videoTrackHidden" class="frame-hint frame-hint--top">
          V1 已隐藏，画面不显示
        </div>

        <div v-if="timelineEmpty" class="frame-empty">
          <span class="empty-icon">
            <el-icon :size="22"><VideoPlay /></el-icon>
          </span>
          <h3>时间线还是空的</h3>
          <p>从左侧素材池把视频拖到 V1，或用“加入时间线”。</p>
        </div>

        <div
          v-if="activeOverlay"
          class="subtitle-overlay"
          :style="overlayStyle"
        >
          {{ activeOverlay.text.content }}
        </div>

        <button
          v-if="!isPlaying && canPlay && !timelineEmpty"
          type="button"
          class="frame-play"
          aria-label="播放时间线"
          @click.stop="play"
        >
          <el-icon :size="22"><VideoPlay /></el-icon>
        </button>

        <div v-if="playbackError" class="playback-error">{{ playbackError }}</div>
      </div>
    </div>

    <div class="transport">
      <button
        type="button"
        class="transport-play"
        :disabled="!canPlay"
        :aria-label="isPlaying ? '暂停' : '播放'"
        :title="isPlaying ? '暂停（空格）' : '播放（空格）'"
        @click="toggle"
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
        :disabled="!canPlay"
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
      <span class="foot-note">V1 画面 · A1 声音 · 连续播放</span>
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
  justify-content: center;
  padding: 10px;
  background: #121815;
}

.preview-frame {
  position: relative;
  width: 100%;
  overflow: hidden;
  background: #0c110f;
  cursor: pointer;
}

.video-layer {
  position: absolute;
  inset: 0;
  display: block;
  width: 100%;
  height: 100%;
  object-fit: contain;
  opacity: 0;
  pointer-events: none;
  transition: opacity 90ms linear;
}

.video-layer--visible {
  opacity: var(--video-opacity, 1);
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

.subtitle-overlay {
  position: absolute;
  z-index: 4;
  max-width: 82%;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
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
</style>