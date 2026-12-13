<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox, type UploadFile } from 'element-plus'
import {
  ArrowLeft,
  Clock,
  CopyDocument,
  Delete,
  Film,
  MagicStick,
  Scissor,
  Upload,
  UploadFilled,
  VideoPlay,
} from '@element-plus/icons-vue'

import {
  getAnalysisOverall,
  getAnalysisRun,
  getProjectAnalysis,
  reindexAnalysis,
  startAllAnalysis,
  startAnalysis as startAnalysisRequest,
} from '@/api/analysis'
import { extractErrorMessage } from '@/api/client'
import { deleteMedia, getMediaContentUrl, getProject } from '@/api/projects'
import StatusBadge from '@/components/StatusBadge.vue'
import { useProjectStore } from '@/stores/projects'
import type {
  AnalysisIndex,
  AnalysisRun,
  AnalysisScene,
  AnalysisWarning,
} from '@/types/analysis'
import {
  ORIENTATION_LABELS,
  STATUS_META,
  type MediaFile,
  type ProjectStatus,
} from '@/types/project'
import {
  formatBytes,
  formatDateTime,
  formatFileExtension,
  formatShortDate,
  getPrimaryVideo,
  getProjectMediaCount,
  getProjectMediaSize,
} from '@/utils/format'
import { validateVideoFile, MEDIA_ACCEPT } from '@/utils/upload'

type PreviewMode = 'source' | 'render'
type PipelineState = 'done' | 'current' | 'idle'
type RunTone = 'neutral' | 'active' | 'done' | 'error' | 'ready'

interface PipelineStep {
  code: string
  title: string
  description: string
  state: PipelineState
  tag?: string
}

const STATUS_ORDER: ProjectStatus[] = [
  'created',
  'uploaded',
  'analyzing',
  'analyzed',
  'editing',
  'rendering',
  'completed',
]

const RUN_STATUS_META: Record<string, { label: string; tone: RunTone }> = {
  queued: { label: '排队中', tone: 'neutral' },
  running: { label: '分析中', tone: 'active' },
  succeeded: { label: '分析完成', tone: 'done' },
  partial: { label: '部分完成', tone: 'ready' },
  failed: { label: '分析失败', tone: 'error' },
  canceled: { label: '已取消', tone: 'neutral' },
}

const POLL_INTERVAL_MS = 2500

const store = useProjectStore()
const route = useRoute()
const router = useRouter()

const projectId = computed(() => String(route.params.projectId ?? ''))
const project = computed(() => {
  const current = store.currentProject
  return current && current.id === projectId.value ? current : null
})

const previewMode = ref<PreviewMode>('source')
const selectedMediaId = ref('')
const playbackError = ref('')
const videoRef = ref<HTMLVideoElement | null>(null)

const analysisRuns = ref<Record<string, AnalysisRun>>({})
const analysisIndex = ref<AnalysisIndex | null>(null)
const analysisIndexRunId = ref('')
const analysisError = ref('')
const startingMediaId = ref('')
const startingAllAnalysis = ref(false)
const reindexingRunId = ref('')
let pollTimer: number | null = null
let polling = false
let pendingUploads: File[] = []
let uploadFlushTimer: number | null = null

watch(
  projectId,
  async (id) => {
    if (!id) return
    previewMode.value = 'source'
    selectedMediaId.value = ''
    playbackError.value = ''
    analysisRuns.value = {}
    analysisIndex.value = null
    analysisIndexRunId.value = ''
    analysisError.value = ''
    stopPolling()
    pendingUploads = []
    if (uploadFlushTimer !== null) {
      window.clearTimeout(uploadFlushTimer)
      uploadFlushTimer = null
    }

    const loaded = await store.loadProject(id)
    if (!loaded) return
    selectedMediaId.value = getPrimaryVideo(loaded)?.id ?? ''
    await loadProjectAnalysis(id)
  },
  { immediate: true },
)

watch(selectedMediaId, () => {
  playbackError.value = ''
  analysisIndex.value = null
  analysisIndexRunId.value = ''
  void loadSelectedIndex()
})

onBeforeUnmount(() => {
  stopPolling()
  if (uploadFlushTimer !== null) {
    window.clearTimeout(uploadFlushTimer)
  }
})

const mediaCount = computed(() =>
  project.value ? getProjectMediaCount(project.value) : 0,
)
const totalSize = computed(() =>
  project.value ? getProjectMediaSize(project.value) : 0,
)
const selectedMedia = computed(() => {
  if (!project.value) return undefined
  return (
    project.value.media_files.find((media) => media.id === selectedMediaId.value) ??
    getPrimaryVideo(project.value)
  )
})
const videoUrl = computed(() => {
  if (!project.value || !selectedMedia.value) return ''
  return getMediaContentUrl(project.value.id, selectedMedia.value.id)
})
const isImageMedia = computed(
  () => selectedMedia.value?.file_type === 'image',
)
const projectCode = computed(() => {
  if (!project.value) return '—'
  return project.value.id.replace(/^project_/, '').slice(-6).toUpperCase()
})
const statusHint = computed(() =>
  project.value ? STATUS_META[project.value.status].hint : '',
)

const selectedAnalysis = computed<AnalysisRun | undefined>(() =>
  selectedMedia.value ? analysisRuns.value[selectedMedia.value.id] : undefined,
)
const mediaRows = computed(() =>
  (project.value?.media_files ?? []).map((media) => ({
    media,
    run: analysisRuns.value[media.id],
  })),
)
const analysisActive = computed(() =>
  Object.values(analysisRuns.value).some(isRunActive),
)
const videoMedia = computed(
  () => project.value?.media_files.filter((media) => media.file_type === 'video') ?? [],
)
const pendingAnalysisMedia = computed(() =>
  videoMedia.value.filter((media) => {
    const run = analysisRuns.value[media.id]
    if (!run) return true
    if (isRunActive(run)) return false
    return !run.index_available
  }),
)
const analyzableMediaCount = computed(() => pendingAnalysisMedia.value.length)
const analyzeAllLabel = computed(() => {
  if (analyzableMediaCount.value) {
    return `一键分析 ${analyzableMediaCount.value} 个视频`
  }
  if (analysisActive.value) return '分析进行中'
  return '都已分析'
})

const FRIENDLY_WARNINGS: Record<string, string> = {
  frame_chunks_truncated: '视频比较长，有一部分画面没有放进检索。',
  index_truncated: '内容比较多，摘要里只展示了一部分。',
}

const visibleWarnings = computed(() => {
  const warnings = selectedAnalysis.value?.warnings ?? []
  return warnings
    .map((warning) => {
      if (typeof warning === 'string') return warning
      const code = typeof warning.code === 'string' ? warning.code : ''
      if (code === 'embedding_batches') return ''
      if (FRIENDLY_WARNINGS[code]) return FRIENDLY_WARNINGS[code]
      return warningText(warning)
    })
    .filter((warning) => warning.trim().length > 0)
})

const analysisStateTone = computed<'idle' | 'active' | 'ready' | 'error'>(() => {
  if (analysisActive.value) return 'active'
  const run = selectedAnalysis.value
  if (run?.engine_status === 'failed' || run?.index_status === 'failed') return 'error'
  if (run?.index_available) return 'ready'
  return 'idle'
})

const analysisStateLabel = computed(() => {
  if (!project.value?.media_files.length) return '等待视频'
  if (analysisActive.value) return '正在分析'
  const run = selectedAnalysis.value
  if (run?.engine_status === 'failed') return '分析失败'
  if (run?.index_status === 'failed') return '需要重新整理'
  if (run?.index_available) return '可以查看了'
  return '等待开始'
})

const pipelineSteps = computed<PipelineStep[]>(() => {
  if (!project.value) return []

  const statusIndex = STATUS_ORDER.indexOf(project.value.status)
  const hasSource = project.value.media_files.length > 0
  const futureTag = '待接入'

  return [
    {
      code: '01',
      title: '素材入库',
      description: '原始视频写入独立项目目录',
      state: hasSource ? 'done' : 'current',
    },
    {
      code: '02',
      title: '内容分析',
      description: '镜头、台词与情绪节奏',
      state: statusIndex > 2 ? 'done' : statusIndex === 2 ? 'current' : 'idle',
      tag: statusIndex < 2 ? futureTag : undefined,
    },
    {
      code: '03',
      title: '剪辑规划',
      description: '在时间线上铺片、修剪、分割',
      state: statusIndex > 4 ? 'done' : statusIndex === 4 ? 'current' : 'idle',
      tag: statusIndex < 4 ? futureTag : undefined,
    },
    {
      code: '04',
      title: '渲染输出',
      description: '由执行器生成最终成片',
      state: statusIndex > 5 ? 'done' : statusIndex === 5 ? 'current' : 'idle',
      tag: statusIndex < 5 ? futureTag : undefined,
    },
  ]
})

function isRunActive(run: AnalysisRun | undefined): boolean {
  if (!run) return false
  return (
    run.engine_status === 'queued' ||
    run.engine_status === 'running' ||
    run.index_status === 'indexing'
  )
}

function runMeta(run: AnalysisRun | undefined): { label: string; tone: RunTone } {
  if (!run) return { label: '未分析', tone: 'neutral' }
  if (run.engine_status === 'failed') {
    return RUN_STATUS_META.failed
  }
  if (run.index_status === 'failed') {
    return { label: '索引失败', tone: 'error' }
  }
  if (run.index_status === 'indexing') {
    return { label: '入库中', tone: 'active' }
  }
  return RUN_STATUS_META[run.engine_status] ?? RUN_STATUS_META.queued
}

