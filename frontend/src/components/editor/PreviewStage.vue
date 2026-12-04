<script setup lang="ts">
import { computed, nextTick, ref, watch, type CSSProperties } from 'vue'
import { VideoPlay } from '@element-plus/icons-vue'

import { getMediaContentUrl } from '@/api/projects'
import {
  isClipItem,
  isTextItem,
  type EditingAsset,
  type EditingItem,
  type EditingSequence,
  type EditingTextItem,
  type EditingTextStyle,
} from '@/types/editing'
import { formatTimecode } from '@/utils/time'

const props = defineProps<{
  projectId: string
  item: EditingItem | null
  asset: EditingAsset | null
  playheadMs: number
  fps: number
  trackType: 'video' | 'audio' | 'subtitle' | null
  sequence: EditingSequence | null
  assetsById: Record<string, EditingAsset>
  textStyles: EditingTextStyle[]
  defaultStyleId: string | null
}>()

const emit = defineEmits<{
  (event: 'update-playhead', ms: number): void
}>()

const videoRef = ref<HTMLVideoElement | null>(null)
const audioRef = ref<HTMLAudioElement | null>(null)
const playbackError = ref('')

const backgroundClip = computed(() => {
  if (!props.sequence) return null
  const track = props.sequence.tracks.find((entry) => entry.type === 'video')
  if (!track) return null
  return (
    track.items.find(
      (entry): entry is Extract<EditingItem, { kind: 'clip' }> =>
        isClipItem(entry) &&
        props.playheadMs >= entry.timeline_start_ms &&
        props.playheadMs < entry.timeline_end_ms,
    ) ?? null
  )
})

const playbackItem = computed<EditingItem | null>(() => {
  const item = props.item
  if (item && isClipItem(item)) return item
  if (item && isTextItem(item)) return backgroundClip.value
  if (item) return item
  return null
})

const playbackAsset = computed<EditingAsset | null>(() => {
  const item = playbackItem.value
  if (!item || !isClipItem(item)) return null
  return props.assetsById[item.source.asset_id] ?? null
})

const mediaId = computed(() => playbackAsset.value?.media_id ?? '')
const mediaUrl = computed(() =>
  mediaId.value ? getMediaContentUrl(props.projectId, mediaId.value) : '',
)
const offline = computed(() => playbackAsset.value?.availability === 'offline')

const isAudio = computed(
  () => props.item !== null && props.trackType === 'audio',
)

const playbackTrack = computed(() => {
  const item = playbackItem.value
  if (!item || !props.sequence) return null
  return (
    props.sequence.tracks.find((track) =>
      track.items.some((entry) => entry.id === item.id),
    ) ?? null
  )
})

const subtitleTrackHidden = computed(
  () =>
    props.sequence?.tracks.find((track) => track.type === 'subtitle')?.state
      .hidden ?? false,
)

