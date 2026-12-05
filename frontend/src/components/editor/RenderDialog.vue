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
import { useEditingStore } from '@/stores/editing'
import type { CoverSelection, RenderJob } from '@/types/editing'
import { formatDuration } from '@/utils/time'

const visible = defineModel<boolean>({ default: false })
const store = useEditingStore()

type CoverMode = 'none' | 'frame' | 'image'

const starting = ref(false)
const coverMode = ref<CoverMode>('none')
const coverSeconds = ref(0)
const coverBusy = ref(false)
const coverPreviewUrl = ref('')
const coverUploadId = ref('')
const coverUploadUrl = ref('')
const coverFileInput = ref<HTMLInputElement | null>(null)
let pollTimer: number | undefined
let blobPreviewUrl = ''

const sequence = computed(() => store.sequence)
const job = computed(() => store.currentRender)
const running = computed(
  () => job.value?.status === 'queued' || job.value?.status === 'running',
)
const canStart = computed(
  () =>
    Boolean(sequence.value) &&
    !starting.value &&
    !running.value &&
    !store.saving &&
    (sequence.value?.duration_ms ?? 0) > 0,
)

function stopPolling(): void {
  if (pollTimer !== undefined) {
    window.clearInterval(pollTimer)
    pollTimer = undefined
  }
}

function startPolling(jobId: string): void {
  stopPolling()
  pollTimer = window.setInterval(() => {
    void store.pollRenderJob(jobId).then((latest) => {
      if (
        latest &&
        (latest.status === 'completed' || latest.status === 'failed')
      ) {
        stopPolling()
        if (latest.status === 'completed') ElMessage.success('成片已经生成')
        else ElMessage.error(latest.error || '导出失败')
      }
    })
  }, 1000)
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
    return {
      mode: 'frame',
      time_ms: Math.max(0, Math.round(coverSeconds.value * 1000)),
    }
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
  starting.value = true
  const cover = coverPayload()
  const created = await store.startRenderJob(cover ? { cover } : undefined)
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

watch(visible, (value) => {
  if (!value) {
    stopPolling()
    return
  }
  coverSeconds.value = Number((store.playheadMs / 1000).toFixed(3))
  void store.refreshRenders().then(() => {
    const active = store.renderJobs.find(
      (entry) => entry.status === 'queued' || entry.status === 'running',
    )
    if (active) {
      store.currentRender = active
      startPolling(active.job_id)
    }
  })
})

onBeforeUnmount(() => {
  stopPolling()
  clearBlobPreview()
})
</script>

<template>
  <el-dialog v-model="visible" title="导出成片" width="620px" append-to-body>
    <div class="render-summary">
      <div>
        <span>输出规格</span>
        <strong>
          MP4 · {{ sequence?.format.width ?? 1920 }}×{{ sequence?.format.height ?? 1080 }}
          · {{ sequence?.format.fps ?? 30 }} fps
        </strong>
      </div>
      <div>
        <span>时间线时长</span>
        <strong>{{ formatDuration(sequence?.duration_ms ?? 0) }}</strong>
      </div>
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
  grid-template-columns: 1fr 1fr;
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
</style>