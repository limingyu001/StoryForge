<script setup lang="ts">
import { computed } from 'vue'
import { VideoPause, VideoPlay } from '@element-plus/icons-vue'

import { formatTimecode } from '@/utils/time'

const props = defineProps<{
  playing: boolean
  playheadMs: number
  durationMs: number
  fps: number
  hint: string
  locked?: boolean
}>()

const emit = defineEmits<{
  (event: 'toggle'): void
  (event: 'scrub', ms: number): void
}>()

const progressStyle = computed(() => ({
  '--progress': `${
    props.durationMs
      ? Math.min(100, Math.max(0, (props.playheadMs / props.durationMs) * 100))
      : 0
  }%`,
}))

const playbackDisabled = computed(() => !props.durationMs || Boolean(props.locked))

function handleScrub(event: Event): void {
  if (props.locked) return
  const value = Number((event.target as HTMLInputElement).value)
  if (!Number.isFinite(value)) return
  emit('scrub', value)
}
</script>

<template>
  <div class="stage-bar">
    <button
      type="button"
      class="stage-play"
      :disabled="playbackDisabled"
      :aria-label="playing ? '暂停' : '播放'"
      :title="playing ? '暂停（空格）' : '播放（空格）'"
      @click="emit('toggle')"
    >
      <el-icon :size="15">
        <VideoPause v-if="playing" />
        <VideoPlay v-else />
      </el-icon>
    </button>
    <div class="stage-time">
      <strong>{{ formatTimecode(playheadMs, fps) }}</strong>
      <span>/ {{ formatTimecode(durationMs, fps) }}</span>
    </div>
    <input
      class="stage-scrub"
      type="range"
      min="0"
      :max="Math.max(1, durationMs)"
      step="1"
      :value="playheadMs"
      :disabled="playbackDisabled"
      aria-label="播放进度"
      :style="progressStyle"
      @input="handleScrub"
    />
    <span class="stage-hint">
      {{ hint }}
    </span>
  </div>
</template>

<style scoped>
.stage-bar {
  display: flex;
  min-width: 0;
  min-height: 38px;
  flex: 0 0 auto;
  align-items: center;
  gap: 10px;
  padding: 0 12px;
  background: var(--paper-100);
  border-top: 1px solid rgba(35, 28, 22, 0.55);
  border-bottom: 1px solid var(--ed-line-strong);
}

.stage-play {
  display: grid;
  width: 28px;
  height: 28px;
  flex: 0 0 auto;
  padding: 0;
  place-items: center;
  color: var(--paper-50);
  background: var(--thread-600);
  border: 1px solid var(--thread-700);
  border-radius: 50%;
  box-shadow: 0 2px 0 rgba(35, 28, 22, 0.45);
}

.stage-play:hover:not(:disabled) {
  background: var(--ink-900);
  border-color: var(--ink-900);
}

.stage-play:disabled {
  cursor: not-allowed;
  opacity: 0.4;
}

.stage-time {
  display: flex;
  flex: 0 0 auto;
  align-items: baseline;
  gap: 4px;
  font-family: var(--font-mono);
  white-space: nowrap;
}

.stage-time strong {
  color: var(--ink-900);
  font-size: 12px;
  font-weight: 700;
}

.stage-time span {
  color: var(--ink-500);
  font-size: 10px;
}

.stage-scrub {
  height: 6px;
  min-width: 30px;
  flex: 1 1 auto;
  appearance: none;
  background: linear-gradient(
    90deg,
    var(--thread-600) var(--progress, 0%),
    var(--paper-300) var(--progress, 0%)
  );
  border: 0;
  border-radius: 999px;
  cursor: pointer;
}

.stage-scrub::-webkit-slider-thumb {
  width: 13px;
  height: 13px;
  appearance: none;
  background: var(--paper-50);
  border: 2px solid var(--thread-600);
  border-radius: 50%;
  box-shadow: 0 1px 2px rgba(35, 28, 22, 0.35);
}

.stage-scrub::-moz-range-thumb {
  width: 13px;
  height: 13px;
  background: var(--paper-50);
  border: 2px solid var(--thread-600);
  border-radius: 50%;
}

.stage-hint {
  max-width: 210px;
  flex: 0 1 auto;
  overflow: hidden;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 9px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

@media (max-width: 1280px) {
  .stage-hint {
    display: none;
  }
}

@media (max-width: 1023px) {
  .stage-bar {
    min-height: 36px;
    gap: 6px;
    padding: 0 8px;
  }

  .stage-play {
    width: 26px;
    height: 26px;
  }

  .stage-time strong {
    font-size: 11px;
  }

  .stage-time span {
    display: none;
  }
}

/* 手机：播放键和进度条按触控尺寸放大 */
@media (max-width: 767px) {
  .stage-bar {
    min-height: 54px;
    gap: 10px;
    padding: 0 10px;
  }

  .stage-play {
    width: 44px;
    height: 44px;
  }

  .stage-play :deep(.el-icon) {
    font-size: 20px;
  }

  .stage-scrub {
    height: 10px;
  }

  .stage-scrub::-webkit-slider-thumb {
    width: 22px;
    height: 22px;
  }

  .stage-scrub::-moz-range-thumb {
    width: 22px;
    height: 22px;
  }

  .stage-time strong {
    font-size: 14px;
  }
}

</style>
