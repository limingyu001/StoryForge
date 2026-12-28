<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import {
  getAnalysisDetail,
  getAnalysisOverall,
  getAnalysisRun,
  getProjectAnalysis,
  reindexAnalysis,
  searchProjectAnalysis,
  startAllAnalysis,
  startAnalysis,
} from '@/api/analysis'
import { formatElapsed, formatScore, formatSpan, kindLabel } from '@/components/detail/format'
import { useProjectStore } from '@/stores/projects'
import type {
  AnalysisBatchResponse,
  AnalysisDetail,
  AnalysisIndex,
  AnalysisRun,
  AnalysisWarning,
  RetrievalResult,
} from '@/types/analysis'
import type { MediaFile } from '@/types/project'

import { getMobileSettings, type MobileModelSettings } from '../api'

type Tone = 'neutral' | 'active' | 'done' | 'ready' | 'error'
type ActionType = 'start' | 'reindex' | 'retry' | 'reanalyze' | 'none'

const route = useRoute()
const router = useRouter()
const store = useProjectStore()

const projectId = computed(() => String(route.params.projectId || ''))
const project = computed(() =>
  store.currentProject && store.currentProject.id === projectId.value ? store.currentProject : null,
)
const media = computed<MediaFile[]>(() => project.value?.media_files ?? [])

const runs = ref<AnalysisRun[]>([])
const runsByMedia = computed<Record<string, AnalysisRun>>(() => {
  const map: Record<string, AnalysisRun> = {}
  runs.value.forEach((run) => {
    map[run.media_id] = run
  })
  return map
})

const selectedRunId = ref('')
const selectedRun = computed(() => runs.value.find((run) => run.run_id === selectedRunId.value) || null)
const selectedIndex = ref<AnalysisIndex | null>(null)
const selectedIndexRunId = ref('')
const indexLoading = ref(false)
const indexError = ref('')

const detailOpen = ref(false)
const selectedDetail = ref<AnalysisDetail | null>(null)
const detailRunId = ref('')
const detailLoading = ref(false)
const detailError = ref('')

const settings = ref<MobileModelSettings | null>(null)
const settingsFailed = ref(false)
const missingRequired = computed(() => {
  if (!settings.value) return []
  return settings.value.purposes
    .filter((purpose) => ['vision', 'asr', 'embedding'].includes(purpose.purpose) && !purpose.configured)
    .map((purpose) => purpose.label)
})

const actionError = ref('')
const notice = ref('')
const busyAll = ref(false)
const busyMedia = ref('')
const batchSummary = ref<AnalysisBatchResponse | null>(null)

const searchQuery = ref('')
const searchLoading = ref(false)
const searchError = ref('')
const searchPerformed = ref(false)
const searchResults = ref<RetrievalResult[]>([])

let pollTimer: ReturnType<typeof setInterval> | null = null
let polling = false

function isRunActive(run: AnalysisRun | undefined): boolean {
  if (!run) return false
  return (
    run.engine_status === 'queued' ||
    run.engine_status === 'running' ||
    run.index_status === 'indexing'
  )
}

const hasActive = computed(() => runs.value.some((run) => isRunActive(run)))

function runStatus(run: AnalysisRun | undefined): { label: string; tone: Tone } {
  if (!run) return { label: '未分析', tone: 'neutral' }
  if (run.engine_status === 'failed') return { label: '分析失败', tone: 'error' }
  if (run.index_status === 'failed') return { label: '索引失败，可重试', tone: 'error' }
  if (run.index_status === 'indexing') return { label: '入库中', tone: 'active' }
  if (run.engine_status === 'queued') return { label: '排队中', tone: 'neutral' }
  if (run.engine_status === 'running') return { label: '分析中', tone: 'active' }
  if (run.engine_status === 'partial') return { label: '部分完成', tone: 'ready' }
  if (run.index_status === 'ready') return { label: '分析完成', tone: 'done' }
  return { label: run.engine_status, tone: 'neutral' }
}

function primaryAction(run: AnalysisRun | undefined): { type: ActionType; label: string } {
  if (!run) return { type: 'start', label: '开始分析' }
  if (isRunActive(run)) return { type: 'none', label: run.engine_status === 'queued' ? '排队中…' : '分析中…' }
  if (run.engine_status === 'failed') return { type: 'retry', label: '再试一次' }
  if (run.index_status === 'failed') return { type: 'reindex', label: '重新整理' }
  if (run.engine_status === 'succeeded' || run.engine_status === 'partial') {
    if (run.index_available) return { type: 'reanalyze', label: '重新分析' }
    return { type: 'retry', label: '再试一次' }
  }
  return { type: 'start', label: '开始分析' }
}

