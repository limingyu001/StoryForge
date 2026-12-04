<script setup lang="ts">
import { computed } from 'vue'
import { ElMessage, type UploadFile } from 'element-plus'
import { Refresh, Upload } from '@element-plus/icons-vue'

import type { AnalysisStatus, EditingAsset, EditingProject } from '@/types/editing'
import { formatBytes } from '@/utils/format'
import { formatDuration } from '@/utils/time'
import { validateVideoFile, VIDEO_ACCEPT } from '@/utils/upload'

const props = defineProps<{
  project: EditingProject | null
  busy: boolean
  uploading: boolean
  uploadProgress: number
  selectedAssetId: string | null
  linkAudio: boolean
}>()

const emit = defineEmits<{
  (event: 'add', payload: { assetId: string; linkAudio: boolean }): void
  (event: 'select', assetId: string): void
  (event: 'update:linkAudio', value: boolean): void
  (event: 'upload', file: File): void
  (event: 'refresh'): void
}>()

const assets = computed<EditingAsset[]>(() => props.project?.assets ?? [])
const warnings = computed(() =>
  (props.project?.warnings ?? [])
    .filter((warning) => !warning.includes('还是空的'))
    .slice(0, 3),
)

const STATUS_LABELS: Record<AnalysisStatus, string> = {
  missing: '未分析',
  queued: '排队中',
  running: '分析中',
  ready: '已分析',
  failed: '分析失败',
}

const STATUS_TONES: Record<AnalysisStatus, string> = {
  missing: 'neutral',
  queued: 'active',
  running: 'active',
  ready: 'ready',
  failed: 'error',
}

function statusLabel(status: AnalysisStatus): string {
  return STATUS_LABELS[status]
}

function statusTone(status: AnalysisStatus): string {
  return STATUS_TONES[status]
}

function sizeLabel(asset: EditingAsset): string {
  return asset.size_bytes === null ? '大小未知' : formatBytes(asset.size_bytes)
}

function durationLabel(asset: EditingAsset): string {
  return asset.duration_ms === null
    ? '时长未知'
    : formatDuration(asset.duration_ms)
}

function canDrag(asset: EditingAsset): boolean {
  return asset.availability === 'online' && !props.busy
}

function onDragStart(event: DragEvent, asset: EditingAsset): void {
  if (!canDrag(asset) || !event.dataTransfer) {
    event.preventDefault()
    return
  }
  event.dataTransfer.effectAllowed = 'copy'
  event.dataTransfer.setData('application/x-storyforge-asset', asset.id)
  event.dataTransfer.setData('text/plain', asset.id)
}

function handleChange(uploadFile: UploadFile): void {
  const raw = uploadFile.raw
  if (!raw) return
  const error = validateVideoFile(raw)
  if (error) {
    ElMessage.error(error)
    return
  }
  emit('upload', raw)
}
</script>

<template>
  <aside class="asset-pool">
    <header class="pool-head">
      <div>
        <h2>素材池</h2>
        <p>{{ assets.length }} 段视频</p>
      </div>
      <div class="pool-actions">
        <el-upload
          :auto-upload="false"
          :show-file-list="false"
          :accept="VIDEO_ACCEPT"
          :disabled="uploading || busy"
          :on-change="handleChange"
        >
          <el-button size="small" type="primary" :loading="uploading">
            <el-icon><Upload /></el-icon>
            上传视频
          </el-button>
        </el-upload>
        <el-button size="small" :disabled="busy" @click="emit('refresh')">
          <el-icon><Refresh /></el-icon>
          刷新素材
        </el-button>
      </div>
    </header>

    <div v-if="uploading" class="pool-progress">
      <span>正在上传 {{ uploadProgress }}%</span>
      <el-progress
        :percentage="uploadProgress"
        :show-text="false"
        :stroke-width="3"
        color="#4c8c74"
      />
    </div>

    <div class="pool-toggle">
      <span>加入时同时创建音频</span>
      <el-switch
        size="small"
        :model-value="linkAudio"
        @update:model-value="emit('update:linkAudio', Boolean($event))"
      />
    </div>

    <div v-if="warnings.length" class="pool-warnings">
      <p v-for="warning in warnings" :key="warning">{{ warning }}</p>
    </div>

    <div v-if="!assets.length" class="pool-empty">
      <span class="empty-mark">影</span>
      <h3>还没有视频</h3>
      <p>还没有视频，先上传一段素材。</p>
    </div>

    <div v-else class="asset-list">
      <article
        v-for="asset in assets"
        :key="asset.id"
        class="asset-card"
        :class="{
          'asset-card--offline': asset.availability === 'offline',
          'asset-card--selected': asset.id === selectedAssetId,
        }"
        :draggable="canDrag(asset)"
        @dragstart="onDragStart($event, asset)"
        @click="emit('select', asset.id)"
      >
        <div class="asset-top">
          <span class="asset-badge">视频</span>
          <div class="asset-copy">
            <strong :title="asset.name">{{ asset.name }}</strong>
            <span>{{ durationLabel(asset) }} · {{ sizeLabel(asset) }}</span>
          </div>
          <span class="asset-status" :class="`asset-status--${statusTone(asset.analysis_status)}`">
            {{ statusLabel(asset.analysis_status) }}
          </span>
        </div>

        <div class="asset-foot">
          <span v-if="asset.availability === 'offline'" class="asset-note asset-note--offline">
            素材离线，暂时不能加入时间线。
          </span>
          <span v-else-if="asset.has_audio === false" class="asset-note">
            素材没有音轨，不会创建音频片段。
          </span>
          <span v-else-if="asset.duration_ms === null" class="asset-note">
            时长未知，默认按 5 秒加入，加入后再修剪。
          </span>
          <span v-else class="asset-time">{{ formatDuration(asset.duration_ms) }}</span>

          <el-button
            size="small"
            type="primary"
            plain
            :disabled="asset.availability === 'offline' || busy"
            @click.stop="emit('add', {
              assetId: asset.id,
              linkAudio: asset.has_audio === false ? false : linkAudio,
            })"
          >
            加入时间线
          </el-button>
        </div>
      </article>
    </div>

    <footer class="pool-foot">
      拖动素材到 V1，或点“加入时间线”追加到末尾。
    </footer>
  </aside>