function warningText(warning: AnalysisWarning): string {
  if (typeof warning === 'string') return warning
  const message = warning.message
  if (typeof message === 'string' && message) return message
  const code = warning.code
  return typeof code === 'string' ? code : '未知警告'
}

function formatSpan(span?: { start_ms: number | null; end_ms: number | null } | null): string {
  if (!span || span.start_ms == null) return '--:--'
  const format = (value: number): string => {
    const total = Math.max(0, Math.floor(value / 1000))
    const minutes = Math.floor(total / 60)
    const seconds = total % 60
    return `${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`
  }
  if (span.end_ms == null) return format(span.start_ms)
  return `${format(span.start_ms)} - ${format(span.end_ms)}`
}

function formatElapsed(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds))
  const minutes = Math.floor(total / 60)
  const rest = total % 60
  return minutes > 0 ? `${minutes} 分 ${String(rest).padStart(2, '0')} 秒` : `${rest} 秒`
}

function applyRun(run: AnalysisRun) {
  analysisRuns.value = { ...analysisRuns.value, [run.media_id]: run }
}

function syncPolling() {
  stopPolling()
  if (analysisActive.value) {
    pollTimer = window.setInterval(() => {
      void pollAnalysis()
    }, POLL_INTERVAL_MS)
  }
}

function stopPolling() {
  if (pollTimer !== null) {
    window.clearInterval(pollTimer)
    pollTimer = null
  }
}

async function loadProjectAnalysis(id: string) {
  analysisError.value = ''
  try {
    const runs = await getProjectAnalysis(id)
    const map: Record<string, AnalysisRun> = {}
    for (const run of runs) map[run.media_id] = run
    analysisRuns.value = map
    syncPolling()
    await loadSelectedIndex()
  } catch (error) {
    analysisError.value = extractErrorMessage(error)
  }
}

async function loadSelectedIndex() {
  const run = selectedAnalysis.value
  if (!run || !run.index_available) {
    analysisIndex.value = null
    analysisIndexRunId.value = ''
    return
  }
  if (analysisIndexRunId.value === run.run_id && analysisIndex.value) return
  try {
    analysisIndex.value = await getAnalysisOverall(run.run_id)
    analysisIndexRunId.value = run.run_id
  } catch (error) {
    analysisIndex.value = null
    analysisIndexRunId.value = ''
    analysisError.value = extractErrorMessage(error)
  }
}

async function pollAnalysis() {
  if (polling) return
  polling = true
  try {
    const active = Object.values(analysisRuns.value).filter(isRunActive)
    if (!active.length) {
      stopPolling()
      return
    }
    let becameReady = false
    for (const run of active) {
      try {
        const updated = await getAnalysisRun(run.run_id)
        applyRun(updated)
        if (updated.index_available) becameReady = true
      } catch {
        // Keep the last known state; the next tick retries.
      }
    }
    if (becameReady) await loadSelectedIndex()
    if (!Object.values(analysisRuns.value).some(isRunActive)) {
      stopPolling()
      if (projectId.value) {
        try {
          const fresh = await getProject(projectId.value)
          if (store.currentProject?.id === fresh.id) {
            store.currentProject = fresh
          }
        } catch {
          // Keep the last known status; the next user action retries.
        }
        await loadProjectAnalysis(projectId.value)
      }
    }
  } finally {
    polling = false
  }
}

async function handleStartAnalysis(mediaId: string, force = false) {
  if (!project.value || startingMediaId.value) return
  startingMediaId.value = mediaId
  analysisError.value = ''
  try {
    const run = await startAnalysisRequest(project.value.id, mediaId, force)
    applyRun(run)
    if (store.currentProject) {
      store.currentProject.status = 'analyzing'
    }
    analysisIndex.value = null
    analysisIndexRunId.value = ''
    selectedMediaId.value = mediaId
    previewMode.value = 'source'
    syncPolling()
    ElMessage.success(force ? '已经重新开始分析了，稍等一下。' : '开始分析了，稍等一下。')
  } catch (error) {
    ElMessage.error(extractErrorMessage(error))
  } finally {
    startingMediaId.value = ''
  }
}

async function handleReanalyze(mediaId: string) {
  try {
    await ElMessageBox.confirm(
      '重新分析会再看一遍视频，完成后会换成新的结果。要现在重新分析吗？',
      '重新分析',
      { type: 'warning', confirmButtonText: '重新分析', cancelButtonText: '先不用' },
    )
  } catch {
    return
  }
  await handleStartAnalysis(mediaId, true)
}

async function handleReindex(runId: string) {
  if (reindexingRunId.value) return
  reindexingRunId.value = runId
  try {
    const run = await reindexAnalysis(runId)
    applyRun(run)
    syncPolling()
    ElMessage.success('开始重新整理了，稍等一下。')
  } catch (error) {
    ElMessage.error(extractErrorMessage(error))
  } finally {
    reindexingRunId.value = ''
  }
}

async function handleAnalyzeAll() {
  if (!project.value || startingAllAnalysis.value) return
  startingAllAnalysis.value = true
  analysisError.value = ''
  try {
    const result = await startAllAnalysis(project.value.id)
    await loadProjectAnalysis(project.value.id)
    try {
      const fresh = await getProject(project.value.id)
      if (store.currentProject?.id === fresh.id) {
        store.currentProject = fresh
      }
    } catch {
      // The run list already reflects the queue; status refresh is best effort.
    }

    if (result.failed > 0) {
      const firstFailure = result.items.find((item) => item.action === 'failed')
      ElMessage.warning(
        `${result.started + result.reindexed} 个视频已加入，${result.failed} 个失败${
          firstFailure?.message ? `：${firstFailure.message}` : ''
        }`,
      )
    } else if (result.started || result.reindexed) {
      const parts: string[] = []
      if (result.started) parts.push(`${result.started} 个视频加入分析队列`)
      if (result.reindexed) parts.push(`${result.reindexed} 个视频重新整理索引`)
      ElMessage.success(parts.join('，'))
    } else {
      ElMessage.info('所有视频都已经分析过了')
    }
  } catch (error) {
    ElMessage.error(extractErrorMessage(error))
  } finally {
    startingAllAnalysis.value = false
  }
}

async function seekToScene(scene: AnalysisScene) {
  const run = selectedAnalysis.value
  if (run && run.media_id !== selectedMediaId.value) {
    selectedMediaId.value = run.media_id
  }
  await nextTick()
  const video = videoRef.value
  const start = scene.span?.start_ms ?? 0
  if (video) {
    video.currentTime = Math.max(0, start / 1000)
    void video.play().catch(() => undefined)
  }
}

function handleUpload(uploadFile: UploadFile) {
  const raw = uploadFile.raw
  if (!raw || !project.value) return

  const error = validateVideoFile(raw)
  if (error) {
    ElMessage.error(`${raw.name}：${error}`)
    return
  }

  // Element Plus emits one change event per selected file, so collect the
  // batch and flush it once after the picker finishes.
  pendingUploads.push(raw)
  if (uploadFlushTimer !== null) {
    window.clearTimeout(uploadFlushTimer)
  }
  uploadFlushTimer = window.setTimeout(() => {
    void flushUploadQueue()
  }, 0)
}

async function flushUploadQueue() {
  uploadFlushTimer = null
  const files = pendingUploads
  pendingUploads = []
  if (!files.length || !project.value) return

  const unique = files.filter(
    (file, index) =>
      files.findIndex(
        (item) =>
          item.name === file.name &&
          item.size === file.size &&
          item.lastModified === file.lastModified,
      ) === index,
  )

  try {
    const result = await store.uploadVideos(project.value.id, unique)
    if (result.uploaded.length) {
      selectedMediaId.value = result.uploaded[result.uploaded.length - 1].id
      previewMode.value = 'source'
    }
    await loadProjectAnalysis(project.value.id)
    if (result.errors.length) {
      const names = result.errors
        .slice(0, 3)
        .map((item) => item.fileName)
        .join('、')
      ElMessage.warning(
        `${result.uploaded.length} 个素材放进来了，${result.errors.length} 个失败：${names}`,
      )
    } else if (result.uploaded.length) {
      ElMessage.success(`${result.uploaded.length} 个素材已经放进这个项目了`)
    }
  } catch (uploadError) {
    ElMessage.error(extractErrorMessage(uploadError))
  }
}

function selectMedia(mediaId: string) {
  selectedMediaId.value = mediaId
  previewMode.value = 'source'
}

async function handleDeleteMedia(media: MediaFile): Promise<void> {
  if (!project.value) return
  try {
    await ElMessageBox.confirm(
      `确定删除「${media.file_name}」吗？源文件和分析结果会一并删除。时间线仍在使用时无法删除。`,
      '删除素材',
      {
        confirmButtonText: '删除',
        cancelButtonText: '取消',
        type: 'warning',
      },
    )
  } catch {
    return
  }
  try {
    await deleteMedia(project.value.id, media.id)
    const loaded = await store.loadProject(project.value.id)
    if (!loaded) {
      ElMessage.warning('素材已删除，但项目刷新失败，请手动刷新')
      return
    }
    if (selectedMediaId.value === media.id) {
      selectedMediaId.value = loaded.media_files[0]?.id ?? null
    }
    ElMessage.success('素材已删除')
  } catch (raw) {
    ElMessage.error(extractErrorMessage(raw))
  }
}

function handleVideoError() {
  playbackError.value = '这个视频浏览器可能放不了，试试 MP4（H.264）格式吧。'
}

async function copyProjectId() {
  if (!project.value) return
  try {
    await navigator.clipboard.writeText(project.value.id)
    ElMessage.success('项目编号已复制')
  } catch {
    ElMessage.error('复制失败，可以手动选中项目编号')
  }
}