function warningText(item: AnalysisWarning): string {
  if (typeof item === 'string') return item
  const code = typeof item.code === 'string' ? item.code : ''
  if (code === 'embedding_batches') return ''
  if (code === 'frame_chunks_truncated') return '帧语义块超过上限，已优先保留变化帧'
  if (code === 'index_truncated') return '索引超过预算，已裁剪摘要（完整内容见详情）'
  const message = typeof item.message === 'string' ? item.message : ''
  return message || code
}

function visibleWarnings(run: AnalysisRun | undefined): string[] {
  if (!run) return []
  return run.warnings.map(warningText).filter((text) => text.length > 0)
}

function displayError(run: AnalysisRun | undefined): string {
  const raw = run?.error || ''
  if (raw === 'PROCESS_INTERRUPTED') return '任务已中断，可点「再试一次」重新分析。'
  return raw
}

function errorMessage(caught: unknown, fallback: string): string {
  return caught instanceof Error && caught.message ? caught.message : fallback
}

function stopPolling() {
  if (pollTimer !== null) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

function syncPolling() {
  if (hasActive.value && pollTimer === null) {
    pollTimer = setInterval(() => {
      void pollActiveRuns()
    }, 2500)
  } else if (!hasActive.value && pollTimer !== null) {
    stopPolling()
  }
}

async function pollActiveRuns() {
  if (polling) return
  const active = runs.value.filter((run) => isRunActive(run))
  if (!active.length) {
    stopPolling()
    return
  }
  polling = true
  try {
    let becameReady = false
    for (const run of active) {
      try {
        const next = await getAnalysisRun(run.run_id)
        runs.value = runs.value.map((item) => (item.run_id === next.run_id ? next : item))
        if (next.run_id === selectedRunId.value && next.index_available && selectedIndexRunId.value !== next.run_id) {
          becameReady = true
        }
      } catch {
        // Keep the last known state; the next poll retries.
      }
    }
    if (becameReady) await loadOverall(selectedRunId.value)
    if (!hasActive.value) {
      stopPolling()
      try {
        await store.loadProject(projectId.value)
      } catch {
        // Project refresh is best-effort.
      }
      try {
        runs.value = await getProjectAnalysis(projectId.value)
      } catch {
        // Keep current runs.
      }
      syncPolling()
    }
  } finally {
    polling = false
  }
}

async function loadOverall(runId: string, force = false) {
  if (!runId) return
  if (!force && selectedIndexRunId.value === runId && selectedIndex.value) return
  indexLoading.value = true
  indexError.value = ''
  try {
    const data = await getAnalysisOverall(runId)
    if (selectedRunId.value === runId) {
      selectedIndex.value = data
      selectedIndexRunId.value = runId
      // The index keeps summaries short; pull the detail in the background so the summary paragraph is available.
      if (selectedRun.value?.detail_available) void loadDetail()
    }
  } catch (caught) {
    if (selectedRunId.value === runId) {
      selectedIndex.value = null
      selectedIndexRunId.value = ''
      indexError.value = errorMessage(caught, '分析摘要加载失败')
    }
  } finally {
    indexLoading.value = false
  }
}

function selectRun(run: AnalysisRun, openDetail = false) {
  selectedRunId.value = run.run_id
  detailOpen.value = false
  selectedDetail.value = null
  detailRunId.value = ''
  detailError.value = ''
  if (run.index_available) void loadOverall(run.run_id, true)
  if (openDetail) {
    detailOpen.value = true
    void loadDetail()
  }
}

function ensureSelection() {
  if (selectedRunId.value && runs.value.some((run) => run.run_id === selectedRunId.value)) {
    const current = selectedRun.value
    if (current?.index_available && selectedIndexRunId.value !== current.run_id) void loadOverall(current.run_id)
    return
  }
  const ready = runs.value.find((run) => run.index_available) || runs.value[0]
  if (ready) selectRun(ready)
}

async function loadRuns() {
  if (!projectId.value) return
  runs.value = await getProjectAnalysis(projectId.value)
  syncPolling()
  ensureSelection()
}

async function loadSettingsHint() {
  try {
    settings.value = await getMobileSettings()
    settingsFailed.value = false
  } catch {
    settingsFailed.value = true
  }
}

async function refreshAll() {
  actionError.value = ''
  if (!projectId.value) return
  try {
    await Promise.all([store.loadProject(projectId.value), loadRuns(), loadSettingsHint()])
  } catch (caught) {
    actionError.value = errorMessage(caught, '加载分析状态失败')
  }
}

function handleResume() {
  void refreshAll()
}

onMounted(() => {
  window.addEventListener('storyforge:resume', handleResume)
  void refreshAll()
})

onBeforeUnmount(() => {
  window.removeEventListener('storyforge:resume', handleResume)
  stopPolling()
})

watch(projectId, () => {
  stopPolling()
  runs.value = []
  selectedRunId.value = ''
  selectedIndex.value = null
  selectedIndexRunId.value = ''
  selectedDetail.value = null
  selectedIndexRunId.value = ''
  batchSummary.value = null
  notice.value = ''
  actionError.value = ''
  searchQuery.value = ''
  searchResults.value = []
  searchPerformed.value = false
  searchError.value = ''
  void refreshAll()
})

async function doStartAll() {
  if (busyAll.value || !projectId.value) return
  busyAll.value = true
  actionError.value = ''
  notice.value = ''
  try {
    batchSummary.value = await startAllAnalysis(projectId.value)
    await Promise.all([loadRuns(), store.loadProject(projectId.value)])
  } catch (caught) {
    actionError.value = errorMessage(caught, '启动批量分析失败')
  } finally {
    busyAll.value = false
  }
}

async function startOne(mediaId: string, force: boolean) {
  if (busyMedia.value || !projectId.value) return
  if (force && !window.confirm('重新分析会重新调用云端模型并替换当前结果，继续吗？')) return
  busyMedia.value = mediaId
  actionError.value = ''
  notice.value = ''
  try {
    const run = await startAnalysis(projectId.value, mediaId, force)
    runs.value = [run, ...runs.value.filter((item) => item.media_id !== mediaId)]
    if (!selectedRunId.value || selectedRunId.value === run.run_id) {
      selectedRunId.value = run.run_id
    }
    syncPolling()
    void store.loadProject(projectId.value)
  } catch (caught) {
    actionError.value = errorMessage(caught, '启动分析失败')
  } finally {
    busyMedia.value = ''
  }
}

async function doReindex(runId: string) {
  if (busyMedia.value) return
  busyMedia.value = runId
  actionError.value = ''
  notice.value = ''
  try {
    const updated = await reindexAnalysis(runId)
    runs.value = runs.value.map((item) => (item.run_id === updated.run_id ? updated : item))
    syncPolling()
  } catch (caught) {
    actionError.value = errorMessage(caught, '重建索引失败')
  } finally {
    busyMedia.value = ''
  }
}

function doPrimary(mediaId: string, run: AnalysisRun | undefined) {
  const action = primaryAction(run)
  if (action.type === 'none') return
  if (action.type === 'reindex' && run) {
    void doReindex(run.run_id)
    return
  }
  void startOne(mediaId, action.type === 'reanalyze' || action.type === 'retry')
}

async function loadDetail() {
  const run = selectedRun.value
  if (!run || !run.detail_available) return
  if (detailRunId.value === run.run_id && selectedDetail.value) return
  const runId = run.run_id
  detailLoading.value = true
  detailError.value = ''
  try {
    const data = await getAnalysisDetail(runId)
    if (selectedRunId.value === runId) {
      selectedDetail.value = data
      detailRunId.value = runId
    }
  } catch (caught) {
    if (selectedRunId.value === runId) {
      detailError.value = errorMessage(caught, '分析详情加载失败')
    }
  } finally {
    if (selectedRunId.value === runId) detailLoading.value = false
  }
}

function toggleDetail() {
  if (!selectedRun.value?.detail_available) return
  detailOpen.value = !detailOpen.value
  if (detailOpen.value) void loadDetail()
}

const imageSummary = computed(() => {
  const overall = selectedIndex.value?.overall as Record<string, unknown> | undefined
  return typeof overall?.summary === 'string' ? overall.summary : ''
})

const selectedIsImage = computed(() => {
  const mediaId = selectedRun.value?.media_id
  return media.value.find((item) => item.id === mediaId)?.file_type === 'image'
})

async function doSearch() {
  const query = searchQuery.value.trim()
  if (!query) {
    searchError.value = '先写一句想找的内容，例如“主角在厨房做饭”'
    return
  }
  if (query.length > 500) {
    searchError.value = '搜索内容不能超过 500 字'
    return
  }
  searchLoading.value = true
  searchError.value = ''
  searchPerformed.value = false
  try {
    const response = await searchProjectAnalysis(projectId.value, { query })
    searchResults.value = response.results
    searchPerformed.value = true
  } catch (caught) {
    searchError.value = errorMessage(caught, '搜索失败，请稍后重试')
    searchResults.value = []
  } finally {
    searchLoading.value = false
  }
}

function openSearchResult(result: RetrievalResult) {
  const run = runs.value.find((item) => item.run_id === result.run_id)
  if (run) {
    selectRun(run)
    document.querySelector('.android-main')?.scrollTo({ top: 0, behavior: 'smooth' })
  }
}

function goProjects() {
  void router.push({ name: 'projects' })
}

function goEditor() {
  void router.push({ name: 'project-editor', params: { projectId: projectId.value } })
}
</script>

<template>
  <div class="android-page analysis-page">
    <div class="android-page-head">
      <button type="button" class="android-back" @click="goProjects">← 项目</button>
      <div>
        <h1 class="android-title">{{ project?.name || '素材分析' }}</h1>
        <p class="android-subtitle">本地抽帧 + Silero VAD · 云端视觉/语音/向量 · PC 兼容入库与检索</p>
      </div>
    </div>

    <div v-if="missingRequired.length" class="android-banner">
      <span>分析还缺少模型配置：{{ missingRequired.join('、') }}。未配置时启动分析会失败并给出提示。</span>
      <RouterLink to="/settings">去设置</RouterLink>
    </div>
    <div v-else-if="settings && !settingsFailed" class="android-banner is-success">
      <span>视觉、语音识别、向量模型均已配置。</span>
      <RouterLink to="/settings">模型设置</RouterLink>
    </div>

    <p v-if="actionError" class="android-error">{{ actionError }}</p>
    <p v-if="notice" class="android-success">{{ notice }}</p>

    <div v-if="!project && !actionError" class="android-card loading-card">
      <div class="android-spinner"></div>
      <span>正在读取项目…</span>
    </div>

    <template v-else-if="project">
      <section class="android-card">
        <div class="section-head">
          <div>
            <h2 class="android-card-title">素材分析（{{ media.length }}）</h2>
            <p class="android-card-desc">
              支持视频与图片。分析任务在应用内前台服务中运行，切后台或锁屏后会继续；进程被系统终止后任务会标记为中断并可重试。
            </p>
          </div>
          <button
            type="button"
            class="android-btn android-btn--accent"
            :disabled="busyAll || hasActive || !media.length"
            @click="doStartAll"
          >
            {{ busyAll ? '处理中…' : hasActive ? '分析进行中' : '一键分析' }}
          </button>
        </div>

        <div v-if="batchSummary" class="batch-summary">
          <span>共 {{ batchSummary.total }}</span>
          <span>已排队 {{ batchSummary.started }}</span>
          <span>重建索引 {{ batchSummary.reindexed }}</span>
          <span>已跳过 {{ batchSummary.skipped }}</span>
          <span v-if="batchSummary.failed">失败 {{ batchSummary.failed }}</span>
        </div>

        <div v-if="!media.length" class="android-empty empty-block">
          <p class="android-empty-title">还没有素材</p>
          <p class="android-empty-desc">先回到项目页导入视频或图片，再开始分析。</p>
          <button type="button" class="android-btn android-btn--primary" @click="router.back()">返回导入</button>
        </div>

        <div v-else class="run-list">
          <article v-for="item in media" :key="item.id" class="run-row">
            <div class="run-head">
              <div class="run-title-wrap">
                <p class="run-name">{{ item.file_name }}</p>
                <p class="run-kind">{{ item.file_type === 'image' ? '图片' : '视频' }}</p>
              </div>
              <span class="status-badge" :class="'is-' + runStatus(runsByMedia[item.id]).tone">
                {{ runStatus(runsByMedia[item.id]).label }}
              </span>
            </div>

            <template v-if="runsByMedia[item.id]">
              <div class="progress-row">
                <div class="progress-bar"><span :style="{ width: runsByMedia[item.id].progress + '%' }"></span></div>
                <span class="progress-value">{{ runsByMedia[item.id].progress }}%</span>
              </div>
              <p class="run-message">
                {{ runsByMedia[item.id].message || runStatus(runsByMedia[item.id]).label }}
                <span v-if="runsByMedia[item.id].elapsed_seconds"> · {{ formatElapsed(runsByMedia[item.id].elapsed_seconds) }}</span>
              </p>
              <p v-if="runsByMedia[item.id].reused_from_run_id" class="android-note">
                复用已有结果：{{ runsByMedia[item.id].reused_from_run_id }}
              </p>
              <p v-if="displayError(runsByMedia[item.id])" class="android-error run-error">{{ displayError(runsByMedia[item.id]) }}</p>
              <ul v-if="visibleWarnings(runsByMedia[item.id]).length" class="warning-list">
                <li v-for="(text, index) in visibleWarnings(runsByMedia[item.id])" :key="index">{{ text }}</li>
              </ul>
            </template>
            <p v-else class="android-note">尚未分析。视频会抽帧/切分场景并识别语音；图片会做单次视觉描述。</p>

            <div class="run-actions">
              <button
                type="button"
                class="android-btn android-btn--sm"
                :class="{ 'android-btn--primary': !runsByMedia[item.id] || primaryAction(runsByMedia[item.id]).type === 'start' }"
                :disabled="isRunActive(runsByMedia[item.id]) || busyMedia === item.id || busyMedia === runsByMedia[item.id]?.run_id"
                @click="doPrimary(item.id, runsByMedia[item.id])"
              >
                {{ primaryAction(runsByMedia[item.id]).label }}
              </button>
              <button
                v-if="runsByMedia[item.id]?.index_available"
                type="button"
                class="android-btn android-btn--sm"
                @click="selectRun(runsByMedia[item.id])"
              >
                查看结果
              </button>
              <button
                v-if="runsByMedia[item.id]?.detail_available"
                type="button"
                class="android-btn android-btn--sm"
                @click="selectRun(runsByMedia[item.id], true)"
              >
                完整详情
              </button>
            </div>
          </article>
        </div>
      </section>

      <section v-if="selectedRun" class="android-card result-card">
        <div class="section-head">
          <div>
            <h2 class="android-card-title">分析结果</h2>
            <p class="android-card-desc">{{ selectedRun.media_file_name }} · {{ selectedRun.run_id }}</p>
          </div>
          <button
            v-if="selectedRun.detail_available"
            type="button"
            class="android-btn android-btn--sm"
            @click="toggleDetail"
          >
            {{ detailOpen ? '收起详情' : '展开详情' }}
          </button>
        </div>

        <div v-if="indexLoading" class="loading-inline"><div class="android-spinner"></div><span>正在加载摘要…</span></div>
        <p v-else-if="indexError" class="android-error">{{ indexError }}</p>
        <div v-else-if="!selectedRun.index_available && !isRunActive(selectedRun)" class="android-note">
          分析结果尚未入库。若显示索引失败，可点击该素材的「重新整理」重试。
        </div>
        <div v-else-if="isRunActive(selectedRun)" class="android-note">
          分析仍在进行（{{ selectedRun.progress }}%）：{{ selectedRun.message || selectedRun.progress + '%' }}
        </div>

        <template v-else-if="selectedIndex">
          <div class="overall-block">
            <h3 class="overall-title">{{ selectedIndex.overall?.title || selectedRun.media_file_name }}</h3>
            <p v-if="selectedIndex.overall?.one_line_summary" class="overall-line">{{ selectedIndex.overall.one_line_summary }}</p>
            <p v-if="selectedDetail?.overall?.summary || imageSummary" class="overall-summary">{{ selectedDetail?.overall?.summary || imageSummary }}</p>
            <div class="tag-row" v-if="selectedIndex.overall?.content_type || selectedIndex.overall?.tone?.length || selectedIndex.overall?.keywords?.length">
              <span v-if="selectedIndex.overall?.content_type" class="tag tag--strong">{{ selectedIndex.overall.content_type }}</span>
              <span v-for="tone in selectedIndex.overall?.tone || []" :key="'tone-' + tone" class="tag">{{ tone }}</span>
              <span v-for="keyword in selectedIndex.overall?.keywords || []" :key="'kw-' + keyword" class="tag tag--soft">#{{ keyword }}</span>
            </div>
            <dl class="stat-grid">
              <div><dt>场景</dt><dd>{{ selectedIndex.stats?.scene_count ?? selectedIndex.scenes?.length ?? 0 }}</dd></div>
              <div><dt>对白句段</dt><dd>{{ selectedIndex.stats?.utterance_count ?? 0 }}</dd></div>
              <div><dt>关键瞬间</dt><dd>{{ selectedIndex.stats?.key_moment_count ?? 0 }}</dd></div>
              <div><dt>声音事件</dt><dd>{{ selectedIndex.stats?.audio_event_count ?? 0 }}</dd></div>
            </dl>
          </div>

          <div v-if="(selectedIndex.scenes || []).length" class="scene-list">
            <h3 class="sub-title">场景（{{ selectedIndex.scenes?.length }}）</h3>
            <article v-for="scene in selectedIndex.scenes" :key="scene.scene_id" class="scene-row">
              <div class="scene-head">
                <span class="scene-id">{{ scene.scene_id }}</span>
                <span class="scene-span">{{ formatSpan(scene.span) }}</span>
                <span v-if="scene.highlight" class="tag tag--strong">看点</span>
              </div>
              <p class="scene-summary">{{ scene.summary || '（无摘要）' }}</p>
              <div class="tag-row" v-if="scene.narrative_role || scene.tags?.length">
                <span v-if="scene.narrative_role" class="tag tag--soft">{{ scene.narrative_role }}</span>
                <span v-for="tag in scene.tags || []" :key="scene.scene_id + tag" class="tag">{{ tag }}</span>
              </div>
            </article>
          </div>
          <p v-else-if="selectedIsImage" class="android-note">图片素材不包含场景切分与台词，仅提供整体描述。</p>
        </template>

        <div v-if="detailOpen" class="detail-block">
          <div v-if="detailLoading" class="loading-inline"><div class="android-spinner"></div><span>正在加载完整详情…</span></div>
          <p v-else-if="detailError" class="android-error">{{ detailError }}</p>
          <template v-else-if="selectedDetail">
            <details open>
              <summary>整体分析</summary>
              <p class="detail-paragraph">{{ selectedDetail.overall?.summary || imageSummary }}</p>
              <div v-if="(selectedDetail.overall?.cross_modal_insights || []).length" class="detail-list">
                <p class="detail-label">跨模态洞察</p>
                <ul>
                  <li v-for="(insight, index) in selectedDetail.overall?.cross_modal_insights" :key="index">{{ insight }}</li>
                </ul>
              </div>
              <div v-if="(selectedDetail.overall?.narrative_structure || []).length" class="detail-list">
                <p class="detail-label">叙事结构</p>
                <ul>
                  <li v-for="(step, index) in selectedDetail.overall?.narrative_structure" :key="index">
                    <strong>{{ step.name || '段落' }}</strong>
                    <span v-if="step.span">（{{ formatSpan(step.span) }}）</span>{{ step.description }}
                  </li>
                </ul>
              </div>
              <div v-if="(selectedDetail.overall?.editing_suggestions || []).length" class="detail-list">
                <p class="detail-label">剪辑建议</p>
                <ul>
                  <li v-for="(item, index) in selectedDetail.overall?.editing_suggestions" :key="index">
                    <span v-if="item.span">[{{ formatSpan(item.span) }}] </span>{{ item.suggestion }}
                    <span v-if="item.reason" class="android-note">（{{ item.reason }}）</span>
                  </li>
                </ul>
              </div>
            </details>

            <details v-if="(selectedDetail.key_moments || []).length" open>
              <summary>关键瞬间（{{ selectedDetail.key_moments?.length }}）</summary>
              <article v-for="moment in selectedDetail.key_moments" :key="moment.moment_id || moment.detail_ref" class="moment-row">
                <div class="scene-head">
                  <strong>{{ moment.title || '关键瞬间' }}</strong>
                  <span class="scene-span">{{ formatSpan(moment.span) }}</span>
                </div>
                <p class="scene-summary">{{ moment.description }}</p>
                <p v-if="moment.reason" class="android-note">原因：{{ moment.reason }}</p>
              </article>
            </details>

            <details v-if="(selectedDetail.dimensions?.speech?.utterances || []).length" open>
              <summary>对白与台词（{{ selectedDetail.dimensions?.speech?.utterances?.length }}）</summary>
              <ul class="utterance-list">
                <li v-for="utterance in selectedDetail.dimensions?.speech?.utterances" :key="String(utterance.utterance_id ?? utterance.span?.start_ms ?? '')">
                  <span class="scene-span">{{ formatSpan(utterance.span) }}</span>
                  <span>{{ utterance.text || '（空）' }}</span>
                </li>
              </ul>
            </details>

            <details v-if="(selectedDetail.dimensions?.visual?.segments || []).length">
              <summary>画面片段与关键帧描述（{{ selectedDetail.dimensions?.visual?.segments?.length }}）</summary>
              <article v-for="segment in selectedDetail.dimensions?.visual?.segments" :key="segment.segment_id" class="segment-row">
                <div class="scene-head">
                  <span class="scene-id">{{ segment.segment_id }}</span>
                  <span class="scene-span">{{ formatSpan(segment.span) }}</span>
                </div>
                <p v-for="frame in segment.frames || []" :key="frame.ref || frame.timestamp_ms" class="frame-line">
                  <span class="scene-span">{{ formatSpan({ start_ms: frame.timestamp_ms ?? null, end_ms: frame.timestamp_ms ?? null }) }}</span>
                  {{ frame.description }}
                </p>
                <p v-for="change in segment.changes || []" :key="change.change_id" class="frame-line">
                  <span class="tag tag--soft">变化</span>
                  <span v-if="change.span">[{{ formatSpan(change.span) }}]</span> {{ change.description }}
                </p>
              </article>
            </details>

            <details v-if="(selectedDetail.dimensions?.audio?.events || []).length">
              <summary>声音事件（{{ selectedDetail.dimensions?.audio?.events?.length }}）</summary>
              <ul class="utterance-list">
                <li v-for="event in selectedDetail.dimensions?.audio?.events" :key="event.event_id">
                  <span class="scene-span">{{ formatSpan(event.span) }}</span>
                  <span>{{ event.label }}</span>
                </li>
              </ul>
            </details>
            <p v-if="(selectedDetail.dimensions?.audio?.events || []).length === 0" class="android-note">
              本机不含环境声分类模型（CED），声音事件列表为空；语音识别与画面分析不受影响。
            </p>
          </template>
        </div>
      </section>

      <section class="android-card">
        <h2 class="android-card-title">语义检索</h2>
        <p class="android-card-desc">用一句话描述想看的内容，在已完成的画面、场景、台词与关键瞬间中检索（需要向量模型）。</p>
        <div class="search-row">
          <input
            v-model="searchQuery"
            class="search-input"
            type="search"
            enterkeyhint="search"
            maxlength="500"
            placeholder="例如：主角在厨房做饭、海边日落"
            @keyup.enter="doSearch"
          />
          <button type="button" class="android-btn android-btn--primary" :disabled="searchLoading" @click="doSearch">
            {{ searchLoading ? '搜索中…' : '搜索' }}
          </button>
        </div>
        <p v-if="searchError" class="android-error">{{ searchError }}</p>
        <div v-else-if="searchPerformed && searchResults.length === 0" class="android-note">没有找到相关片段，换个说法试试。</div>
        <div v-else-if="searchResults.length" class="search-results">
          <button
            v-for="(result, index) in searchResults"
            :key="result.run_id + '-' + result.ref + '-' + index"
            type="button"
            class="search-item"
            @click="openSearchResult(result)"
          >
            <div class="search-item-head">
              <span class="tag tag--strong">{{ kindLabel(result.kind) }}</span>
              <span class="scene-span">{{ result.media_file_name }}</span>
              <span class="scene-span">{{ result.metadata?.media_type === 'image' ? '整张图片' : formatSpan(result.span) }}</span>
              <span class="scene-span">相似度 {{ formatScore(result.score) }}</span>
            </div>
            <p class="search-text">{{ result.text }}</p>
          </button>
        </div>
      </section>

      <section class="android-card next-card">
        <h2 class="android-card-title">下一步</h2>
        <p class="android-card-desc">导演/剪辑 Agent 与时间线将在 P3 接入；本阶段的分析索引和检索结果将直接供其读取。</p>
        <div class="android-actions">
          <button type="button" class="android-btn" @click="goEditor">查看剪辑占位</button>
          <RouterLink class="android-btn" to="/settings">模型设置</RouterLink>
        </div>
      </section>
    </template>
  </div>
</template>

<style scoped>
.analysis-page {
  max-width: 900px;
  margin: 0 auto;
}

.loading-card,
.loading-inline {
  display: flex;
  align-items: center;
  gap: 10px;
  color: var(--android-muted);
  font-size: 13px;
}

.loading-inline {
  margin-top: 12px;
}

.section-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.section-head .android-btn {
  flex: none;
}

.batch-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 12px;
  font-size: 12px;
  color: #5a5142;
}

