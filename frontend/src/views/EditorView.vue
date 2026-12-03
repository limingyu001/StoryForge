<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, type UploadFile } from 'element-plus'
import {
  ArrowLeft,
  Delete,
  FullScreen,
  Scissor,
  Upload,
  ZoomIn,
  ZoomOut,
} from '@element-plus/icons-vue'

import { extractErrorMessage } from '@/api/client'
import { uploadVideo } from '@/api/projects'
import AssetPool from '@/components/editor/AssetPool.vue'
import ClipInspector from '@/components/editor/ClipInspector.vue'
import PreviewStage from '@/components/editor/PreviewStage.vue'
import TimelineCanvas from '@/components/editor/TimelineCanvas.vue'
import { useEditingStore } from '@/stores/editing'
import { formatTimecode } from '@/utils/time'
import { validateVideoFile, VIDEO_ACCEPT } from '@/utils/upload'

const route = useRoute()
const router = useRouter()
const store = useEditingStore()

const projectId = computed(() => String(route.params.projectId ?? ''))
const project = computed(() => store.project)
const sequence = computed(() => store.sequence)
const selectedItem = computed(() => store.selectedItem)
const selectedAsset = computed(() => store.selectedAsset)
const fps = computed(() => sequence.value?.format.fps ?? 30)
const disabled = computed(() => store.saving || store.saveState === 'conflict')

const previewRef = ref<InstanceType<typeof PreviewStage> | null>(null)
const uploading = ref(false)
const uploadProgress = ref(0)

const canSplit = computed(() => {
  const item = selectedItem.value
  if (!item || disabled.value) return false
  return (
    store.playheadMs > item.timeline_start_ms &&
    store.playheadMs < item.timeline_end_ms
  )
})

const saveLabel = computed(() => {
  switch (store.saveState) {
    case 'saving':
      return '保存中…'
    case 'conflict':
      return '需要刷新'
    case 'error':
      return '保存失败'
    default:
      return '已保存'
  }
})

watch(
  projectId,
  (id) => {
    store.resetForProject()
    if (id) void store.loadEditor(id)
  },
  { immediate: true },
)

onMounted(() => {
  window.addEventListener('keydown', handleKeydown)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleKeydown)
})

function goBack(): void {
  void router.push({ name: 'project-detail', params: { projectId: projectId.value } })
}

function notifyFailure(): void {
  if (store.saveState !== 'conflict' && store.error) {
    ElMessage.error(store.error)
  }
}

async function addAsset(assetId: string, timelineStartMs?: number): Promise<void> {
  const durationKnown = store.assetsById[assetId]?.duration_ms !== null
  const ok = await store.addClip(assetId, timelineStartMs)
  if (!ok) {
    notifyFailure()
    return
  }
  if (!durationKnown) {
    ElMessage.warning('素材时长未知，默认按 5 秒加入，加入后再修剪。')
  }
}

function handleAddAsset(assetId: string): void {
  void addAsset(assetId)
}

function handleDropAdd(payload: { assetId: string; timelineStartMs: number }): void {
  void addAsset(payload.assetId, payload.timelineStartMs)
}

async function moveItem(payload: {
  itemId: string
  timelineStartMs: number
}): Promise<void> {
  const ok = await store.updateClip(payload.itemId, {
    timeline_start_ms: payload.timelineStartMs,
  })
  if (!ok) notifyFailure()
}

async function trimItem(payload: {
  itemId: string
  timelineStartMs: number
  sourceInMs: number
  sourceOutMs: number
}): Promise<void> {
  const ok = await store.updateClip(payload.itemId, {
    timeline_start_ms: payload.timelineStartMs,
    source_in_ms: payload.sourceInMs,
    source_out_ms: payload.sourceOutMs,
  })
  if (!ok) notifyFailure()
}

