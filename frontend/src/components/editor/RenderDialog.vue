<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { Download, Picture, Upload, VideoCamera } from '@element-plus/icons-vue'

import {
  previewCoverFrame,
  renderCoverUrl,
  renderFileUrl,
  uploadCoverImage,
  uploadedCoverUrl,
} from '@/api/rendering'
import { usePortrait } from '@/composables/usePortrait'
import { useEditingStore } from '@/stores/editing'
import type {
  CoverSelection,
  RenderCreatePayload,
  RenderJob,
  RenderQuality,
} from '@/types/editing'
import { formatBytes } from '@/utils/format'
import { formatDuration } from '@/utils/time'

const visible = defineModel<boolean>({ default: false })
const store = useEditingStore()
// 竖屏整屏显示，桌面仍是 620px 弹窗。
const { isPortrait } = usePortrait()

type CoverMode = 'none' | 'frame' | 'image'

const starting = ref(false)
const outputWidth = ref(1920)
const outputHeight = ref(1080)
const outputFps = ref(30)
const videoBitrateMbps = ref(8)
const bitrateManual = ref(false)
const quality = ref<RenderQuality>('standard')
const rangeOnly = ref(false)
const rangeStartSeconds = ref(0)
const rangeEndSeconds = ref(0)

const qualityOptions: Array<{ value: RenderQuality; label: string }> = [
  { value: 'draft', label: '草稿（更快更小）' },
  { value: 'standard', label: '标准' },
  { value: 'high', label: '高质量' },
]
const coverMode = ref<CoverMode>('none')
const coverSeconds = ref(0)
const coverBusy = ref(false)
const coverPreviewUrl = ref('')
const coverUploadId = ref('')
const coverUploadUrl = ref('')
const coverFileInput = ref<HTMLInputElement | null>(null)
let pollTimer: number | undefined
let coverRefreshTimer: number | undefined
let blobPreviewUrl = ''

const sequence = computed(() => store.sequence)
const job = computed(() => store.currentRender)
const running = computed(
  () => job.value?.status === 'queued' || job.value?.status === 'running',
)
const resolutionPresets = computed(() => {
  const format = sequence.value?.format
  const square = format ? format.width === format.height : false
  const portrait = format ? format.height > format.width : false
  const sizes: [number, number][] = square
    ? [
        [1080, 1080],
        [720, 720],
        [480, 480],
      ]
    : portrait
      ? [
          [1080, 1920],
          [720, 1280],
          [480, 854],
          [360, 640],
        ]
      : [
          [1920, 1080],
          [1280, 720],
          [854, 480],
          [640, 360],
        ]
  return sizes.map(([width, height]) => ({
    width,
    height,
    label: `${width}×${height}`,
  }))
})

const videoBitrateKbps = computed(() =>
  Math.max(100, Math.round(videoBitrateMbps.value * 1000)),
)

const timelineDurationMs = computed(() => sequence.value?.duration_ms ?? 0)

function draftDimension(value: number): number {
  const halved = Math.max(16, Math.floor(value / 2))
  return halved % 2 === 0 ? halved : Math.max(16, halved - 1)
}

const effectiveWidth = computed(() =>
  quality.value === 'draft'
    ? draftDimension(sequence.value?.format.width ?? outputWidth.value)
    : outputWidth.value,
)
const effectiveHeight = computed(() =>
  quality.value === 'draft'
    ? draftDimension(sequence.value?.format.height ?? outputHeight.value)
    : outputHeight.value,
)
const effectiveBitrateKbps = computed(() => {
  if (quality.value === 'draft') {
    const standard = defaultBitrateMbps(
      effectiveWidth.value,
      effectiveHeight.value,
      outputFps.value,
    )
    return Math.max(100, Math.round(standard * 1000 * 0.35))
  }
  if (quality.value === 'high' && !bitrateManual.value) {
    const standard = defaultBitrateMbps(
      effectiveWidth.value,
      effectiveHeight.value,
      outputFps.value,
    )
    return Math.round(standard * 1000 * 1.25)
  }
  return videoBitrateKbps.value
})

const rangeStartMs = computed(() =>
  Math.max(
    0,
    Math.min(timelineDurationMs.value, Math.round(rangeStartSeconds.value * 1000)),
  ),
)
const rangeEndMs = computed(() =>
  Math.max(
    0,
    Math.min(timelineDurationMs.value, Math.round(rangeEndSeconds.value * 1000)),
  ),
)
const rangeValid = computed(
  () => !rangeOnly.value || rangeEndMs.value > rangeStartMs.value,
)
const effectiveDurationMs = computed(() =>
  rangeOnly.value
    ? Math.max(0, rangeEndMs.value - rangeStartMs.value)
    : timelineDurationMs.value,
)