function goEditor() {
  if (!project.value || !project.value.media_files.length) return
  void router.push({ name: 'project-editor', params: { projectId: project.value.id } })
}

async function handleDeleteProject(): Promise<void> {
  const current = project.value
  if (!current) return
  try {
    await ElMessageBox.confirm(
      `删除「${current.name}」？项目里的素材、分析结果和剪辑工程都会一起删除，无法恢复。`,
      '删除项目',
      {
        type: 'warning',
        confirmButtonText: '删除项目',
        cancelButtonText: '取消',
        confirmButtonClass: 'el-button--danger',
      },
    )
  } catch {
    return
  }
  try {
    await store.deleteProject(current.id)
    ElMessage.success('项目已删除')
    await router.push({ name: 'home' })
  } catch (error) {
    ElMessage.error(extractErrorMessage(error))
  }
}

function retryLoad() {
  if (projectId.value) {
    void store.loadProject(projectId.value).then((loaded) => {
      if (loaded) void loadProjectAnalysis(loaded.id)
    })
  }
}
</script>

<template>
  <div class="detail-view">
    <div v-if="store.loadingProject" class="detail-skeleton" aria-label="正在加载项目">
      <span class="skeleton-block skeleton-back"></span>
      <span class="skeleton-block skeleton-title"></span>
      <div class="skeleton-grid">
        <span class="skeleton-block skeleton-panel skeleton-panel--large"></span>
        <div class="skeleton-side">
          <span class="skeleton-block skeleton-panel"></span>
          <span class="skeleton-block skeleton-panel skeleton-panel--tall"></span>
        </div>
      </div>
    </div>

    <section v-else-if="!project" class="error-state">
      <span class="error-code">项目没有打开</span>
      <h1>这一页空空的。</h1>
      <p>{{ store.detailError || '没有找到这个项目，或者服务暂时没有回应。' }}</p>
      <div class="error-actions">
        <el-button type="primary" @click="retryLoad">再试一次</el-button>
        <RouterLink to="/" custom v-slot="{ navigate }">
          <el-button @click="navigate">回到我的项目</el-button>
        </RouterLink>
      </div>
    </section>

    <template v-else>
      <RouterLink to="/" class="back-link">
        <el-icon><ArrowLeft /></el-icon>
        返回我的项目
      </RouterLink>

      <header class="project-hero">
        <div class="hero-copy">
          <div class="title-row">
            <h1>{{ project.name }}</h1>
            <StatusBadge :status="project.status" />
          </div>
          <div class="hero-meta">
            <span class="meta-item">
              <el-icon><Clock /></el-icon>
              创建于 {{ formatDateTime(project.created_at) }}
            </span>
            <span class="meta-divider" aria-hidden="true"></span>
            <span>{{ ORIENTATION_LABELS[project.orientation] }}</span>
            <span class="meta-divider" aria-hidden="true"></span>
            <span>{{ mediaCount }} 个素材</span>
            <span class="meta-divider" aria-hidden="true"></span>
            <span>{{ formatBytes(totalSize) }}</span>
          </div>
          <p class="status-hint">{{ statusHint }}</p>
        </div>

        <div class="hero-actions">
          <el-button
            class="ghost-button"
            :disabled="!project.media_files.length"
            @click="goEditor"
          >
            <el-icon><Scissor /></el-icon>
            进入剪辑工作台
          </el-button>
          <el-upload
            class="upload-action"
            multiple
            :auto-upload="false"
            :show-file-list="false"
            :accept="MEDIA_ACCEPT"
            :disabled="store.uploading"
            :on-change="handleUpload"
          >
            <el-button type="primary" :loading="store.uploading">
              <el-icon><Upload /></el-icon>
              上传素材
            </el-button>
          </el-upload>
          <el-button class="ghost-button" @click="copyProjectId">
            <el-icon><CopyDocument /></el-icon>
            项目编号
          </el-button>
          <el-button class="delete-project-button" type="danger" plain @click="handleDeleteProject">
            <el-icon><Delete /></el-icon>
            删除项目
          </el-button>
        </div>
      </header>

      <div class="detail-grid">
        <div class="primary-column">
          <section class="preview-panel">
            <div class="preview-head">
              <div class="preview-tabs" role="tablist" aria-label="预览模式">
                <button
                  type="button"
                  class="preview-tab"
                  :class="{ 'preview-tab--active': previewMode === 'source' }"
                  role="tab"
                  :aria-selected="previewMode === 'source'"
                  @click="previewMode = 'source'"
                >
                  视频素材
                </button>
                <button
                  type="button"
                  class="preview-tab"
                  :class="{ 'preview-tab--active': previewMode === 'render' }"
                  role="tab"
                  :aria-selected="previewMode === 'render'"
                  @click="previewMode = 'render'"
                >
                  成片预览
                  <span class="tab-lock">还没开放</span>
                </button>
              </div>

              <div class="preview-tools">
                <el-select
                  v-if="project.media_files.length > 1"
                  v-model="selectedMediaId"
                  class="source-select"
                  size="small"
                  placeholder="选择素材"
                >
                  <el-option
                    v-for="media in project.media_files"
                    :key="media.id"
                    :label="media.file_name"
                    :value="media.id"
                  />
                </el-select>
                <span class="source-count">{{ mediaCount }} 个素材</span>
              </div>
            </div>

            <div v-if="store.uploading" class="upload-strip">
              <div class="upload-strip-copy">
                <span>
                  正在上传
                  {{ Math.min(store.uploadQueueCompleted + 1, store.uploadQueueTotal) }}/{{ store.uploadQueueTotal }}
                  <template v-if="store.uploadCurrentName"> · {{ store.uploadCurrentName }}</template>
                </span>
                <span>{{ store.uploadProgress }}%</span>
              </div>
              <el-progress
                :percentage="store.uploadProgress"
                :show-text="false"
                :stroke-width="4"
                color="#4c8c74"
              />
            </div>

            <div v-if="previewMode === 'source'" class="video-stage">
              <img
                v-if="selectedMedia && videoUrl && isImageMedia"
                :key="videoUrl"
                :src="videoUrl"
                class="video-player"
                alt=""
              />
              <video
                v-else-if="selectedMedia && videoUrl"
                :key="videoUrl"
                ref="videoRef"
                class="video-player"
                :src="videoUrl"
                controls
                preload="metadata"
                playsinline
                @error="handleVideoError"
              ></video>

              <div v-else class="preview-empty">
                <span class="empty-icon">
                  <el-icon :size="24"><UploadFilled /></el-icon>
                </span>
                <h3>还没有素材</h3>
                <p>上传视频、音频或图片，让这个项目开始。</p>
                <el-upload
                  multiple
                  :auto-upload="false"
                  :show-file-list="false"
                  :accept="MEDIA_ACCEPT"
                  :disabled="store.uploading"
                  :on-change="handleUpload"
                >
                  <el-button type="primary" :loading="store.uploading">
                    <el-icon><Upload /></el-icon>
                    选择素材
                  </el-button>
                </el-upload>
              </div>

              <div v-if="playbackError" class="playback-error">{{ playbackError }}</div>
            </div>

            <div v-else class="render-stage">
              <span class="render-icon">
                <el-icon :size="24"><VideoPlay /></el-icon>
              </span>
              <h3>成片会在这里出现</h3>
              <p>剪辑和渲染还在搭建中。等它们接上以后，剪好的视频会出现在这里。</p>
              <span class="render-lock">还在搭建中</span>
            </div>

            <div class="preview-foot">
              <template v-if="selectedMedia">
                <span class="foot-label">视频</span>
                <span class="foot-name" :title="selectedMedia.file_name">
                  {{ selectedMedia.file_name }}
                </span>
                <span class="foot-size">{{ formatBytes(selectedMedia.file_size) }}</span>
              </template>
              <span v-else class="foot-empty">还没有视频</span>
              <span class="foot-hosted">保存在本地项目里</span>
            </div>
          </section>

          <section class="analysis-panel">
            <div class="panel-head">
              <div>
                <h2>内容分析</h2>
                <p class="panel-sub">看看视频里有什么</p>
              </div>
              <div class="analysis-head-actions">
                <el-button
                  v-if="videoMedia.length"
                  size="small"
                  class="analysis-all-button"
                  :loading="startingAllAnalysis"
                  :disabled="!analyzableMediaCount"
                  @click="handleAnalyzeAll"
                >
                  <el-icon v-if="!startingAllAnalysis"><MagicStick /></el-icon>
                  {{ analyzeAllLabel }}
                </el-button>
                <span class="panel-state" :class="`panel-state--${analysisStateTone}`">
                  {{ analysisStateLabel }}
                </span>
              </div>
            </div>

            <div v-if="!project.media_files.length" class="analysis-empty">
              <span class="analysis-icon">
                <el-icon :size="22"><MagicStick /></el-icon>
              </span>
              <div>
                <h3>还没有视频</h3>
                <p>上传一段视频，就能在这里看到画面、声音和对白。</p>
              </div>
            </div>

            <div v-else class="analysis-body analysis-body--stack">
              <div class="analysis-videos">
                <div
                  v-for="row in mediaRows"
                  :key="row.media.id"
                  class="analysis-video-row"
                  :class="{ 'analysis-video-row--active': row.media.id === selectedMediaId }"
                >
                  <button
                    type="button"
                    class="analysis-video-main"
                    @click="selectMedia(row.media.id)"
                  >
                    <span class="media-badge">{{ formatFileExtension(row.media.file_name) }}</span>
                    <span class="media-copy">
                      <strong :title="row.media.file_name">{{ row.media.file_name }}</strong>
                      <span v-if="row.media.file_type === 'audio'">音频素材，无需内容分析</span>
                      <span v-else-if="row.media.file_type === 'image'">图片素材，无需内容分析</span>
                      <span v-else-if="row.run">
                        {{ row.run.progress }}%<template v-if="isRunActive(row.run)">
                          ，{{ row.run.message || runMeta(row.run).label }}</template>
                      </span>
                      <span v-else>还没开始分析</span>
                    </span>
                  </button>

                  <span
                    v-if="row.run"
                    class="run-status"
                    :class="`run-status--${runMeta(row.run).tone}`"
                  >
                    {{ runMeta(row.run).label }}
                  </span>

                  <span v-if="row.media.file_type === 'audio'" class="run-status">
                    音频
                  </span>
                  <span
                    v-else-if="row.media.file_type === 'image'"
                    class="run-status"
                  >
                    图片
                  </span>
                  <template v-else>
                  <el-button
                    v-if="!row.run"
                    size="small"
                    :loading="startingMediaId === row.media.id"
                    @click="handleStartAnalysis(row.media.id)"
                  >
                    开始分析
                  </el-button>
                  <el-button
                    v-else-if="row.run && isRunActive(row.run)"
                    size="small"
                    disabled
                  >
                    {{ row.run?.engine_status === 'queued' ? '排队中' : '分析中' }}
                  </el-button>
                  <el-button
                    v-else-if="row.run?.engine_status === 'failed'"
                    size="small"
                    :loading="startingMediaId === row.media.id"
                    @click="handleStartAnalysis(row.media.id, true)"
                  >
                    再试一次
                  </el-button>
                  <el-button
                    v-else-if="row.run?.index_status === 'failed'"
                    size="small"
                    :loading="reindexingRunId === row.run?.run_id"
                    @click="handleReindex(row.run?.run_id ?? '')"
                  >
                    重新整理
                  </el-button>
                  <el-button
                    v-else-if="row.run?.index_available"
                    size="small"
                    @click="handleReanalyze(row.media.id)"
                  >
                    重新分析
                  </el-button>
                  <el-button
                    v-else
                    size="small"
                    :loading="startingMediaId === row.media.id"
                    @click="handleStartAnalysis(row.media.id, true)"
                  >
                    再试一次
                  </el-button>
                  </template>
                </div>
              </div>

              <div v-if="selectedAnalysis" class="analysis-detail">
                <div v-if="isRunActive(selectedAnalysis)" class="analysis-progress">
                  <div class="analysis-progress-head">
                    <span>{{ selectedAnalysis.media_file_name }}</span>
                    <span>{{ selectedAnalysis.progress }}%</span>
                  </div>
                  <el-progress
                    :percentage="selectedAnalysis.progress"
                    :show-text="false"
                    :stroke-width="4"
                    color="#4c8c74"
                  />
                  <div class="analysis-progress-meta">
                    <span>{{ selectedAnalysis.message || runMeta(selectedAnalysis).label }}</span>
                    <span>已用 {{ formatElapsed(selectedAnalysis.elapsed_seconds) }}</span>
                  </div>
                </div>

                <div
                  v-if="selectedAnalysis.engine_status === 'failed'"
                  class="analysis-alert"
                >
                  <strong>这次分析没有成功</strong>
                  <p>{{ selectedAnalysis.error || '分析引擎没能完成任务，可以再试一次。' }}</p>
                  <el-button size="small" @click="handleStartAnalysis(selectedAnalysis.media_id, true)">
                    再试一次
                  </el-button>
                </div>
                <div
                  v-else-if="selectedAnalysis.index_status === 'failed'"
                  class="analysis-alert"
                >
                  <strong>分析好了，但整理时出了点问题</strong>
                  <p>{{ selectedAnalysis.error || '可以只重新整理一次，不用再分析视频。' }}</p>
                  <el-button
                    size="small"
                    :loading="reindexingRunId === selectedAnalysis.run_id"
                    @click="handleReindex(selectedAnalysis.run_id)"
                  >
                    重新整理
                  </el-button>
                </div>

                <div v-if="visibleWarnings.length" class="analysis-warnings">
                  <span class="warning-label">小提示</span>
                  <ul>
                    <li
                      v-for="(warning, warningIndex) in visibleWarnings.slice(0, 3)"
                      :key="warningIndex"
                    >
                      {{ warning }}
                    </li>
                  </ul>
                </div>

                <template v-if="analysisIndex">
                  <div class="overall-card">
                    <div class="overall-head">
                      <span class="overall-label">整体摘要</span>
                      <span class="overall-stats">
                        {{ analysisIndex.stats?.scene_count ?? analysisIndex.scenes?.length ?? 0 }} 个场景，
                        {{ analysisIndex.stats?.utterance_count ?? 0 }} 句对白
                      </span>
                    </div>
                    <h3>{{ analysisIndex.overall?.title || selectedAnalysis.media_file_name }}</h3>
                    <p v-if="analysisIndex.overall?.one_line_summary" class="overall-one-line">
                      {{ analysisIndex.overall.one_line_summary }}
                    </p>
                    <div class="overall-tags">
                      <span v-if="analysisIndex.overall?.content_type" class="tag tag--accent">
                        {{ analysisIndex.overall.content_type }}
                      </span>
                      <span
                        v-for="tone in (analysisIndex.overall?.tone ?? []).slice(0, 4)"
                        :key="tone"
                        class="tag"
                      >
                        {{ tone }}
                      </span>
                    </div>
                    <div v-if="analysisIndex.overall?.keywords?.length" class="overall-keywords">
                      <span
                        v-for="keyword in (analysisIndex.overall?.keywords ?? []).slice(0, 8)"
                        :key="keyword"
                      >
                        # {{ keyword }}
                      </span>
                    </div>
                  </div>

                  <div class="scene-list-head">
                    <span>场景</span>
                    <span>共 {{ analysisIndex.scenes?.length ?? 0 }} 段</span>
                  </div>
                  <div class="scene-list">
                    <button
                      v-for="(scene, sceneIndex) in analysisIndex.scenes ?? []"
                      :key="scene.scene_id"
                      type="button"
                      class="scene-item"
                      @click="seekToScene(scene)"
                    >
                      <span class="scene-index">{{ sceneIndex + 1 }}</span>
                      <span class="scene-time">{{ formatSpan(scene.span) }}</span>
                      <span class="scene-copy">
                        <strong>{{ scene.summary || scene.scene_id }}</strong>
                        <span class="scene-tags">
                          <span v-if="scene.narrative_role" class="tag">{{ scene.narrative_role }}</span>
                          <span v-if="scene.highlight" class="tag tag--accent">高光</span>
                          <span
                            v-for="tag in (scene.tags ?? []).slice(0, 3)"
                            :key="tag"
                            class="tag"
                          >
                            {{ tag }}
                          </span>
                        </span>
                      </span>
                      <span class="scene-seek">播放这段</span>
                    </button>
                  </div>
                </template>

                <div
                  v-else-if="!isRunActive(selectedAnalysis) && !selectedAnalysis.error"
                  class="analysis-placeholder"
                >
                  {{
                    selectedAnalysis.index_status === 'ready'
                      ? '正在加载分析摘要…'
                      : '分析完成后，这里会出现整体摘要和场景列表。'
                  }}
                </div>
              </div>

              <div v-else-if="analysisError" class="analysis-alert">
                <p>{{ analysisError }}</p>
              </div>
              <div v-else class="analysis-placeholder">
                选一个视频看看分析状态，点“开始分析”就可以。
              </div>
            </div>

            <div class="analysis-foot">
              <el-icon><MagicStick /></el-icon>
              分析结果会保存在这个项目里。
              <el-button
                v-if="project.media_files.length"
                size="small"
                class="analysis-edit-link"
                @click="goEditor"
              >
                <el-icon><Scissor /></el-icon>
                去剪辑
              </el-button>
            </div>
          </section>
        </div>

        <aside class="side-column">
          <section class="info-panel">
            <div class="panel-head">
              <div>
                <h2>项目信息</h2>
                <p class="panel-sub">关于这个项目的小事</p>
              </div>
            </div>

            <dl class="info-list">
              <div class="info-row">
                <dt>状态</dt>
                <dd><StatusBadge :status="project.status" /></dd>
              </div>
              <div class="info-row">
                <dt>创建时间</dt>
                <dd>{{ formatDateTime(project.created_at) }}</dd>
              </div>
              <div class="info-row">
                <dt>最近更新</dt>
                <dd>{{ formatDateTime(project.updated_at) }}</dd>
              </div>
              <div class="info-row">
                <dt>项目编号</dt>
                <dd class="id-cell">
                  <code :title="project.id">{{ project.id }}</code>
                  <button
                    type="button"
                    class="copy-id"
                    aria-label="复制项目编号"
                    @click="copyProjectId"
                  >
                    <el-icon><CopyDocument /></el-icon>
                  </button>
                </dd>
              </div>
              <div class="info-row">
                <dt>视频数量</dt>
                <dd>{{ mediaCount }} 个</dd>
              </div>
            </dl>

            <div class="media-block">
              <div class="media-head">
                <span>视频文件</span>
                <span>共 {{ mediaCount }} 个</span>
              </div>

              <div v-if="project.media_files.length" class="media-list">
                <div
                  v-for="media in project.media_files"
                  :key="media.id"
                  class="media-item-row"
                >
                  <button
                    type="button"
                    class="media-item"
                    :class="{ 'media-item--active': media.id === selectedMediaId }"
                    :aria-pressed="media.id === selectedMediaId"
                    @click="selectMedia(media.id)"
                  >
                    <span class="media-badge">{{ formatFileExtension(media.file_name) }}</span>
                    <span class="media-copy">
                      <strong :title="media.file_name">{{ media.file_name }}</strong>
                      <span>{{ formatBytes(media.file_size) }}，{{ formatShortDate(media.created_at) }}</span>
                    </span>
                    <span v-if="media.id === selectedMediaId" class="media-live">正在看</span>
                    <el-icon v-else class="media-film"><Film /></el-icon>
                  </button>
                  <button
                    type="button"
                    class="media-delete"
                    title="删除素材"
                    @click.stop="handleDeleteMedia(media)"
                  >
                    <el-icon><Delete /></el-icon>
                  </button>
                </div>
              </div>
              <p v-else class="media-empty">还没有上传素材</p>
            </div>

            <p class="info-foot">视频保存在本地项目文件夹里，网页只负责读取和展示。</p>
          </section>

          <section class="pipeline-panel">
            <div class="panel-head">
              <div>
                <h2>剪辑流程</h2>
                <p class="panel-sub">从素材到成片的小路线</p>
              </div>
            </div>

            <div class="pipeline">
              <div
                v-for="(step, index) in pipelineSteps"
                :key="step.code"
                class="pipeline-step"
                :class="`pipeline-step--${step.state}`"
              >
                <div class="step-rail">
                  <span class="step-dot">{{ index + 1 }}</span>
                  <span v-if="index < pipelineSteps.length - 1" class="step-line"></span>
                </div>
                <div class="step-copy">
                  <div class="step-title">
                    <h3>{{ step.title }}</h3>
                    <span v-if="step.tag" class="step-tag">{{ step.tag }}</span>
                  </div>
                  <p>{{ step.description }}</p>
                </div>
              </div>
            </div>

            <div class="pipeline-note">
              <el-icon><MagicStick /></el-icon>
              剪辑工作台已开放，渲染还在路上。
            </div>
          </section>

        </aside>
      </div>

      <footer class="detail-footer">
        <span>StoryForge</span>
        <span>项目 {{ projectCode }}，更新于 {{ formatDateTime(project.updated_at) }}</span>
      </footer>
    </template>

  </div>
