<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { VideoPlay } from '@element-plus/icons-vue'

import { getMediaContentUrl } from '@/api/projects'
import type { EditingAsset, EditingItem } from '@/types/editing'
import { formatTimecode } from '@/utils/time'

const props = defineProps<{
  projectId: string
  item: EditingItem | null
  asset: EditingAsset | null
  playheadMs: number
  fps: number
}>()

const emit = defineEmits<{
  (event: 'update-playhead', ms: number): void
}>()

const videoRef = ref<HTMLVideoElement | null>(null)
const playbackError = ref('')

const mediaId = computed(() => props.asset?.media_id ?? '')
const offline = computed(() => props.asset?.availability === 'offline')
const videoUrl = computed(() =>
  mediaId.value ? getMediaContentUrl(props.projectId, mediaId.value) : '',
)

const emptyState = computed(() => {
  if (!props.item) {
    return { title: '还没有选中片段', body: '点一个片段看看它的素材。' }
  }
  if (offline.value) {
    return { title: '素材离线', body: '素材离线，暂时不能预览。' }
  }
  return { title: '没有可播放的视频', body: '这个素材缺少视频文件。' }
})

function targetSourceMs(item: EditingItem): number {
  const playhead = props.playheadMs
  const inside =
    playhead >= item.timeline_start_ms && playhead <= item.timeline_end_ms
  const target = inside
    ? item.source.in_ms + (playhead - item.timeline_start_ms)
    : item.source.in_ms
  return Math.min(item.source.out_ms, Math.max(item.source.in_ms, target))
}

function seekFromState(): void {
  const video = videoRef.value
  const item = props.item
  if (!video || !item) return
  if (video.readyState < 1) return
  const target = targetSourceMs(item) / 1000
  if (Math.abs(video.currentTime - target) > 0.05) {
    video.currentTime = target
  }
}

function handleLoadedMetadata(): void {
  const video = videoRef.value
  const item = props.item
  if (!video || !item) return
  video.currentTime = targetSourceMs(item) / 1000
}

function handleTimeUpdate(): void {
  const video = videoRef.value
  const item = props.item
  if (!video || !item) return

  const sourceMs = video.currentTime * 1000
  if (sourceMs >= item.source.out_ms - 1) {
    video.pause()
    if (sourceMs > item.source.out_ms) {
      video.currentTime = item.source.out_ms / 1000
    }
    emit('update-playhead', item.timeline_end_ms)
    return
  }
  const playhead =
    item.timeline_start_ms + (sourceMs - item.source.in_ms)
  emit(
    'update-playhead',
    Math.max(item.timeline_start_ms, Math.min(item.timeline_end_ms, playhead)),
  )
}

function handleError(): void {
  playbackError.value = '浏览器可能放不了这个视频，试试 MP4（H.264）格式吧。'
}

async function togglePlayback(): Promise<void> {
  const video = videoRef.value
  const item = props.item
  if (!video || !item) return
  if (video.paused) {
    if (video.currentTime * 1000 >= item.source.out_ms - 1) {
      video.currentTime = item.source.in_ms / 1000
    }
    try {
      await video.play()
    } catch {
      playbackError.value = '浏览器没能播放这段素材，可以试试 MP4（H.264）。'
    }
  } else {
    video.pause()
  }
}

watch(
  () => [props.item?.id, props.item?.source.in_ms, props.item?.source.out_ms, mediaId.value],
  () => {
    playbackError.value = ''
    void nextTick(() => {
      videoRef.value?.pause()
      seekFromState()
    })
  },
)

watch(
  () => props.playheadMs,
  (value) => {
    const video = videoRef.value
    const item = props.item
    if (!video || !item || !video.paused || video.readyState < 1) return
    const targetMs = item.source.in_ms + (value - item.timeline_start_ms)
    if (targetMs < item.source.in_ms || targetMs > item.source.out_ms) return
    const target = targetMs / 1000
    if (Math.abs(video.currentTime - target) > 0.05) {
      video.currentTime = target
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
        {{ formatTimecode(item.source.in_ms, fps) }} - {{ formatTimecode(item.source.out_ms, fps) }}
      </span>
    </header>

    <div class="video-stage">
      <video
        v-if="item && videoUrl && !offline"
        :key="videoUrl"
        ref="videoRef"
        class="video-player"
        :src="videoUrl"
        controls
        preload="metadata"
        playsinline
        @loadedmetadata="handleLoadedMetadata"
        @timeupdate="handleTimeUpdate"
        @error="handleError"
      ></video>

      <div v-else class="preview-empty">
        <span class="empty-icon">
          <el-icon :size="22"><VideoPlay /></el-icon>
        </span>
        <h3>{{ emptyState.title }}</h3>
        <p>{{ emptyState.body }}</p>
      </div>

      <div v-if="playbackError" class="playback-error">{{ playbackError }}</div>
    </div>

    <footer class="preview-foot">
      <span v-if="item && asset" class="foot-name" :title="asset.name">{{ asset.name }}</span>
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