const estimatedBytes = computed(() => {
  const seconds = Math.max(0, effectiveDurationMs.value) / 1000
  return Math.round(
    ((effectiveBitrateKbps.value + 192) * 1000 * seconds * 1.03) / 8,
  )
})

const outputSummary = computed(
  () =>
    `${effectiveWidth.value}×${effectiveHeight.value} · ${outputFps.value} fps · ` +
    `${(effectiveBitrateKbps.value / 1000).toFixed(1)} Mbps`,
)

const outputValid = computed(
  () =>
    outputWidth.value >= 16 &&
    outputHeight.value >= 16 &&
    outputWidth.value <= 8192 &&
    outputHeight.value <= 8192 &&
    outputWidth.value % 2 === 0 &&
    outputHeight.value % 2 === 0 &&
    outputFps.value >= 1 &&
    outputFps.value <= 120 &&
    videoBitrateMbps.value >= 0.1 &&
    videoBitrateMbps.value <= 100,
)

const canStart = computed(
  () =>
    Boolean(sequence.value) &&
    !starting.value &&
    !running.value &&
    !store.saving &&
    outputValid.value &&
    rangeValid.value &&
    effectiveDurationMs.value > 0,
)

function selectQuality(value: RenderQuality): void {
  quality.value = value
}

function usePlayheadAsRangeStart(): void {
  rangeStartSeconds.value = Number(
    Math.min(
      store.playheadMs / 1000,
      Math.max(0, rangeEndSeconds.value - 0.001),
    ).toFixed(3),
  )
}

function usePlayheadAsRangeEnd(): void {
  rangeEndSeconds.value = Number(
    Math.max(
      store.playheadMs / 1000,
      rangeStartSeconds.value + 0.001,
    ).toFixed(3),
  )
}

function defaultBitrateMbps(width: number, height: number, fps: number): number {
  const kbps = Math.round((width * height * fps * 0.1) / 1000 / 500) * 500
  return Math.min(40, Math.max(2, kbps / 1000))
}

function normalizeDimension(value: number | undefined, fallback: number): number {
  const raw = Number.isFinite(value) ? Number(value) : fallback
  return Math.min(8192, Math.max(16, Math.round(raw / 2) * 2))
}

function syncOutputDefaults(): void {
  const format = sequence.value?.format
  outputWidth.value = format?.width ?? 1920
  outputHeight.value = format?.height ?? 1080
  outputFps.value = format?.fps ?? 30
  videoBitrateMbps.value = defaultBitrateMbps(
    outputWidth.value,
    outputHeight.value,
    outputFps.value,
  )
  bitrateManual.value = false
  quality.value = 'standard'
  rangeOnly.value = false
  rangeStartSeconds.value = 0
  rangeEndSeconds.value = Number((timelineDurationMs.value / 1000).toFixed(3))
}

function selectResolution(width: number, height: number): void {
  outputWidth.value = width
  outputHeight.value = height
  if (!bitrateManual.value) {
    videoBitrateMbps.value = defaultBitrateMbps(
      width,
      height,
      outputFps.value,
    )
  }
}

function selectFps(fps: number): void {
  outputFps.value = fps
  if (!bitrateManual.value) {
    videoBitrateMbps.value = defaultBitrateMbps(
      outputWidth.value,
      outputHeight.value,
      fps,
    )
  }
}

function selectBitrate(mbps: number): void {
  videoBitrateMbps.value = mbps
  bitrateManual.value = true
}

function onDimensionChange(): void {
  outputWidth.value = normalizeDimension(outputWidth.value, 1920)
  outputHeight.value = normalizeDimension(outputHeight.value, 1080)
}

function onFpsChange(): void {
  const fps = Number.isFinite(outputFps.value) ? outputFps.value : 30
  outputFps.value = Math.min(120, Math.max(1, Math.round(fps)))
}

function onBitrateChange(): void {
  const mbps = Number.isFinite(videoBitrateMbps.value)
    ? videoBitrateMbps.value
    : 8
  videoBitrateMbps.value = Math.min(
    100,
    Math.max(0.1, Math.round(mbps * 10) / 10),
  )
  bitrateManual.value = true
}

function stopPolling(): void {
  if (pollTimer !== undefined) {
    window.clearInterval(pollTimer)
    pollTimer = undefined
  }
}

