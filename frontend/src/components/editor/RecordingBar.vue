<script setup lang="ts">
import {
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  watch,
} from 'vue'
import { computeWaveformBars } from '@/composables/useRecordingSession'
import type {
  RecordingPhase,
  RecordingTakeView,
} from '@/composables/useRecordingSession'
import { formatDuration } from '@/utils/time'

const props = withDefaults(
  defineProps<{
    phase: RecordingPhase
    elapsedMs?: number
    level?: number
    peaks?: number[]
    take?: RecordingTakeView | null
    latencyMs?: number
    latencyCalibrated?: boolean
    calibrating?: boolean
    monitorMuted?: boolean
    name?: string
    errorMessage?: string | null
  }>(),
  {
    elapsedMs: 0,
    level: 0,
    peaks: () => [],
    take: null,
    latencyMs: 0,
    latencyCalibrated: false,
    calibrating: false,
    monitorMuted: true,
    name: '',
    errorMessage: null,
  },
)

const emit = defineEmits<{
  (event: 'start'): void
  (event: 'pause'): void
  (event: 'resume'): void
  (event: 'stop'): void
  (event: 'cancel'): void
  (event: 'retake'): void
  (event: 'save'): void
  (event: 'calibrate'): void
  (event: 'change-latency', value: number): void
  (event: 'change-name', value: string): void
  (event: 'change-monitor', value: boolean): void
}>()

const rootRef = ref<HTMLDivElement | null>(null)
const liveCanvasRef = ref<HTMLCanvasElement | null>(null)
const previewCanvasRef = ref<HTMLCanvasElement | null>(null)
let liveRaf = 0
let previewRaf = 0
let resizeObserver: ResizeObserver | null = null

const LIVE_HEIGHT = 40
const PREVIEW_HEIGHT = 48
const WAVE_COLOR = '#b63a2e'

const nameInvalid = () => props.name.trim().length === 0
const saveDisabled = () =>
  props.phase === 'saving' || props.name.trim().length === 0

function clampLevel(value: number): number {
  if (!Number.isFinite(value) || value <= 0) return 0
  return Math.min(1, Math.max(0, value))
}

function canvasCssWidth(canvas: HTMLCanvasElement): number {
  const width = canvas.clientWidth || canvas.parentElement?.clientWidth || 480
  return Math.max(120, Math.round(width))
}

function drawBars(
  canvas: HTMLCanvasElement,
  cssHeight: number,
  bars: number[],
): void {
  if (typeof window === 'undefined') return
  const ctx = canvas.getContext('2d')
  if (!ctx) return
  const dpr = Math.min(3, window.devicePixelRatio || 1)
  const cssWidth = canvasCssWidth(canvas)
  const pixelWidth = Math.max(1, Math.round(cssWidth * dpr))
  const pixelHeight = Math.max(1, Math.round(cssHeight * dpr))
  if (canvas.width !== pixelWidth) canvas.width = pixelWidth
  if (canvas.height !== pixelHeight) canvas.height = pixelHeight
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  ctx.clearRect(0, 0, cssWidth, cssHeight)
  if (!bars.length) return
  const slot = cssWidth / bars.length
  const barWidth = Math.max(1, slot * 0.6)
  const mid = cssHeight / 2
  ctx.fillStyle = WAVE_COLOR
  for (let index = 0; index < bars.length; index += 1) {
    const peak = clampLevel(bars[index])
    const height = Math.max(1, peak * (cssHeight - 2))
    ctx.fillRect(index * slot + (slot - barWidth) / 2, mid - height / 2, barWidth, height)
  }
}

function drawLive(): void {
  const canvas = liveCanvasRef.value
  if (!canvas) return
  const barCount = Math.max(32, Math.floor(canvasCssWidth(canvas) / 4))
  drawBars(canvas, LIVE_HEIGHT, computeWaveformBars(props.peaks, barCount, true))
}

function drawPreview(): void {
  const canvas = previewCanvasRef.value
  const take = props.take
  if (!canvas || !take) return
  const barCount = Math.max(32, Math.floor(canvasCssWidth(canvas) / 4))
  drawBars(canvas, PREVIEW_HEIGHT, computeWaveformBars(take.peaks, barCount, false))
}

function scheduleLiveDraw(): void {
  if (typeof window === 'undefined' || typeof requestAnimationFrame !== 'function') {
    return
  }
  if (liveRaf) return
  liveRaf = requestAnimationFrame(() => {
    liveRaf = 0
    drawLive()
  })
}

function schedulePreviewDraw(): void {
  if (typeof window === 'undefined' || typeof requestAnimationFrame !== 'function') {
    return
  }
  if (previewRaf) return
  previewRaf = requestAnimationFrame(() => {
    previewRaf = 0
    drawPreview()
  })
}

watch(
  () => props.peaks,
  () => {
    if (props.phase === 'recording' || props.phase === 'paused') {
      scheduleLiveDraw()
    }
  },
)

watch(
  () => props.take?.peaks,
  () => {
    schedulePreviewDraw()
  },
)