async function handleSplit(): Promise<void> {
  const item = selectedItem.value
  if (!item) {
    ElMessage.info('先选中一个片段再分割')
    return
  }
  if (
    store.playheadMs <= item.timeline_start_ms ||
    store.playheadMs >= item.timeline_end_ms
  ) {
    ElMessage.info('把播放头放到片段内部再分割')
    return
  }
  const ok = await store.splitSelected()
  if (!ok) notifyFailure()
}

async function handleDelete(): Promise<void> {
  if (!selectedItem.value) return
  const ok = await store.deleteSelected()
  if (!ok) notifyFailure()
}

async function handleRefresh(): Promise<void> {
  const ok = await store.reload()
  if (!ok) ElMessage.error(store.error || '刷新失败')
}

async function handleUploadFile(file: File): Promise<void> {
  if (!projectId.value || uploading.value) return
  const error = validateVideoFile(file)
  if (error) {
    ElMessage.error(error)
    return
  }

  uploading.value = true
  uploadProgress.value = 0
  try {
    await uploadVideo(projectId.value, file, (percent) => {
      uploadProgress.value = percent
    })
    const reloaded = await store.reload()
    if (reloaded) {
      ElMessage.success('视频已上传，素材池已刷新')
    } else {
      ElMessage.warning('视频已上传，但素材池刷新失败，请点“刷新素材”重试')
    }
  } catch (raw) {
    ElMessage.error(extractErrorMessage(raw))
  } finally {
    uploading.value = false
  }
}

function handleUploadChange(uploadFile: UploadFile): void {
  const raw = uploadFile.raw
  if (raw) void handleUploadFile(raw)
}

function zoomIn(): void {
  store.setZoom(store.pxPerSecond * 1.25)
}

function zoomOut(): void {
  store.setZoom(store.pxPerSecond / 1.25)
}

function fitTimeline(): void {
  store.fitToSequence(Math.max(window.innerWidth - 840, 420))
}

function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  const element = target
  const tag = element.tagName.toLowerCase()
  return (
    tag === 'input' ||
    tag === 'textarea' ||
    tag === 'select' ||
    element.isContentEditable
  )
}

function handleKeydown(event: KeyboardEvent): void {
  if (isTypingTarget(event.target)) return
  if (event.target instanceof HTMLVideoElement) return
  if (store.saveState === 'conflict') return

  if (event.key === 'Delete' || event.key === 'Backspace') {
    event.preventDefault()
    void handleDelete()
  } else if (event.key === 's' || event.key === 'S') {
    event.preventDefault()
    void handleSplit()
  } else if (event.key === ' ') {
    event.preventDefault()
    void previewRef.value?.togglePlayback()
  } else if (event.key === 'Escape') {
    store.selectItem(null)
  }
}
</script>