function startPolling(jobId: string): void {
  stopPolling()
  let missing = 0
  let inFlight = false
  const poll = (): void => {
    if (inFlight) return
    inFlight = true
    void store
      .pollRenderJob(jobId)
      .then((latest) => {
        if (!latest) {
          missing += 1
          if (missing >= 5) {
            // The job vanished (backend restart / deleted job). Stop pretending
            // it is still running and fall back to the server's render list.
            stopPolling()
            ElMessage.warning('导出任务已丢失，请刷新导出列表后重试')
            void store.refreshRenders()
          }
          return
        }
        missing = 0
        if (
          latest.status === 'completed' ||
          latest.status === 'failed'
        ) {
          stopPolling()
          if (latest.status === 'completed') ElMessage.success('成片已经生成')
          else ElMessage.error(latest.error || '导出失败')
        }
      })
      .finally(() => {
        inFlight = false
      })
  }
  // Poll frequently during the short preparation stage so the progress bar
  // reacts as soon as the worker starts planning/mixing.
  pollTimer = window.setInterval(poll, 300)
  poll()
}

function clearBlobPreview(): void {
  if (blobPreviewUrl) {
    URL.revokeObjectURL(blobPreviewUrl)
    blobPreviewUrl = ''
  }
}

function usePlayheadAsCover(): void {
  coverSeconds.value = Number((store.playheadMs / 1000).toFixed(3))
  void refreshFramePreview()
}

async function refreshFramePreview(): Promise<void> {
  if (coverMode.value !== 'frame') return
  coverBusy.value = true
  try {
    const blob = await previewCoverFrame(
      store.projectId,
      Math.max(0, Math.round(coverSeconds.value * 1000)),
      outputWidth.value,
      outputHeight.value,
    )
    if (coverMode.value !== 'frame') return
    clearBlobPreview()
    blobPreviewUrl = URL.createObjectURL(blob)
    coverPreviewUrl.value = blobPreviewUrl
  } catch {
    ElMessage.error('封面截取失败，请确认该时间点有画面')
  } finally {
    coverBusy.value = false
  }
}

function chooseCoverImage(): void {
  coverFileInput.value?.click()
}

async function handleCoverFile(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  coverBusy.value = true
  try {
    coverUploadId.value = await uploadCoverImage(store.projectId, file)
    coverUploadUrl.value = uploadedCoverUrl(store.projectId, coverUploadId.value)
    coverMode.value = 'image'
    coverPreviewUrl.value = coverUploadUrl.value
  } catch {
    ElMessage.error('封面图片上传失败，请使用 JPG、PNG 或 WebP')
  } finally {
    coverBusy.value = false
  }
}

function selectCoverMode(mode: CoverMode): void {
  if (mode !== 'frame') clearBlobPreview()
  coverMode.value = mode
  if (mode === 'frame') {
    if (coverSeconds.value <= 0) {
      coverSeconds.value = Number((store.playheadMs / 1000).toFixed(3))
    }
    coverPreviewUrl.value = ''
    void refreshFramePreview()
  } else if (mode === 'image') {
    coverPreviewUrl.value = coverUploadUrl.value
  } else {
    coverPreviewUrl.value = ''
  }
}

function coverPayload(): CoverSelection | null {
  if (coverMode.value === 'frame') {
    let timeMs = Math.max(0, Math.round(coverSeconds.value * 1000))
    if (rangeOnly.value) {
      timeMs = Math.max(
        rangeStartMs.value,
        Math.min(timeMs, Math.max(rangeStartMs.value, rangeEndMs.value - 1)),
      )
    }
    return { mode: 'frame', time_ms: timeMs }
  }
  if (coverMode.value === 'image') {
    if (!coverUploadId.value) return null
    return { mode: 'image', cover_id: coverUploadId.value }
  }
  return null
}

async function start(): Promise<void> {
  if (!canStart.value) return
  if (coverMode.value === 'image' && !coverUploadId.value) {
    ElMessage.warning('先导入一张封面图片')
    return
  }
  if (!outputValid.value) {
    ElMessage.warning('宽高需要是 16-8192 之间的偶数，帧率和码率也要在有效范围内')
    return
  }
  if (!rangeValid.value) {
    ElMessage.warning('导出区间的结束时间必须大于开始时间')
    return
  }
  starting.value = true
  const cover = coverPayload()
  const payload: RenderCreatePayload = {
    fps: Math.min(120, Math.max(1, Math.round(outputFps.value))),
    quality: quality.value,
  }
  if (quality.value !== 'draft') {
    payload.width = normalizeDimension(outputWidth.value, 1920)
    payload.height = normalizeDimension(outputHeight.value, 1080)
  }
  if (quality.value === 'standard' || bitrateManual.value) {
    payload.video_bitrate_kbps = videoBitrateKbps.value
  }
  if (rangeOnly.value) {
    payload.start_ms = rangeStartMs.value
    payload.end_ms = rangeEndMs.value
  }
  if (cover) payload.cover = cover
  const created = await store.startRenderJob(payload)
  starting.value = false
  if (!created) {
    if (store.error) ElMessage.error(store.error)
    return
  }
  startPolling(created.job_id)
}