watch(
  () => props.phase,
  (phase) => {
    void nextTick(() => {
      if (phase === 'recording' || phase === 'paused') drawLive()
      else if (phase === 'preview' || phase === 'saving') drawPreview()
    })
  },
)

onMounted(() => {
  drawLive()
  drawPreview()
  if (typeof ResizeObserver !== 'undefined') {
    resizeObserver = new ResizeObserver(() => {
      drawLive()
      drawPreview()
    })
    if (rootRef.value) resizeObserver.observe(rootRef.value)
  }
})

// 根节点只在录音相关阶段（requesting 之后）才渲染，出现时补挂监听并重绘波形。
watch(rootRef, (element, previous) => {
  if (previous) resizeObserver?.unobserve(previous)
  if (!element) return
  resizeObserver?.observe(element)
  void nextTick(() => {
    drawLive()
    drawPreview()
  })
})

onBeforeUnmount(() => {
  if (liveRaf && typeof cancelAnimationFrame === 'function') {
    cancelAnimationFrame(liveRaf)
  }
  if (previewRaf && typeof cancelAnimationFrame === 'function') {
    cancelAnimationFrame(previewRaf)
  }
  liveRaf = 0
  previewRaf = 0
  resizeObserver?.disconnect()
  resizeObserver = null
})

function handleNameInput(event: Event): void {
  emit('change-name', (event.target as HTMLInputElement).value)
}

function handleMonitorChange(event: Event): void {
  emit('change-monitor', (event.target as HTMLInputElement).checked)
}
</script>

<template>
  <!-- 空闲时不渲染整条工具栏：入口只有时间线工具栏上的麦克风按钮，避免重复按钮和多余控件白占高度 -->
  <div
    v-if="phase !== 'idle'"
    ref="rootRef"
    class="recording-bar"
    :data-phase="phase"
    aria-label="录音"
  >
    <template v-if="phase === 'requesting'">
      <span class="recording-requesting">正在请求麦克风权限…</span>
      <div class="recording-actions">
        <button type="button" class="recording-btn" disabled>录音</button>
        <button type="button" class="recording-btn" disabled>取消</button>
      </div>
    </template>

    <template v-else-if="phase === 'recording' || phase === 'paused'">
      <span
        class="recording-dot"
        :class="{ 'recording-dot--paused': phase === 'paused' }"
        aria-hidden="true"
      ></span>
      <span class="recording-timer">{{ formatDuration(elapsedMs) }}</span>
      <span class="recording-status">
        {{ phase === 'paused' ? '已暂停' : '录音中' }}
      </span>
      <div
        class="recording-level"
        :aria-label="`输入电平 ${Math.round(clampLevel(level) * 100)}%`"
      >
        <span
          :style="{
            width: `${Math.round(clampLevel(level) * 100)}%`,
          }"
        ></span>
      </div>
      <canvas
        ref="liveCanvasRef"
        class="recording-wave"
        width="480"
        height="40"
        aria-hidden="true"
      ></canvas>
      <label class="recording-toggle">
        <input
          type="checkbox"
          :checked="monitorMuted"
          aria-label="静音原声"
          @change="handleMonitorChange"
        />
        <span>静音原声</span>
      </label>
      <span v-if="!monitorMuted" class="recording-hint recording-hint--warn">
        监听原声请戴耳机防回声
      </span>
      <div class="recording-actions">
        <button
          v-if="phase === 'recording'"
          type="button"
          class="recording-btn"
          @click="emit('pause')"
        >
          暂停
        </button>
        <button
          v-else
          type="button"
          class="recording-btn"
          @click="emit('resume')"
        >
          继续
        </button>
        <button
          type="button"
          class="recording-btn recording-btn--primary"
          @click="emit('stop')"
        >
          停止
        </button>
        <button type="button" class="recording-btn" @click="emit('cancel')">
          取消
        </button>
      </div>
    </template>

    <template v-else>
      <div class="recording-preview">
        <canvas
          ref="previewCanvasRef"
          class="recording-wave recording-wave--preview"
          width="480"
          height="48"
          aria-hidden="true"
        ></canvas>
        <audio
          v-if="take && take.previewUrl"
          class="recording-audio"
          controls
          :src="take.previewUrl"
        ></audio>
        <span v-if="take" class="recording-duration">
          时长 {{ formatDuration(take.durationMs) }}
        </span>
      </div>
      <label class="recording-name">
        <span>名称</span>
        <input
          type="text"
          maxlength="80"
          :value="name"
          :disabled="phase === 'saving'"
          placeholder="录音名称"
          aria-label="录音名称"
          @input="handleNameInput"
        />
      </label>
      <p v-if="nameInvalid()" class="recording-error" role="alert">
        录音名称不能为空
      </p>
      <div class="recording-actions">
        <button
          type="button"
          class="recording-btn recording-btn--primary"
          :disabled="saveDisabled()"
          @click="emit('save')"
        >
          {{ phase === 'saving' ? '正在保存…' : '保存并落轨' }}
        </button>
        <button
          type="button"
          class="recording-btn"
          :disabled="phase === 'saving'"
          @click="emit('retake')"
        >
          重录
        </button>
        <button
          type="button"
          class="recording-btn"
          :disabled="phase === 'saving'"
          @click="emit('cancel')"
        >
          取消
        </button>
      </div>
    </template>

    <p v-if="errorMessage" class="recording-error" role="alert">
      {{ errorMessage }}
    </p>
  </div>