<template>
  <div class="editor-view">
    <div v-if="store.loading" class="editor-loading" aria-label="正在加载剪辑工作台">
      <span class="skeleton skeleton-head"></span>
      <div class="skeleton-grid">
        <span class="skeleton skeleton-panel"></span>
        <span class="skeleton skeleton-panel skeleton-panel--tall"></span>
        <span class="skeleton skeleton-panel"></span>
      </div>
    </div>

    <section v-else-if="!project || !sequence" class="editor-error">
      <span class="error-code">剪辑工作台没有打开</span>
      <h1>这一页空空的。</h1>
      <p>{{ store.error || '没有找到这个项目，或者服务暂时没有回应。' }}</p>
      <div class="error-actions">
        <el-button type="primary" @click="handleRefresh">再试一次</el-button>
        <el-button @click="goBack">返回项目</el-button>
      </div>
    </section>

    <template v-else>
      <header class="editor-head">
        <div class="head-left">
          <button type="button" class="back-link" @click="goBack">
            <el-icon><ArrowLeft /></el-icon>
            返回项目
          </button>
          <div class="title-group">
            <h1>{{ project.project_name }}</h1>
            <span class="revision">版本 {{ project.revision }}</span>
            <span class="save-state" :class="`save-state--${store.saveState}`">
              {{ saveLabel }}
            </span>
          </div>
        </div>
        <div class="head-actions">
          <el-upload
            :auto-upload="false"
            :show-file-list="false"
            :accept="VIDEO_ACCEPT"
            :disabled="uploading || store.saving"
            :on-change="handleUploadChange"
          >
            <el-button type="primary" :loading="uploading">
              <el-icon><Upload /></el-icon>
              上传视频
            </el-button>
          </el-upload>
        </div>
      </header>

      <div v-if="store.saveState === 'conflict'" class="editor-banner editor-banner--conflict">
        <span>这个项目在另一个窗口被改过。刷新后继续。</span>
        <el-button size="small" type="primary" @click="handleRefresh">刷新</el-button>
      </div>

      <div
        v-if="project.recovered_from === 'backup'"
        class="editor-banner editor-banner--recover"
      >
        工程文件损坏，已从备份恢复。请检查最近一次编辑。
      </div>

      <div v-if="store.saveState === 'error' && store.error" class="editor-banner editor-banner--error">
        {{ store.error }}
      </div>

      <div class="editor-grid">
        <AssetPool
          :project="project"
          :busy="disabled"
          :uploading="uploading"
          :upload-progress="uploadProgress"
          @add="handleAddAsset"
          @upload="handleUploadFile"
          @refresh="handleRefresh"
        />

        <div class="editor-center">
          <PreviewStage
            ref="previewRef"
            :project-id="projectId"
            :item="selectedItem"
            :asset="selectedAsset"
            :playhead-ms="store.playheadMs"
            :fps="fps"
            @update-playhead="store.setPlayhead"
          />

          <section class="timeline-panel">
            <div class="timeline-toolbar">
              <div class="toolbar-group">
                <el-button size="small" :disabled="!canSplit" @click="handleSplit">
                  <el-icon><Scissor /></el-icon>
                  分割
                </el-button>
                <el-button
                  size="small"
                  :disabled="!selectedItem || disabled"
                  @click="handleDelete"
                >
                  <el-icon><Delete /></el-icon>
                  删除
                </el-button>
              </div>

              <span class="toolbar-time">{{ formatTimecode(store.playheadMs, fps) }}</span>

              <div class="toolbar-group">
                <el-button size="small" circle :disabled="disabled" @click="zoomOut">
                  <el-icon><ZoomOut /></el-icon>
                </el-button>
                <span class="zoom-value">{{ Math.round(store.pxPerSecond) }} px/s</span>
                <el-button size="small" circle :disabled="disabled" @click="zoomIn">
                  <el-icon><ZoomIn /></el-icon>
                </el-button>
                <el-button size="small" :disabled="disabled" @click="fitTimeline">
                  <el-icon><FullScreen /></el-icon>
                  适配
                </el-button>
              </div>
            </div>

            <TimelineCanvas
              :sequence="sequence"
              :assets-by-id="store.assetsById"
              :playhead-ms="store.playheadMs"
              :px-per-second="store.pxPerSecond"
              :selected-item-id="store.selectedItemId"
              :disabled="disabled"
              @select-item="store.selectItem"
              @set-playhead="store.setPlayhead"
              @add-asset="handleDropAdd"
              @move-item="moveItem"
              @trim-item="trimItem"
            />
          </section>
        </div>

        <ClipInspector
          :item="selectedItem"
          :asset="selectedAsset"
          :fps="fps"
          :playhead-ms="store.playheadMs"
          :disabled="disabled"
          @split="handleSplit"
          @delete="handleDelete"
        />
      </div>
    </template>
  </div>
</template>

<style scoped>
.editor-view {
  min-height: calc(100vh - 66px);
}

.editor-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 20px;
  margin-bottom: 12px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--line);
}

.head-left {
  min-width: 0;
}

.back-link {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 0;
  border: 0;
  margin-bottom: 6px;
  color: var(--muted);
  font-size: 11px;
  cursor: pointer;
  background: transparent;
  transition: color 160ms ease;
}

.back-link:hover {
  color: var(--ember);
}