function openJob(entry: RenderJob): void {
  store.currentRender = entry
  if (entry.status === 'queued' || entry.status === 'running') {
    startPolling(entry.job_id)
  } else {
    stopPolling()
  }
}

function downloadUrl(entry: RenderJob): string {
  return renderFileUrl(store.projectId, entry.job_id)
}

function coverUrl(entry: RenderJob): string {
  return entry.cover ? renderCoverUrl(store.projectId, entry.job_id) : ''
}

watch(
  () => sequence.value?.format,
  () => {
    if (visible.value) syncOutputDefaults()
  },
)

watch([outputWidth, outputHeight], () => {
  if (!visible.value || coverMode.value !== 'frame') return
  if (coverRefreshTimer !== undefined) window.clearTimeout(coverRefreshTimer)
  coverRefreshTimer = window.setTimeout(() => {
    coverRefreshTimer = undefined
    void refreshFramePreview()
  }, 350)
})

watch(visible, (value) => {
  if (!value) {
    stopPolling()
    return
  }
  syncOutputDefaults()
  coverSeconds.value = Number((store.playheadMs / 1000).toFixed(3))
  void store.refreshRenders().then(() => {
    // Drop a stale selection from a previous session so the dialog does not
    // sit forever on "正在导出…" for a job the backend no longer knows.
    const current = store.currentRender
    if (
      current &&
      !store.renderJobs.some((entry) => entry.job_id === current.job_id)
    ) {
      store.currentRender = store.renderJobs[0] ?? null
    }
    const active = store.renderJobs.find(
      (entry) => entry.status === 'queued' || entry.status === 'running',
    )
    if (active) {
      store.currentRender = active
      startPolling(active.job_id)
    } else {
      stopPolling()
    }
  })
})

onBeforeUnmount(() => {
  stopPolling()
  if (coverRefreshTimer !== undefined) window.clearTimeout(coverRefreshTimer)
  clearBlobPreview()
})
</script>