.batch-summary span {
  padding: 4px 9px;
  border-radius: 999px;
  background: rgba(200, 138, 61, 0.12);
}

.run-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-top: 14px;
}

.run-row {
  border: 1px solid var(--android-line);
  border-radius: 14px;
  padding: 12px;
  background: #fffdf9;
}

.run-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.run-title-wrap {
  min-width: 0;
}

.run-name {
  margin: 0;
  font-size: 13px;
  font-weight: 650;
  word-break: break-all;
}

.run-kind {
  margin: 2px 0 0;
  color: var(--android-muted);
  font-size: 11px;
}

.status-badge {
  flex: none;
  padding: 3px 9px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 700;
  background: rgba(117, 111, 100, 0.12);
  color: #5b5448;
}

.status-badge.is-active {
  background: rgba(200, 138, 61, 0.18);
  color: #8a5618;
}

.status-badge.is-done {
  background: rgba(46, 122, 75, 0.14);
  color: #24603c;
}

.status-badge.is-ready {
  background: rgba(46, 110, 140, 0.14);
  color: #235a72;
}

.status-badge.is-error {
  background: rgba(179, 59, 46, 0.14);
  color: var(--android-danger);
}

.progress-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 10px;
}

.progress-bar {
  flex: 1;
  height: 6px;
  border-radius: 999px;
  background: rgba(40, 32, 20, 0.08);
  overflow: hidden;
}