const activeOverlay = computed<EditingTextItem | null>(() => {
  if (subtitleTrackHidden.value) return null
  if (props.item && isTextItem(props.item)) return props.item
  if (!props.sequence) return null
  const track = props.sequence.tracks.find((entry) => entry.type === 'subtitle')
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
    fontSize: `${Math.max(13, Math.round(style.font.size_px * 0.42))}px`,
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

const emptyState = computed(() => {
  if (!props.item) {
    return { title: '还没有选中片段', body: '点一个片段看看它的素材。' }
  }
  if (props.item && isTextItem(props.item) && !backgroundClip.value) {
    return { title: '', body: '' }
  }
  if (offline.value) {
    return { title: '素材离线', body: '素材离线，暂时不能预览。' }
  }
  if (!mediaId.value && !activeOverlay.value) {
    return { title: '没有可播放的视频', body: '这个素材缺少视频文件。' }
  }
  return { title: '', body: '' }
})

function mediaElement(): HTMLMediaElement | null {
  return isAudio.value ? audioRef.value : videoRef.value
}

function targetSourceMs(item: EditingItem): number {
  if (!isClipItem(item)) return 0
  const playhead = props.playheadMs
  const inside =
    playhead >= item.timeline_start_ms && playhead <= item.timeline_end_ms
  const target = inside
    ? item.source.in_ms + (playhead - item.timeline_start_ms)
    : item.source.in_ms
  return Math.min(item.source.out_ms, Math.max(item.source.in_ms, target))
}

function seekFromState(): void {
  const element = mediaElement()
  const item = playbackItem.value
  if (!element || !item || !isClipItem(item)) return
  if (element.readyState < 1) return
  const target = targetSourceMs(item) / 1000
  if (Math.abs(element.currentTime - target) > 0.05) {
    element.currentTime = target
  }
}

function handleLoadedMetadata(): void {
  const element = mediaElement()
  const item = playbackItem.value
  if (!element || !item || !isClipItem(item)) return
  element.currentTime = targetSourceMs(item) / 1000
}

function handleTimeUpdate(): void {
  const element = mediaElement()
  const item = playbackItem.value
  if (!element || !item || !isClipItem(item)) return
  const sourceMs = element.currentTime * 1000
  if (sourceMs >= item.source.out_ms - 1) {
    element.pause()
    if (sourceMs > item.source.out_ms) {
      element.currentTime = item.source.out_ms / 1000
    }
    emit('update-playhead', item.timeline_end_ms)
    return
  }
  const playhead = item.timeline_start_ms + (sourceMs - item.source.in_ms)
  emit(
    'update-playhead',
    Math.max(item.timeline_start_ms, Math.min(item.timeline_end_ms, playhead)),
  )
}

function handleError(): void {
  playbackError.value = '浏览器可能放不了这个视频，试试 MP4（H.264）格式吧。'
}

async function togglePlayback(): Promise<void> {
  const element = mediaElement()
  const item = playbackItem.value
  if (!element || !item || !isClipItem(item)) return
  if (element.paused) {
    if (element.currentTime * 1000 >= item.source.out_ms - 1) {
      element.currentTime = item.source.in_ms / 1000
    }
    try {
      await element.play()
    } catch {
      playbackError.value = '浏览器没能播放这段素材，可以试试 MP4（H.264）。'
    }
  } else {
    element.pause()
  }
}

watch(
  () => [
    props.item?.id,
    playbackItem.value?.id,
    playbackItem.value && isClipItem(playbackItem.value)
      ? playbackItem.value.source.in_ms
      : null,
    playbackItem.value && isClipItem(playbackItem.value)
      ? playbackItem.value.source.out_ms
      : null,
    mediaId.value,
    isAudio.value,
  ],
  () => {
    playbackError.value = ''
    void nextTick(() => {
      mediaElement()?.pause()
      seekFromState()
    })
  },
)

watch(
  () => props.playheadMs,
  (value) => {
    const element = mediaElement()
    const item = playbackItem.value
    if (!element || !item || !isClipItem(item) || !element.paused) return
    if (element.readyState < 1) return
    const targetMs = item.source.in_ms + (value - item.timeline_start_ms)
    if (targetMs < item.source.in_ms || targetMs > item.source.out_ms) return
    const target = targetMs / 1000
    if (Math.abs(element.currentTime - target) > 0.05) {
      element.currentTime = target
    }
  },
)

defineExpose({ togglePlayback })
</script>

<template>
  <section class="preview-stage">
    <header class="preview-head">
      <div>
        <h2>片段预览</h2>
        <p>当前预览选中片段，不是整条时间线。</p>
      </div>
      <span v-if="item" class="preview-badge">
        <el-icon><VideoPlay /></el-icon>
        {{ item.kind === 'text' ? '字幕' : isAudio ? '音频' : '视频' }}
        · {{ formatTimecode(item.timeline_start_ms, fps) }}
      </span>
    </header>

    <div class="video-stage">
      <video
        v-if="playbackItem && mediaUrl && !offline && !isAudio"
        :key="mediaUrl"
        ref="videoRef"
        class="video-player"
        :src="mediaUrl"
        controls
        preload="metadata"
        playsinline
        :muted="playbackTrack?.state.muted ?? false"
        @loadedmetadata="handleLoadedMetadata"
        @timeupdate="handleTimeUpdate"
        @error="handleError"
      ></video>

      <div v-else-if="isAudio && mediaUrl && !offline" class="audio-stage">
        <span class="audio-icon">
          <el-icon :size="26"><VideoPlay /></el-icon>
        </span>
        <strong>{{ playbackAsset?.name }}</strong>
        <p>音频片段预览，当前只播放这条素材的音轨。</p>
        <audio
          :key="mediaUrl"
          ref="audioRef"
          class="audio-player"
          :src="mediaUrl"
          controls
          preload="metadata"
          :muted="playbackTrack?.state.muted ?? false"
          @loadedmetadata="handleLoadedMetadata"
          @timeupdate="handleTimeUpdate"
          @error="handleError"
        ></audio>
      </div>

      <div
        v-else-if="item && item.kind === 'text' && !backgroundClip"
        class="text-only-stage"
      >
        <span class="text-stage-hint">字幕预览</span>
      </div>

      <div v-else class="preview-empty">
        <span class="empty-icon">
          <el-icon :size="22"><VideoPlay /></el-icon>
        </span>
        <h3>{{ emptyState.title }}</h3>
        <p>{{ emptyState.body }}</p>
      </div>

      <div
        v-if="playbackTrack?.state.hidden"
        class="track-hidden"
      >
        轨道已隐藏，预览不显示画面
      </div>

      <div
        v-if="activeOverlay"
        class="subtitle-overlay"
        :style="overlayStyle"
      >
        {{ activeOverlay.text.content }}
      </div>

      <div v-if="playbackError" class="playback-error">{{ playbackError }}</div>
    </div>

    <footer class="preview-foot">
      <span v-if="item && playbackAsset" class="foot-name" :title="playbackAsset.name">
        {{ playbackAsset.name }}
      </span>
      <span v-else-if="item && item.kind === 'text'" class="foot-empty">
        字幕片段预览
      </span>
      <span v-else class="foot-empty">选中片段后在这里预览</span>
      <span class="foot-note">只预览选中片段</span>
    </footer>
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
  position: relative;
  display: grid;
  overflow: hidden;
  min-height: 240px;
  aspect-ratio: 16 / 9;
  place-items: center;
  background: #1d2522;
}

.video-player {
  width: 100%;
  height: 100%;
  object-fit: contain;
  background: #1d2522;
}

.audio-stage {
  display: flex;
  align-items: center;
  flex-direction: column;
  gap: 8px;
  padding: 28px 24px;
  color: #d7e2dc;
  text-align: center;
}

.audio-icon {
  display: grid;
  width: 52px;
  height: 52px;
  place-items: center;
  border-radius: 50%;
  color: #1d2522;
  background: var(--butter);
}

.audio-stage strong {
  font-size: 15px;
}

.audio-stage p {
  color: #98a8a0;
  font-size: 11px;
}

.audio-player {
  width: min(420px, 80%);
  margin-top: 6px;
}

.text-only-stage {
  display: grid;
  width: 100%;
  height: 100%;
  place-items: center;
  background: #26322d;
}

.text-stage-hint {
  color: #98a8a0;
  font-size: 11px;
}

.preview-empty {
  display: flex;
  align-items: center;
  flex-direction: column;
  padding: 28px 20px;
  text-align: center;
}

.empty-icon {
  display: grid;
  width: 46px;
  height: 46px;
  margin-bottom: 10px;
  place-items: center;
  border-radius: 50%;
  color: var(--ember);
  background: #ffffff;
}

.preview-empty h3 {
  color: var(--text-soft);
  font-family: var(--font-display);
  font-size: 16px;
  font-weight: 700;
}

.preview-empty p {
  margin-top: 3px;
  color: var(--faint);
  font-size: 11px;
}

.subtitle-overlay {
  position: absolute;
  z-index: 4;
  max-width: 82%;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  pointer-events: none;
}

.track-hidden {
  position: absolute;
  top: 10px;
  left: 50%;
  z-index: 5;
  padding: 4px 9px;
  border-radius: 999px;
  color: #d7e2dc;
  font-size: 10px;
  background: rgba(38, 50, 45, 0.72);
  transform: translateX(-50%);
}

.playback-error {
  position: absolute;
  right: 12px;
  bottom: 12px;
  left: 12px;
  padding: 7px 10px;
  border-radius: 9px;
  color: #b55f54;
  font-size: 10px;
  text-align: center;
  background: #fdf4f2;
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
</style>