</template>

<style scoped>
.recording-bar {
  display: flex;
  flex: 0 0 auto;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 10px;
  min-height: 36px;
  padding: 4px 10px;
  color: var(--ink-800, var(--ink-900));
  background: var(--paper-50);
  border-bottom: 1px solid var(--ed-line);
  font-size: 11px;
}

.recording-group {
  display: flex;
  min-width: 0;
  flex: 0 0 auto;
  align-items: center;
  gap: 6px;
}

.recording-latency {
  flex: 1 1 auto;
  flex-wrap: wrap;
}

.recording-label {
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 9px;
  letter-spacing: 0.08em;
  white-space: nowrap;
}

.recording-latency__value {
  color: var(--ink-900);
  font-family: var(--font-mono);
  font-size: 11px;
  font-weight: 700;
  white-space: nowrap;
}

.recording-latency__input {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: var(--ink-500);
  font-size: 10px;
  white-space: nowrap;
}

.recording-latency__input input,
.recording-name input {
  height: 28px;
  min-width: 0;
  padding: 0 6px;
  color: var(--ink-900);
  background: var(--ed-surface-2);
  border: 1px solid var(--ed-line);
  border-radius: 3px;
  font: inherit;
  font-size: 11px;
}

.recording-latency__input input {
  width: 58px;
}

.recording-name {
  display: inline-flex;
  flex: 1 1 220px;
  min-width: 0;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
}

.recording-name input {
  flex: 1 1 auto;
  min-width: 120px;
}

.recording-btn {
  display: inline-flex;
  height: 28px;
  align-items: center;
  justify-content: center;
  gap: 4px;
  padding: 0 9px;
  color: var(--ink-800, var(--ink-900));
  background: var(--ed-surface-2);
  border: 1px solid var(--ed-line);
  border-radius: 3px;
  font-size: 11px;
  font-weight: 600;
  white-space: nowrap;
}

.recording-btn:hover:not(:disabled) {
  border-color: var(--ink-900);
}

.recording-btn:disabled {
  cursor: not-allowed;
  opacity: 0.45;
}

.recording-btn--primary {
  color: var(--paper-50);
  background: var(--thread-600);
  border-color: var(--thread-600);
}

.recording-btn--primary:hover:not(:disabled) {
  background: var(--ink-900);
  border-color: var(--ink-900);
}

.recording-requesting {
  color: var(--ink-500);
  font-size: 11px;
}

.recording-dot {
  width: 9px;
  height: 9px;
  flex: 0 0 auto;
  background: var(--thread-600);
  border-radius: 50%;
  box-shadow: 0 0 0 3px rgba(182, 58, 46, 0.18);
}

.recording-dot--paused {
  background: var(--ink-500);
  box-shadow: none;
}

.recording-timer {
  color: var(--ink-900);
  font-family: var(--font-mono);
  font-size: 12px;
  font-weight: 700;
  white-space: nowrap;
}

.recording-status {
  color: var(--ink-500);
  font-size: 10px;
  white-space: nowrap;
}

.recording-level {
  width: 76px;
  height: 6px;
  flex: 0 0 auto;
  overflow: hidden;
  background: var(--ed-line);
  border-radius: 999px;
}

.recording-level span {
  display: block;
  height: 100%;
  background: var(--thread-600);
  border-radius: 999px;
  transition: width 60ms linear;
}

.recording-wave {
  width: 100%;
  min-width: 110px;
  height: 40px;
  flex: 1 1 160px;
  display: block;
}

.recording-wave--preview {
  height: 48px;
  flex: 1 1 220px;
}

.recording-toggle {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 4px;
  font-size: 11px;
  white-space: nowrap;
}

.recording-actions {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 5px;
  margin-left: auto;
}

.recording-preview {
  display: flex;
  flex: 1 1 320px;
  min-width: 0;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 10px;
}

.recording-audio {
  height: 32px;
  max-width: 240px;
  flex: 1 1 180px;
}

.recording-duration {
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
  white-space: nowrap;
}

.recording-hint {
  color: var(--ink-500);
  font-size: 10px;
}

.recording-hint--warn {
  color: var(--thread-600);
}

.recording-error {
  margin: 0;
  color: var(--thread-600);
  font-size: 10px;
}

@media (max-width: 1023px) {
  .recording-bar {
    gap: 5px;
    padding: 5px 6px;
  }

  .recording-btn,
  .recording-latency__input input,
  .recording-name input {
    min-height: 40px;
    height: 40px;
  }

  .recording-btn {
    min-width: 44px;
    padding: 0 10px;
  }

  .recording-toggle {
    min-height: 40px;
  }

  .recording-actions {
    margin-left: 0;
  }
}
</style>