.progress-bar span {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: #c88a3d;
  transition: width 0.25s ease;
}

.progress-value {
  flex: none;
  font-size: 11px;
  color: var(--android-muted);
  font-variant-numeric: tabular-nums;
}

.run-message {
  margin: 7px 0 0;
  font-size: 12px;
  color: #4d463a;
}

.run-error {
  margin: 6px 0 0;
  word-break: break-word;
}

.warning-list {
  margin: 6px 0 0;
  padding-left: 18px;
  color: #7a612e;
  font-size: 11px;
  line-height: 1.6;
}

.run-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 10px;
}

.result-card {
  margin-top: 12px;
}

.overall-block {
  margin-top: 12px;
}

.overall-title {
  margin: 0;
  font-size: 18px;
  line-height: 1.35;
}

.overall-line {
  margin: 6px 0 0;
  color: #8c5618;
  font-size: 13px;
  font-weight: 600;
}

.overall-summary {
  margin: 8px 0 0;
  font-size: 13px;
  line-height: 1.75;
  color: #2f2a23;
  white-space: pre-wrap;
}

.tag-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 9px;
}

.tag {
  display: inline-flex;
  align-items: center;
  padding: 3px 8px;
  border-radius: 999px;
  font-size: 11px;
  background: rgba(37, 31, 22, 0.06);
  color: #514a3e;
}