</template>

<style scoped>
.detail-view {
  min-height: calc(100vh - 110px);
}

.back-link {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 16px;
  color: var(--muted);
  font-size: 12px;
  transition: color 160ms ease;
}

.back-link:hover {
  color: var(--ember);
}

.project-hero {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 30px;
  margin-bottom: 24px;
  padding-bottom: 22px;
  border-bottom: 1px solid var(--line);
}

.hero-copy {
  min-width: 0;
}

.title-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}

.title-row h1 {
  font-family: var(--font-display);
  font-size: clamp(30px, 4vw, 44px);
  font-weight: 700;
  letter-spacing: -0.03em;
  line-height: 1.2;
}

.hero-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 9px;
  color: var(--muted);
  font-size: 12px;
}

.meta-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.meta-divider {
  width: 3px;
  height: 3px;
  border-radius: 50%;
  background: var(--faint);
}

.status-hint {
  margin-top: 6px;
  color: var(--faint);
  font-size: 12px;
}

.hero-actions {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 8px;
}

.upload-action {
  display: inline-flex;
}

.upload-action :deep(.el-upload) {
  display: inline-flex;
}

.ghost-button {
  border-color: var(--line);
  color: var(--text-soft);
  background: #ffffff;
}

.ghost-button:hover {
  border-color: var(--line-strong);
  color: var(--text);
  background: var(--surface-soft);
}