.title-group {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 9px;
}

.title-group h1 {
  font-family: var(--font-display);
  font-size: clamp(22px, 2.6vw, 30px);
  font-weight: 700;
  letter-spacing: -0.02em;
  line-height: 1.2;
}

.revision {
  padding: 2px 8px;
  border-radius: 999px;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 9px;
  background: var(--surface-soft);
}

.save-state {
  color: var(--faint);
  font-size: 10px;
}

.save-state--saved {
  color: var(--success);
}

.save-state--saving {
  color: #a97623;
}

.save-state--conflict,
.save-state--error {
  color: var(--danger);
}

.head-actions {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 8px;
}

.head-actions :deep(.el-upload) {
  display: inline-flex;
}

.editor-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
  padding: 8px 12px;
  border: 1px solid var(--line);
  border-radius: 10px;
  font-size: 11px;
}

.editor-banner--conflict {
  border-color: #f0d3cf;
  color: #a8584d;
  background: #fdf4f2;
}

.editor-banner--recover {
  border-color: #f4e3c5;
  color: #8a7560;
  background: #fdf8ee;
}

.editor-banner--error {
  border-color: #f0d3cf;
  color: #a8584d;
  background: #fdf4f2;
}

.editor-grid {
  display: grid;
  align-items: start;
  gap: 14px;
  grid-template-columns: 250px minmax(0, 1fr) 268px;
}

.editor-center {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 12px;
}

.timeline-panel {
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: 16px;
  background: #ffffff;
}

.timeline-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 10px;
  border-bottom: 1px solid var(--line);
}

.toolbar-group {
  display: flex;
  align-items: center;
  gap: 5px;
}

.toolbar-time {
  color: var(--text-soft);
  font-family: var(--font-mono);
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.02em;
}

.zoom-value {
  min-width: 48px;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 9px;
  text-align: center;
}

.timeline-panel :deep(.timeline-shell) {
  border: 0;
  border-radius: 0;
}

.editor-loading {
  padding-top: 6px;
}

.skeleton {
  display: block;
  border-radius: 12px;
  background: linear-gradient(90deg, #eef3ef 25%, #e4ebe6 50%, #eef3ef 75%);
  background-size: 200% 100%;
  animation: shimmer 1.8s linear infinite;
}

.skeleton-head {
  width: min(420px, 55%);
  height: 38px;
  margin-bottom: 18px;
}

.skeleton-grid {
  display: grid;
  gap: 14px;
  grid-template-columns: 250px minmax(0, 1fr) 268px;
}

.skeleton-panel {
  height: 340px;
}

.skeleton-panel--tall {
  height: 520px;
}

.editor-error {
  display: flex;
  min-height: 60vh;
  align-items: center;
  flex-direction: column;
  justify-content: center;
  padding: 40px 20px;
  text-align: center;
}

.error-code {
  color: var(--ember);
  font-size: 11px;
}

.editor-error h1 {
  margin-top: 10px;
  font-family: var(--font-display);
  font-size: clamp(28px, 4vw, 40px);
  font-weight: 700;
  letter-spacing: -0.03em;
}

.editor-error p {
  max-width: 430px;
  margin-top: 10px;
  color: var(--muted);
  font-size: 12px;
  line-height: 1.7;
}

.error-actions {
  display: flex;
  gap: 8px;
  margin-top: 18px;
}

@media (max-width: 1300px) {
  .editor-grid,
  .skeleton-grid {
    grid-template-columns: 224px minmax(0, 1fr) 240px;
  }
}

@media (max-width: 1120px) {
  .editor-grid,
  .skeleton-grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .skeleton-panel {
    height: 220px;
  }
}

@media (max-width: 760px) {
  .editor-head {
    align-items: flex-start;
    flex-direction: column;
    gap: 10px;
  }

  .head-actions {
    width: 100%;
  }

  .timeline-toolbar {
    align-items: flex-start;
    flex-wrap: wrap;
  }
}
</style>