<template>
  <el-dialog
    v-model="visible"
    title="导出成片"
    :width="isPortrait ? '100%' : '620px'"
    :fullscreen="isPortrait"
    append-to-body
    :class="{ 'render-dialog--portrait': isPortrait }"
  >
    <div class="render-summary">
      <div>
        <span>输出规格</span>
        <strong>MP4 · {{ outputSummary }}</strong>
      </div>
      <div>
        <span>预估大小</span>
        <strong>约 {{ formatBytes(estimatedBytes) }}</strong>
      </div>
      <div>
        <span>导出时长</span>
        <strong>{{ formatDuration(effectiveDurationMs) }}</strong>
      </div>
    </div>

    <div class="output-panel">
      <div class="output-head">
        <strong>导出画质</strong>
        <span>分辨率、帧率和码率都可以自由调整，预估大小会实时更新。</span>
      </div>

      <div class="output-row">
        <span class="output-label">画质模式</span>
        <div class="output-controls">
          <button
            v-for="option in qualityOptions"
            :key="option.value"
            type="button"
            class="output-chip"
            :class="{ 'output-chip--active': quality === option.value }"
            @click="selectQuality(option.value)"
          >
            {{ option.label }}
          </button>
        </div>
      </div>
      <p v-if="quality === 'draft'" class="output-hint">
        草稿模式自动使用半分辨率和更低码率，适合快速检查；不会改变标准/高质量导出的默认参数。
      </p>

      <div class="output-row">
        <span class="output-label">分辨率</span>
        <div class="output-controls">
          <button
            v-for="preset in resolutionPresets"
            :key="preset.label"
            type="button"
            class="output-chip"
            :class="{
              'output-chip--active':
                outputWidth === preset.width && outputHeight === preset.height,
            }"
            :disabled="quality === 'draft'"
            @click="selectResolution(preset.width, preset.height)"
          >
            {{ preset.label }}
          </button>
          <div class="custom-size">
            <el-input-number
              v-model="outputWidth"
              size="small"
              :min="16"
              :max="8192"
              :step="2"
              :precision="0"
              :controls="false"
              :disabled="quality === 'draft'"
              @change="onDimensionChange"
            />
            <span>×</span>
            <el-input-number
              v-model="outputHeight"
              size="small"
              :min="16"
              :max="8192"
              :step="2"
              :precision="0"
              :controls="false"
              :disabled="quality === 'draft'"
              @change="onDimensionChange"
            />
            <span class="output-unit">px</span>
          </div>
        </div>
      </div>

      <div class="output-row">
        <span class="output-label">帧率</span>
        <div class="output-controls">
          <button
            v-for="fps in [24, 25, 30, 50, 60]"
            :key="fps"
            type="button"
            class="output-chip"
            :class="{ 'output-chip--active': outputFps === fps }"
            @click="selectFps(fps)"
          >
            {{ fps }} fps
          </button>
          <el-input-number
            v-model="outputFps"
            size="small"
            :min="1"
            :max="120"
            :step="1"
            :precision="0"
            :controls="false"
            @change="onFpsChange"
          />
          <span class="output-unit">fps</span>
        </div>
      </div>

      <div class="output-row">
        <span class="output-label">视频码率</span>
        <div class="output-controls">
          <button
            v-for="mbps in [4, 8, 12, 16, 24]"
            :key="mbps"
            type="button"
            class="output-chip"
            :class="{ 'output-chip--active': videoBitrateMbps === mbps }"
            :disabled="quality === 'draft'"
            @click="selectBitrate(mbps)"
          >
            {{ mbps }} Mbps
          </button>
          <el-input-number
            v-model="videoBitrateMbps"
            size="small"
            :min="0.1"
            :max="100"
            :step="0.5"
            :precision="1"
            :controls="false"
            :disabled="quality === 'draft'"
            @change="onBitrateChange"
          />
          <span class="output-unit">Mbps</span>
        </div>
      </div>

      <div class="output-foot">
        <span>
          音频固定 AAC 192 kbps；预估大小 =
          视频码率 + 音频码率，含约 3% 封装开销。
        </span>
        <strong>约 {{ formatBytes(estimatedBytes) }}</strong>
      </div>
    </div>

    <div class="range-panel">
      <div class="range-head">
        <div>
          <strong>导出范围</strong>
          <span>开启后只渲染选区，输出时长 = 结束 - 开始。</span>
        </div>
        <el-switch v-model="rangeOnly" size="small" />
      </div>
      <div v-if="rangeOnly" class="range-controls">
        <label>
          开始（秒）
          <el-input-number
            v-model="rangeStartSeconds"
            size="small"
            :min="0"
            :max="timelineDurationMs / 1000"
            :step="0.1"
            :precision="3"
            :controls="false"
          />
        </label>
        <label>
          结束（秒）
          <el-input-number
            v-model="rangeEndSeconds"
            size="small"
            :min="0"
            :max="timelineDurationMs / 1000"
            :step="0.1"
            :precision="3"
            :controls="false"
          />
        </label>
        <el-button size="small" text @click="usePlayheadAsRangeStart">
          从播放头开始
        </el-button>
        <el-button size="small" text @click="usePlayheadAsRangeEnd">
          到播放头结束
        </el-button>
      </div>
      <p v-if="rangeOnly && !rangeValid" class="range-error">
        结束时间必须大于开始时间。
      </p>
    </div>

    <div class="cover-panel">
      <div class="cover-head">
        <div>
          <strong>视频封面</strong>
          <span>选一帧或导入图片，会写入 MP4 的封面流。</span>
        </div>
      </div>
      <div class="cover-modes">
        <button
          type="button"
          class="cover-mode"
          :class="{ 'cover-mode--active': coverMode === 'none' }"
          @click="selectCoverMode('none')"
        >
          不设置
        </button>
        <button
          type="button"
          class="cover-mode"
          :class="{ 'cover-mode--active': coverMode === 'frame' }"
          @click="selectCoverMode('frame')"
        >
          截取时间线画面
        </button>
        <button
          type="button"
          class="cover-mode"
          :class="{ 'cover-mode--active': coverMode === 'image' }"
          @click="selectCoverMode('image')"
        >
          导入图片
        </button>
      </div>

      <div v-if="coverMode === 'frame'" class="cover-controls">
        <el-input-number
          v-model="coverSeconds"
          size="small"
          :min="0"
          :step="0.1"
          :precision="3"
          :controls="false"
          @change="refreshFramePreview"
        />
        <span class="cover-unit">秒</span>
        <el-button size="small" @click="usePlayheadAsCover">
          用当前播放头
        </el-button>
        <el-button
          size="small"
          :loading="coverBusy"
          @click="refreshFramePreview"
        >
          重新截取
        </el-button>
      </div>

      <div v-else-if="coverMode === 'image'" class="cover-controls">
        <input
          ref="coverFileInput"
          type="file"
          accept="image/jpeg,image/png,image/webp"
          class="cover-file"
          @change="handleCoverFile"
        />
        <el-button size="small" :loading="coverBusy" @click="chooseCoverImage">
          <el-icon><Upload /></el-icon>
          {{ coverUploadId ? '更换图片' : '选择图片' }}
        </el-button>
        <span class="cover-unit">JPG / PNG / WebP，自动裁成画幅比例</span>
      </div>

      <div v-if="coverPreviewUrl" class="cover-preview">
        <img :src="coverPreviewUrl" alt="导出封面预览" />
        <span v-if="coverBusy">正在生成预览…</span>
      </div>
      <p v-else-if="coverMode !== 'none'" class="cover-empty">
        <el-icon><Picture /></el-icon>
        还没有封面预览。
      </p>
    </div>

    <div class="render-actions">
      <el-button
        type="primary"
        :disabled="!canStart"
        :loading="starting || running"
        @click="start"
      >
        <el-icon><VideoCamera /></el-icon>
        {{ running ? '正在导出…' : '开始导出' }}
      </el-button>
      <span class="render-note">
        后端逐帧合成多轨画面、文字、转场与关键帧；静音/隐藏轨道会反映到成片。
      </span>
    </div>

    <div v-if="job" class="render-current">
      <div class="render-current-head">
        <strong>{{ job.job_id }}</strong>
        <span class="render-spec">
          {{ job.width }}×{{ job.height }} · {{ job.fps }} fps
          <template v-if="job.video_bitrate_kbps">
            · {{ (job.video_bitrate_kbps / 1000).toFixed(1) }} Mbps
          </template>
          <template v-if="job.size_bytes">
            · {{ formatBytes(job.size_bytes) }}
          </template>
        </span>
        <el-tag
          size="small"
          :type="
            job.status === 'completed'
              ? 'success'
              : job.status === 'failed'
                ? 'danger'
                : 'warning'
          "
        >
          {{ job.status }}
        </el-tag>
      </div>
      <el-progress
        :percentage="Math.round(job.progress * 100)"
        :status="job.status === 'failed' ? 'exception' : job.status === 'completed' ? 'success' : undefined"
      />
      <p class="render-message">{{ job.error || job.message }}</p>
      <div class="render-output">
        <el-button
          v-if="job.status === 'completed'"
          type="success"
          plain
          tag="a"
          :href="downloadUrl(job)"
          download
        >
          <el-icon><Download /></el-icon>
          下载 MP4
        </el-button>
        <a
          v-if="job.status === 'completed' && job.cover"
          class="cover-download"
          :href="coverUrl(job)"
          target="_blank"
          rel="noopener"
        >
          <img :src="coverUrl(job)" alt="成片封面" />
          <span>查看封面</span>
        </a>
      </div>
    </div>

    <div class="render-history">
      <span class="history-label">最近的导出</span>
      <button
        v-for="entry in store.renderJobs.slice(0, 6)"
        :key="entry.job_id"
        type="button"
        class="history-row"
        :class="{ 'history-row--active': entry.job_id === job?.job_id }"
        @click="openJob(entry)"
      >
        <span>{{ entry.job_id }}</span>
        <span>{{ entry.status }}</span>
        <span>{{ Math.round(entry.progress * 100) }}%</span>
        <span>{{ entry.width }}×{{ entry.height }}</span>
      </button>
      <p v-if="!store.renderJobs.length" class="history-empty">还没有导出记录。</p>
    </div>

    <template #footer>
      <el-button @click="visible = false">关闭</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.render-summary {
  display: grid;
  gap: 8px;
  grid-template-columns: repeat(3, minmax(0, 1fr));
}