.detail-grid {
  display: grid;
  align-items: start;
  gap: 18px;
  grid-template-columns: minmax(0, 1.6fr) minmax(300px, 0.82fr);
}

.primary-column,
.side-column {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 18px;
}

.preview-panel,
.analysis-panel,
.info-panel,
.pipeline-panel {
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: 18px;
  background: #ffffff;
}

.preview-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 16px;
  border-bottom: 1px solid var(--line);
}

.preview-tabs {
  display: flex;
  gap: 3px;
  padding: 3px;
  border-radius: 999px;
  background: var(--surface-soft);
}

.preview-tab {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 30px;
  padding: 0 13px;
  border: 0;
  border-radius: 999px;
  color: var(--muted);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  background: transparent;
  transition:
    color 160ms ease,
    background 160ms ease;
}

.preview-tab:hover {
  color: var(--text-soft);
}

.preview-tab--active {
  color: var(--text);
  background: #ffffff;
  box-shadow: 0 1px 4px rgba(38, 50, 45, 0.08);
}

.tab-lock {
  padding: 1px 5px;
  border-radius: 5px;
  color: var(--faint);
  font-size: 9px;
  background: #ffffff;
}

.preview-tools {
  display: flex;
  align-items: center;
  gap: 10px;
}

.source-select {
  width: 160px;
}

.source-select :deep(.el-select__wrapper) {
  min-height: 30px;
  border-radius: 9px;
  background: #ffffff;
  box-shadow: 0 0 0 1px var(--line) inset;
}

.source-count {
  margin-left: auto;
  color: var(--faint);
  font-size: 11px;
  white-space: nowrap;
}

.upload-strip {
  padding: 10px 16px 8px;
  border-bottom: 1px solid var(--line);
  background: #fbfcfa;
}

.upload-strip-copy {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 6px;
  color: var(--muted);
  font-size: 11px;
}