</template>

<style scoped>
.asset-pool {
  display: flex;
  min-height: 0;
  flex-direction: column;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: 16px;
  background: #ffffff;
}

.pool-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
  padding: 14px 14px 12px;
  border-bottom: 1px solid var(--line);
}

.pool-head h2 {
  font-family: var(--font-display);
  font-size: 16px;
  font-weight: 700;
}

.pool-head p {
  margin-top: 2px;
  color: var(--faint);
  font-size: 10px;
}

.pool-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 4px;
}

.pool-actions :deep(.el-upload) {
  display: inline-flex;
}

.pool-progress {
  padding: 8px 14px;
  border-bottom: 1px solid var(--line);
  color: var(--muted);
  font-size: 10px;
  background: #fbfcfa;
}

.pool-progress :deep(.el-progress) {
  margin-top: 5px;
}

.pool-toggle {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 7px 14px;
  border-bottom: 1px solid var(--line);
  color: var(--muted);
  font-size: 10px;
  background: #fbfcfa;
}

.pool-warnings {
  padding: 8px 14px;
  border-bottom: 1px solid #f4e3c5;
  background: #fdf8ee;
}

.pool-warnings p {
  color: #8a7560;
  font-size: 10px;
  line-height: 1.6;
}

.pool-empty {
  display: flex;
  align-items: center;
  flex: 1;
  flex-direction: column;
  justify-content: center;
  padding: 32px 18px;
  text-align: center;
}

.empty-mark {
  display: grid;
  width: 46px;
  height: 46px;
  margin-bottom: 10px;
  place-items: center;
  border-radius: 14px;
  color: var(--ember);
  font-size: 16px;
  background: var(--ember-soft);
}

.pool-empty h3 {
  font-size: 13px;
  font-weight: 600;
}

.pool-empty p {
  margin-top: 4px;
  color: var(--faint);
  font-size: 11px;
  line-height: 1.6;
}

.asset-list {
  display: flex;
  min-height: 0;
  flex: 1;
  flex-direction: column;
  gap: 7px;
  overflow-y: auto;
  padding: 10px;
}

.asset-card {
  padding: 10px;
  border: 1px solid var(--line);
  border-radius: 12px;
  background: #fbfcfa;
  cursor: grab;
  transition:
    border-color 160ms ease,
    background 160ms ease;
}

.asset-card:hover {
  border-color: #cfe3d7;
  background: #ffffff;
}

.asset-card:active {
  cursor: grabbing;
}

.asset-card--offline {
  cursor: not-allowed;
  opacity: 0.68;
}

.asset-card--selected {
  border-color: var(--ember);
  background: #ffffff;
  box-shadow: 0 0 0 1px var(--ember);
}

.asset-top {
  display: flex;
  align-items: flex-start;
  gap: 8px;
}

.asset-badge {
  display: grid;
  width: 34px;
  height: 30px;
  flex: 0 0 auto;
  place-items: center;
  border: 1px solid var(--line);
  border-radius: 8px;
  color: var(--muted);
  font-size: 9px;
  background: #ffffff;
}

.asset-copy {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-direction: column;
  gap: 3px;
}

.asset-copy strong {
  overflow: hidden;
  color: var(--text-soft);
  font-size: 12px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.asset-copy span {
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 10px;
}

.asset-status {
  flex: 0 0 auto;
  padding: 1px 6px;
  border-radius: 999px;
  color: var(--muted);
  font-size: 9px;
  white-space: nowrap;
  background: var(--surface-soft);
}

.asset-status--active {
  color: #a97623;
  background: #fdf1dc;
}

.asset-status--ready {
  color: #3f7a5c;
  background: #e4f2e9;
}

.asset-status--error {
  color: #b55f54;
  background: #fbe9e7;
}

.asset-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  margin-top: 8px;
  padding-top: 7px;
  border-top: 1px dashed var(--line);
}

.asset-note {
  color: var(--faint);
  font-size: 9px;
  line-height: 1.5;
}

.asset-note--offline {
  color: #b55f54;
}

.asset-time {
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 10px;
}

.pool-foot {
  padding: 9px 14px 11px;
  border-top: 1px solid var(--line);
  color: var(--faint);
  font-size: 9px;
  line-height: 1.6;
  background: #fbfcfa;
}
</style>