.output-panel {
  margin-top: 12px;
  padding: 10px 11px;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: #ffffff;
}

.output-head {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin-bottom: 8px;
}

.output-head strong {
  color: var(--text-soft);
  font-size: 11px;
}

.output-head span {
  color: var(--faint);
  font-size: 9px;
}

.output-row {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 5px 0;
  border-top: 1px dashed var(--line);
}

.output-label {
  flex: 0 0 54px;
  padding-top: 4px;
  color: var(--muted);
  font-size: 9px;
}

.output-controls {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
}

.output-chip {
  padding: 3px 7px;
  border: 1px solid var(--line);
  border-radius: 999px;
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 8px;
  cursor: pointer;
  background: #fbfcfa;
}

.output-chip--active {
  border-color: var(--ember);
  color: var(--ember);
  background: var(--ember-soft);
}

.output-chip:disabled {
  cursor: not-allowed;
  opacity: 0.45;
}

.output-hint {
  margin: 2px 0 4px;
  color: var(--ember);
  font-size: 9px;
  line-height: 1.5;
}

.range-panel {
  margin-top: 10px;
  padding: 10px;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: #fbfcfa;
}

.range-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.range-head strong {
  display: block;
  color: var(--text-soft);
  font-size: 10px;
}

.range-head span {
  color: var(--faint);
  font-size: 9px;
  line-height: 1.5;
}