.upload-strip-copy span:first-child {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.upload-strip-copy span:last-child {
  color: var(--ember);
  font-weight: 600;
}

.upload-strip :deep(.el-progress-bar__outer) {
  background: var(--surface-soft);
}

.video-stage {
  position: relative;
  display: grid;
  overflow: hidden;
  min-height: 310px;
  aspect-ratio: 16 / 9;
  place-items: center;
  background: #f0f4f1;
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
  padding: 40px 24px;
  text-align: center;
}

.empty-icon {
  display: grid;
  width: 54px;
  height: 54px;
  margin-bottom: 13px;
  place-items: center;
  border-radius: 17px;
  color: var(--ember);
  background: var(--ember-soft);
}

.preview-empty h3 {
  font-family: var(--font-display);
  font-size: 20px;
  font-weight: 700;
  letter-spacing: -0.02em;
}

.preview-empty p {
  margin: 5px 0 16px;
  color: var(--muted);
  font-size: 12px;
}

.playback-error {
  position: absolute;
  right: 14px;
  bottom: 14px;
  left: 14px;
  padding: 8px 12px;
  border-radius: 10px;
  color: #b55f54;
  font-size: 11px;
  text-align: center;
  background: #fdf4f2;
}

.render-stage {
  display: flex;
  overflow: hidden;
  min-height: 310px;
  align-items: center;
  flex-direction: column;
  justify-content: center;
  aspect-ratio: 16 / 9;
  padding: 32px 24px;
  text-align: center;
  background: #f7faf8;
}

.render-icon {
  display: grid;
  width: 52px;
  height: 52px;
  margin-bottom: 12px;
  place-items: center;
  border-radius: 50%;
  color: var(--ember);
  background: #ffffff;
  box-shadow: 0 2px 10px rgba(38, 50, 45, 0.08);
}

.render-stage h3 {
  font-family: var(--font-display);
  font-size: 20px;
  font-weight: 700;
  letter-spacing: -0.02em;
}

.render-stage > p {
  max-width: 340px;
  margin-top: 5px;
  color: var(--muted);
  font-size: 12px;
  line-height: 1.7;
}

.render-lock {
  display: inline-flex;
  margin-top: 14px;
  padding: 4px 9px;
  border-radius: 999px;
  color: var(--ember-bright);
  font-size: 10px;
  background: var(--ember-soft);
}

.preview-foot {
  display: flex;
  min-height: 40px;
  align-items: center;
  gap: 10px;
  padding: 9px 16px;
  border-top: 1px solid var(--line);
  color: var(--muted);
  font-size: 11px;
}

.foot-label {
  color: var(--faint);
}

.foot-name {
  max-width: 55%;
  overflow: hidden;
  color: var(--text-soft);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.foot-size {
  color: var(--faint);
}

.foot-hosted {
  margin-left: auto;
  color: var(--faint);
}

.foot-empty {
  color: var(--faint);
}

.panel-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 14px;
  padding: 17px 20px 14px;
  border-bottom: 1px solid var(--line);
}

.panel-head h2 {
  font-family: var(--font-display);
  font-size: 18px;
  font-weight: 700;
  letter-spacing: -0.01em;
  line-height: 1.35;
}

.panel-sub {
  margin-top: 2px;
  color: var(--muted);
  font-size: 11px;
}

.analysis-head-actions {
  display: flex;
  flex: 0 0 auto;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
}

.analysis-all-button {
  height: 28px;
  padding: 0 10px;
  border-radius: 9px;
  font-size: 11px;
}

.panel-state {
  flex: 0 0 auto;
  padding: 3px 9px;
  border-radius: 999px;
  color: var(--muted);
  font-size: 11px;
  background: var(--surface-soft);
}

.panel-state--active {
  color: #a97623;
  background: #fdf1dc;
}

.panel-state--ready {
  color: #3f7a5c;
  background: #e4f2e9;
}

.panel-state--error {
  color: #b55f54;
  background: #fbe9e7;
}

.analysis-empty {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 22px 20px;
}

.analysis-icon {
  display: grid;
  width: 42px;
  height: 42px;
  flex: 0 0 auto;
  place-items: center;
  border-radius: 13px;
  color: var(--ember);
  background: var(--ember-soft);
}

.analysis-empty h3 {
  color: var(--text);
  font-size: 14px;
  font-weight: 600;
}

.analysis-empty p {
  margin-top: 3px;
  color: var(--muted);
  font-size: 12px;
  line-height: 1.7;
}

.analysis-body {
  padding: 16px 20px 18px;
}

.analysis-body--stack {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.analysis-videos {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.analysis-video-row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 7px 8px;
  border: 1px solid transparent;
  border-radius: 12px;
  transition:
    border-color 160ms ease,
    background 160ms ease;
}

.analysis-video-row--active {
  border-color: #dcebe3;
  background: var(--ember-soft);
}

.analysis-video-main {
  display: flex;
  min-width: 0;
  flex: 1;
  align-items: center;
  gap: 9px;
  padding: 0;
  border: 0;
  color: inherit;
  text-align: left;
  cursor: pointer;
  background: transparent;
}

.media-badge {
  display: grid;
  width: 38px;
  height: 34px;
  flex: 0 0 auto;
  place-items: center;
  border: 1px solid var(--line);
  border-radius: 9px;
  color: var(--muted);
  font-size: 9px;
  font-weight: 600;
  background: #ffffff;
}

.analysis-video-row--active .media-badge,
.media-item--active .media-badge {
  border-color: #d8e9e0;
  color: var(--ember-bright);
}

.media-copy {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-direction: column;
  gap: 1px;
}

.media-copy strong {
  overflow: hidden;
  color: var(--text-soft);
  font-size: 12px;
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.media-copy span {
  color: var(--faint);
  font-size: 10px;
}

.run-status {
  flex: 0 0 auto;
  padding: 2px 7px;
  border-radius: 999px;
  color: var(--muted);
  font-size: 10px;
  white-space: nowrap;
  background: var(--surface-soft);
}

.run-status--active {
  color: #a97623;
  background: #fdf1dc;
}

.run-status--done {
  color: #3f7a5c;
  background: #e4f2e9;
}

.run-status--ready {
  color: #527d9e;
  background: #e8f1f8;
}

.run-status--error {
  color: #b55f54;
  background: #fbe9e7;
}

.analysis-detail {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.analysis-progress {
  padding: 12px 14px;
  border: 1px solid var(--line);
  border-radius: 12px;
  background: #fbfcfa;
}

.analysis-progress-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
  color: var(--text-soft);
  font-size: 12px;
}

.analysis-progress-head span:last-child {
  color: var(--ember);
  font-weight: 600;
}

.analysis-progress :deep(.el-progress-bar__outer) {
  background: var(--surface-soft);
}

.analysis-progress-meta {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  margin-top: 7px;
  color: var(--faint);
  font-size: 10px;
}

.analysis-alert {
  padding: 11px 13px;
  border: 1px solid #f0d3cf;
  border-radius: 12px;
  background: #fdf4f2;
}

.analysis-alert strong {
  color: #a8584d;
  font-size: 12px;
}

.analysis-alert p {
  margin: 3px 0 8px;
  color: #a97a73;
  font-size: 11px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}

.analysis-warnings {
  padding: 10px 12px;
  border: 1px solid #f4e3c5;
  border-radius: 12px;
  background: #fdf8ee;
}

.warning-label {
  color: #a97623;
  font-size: 10px;
  font-weight: 600;
}

.analysis-warnings ul {
  margin: 4px 0 0;
  padding-left: 16px;
  color: #8a7560;
  font-size: 11px;
  line-height: 1.65;
}

.overall-card {
  padding: 15px 16px;
  border: 1px solid var(--line);
  border-radius: 14px;
  background: #fbfcfa;
}

.overall-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.overall-label {
  color: var(--ember-bright);
  font-size: 10px;
  font-weight: 600;
}

.overall-stats {
  color: var(--faint);
  font-size: 10px;
}

.overall-card h3 {
  margin-top: 6px;
  font-family: var(--font-display);
  font-size: 19px;
  font-weight: 700;
  letter-spacing: -0.015em;
  line-height: 1.35;
}

.overall-one-line {
  margin-top: 4px;
  color: var(--muted);
  font-size: 12px;
  line-height: 1.7;
}

.overall-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  margin-top: 9px;
}

.overall-keywords {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 9px;
  padding-top: 8px;
  border-top: 1px dashed var(--line);
  color: var(--faint);
  font-size: 10px;
}

.tag {
  padding: 2px 7px;
  border-radius: 999px;
  color: var(--muted);
  font-size: 10px;
  background: var(--surface-soft);
}

.tag--accent {
  color: var(--ember-bright);
  background: var(--ember-soft);
}

.scene-list-head {
  display: flex;
  justify-content: space-between;
  margin: 4px 0 7px;
  color: var(--muted);
  font-size: 11px;
}

.scene-list {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.scene-item {
  display: flex;
  width: 100%;
  align-items: flex-start;
  gap: 8px;
  padding: 9px 10px;
  border: 1px solid var(--line);
  border-radius: 12px;
  color: inherit;
  text-align: left;
  cursor: pointer;
  background: #ffffff;
  transition:
    border-color 160ms ease,
    background 160ms ease;
}

.scene-item:hover {
  border-color: #cfe3d7;
  background: #fbfcfa;
}

.scene-index {
  display: grid;
  width: 20px;
  height: 20px;
  flex: 0 0 auto;
  margin-top: 1px;
  place-items: center;
  border-radius: 50%;
  color: var(--faint);
  font-size: 10px;
  background: var(--surface-soft);
}

.scene-time {
  flex: 0 0 auto;
  margin-top: 3px;
  color: var(--ember-bright);
  font-size: 10px;
  font-weight: 600;
  white-space: nowrap;
}

.scene-copy {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-direction: column;
  gap: 3px;
}

.scene-copy strong {
  color: var(--text-soft);
  font-size: 11px;
  font-weight: 500;
  line-height: 1.6;
}

.scene-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.scene-seek {
  align-self: center;
  color: var(--faint);
  font-size: 10px;
  white-space: nowrap;
}

.analysis-placeholder {
  padding: 18px;
  border: 1px dashed var(--line-strong);
  border-radius: 12px;
  color: var(--faint);
  font-size: 11px;
  text-align: center;
  background: #fbfcfa;
}

.analysis-foot {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 10px 20px 12px;
  border-top: 1px solid var(--line);
  color: var(--faint);
  font-size: 10px;
}

.analysis-edit-link {
  margin-left: auto;
  color: var(--ember-bright);
  border-color: #dcebe3;
  background: var(--ember-soft);
}

.info-list {
  display: flex;
  flex-direction: column;
  margin: 0;
  padding: 8px 20px 4px;
}

.info-row {
  display: grid;
  align-items: center;
  gap: 10px;
  padding: 9px 0;
  border-bottom: 1px dashed var(--line);
  grid-template-columns: 78px minmax(0, 1fr);
}

.info-row:last-child {
  border-bottom: 0;
}

.info-row dt {
  color: var(--faint);
  font-size: 11px;
}

.info-row dd {
  min-width: 0;
  margin: 0;
  color: var(--text-soft);
  font-size: 11px;
}

.id-cell {
  display: flex;
  align-items: center;
  gap: 5px;
}

.id-cell code {
  overflow: hidden;
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 10px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.copy-id {
  display: grid;
  width: 23px;
  height: 23px;
  flex: 0 0 auto;
  padding: 0;
  place-items: center;
  border: 1px solid var(--line);
  border-radius: 7px;
  color: var(--faint);
  cursor: pointer;
  background: #ffffff;
  transition:
    color 160ms ease,
    border-color 160ms ease;
}

.copy-id:hover {
  border-color: var(--ember);
  color: var(--ember);
}

.media-block {
  margin: 3px 20px 0;
  padding-top: 12px;
  border-top: 1px solid var(--line);
}

.media-head {
  display: flex;
  justify-content: space-between;
  margin-bottom: 7px;
  color: var(--muted);
  font-size: 11px;
}

.media-head span:last-child {
  color: var(--faint);
}

.media-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
  max-height: 176px;
  overflow-y: auto;
}

.media-item-row {
  display: flex;
  align-items: center;
  gap: 4px;
}

.media-item {
  display: flex;
  width: 100%;
  min-width: 0;
  flex: 1;
  align-items: center;
  gap: 8px;
  padding: 7px;
  border: 1px solid transparent;
  border-radius: 11px;
  color: inherit;
  text-align: left;
  cursor: pointer;
  background: transparent;
  transition:
    border-color 160ms ease,
    background 160ms ease;
}

.media-delete {
  display: grid;
  width: 26px;
  height: 26px;
  flex: 0 0 auto;
  padding: 0;
  place-items: center;
  border: 1px solid transparent;
  border-radius: 8px;
  color: var(--faint);
  background: transparent;
  cursor: pointer;
}

.media-delete:hover {
  border-color: #e8c9c3;
  color: #a04c42;
  background: #fdf4f2;
}

.media-item:hover {
  background: var(--surface-soft);
}

.media-item--active {
  border-color: #dcebe3;
  background: var(--ember-soft);
}

.media-live {
  flex: 0 0 auto;
  color: var(--ember);
  font-size: 9px;
}

.media-film {
  flex: 0 0 auto;
  color: var(--faint);
}

.media-empty {
  padding: 4px 0 11px;
  color: var(--faint);
  font-size: 11px;
}

.info-foot {
  margin: 12px 20px 0;
  padding: 10px 0 14px;
  border-top: 1px solid var(--line);
  color: var(--faint);
  font-size: 10px;
  line-height: 1.65;
}

.pipeline {
  display: flex;
  flex-direction: column;
  padding: 12px 20px 4px;
}

.pipeline-step {
  display: flex;
  gap: 10px;
  min-height: 50px;
}

.step-rail {
  display: flex;
  width: 22px;
  flex: 0 0 auto;
  align-items: center;
  flex-direction: column;
}

.step-dot {
  display: grid;
  width: 22px;
  height: 22px;
  flex: 0 0 auto;
  place-items: center;
  border: 1px solid var(--line);
  border-radius: 50%;
  color: var(--faint);
  font-size: 10px;
  background: var(--surface-soft);
}

.step-line {
  width: 1px;
  flex: 1;
  margin: 3px 0;
  background: var(--line);
}

.pipeline-step--done .step-dot {
  border-color: #cfe8da;
  color: #3f7a5c;
  background: #e4f2e9;
}

.pipeline-step--done .step-line {
  background: #cfe8da;
}

.pipeline-step--current .step-dot {
  border-color: var(--ember);
  color: #ffffff;
  background: var(--ember);
}

.step-copy {
  padding: 2px 0 13px;
}

.step-title {
  display: flex;
  align-items: center;
  gap: 6px;
}

.step-title h3 {
  color: var(--muted);
  font-size: 12px;
  font-weight: 500;
}

.pipeline-step--done .step-title h3,
.pipeline-step--current .step-title h3 {
  color: var(--text-soft);
}

.step-copy p {
  margin-top: 1px;
  color: var(--faint);
  font-size: 10px;
}

.step-tag {
  padding: 1px 5px;
  border-radius: 5px;
  color: var(--faint);
  font-size: 9px;
  background: var(--surface-soft);
}

.pipeline-note {
  display: flex;
  align-items: center;
  gap: 5px;
  margin: 0 20px 14px;
  padding: 8px 10px;
  border: 1px solid var(--line);
  border-radius: 10px;
  color: var(--faint);
  font-size: 10px;
  background: #fbfcfa;
}

.detail-footer {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  margin-top: 40px;
  padding-top: 16px;
  border-top: 1px solid var(--line);
  color: var(--faint);
  font-size: 10px;
}

.detail-skeleton {
  padding-top: 6px;
}

.skeleton-block {
  display: block;
  border-radius: 10px;
  background: linear-gradient(
    90deg,
    #eef3ef 25%,
    #e4ebe6 50%,
    #eef3ef 75%
  );
  background-size: 200% 100%;
  animation: shimmer 1.8s linear infinite;
}

.skeleton-back {
  width: 90px;
  height: 12px;
  margin-bottom: 22px;
}

.skeleton-title {
  width: min(420px, 60%);
  height: 44px;
  margin-bottom: 24px;
}

.skeleton-grid {
  display: grid;
  gap: 18px;
  grid-template-columns: minmax(0, 1.6fr) minmax(300px, 0.82fr);
}

.skeleton-side {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.skeleton-panel {
  height: 240px;
  border-radius: 18px;
}

.skeleton-panel--large {
  height: 500px;
}

.skeleton-panel--tall {
  height: 360px;
}

.error-state {
  display: flex;
  min-height: 62vh;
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

.error-state h1 {
  margin-top: 10px;
  font-family: var(--font-display);
  font-size: clamp(30px, 4.5vw, 44px);
  font-weight: 700;
  letter-spacing: -0.03em;
}

.error-state p {
  max-width: 430px;
  margin-top: 10px;
  color: var(--muted);
  font-size: 12px;
  line-height: 1.7;
}

.error-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 20px;
}

@media (max-width: 1180px) {
  .detail-grid,
  .skeleton-grid {
    grid-template-columns: minmax(0, 1.45fr) minmax(280px, 0.85fr);
  }
}

@media (max-width: 980px) {
  .detail-grid,
  .skeleton-grid {
    grid-template-columns: 1fr;
  }

  .detail-footer {
    margin-top: 32px;
  }
}

@media (max-width: 760px) {
  .project-hero {
    align-items: flex-start;
    flex-direction: column;
    gap: 16px;
  }

  .hero-actions {
    width: 100%;
  }

  .preview-head {
    align-items: flex-start;
    flex-direction: column;
    gap: 9px;
  }

  .preview-tools {
    width: 100%;
    justify-content: space-between;
  }

  .source-select {
    width: min(220px, 70%);
  }

  .video-stage,
  .render-stage {
    min-height: 230px;
    aspect-ratio: 16 / 10;
  }

  .foot-name {
    max-width: 40%;
  }

  .foot-hosted {
    display: none;
  }

  .detail-footer {
    flex-direction: column;
    gap: 4px;
  }
}

@media (max-width: 520px) {
  .title-row h1 {
    font-size: 28px;
  }

  .preview-tab {
    padding: 0 10px;
    font-size: 11px;
  }

  .tab-lock {
    display: none;
  }

  .preview-empty,
  .render-stage {
    min-height: 260px;
    padding: 28px 18px;
  }

}

/* ============================================================
 * Gether Bold UI 皮肤层（追加在文件末尾，靠后覆盖原规则）
 * 只改视觉：几何 / 颜色 / 字角色，布局与交互一概不动。
 * ============================================================ */
.detail-view {
  /* 旧语义变量映射：本项目所有子组件都读这套变量，映射一次全站换皮 */
  --line: var(--bold-ink, #0a0a0a);
  --line-strong: var(--bold-ink, #0a0a0a);
  --panel: var(--bold-panel, #fffdf4);
  --panel-raised: var(--bold-panel, #fffdf4);
  --panel-soft: var(--bold-paper, #f3f0e4);
  --surface-soft: var(--bold-paper, #f3f0e4);
  --surface-tint: var(--bold-paper, #f3f0e4);
  --text: var(--bold-ink, #0a0a0a);
  --text-soft: #2a2a26;
  --muted: var(--bold-muted, #5f5f57);
  --faint: #8a877b;
  --ember: var(--bold-ink, #0a0a0a);
  --ember-bright: var(--bold-ink, #0a0a0a);
  --ember-soft: var(--bold-paper, #f3f0e4);
  --font-display: var(--bold-display, "Unbounded", sans-serif);
  --font-mono: var(--bold-mono, "Courier New", monospace);

  color: var(--bold-ink, #0a0a0a);
}

/* 0 圆角：整页（含子组件与 Element Plus 内部） */
.detail-view :deep(*) {
  border-radius: 0 !important;
}

/* ---------- 返回链接 ---------- */
.back-link {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 10px;
  font-weight: 800;
  letter-spacing: 0.14em;
  text-transform: uppercase;
  text-decoration: none;
}

.back-link:hover {
  color: var(--bold-ink, #0a0a0a);
}

/* ---------- 项目头 ---------- */
.project-hero {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 24px;
  margin: 18px 0 22px;
  padding: 22px 24px;
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  border-left: 10px solid var(--bold-acid, #6f8cff);
  box-shadow: 8px 8px 0 var(--bold-ink, #0a0a0a);
}

.title-row {
  display: flex;
  align-items: center;
  gap: 12px;
}

.title-row h1 {
  margin: 0;
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-display, sans-serif);
  font-size: clamp(26px, 3vw, 38px);
  font-weight: 900;
  letter-spacing: -0.04em;
  line-height: 1.05;
  overflow-wrap: anywhere;
}

.hero-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  margin-top: 12px;
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.meta-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.meta-divider {
  width: 2px;
  height: 10px;
  background: var(--bold-ink, #0a0a0a);
}

.status-hint {
  margin: 10px 0 0;
  color: var(--bold-ink, #0a0a0a);
  font-size: 12px;
  font-weight: 600;
}

.hero-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

/* ---------- 面板通用 ---------- */
.preview-panel,
.analysis-panel,
.pipeline-panel,
.info-panel,
.overall-card,
.media-block {
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.preview-panel,
.analysis-panel {
  box-shadow: 4px 4px 0 var(--bold-ink, #0a0a0a);
}

.panel-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 14px;
  padding-bottom: 10px;
  border-bottom: 2px solid var(--bold-ink, #0a0a0a);
}

.panel-head h2 {
  margin: 0;
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-display, sans-serif);
  font-size: 20px;
  font-weight: 900;
  letter-spacing: -0.03em;
  line-height: 1.1;
}

.panel-sub {
  margin: 4px 0 0;
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.14em;
  text-transform: uppercase;
}

.panel-state,
.run-status,
.tag,
.media-badge,
.tab-lock,
.step-tag,
.warning-label {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 6px;
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.1em;
  line-height: 1.5;
  text-transform: uppercase;
  white-space: nowrap;
}

.panel-state--active,
.run-status--active,
.tag--accent,
.panel-state--ready {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
}

.run-status--done {
  color: var(--bold-paper, #f3f0e4);
  background: var(--bold-ink, #0a0a0a);
}

.run-status--error,
.panel-state--error {
  color: #fff;
  background: var(--bold-red, #ff3b30);
}

/* ---------- 预览 ---------- */
.preview-tabs {
  display: flex;
  gap: 0;
}

.preview-tab {
  padding: 8px 14px;
  color: var(--bold-muted, #5f5f57);
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  border-right-width: 0;
  font-family: var(--bold-display, sans-serif);
  font-size: 12px;
  font-weight: 900;
  letter-spacing: -0.01em;
  cursor: pointer;
}

.preview-tab:last-child {
  border-right-width: 2px;
}

.preview-tab--active {
  color: var(--bold-paper, #f3f0e4);
  background: var(--bold-ink, #0a0a0a);
}

.video-stage,
.render-stage {
  background: var(--bold-ink, #0a0a0a);
  border-top: 2px solid var(--bold-ink, #0a0a0a);
  border-bottom: 2px solid var(--bold-ink, #0a0a0a);
}

.video-stage .preview-empty h3,
.render-stage h3 {
  color: var(--bold-paper, #f3f0e4);
  font-family: var(--bold-display, sans-serif);
  font-size: 18px;
  font-weight: 900;
  letter-spacing: -0.02em;
}

.video-stage .preview-empty p,
.render-stage p {
  color: #b3b0a4;
  font-size: 12px;
}

.render-lock {
  padding: 2px 7px;
  color: var(--bold-acid-text, #b3c4ff);
  border: 2px solid var(--bold-acid-text, #b3c4ff);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

.playback-error {
  color: #fff;
  background: var(--bold-red, #ff3b30);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-weight: 700;
}

.preview-foot {
  align-items: center;
  gap: 10px;
  padding-top: 10px;
  border-top: 2px solid var(--bold-ink, #0a0a0a);
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.06em;
}

.foot-label {
  padding: 1px 5px;
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.1em;
  text-transform: uppercase;
}

.foot-name {
  color: var(--bold-ink, #0a0a0a);
  font-weight: 800;
}

.foot-hosted {
  color: var(--bold-muted, #5f5f57);
}

.upload-strip {
  background: var(--bold-paper, #f3f0e4);
  border-bottom: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-mono, monospace);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.08em;
}

/* ---------- 分析 ---------- */
.analysis-video-row {
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  border-bottom-width: 0;
}

.analysis-video-row:last-child {
  border-bottom-width: 2px;
}

.analysis-video-row--active {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
}

.analysis-video-row--active .media-copy strong,
.analysis-video-row--active .media-copy span {
  color: var(--bold-acid-ink, #080b20);
}

.analysis-video-main {
  background: none;
  border: 0;
  text-align: left;
  cursor: pointer;
}

.media-copy strong {
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-body, sans-serif);
  font-size: 12px;
  font-weight: 800;
}

.media-copy span {
  color: var(--bold-muted, #5f5f57);
  font-size: 11px;
}

.analysis-empty,
.analysis-placeholder,
.media-empty {
  color: var(--bold-muted, #5f5f57);
  background: var(--bold-paper, #f3f0e4);
  border: 2px dashed var(--bold-ink, #0a0a0a);
}

.analysis-empty h3 {
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-display, sans-serif);
  font-size: 16px;
  font-weight: 900;
}

.analysis-alert {
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-warn, #ffcf6b);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-size: 12px;
  font-weight: 600;
}

.analysis-progress-meta,
.analysis-progress-head {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

/* 概览卡：墨黑底，像一块贴纸 */
.overall-card {
  color: var(--bold-paper, #f3f0e4);
  background: var(--bold-ink, #0a0a0a);
  box-shadow: 4px 4px 0 var(--bold-acid, #6f8cff);
}

.overall-card h3,
.overall-one-line {
  color: var(--bold-paper, #f3f0e4);
  font-family: var(--bold-body, sans-serif);
  font-size: 12px;
  line-height: 1.8;
}

.overall-label,
.overall-keywords,
.overall-head {
  color: var(--bold-acid-text, #b3c4ff);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.14em;
  text-transform: uppercase;
}

.overall-stats {
  border-top: 1px solid #2c2c28;
  color: var(--bold-paper, #f3f0e4);
  font-family: var(--bold-mono, monospace);
}

.scene-item {
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  border-bottom-width: 0;
}

.scene-item:last-child {
  border-bottom-width: 2px;
}

.scene-index {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
}

.scene-time,
.scene-seek {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 10px;
  font-weight: 700;
}

.scene-list-head {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.14em;
  text-transform: uppercase;
}

/* ---------- 侧栏信息 ---------- */
.info-panel .panel-head {
  border-bottom-width: 2px;
}

.info-row {
  padding: 8px 0;
  border-bottom: 1px solid #d8d5c8;
  font-size: 12px;
}

.info-row:last-child {
  border-bottom: 0;
}

.info-row dt,
.info-row .row-label {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

.info-row dd {
  color: var(--bold-ink, #0a0a0a);
  font-weight: 700;
}

.id-cell,
.copy-id {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 10px;
}

.media-item {
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  border-bottom-width: 0;
}

.media-item:last-child {
  border-bottom-width: 2px;
}

.media-item--active {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
}

.media-film,
.media-live {
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
}

.media-delete {
  color: var(--bold-red, #ff3b30);
  border: 2px solid currentColor;
  background: var(--bold-panel, #fffdf4);
}

.media-delete:hover {
  color: #fff;
  background: var(--bold-red, #ff3b30);
}

/* ---------- 流程条 ---------- */
.pipeline-step {
  border: 2px solid var(--bold-ink, #0a0a0a);
  background: var(--bold-panel, #fffdf4);
}

.pipeline-step--current {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
}

.pipeline-step--done {
  color: var(--bold-paper, #f3f0e4);
  background: var(--bold-ink, #0a0a0a);
}

.step-dot {
  border: 2px solid var(--bold-ink, #0a0a0a);
  background: var(--bold-panel, #fffdf4);
}

.pipeline-step--current .step-dot,
.pipeline-step--done .step-dot {
  background: var(--bold-acid, #6f8cff);
}

.step-line {
  background: var(--bold-ink, #0a0a0a);
}

.step-title {
  font-family: var(--bold-display, sans-serif);
  font-size: 11px;
  font-weight: 900;
}

.step-copy,
.pipeline-note {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  letter-spacing: 0.06em;
}

/* ---------- 错误 / 骨架 / 页脚 ---------- */
.error-state {
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  box-shadow: 8px 8px 0 var(--bold-ink, #0a0a0a);
}

.error-state h1 {
  font-family: var(--bold-display, sans-serif);
  font-size: clamp(26px, 3.4vw, 38px);
  font-weight: 900;
  letter-spacing: -0.04em;
}

.error-code {
  display: inline-block;
  padding: 4px 8px;
  color: var(--bold-red, #ff3b30);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-mono, monospace);
  font-size: 10px;
  font-weight: 800;
  letter-spacing: 0.14em;
  text-transform: uppercase;
}

.skeleton-block {
  background: var(--bold-ink, #0a0a0a);
  opacity: 0.1;
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.detail-footer {
  margin-top: 28px;
  padding-top: 14px;
  border-top: 2px solid var(--bold-ink, #0a0a0a);
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

/* ---------- Element Plus 控件 ---------- */
.detail-view :deep(.el-button) {
  min-height: 34px;
  padding: 0 14px;
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-display, sans-serif);
  font-size: 12px;
  font-weight: 900;
  letter-spacing: 0.01em;
  box-shadow: none;
  transition:
    transform 0.16s var(--bold-ease, ease),
    box-shadow 0.16s var(--bold-ease, ease),
    background-color 0.16s var(--bold-ease, ease),
    color 0.16s var(--bold-ease, ease);
}

.detail-view :deep(.el-button:hover:not(.is-disabled)) {
  color: var(--bold-panel, #fffdf4);
  background: var(--bold-ink, #0a0a0a);
  border-color: var(--bold-ink, #0a0a0a);
  box-shadow: 3px 3px 0 var(--bold-acid, #6f8cff);
  transform: translate(-2px, -2px);
}

.detail-view :deep(.el-button--primary) {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border-color: var(--bold-ink, #0a0a0a);
  box-shadow: 4px 4px 0 var(--bold-ink, #0a0a0a);
}

.detail-view :deep(.el-button--primary:hover:not(.is-disabled)) {
  color: var(--bold-acid-text, #b3c4ff);
  background: var(--bold-ink, #0a0a0a);
  box-shadow: 6px 6px 0 var(--bold-ink, #0a0a0a);
}

.detail-view :deep(.el-button--danger) {
  color: #fff;
  background: var(--bold-red, #ff3b30);
  border-color: var(--bold-ink, #0a0a0a);
}

.detail-view :deep(.el-button.is-disabled),
.detail-view :deep(.el-button.is-disabled:hover) {
  color: #6f6d64;
  background: #d8d5c8;
  border-color: #6f6d64;
  box-shadow: none;
  transform: none;
}

.detail-view :deep(.el-select__wrapper),
.detail-view :deep(.el-input__wrapper) {
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  box-shadow: none;
  font-weight: 600;
}

.detail-view :deep(.el-select__wrapper.is-focused),
.detail-view :deep(.el-input__wrapper.is-focus) {
  box-shadow: inset 0 -4px 0 var(--bold-acid, #6f8cff);
}

.detail-view :deep(.el-progress-bar__outer) {
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.detail-view :deep(.el-progress-bar__inner) {
  background: var(--bold-acid, #6f8cff) !important;
}

@media (prefers-reduced-motion: reduce) {
  .detail-view :deep(.el-button) {
    transition: none;
  }
}
.detail-view :deep(.status-pill) {
  --pill-color: var(--bold-ink, #0a0a0a) !important;
  --pill-bg: var(--bold-panel, #fffdf4) !important;
  padding: 2px 7px;
  color: var(--bold-ink, #0a0a0a);
  border: 2px solid var(--bold-ink, #0a0a0a);
  border-radius: 0 !important;
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.1em;
}

.detail-view :deep(.status-pill--done) {
  --pill-bg: var(--bold-acid, #6f8cff) !important;
}

.detail-view :deep(.status-pill--error) {
  --pill-color: #fff !important;
  --pill-bg: var(--bold-red, #ff3b30) !important;
}

.detail-view :deep(.status-dot) {
  border-radius: 0 !important;
}
</style>