.tag--strong {
  background: #1f1c18;
  color: #f7ecd9;
}

.tag--soft {
  background: rgba(200, 138, 61, 0.14);
  color: #8a5618;
}

.stat-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
  margin: 14px 0 0;
}

.stat-grid div {
  padding: 9px 6px;
  border-radius: 12px;
  background: rgba(246, 239, 226, 0.9);
  border: 1px solid var(--android-line);
  text-align: center;
}

.stat-grid dt {
  font-size: 11px;
  color: var(--android-muted);
}

.stat-grid dd {
  margin: 3px 0 0;
  font-size: 17px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.sub-title {
  margin: 18px 0 8px;
  font-size: 13px;
  font-weight: 700;
}

.scene-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.scene-row,
.moment-row,
.segment-row {
  padding: 10px 11px;
  border-radius: 12px;
  background: rgba(250, 246, 238, 0.95);
  border: 1px solid var(--android-line);
}

.moment-row + .moment-row,
.segment-row + .segment-row {
  margin-top: 8px;
}

.scene-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: 12px;
}

.scene-id {
  font-weight: 700;
  color: #8a5618;
}

.scene-span {
  color: var(--android-muted);
  font-size: 11px;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.scene-summary {
  margin: 6px 0 0;
  font-size: 13px;
  line-height: 1.65;
}

.detail-block {
  margin-top: 16px;
  border-top: 1px dashed var(--android-line);
  padding-top: 12px;
}

details {
  border-radius: 12px;
  background: rgba(250, 246, 238, 0.75);
  border: 1px solid var(--android-line);
  padding: 8px 11px;
}

details + details {
  margin-top: 8px;
}

details summary {
  cursor: pointer;
  font-size: 13px;
  font-weight: 700;
  color: #3b342a;
  padding: 4px 0;
  list-style-position: inside;
}

.detail-paragraph {
  margin: 8px 0 0;
  font-size: 13px;
  line-height: 1.7;
  white-space: pre-wrap;
}

.detail-list {
  margin-top: 10px;
}

.detail-label {
  margin: 0 0 4px;
  font-size: 12px;
  font-weight: 700;
  color: #514a3e;
}

.detail-list ul,
.utterance-list {
  margin: 0;
  padding-left: 18px;
  font-size: 12px;
  line-height: 1.65;
  color: #3b342a;
}

.utterance-list {
  margin-top: 8px;
  list-style: none;
  padding-left: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.utterance-list li {
  display: flex;
  gap: 8px;
  align-items: flex-start;
}

.frame-line {
  margin: 6px 0 0;
  font-size: 12px;
  line-height: 1.6;
  color: #3b342a;
}

.search-row {
  display: flex;
  gap: 8px;
  margin-top: 11px;
}

.search-input {
  flex: 1;
  min-width: 0;
  border: 1px solid var(--android-line);
  border-radius: 13px;
  padding: 10px 12px;
  font: inherit;
  font-size: 13px;
  background: #fffdf9;
  color: var(--android-ink);
  outline: none;
}

.search-input:focus {
  border-color: rgba(200, 138, 61, 0.7);
  box-shadow: 0 0 0 2px rgba(200, 138, 61, 0.18);
}

.search-results {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: 12px;
}

.search-item {
  appearance: none;
  text-align: left;
  font: inherit;
  border: 1px solid var(--android-line);
  border-radius: 12px;
  padding: 10px 11px;
  background: #fffdf9;
  cursor: pointer;
  -webkit-tap-highlight-color: transparent;
}

.search-item:active {
  transform: scale(0.99);
}

.search-item-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.search-text {
  margin: 6px 0 0;
  font-size: 12px;
  line-height: 1.65;
  color: #3b342a;
  white-space: pre-wrap;
}

.next-card {
  margin-top: 12px;
}

.next-actions {
  margin-top: 10px;
}

.android-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

@media (max-width: 380px) {
  .stat-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