.range-controls {
  display: flex;
  align-items: flex-end;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 8px;
}

.range-controls label {
  display: flex;
  flex-direction: column;
  gap: 2px;
  color: var(--faint);
  font-size: 8px;
}

.range-controls :deep(.el-input-number) {
  width: 100px;
}

.range-error {
  margin-top: 5px;
  color: #a8584d;
  font-size: 9px;
}

.custom-size {
  display: flex;
  align-items: center;
  gap: 3px;
}

.custom-size :deep(.el-input-number),
.output-controls :deep(.el-input-number) {
  width: 62px;
}

.custom-size :deep(.el-input__inner),
.output-controls :deep(.el-input__inner) {
  height: 24px;
  font-family: var(--font-mono);
  font-size: 9px;
  text-align: center;
}

.custom-size span {
  color: var(--faint);
  font-size: 9px;
}

.output-unit {
  color: var(--faint);
  font-size: 8px;
}

.output-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-top: 4px;
  padding-top: 7px;
  border-top: 1px dashed var(--line);
  color: var(--faint);
  font-size: 8px;
}

.output-foot strong {
  color: var(--ember);
  font-family: var(--font-mono);
  font-size: 10px;
  white-space: nowrap;
}

.render-summary > div {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 9px 11px;
  border: 1px solid var(--line);
  border-radius: 9px;
  background: #fbfcfa;
}

.render-summary span {
  color: var(--faint);
  font-size: 9px;
}

.render-summary strong {
  color: var(--text-soft);
  font-family: var(--font-mono);
  font-size: 11px;
}

.cover-panel {
  margin-top: 12px;
  padding: 10px 11px;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: #ffffff;
}

.cover-head div {
  display: flex;
  align-items: baseline;
  gap: 8px;
}

.cover-head strong {
  color: var(--text-soft);
  font-size: 11px;
}

.cover-head span {
  color: var(--faint);
  font-size: 9px;
}

.cover-modes {
  display: flex;
  gap: 5px;
  margin-top: 8px;
}

.cover-mode {
  padding: 4px 9px;
  border: 1px solid var(--line);
  border-radius: 999px;
  color: var(--muted);
  font-size: 9px;
  background: #fbfcfa;
  cursor: pointer;
}

.cover-mode--active {
  border-color: var(--ember);
  color: var(--ember);
  background: var(--ember-soft);
}

.cover-controls {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
  margin-top: 8px;
}

.cover-controls :deep(.el-input-number) {
  width: 82px;
}

.cover-controls :deep(.el-input__inner) {
  height: 24px;
  font-family: var(--font-mono);
  font-size: 9px;
  text-align: right;
}

.cover-unit {
  color: var(--faint);
  font-size: 8px;
}

.cover-file {
  display: none;
}

.cover-preview {
  position: relative;
  width: 176px;
  margin-top: 9px;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: #0c110f;
}

.cover-preview img {
  display: block;
  width: 100%;
}

.cover-preview span {
  position: absolute;
  right: 5px;
  bottom: 5px;
  padding: 2px 5px;
  border-radius: 4px;
  color: #fff;
  font-size: 8px;
  background: rgba(12, 17, 15, 0.72);
}

.cover-empty {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-top: 8px;
  color: var(--faint);
  font-size: 8px;
}

.render-output {
  display: flex;
  align-items: flex-start;
  gap: 10px;
}

.cover-download {
  display: flex;
  align-items: center;
  flex-direction: column;
  gap: 2px;
  color: var(--faint);
  font-size: 8px;
  text-decoration: none;
}

.cover-download img {
  width: 76px;
  border: 1px solid var(--line);
  border-radius: 5px;
}

.render-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 12px;
}

.render-note {
  color: var(--faint);
  font-size: 9px;
  line-height: 1.5;
}

.render-current {
  margin-top: 14px;
  padding: 10px;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: #ffffff;
}

.render-current-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 7px;
}

.render-current-head strong {
  color: var(--text-soft);
  font-family: var(--font-mono);
  font-size: 10px;
}

.render-spec {
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 8px;
}

.render-message {
  margin-top: 6px;
  color: var(--muted);
  font-size: 10px;
  line-height: 1.5;
}

.render-history {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin-top: 14px;
}

.history-label {
  color: var(--faint);
  font-size: 9px;
}

.history-row {
  display: grid;
  gap: 6px;
  padding: 6px 8px;
  border: 1px solid var(--line);
  border-radius: 7px;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 9px;
  text-align: left;
  cursor: pointer;
  background: #fbfcfa;
  grid-template-columns: 1.7fr 0.8fr 0.5fr 0.8fr;
}

