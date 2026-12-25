<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox, type UploadFile } from 'element-plus'
import {
  ArrowDown,
  Clock,
  CopyDocument,
  Delete,
  Document,
  Film,
  Headset,
  MagicStick,
  MoreFilled,
  Scissor,
  Upload,
  UploadFilled,
  VideoPlay,
} from '@element-plus/icons-vue'

import {
  getAnalysisOverall,
  getAnalysisRun,
  getApiErrorStatus,
  getProjectAnalysis,
  reindexAnalysis,
  startAllAnalysis,
  startAnalysis as startAnalysisRequest,
} from '@/api/analysis'
import { extractErrorMessage } from '@/api/client'
import { deleteMedia, getMediaContentUrl, getProject } from '@/api/projects'
import { getHealth } from '@/api/system'
import AnalysisDetailDrawer from '@/components/detail/AnalysisDetailDrawer.vue'
import AnalysisSearchPanel from '@/components/detail/AnalysisSearchPanel.vue'
import AssetCardsPanel from '@/components/detail/AssetCardsPanel.vue'
import {
  formatElapsed,
  formatSpan,
  mediaTypeLabel,
} from '@/components/detail/format'
import BackButton from '@/components/BackButton.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { useMediaProxyStatuses } from '@/composables/useMediaProxyStatuses'
import { usePortrait } from '@/composables/usePortrait'
import { useProjectStore, type UploadFailure } from '@/stores/projects'
import type {
  AnalysisBatchResponse,
  AnalysisIndex,
  AnalysisRun,
  AnalysisScene,
  AnalysisWarning,
} from '@/types/analysis'
import {
  AGENT_MODE_LABELS,
  ORIENTATION_LABELS,
  STATUS_META,
  type MediaFile,
  type Project,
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

const BATCH_ACTION_LABELS: Record<string, string> = {
  started: '已排队',
  reindexed: '重建索引',
  skipped: '已跳过',
  failed: '失败',
}

const FRIENDLY_WARNINGS: Record<string, string> = {
  frame_chunks_truncated: '视频比较长，有一部分画面没有放进检索。',
  index_truncated: '内容比较多，摘要里只展示了一部分。',
}

const POLL_INTERVAL_MS = 2500

const store = useProjectStore()
const route = useRoute()
const router = useRouter()
const { isPortrait } = usePortrait()

const projectId = computed(() => String(route.params.projectId ?? ''))
const proxy = useMediaProxyStatuses(() => projectId.value)
const project = computed(() => {
  const current = store.currentProject
  return current && current.id === projectId.value ? current : null
})

const previewMode = ref<PreviewMode>('source')
const selectedMediaId = ref('')
const imageAnalysisEnabled = ref(false)
const playbackError = ref('')
const videoRef = ref<HTMLVideoElement | null>(null)
const audioRef = ref<HTMLAudioElement | null>(null)
const pendingSeekMs = ref<number | null>(null)

const analysisRuns = ref<Record<string, AnalysisRun>>({})
const analysisIndex = ref<AnalysisIndex | null>(null)
const analysisIndexRunId = ref('')
const analysisIndexMissing = ref(false)
const analysisError = ref('')
const startingMediaId = ref('')
const startingAllAnalysis = ref(false)
const reindexingRunId = ref('')
const analyzeAllResult = ref<AnalysisBatchResponse | null>(null)
const recentUploadErrors = ref<UploadFailure[]>([])
const detailDrawerOpen = ref(false)
const inspectorTab = ref<'overview' | 'workflow' | 'search' | 'assets'>('overview')

type MobileTab = 'overview' | 'analysis' | 'assets' | 'search'

const MOBILE_TABS: Array<{ key: MobileTab; label: string }> = [
  { key: 'overview', label: '概览' },
  { key: 'analysis', label: '分析' },
  { key: 'assets', label: '素材' },
  { key: 'search', label: '搜索' },
]
const MOBILE_SCENE_LIMIT = 3

const mobileTab = ref<MobileTab>('overview')
const mobileFlowOpen = ref(false)
const mobileSceneExpanded = ref(false)
const mobileFileInput = ref<HTMLInputElement | null>(null)

let pollTimer: number | null = null
let polling = false
let pendingUploads: File[] = []
let uploadFlushTimer: number | null = null
let indexRequestSequence = 0

async function loadHealth() {
  try {
    const health = await getHealth()
    imageAnalysisEnabled.value = health?.image_analysis_enabled === true
  } catch {
    imageAnalysisEnabled.value = false
  }
}

function isAnalyzableMedia(media: MediaFile): boolean {
  if (media.file_type === 'video') return true
  if (media.file_type !== 'image') return false
  return imageAnalysisEnabled.value || Boolean(analysisRuns.value[media.id])
}

function getInitialSelectedMediaId(loaded: Project): string {
  const files = loaded.media_files
  const hasVideo = files.some((media) => media.file_type === 'video')
  if (hasVideo) return getPrimaryVideo(loaded)?.id ?? ''
  const firstImage = files.find((media) => media.file_type === 'image')
  if (imageAnalysisEnabled.value && firstImage) {
    const firstPreviewable = files.find(
      (media) =>
        media.file_type === 'video' ||
        media.file_type === 'image' ||
        media.file_type === 'audio',
    )
    return firstPreviewable?.id ?? firstImage.id
  }
  return getPrimaryVideo(loaded)?.id ?? ''
}

watch(
  projectId,
  async (id) => {
    if (!id) return
    previewMode.value = 'source'
    selectedMediaId.value = ''
    playbackError.value = ''
    pendingSeekMs.value = null
    analysisRuns.value = {}
    analysisIndex.value = null
    analysisIndexRunId.value = ''
    analysisIndexMissing.value = false
    analysisError.value = ''
    detailDrawerOpen.value = false
    inspectorTab.value = 'overview'
    mobileTab.value = 'overview'
    mobileFlowOpen.value = false
    mobileSceneExpanded.value = false
    analyzeAllResult.value = null
    recentUploadErrors.value = []
    startingMediaId.value = ''
    startingAllAnalysis.value = false
    reindexingRunId.value = ''
    indexRequestSequence += 1
    stopPolling()
    pendingUploads = []
    if (uploadFlushTimer !== null) {
      window.clearTimeout(uploadFlushTimer)
      uploadFlushTimer = null
    }

    const healthPromise = loadHealth()
    const loaded = await store.loadProject(id)
    await healthPromise
    if (!loaded) return
    selectedMediaId.value = getInitialSelectedMediaId(loaded)
    await loadProjectAnalysis(id)
  },
  { immediate: true },
)

watch(imageAnalysisEnabled, (enabled) => {
  if (!enabled || selectedMediaId.value || !project.value) return
  const files = project.value.media_files
  if (files.some((media) => media.file_type === 'video')) return
  if (!files.some((media) => media.file_type === 'image')) return
  const fallback = getInitialSelectedMediaId(project.value)
  if (fallback) selectedMediaId.value = fallback
})

watch(selectedMediaId, () => {
  playbackError.value = ''
  pendingSeekMs.value = null
  mobileSceneExpanded.value = false
  analysisError.value = ''
  analysisIndex.value = null
  analysisIndexRunId.value = ''
  analysisIndexMissing.value = false
  void loadSelectedIndex()
})

// 上传/删除素材后素材列表会变化；状态接口已经可用时重新拉一次代理状态。
watch(
  () =>
    project.value?.media_files
      .map((media) => `${media.id}:${media.file_type}`)
      .join('|') ?? '',
  (key) => {
    if (key && proxy.hasLoaded.value) void proxy.refresh()
  },
)

onBeforeUnmount(() => {
  stopPolling()
  if (uploadFlushTimer !== null) {
    window.clearTimeout(uploadFlushTimer)
  }
  videoRef.value?.pause()
  audioRef.value?.pause()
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
type PreviewProxyState = 'none' | 'loading' | 'pending' | 'failed' | 'error' | 'ready'
const selectedProxyStatus = computed(() => {
  const media = selectedMedia.value
  if (!media || media.file_type !== 'video') return null
  return proxy.statusFor(media.id)
})
const selectedProxyState = computed<PreviewProxyState>(() => {
  const media = selectedMedia.value
  if (!media || media.file_type !== 'video') return 'none'
  const status = selectedProxyStatus.value
  if (status?.status === 'failed') return 'failed'
  if (status?.status === 'direct' || status?.status === 'ready') return 'ready'
  // 批量状态轮询失败时优先给出可重试的错误，避免旧的 queued 状态卡在生成中。
  if (proxy.error.value) return 'error'
  if (status) return 'pending'
  if (!proxy.hasLoaded.value) return 'loading'
  return 'error'
})
const selectedProxyProgress = computed<number | null>(() => {
  const value = selectedProxyStatus.value?.progress
  if (typeof value !== 'number' || !Number.isFinite(value)) return null
  return Math.round(Math.min(100, Math.max(0, value)))
})
const selectedProxyMessage = computed(() => {
  if (selectedProxyState.value === 'failed') {
    return selectedProxyStatus.value?.error || '预览代理生成失败，请重试。'
  }
  if (selectedProxyState.value === 'error') {
    return proxy.error.value || '暂时无法获取预览状态，请重试。'
  }
  return ''
})
const selectedProxyRetrying = computed(() => {
  const media = selectedMedia.value
  return Boolean(media && proxy.isRetrying(media.id))
})
const videoUrl = computed(() => {
  if (!project.value || !selectedMedia.value) return ''
  const media = selectedMedia.value
  if (media.file_type === 'video') {
    if (selectedProxyState.value !== 'ready') return ''
    return proxy.previewUrlFor(media.id)
  }
  // 图片/音频后端直出原文件，保持原有立即显示/播放。
  return getMediaContentUrl(project.value.id, media.id)
})
const isImageMedia = computed(() => {
  const fileType = selectedMedia.value?.file_type
  return (
    fileType === 'image' ||
    (fileType !== undefined && fileType !== 'video' && fileType !== 'audio')
  )
})
const isImageAnalysis = computed(
  () => isImageMedia.value || analysisIndex.value?.media_type === 'image',
)
const isAudioMedia = computed(
  () => selectedMedia.value?.file_type === 'audio',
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
const analyzableMedia = computed(
  () => project.value?.media_files.filter(isAnalyzableMedia) ?? [],
)
const analysisMediaNoun = computed(() =>
  analyzableMedia.value.some((media) => media.file_type === 'image')
    ? '素材'
    : '视频',
)
const pendingAnalysisMedia = computed(() =>
  analyzableMedia.value.filter((media) => {
    const run = analysisRuns.value[media.id]
    if (!run) return true
    if (isRunActive(run)) return false
    return !run.index_available
  }),
)
const analyzableMediaCount = computed(() => pendingAnalysisMedia.value.length)
const analyzeAllLabel = computed(() => {
  if (analyzableMediaCount.value) {
    return `一键分析 ${analyzableMediaCount.value} 个${analysisMediaNoun.value}`
  }
  if (analysisActive.value) return '分析进行中'
  return '都已分析'
})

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
  if (!project.value?.media_files.length) return '等待素材'
  if (analysisActive.value) return '正在分析'
  const run = selectedAnalysis.value
  if (run?.engine_status === 'failed') return '分析失败'
  if (run?.index_status === 'failed') return '需要重新整理'
  if (run?.index_available) return '可以查看了'
  return '等待开始'
})

const mainSubjects = computed(() =>
  (analysisIndex.value?.overall?.main_subjects ?? [])
    .map((item) => item.name)
    .filter((name): name is string => typeof name === 'string' && name.trim().length > 0),
)

const locations = computed(() =>
  (analysisIndex.value?.overall?.locations ?? [])
    .map((item) => item.name)
    .filter((name): name is string => typeof name === 'string' && name.trim().length > 0),
)

const detailAvailabilityText = computed(() => {
  const run = selectedAnalysis.value
  if (!run) return ''
  if (isRunActive(run)) return '分析完成后可查看'
  if (run.detail_available) return '按需加载完整证据，不会自动请求'
  if (run.engine_status === 'succeeded') return '整理完成后可查看'
  return '详情尚未生成'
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
      description: '原始素材写入独立项目目录',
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

const mobileScenes = computed<AnalysisScene[]>(() => {
  const scenes = analysisIndex.value?.scenes ?? []
  return mobileSceneExpanded.value ? scenes : scenes.slice(0, MOBILE_SCENE_LIMIT)
})
const mobileCurrentStep = computed<PipelineStep | undefined>(() =>
  pipelineSteps.value.find((step) => step.state === 'current'),
)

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

function batchActionLabel(action: string): string {
  return BATCH_ACTION_LABELS[action] ?? action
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
  const token = ++indexRequestSequence
  const run = selectedAnalysis.value
  analysisIndexMissing.value = false
  if (!run || !run.index_available) {
    analysisIndex.value = null
    analysisIndexRunId.value = ''
    return
  }
  if (analysisIndexRunId.value === run.run_id && analysisIndex.value) return
  try {
    const result = await getAnalysisOverall(run.run_id)
    if (token !== indexRequestSequence) return
    analysisIndex.value = result
    analysisIndexRunId.value = run.run_id
    analysisError.value = ''
  } catch (error) {
    if (token !== indexRequestSequence) return
    analysisIndex.value = null
    analysisIndexRunId.value = ''
    if (getApiErrorStatus(error) === 404) {
      analysisIndexMissing.value = true
    } else {
      analysisError.value = extractErrorMessage(error)
    }
  }
}

function retryAnalysisIndex() {
  analysisError.value = ''
  void loadSelectedIndex()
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
  analysisIndexMissing.value = false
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
  const target = project.value?.media_files.find((media) => media.id === mediaId)
  const noun = target?.file_type === 'image' ? '图片' : '视频'
  try {
    await ElMessageBox.confirm(
      `重新分析会再看一遍${noun}，完成后会换成新的结果。要现在重新分析吗？`,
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
    if (selectedAnalysis.value?.run_id === runId) {
      analysisIndex.value = null
      analysisIndexRunId.value = ''
      analysisIndexMissing.value = false
    }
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
  analyzeAllResult.value = null
  try {
    const result = await startAllAnalysis(project.value.id)
    analyzeAllResult.value = result
    await loadProjectAnalysis(project.value.id)
    try {
      const fresh = await getProject(project.value.id)
      if (store.currentProject?.id === fresh.id) {
        store.currentProject = fresh
      }
    } catch {
      // The run list already reflects the queue; status refresh is best effort.
    }

    const noun = analysisMediaNoun.value
    if (result.failed > 0) {
      const firstFailure = result.items.find((item) => item.action === 'failed')
      ElMessage.warning(
        `${result.started + result.reindexed} 个${noun}已加入，${result.failed} 个失败${
          firstFailure?.message ? `：${firstFailure.message}` : ''
        }`,
      )
    } else if (result.started || result.reindexed) {
      const parts: string[] = []
      if (result.started) parts.push(`${result.started} 个${noun}加入分析队列`)
      if (result.reindexed) parts.push(`${result.reindexed} 个${noun}重新整理索引`)
      ElMessage.success(parts.join('，'))
    } else {
      ElMessage.info(`所有${noun}都已经分析过了`)
    }
  } catch (error) {
    ElMessage.error(extractErrorMessage(error))
  } finally {
    startingAllAnalysis.value = false
  }
}

function revealMediaRow(mediaId: string) {
  if (typeof document === 'undefined') return
  const rows = Array.from(document.querySelectorAll<HTMLElement>('[data-media-id]'))
  const row = rows.find((item) => item.dataset.mediaId === mediaId)
  row?.scrollIntoView?.({ behavior: 'smooth', block: 'nearest' })
}

async function selectMediaAndReveal(mediaId: string) {
  selectMedia(mediaId)
  previewMode.value = 'source'
  await nextTick()
  revealMediaRow(mediaId)
}

async function seekToMedia(mediaId: string, startMs: number) {
  if (!project.value) return
  const targetId =
    mediaId && project.value.media_files.some((item) => item.id === mediaId)
      ? mediaId
      : selectedMediaId.value
  if (!targetId) return
  previewMode.value = 'source'
  if (targetId !== selectedMediaId.value) {
    selectedMediaId.value = targetId
    await nextTick()
  }
  const media = project.value.media_files.find((item) => item.id === targetId)
  if (!media || media.file_type !== 'video') {
    if (media) revealMediaRow(targetId)
    return
  }
  const video = videoRef.value
  if (!video) return
  const safeStart = Math.max(0, startMs)
  pendingSeekMs.value = null
  if (video.readyState >= 1) {
    video.currentTime = safeStart / 1000
  } else {
    pendingSeekMs.value = safeStart
  }
  void video.play().catch(() => undefined)
}

function handleVideoLoadedMetadata() {
  const video = videoRef.value
  if (!video || pendingSeekMs.value === null) return
  const target = Math.max(0, pendingSeekMs.value) / 1000
  pendingSeekMs.value = null
  try {
    video.currentTime = target
  } catch {
    // Ignore browsers that reject early seeks; the user can scrub manually.
  }
}

async function seekToScene(scene: AnalysisScene) {
  const mediaId = selectedAnalysis.value?.media_id ?? selectedMediaId.value
  await seekToMedia(mediaId, scene.span?.start_ms ?? 0)
}

function handleSearchSelect(payload: {
  mediaId: string
  startMs: number
  endMs: number | null
}) {
  const media = project.value?.media_files.find((item) => item.id === payload.mediaId)
  if (!project.value || !media) {
    ElMessage.warning('这条结果对应的素材不在当前项目里，可能已经被删除了。')
    return
  }
  if (media.file_type === 'video') {
    void seekToMedia(payload.mediaId, payload.startMs)
    return
  }
  previewMode.value = 'source'
  void selectMediaAndReveal(media.id)
}

function handleAssetSeek(payload: { name: string; startMs: number }) {
  if (!project.value) return
  const media = project.value.media_files.find((item) => item.file_name === payload.name)
  if (!media) {
    ElMessage.info('没有在项目里找到这张素材卡对应的文件。')
    return
  }
  if (media.file_type !== 'video') {
    previewMode.value = 'source'
    void selectMediaAndReveal(media.id)
    return
  }
  void seekToMedia(media.id, payload.startMs)
}

function openDetailDrawer() {
  const run = selectedAnalysis.value
  if (!run || !run.detail_available || isRunActive(run)) return
  detailDrawerOpen.value = true
}

function handleDetailSeek(payload: { mediaId: string; startMs: number }) {
  detailDrawerOpen.value = false
  void seekToMedia(payload.mediaId, payload.startMs)
}

function enqueueUploadFiles(files: File[]) {
  if (!project.value) return
  let queued = 0
  for (const raw of files) {
    const error = validateVideoFile(raw)
    if (error) {
      ElMessage.error(`${raw.name}：${error}`)
      continue
    }
    pendingUploads.push(raw)
    queued += 1
  }
  if (!queued) return

  // Element Plus emits one change event per selected file, so collect the
  // batch and flush it once after the picker finishes.
  if (uploadFlushTimer !== null) {
    window.clearTimeout(uploadFlushTimer)
  }
  uploadFlushTimer = window.setTimeout(() => {
    void flushUploadQueue()
  }, 0)
}

function handleUpload(uploadFile: UploadFile) {
  const raw = uploadFile.raw
  if (!raw) return
  enqueueUploadFiles([raw])
}

/** 竖屏顶栏「更多」菜单：上传素材 / 进入剪辑工作台 / 删除项目。 */
function handleMobileMoreCommand(command: string | number | object) {
  if (command === 'upload') {
    openMobileUpload()
    return
  }
  if (command === 'editor') {
    goEditor()
    return
  }
  if (command === 'delete') {
    void handleDeleteProject()
  }
}

function openMobileUpload() {
  mobileFileInput.value?.click()
}

function handleMobileFilePick(event: Event) {
  const input = event.target as HTMLInputElement | null
  const files = input?.files ? Array.from(input.files) : []
  if (input) input.value = ''
  if (!files.length) return
  enqueueUploadFiles(files)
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

  recentUploadErrors.value = []
  try {
    const result = await store.uploadVideos(project.value.id, unique)
    recentUploadErrors.value = result.errors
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
  if (selectedMediaId.value === mediaId) {
    previewMode.value = 'source'
    playbackError.value = ''
    return
  }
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
      selectedMediaId.value = loaded.media_files[0]?.id ?? ''
    }
    ElMessage.success('素材已删除')
  } catch (raw) {
    ElMessage.error(extractErrorMessage(raw))
  }
}

function handleVideoError() {
  playbackError.value = '这个视频浏览器可能放不了，试试 MP4（H.264）格式吧。'
}

async function handleProxyRetry() {
  const media = selectedMedia.value
  if (!media) return
  playbackError.value = ''
  if (media.file_type === 'video' && selectedProxyStatus.value?.status === 'failed') {
    await proxy.retry(media.id)
  } else {
    await proxy.refresh()
  }
}

function handleAudioError() {
  playbackError.value = '这个音频浏览器可能放不了，试试 MP3 或 WAV 格式吧。'
}

function handleImageError() {
  playbackError.value = '这张图片没有加载出来，文件可能已损坏或格式不支持。'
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
    await router.push({ name: 'projects' })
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
    <div
      v-if="store.loadingProject"
      class="detail-shell detail-skeleton"
      aria-label="正在加载项目"
    >
      <span class="skeleton-block skeleton-bar"></span>
      <div class="studio-grid">
        <span class="skeleton-block skeleton-preview"></span>
        <span class="skeleton-block skeleton-analysis"></span>
        <span class="skeleton-block skeleton-inspector"></span>
      </div>
    </div>

    <div v-else-if="!project" class="detail-shell studio-error-shell">
      <section class="error-state paper-grain">
        <span class="error-code">404 / OFFLINE</span>
        <h1>这一页空空的。</h1>
        <p>{{ store.detailError || '没有找到这个项目，或者服务暂时没有回应。' }}</p>
        <div class="error-actions">
          <el-button type="primary" @click="retryLoad">再试一次</el-button>
          <BackButton to="/projects" label="回到我的项目" aria-label="回到我的项目" />
        </div>
      </section>
    </div>

    <template v-else>
      <div v-if="isPortrait" class="detail-mobile">
        <header class="m-topbar">
          <BackButton
            to="/projects"
            label="我的项目"
            aria-label="返回我的项目"
            :compact="true"
            :touch="true"
          />
          <div class="m-topbar__title">
            <h1 :title="project.name">{{ project.name }}</h1>
            <StatusBadge :status="project.status" />
          </div>
          <el-dropdown trigger="click" placement="bottom-end" @command="handleMobileMoreCommand">
            <button type="button" class="m-more" aria-label="更多操作" title="更多操作">
              <el-icon><MoreFilled /></el-icon>
            </button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="upload">
                  <el-icon><Upload /></el-icon>
                  上传素材
                </el-dropdown-item>
                <el-dropdown-item command="editor" :disabled="!project.media_files.length">
                  <el-icon><Scissor /></el-icon>
                  进入剪辑工作台
                </el-dropdown-item>
                <el-dropdown-item divided command="delete">
                  <el-icon><Delete /></el-icon>
                  删除项目
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
          <input
            ref="mobileFileInput"
            class="m-file-input"
            type="file"
            multiple
            :accept="MEDIA_ACCEPT"
            tabindex="-1"
            aria-hidden="true"
            @change="handleMobileFilePick"
          />
        </header>

        <section class="m-hero" aria-label="素材预览">
          <div class="m-stage">
            <div v-if="selectedMedia && videoUrl && isImageMedia" class="m-stage__frame">
              <img
                :key="videoUrl"
                :src="videoUrl"
                class="m-stage__media"
                alt=""
                @error="handleImageError"
              />
            </div>

            <div
              v-else-if="selectedMedia && videoUrl && isAudioMedia"
              class="m-stage__frame m-stage__frame--audio"
            >
              <span class="m-audio__icon" aria-hidden="true">
                <el-icon :size="22"><Headset /></el-icon>
              </span>
              <strong :title="selectedMedia.file_name">{{ selectedMedia.file_name }}</strong>
              <audio
                :key="videoUrl"
                ref="audioRef"
                class="m-audio__player"
                :src="videoUrl"
                controls
                preload="metadata"
                @error="handleAudioError"
              ></audio>
            </div>

            <div
              v-else-if="
                selectedMedia &&
                selectedProxyState !== 'none' &&
                selectedProxyState !== 'ready'
              "
              class="m-stage__frame m-stage__frame--proxy"
              role="status"
            >
              <template
                v-if="
                  selectedProxyState === 'pending' || selectedProxyState === 'loading'
                "
              >
                <span class="proxy-status-card__spinner" aria-hidden="true"></span>
                <strong>
                  {{
                    selectedProxyState === 'pending'
                      ? '正在生成预览代理…'
                      : '正在检查预览状态…'
                  }}
                </strong>
                <template v-if="selectedProxyProgress !== null">
                  <span class="proxy-status-card__progress">
                    已完成 {{ selectedProxyProgress }}%
                  </span>
                  <el-progress
                    :percentage="selectedProxyProgress"
                    :show-text="false"
                    :stroke-width="4"
                  />
                </template>
              </template>
              <template v-else>
                <strong>预览暂时不可用</strong>
                <span class="proxy-status-card__error">{{ selectedProxyMessage }}</span>
                <el-button
                  size="small"
                  type="primary"
                  :loading="selectedProxyRetrying"
                  @click="handleProxyRetry"
                >
                  重试
                </el-button>
              </template>
            </div>

            <div v-else-if="selectedMedia && videoUrl" class="m-stage__frame">
              <video
                :key="videoUrl"
                ref="videoRef"
                class="m-stage__media"
                :src="videoUrl"
                controls
                preload="metadata"
                playsinline
                @loadedmetadata="handleVideoLoadedMetadata"
                @error="handleVideoError"
              ></video>
            </div>

            <div v-else class="m-stage__empty">
              <span class="m-stage__empty-icon" aria-hidden="true">
                <el-icon :size="22"><UploadFilled /></el-icon>
              </span>
              <h3>还没有素材</h3>
              <p>上传视频、音频或图片，让这个项目开始。</p>
              <el-button type="primary" :loading="store.uploading" @click="openMobileUpload">
                <el-icon><Upload /></el-icon>
                选择素材
              </el-button>
            </div>

            <div v-if="playbackError" class="m-playback-error" role="alert">
              {{ playbackError }}
            </div>
          </div>

          <div v-if="store.uploading" class="m-upload-strip" aria-live="polite">
            <div class="m-upload-strip__copy">
              <span>
                正在上传
                {{ Math.min(store.uploadQueueCompleted + 1, store.uploadQueueTotal) }}/{{ store.uploadQueueTotal }}
                <template v-if="store.uploadCurrentName"> · {{ store.uploadCurrentName }}</template>
              </span>
              <span class="upload-percent">{{ store.uploadProgress }}%</span>
            </div>
            <el-progress :percentage="store.uploadProgress" :show-text="false" :stroke-width="4" />
          </div>
        </section>

        <div v-if="recentUploadErrors.length" class="m-upload-errors" role="alert">
          <div class="m-upload-errors__head">
            <span>有 {{ recentUploadErrors.length }} 个文件没有上传成功</span>
            <button type="button" class="text-dismiss" @click="recentUploadErrors = []">知道了</button>
          </div>
          <ul>
            <li
              v-for="(item, errorIndex) in recentUploadErrors"
              :key="`${item.fileName}-${errorIndex}`"
            >
              <strong>{{ item.fileName }}</strong>
              <span>{{ item.message }}</span>
            </li>
          </ul>
        </div>

        <div class="m-meta">
          <p class="m-status-hint">{{ statusHint }}</p>
          <div class="m-chips">
            <span>{{ ORIENTATION_LABELS[project.orientation] }}</span>
            <span>{{ project.agent_mode ? AGENT_MODE_LABELS[project.agent_mode] : '导演每轮决定' }}</span>
            <span>{{ mediaCount }} 个素材</span>
            <span>{{ formatBytes(totalSize) }}</span>
          </div>
        </div>

        <div v-if="project.media_files.length > 1" class="m-picker" role="group" aria-label="选择素材">
          <button
            v-for="media in project.media_files"
            :key="media.id"
            type="button"
            class="m-pick"
            :class="{ 'm-pick--active': media.id === selectedMediaId }"
            :aria-pressed="media.id === selectedMediaId"
            :title="media.file_name"
            @click="selectMedia(media.id)"
          >
            <span class="m-pick__ext">{{ formatFileExtension(media.file_name) }}</span>
            <span class="m-pick__name">{{ media.file_name }}</span>
          </button>
        </div>

        <div class="m-cta">
          <el-button
            type="primary"
            class="m-cta__primary"
            :disabled="!project.media_files.length"
            @click="goEditor"
          >
            <el-icon><Scissor /></el-icon>
            进入剪辑工作台
          </el-button>
          <el-button class="m-cta__ghost" :loading="store.uploading" @click="openMobileUpload">
            <el-icon><Upload /></el-icon>
            上传素材
          </el-button>
        </div>

        <nav class="m-tabs" role="tablist" aria-label="项目内容">
          <button
            v-for="tab in MOBILE_TABS"
            :key="tab.key"
            type="button"
            role="tab"
            class="m-tab"
            :class="{ 'm-tab--active': mobileTab === tab.key }"
            :aria-selected="mobileTab === tab.key"
            @click="mobileTab = tab.key"
          >
            {{ tab.label }}
            <span
              v-if="tab.key === 'analysis' && analysisActive"
              class="m-tab__dot"
              aria-hidden="true"
            ></span>
          </button>
        </nav>

        <div class="m-panels">
          <div v-show="mobileTab === 'overview'" class="m-panel" role="tabpanel" aria-label="概览">
            <section class="m-card paper-grain" aria-labelledby="m-info-heading">
              <div class="m-card__head">
                <h2 id="m-info-heading">项目档案</h2>
                <span class="m-card__sub">时间、编号与本地素材</span>
              </div>
              <dl class="m-kv">
                <div class="m-kv__cell">
                  <dt>方向</dt>
                  <dd>{{ ORIENTATION_LABELS[project.orientation] }}</dd>
                </div>
                <div class="m-kv__cell">
                  <dt>导演模式</dt>
                  <dd>{{ project.agent_mode ? AGENT_MODE_LABELS[project.agent_mode] : '导演每轮决定' }}</dd>
                </div>
                <div class="m-kv__cell">
                  <dt>素材数量</dt>
                  <dd>{{ mediaCount }} 个</dd>
                </div>
                <div class="m-kv__cell">
                  <dt>素材大小</dt>
                  <dd>{{ formatBytes(totalSize) }}</dd>
                </div>
                <div class="m-kv__cell">
                  <dt>创建时间</dt>
                  <dd>{{ formatDateTime(project.created_at) }}</dd>
                </div>
                <div class="m-kv__cell">
                  <dt>最近更新</dt>
                  <dd>{{ formatDateTime(project.updated_at) }}</dd>
                </div>
                <div class="m-kv__cell m-kv__cell--wide">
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
                <div class="m-kv__cell m-kv__cell--wide">
                  <dt>项目名称</dt>
                  <dd>{{ project.name }}</dd>
                </div>
              </dl>
            </section>

            <section class="m-card m-flow" aria-labelledby="m-flow-heading">
              <button
                type="button"
                class="m-flow__toggle"
                :aria-expanded="mobileFlowOpen"
                aria-controls="m-flow-body"
                @click="mobileFlowOpen = !mobileFlowOpen"
              >
                <span class="m-flow__copy">
                  <strong id="m-flow-heading">剪辑流程</strong>
                  <span>
                    {{ mobileCurrentStep ? `正在进行：${mobileCurrentStep.title}` : '从素材到成片的小路线' }}
                  </span>
                </span>
                <span class="m-flow__meta">
                  {{ pipelineSteps.length }} 步
                  <el-icon class="m-flow__caret" :class="{ 'm-flow__caret--open': mobileFlowOpen }">
                    <ArrowDown />
                  </el-icon>
                </span>
              </button>
              <div v-show="mobileFlowOpen" id="m-flow-body" class="pipeline m-flow__body">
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
            </section>

            <section class="m-card m-media" aria-labelledby="m-media-heading">
              <div class="media-head">
                <strong id="m-media-heading">素材文件</strong>
                <span>共 {{ mediaCount }} 个 · {{ formatBytes(totalSize) }}</span>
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
                    :data-media-id="mobileTab === 'overview' ? media.id : undefined"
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
                    :aria-label="`删除素材 ${media.file_name}`"
                    @click.stop="handleDeleteMedia(media)"
                  >
                    <el-icon><Delete /></el-icon>
                  </button>
                </div>
              </div>
              <p v-else class="media-empty">还没有上传素材</p>

              <el-button class="m-media__upload" :loading="store.uploading" @click="openMobileUpload">
                <el-icon><Upload /></el-icon>
                上传素材
              </el-button>
            </section>

            <p class="m-foot-note">素材保存在本地项目文件夹里，网页只负责读取和展示。</p>
          </div>

          <div v-show="mobileTab === 'analysis'" class="m-panel" role="tabpanel" aria-label="分析">
            <section class="m-analysis paper-grain" aria-labelledby="m-analysis-heading">
              <div class="panel-head">
                <div>
                  <h2 id="m-analysis-heading">内容分析</h2>
                  <p class="panel-sub">
                    {{ imageAnalysisEnabled ? '看看视频和图片里有什么' : '看看视频里有什么' }}
                  </p>
                </div>
                <span class="panel-state" :class="`panel-state--${analysisStateTone}`">
                  {{ analysisStateLabel }}
                </span>
              </div>

              <el-button
                v-if="analyzableMedia.length"
                class="m-analyze-all analysis-all-button"
                :loading="startingAllAnalysis"
                :disabled="!analyzableMediaCount"
                @click="handleAnalyzeAll"
              >
                <el-icon v-if="!startingAllAnalysis"><MagicStick /></el-icon>
                {{ analyzeAllLabel }}
              </el-button>

              <div v-if="!project.media_files.length" class="analysis-empty">
                <span class="analysis-icon" aria-hidden="true">
                  <el-icon :size="22"><MagicStick /></el-icon>
                </span>
                <div>
                  <h3>还没有素材</h3>
                  <p>上传一段视频，就能在这里看到画面、声音和对白。</p>
                </div>
              </div>

              <div v-else class="analysis-body">
                <div class="analysis-videos">
                  <template v-for="row in mediaRows" :key="row.media.id">
                    <div
                      class="analysis-video-row"
                      :class="{ 'analysis-video-row--active': row.media.id === selectedMediaId }"
                      :data-media-id="mobileTab === 'analysis' ? row.media.id : undefined"
                    >
                      <button
                        type="button"
                        class="analysis-video-main"
                        :aria-expanded="row.media.id === selectedMediaId"
                        @click="selectMedia(row.media.id)"
                      >
                        <span class="media-badge">{{ formatFileExtension(row.media.file_name) }}</span>
                        <span class="media-copy">
                          <strong :title="row.media.file_name">{{ row.media.file_name }}</strong>
                          <span v-if="!isAnalyzableMedia(row.media)">
                            {{ mediaTypeLabel(row.media.file_type) }}素材，无需内容分析
                          </span>
                          <span v-else-if="row.run">
                            {{ row.run.progress }}%<template v-if="isRunActive(row.run)">
                              ，{{ row.run.message || runMeta(row.run).label }}</template>
                          </span>
                          <span v-else>还没开始分析</span>
                        </span>
                      </button>

                      <div class="analysis-video-side">
                        <span
                          v-if="row.run"
                          class="run-status"
                          :class="`run-status--${runMeta(row.run).tone}`"
                        >
                          {{ runMeta(row.run).label }}
                        </span>

                        <span v-if="!isAnalyzableMedia(row.media)" class="run-status">
                          {{ mediaTypeLabel(row.media.file_type) }}
                        </span>
                        <template v-else>
                          <el-button
                            v-if="!row.run"
                            :loading="startingMediaId === row.media.id"
                            @click="handleStartAnalysis(row.media.id)"
                          >
                            开始分析
                          </el-button>
                          <el-button
                            v-else-if="row.run && isRunActive(row.run)"
                            disabled
                          >
                            {{ row.run?.engine_status === 'queued' ? '排队中' : '分析中' }}
                          </el-button>
                          <el-button
                            v-else-if="row.run?.engine_status === 'failed'"
                            :loading="startingMediaId === row.media.id"
                            @click="handleStartAnalysis(row.media.id, true)"
                          >
                            再试一次
                          </el-button>
                          <el-button
                            v-else-if="row.run?.index_status === 'failed'"
                            :loading="reindexingRunId === row.run?.run_id"
                            @click="handleReindex(row.run?.run_id ?? '')"
                          >
                            重新整理
                          </el-button>
                          <el-button
                            v-else-if="row.run?.index_available"
                            @click="handleReanalyze(row.media.id)"
                          >
                            重新分析
                          </el-button>
                          <el-button
                            v-else
                            :loading="startingMediaId === row.media.id"
                            @click="handleStartAnalysis(row.media.id, true)"
                          >
                            再试一次
                          </el-button>
                        </template>
                      </div>

                      <div
                        v-if="selectedAnalysis && row.media.id === selectedAnalysis.media_id"
                        class="analysis-detail analysis-detail--inline"
                      >
                        <div v-if="isRunActive(selectedAnalysis)" class="analysis-progress">
                          <div class="analysis-progress-head">
                            <span>{{ selectedAnalysis.media_file_name }}</span>
                            <span>{{ selectedAnalysis.progress }}%</span>
                          </div>
                          <el-progress
                            :percentage="selectedAnalysis.progress"
                            :show-text="false"
                            :stroke-width="4"
                          />
                          <div class="analysis-progress-meta">
                            <span>{{ selectedAnalysis.message || runMeta(selectedAnalysis).label }}</span>
                            <span>已用 {{ formatElapsed(selectedAnalysis.elapsed_seconds) }}</span>
                          </div>
                        </div>

                        <div
                          v-if="selectedAnalysis.engine_status === 'failed'"
                          class="analysis-alert analysis-alert--danger"
                        >
                          <strong>这次分析没有成功</strong>
                          <p>{{ selectedAnalysis.error || '分析引擎没能完成任务，可以再试一次。' }}</p>
                          <el-button @click="handleStartAnalysis(selectedAnalysis.media_id, true)">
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
                            :loading="reindexingRunId === selectedAnalysis.run_id"
                            @click="handleReindex(selectedAnalysis.run_id)"
                          >
                            重新整理
                          </el-button>
                        </div>

                        <p v-if="selectedAnalysis.reused_from_run_id" class="analysis-reused">
                          复用已有结果：<code>{{ selectedAnalysis.reused_from_run_id }}</code>
                        </p>

                        <div v-if="visibleWarnings.length" class="analysis-warnings">
                          <span class="warning-label">小提示</span>
                          <ul>
                            <li
                              v-for="(warning, warningIndex) in visibleWarnings"
                              :key="warningIndex"
                            >
                              {{ warning }}
                            </li>
                          </ul>
                        </div>

                        <div class="analysis-tools">
                          <el-button
                            :disabled="!selectedAnalysis.detail_available || isRunActive(selectedAnalysis)"
                            :title="detailAvailabilityText"
                            @click="openDetailDrawer"
                          >
                            <el-icon><Document /></el-icon>
                            完整分析详情
                          </el-button>
                          <span class="analysis-tool-hint">{{ detailAvailabilityText }}</span>
                        </div>

                        <div v-if="analysisError" class="analysis-alert analysis-alert--danger" role="alert">
                          <p>{{ analysisError }}</p>
                          <el-button @click="retryAnalysisIndex">重试</el-button>
                        </div>

                        <template v-if="analysisIndex">
                          <div class="overall-card">
                            <div class="overall-head">
                              <span class="overall-label">整体摘要</span>
                              <span v-if="!isImageAnalysis" class="overall-stats">
                                {{ analysisIndex.stats?.scene_count ?? analysisIndex.scenes?.length ?? 0 }} 个场景，
                                {{ analysisIndex.stats?.utterance_count ?? 0 }} 句对白<template
                                  v-if="analysisIndex.stats?.key_moment_count"
                                >，{{ analysisIndex.stats.key_moment_count }} 个关键瞬间</template><template
                                  v-if="analysisIndex.stats?.audio_event_count"
                                >，{{ analysisIndex.stats.audio_event_count }} 个声音事件</template>
                              </span>
                            </div>
                            <h3>{{ analysisIndex.overall?.title || selectedAnalysis.media_file_name }}</h3>
                            <p v-if="analysisIndex.overall?.one_line_summary" class="overall-one-line">
                              {{ analysisIndex.overall.one_line_summary }}
                            </p>
                            <p v-if="analysisIndex.overall?.summary" class="overall-summary">
                              {{ analysisIndex.overall.summary }}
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
                            <dl v-if="mainSubjects.length || locations.length" class="overall-entities">
                              <div v-if="mainSubjects.length">
                                <dt>主要对象</dt>
                                <dd>
                                  <span v-for="subject in mainSubjects.slice(0, 6)" :key="subject">
                                    {{ subject }}
                                  </span>
                                </dd>
                              </div>
                              <div v-if="locations.length">
                                <dt>地点</dt>
                                <dd>
                                  <span v-for="location in locations.slice(0, 6)" :key="location">
                                    {{ location }}
                                  </span>
                                </dd>
                              </div>
                            </dl>
                          </div>

                          <template v-if="!isImageAnalysis">
                            <div class="scene-list-head">
                              <span>场景</span>
                              <span>共 {{ analysisIndex.scenes?.length ?? 0 }} 段</span>
                            </div>
                            <div class="scene-list">
                              <button
                                v-for="(scene, sceneIndex) in mobileScenes"
                                :key="scene.scene_id"
                                type="button"
                                class="scene-item"
                                @click="seekToScene(scene)"
                              >
                                <span class="scene-index">{{ String(sceneIndex + 1).padStart(2, '0') }}</span>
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
                            <button
                              v-if="(analysisIndex.scenes?.length ?? 0) > MOBILE_SCENE_LIMIT"
                              type="button"
                              class="m-scene-toggle"
                              :aria-expanded="mobileSceneExpanded"
                              @click="mobileSceneExpanded = !mobileSceneExpanded"
                            >
                              {{
                                mobileSceneExpanded
                                  ? '收起场景'
                                  : `查看全部 ${analysisIndex.scenes?.length ?? 0} 段`
                              }}
                            </button>
                          </template>
                        </template>

                        <div
                          v-else-if="analysisIndexMissing"
                          class="analysis-placeholder analysis-placeholder--missing"
                        >
                          <strong>分析摘要还没有生成</strong>
                          <p>引擎已经完成，但索引里的摘要暂时取不到（404）。稍后刷新，或重新整理索引后再看。</p>
                        </div>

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
                    </div>
                  </template>
                </div>

                <div v-if="analyzeAllResult" class="batch-result" role="status">
                  <div class="batch-head">
                    <strong>一键分析结果</strong>
                    <span class="batch-counts">
                      共 {{ analyzeAllResult.total }} · 开始 {{ analyzeAllResult.started }} ·
                      重建索引 {{ analyzeAllResult.reindexed }} · 跳过 {{ analyzeAllResult.skipped }} ·
                      失败 {{ analyzeAllResult.failed }}
                    </span>
                    <button type="button" class="text-dismiss" @click="analyzeAllResult = null">
                      收起
                    </button>
                  </div>
                  <ul v-if="analyzeAllResult.items.length" class="batch-items">
                    <li
                      v-for="(item, itemIndex) in analyzeAllResult.items"
                      :key="`${item.media_id}-${itemIndex}`"
                      :class="`batch-item--${item.action}`"
                    >
                      <span class="batch-action">{{ batchActionLabel(item.action) }}</span>
                      <strong :title="item.media_file_name">{{ item.media_file_name }}</strong>
                      <span v-if="item.message" class="batch-message">{{ item.message }}</span>
                    </li>
                  </ul>
                </div>

                <div
                  v-if="!selectedAnalysis && analysisError"
                  class="analysis-alert analysis-alert--danger"
                  role="alert"
                >
                  <p>{{ analysisError }}</p>
                  <el-button @click="retryLoad">重试</el-button>
                </div>
                <div v-else-if="!selectedAnalysis" class="analysis-placeholder">
                  选一个{{ imageAnalysisEnabled ? '素材' : '视频' }}看看分析状态，点“开始分析”就可以。
                </div>
              </div>

              <div class="analysis-foot">
                <el-icon><MagicStick /></el-icon>
                分析结果会保存在这个项目里。
                <el-button
                  v-if="project.media_files.length"
                  class="analysis-edit-link"
                  @click="goEditor"
                >
                  <el-icon><Scissor /></el-icon>
                  去剪辑
                </el-button>
              </div>
            </section>
          </div>

          <div v-show="mobileTab === 'assets'" class="m-panel m-panel--tool" role="tabpanel" aria-label="素材卡">
            <AssetCardsPanel
              :project-id="project.id"
              :media-files="project.media_files"
              @seek="handleAssetSeek"
            />
          </div>

          <div v-show="mobileTab === 'search'" class="m-panel m-panel--tool" role="tabpanel" aria-label="搜索">
            <AnalysisSearchPanel
              :project-id="project.id"
              :media-files="project.media_files"
              :image-analysis-enabled="imageAnalysisEnabled"
              @select-result="handleSearchSelect"
            />
          </div>
        </div>
      </div>

      <div v-else class="detail-shell studio-shell">
        <header class="project-bar">
          <BackButton to="/projects" label="我的项目" aria-label="返回我的项目" />

          <div class="project-bar__copy">
            <div class="title-row">
              <span class="project-code">
                <i aria-hidden="true"></i>
                PROJECT / {{ projectCode }}
              </span>
              <h1>{{ project.name }}</h1>
              <StatusBadge :status="project.status" />
            </div>
            <div class="project-bar__sub">
              <p class="status-hint">{{ statusHint }}</p>
              <div class="hero-meta">
                <span>{{ ORIENTATION_LABELS[project.orientation] }}</span>
                <span>
                  {{ project.agent_mode ? AGENT_MODE_LABELS[project.agent_mode] : '导演每轮决定' }}
                </span>
                <span>{{ mediaCount }} 个素材</span>
                <span>{{ formatBytes(totalSize) }}</span>
              </div>
            </div>
          </div>

          <div class="hero-actions">
            <el-button
              class="editor-button"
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
            <el-button
              class="delete-project-button"
              type="danger"
              plain
              @click="handleDeleteProject"
            >
              <el-icon><Delete /></el-icon>
              删除项目
            </el-button>
          </div>
        </header>

        <div class="studio-grid">
            <section class="preview-panel paper-grain" aria-labelledby="preview-heading">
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
                    素材预览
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
                    aria-label="选择素材"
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

              <div v-if="store.uploading" class="upload-strip" aria-live="polite">
                <div class="upload-strip-copy">
                  <span>
                    正在上传
                    {{ Math.min(store.uploadQueueCompleted + 1, store.uploadQueueTotal) }}/{{ store.uploadQueueTotal }}
                    <template v-if="store.uploadCurrentName"> · {{ store.uploadCurrentName }}</template>
                  </span>
                  <span class="upload-percent">{{ store.uploadProgress }}%</span>
                </div>
                <el-progress :percentage="store.uploadProgress" :show-text="false" :stroke-width="4" />
              </div>

              <div v-if="recentUploadErrors.length" class="upload-errors" role="alert">
                <div class="upload-errors-head">
                  <span>有 {{ recentUploadErrors.length }} 个文件没有上传成功</span>
                  <button type="button" class="text-dismiss" @click="recentUploadErrors = []">
                    知道了
                  </button>
                </div>
                <ul>
                  <li
                    v-for="(item, errorIndex) in recentUploadErrors"
                    :key="`${item.fileName}-${errorIndex}`"
                  >
                    <strong>{{ item.fileName }}</strong>
                    <span>{{ item.message }}</span>
                  </li>
                </ul>
              </div>

              <div v-if="previewMode === 'source'" class="stage-wrap">
                <div
                  v-if="selectedMedia && videoUrl && isImageMedia"
                  class="media-stage media-stage--image"
                >
                  <img
                    :key="videoUrl"
                    :src="videoUrl"
                    class="media-image"
                    alt=""
                    @error="handleImageError"
                  />
                </div>

                <div
                  v-else-if="selectedMedia && videoUrl && isAudioMedia"
                  class="media-stage media-stage--audio"
                >
                  <div class="audio-card">
                    <span class="audio-icon" aria-hidden="true">
                      <el-icon :size="26"><Headset /></el-icon>
                    </span>
                    <strong :title="selectedMedia.file_name">{{ selectedMedia.file_name }}</strong>
                    <span class="audio-meta">
                      {{ formatBytes(selectedMedia.file_size) }} · {{ mediaTypeLabel(selectedMedia.file_type) }}
                    </span>
                    <audio
                      :key="videoUrl"
                      ref="audioRef"
                      class="audio-player"
                      :src="videoUrl"
                      controls
                      preload="metadata"
                      @error="handleAudioError"
                    ></audio>
                  </div>
                </div>

                <div
                  v-else-if="
                    selectedMedia &&
                    selectedProxyState !== 'none' &&
                    selectedProxyState !== 'ready'
                  "
                  class="media-stage media-stage--proxy"
                  role="status"
                >
                  <div class="proxy-status-card">
                    <template
                      v-if="
                        selectedProxyState === 'pending' ||
                        selectedProxyState === 'loading'
                      "
                    >
                      <span class="proxy-status-card__spinner" aria-hidden="true"></span>
                      <strong>
                        {{
                          selectedProxyState === 'pending'
                            ? '正在生成预览代理…'
                            : '正在检查预览状态…'
                        }}
                      </strong>
                      <template v-if="selectedProxyProgress !== null">
                        <span class="proxy-status-card__progress">
                          已完成 {{ selectedProxyProgress }}%
                        </span>
                        <el-progress
                          :percentage="selectedProxyProgress"
                          :show-text="false"
                          :stroke-width="4"
                        />
                      </template>
                    </template>
                    <template v-else>
                      <strong>预览暂时不可用</strong>
                      <span class="proxy-status-card__error">
                        {{ selectedProxyMessage }}
                      </span>
                      <el-button
                        size="small"
                        type="primary"
                        :loading="selectedProxyRetrying"
                        @click="handleProxyRetry"
                      >
                        重试
                      </el-button>
                    </template>
                  </div>
                </div>

                <div
                  v-else-if="selectedMedia && videoUrl"
                  class="media-stage media-stage--video"
                >
                  <video
                    :key="videoUrl"
                    ref="videoRef"
                    class="media-video"
                    :src="videoUrl"
                    controls
                    preload="metadata"
                    playsinline
                    @loadedmetadata="handleVideoLoadedMetadata"
                    @error="handleVideoError"
                  ></video>
                </div>

                <div v-else class="preview-empty">
                  <span class="empty-icon" aria-hidden="true">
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

                <div v-if="playbackError" class="playback-error" role="alert">
                  {{ playbackError }}
                </div>
              </div>

              <div v-else class="render-stage">
                <span class="render-icon" aria-hidden="true">
                  <el-icon :size="24"><VideoPlay /></el-icon>
                </span>
                <h3>成片会在这里出现</h3>
                <p>剪辑和渲染还在搭建中。等它们接上以后，剪好的视频会出现在这里。</p>
                <span class="render-lock">还在搭建中</span>
              </div>

              <div class="preview-foot">
                <template v-if="selectedMedia">
                  <span class="foot-label">{{ mediaTypeLabel(selectedMedia.file_type) }}</span>
                  <span class="foot-name" :title="selectedMedia.file_name">
                    {{ selectedMedia.file_name }}
                  </span>
                  <span class="foot-size">{{ formatBytes(selectedMedia.file_size) }}</span>
                </template>
                <span v-else class="foot-empty">还没有素材</span>
                <span class="foot-hosted">保存在本地项目里</span>
              </div>
            </section>

            <section class="analysis-panel paper-grain" aria-labelledby="analysis-heading">
              <div class="panel-head">
                <div>
                  <h2 id="analysis-heading">内容分析</h2>
                  <p class="panel-sub">
                    {{ imageAnalysisEnabled ? '看看视频和图片里有什么' : '看看视频里有什么' }}
                  </p>
                </div>
                <div class="analysis-head-actions">
                  <el-button
                    v-if="analyzableMedia.length"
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
                <span class="analysis-icon" aria-hidden="true">
                  <el-icon :size="22"><MagicStick /></el-icon>
                </span>
                <div>
                  <h3>还没有素材</h3>
                  <p>上传一段视频，就能在这里看到画面、声音和对白。</p>
                </div>
              </div>

              <div v-else class="analysis-body">
                <div class="analysis-videos">
                  <div
                    v-for="row in mediaRows"
                    :key="row.media.id"
                    class="analysis-video-row"
                    :class="{ 'analysis-video-row--active': row.media.id === selectedMediaId }"
                    :data-media-id="row.media.id"
                  >
                    <button
                      type="button"
                      class="analysis-video-main"
                      @click="selectMedia(row.media.id)"
                    >
                      <span class="media-badge">{{ formatFileExtension(row.media.file_name) }}</span>
                      <span class="media-copy">
                        <strong :title="row.media.file_name">{{ row.media.file_name }}</strong>
                        <span v-if="!isAnalyzableMedia(row.media)">
                          {{ mediaTypeLabel(row.media.file_type) }}素材，无需内容分析
                        </span>
                        <span v-else-if="row.run">
                          {{ row.run.progress }}%<template v-if="isRunActive(row.run)">
                            ，{{ row.run.message || runMeta(row.run).label }}</template>
                        </span>
                        <span v-else>还没开始分析</span>
                      </span>
                    </button>

                    <div class="analysis-video-side">
                      <span
                        v-if="row.run"
                        class="run-status"
                        :class="`run-status--${runMeta(row.run).tone}`"
                      >
                        {{ runMeta(row.run).label }}
                      </span>

                      <span v-if="!isAnalyzableMedia(row.media)" class="run-status">
                        {{ mediaTypeLabel(row.media.file_type) }}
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
                </div>

                <div v-if="analyzeAllResult" class="batch-result" role="status">
                  <div class="batch-head">
                    <strong>一键分析结果</strong>
                    <span class="batch-counts">
                      共 {{ analyzeAllResult.total }} · 开始 {{ analyzeAllResult.started }} ·
                      重建索引 {{ analyzeAllResult.reindexed }} · 跳过 {{ analyzeAllResult.skipped }} ·
                      失败 {{ analyzeAllResult.failed }}
                    </span>
                    <button type="button" class="text-dismiss" @click="analyzeAllResult = null">
                      收起
                    </button>
                  </div>
                  <ul v-if="analyzeAllResult.items.length" class="batch-items">
                    <li
                      v-for="(item, itemIndex) in analyzeAllResult.items"
                      :key="`${item.media_id}-${itemIndex}`"
                      :class="`batch-item--${item.action}`"
                    >
                      <span class="batch-action">{{ batchActionLabel(item.action) }}</span>
                      <strong :title="item.media_file_name">{{ item.media_file_name }}</strong>
                      <span v-if="item.message" class="batch-message">{{ item.message }}</span>
                    </li>
                  </ul>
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
                    />
                    <div class="analysis-progress-meta">
                      <span>{{ selectedAnalysis.message || runMeta(selectedAnalysis).label }}</span>
                      <span>已用 {{ formatElapsed(selectedAnalysis.elapsed_seconds) }}</span>
                    </div>
                  </div>

                  <div
                    v-if="selectedAnalysis.engine_status === 'failed'"
                    class="analysis-alert analysis-alert--danger"
                  >
                    <strong>这次分析没有成功</strong>
                    <p>{{ selectedAnalysis.error || '分析引擎没能完成任务，可以再试一次。' }}</p>
                    <el-button
                      size="small"
                      @click="handleStartAnalysis(selectedAnalysis.media_id, true)"
                    >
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

                  <p v-if="selectedAnalysis.reused_from_run_id" class="analysis-reused">
                    复用已有结果：<code>{{ selectedAnalysis.reused_from_run_id }}</code>
                  </p>

                  <div v-if="visibleWarnings.length" class="analysis-warnings">
                    <span class="warning-label">小提示</span>
                    <ul>
                      <li
                        v-for="(warning, warningIndex) in visibleWarnings"
                        :key="warningIndex"
                      >
                        {{ warning }}
                      </li>
                    </ul>
                  </div>

                  <div class="analysis-tools">
                    <el-button
                      size="small"
                      :disabled="!selectedAnalysis.detail_available || isRunActive(selectedAnalysis)"
                      :title="detailAvailabilityText"
                      @click="openDetailDrawer"
                    >
                      <el-icon><Document /></el-icon>
                      完整分析详情
                    </el-button>
                    <span class="analysis-tool-hint">{{ detailAvailabilityText }}</span>
                  </div>

                  <div v-if="analysisError" class="analysis-alert analysis-alert--danger" role="alert">
                    <p>{{ analysisError }}</p>
                    <el-button size="small" @click="retryAnalysisIndex">重试</el-button>
                  </div>

                  <template v-if="analysisIndex">
                    <div class="overall-card">
                      <div class="overall-head">
                        <span class="overall-label">整体摘要</span>
                        <span v-if="!isImageAnalysis" class="overall-stats">
                          {{ analysisIndex.stats?.scene_count ?? analysisIndex.scenes?.length ?? 0 }} 个场景，
                          {{ analysisIndex.stats?.utterance_count ?? 0 }} 句对白<template
                            v-if="analysisIndex.stats?.key_moment_count"
                          >，{{ analysisIndex.stats.key_moment_count }} 个关键瞬间</template><template
                            v-if="analysisIndex.stats?.audio_event_count"
                          >，{{ analysisIndex.stats.audio_event_count }} 个声音事件</template>
                        </span>
                      </div>
                      <h3>{{ analysisIndex.overall?.title || selectedAnalysis.media_file_name }}</h3>
                      <p v-if="analysisIndex.overall?.one_line_summary" class="overall-one-line">
                        {{ analysisIndex.overall.one_line_summary }}
                      </p>
                      <p v-if="analysisIndex.overall?.summary" class="overall-summary">
                        {{ analysisIndex.overall.summary }}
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
                      <dl v-if="mainSubjects.length || locations.length" class="overall-entities">
                        <div v-if="mainSubjects.length">
                          <dt>主要对象</dt>
                          <dd>
                            <span v-for="subject in mainSubjects.slice(0, 6)" :key="subject">
                              {{ subject }}
                            </span>
                          </dd>
                        </div>
                        <div v-if="locations.length">
                          <dt>地点</dt>
                          <dd>
                            <span v-for="location in locations.slice(0, 6)" :key="location">
                              {{ location }}
                            </span>
                          </dd>
                        </div>
                      </dl>
                    </div>

                    <template v-if="!isImageAnalysis">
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
                        <span class="scene-index">{{ String(sceneIndex + 1).padStart(2, '0') }}</span>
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
                  </template>

                  <div
                    v-else-if="analysisIndexMissing"
                    class="analysis-placeholder analysis-placeholder--missing"
                  >
                    <strong>分析摘要还没有生成</strong>
                    <p>引擎已经完成，但索引里的摘要暂时取不到（404）。稍后刷新，或重新整理索引后再看。</p>
                  </div>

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

                <div v-else-if="analysisError" class="analysis-alert analysis-alert--danger" role="alert">
                  <p>{{ analysisError }}</p>
                  <el-button size="small" @click="retryLoad">重试</el-button>
                </div>
                <div v-else class="analysis-placeholder">
                  选一个{{ imageAnalysisEnabled ? '素材' : '视频' }}看看分析状态，点“开始分析”就可以。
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


          <aside class="inspector-panel" aria-label="项目侧栏">
            <div class="inspector-tabs" role="tablist" aria-label="项目工具">
              <button
                id="inspector-tab-overview"
                type="button"
                role="tab"
                class="inspector-tab"
                :class="{ 'inspector-tab--active': inspectorTab === 'overview' }"
                :aria-selected="inspectorTab === 'overview'"
                aria-controls="inspector-panel-overview"
                @click="inspectorTab = 'overview'"
              >
                <el-icon><Document /></el-icon>
                概览
              </button>
              <button
                id="inspector-tab-workflow"
                type="button"
                role="tab"
                class="inspector-tab"
                :class="{ 'inspector-tab--active': inspectorTab === 'workflow' }"
                :aria-selected="inspectorTab === 'workflow'"
                aria-controls="inspector-panel-workflow"
                @click="inspectorTab = 'workflow'"
              >
                <el-icon><Clock /></el-icon>
                流程
              </button>
              <button
                id="inspector-tab-search"
                type="button"
                role="tab"
                class="inspector-tab"
                :class="{ 'inspector-tab--active': inspectorTab === 'search' }"
                :aria-selected="inspectorTab === 'search'"
                aria-controls="inspector-panel-search"
                @click="inspectorTab = 'search'"
              >
                <el-icon><MagicStick /></el-icon>
                检索
              </button>
              <button
                id="inspector-tab-assets"
                type="button"
                role="tab"
                class="inspector-tab"
                :class="{ 'inspector-tab--active': inspectorTab === 'assets' }"
                :aria-selected="inspectorTab === 'assets'"
                aria-controls="inspector-panel-assets"
                @click="inspectorTab = 'assets'"
              >
                <el-icon><Film /></el-icon>
                素材卡
              </button>
            </div>

            <div class="inspector-body">
              <div
                v-show="inspectorTab === 'overview'"
                id="inspector-panel-overview"
                class="inspector-overview"
                role="tabpanel"
                aria-labelledby="inspector-tab-overview"
              >
                <section class="info-panel" aria-labelledby="info-heading">
                  <div class="panel-head">
                    <div>
                      <h2 id="info-heading">项目档案</h2>
                      <p class="panel-sub">时间、编号与本地素材</p>
                    </div>
                  </div>

                  <dl class="info-list">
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
                  </dl>

                  <div class="media-block">
                    <div class="media-head">
                      <span>素材文件</span>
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
                          :data-media-id="media.id"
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
                          :aria-label="`删除素材 ${media.file_name}`"
                          @click.stop="handleDeleteMedia(media)"
                        >
                          <el-icon><Delete /></el-icon>
                        </button>
                      </div>
                    </div>
                    <p v-else class="media-empty">还没有上传素材</p>
                  </div>

                  <p class="info-foot">素材保存在本地项目文件夹里，网页只负责读取和展示。</p>
                </section>
              </div>

              <div
                v-show="inspectorTab === 'workflow'"
                id="inspector-panel-workflow"
                class="inspector-overview inspector-overview--workflow"
                role="tabpanel"
                aria-labelledby="inspector-tab-workflow"
              >
                <section class="pipeline-panel" aria-labelledby="pipeline-heading">
                  <div class="panel-head">
                    <div>
                      <h2 id="pipeline-heading">剪辑流程</h2>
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
              </div>

              <div
                v-show="inspectorTab === 'search'"
                id="inspector-panel-search"
                class="inspector-tool"
                role="tabpanel"
                aria-labelledby="inspector-tab-search"
              >
                <AnalysisSearchPanel
                  :project-id="project.id"
                  :media-files="project.media_files"
                  :image-analysis-enabled="imageAnalysisEnabled"
                  @select-result="handleSearchSelect"
                />
              </div>

              <div
                v-show="inspectorTab === 'assets'"
                id="inspector-panel-assets"
                class="inspector-tool"
                role="tabpanel"
                aria-labelledby="inspector-tab-assets"
              >
                <AssetCardsPanel
                  :project-id="project.id"
                  :media-files="project.media_files"
                  @seek="handleAssetSeek"
                />
              </div>
            </div>
          </aside>
        </div>
      </div>

      <AnalysisDetailDrawer
        v-model="detailDrawerOpen"
        :run-id="selectedAnalysis?.run_id ?? ''"
        :media-id="selectedAnalysis?.media_id ?? ''"
        :media-name="selectedAnalysis?.media_file_name ?? ''"
        @seek="handleDetailSeek"
      />
    </template>
  </div>
</template>

<style scoped>
.detail-view {
  position: relative;
  min-height: calc(100vh - var(--topbar-h));
  min-height: calc(100dvh - var(--topbar-h));
  color: var(--ink-900);
  background-color: var(--cork-500);
  background-image:
    radial-gradient(circle at 16% 8%, rgba(255, 233, 193, 0.22), transparent 44%),
    radial-gradient(circle at 86% 92%, rgba(82, 52, 27, 0.26), transparent 50%),
    var(--grain);
  background-size: auto, auto, 170px 170px;
}

.detail-shell {
  width: min(1440px, 100%);
  margin: 0 auto;
  padding: 20px 30px 56px;
}

.project-hero {
  position: relative;
  margin-bottom: 20px;
  padding: 22px 24px 20px;
  color: var(--ink-900);
  background: linear-gradient(180deg, var(--paper-50), var(--paper-100));
  border: 1px solid rgba(35, 28, 22, 0.28);
  border-radius: 4px;
  box-shadow: var(--shadow-paper);
}

.hero-tape {
  position: absolute;
  top: -9px;
  left: 34px;
  width: 92px;
  height: 18px;
  background: var(--tape);
  border: 1px solid rgba(35, 28, 22, 0.08);
  content: "";
  transform: rotate(-2deg);
  pointer-events: none;
}

.hero-main {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 24px;
}

.hero-copy {
  min-width: 0;
}

.hero-kicker {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 7px;
  margin-bottom: 7px;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
  letter-spacing: 0.1em;
}

.hero-kicker span {
  padding: 1px 6px;
  color: var(--thread-700);
  background: var(--thread-100);
  border: 1px solid rgba(182, 58, 46, 0.3);
  border-radius: 2px;
  font-weight: 700;
}

.title-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.title-row h1 {
  overflow-wrap: anywhere;
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: clamp(28px, 3.6vw, 42px);
  font-weight: 700;
  letter-spacing: -0.02em;
  line-height: 1.16;
}

.hero-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 9px;
  margin-top: 9px;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 11px;
}

.meta-item {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.meta-divider {
  width: 3px;
  height: 3px;
  background: var(--ink-300);
  border-radius: 50%;
}

.status-hint {
  margin-top: 7px;
  color: var(--ink-700);
  font-family: var(--font-hand);
  font-size: 13px;
}

.hero-actions {
  display: flex;
  flex: 0 0 auto;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  max-width: 520px;
}

.hero-actions :deep(.el-button) {
  min-height: 36px;
}

.hero-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

.upload-action {
  display: inline-flex;
}

.delete-project-button {
  --el-button-bg-color: var(--paper-50);
  --el-button-border-color: var(--danger);
  --el-button-text-color: var(--danger);
  --el-button-hover-bg-color: var(--danger);
  --el-button-hover-border-color: var(--danger);
  --el-button-hover-text-color: var(--paper-50);
}

.detail-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(300px, 360px);
  gap: 20px;
  align-items: start;
}

.primary-column,
.side-column {
  display: grid;
  min-width: 0;
  gap: 20px;
}

.preview-panel,
.analysis-panel,
.info-panel,
.pipeline-panel {
  position: relative;
  padding: 20px 22px 22px;
  color: var(--ink-900);
  background: linear-gradient(180deg, var(--paper-50), var(--paper-100));
  border: 1px solid rgba(35, 28, 22, 0.26);
  border-radius: 4px;
  box-shadow: var(--shadow-paper);
}

.panel-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 14px;
}

.analysis-panel .panel-head,
.info-panel .panel-head,
.pipeline-panel .panel-head {
  padding-bottom: 13px;
  margin-bottom: 16px;
  border-bottom: 1px solid var(--ink-100);
}

.panel-head h2 {
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 21px;
  line-height: 1.2;
}

.panel-sub {
  margin-top: 4px;
  color: var(--ink-500);
  font-size: 12px;
}

.preview-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 10px;
  padding-bottom: 12px;
  margin-bottom: 12px;
  border-bottom: 1px solid var(--ink-100);
}

.preview-tabs {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
}

.preview-tab {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 34px;
  padding: 0 12px;
  color: var(--ink-500);
  background: transparent;
  border: 1px solid transparent;
  border-radius: 3px;
  font-size: 12px;
  font-weight: 600;
  transition:
    color var(--dur-fast) var(--ease-paper),
    background var(--dur-fast) var(--ease-paper),
    border-color var(--dur-fast) var(--ease-paper);
}

.preview-tab:hover {
  color: var(--ink-900);
  background: var(--paper-100);
}

.preview-tab--active {
  color: var(--ink-900);
  background: var(--paper-50);
  border-color: rgba(35, 28, 22, 0.28);
  box-shadow: inset 0 -2px 0 var(--thread-600);
}

.tab-lock {
  padding: 1px 5px;
  color: var(--ink-500);
  background: var(--paper-200);
  border: 1px solid var(--ink-100);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 9px;
  font-weight: 400;
}

.preview-tools {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.source-select {
  width: 190px;
}

.source-select :deep(.el-select__wrapper) {
  min-height: 30px;
  font-size: 12px;
}

.source-count {
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
  white-space: nowrap;
}

.upload-strip {
  padding: 10px 12px;
  margin-bottom: 12px;
  background: var(--paper-50);
  border: 1px dashed var(--ink-300);
  border-radius: 3px;
}

.upload-strip-copy {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 6px;
  color: var(--ink-700);
  font-size: 12px;
}

.upload-strip-copy > span:first-child {
  overflow-wrap: anywhere;
}

.upload-percent {
  flex: 0 0 auto;
  color: var(--thread-700);
  font-family: var(--font-mono);
  font-weight: 700;
}

.upload-errors {
  padding: 10px 12px;
  margin-bottom: 12px;
  background: var(--paper-50);
  border: 1px solid rgba(166, 47, 37, 0.35);
  border-left: 3px solid var(--danger);
  border-radius: 3px;
}

.upload-errors-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 5px;
  color: var(--danger);
  font-size: 12px;
  font-weight: 700;
}

.upload-errors ul {
  display: grid;
  gap: 3px;
  margin: 0;
  padding: 0;
  color: var(--ink-700);
  font-size: 11px;
  list-style: none;
}

.upload-errors li {
  display: flex;
  flex-wrap: wrap;
  gap: 3px 8px;
  overflow-wrap: anywhere;
}

.upload-errors strong {
  color: var(--ink-900);
}

.text-dismiss {
  flex: 0 0 auto;
  padding: 2px 6px;
  color: var(--ink-500);
  background: transparent;
  border: 1px solid var(--ink-100);
  border-radius: 2px;
  font-size: 11px;
}

.text-dismiss:hover {
  color: var(--thread-600);
  border-color: var(--thread-600);
}

.stage-wrap {
  display: grid;
  gap: 0;
}

.media-stage {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 100%;
  min-height: 260px;
  overflow: hidden;
  background: var(--ed-stage);
  border: 1px solid var(--ink-900);
  border-radius: 3px;
}

.media-stage--video,
.media-stage--image {
  padding: 8px;
}

.media-video {
  width: 100%;
  max-height: min(62vh, 560px);
  background: #000;
  border-radius: 2px;
  object-fit: contain;
}

.media-image {
  width: 100%;
  max-height: min(62vh, 560px);
  border-radius: 2px;
  object-fit: contain;
}

.media-stage--audio {
  min-height: 240px;
  padding: 22px 18px;
}

.audio-card {
  display: flex;
  width: min(440px, 100%);
  flex-direction: column;
  align-items: center;
  gap: 7px;
  padding: 20px 18px;
  color: var(--ink-900);
  text-align: center;
  background: linear-gradient(180deg, var(--paper-50), var(--paper-100));
  border: 1px solid rgba(35, 28, 22, 0.28);
  border-radius: 3px;
  box-shadow: var(--shadow-paper);
}

.audio-icon {
  display: grid;
  width: 46px;
  height: 46px;
  place-items: center;
  color: var(--paper-50);
  background: var(--thread-600);
  border-radius: 3px;
}

.audio-card strong {
  max-width: 100%;
  overflow: hidden;
  font-family: var(--font-display);
  font-size: 16px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.audio-meta {
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
}

.audio-player {
  width: 100%;
  margin-top: 8px;
  accent-color: var(--thread-600);
}

.preview-empty,
.render-stage {
  display: flex;
  min-height: 300px;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 32px 20px;
  text-align: center;
  background: rgba(252, 248, 238, 0.55);
  border: 1px dashed var(--ink-300);
  border-radius: 3px;
}

.empty-icon,
.render-icon {
  display: grid;
  width: 48px;
  height: 48px;
  place-items: center;
  color: var(--ink-700);
  background: var(--paper-200);
  border: 1px solid var(--ink-100);
  border-radius: 3px;
}

.preview-empty h3,
.render-stage h3 {
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 19px;
}

.preview-empty p,
.render-stage p {
  max-width: 360px;
  color: var(--ink-500);
  font-size: 12px;
  line-height: 1.7;
}

.render-lock {
  padding: 2px 7px;
  color: var(--ink-700);
  background: var(--note-yellow);
  border: 1px solid rgba(35, 28, 22, 0.18);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 10px;
}

.playback-error {
  margin-top: 10px;
  padding: 8px 10px;
  color: var(--danger);
  background: var(--paper-50);
  border: 1px solid rgba(166, 47, 37, 0.35);
  border-left: 3px solid var(--danger);
  border-radius: 2px;
  font-size: 12px;
}

.preview-foot {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 10px;
  margin-top: 12px;
  padding-top: 10px;
  color: var(--ink-500);
  border-top: 1px dashed var(--ink-100);
  font-family: var(--font-mono);
  font-size: 10px;
}

.foot-label {
  padding: 1px 5px;
  color: var(--paper-50);
  background: var(--ink-900);
  border-radius: 2px;
}

.foot-name {
  max-width: min(340px, 46vw);
  overflow: hidden;
  color: var(--ink-900);
  font-family: var(--font-body);
  font-size: 12px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.foot-hosted {
  margin-left: auto;
  color: var(--ink-300);
}

.analysis-head-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
}

.analysis-all-button {
  min-height: 30px;
}

.panel-state {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 8px;
  color: var(--ink-700);
  background: var(--paper-200);
  border: 1px solid rgba(35, 28, 22, 0.2);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 10px;
  font-weight: 700;
  white-space: nowrap;
}

.panel-state::before {
  width: 5px;
  height: 5px;
  background: currentColor;
  border-radius: 50%;
  content: "";
}

.panel-state--active {
  color: var(--ink-900);
  background: var(--note-yellow);
}

.panel-state--ready {
  color: var(--paper-50);
  background: var(--success);
  border-color: var(--success);
}

.panel-state--error {
  color: var(--paper-50);
  background: var(--danger);
  border-color: var(--danger);
}

.analysis-empty {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 18px 16px;
  background: rgba(252, 248, 238, 0.55);
  border: 1px dashed var(--ink-100);
  border-radius: 3px;
}

.analysis-icon {
  display: grid;
  width: 42px;
  height: 42px;
  flex: 0 0 auto;
  place-items: center;
  color: var(--ink-700);
  background: var(--paper-200);
  border-radius: 3px;
}

.analysis-empty h3 {
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 17px;
}

.analysis-empty p {
  margin-top: 2px;
  color: var(--ink-500);
  font-size: 12px;
}

.analysis-body {
  display: grid;
  gap: 14px;
}

.analysis-videos {
  display: grid;
  gap: 7px;
}

.analysis-video-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 10px;
  padding: 8px 10px;
  background: var(--paper-50);
  border: 1px solid rgba(35, 28, 22, 0.16);
  border-left: 3px solid transparent;
  border-radius: 3px;
  transition:
    border-color var(--dur-fast) var(--ease-paper),
    box-shadow var(--dur-fast) var(--ease-paper);
}

.analysis-video-row--active {
  border-color: rgba(35, 28, 22, 0.26);
  border-left-color: var(--thread-600);
  box-shadow: var(--shadow-paper-sm);
}

.analysis-video-main {
  display: flex;
  min-width: 0;
  flex: 1 1 220px;
  align-items: center;
  gap: 8px;
  padding: 2px 0;
  color: inherit;
  text-align: left;
  background: transparent;
  border: 0;
}

.media-badge {
  display: grid;
  min-width: 38px;
  height: 26px;
  flex: 0 0 auto;
  padding: 0 4px;
  place-items: center;
  color: var(--ink-700);
  background: var(--paper-200);
  border: 1px solid var(--ink-100);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.02em;
}

.media-copy {
  display: grid;
  gap: 1px;
  min-width: 0;
}

.media-copy strong {
  overflow: hidden;
  color: var(--ink-900);
  font-size: 12px;
  font-weight: 700;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.media-copy > span {
  overflow: hidden;
  color: var(--ink-500);
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.analysis-video-side {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 6px;
  margin-left: auto;
}

.analysis-video-side :deep(.el-button) {
  min-height: 28px;
  padding: 0 10px;
  margin-left: 0;
  font-size: 12px;
}

.run-status {
  padding: 1px 6px;
  color: var(--ink-700);
  background: var(--paper-200);
  border: 1px solid rgba(35, 28, 22, 0.14);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 9px;
  font-weight: 700;
  white-space: nowrap;
}

.run-status--active {
  color: var(--ink-900);
  background: var(--note-yellow);
}

.run-status--done {
  color: var(--paper-50);
  background: var(--success);
  border-color: var(--success);
}

.run-status--error {
  color: var(--paper-50);
  background: var(--danger);
  border-color: var(--danger);
}

.run-status--ready {
  color: var(--info);
  background: var(--note-sky);
}

.batch-result {
  padding: 10px 12px;
  background: var(--paper-50);
  border: 1px solid rgba(35, 28, 22, 0.22);
  border-left: 3px solid var(--warning);
  border-radius: 3px;
  box-shadow: var(--shadow-paper-sm);
}

.batch-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px 10px;
  color: var(--ink-900);
  font-size: 12px;
}

.batch-head strong {
  font-family: var(--font-display);
  font-size: 13px;
}

.batch-counts {
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
}

.batch-head .text-dismiss {
  margin-left: auto;
}

.batch-items {
  display: grid;
  gap: 3px;
  margin: 7px 0 0;
  padding: 7px 0 0;
  border-top: 1px dashed var(--ink-100);
  font-size: 11px;
  list-style: none;
}

.batch-items li {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 7px;
  min-width: 0;
}

.batch-action {
  flex: 0 0 auto;
  padding: 0 5px;
  color: var(--ink-700);
  background: var(--paper-200);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 9px;
  font-weight: 700;
}

.batch-item--failed .batch-action {
  color: var(--paper-50);
  background: var(--danger);
}

.batch-item--started .batch-action,
.batch-item--reindexed .batch-action {
  color: var(--paper-50);
  background: var(--success);
}

.batch-items strong {
  color: var(--ink-900);
  overflow-wrap: anywhere;
}

.batch-message {
  color: var(--ink-500);
  overflow-wrap: anywhere;
}

.analysis-detail {
  display: grid;
  gap: 12px;
}

.analysis-progress {
  padding: 10px 12px;
  background: var(--paper-50);
  border: 1px solid rgba(35, 28, 22, 0.18);
  border-radius: 3px;
}

.analysis-progress-head {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 6px;
  color: var(--ink-900);
  font-size: 12px;
  font-weight: 700;
}

.analysis-progress-head span:last-child {
  color: var(--thread-700);
  font-family: var(--font-mono);
}

.analysis-progress-meta {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 4px 10px;
  margin-top: 6px;
  color: var(--ink-500);
  font-size: 11px;
}

.analysis-alert {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 10px;
  padding: 10px 12px;
  background: var(--paper-50);
  border: 1px solid rgba(35, 28, 22, 0.2);
  border-left: 3px solid var(--warning);
  border-radius: 3px;
}

.analysis-alert--danger {
  border-left-color: var(--danger);
}

.analysis-alert strong {
  display: block;
  width: 100%;
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 14px;
}

.analysis-alert p {
  flex: 1 1 220px;
  color: var(--ink-700);
  font-size: 12px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}

.analysis-alert :deep(.el-button) {
  margin-left: auto;
}

.analysis-reused {
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
  overflow-wrap: anywhere;
}

.analysis-reused code {
  color: var(--ink-700);
}

.analysis-warnings {
  padding: 10px 12px;
  background: var(--paper-50);
  border: 1px solid rgba(35, 28, 22, 0.18);
  border-left: 3px solid var(--warning);
  border-radius: 3px;
}

.warning-label {
  display: inline-block;
  margin-bottom: 3px;
  color: var(--warning);
  font-family: var(--font-mono);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.05em;
}

.analysis-warnings ul {
  display: grid;
  gap: 3px;
  margin: 0;
  padding-left: 16px;
  color: var(--ink-700);
  font-size: 12px;
  line-height: 1.65;
}

.analysis-tools {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.analysis-tools :deep(.el-button) {
  margin-left: 0;
}

.analysis-tool-hint {
  color: var(--ink-500);
  font-size: 11px;
}

.overall-card {
  position: relative;
  display: grid;
  gap: 8px;
  padding: 14px 16px;
  background: var(--paper-50);
  border: 1px solid rgba(35, 28, 22, 0.22);
  border-radius: 3px;
  box-shadow: var(--shadow-paper-sm);
}

.overall-card::before {
  position: absolute;
  top: -1px;
  right: 14px;
  left: 14px;
  height: 2px;
  background: var(--thread-600);
  border-radius: 0 0 2px 2px;
  content: "";
  opacity: 0.85;
}

.overall-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 5px 10px;
}

.overall-label {
  color: var(--thread-700);
  font-family: var(--font-mono);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.08em;
}

.overall-stats {
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
}

.overall-card h3 {
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 20px;
  line-height: 1.3;
  overflow-wrap: anywhere;
}

.overall-one-line {
  color: var(--ink-700);
  font-size: 13px;
  line-height: 1.65;
}

.overall-summary {
  color: var(--ink-700);
  font-size: 12.5px;
  line-height: 1.75;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

.overall-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.tag {
  padding: 1px 6px;
  color: var(--ink-700);
  background: var(--paper-200);
  border: 1px solid rgba(35, 28, 22, 0.14);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 10px;
  line-height: 1.7;
}

.tag--accent {
  color: var(--thread-700);
  background: var(--thread-100);
  border-color: rgba(182, 58, 46, 0.32);
}

.overall-keywords {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
  color: var(--ink-500);
  font-size: 11px;
}

.overall-entities {
  display: grid;
  gap: 5px;
  margin: 2px 0 0;
  padding-top: 8px;
  border-top: 1px dashed var(--ink-100);
}

.overall-entities div {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 8px;
}

.overall-entities dt {
  flex: 0 0 auto;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
}

.overall-entities dd {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 6px;
  margin: 0;
  color: var(--ink-700);
  font-size: 11px;
}

.overall-entities dd span {
  padding: 1px 5px;
  background: var(--paper-100);
  border: 1px solid var(--ink-100);
  border-radius: 2px;
}

.scene-list-head {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 10px;
  padding-top: 2px;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
  letter-spacing: 0.04em;
}

.scene-list {
  display: grid;
  gap: 6px;
}

.scene-item {
  display: grid;
  grid-template-columns: 24px 92px minmax(0, 1fr) auto;
  gap: 10px;
  align-items: start;
  width: 100%;
  padding: 10px 11px;
  color: var(--ink-900);
  text-align: left;
  background: var(--paper-50);
  border: 1px solid rgba(35, 28, 22, 0.16);
  border-radius: 3px;
  transition:
    border-color var(--dur-fast) var(--ease-paper),
    box-shadow var(--dur-fast) var(--ease-paper),
    transform var(--dur-fast) var(--ease-paper);
}

.scene-item:hover,
.scene-item:focus-visible {
  border-color: var(--thread-600);
  box-shadow: var(--shadow-paper-sm);
  transform: translateY(-1px);
}

.scene-index {
  display: grid;
  width: 22px;
  height: 22px;
  place-items: center;
  color: var(--paper-50);
  background: var(--ink-900);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 9px;
  font-weight: 700;
}

.scene-time {
  color: var(--thread-700);
  font-family: var(--font-mono);
  font-size: 10px;
  line-height: 1.9;
  white-space: nowrap;
}

.scene-copy {
  display: grid;
  gap: 4px;
  min-width: 0;
}

.scene-copy strong {
  color: var(--ink-900);
  font-size: 13px;
  font-weight: 600;
  line-height: 1.55;
  overflow-wrap: anywhere;
}

.scene-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.scene-seek {
  align-self: center;
  color: var(--thread-600);
  font-family: var(--font-mono);
  font-size: 10px;
  font-weight: 700;
  white-space: nowrap;
}

.analysis-placeholder {
  padding: 14px;
  color: var(--ink-500);
  background: rgba(252, 248, 238, 0.55);
  border: 1px dashed var(--ink-100);
  border-radius: 3px;
  font-size: 12px;
  line-height: 1.7;
}

.analysis-placeholder--missing {
  display: grid;
  gap: 4px;
  justify-items: start;
}

.analysis-placeholder--missing strong {
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 14px;
}

.analysis-placeholder--missing p {
  color: var(--ink-500);
}

.analysis-foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 8px;
  margin-top: 16px;
  padding-top: 12px;
  color: var(--ink-500);
  border-top: 1px dashed var(--ink-100);
  font-size: 11px;
}

.analysis-edit-link {
  margin-left: auto;
}

.info-list {
  display: grid;
  gap: 0;
  margin: 0;
}

.info-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 0;
  border-bottom: 1px dashed var(--ink-100);
}

.info-row dt {
  flex: 0 0 auto;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
  line-height: 1.9;
}

.info-row dd {
  min-width: 0;
  margin: 0;
  color: var(--ink-900);
  font-size: 12px;
  text-align: right;
  overflow-wrap: anywhere;
}

.id-cell {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
  min-width: 0;
}

.id-cell code {
  color: var(--ink-700);
  font-family: var(--font-mono);
  font-size: 10px;
  text-align: right;
  overflow-wrap: anywhere;
}

.copy-id {
  display: grid;
  width: 28px;
  height: 28px;
  flex: 0 0 auto;
  padding: 0;
  place-items: center;
  color: var(--ink-700);
  background: var(--paper-50);
  border: 1px solid var(--ink-100);
  border-radius: 2px;
}

.copy-id:hover {
  color: var(--paper-50);
  background: var(--ink-900);
  border-color: var(--ink-900);
}

.media-block {
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px solid var(--ink-100);
}

.media-head {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 7px;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
}

.media-list {
  display: grid;
  gap: 5px;
}

.media-item-row {
  display: flex;
  align-items: stretch;
  gap: 4px;
  min-width: 0;
}

.media-item {
  display: flex;
  min-width: 0;
  flex: 1 1 auto;
  align-items: center;
  gap: 7px;
  padding: 6px 7px;
  color: var(--ink-900);
  text-align: left;
  background: var(--paper-50);
  border: 1px solid rgba(35, 28, 22, 0.15);
  border-left: 3px solid transparent;
  border-radius: 3px;
}

.media-item:hover {
  border-color: var(--ink-300);
}

.media-item--active {
  border-color: rgba(35, 28, 22, 0.25);
  border-left-color: var(--thread-600);
  box-shadow: var(--shadow-paper-sm);
}

.media-live {
  margin-left: auto;
  color: var(--thread-600);
  font-family: var(--font-mono);
  font-size: 9px;
  font-weight: 700;
  white-space: nowrap;
}

.media-film {
  flex: 0 0 auto;
  margin-left: auto;
  color: var(--ink-300);
}

.media-delete {
  display: grid;
  width: 30px;
  flex: 0 0 auto;
  place-items: center;
  padding: 0;
  color: var(--ink-500);
  background: var(--paper-50);
  border: 1px solid var(--ink-100);
  border-radius: 3px;
}

.media-delete:hover {
  color: var(--paper-50);
  background: var(--danger);
  border-color: var(--danger);
}

.media-empty {
  padding: 10px;
  color: var(--ink-500);
  text-align: center;
  background: rgba(252, 248, 238, 0.55);
  border: 1px dashed var(--ink-100);
  border-radius: 3px;
  font-size: 11px;
}

.info-foot {
  margin-top: 12px;
  padding-top: 10px;
  color: var(--ink-300);
  border-top: 1px dashed var(--ink-100);
  font-size: 10px;
  line-height: 1.6;
}

.pipeline {
  display: grid;
  gap: 0;
}

.pipeline-step {
  display: grid;
  grid-template-columns: 26px minmax(0, 1fr);
  gap: 10px;
}

.step-rail {
  display: flex;
  flex-direction: column;
  align-items: center;
}

.step-dot {
  display: grid;
  width: 22px;
  height: 22px;
  place-items: center;
  color: var(--ink-500);
  background: var(--paper-200);
  border: 1px solid var(--ink-100);
  border-radius: 50%;
  font-family: var(--font-mono);
  font-size: 9px;
  font-weight: 700;
}

.step-line {
  width: 1px;
  min-height: 18px;
  flex: 1 1 auto;
  margin: 4px 0;
  background: repeating-linear-gradient(
    to bottom,
    var(--ink-100) 0 4px,
    transparent 4px 8px
  );
}

.pipeline-step--done .step-dot {
  color: var(--paper-50);
  background: var(--success);
  border-color: var(--success);
}

.pipeline-step--current .step-dot {
  color: var(--ink-900);
  background: var(--note-yellow);
  border-color: rgba(35, 28, 22, 0.35);
  box-shadow: 0 0 0 3px rgba(235, 203, 112, 0.28);
}

.step-copy {
  min-width: 0;
  padding-bottom: 14px;
}

.pipeline-step:last-child .step-copy {
  padding-bottom: 0;
}

.step-title {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.step-title h3 {
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 14px;
  line-height: 1.4;
}

.pipeline-step--idle .step-title h3 {
  color: var(--ink-500);
}

.step-tag {
  padding: 0 5px;
  color: var(--ink-500);
  background: var(--paper-200);
  border: 1px solid var(--ink-100);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 9px;
}

.step-copy p {
  margin-top: 2px;
  color: var(--ink-500);
  font-size: 11px;
  line-height: 1.55;
}

.pipeline-note {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin-top: 14px;
  padding: 9px 10px;
  color: var(--ink-700);
  background: var(--paper-50);
  border: 1px dashed var(--ink-300);
  border-radius: 3px;
  font-size: 11px;
  line-height: 1.6;
}

.pipeline-note .el-icon {
  flex: 0 0 auto;
  margin-top: 2px;
  color: var(--thread-600);
}

.discovery-board {
  display: grid;
  grid-template-columns: minmax(0, 1.05fr) minmax(0, 0.95fr);
  gap: 20px;
  align-items: start;
  margin-top: 20px;
}

@media (max-width: 980px) {
  .discovery-board {
    grid-template-columns: 1fr;
    gap: 16px;
  }
}

.detail-footer {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 4px 16px;
  margin-top: 26px;
  padding-top: 14px;
  color: rgba(35, 28, 22, 0.72);
  border-top: 1px dashed rgba(35, 28, 22, 0.35);
  font-family: var(--font-mono);
  font-size: 10px;
}

.detail-footer span:first-child {
  font-weight: 700;
  letter-spacing: 0.08em;
}

.error-state {
  width: min(560px, 100%);
  margin: 8vh auto 0;
  padding: 30px 26px;
  text-align: center;
  background: linear-gradient(180deg, var(--paper-50), var(--paper-100));
  border: 1px solid rgba(35, 28, 22, 0.28);
  border-radius: 4px;
  box-shadow: var(--shadow-paper);
}

.error-code {
  display: inline-block;
  padding: 2px 7px;
  color: var(--thread-700);
  background: var(--thread-100);
  border: 1px solid rgba(182, 58, 46, 0.3);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.06em;
}

.error-state h1 {
  margin-top: 10px;
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 30px;
}

.error-state p {
  max-width: 430px;
  margin: 8px auto 0;
  color: var(--ink-500);
  font-size: 12px;
  line-height: 1.7;
}

.error-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 8px;
  margin-top: 18px;
}

.error-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

.detail-skeleton {
  display: grid;
  gap: 14px;
}

.skeleton-block {
  display: block;
  background: linear-gradient(
    90deg,
    rgba(252, 248, 238, 0.45),
    rgba(252, 248, 238, 0.72),
    rgba(252, 248, 238, 0.45)
  );
  background-size: 200% 100%;
  border: 1px solid rgba(35, 28, 22, 0.12);
  border-radius: 4px;
  animation: skeleton-pulse 1.4s ease-in-out infinite;
}

.skeleton-back {
  width: 120px;
  height: 30px;
}

.skeleton-hero {
  height: 140px;
}

.skeleton-preview {
  min-height: 420px;
}

.skeleton-panel {
  min-height: 220px;
}

.skeleton-side {
  min-height: 260px;
}

.skeleton-side--short {
  min-height: 180px;
}

@keyframes skeleton-pulse {
  0%,
  100% {
    opacity: 0.7;
  }
  50% {
    opacity: 1;
  }
}

@media (max-width: 1120px) {
  .detail-grid {
    grid-template-columns: minmax(0, 1fr) 300px;
    gap: 16px;
  }

  .project-hero .hero-main {
    flex-direction: column;
    align-items: flex-start;
    gap: 14px;
  }

  .hero-actions {
    max-width: none;
    justify-content: flex-start;
  }
}

@media (max-width: 980px) {
  .detail-grid {
    grid-template-columns: 1fr;
  }

  .side-column {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    align-items: start;
  }
}

@media (max-width: 767px) {
  .detail-shell {
    padding: 12px 12px 36px;
  }

  .project-hero {
    padding: 18px 14px 14px;
  }

  .hero-actions {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    width: 100%;
    gap: 8px;
  }

  .hero-actions > * {
    width: 100%;
    min-width: 0;
  }

  .upload-action,
  .upload-action :deep(.el-upload) {
    display: block;
    width: 100%;
  }

  .hero-actions :deep(.el-button) {
    width: 100%;
    min-height: 44px;
    margin-left: 0;
  }

  .preview-panel,
  .analysis-panel,
  .info-panel,
  .pipeline-panel {
    padding: 15px 14px 17px;
  }

  .preview-head {
    align-items: flex-start;
    flex-direction: column;
  }

  .preview-tools {
    width: 100%;
    justify-content: space-between;
  }

  .source-select {
    width: min(210px, 70%);
  }

  .preview-tab {
    min-height: 44px;
  }

  .media-stage {
    min-height: 210px;
  }

  .media-stage--video,
  .media-stage--image {
    padding: 5px;
  }

  .preview-empty,
  .render-stage {
    min-height: 240px;
    padding: 26px 16px;
  }

  .foot-hosted {
    display: none;
  }

  .foot-name {
    max-width: 58vw;
  }

  .analysis-panel .panel-head {
    flex-direction: column;
    gap: 10px;
  }

  .analysis-head-actions {
    width: 100%;
    justify-content: space-between;
  }

  .analysis-video-row {
    flex-direction: column;
    align-items: stretch;
    gap: 7px;
    padding: 9px 10px;
  }

  .analysis-video-main {
    min-height: 44px;
    flex: 1 1 auto;
  }

  .analysis-video-side {
    width: 100%;
    justify-content: space-between;
    margin-left: 0;
  }

  .analysis-video-side :deep(.el-button) {
    min-height: 44px;
  }

  .scene-item {
    grid-template-columns: 24px minmax(0, 1fr) auto;
    grid-template-areas:
      "idx time seek"
      "copy copy copy";
    gap: 5px 8px;
    padding: 10px;
  }

  .scene-index {
    grid-area: idx;
  }

  .scene-time {
    grid-area: time;
  }

  .scene-seek {
    grid-area: seek;
  }

  .scene-copy {
    grid-area: copy;
  }

  .side-column {
    grid-template-columns: 1fr;
  }

  .info-row {
    gap: 8px;
  }

  .copy-id,
  .media-delete {
    width: 44px;
    min-width: 44px;
    min-height: 44px;
    height: auto;
  }

  .media-item {
    min-height: 44px;
  }

  .detail-footer {
    flex-direction: column;
  }

  .detail-view :deep(.el-button) {
    min-height: 44px;
  }

  .detail-view :deep(.el-button + .el-button) {
    margin-left: 0;
  }

  .detail-view :deep(.el-select__wrapper),
  .detail-view :deep(.el-input__wrapper) {
    min-height: 44px;
  }

  .error-state {
    padding: 24px 16px;
  }

  .error-actions {
    flex-direction: column;
    align-items: stretch;
  }

  .error-actions :deep(.el-button) {
    width: 100%;
  }
}
</style>

<style scoped>
/* ===== 轻色项目工作台：一屏并排呈现预览、分析与项目侧栏 ===== */

.detail-view {
  position: relative;
  isolation: isolate;
  height: calc(100dvh - var(--topbar-h));
  min-height: 640px;
  overflow: hidden;
  color: var(--ink-900);
  background-color: #eadbc2;
  background-image:
    radial-gradient(circle at 12% 0%, rgba(255, 250, 236, 0.72), transparent 37%),
    radial-gradient(circle at 94% 92%, rgba(190, 143, 95, 0.19), transparent 43%),
    var(--grain);
  background-size: auto, auto, 176px 176px;
}

.studio-shell {
  display: flex;
  width: 100%;
  max-width: none;
  height: 100%;
  min-height: 0;
  flex-direction: column;
  gap: 12px;
  margin: 0;
  padding: 14px 20px 16px;
}

/* ---------- 紧凑项目栏 ---------- */

.project-bar {
  display: grid;
  min-width: 0;
  flex: 0 0 auto;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: center;
  gap: 14px;
  padding: 11px 14px 11px 12px;
  background:
    radial-gradient(90% 110% at 100% 0%, rgba(235, 203, 112, 0.16), transparent 48%),
    linear-gradient(180deg, #fffaf0, #f8f0e2);
  border: 1px solid rgba(49, 35, 22, 0.23);
  border-radius: 10px;
  box-shadow:
    0 1px 0 rgba(255, 255, 255, 0.8) inset,
    0 3px 6px rgba(35, 28, 22, 0.08),
    0 18px 32px -26px rgba(48, 29, 12, 0.62);
}

.project-bar__copy {
  display: grid;
  min-width: 0;
  gap: 5px;
}

.title-row {
  display: flex;
  min-width: 0;
  align-items: center;
  flex-wrap: nowrap;
  gap: 9px;
}

.project-code {
  display: inline-flex;
  min-height: 23px;
  flex: 0 0 auto;
  align-items: center;
  gap: 6px;
  padding: 2px 7px;
  color: var(--ink-500);
  background: rgba(234, 220, 195, 0.46);
  border: 1px solid rgba(35, 28, 22, 0.13);
  border-radius: 4px;
  font-family: var(--font-mono);
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.07em;
  line-height: 1.2;
  white-space: nowrap;
}

.project-code i {
  width: 5px;
  height: 5px;
  background: var(--thread-600);
  border-radius: 50%;
}

.title-row h1 {
  min-width: 0;
  overflow: hidden;
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: clamp(27px, 2.5vw, 34px);
  font-weight: 700;
  letter-spacing: -0.03em;
  line-height: 1.08;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.title-row :deep(.status-pill) {
  flex: 0 0 auto;
  padding: 3px 9px;
  border-radius: 999px;
  font-size: 10px;
  box-shadow: none;
}

.project-bar__sub {
  display: flex;
  min-width: 0;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px 11px;
}

.status-hint {
  min-width: 0;
  margin: 0;
  overflow: hidden;
  color: var(--ink-500);
  font-family: var(--font-body);
  font-size: 11.5px;
  line-height: 1.45;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.hero-meta {
  display: flex;
  flex: 0 1 auto;
  flex-wrap: wrap;
  gap: 4px 5px;
  margin: 0;
  color: var(--ink-700);
  font-family: var(--font-mono);
  font-size: 9px;
}

.hero-meta > span:not(.meta-divider) {
  display: inline-flex;
  min-height: 21px;
  align-items: center;
  padding: 2px 7px;
  background: rgba(234, 220, 195, 0.42);
  border: 1px solid rgba(35, 28, 22, 0.1);
  border-radius: 999px;
  line-height: 1.2;
  white-space: nowrap;
}

.hero-actions {
  display: flex;
  max-width: none;
  flex: 0 0 auto;
  flex-wrap: nowrap;
  align-items: center;
  justify-content: flex-end;
  gap: 7px;
}

.hero-actions :deep(.el-button) {
  min-height: 40px;
  padding: 0 13px;
  border-radius: 6px;
  font-size: 12px;
  font-weight: 700;
  transition:
    transform var(--dur-fast),
    background-color var(--dur-fast),
    border-color var(--dur-fast),
    box-shadow var(--dur-fast);
}

.hero-actions :deep(.el-button:hover:not(.is-disabled)) {
  transform: translateY(-1px);
}

.hero-actions :deep(.editor-button.el-button) {
  min-height: 46px;
  padding: 0 17px;
  color: #fffaf0;
  background: var(--thread-600);
  border-color: var(--thread-700);
  box-shadow:
    0 1px 0 rgba(255, 255, 255, 0.2) inset,
    0 3px 0 rgba(107, 37, 27, 0.2);
  font-size: 13.5px;
  font-weight: 800;
}

.hero-actions :deep(.editor-button.el-button:hover:not(.is-disabled)) {
  background: var(--thread-700);
}

.hero-actions :deep(.editor-button .el-icon) {
  color: #ffe5a5;
  font-size: 16px;
}

.hero-actions :deep(.upload-action .el-button) {
  --el-button-bg-color: rgba(252, 248, 238, 0.86);
  --el-button-border-color: rgba(35, 28, 22, 0.25);
  --el-button-text-color: var(--ink-900);
  --el-button-hover-bg-color: #fffdf7;
  --el-button-hover-border-color: rgba(35, 28, 22, 0.46);
  --el-button-hover-text-color: var(--ink-900);
}

.hero-actions :deep(.delete-project-button.el-button) {
  --el-button-bg-color: transparent;
  --el-button-border-color: rgba(166, 47, 37, 0.2);
  --el-button-text-color: var(--danger);
  --el-button-hover-bg-color: var(--thread-100);
  --el-button-hover-border-color: rgba(166, 47, 37, 0.32);
  --el-button-hover-text-color: var(--thread-700);
}

.upload-action {
  display: inline-flex;
}

/* ---------- 三栏工作区 ---------- */

.studio-grid {
  display: grid;
  min-width: 0;
  min-height: 0;
  flex: 1 1 auto;
  grid-template-columns: minmax(0, 1.45fr) minmax(340px, 1fr) minmax(286px, 0.72fr);
  align-items: stretch;
  gap: 14px;
}

.preview-panel,
.analysis-panel,
.inspector-panel {
  min-width: 0;
  min-height: 0;
  height: 100%;
}

/* ---------- 预览监视器 ---------- */

.preview-panel {
  display: flex;
  padding: 0;
  overflow: hidden;
  flex-direction: column;
  color: var(--ink-900);
  background: linear-gradient(180deg, #fffaf0, #f8f0e2);
  border: 1px solid rgba(49, 35, 22, 0.23);
  border-radius: 10px;
  box-shadow:
    0 1px 0 rgba(255, 255, 255, 0.8) inset,
    0 3px 6px rgba(35, 28, 22, 0.08),
    0 18px 30px -25px rgba(48, 29, 12, 0.6);
}

.preview-head {
  flex: 0 0 auto;
  align-items: center;
  gap: 10px;
  margin: 0;
  padding: 10px 12px;
  background: rgba(246, 238, 221, 0.78);
  border-bottom: 1px solid rgba(35, 28, 22, 0.11);
}

.preview-tabs {
  flex-wrap: nowrap;
  gap: 3px;
  padding: 3px;
  background: rgba(35, 28, 22, 0.055);
  border: 1px solid rgba(35, 28, 22, 0.08);
  border-radius: 7px;
}

.preview-tab {
  min-height: 32px;
  padding: 0 12px;
  color: var(--ink-500);
  background: transparent;
  border: 0;
  border-radius: 5px;
  font-size: 12px;
  font-weight: 600;
}

.preview-tab:hover {
  color: var(--ink-900);
  background: rgba(255, 253, 247, 0.55);
}

.preview-tab--active {
  color: var(--ink-900);
  background: var(--note-yellow);
  border-color: transparent;
  box-shadow:
    0 1px 0 rgba(255, 255, 255, 0.5) inset,
    0 1px 2px rgba(48, 29, 12, 0.16);
  font-weight: 700;
}

.tab-lock {
  color: var(--ink-500);
  background: rgba(252, 248, 238, 0.55);
  border-color: rgba(35, 28, 22, 0.1);
  border-radius: 3px;
}

.preview-tab--active .tab-lock {
  color: var(--ink-700);
  background: rgba(35, 28, 22, 0.09);
  border-color: rgba(35, 28, 22, 0.1);
}

.source-count {
  color: var(--ink-500);
}

.source-select {
  width: 180px;
}

.source-select :deep(.el-select__wrapper) {
  min-height: 32px;
  background: rgba(252, 248, 238, 0.84);
  border-radius: 5px;
  box-shadow: 0 0 0 1px rgba(35, 28, 22, 0.14) inset;
}

.upload-strip {
  flex: 0 0 auto;
  margin: 10px 12px 0;
  color: var(--ink-700);
  background: #fbf1d4;
  border-color: rgba(165, 102, 20, 0.28);
  border-radius: 6px;
}

.upload-strip-copy {
  color: var(--ink-700);
}

.upload-percent {
  color: var(--warning);
}

.upload-errors {
  flex: 0 0 auto;
  margin: 10px 12px 0;
}

.stage-wrap {
  position: relative;
  display: flex;
  min-height: 0;
  flex: 1 1 auto;
  padding: 9px;
  background: #eee4d2;
}

.media-stage {
  width: 100%;
  height: 100%;
  min-height: 0;
  flex: 1 1 auto;
  background: #413830;
  border: 1px solid rgba(49, 35, 22, 0.18);
  border-radius: 6px;
}

.media-stage--video,
.media-stage--image {
  padding: 0;
}

.media-video,
.media-image {
  display: block;
  width: 100%;
  height: 100%;
  max-height: none;
  background: #352d27;
  border-radius: 5px;
  object-fit: contain;
}

.media-stage--audio {
  min-height: 0;
  padding: 24px 18px;
  background:
    radial-gradient(80% 120% at 26% 10%, rgba(235, 203, 112, 0.3), transparent 55%),
    #f4ead8;
}

.audio-card {
  border-radius: 7px;
}

.audio-icon {
  color: var(--paper-50);
  background: var(--thread-600);
  border-radius: 6px;
}

.preview-empty,
.render-stage {
  min-height: 0;
  flex: 1 1 auto;
  margin: 0;
  gap: 8px;
  color: var(--ink-900);
  background: rgba(252, 248, 238, 0.62);
  border: 1px dashed var(--ink-300);
  border-radius: 6px;
}

.empty-icon,
.render-icon {
  color: var(--ink-900);
  background: var(--note-yellow);
  border: 0;
  border-radius: 50%;
}

.preview-empty h3,
.render-stage h3 {
  color: var(--ink-900);
}

.preview-empty p,
.render-stage p {
  color: var(--ink-500);
}

.render-lock {
  color: var(--ink-700);
  background: var(--note-sage);
  border: 0;
  border-radius: 999px;
}

.playback-error {
  position: absolute;
  right: 18px;
  bottom: 17px;
  left: 18px;
  z-index: 2;
  margin: 0;
  padding: 9px 11px;
  color: var(--danger);
  background: rgba(253, 242, 238, 0.96);
  border: 1px solid rgba(166, 47, 37, 0.3);
  border-left: 3px solid var(--danger);
  border-radius: 5px;
  box-shadow: 0 8px 20px -14px rgba(48, 29, 12, 0.58);
}

.preview-foot {
  flex: 0 0 auto;
  margin: 0;
  padding: 10px 14px;
  color: var(--ink-500);
  background: rgba(252, 248, 238, 0.66);
  border-top: 1px dashed rgba(35, 28, 22, 0.16);
}

.foot-label {
  color: var(--ink-900);
  background: var(--note-sage);
  border-radius: 3px;
  font-weight: 700;
}

.foot-name {
  color: var(--ink-900);
}

.foot-hosted {
  color: var(--ink-300);
}

/* ---------- 中间：可独立滚动的分析栏 ---------- */

.analysis-panel {
  display: flex;
  padding: 17px 17px 14px;
  overflow: hidden;
  flex-direction: column;
  color: var(--ink-900);
  background:
    radial-gradient(95% 80% at 100% 0%, rgba(255, 255, 255, 0.72), transparent 50%),
    linear-gradient(180deg, #fffaf0, #f7eedf);
  border: 1px solid rgba(49, 35, 22, 0.23);
  border-radius: 10px;
  box-shadow:
    0 1px 0 rgba(255, 255, 255, 0.8) inset,
    0 3px 6px rgba(35, 28, 22, 0.08),
    0 18px 30px -25px rgba(48, 29, 12, 0.6);
}

.analysis-panel .panel-head {
  flex: 0 0 auto;
  align-items: center;
  margin-bottom: 12px;
  padding-bottom: 11px;
  border-bottom: 1px dashed rgba(35, 28, 22, 0.18);
}

.panel-head h2 {
  color: var(--ink-900);
  font-size: 22px;
  letter-spacing: -0.02em;
}

.panel-sub {
  margin-top: 2px;
  color: var(--ink-500);
  font-size: 11px;
}

.analysis-head-actions {
  gap: 6px;
}

.analysis-all-button.el-button {
  --el-button-bg-color: #fbf1d4;
  --el-button-border-color: rgba(165, 102, 20, 0.27);
  --el-button-text-color: var(--ink-900);
  --el-button-hover-bg-color: var(--note-yellow);
  --el-button-hover-border-color: rgba(35, 28, 22, 0.28);
  --el-button-hover-text-color: var(--ink-900);
  --el-button-disabled-bg-color: var(--paper-100);
  --el-button-disabled-border-color: var(--paper-200);
  --el-button-disabled-text-color: var(--ink-300);
  min-height: 32px;
  padding: 0 11px;
  border-radius: 5px;
  font-size: 11.5px;
  font-weight: 700;
}

.panel-state {
  min-height: 24px;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 9.5px;
}

.analysis-body {
  display: flex;
  min-height: 0;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 12px;
  padding-right: 5px;
  overflow-y: auto;
  overscroll-behavior: contain;
}

.analysis-body > * {
  flex: 0 0 auto;
}

.analysis-videos {
  gap: 7px;
}

.analysis-video-row {
  padding: 8px 9px;
  background: rgba(252, 248, 238, 0.72);
  border-color: rgba(35, 28, 22, 0.13);
  border-radius: 6px;
}

.analysis-video-row--active {
  background: #fffdf8;
  border-color: rgba(35, 28, 22, 0.21);
  border-left-color: var(--thread-600);
  box-shadow: 0 6px 15px -13px rgba(48, 29, 12, 0.6);
}

.analysis-video-side :deep(.el-button) {
  min-height: 29px;
  border-radius: 4px;
  font-size: 11px;
}

.overall-card {
  gap: 8px;
  padding: 15px 15px 14px;
  background: var(--paper-50);
  border-color: rgba(35, 28, 22, 0.19);
  border-radius: 7px;
  box-shadow:
    0 1px 0 rgba(255, 255, 255, 0.72) inset,
    0 9px 18px -17px rgba(48, 29, 12, 0.62);
}

.overall-card::before {
  top: 0;
  right: 15px;
  left: 15px;
  height: 3px;
  border-radius: 0 0 3px 3px;
}

.overall-head {
  gap: 4px 8px;
}

.overall-card h3 {
  font-size: 20px;
  letter-spacing: -0.015em;
}

.overall-one-line {
  font-size: 12.5px;
  line-height: 1.68;
}

.overall-summary {
  font-size: 12px;
  line-height: 1.72;
}

.overall-keywords {
  gap: 4px 8px;
  font-size: 10.5px;
}

.scene-list-head {
  padding-top: 1px;
}

.scene-list {
  gap: 6px;
}

.scene-item {
  grid-template-columns: 23px 82px minmax(0, 1fr) auto;
  gap: 8px;
  padding: 10px 10px;
  background: rgba(252, 248, 238, 0.78);
  border-color: rgba(35, 28, 22, 0.14);
  border-radius: 6px;
}

.scene-item:hover,
.scene-item:focus-visible {
  background: var(--paper-50);
  border-color: rgba(182, 58, 46, 0.46);
  box-shadow: 0 9px 18px -16px rgba(48, 29, 12, 0.66);
  transform: translateX(2px);
}

.scene-index {
  width: 21px;
  height: 21px;
  color: var(--ink-900);
  background: var(--note-yellow);
  border: 1px solid rgba(35, 28, 22, 0.2);
  border-radius: 4px;
}

.scene-time {
  font-size: 9.5px;
}

.scene-copy strong {
  font-size: 12px;
}

.analysis-foot {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
  margin-top: 11px;
  padding-top: 10px;
  color: var(--ink-500);
  border-top: 1px dashed rgba(35, 28, 22, 0.16);
  font-size: 10.5px;
}

.analysis-foot > .el-icon {
  color: var(--warning);
}

.analysis-edit-link {
  margin-left: auto;
}

.analysis-tools :deep(.el-button) {
  border-radius: 4px;
  font-size: 11px;
}

.analysis-placeholder {
  border-radius: 6px;
}

/* ---------- 右侧：带页签的项目侧栏 ---------- */

.inspector-panel {
  display: flex;
  overflow: hidden;
  flex-direction: column;
  background:
    radial-gradient(95% 80% at 100% 0%, rgba(255, 255, 255, 0.68), transparent 50%),
    linear-gradient(180deg, #fffaf0, #f7eedf);
  border: 1px solid rgba(49, 35, 22, 0.23);
  border-radius: 10px;
  box-shadow:
    0 1px 0 rgba(255, 255, 255, 0.8) inset,
    0 3px 6px rgba(35, 28, 22, 0.08),
    0 18px 30px -25px rgba(48, 29, 12, 0.6);
}

.inspector-tabs {
  display: grid;
  flex: 0 0 auto;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 3px;
  padding: 6px;
  background: rgba(234, 220, 195, 0.5);
  border-bottom: 1px solid rgba(35, 28, 22, 0.12);
}

.inspector-tab {
  display: inline-flex;
  min-width: 0;
  min-height: 36px;
  align-items: center;
  justify-content: center;
  gap: 5px;
  padding: 0 6px;
  color: var(--ink-500);
  background: transparent;
  border: 1px solid transparent;
  border-radius: 6px;
  font-size: 11px;
  font-weight: 600;
  white-space: nowrap;
  transition:
    color var(--dur-fast),
    background-color var(--dur-fast),
    border-color var(--dur-fast),
    box-shadow var(--dur-fast);
}

.inspector-tab:hover {
  color: var(--ink-900);
  background: rgba(252, 248, 238, 0.62);
}

.inspector-tab--active {
  color: var(--ink-900);
  background: var(--paper-50);
  border-color: rgba(35, 28, 22, 0.16);
  box-shadow: 0 3px 8px -6px rgba(48, 29, 12, 0.52);
  font-weight: 700;
}

.inspector-tab--active .el-icon {
  color: var(--thread-600);
}

.inspector-tab .el-icon {
  flex: 0 0 auto;
  font-size: 13px;
}

.inspector-body {
  min-height: 0;
  flex: 1 1 auto;
  position: relative;
}

.inspector-overview,
.inspector-tool {
  position: absolute;
  inset: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
}

.inspector-overview {
  padding: 15px 15px 18px;
}

.inspector-tool {
  padding: 0;
}

.inspector-overview .info-panel,
.inspector-overview .pipeline-panel {
  padding: 0;
  color: var(--ink-900);
  background: transparent;
  border: 0;
  border-radius: 0;
  box-shadow: none;
}

.inspector-overview .info-panel .panel-head,
.inspector-overview .pipeline-panel .panel-head {
  align-items: center;
  margin-bottom: 11px;
  padding-bottom: 9px;
  border-bottom: 1px dashed rgba(35, 28, 22, 0.18);
}

.inspector-overview .panel-head h2 {
  font-size: 19px;
}

.inspector-overview .pipeline-panel {
  margin-top: 15px;
  padding-top: 15px;
  border-top: 1px solid rgba(35, 28, 22, 0.11);
}

.inspector-overview--workflow .pipeline-panel {
  margin-top: 0;
  padding-top: 0;
  border-top: 0;
}

.info-list {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 7px;
  margin: 0;
}

.info-row {
  display: flex;
  min-width: 0;
  min-height: 58px;
  flex-direction: column;
  align-items: flex-start;
  justify-content: flex-start;
  gap: 4px;
  padding: 9px 10px;
  background: rgba(234, 220, 195, 0.3);
  border: 1px solid rgba(35, 28, 22, 0.1);
  border-radius: 6px;
}

.info-row:nth-child(3) {
  min-height: 0;
  grid-column: 1 / -1;
}

.info-row dt {
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 9px;
  letter-spacing: 0.035em;
  line-height: 1.4;
}

.info-row dd {
  color: var(--ink-900);
  font-size: 11.5px;
  font-weight: 600;
  line-height: 1.45;
  text-align: left;
}

.id-cell {
  display: flex;
  width: 100%;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding-top: 1px;
}

.id-cell code {
  color: var(--ink-700);
  font-family: var(--font-mono);
  font-size: 10px;
  font-weight: 500;
  overflow-wrap: anywhere;
}

.copy-id {
  width: 29px;
  height: 29px;
  background: var(--paper-50);
  border-color: rgba(35, 28, 22, 0.15);
  border-radius: 4px;
}

.copy-id:hover {
  color: var(--paper-50);
  background: var(--thread-600);
  border-color: var(--thread-600);
}

.inspector-overview .media-block {
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px dashed rgba(35, 28, 22, 0.17);
}

.media-head {
  margin-bottom: 7px;
  color: var(--ink-700);
  font-size: 9.5px;
  font-weight: 700;
  letter-spacing: 0.035em;
}

.media-list {
  gap: 6px;
}

.media-item {
  min-height: 48px;
  padding: 6px 7px;
  gap: 8px;
  background: rgba(252, 248, 238, 0.76);
  border-color: rgba(35, 28, 22, 0.13);
  border-radius: 6px;
}

.media-item:hover {
  background: var(--paper-50);
  border-color: rgba(35, 28, 22, 0.26);
}

.media-item--active {
  background: #fffdf8;
  border-color: rgba(35, 28, 22, 0.21);
  border-left-color: var(--thread-600);
  box-shadow: 0 7px 15px -14px rgba(48, 29, 12, 0.62);
}

.media-badge {
  min-width: 40px;
  height: 27px;
  color: var(--ink-900);
  background: var(--note-sage);
  border-color: rgba(35, 28, 22, 0.15);
  border-radius: 4px;
}

.media-item--active .media-badge {
  background: var(--note-yellow);
}

.media-copy strong {
  font-size: 11.5px;
}

.media-copy > span {
  font-size: 10px;
}

.media-live {
  padding: 2px 6px;
  color: var(--thread-700);
  background: var(--thread-100);
  border: 1px solid rgba(182, 58, 46, 0.16);
  border-radius: 3px;
  font-size: 8.5px;
}

.media-delete {
  border-radius: 5px;
}

.info-foot {
  margin-top: 12px;
  padding-top: 10px;
  color: var(--ink-500);
  border-top: 1px dashed rgba(35, 28, 22, 0.14);
  font-size: 10px;
  line-height: 1.6;
}

/* 制作流程收进侧栏，用浅色时间线呈现 */
.pipeline {
  display: grid;
  gap: 0;
}

.pipeline-step {
  grid-template-columns: 24px minmax(0, 1fr);
  gap: 9px;
}

.step-dot {
  width: 22px;
  height: 22px;
  color: var(--ink-500);
  background: var(--paper-200);
  border-color: rgba(35, 28, 22, 0.12);
  font-size: 8.5px;
}

.step-line {
  min-height: 15px;
  margin: 3px 0;
  background: repeating-linear-gradient(
    to bottom,
    var(--ink-100) 0 4px,
    transparent 4px 8px
  );
}

.pipeline-step--done .step-dot {
  color: #2f5740;
  background: #dce9d6;
  border-color: rgba(62, 106, 78, 0.3);
}

.pipeline-step--current .step-dot {
  color: var(--ink-900);
  background: var(--note-yellow);
  border-color: rgba(165, 102, 20, 0.28);
  box-shadow: 0 0 0 3px rgba(235, 203, 112, 0.22);
}

.step-copy {
  min-width: 0;
  padding-bottom: 11px;
}

.step-title {
  gap: 5px;
}

.step-title h3 {
  color: var(--ink-900);
  font-size: 13px;
  line-height: 1.35;
}

.pipeline-step--idle .step-title h3 {
  color: var(--ink-300);
}

.step-tag {
  padding: 0 5px;
  color: var(--ink-500);
  background: var(--paper-100);
  border-color: rgba(35, 28, 22, 0.1);
  border-radius: 3px;
  font-size: 8.5px;
}

.step-copy p {
  margin-top: 1px;
  color: var(--ink-500);
  font-size: 10px;
  line-height: 1.5;
}

.pipeline-note {
  align-items: center;
  gap: 6px;
  margin-top: 10px;
  padding: 7px 9px;
  color: var(--ink-700);
  background: #fbf1d4;
  border: 1px dashed rgba(165, 102, 20, 0.25);
  border-radius: 6px;
  font-size: 10px;
  line-height: 1.55;
}

.pipeline-note .el-icon {
  color: var(--warning);
}

/* 检索与素材卡在侧栏页签内展开，不再把主页面撑长 */
.inspector-tool :deep(.search-panel),
.inspector-tool :deep(.asset-panel) {
  width: 100%;
  min-height: 0;
  padding: 16px 15px 20px;
  background: transparent !important;
  border: 0 !important;
  border-radius: 0 !important;
  box-shadow: none !important;
}

.inspector-tool :deep(.search-panel .panel-head),
.inspector-tool :deep(.asset-panel .panel-head) {
  margin-bottom: 12px;
  padding-bottom: 10px;
  border-bottom: 1px dashed rgba(35, 28, 22, 0.18);
}

.inspector-tool :deep(.panel-head h2) {
  font-size: 20px;
}

.inspector-tool :deep(.panel-kicker) {
  color: var(--ink-500);
  background: rgba(234, 220, 195, 0.5);
  border-color: rgba(35, 28, 22, 0.13);
}

.inspector-tool :deep(.el-input__wrapper),
.inspector-tool :deep(.el-select__wrapper) {
  background: rgba(252, 248, 238, 0.82);
}

/* ---------- 加载与错误状态 ---------- */

.detail-skeleton {
  display: flex;
  width: 100%;
  max-width: none;
  height: 100%;
  flex-direction: column;
  gap: 12px;
  margin: 0;
  padding: 14px 20px 16px;
}

.detail-skeleton .studio-grid {
  flex: 1 1 auto;
}

.skeleton-block {
  border-color: rgba(49, 35, 22, 0.13);
  border-radius: 10px;
  background: linear-gradient(
    100deg,
    rgba(252, 248, 238, 0.46),
    rgba(255, 252, 244, 0.86),
    rgba(252, 248, 238, 0.46)
  );
  background-size: 200% 100%;
}

.skeleton-bar {
  width: 100%;
  height: 72px;
  flex: 0 0 auto;
}

.skeleton-preview {
  min-height: 0;
  height: 100%;
  background-color: rgba(252, 248, 238, 0.5);
}

.skeleton-analysis,
.skeleton-inspector {
  min-height: 0;
  height: 100%;
}

.studio-error-shell {
  display: flex;
  width: 100%;
  max-width: none;
  height: 100%;
  align-items: center;
  justify-content: center;
  margin: 0;
  padding: 24px;
}

.studio-error-shell .error-state {
  margin: 0;
  background:
    radial-gradient(90% 80% at 50% 0%, rgba(255, 255, 255, 0.72), transparent 60%),
    linear-gradient(180deg, #fffaf0, #f4e9d4);
  border-color: rgba(49, 35, 22, 0.25);
  border-radius: 10px;
  box-shadow:
    0 1px 0 rgba(255, 255, 255, 0.84) inset,
    0 22px 40px -28px rgba(48, 29, 12, 0.64);
}

.studio-error-shell .error-code {
  border-radius: 3px;
}

/* ---------- 平板：两栏布局，页面可自然滚动 ---------- */

@media (max-width: 1180px) {
  .detail-view {
    height: auto;
    min-height: calc(100dvh - var(--topbar-h));
    overflow-x: clip;
    overflow-y: visible;
  }

  .studio-shell {
    height: auto;
    min-height: 0;
  }

  .studio-grid {
    grid-template-columns: minmax(0, 1.08fr) minmax(320px, 0.92fr);
    grid-template-areas:
      "preview inspector"
      "analysis inspector";
    align-items: start;
    gap: 16px;
  }

  .preview-panel {
    grid-area: preview;
    height: auto;
    min-height: 0;
    align-self: start;
  }

  .stage-wrap {
    height: min(52vw, 470px);
    min-height: 330px;
    flex: 0 0 auto;
  }

  .analysis-panel {
    display: block;
    height: auto;
    padding: 18px 17px 15px;
    grid-area: analysis;
    overflow: visible;
  }

  .analysis-body {
    display: grid;
    max-height: none;
    overflow: visible;
    padding-right: 0;
  }

  .inspector-panel {
    position: sticky;
    top: calc(var(--topbar-h) + 12px);
    height: calc(100dvh - var(--topbar-h) - 24px);
    max-height: none;
    align-self: start;
    grid-area: inspector;
  }

  .detail-skeleton {
    height: auto;
    min-height: calc(100dvh - var(--topbar-h));
  }

  .detail-skeleton .studio-grid {
    grid-template-areas:
      "preview inspector"
      "analysis inspector";
  }

  .detail-skeleton .skeleton-preview {
    height: 430px;
    grid-area: preview;
  }

  .detail-skeleton .skeleton-analysis {
    height: 520px;
    grid-area: analysis;
  }

  .detail-skeleton .skeleton-inspector {
    height: 620px;
    grid-area: inspector;
  }
}

@media (max-width: 900px) {
  .studio-shell {
    padding: 12px 14px 26px;
  }

  .project-bar {
    grid-template-columns: auto minmax(0, 1fr);
    gap: 9px 11px;
  }

  .hero-actions {
    width: 100%;
    grid-column: 1 / -1;
    justify-content: stretch;
  }

  .hero-actions > * {
    flex: 1 1 0;
  }

  .hero-actions :deep(.el-button) {
    width: 100%;
    min-height: 44px;
  }

  .upload-action,
  .upload-action :deep(.el-upload) {
    display: block;
    width: 100%;
  }

  .studio-grid {
    display: flex;
    flex-direction: column;
    gap: 14px;
  }

  .preview-panel,
  .inspector-panel,
  .analysis-panel {
    width: 100%;
    height: auto;
    max-height: none;
    flex: 0 0 auto;
  }

  .preview-panel {
    order: 1;
  }

  .inspector-panel {
    position: static;
    order: 2;
  }

  .analysis-panel {
    order: 3;
  }

  .stage-wrap {
    height: min(56vw, 400px);
    min-height: 260px;
  }

  .inspector-body {
    min-height: 320px;
  }

  .inspector-overview,
  .inspector-tool {
    position: static;
    overflow: visible;
  }

  .detail-skeleton {
    display: flex;
    padding: 12px 14px 26px;
  }

  .detail-skeleton .studio-grid {
    display: flex;
  }

  .detail-skeleton .skeleton-preview {
    height: 360px;
  }

  .detail-skeleton .skeleton-analysis {
    height: 420px;
  }

  .detail-skeleton .skeleton-inspector {
    height: 320px;
  }
}

@media (max-width: 767px) {
  .detail-view {
    min-height: calc(100dvh - var(--topbar-h));
  }

  .studio-shell {
    gap: 10px;
    padding: 10px 10px 30px;
  }

  .project-bar {
    padding: 9px 10px 10px;
    border-radius: 9px;
  }

  .title-row {
    flex-wrap: wrap;
    gap: 5px 7px;
  }

  .project-code {
    display: none;
  }

  .title-row h1 {
    flex: 1 1 auto;
    font-size: 25px;
    white-space: normal;
    overflow-wrap: anywhere;
  }

  .title-row :deep(.status-pill) {
    padding: 2px 7px;
    font-size: 9px;
  }

  .project-bar__sub {
    align-items: flex-start;
    flex-direction: column;
    gap: 6px;
  }

  .status-hint {
    max-width: 100%;
    font-size: 11px;
    white-space: normal;
  }

  .hero-meta {
    font-size: 8.5px;
  }

  .hero-meta > span:not(.meta-divider) {
    min-height: 20px;
    padding: 2px 6px;
  }

  .hero-actions {
    display: grid;
    grid-template-columns: 1.35fr 1fr 1fr;
    gap: 7px;
  }

  .hero-actions > * {
    min-width: 0;
  }

  .hero-actions :deep(.el-button) {
    min-height: 44px;
    padding: 0 7px;
    font-size: 11.5px;
  }

  .hero-actions :deep(.editor-button.el-button) {
    min-height: 46px;
    padding: 0 9px;
    font-size: 12.5px;
  }

  .preview-head {
    align-items: flex-start;
    flex-direction: column;
    gap: 8px;
    padding: 9px 10px;
  }

  .preview-tools {
    width: 100%;
    justify-content: space-between;
  }

  .source-select {
    width: min(210px, 70%);
  }

  .preview-tab {
    min-height: 40px;
    padding: 0 10px;
    font-size: 11.5px;
  }

  .stage-wrap {
    height: min(62vw, 350px);
    min-height: 235px;
    padding: 7px;
  }

  .preview-foot {
    padding: 9px 11px;
  }

  .foot-hosted {
    display: none;
  }

  .foot-name {
    max-width: 58vw;
  }

  .analysis-panel {
    padding: 16px 13px 14px;
    border-radius: 9px;
  }

  .analysis-panel .panel-head {
    align-items: flex-start;
    flex-direction: column;
    gap: 10px;
  }

  .analysis-head-actions {
    width: 100%;
    justify-content: space-between;
  }

  .analysis-all-button.el-button {
    min-height: 38px;
  }

  .analysis-video-row {
    flex-direction: column;
    align-items: stretch;
    gap: 7px;
    padding: 9px 10px;
  }

  .analysis-video-main {
    min-height: 44px;
  }

  .analysis-video-side {
    width: 100%;
    justify-content: space-between;
    margin-left: 0;
  }

  .analysis-video-side :deep(.el-button) {
    min-height: 38px;
  }

  .overall-card {
    padding: 14px 13px;
  }

  .overall-card h3 {
    font-size: 19px;
  }

  .scene-item {
    grid-template-columns: 23px minmax(0, 1fr) auto;
    grid-template-areas:
      "idx time seek"
      "copy copy copy";
    gap: 5px 7px;
    padding: 10px;
  }

  .scene-index {
    grid-area: idx;
  }

  .scene-time {
    grid-area: time;
  }

  .scene-seek {
    grid-area: seek;
  }

  .scene-copy {
    grid-area: copy;
  }

  .inspector-panel {
    border-radius: 9px;
  }

  .inspector-tab {
    min-height: 40px;
    gap: 4px;
    font-size: 10.5px;
  }

  .inspector-overview {
    padding: 15px 13px 18px;
  }

  .info-row {
    min-height: 60px;
  }

  .copy-id,
  .media-delete {
    min-width: 38px;
    min-height: 38px;
    width: auto;
    height: auto;
  }

  .media-item {
    min-height: 48px;
  }

  .detail-skeleton {
    padding: 10px 10px 30px;
  }
}

@media (max-width: 360px) {
  .hero-actions {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .hero-actions :deep(.editor-button.el-button) {
    grid-column: 1 / -1;
  }

  .project-code {
    display: none;
  }
}
</style>

<style scoped>
/* ======================================================================
   竖屏（手机）项目详情：吸顶标题栏 → 首屏预览 → CTA → 分段页签
   仅 isPortrait 时由模板渲染；横屏桌面走上面的 studio 布局。
   ====================================================================== */

@media (max-width: 1023px) and (orientation: portrait) {
  .detail-view {
    background-color: #eadbc2;
    background-image:
      radial-gradient(circle at 12% 0%, rgba(255, 250, 236, 0.72), transparent 37%),
      radial-gradient(circle at 94% 92%, rgba(190, 143, 95, 0.19), transparent 43%),
      var(--grain);
    background-size: auto, auto, 176px 176px;
  }

  .detail-skeleton {
    display: grid;
    gap: 10px;
    height: auto;
    padding: 12px 12px 30px;
  }

  .detail-skeleton .studio-grid {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }

  .detail-skeleton .skeleton-bar {
    height: 56px;
  }

  .detail-skeleton .skeleton-preview {
    height: 240px;
  }

  .detail-skeleton .skeleton-analysis,
  .detail-skeleton .skeleton-inspector {
    height: 220px;
  }

  .studio-error-shell {
    height: auto;
    min-height: calc(100dvh - var(--topbar-h));
    align-items: flex-start;
    padding: 18px 12px 30px;
  }

  .studio-error-shell .error-state {
    padding: 24px 16px;
  }

  .studio-error-shell .error-actions {
    flex-direction: column;
    align-items: stretch;
  }

  .studio-error-shell .error-actions > * {
    width: 100%;
  }

  .studio-error-shell .error-actions :deep(.back-button) {
    width: 100%;
  }
}

.detail-mobile {
  --m-topbar-h: 60px;

  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 10px;
  padding-bottom: calc(24px + env(safe-area-inset-bottom, 0px));
}

/* 通用触控下限（后面的具体规则可覆盖） */
.detail-mobile :deep(.el-button) {
  min-height: 44px;
  border-radius: 5px;
}

.detail-mobile :deep(.el-button + .el-button) {
  margin-left: 0;
}

.detail-mobile :deep(.el-input__wrapper),
.detail-mobile :deep(.el-select__wrapper) {
  min-height: 44px;
}

/* ---------- 吸顶标题栏 ---------- */

.m-topbar {
  position: sticky;
  top: var(--topbar-h);
  z-index: 30;
  display: flex;
  height: var(--m-topbar-h);
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  background: linear-gradient(180deg, #fffaf0, #f6eedd);
  border-bottom: 1px solid rgba(49, 35, 22, 0.24);
  box-shadow: 0 8px 16px -14px rgba(48, 29, 12, 0.7);
}

.m-topbar__title {
  display: flex;
  min-width: 0;
  flex: 1 1 auto;
  align-items: center;
  gap: 7px;
}

.m-topbar__title h1 {
  min-width: 0;
  overflow: hidden;
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 17px;
  font-weight: 700;
  letter-spacing: -0.01em;
  line-height: 1.2;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.m-topbar__title :deep(.status-pill) {
  flex: 0 0 auto;
  padding: 2px 6px;
  font-size: 9px;
  box-shadow: none;
}

.m-more {
  display: grid;
  width: 44px;
  height: 44px;
  flex: 0 0 auto;
  place-items: center;
  padding: 0;
  color: var(--ink-900);
  background: var(--paper-50);
  border: 1px solid var(--ink-900);
  border-radius: 3px;
  box-shadow: 2px 2px 0 rgba(35, 28, 22, 0.78);
  cursor: pointer;
  transition:
    color var(--dur-fast) var(--ease-paper),
    box-shadow var(--dur-fast) var(--ease-paper),
    transform var(--dur-fast) var(--ease-paper);
}

.m-more:active {
  box-shadow: 1px 1px 0 rgba(35, 28, 22, 0.82);
  transform: translate(1px, 1px);
}

.m-more .el-icon {
  font-size: 19px;
}

.m-file-input {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  pointer-events: none;
}

/* ---------- 首屏预览 ---------- */

.m-hero {
  display: grid;
  min-width: 0;
  gap: 8px;
  padding: 0 12px;
}

.m-stage {
  position: relative;
  display: flex;
  height: 240px;
  height: clamp(200px, 34dvh, 320px);
  min-width: 0;
  overflow: hidden;
  background: var(--ed-stage);
  border: 1px solid rgba(35, 28, 22, 0.55);
  border-radius: 6px;
  box-shadow:
    0 1px 0 rgba(255, 255, 255, 0.24) inset,
    0 12px 22px -20px rgba(35, 28, 22, 0.9);
}

.m-stage__frame {
  display: flex;
  width: 100%;
  height: 100%;
  min-width: 0;
  align-items: center;
  justify-content: center;
}

.m-stage__media {
  display: block;
  width: 100%;
  height: 100%;
  max-height: 100%;
  background: var(--ed-stage);
  object-fit: contain;
}

.m-stage__frame--audio {
  flex-direction: column;
  gap: 6px;
  padding: 16px 18px;
  text-align: center;
  background:
    radial-gradient(80% 120% at 26% 10%, rgba(235, 203, 112, 0.3), transparent 55%),
    #f4ead8;
}

.m-audio__icon {
  display: grid;
  width: 44px;
  height: 44px;
  place-items: center;
  color: var(--paper-50);
  background: var(--thread-600);
  border-radius: 6px;
}

.m-stage__frame--audio strong {
  max-width: 100%;
  overflow: hidden;
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 15px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.m-audio__player {
  width: 100%;
  accent-color: var(--thread-600);
}

.m-stage__empty {
  display: flex;
  width: 100%;
  height: 100%;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 7px;
  padding: 16px;
  text-align: center;
  background: rgba(252, 248, 238, 0.72);
  border: 1px dashed var(--ink-300);
  border-radius: 5px;
}

.m-stage__empty-icon {
  display: grid;
  width: 44px;
  height: 44px;
  place-items: center;
  color: var(--ink-900);
  background: var(--note-yellow);
  border-radius: 50%;
}

.m-stage__empty h3 {
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 17px;
}

.m-stage__empty p {
  max-width: 240px;
  margin: 0;
  color: var(--ink-500);
  font-size: 12px;
  line-height: 1.6;
}

.m-stage__empty :deep(.el-button) {
  min-height: 44px;
}

.m-playback-error {
  position: absolute;
  right: 8px;
  bottom: 8px;
  left: 8px;
  z-index: 2;
  margin: 0;
  padding: 8px 10px;
  color: var(--danger);
  background: rgba(253, 242, 238, 0.96);
  border: 1px solid rgba(166, 47, 37, 0.3);
  border-left: 3px solid var(--danger);
  border-radius: 4px;
  font-size: 12px;
  line-height: 1.5;
}

.m-upload-strip {
  padding: 9px 10px;
  color: var(--ink-700);
  background: #fbf1d4;
  border: 1px solid rgba(165, 102, 20, 0.28);
  border-radius: 5px;
}

.m-upload-strip__copy {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 5px;
  font-size: 12px;
}

.m-upload-strip__copy > span:first-child {
  min-width: 0;
  overflow-wrap: anywhere;
}

.m-upload-errors {
  margin: 0 12px;
  padding: 10px 11px;
  background: var(--paper-50);
  border: 1px solid rgba(166, 47, 37, 0.35);
  border-left: 3px solid var(--danger);
  border-radius: 4px;
}

.m-upload-errors__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 5px;
  color: var(--danger);
  font-size: 12px;
  font-weight: 700;
}

.m-upload-errors ul {
  display: grid;
  gap: 3px;
  margin: 0;
  padding: 0;
  color: var(--ink-700);
  font-size: 11px;
  list-style: none;
}

.m-upload-errors li {
  display: flex;
  flex-wrap: wrap;
  gap: 3px 8px;
  overflow-wrap: anywhere;
}

.m-upload-errors strong {
  color: var(--ink-900);
}

.m-upload-errors .text-dismiss {
  min-height: 32px;
  padding: 0 8px;
}

/* ---------- 状态提示 + 元信息 ---------- */

.m-meta {
  display: grid;
  min-width: 0;
  gap: 7px;
  padding: 0 12px;
}

.m-status-hint {
  margin: 0;
  color: var(--ink-500);
  font-size: 12.5px;
  line-height: 1.5;
}

.m-chips {
  display: flex;
  min-width: 0;
  gap: 5px;
  overflow-x: auto;
  padding-bottom: 2px;
  -webkit-overflow-scrolling: touch;
  scrollbar-width: none;
}

.m-chips::-webkit-scrollbar {
  display: none;
}

.m-chips > span {
  display: inline-flex;
  min-height: 26px;
  flex: 0 0 auto;
  align-items: center;
  padding: 3px 9px;
  color: var(--ink-700);
  background: rgba(252, 248, 238, 0.8);
  border: 1px solid rgba(35, 28, 22, 0.14);
  border-radius: 999px;
  font-family: var(--font-mono);
  font-size: 10px;
  line-height: 1.2;
  white-space: nowrap;
}

/* ---------- 素材选择 chips ---------- */

.m-picker {
  display: flex;
  min-width: 0;
  gap: 6px;
  padding: 0 12px;
  overflow-x: auto;
  -webkit-overflow-scrolling: touch;
  scrollbar-width: none;
}

.m-picker::-webkit-scrollbar {
  display: none;
}

.m-pick {
  display: inline-flex;
  min-height: 44px;
  flex: 0 0 auto;
  align-items: center;
  gap: 6px;
  max-width: 62vw;
  padding: 0 10px;
  color: var(--ink-700);
  background: rgba(252, 248, 238, 0.82);
  border: 1px solid rgba(35, 28, 22, 0.18);
  border-radius: 5px;
  font-size: 12px;
  text-align: left;
}

.m-pick--active {
  color: var(--ink-900);
  background: #fffdf8;
  border-color: rgba(35, 28, 22, 0.3);
  box-shadow: inset 0 -2px 0 var(--thread-600);
}

.m-pick__ext {
  flex: 0 0 auto;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.04em;
  text-transform: uppercase;
}

.m-pick__name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* ---------- 主操作 CTA ---------- */

.m-cta {
  display: grid;
  grid-template-columns: minmax(0, 1.3fr) minmax(0, 1fr);
  gap: 8px;
  padding: 0 12px;
}

.m-cta :deep(.el-button) {
  width: 100%;
  min-width: 0;
  min-height: 48px;
  margin-left: 0;
  padding: 0 10px;
  border-radius: 6px;
  font-size: 13.5px;
  font-weight: 700;
  white-space: nowrap;
}

.m-cta :deep(.m-cta__primary.el-button) {
  color: #fffaf0;
  background: var(--thread-600);
  border-color: var(--thread-700);
  box-shadow:
    0 1px 0 rgba(255, 255, 255, 0.2) inset,
    0 3px 0 rgba(107, 37, 27, 0.22);
  font-size: 14.5px;
  font-weight: 800;
}

.m-cta :deep(.m-cta__primary.el-button:hover:not(.is-disabled)) {
  background: var(--thread-700);
}

.m-cta :deep(.m-cta__primary .el-icon) {
  color: #ffe5a5;
  font-size: 16px;
}

.m-cta :deep(.m-cta__ghost.el-button) {
  --el-button-bg-color: rgba(252, 248, 238, 0.9);
  --el-button-border-color: rgba(35, 28, 22, 0.28);
  --el-button-text-color: var(--ink-900);
  --el-button-hover-bg-color: #fffdf7;
  --el-button-hover-border-color: rgba(35, 28, 22, 0.5);
  --el-button-hover-text-color: var(--ink-900);
}

/* ---------- 分段页签（吸顶在标题栏下方） ---------- */

.m-tabs {
  position: sticky;
  top: calc(var(--topbar-h) + var(--m-topbar-h));
  z-index: 25;
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 3px;
  padding: 6px 12px;
  background: linear-gradient(180deg, #f6eedd, #fbf4e7);
  border-top: 1px solid rgba(35, 28, 22, 0.12);
  border-bottom: 1px solid rgba(35, 28, 22, 0.2);
  box-shadow: 0 8px 14px -14px rgba(48, 29, 12, 0.7);
}

.m-tab {
  display: inline-flex;
  min-width: 0;
  min-height: 44px;
  align-items: center;
  justify-content: center;
  gap: 4px;
  padding: 0 4px;
  color: var(--ink-500);
  background: transparent;
  border: 1px solid transparent;
  border-radius: 5px;
  font-size: 13px;
  font-weight: 600;
  white-space: nowrap;
}

.m-tab--active {
  color: var(--ink-900);
  background: var(--paper-50);
  border-color: rgba(35, 28, 22, 0.16);
  box-shadow: inset 0 -2px 0 var(--thread-600);
  font-weight: 700;
}

.m-tab__dot {
  width: 6px;
  height: 6px;
  flex: 0 0 auto;
  background: var(--thread-600);
  border-radius: 50%;
}

/* ---------- 面板容器 ---------- */

.m-panels {
  display: grid;
  min-width: 0;
  gap: 10px;
  padding: 0 12px;
}

.m-panel {
  display: grid;
  min-width: 0;
  gap: 10px;
}

.m-card {
  min-width: 0;
  padding: 14px 13px;
  color: var(--ink-900);
  background:
    radial-gradient(95% 80% at 100% 0%, rgba(255, 255, 255, 0.72), transparent 50%),
    linear-gradient(180deg, #fffaf0, #f8f0e2);
  border: 1px solid rgba(49, 35, 22, 0.22);
  border-radius: 6px;
  box-shadow:
    0 1px 0 rgba(255, 255, 255, 0.8) inset,
    0 3px 6px rgba(35, 28, 22, 0.07);
}

.m-card__head {
  display: grid;
  gap: 3px;
  padding-bottom: 10px;
  margin-bottom: 10px;
  border-bottom: 1px dashed rgba(35, 28, 22, 0.18);
}

.m-card__head h2 {
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 19px;
  letter-spacing: -0.02em;
  line-height: 1.2;
}

.m-card__sub {
  color: var(--ink-500);
  font-size: 11.5px;
}

/* ---------- 概览：两列 key-value 卡片 ---------- */

.m-kv {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 7px;
  margin: 0;
}

.m-kv__cell {
  display: grid;
  min-width: 0;
  gap: 4px;
  padding: 9px 10px;
  background: rgba(234, 220, 195, 0.32);
  border: 1px solid rgba(35, 28, 22, 0.1);
  border-radius: 5px;
}

.m-kv__cell--wide {
  grid-column: 1 / -1;
}

.m-kv__cell dt {
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
  letter-spacing: 0.03em;
  line-height: 1.4;
}

.m-kv__cell dd {
  min-width: 0;
  margin: 0;
  color: var(--ink-900);
  font-size: 13px;
  font-weight: 600;
  line-height: 1.45;
  overflow-wrap: anywhere;
}

.m-kv__cell dd.id-cell {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.m-kv__cell dd.id-cell code {
  min-width: 0;
  color: var(--ink-700);
  font-family: var(--font-mono);
  font-size: 11px;
  font-weight: 500;
  text-align: left;
  overflow-wrap: anywhere;
}

.m-kv__cell .copy-id {
  width: 44px;
  min-width: 44px;
  height: 44px;
  flex: 0 0 auto;
  border-radius: 5px;
}

/* ---------- 概览：可折叠剪辑流程 ---------- */

.m-flow {
  padding: 0;
  overflow: hidden;
}

.m-flow__toggle {
  display: flex;
  width: 100%;
  min-height: 58px;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 11px 13px;
  color: inherit;
  text-align: left;
  background: transparent;
  border: 0;
  cursor: pointer;
}

.m-flow__copy {
  display: grid;
  min-width: 0;
  gap: 2px;
}

.m-flow__copy strong {
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 17px;
  line-height: 1.25;
}

.m-flow__copy span {
  min-width: 0;
  overflow: hidden;
  color: var(--ink-500);
  font-size: 11.5px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.m-flow__meta {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 4px;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
  white-space: nowrap;
}

.m-flow__caret {
  font-size: 13px;
  transition: transform var(--dur-fast) var(--ease-paper);
}

.m-flow__caret--open {
  transform: rotate(180deg);
}

.m-flow__body {
  padding: 12px 13px 14px;
  border-top: 1px dashed rgba(35, 28, 22, 0.16);
}

.detail-mobile .step-title h3 {
  font-size: 14px;
}

.detail-mobile .step-copy p {
  font-size: 11.5px;
}

.detail-mobile .step-copy {
  padding-bottom: 14px;
}

.detail-mobile .step-dot {
  width: 24px;
  height: 24px;
  font-size: 9.5px;
}

.detail-mobile .step-tag {
  font-size: 9.5px;
}

/* ---------- 概览：素材列表 ---------- */

.detail-mobile .media-head {
  margin-bottom: 8px;
  color: var(--ink-700);
  font-family: var(--font-body);
  font-size: 12px;
}

.detail-mobile .media-head strong {
  font-family: var(--font-display);
  font-size: 17px;
  font-weight: 700;
}

.detail-mobile .media-item {
  min-height: 50px;
  padding: 7px 8px;
  gap: 8px;
}

.detail-mobile .media-copy strong {
  font-size: 13px;
}

.detail-mobile .media-copy > span {
  font-size: 11px;
}

.detail-mobile .media-delete {
  width: 44px;
  min-width: 44px;
  min-height: 44px;
  height: auto;
  border-radius: 5px;
}

.m-media__upload {
  width: 100%;
  min-height: 44px;
  margin-top: 10px;
  border-radius: 5px;
}

.m-foot-note {
  margin: 0;
  padding: 0 2px;
  color: var(--ink-500);
  font-size: 11px;
  line-height: 1.6;
}

/* ---------- 分析 tab ---------- */

.m-analysis {
  min-width: 0;
  padding: 14px 13px;
  color: var(--ink-900);
  background:
    radial-gradient(95% 80% at 100% 0%, rgba(255, 255, 255, 0.72), transparent 50%),
    linear-gradient(180deg, #fffaf0, #f7eedf);
  border: 1px solid rgba(49, 35, 22, 0.22);
  border-radius: 6px;
  box-shadow:
    0 1px 0 rgba(255, 255, 255, 0.8) inset,
    0 3px 6px rgba(35, 28, 22, 0.07);
}

.detail-mobile .m-analysis .panel-head {
  align-items: center;
  gap: 8px;
  padding-bottom: 10px;
  margin-bottom: 11px;
  border-bottom: 1px dashed rgba(35, 28, 22, 0.18);
}

.detail-mobile .m-analysis .panel-head h2 {
  font-size: 19px;
}

.detail-mobile .m-analysis .panel-sub {
  font-size: 11px;
}

.detail-mobile .m-analysis .panel-state {
  min-height: 26px;
  flex: 0 0 auto;
  padding: 2px 9px;
  font-size: 9.5px;
}

.detail-mobile .m-analyze-all.el-button {
  width: 100%;
  min-height: 46px;
  margin-bottom: 11px;
  border-radius: 5px;
  font-size: 13px;
  font-weight: 700;
}

.detail-mobile .analysis-body {
  display: grid;
  gap: 12px;
  padding-right: 0;
  overflow: visible;
}

.detail-mobile .analysis-videos {
  display: grid;
  gap: 7px;
}

/* 素材行改成竖向卡片，按钮 44px 触控（背景/描边沿用现有规则） */
.detail-mobile .analysis-video-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 8px;
  padding: 10px;
}

.detail-mobile .analysis-video-main {
  width: 100%;
  min-height: 44px;
  align-items: center;
}

.detail-mobile .analysis-video-main .media-copy strong {
  font-size: 13px;
}

.detail-mobile .analysis-video-side {
  width: 100%;
  margin-left: 0;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 6px;
}

.detail-mobile .analysis-video-side :deep(.el-button) {
  min-height: 44px;
  padding: 0 14px;
  border-radius: 5px;
  font-size: 12.5px;
}

.detail-mobile .analysis-video-row .media-badge {
  min-width: 42px;
  height: 30px;
  font-size: 9.5px;
}

.detail-mobile .analysis-detail {
  display: grid;
  gap: 10px;
}

/* 竖屏：详情直接折进当前素材行，不用滚过整列素材才看见 */
.detail-mobile .analysis-detail--inline {
  grid-column: 1 / -1;
  margin-top: 2px;
  padding-top: 11px;
  border-top: 1px dashed rgba(35, 28, 22, 0.2);
}

.detail-mobile .analysis-alert {
  padding: 11px 12px;
  border-radius: 5px;
}

.detail-mobile .analysis-alert :deep(.el-button) {
  min-height: 44px;
  border-radius: 5px;
}

.detail-mobile .analysis-tools {
  flex-wrap: wrap;
  gap: 8px;
}

.detail-mobile .analysis-tools :deep(.el-button) {
  min-height: 44px;
  border-radius: 5px;
  font-size: 12.5px;
}

.detail-mobile .overall-card {
  padding: 14px 13px;
  border-radius: 6px;
}

.detail-mobile .overall-card h3 {
  font-size: 19px;
}

.detail-mobile .overall-one-line {
  font-size: 12.5px;
}

.detail-mobile .overall-summary {
  font-size: 12px;
}

/* 场景行竖向排布，可点区域 44px+ */
.detail-mobile .scene-item {
  grid-template-columns: 24px minmax(0, 1fr) auto;
  grid-template-areas:
    "idx time seek"
    "copy copy copy";
  gap: 6px 8px;
  padding: 11px;
  border-radius: 6px;
}

.detail-mobile .scene-index {
  grid-area: idx;
}

.detail-mobile .scene-time {
  grid-area: time;
}

.detail-mobile .scene-seek {
  grid-area: seek;
}

.detail-mobile .scene-copy {
  grid-area: copy;
}

.detail-mobile .scene-item:active {
  box-shadow: none;
  transform: none;
}

.detail-mobile .scene-copy strong {
  font-size: 13px;
}

/* 触屏没有真正的 hover，避免点完后残留位移/阴影 */
@media (hover: none) {
  .detail-mobile .scene-item:hover:not(:focus-visible),
  .detail-mobile .media-item:hover {
    border-color: rgba(35, 28, 22, 0.14);
    box-shadow: none;
    transform: none;
  }
}

.m-scene-toggle {
  width: 100%;
  min-height: 44px;
  margin-top: 8px;
  color: var(--ink-900);
  background: rgba(252, 248, 238, 0.75);
  border: 1px dashed rgba(35, 28, 22, 0.28);
  border-radius: 5px;
  font-size: 12.5px;
  font-weight: 700;
}

.m-scene-toggle:active {
  background: var(--paper-50);
}

.detail-mobile .analysis-placeholder {
  font-size: 12px;
  line-height: 1.65;
}

.detail-mobile .analysis-foot .el-button {
  min-height: 44px;
  margin-left: auto;
}

.detail-mobile .analysis-empty {
  align-items: flex-start;
  padding: 14px 12px;
}

.detail-mobile .batch-result {
  border-radius: 5px;
}

.detail-mobile .text-dismiss {
  min-height: 32px;
  padding: 0 8px;
}

/* ---------- 搜索 / 素材卡：复用现有面板，只收敛外层边框 ---------- */

.detail-mobile .m-panel--tool :deep(.search-panel),
.detail-mobile .m-panel--tool :deep(.asset-panel) {
  width: 100%;
  padding: 14px 13px 16px;
  border: 1px solid rgba(49, 35, 22, 0.22);
  border-radius: 6px;
  box-shadow: none;
}

.detail-mobile .m-panel--tool :deep(.search-panel::before) {
  display: none;
}

.detail-mobile .m-panel--tool :deep(.panel-head) {
  flex-direction: column;
  gap: 8px;
  padding-bottom: 10px;
  margin-bottom: 12px;
}

.detail-mobile .m-panel--tool :deep(.panel-head h2) {
  font-size: 19px;
}

.detail-mobile .m-panel--tool :deep(.el-button) {
  min-height: 44px;
  border-radius: 5px;
}

.detail-mobile .m-panel--tool :deep(.el-input__wrapper),
.detail-mobile .m-panel--tool :deep(.el-select__wrapper) {
  min-height: 44px;
}

/* ---------- 预览代理生成中 / 失败占位 ---------- */

.media-stage--proxy,
.m-stage__frame--proxy {
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px;
  background: #111713;
}

.proxy-status-card {
  display: flex;
  max-width: 420px;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  color: #f7f4ea;
  text-align: center;
}

.proxy-status-card strong {
  font-size: 14px;
}

.proxy-status-card__progress,
.proxy-status-card__error {
  color: #c9c4b4;
  font-size: 12px;
  line-height: 1.5;
}

.proxy-status-card :deep(.el-progress) {
  width: min(260px, 70vw);
}

.proxy-status-card__spinner {
  width: 22px;
  height: 22px;
  border: 2px solid rgba(255, 255, 255, 0.25);
  border-top-color: #8fa6ff;
  border-radius: 50%;
  animation: proxy-spin 0.9s linear infinite;
}

@keyframes proxy-spin {
  to {
    transform: rotate(360deg);
  }
}

</style>