.history-row--active {
  border-color: var(--ember);
  background: #f2f8f4;
}

.history-empty {
  color: var(--faint);
  font-size: 9px;
}
/* ===== Gether Bold UI 皮肤层（追加，靠后覆盖） ===== */

.list-label,
.history-label,
.param-label,
.output-label,
.audio-section-head,
.section-head,
.row-note,
.board-note,
.transcript-meta {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.14em;
  text-transform: uppercase;
}

.panel-head,
.filter-head,
.inspector-head,
.speed-head,
.render-current-head {
  padding-bottom: 8px;
  border-bottom: 2px solid var(--bold-ink, #0a0a0a);
}

.panel-head h2,
.panel-head h3,
.filter-head h2,
.inspector-head h2,
.speed-head h2,
.render-current-head h2 {
  margin: 0;
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-display, sans-serif);
  font-size: 14px;
  font-weight: 900;
  letter-spacing: -0.02em;
}

.empty-mark {
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.14em;
  text-transform: uppercase;
}
.type-chip,
.imported-badge,
.type-badge,
.shot-order,
.shot-state,
.board-status,
.track-count,
.offline-tag,
.preset-chip,
.speed-mode,
.cover-mode,
.output-chip,
.segment-time,
.segment-speaker,
.candidate-time,
.applied-title {
  padding: 1px 6px;
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.08em;
  line-height: 1.6;
  text-transform: uppercase;
  white-space: nowrap;
}

.shot-state--approved,
.board-status--approved,
.shot-state--landed,
.speed-mode--active,
.cover-mode--active,
.output-chip--active,
.preset-chip.is-active,
.type-chip.is-active,
.imported-badge {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
}

.shot-state--deviation {
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-warn, #ffcf6b);
}

.shot-state--missing,
.offline-tag {
  color: #fff;
  background: var(--bold-red, #ff3b30);
}

.render-summary,
.output-panel,
.range-panel,
.cover-panel,
.render-history {
  padding: 10px;
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.history-row {
  padding: 6px 8px;
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  border-bottom-width: 0;
}

.history-row:last-child {
  border-bottom-width: 2px;
}

.history-row--active {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
}

.cover-modes {
  display: flex;
  gap: 0;
}

.cover-mode {
  cursor: pointer;
  border-right-width: 0;
}

.cover-mode:last-child {
  border-right-width: 2px;
}

.cover-preview {
  background: var(--bold-ink, #0a0a0a);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.render-current,
.render-spec,
.render-note,
.output-hint,
.output-foot,
.cover-head {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.08em;
}

.render-output :deep(button) {
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-body, sans-serif);
  font-size: 11px;
  font-weight: 800;
  cursor: pointer;
}

.range-error, .render-message {
  color: #fff;
  background: var(--bold-red, #ff3b30);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-size: 11px;
  font-weight: 700;
}

.history-empty, .cover-empty {
  color: var(--bold-muted, #5f5f57);
  background: var(--bold-paper, #f3f0e4);
  border: 2px dashed var(--bold-ink, #0a0a0a);
  font-size: 12px;
  text-align: center;
}

.render-output :deep(.el-button) {
  min-height: 26px;
  padding: 0 9px;
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-body, sans-serif);
  font-size: 11px;
  font-weight: 800;
  box-shadow: none;
}

.render-output :deep(.el-button:hover:not(.is-disabled)) {
  color: var(--bold-panel, #fffdf4);
  background: var(--bold-ink, #0a0a0a);
}

.render-output :deep(.el-button--primary) {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border-color: var(--bold-ink, #0a0a0a);
}

.render-output :deep(.el-input__wrapper),
.render-output :deep(.el-select__wrapper),
.render-output :deep(.el-textarea__inner),
.render-output :deep(.el-input-number) {
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  box-shadow: none;
}
/* ---------- 竖屏：整屏导出面板（append-to-body，用 :global 才能命中 teleport 出去的节点） ---------- */
:global(.render-dialog--portrait .el-dialog__body) {
  padding: 0 12px 12px;
  overflow-y: auto;
  -webkit-overflow-scrolling: touch;
}

:global(.render-dialog--portrait .render-summary) {
  gap: 6px;
  grid-template-columns: repeat(3, minmax(0, 1fr));
}

:global(.render-dialog--portrait .output-panel) {
  padding: 8px;
}

:global(.render-dialog--portrait .output-chip),
:global(.render-dialog--portrait .render-output button),
:global(.render-dialog--portrait .render-output .el-button) {
  min-height: 44px;
}
</style>
