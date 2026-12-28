<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { apiClient, extractErrorMessage } from '@/api/client'
import { useProjectStore } from '@/stores/projects'

import { getMobileSettings, type MobileModelSettings } from '../api'

interface TimelineItem {
  id: string
  kind: string
  track_id: string
  timeline_start_ms: number
  duration_ms: number
  end_ms: number
  enabled: boolean
  beat_id?: string
  name?: string
  asset_id?: string
  asset_name?: string
  asset_type?: string
  source_in_ms?: number
  source_out_ms?: number
  speed?: number
  content?: string
  role?: string
  style?: Record<string, any>
  provenance?: { created_by?: string; updated_by?: string | null }
}

interface TimelineTrack {
  id: string
  type: string
  name: string
  index: number
  item_count: number
  items: TimelineItem[]
}

interface StoryboardBeat {
  id: string
  order: number
  purpose: string
  duration_range_ms?: number[]
  landed_clips?: number
}

interface TimelineStoryboard {
  id: string
  revision: number
  name: string
  target_duration_ms: number
  brief?: string
  beats?: StoryboardBeat[]
}

interface EditingProjection {
  project_id: string
  name: string
  revision: number
  updated_at: string
  is_draft: boolean
  draft_id: string | null
  duration_ms: number
  sequence: {
    id: string
    name: string
    revision: number
    duration_ms: number
    locked: boolean
    storyboard: TimelineStoryboard | null
    tracks: TimelineTrack[]
  } | null
  assets: { asset_id: string; media_id?: string | null; name: string; type: string; duration_ms: number | null; analysis_status: string }[]
  counts: { video_clips: number; audio_clips: number; text_items: number; items: number }
}

interface AgentMessage {
  id: string
  role: string
  text: string
  structured?: Record<string, any>
  artifact_ids?: string[]
  created_at: string
}

interface AgentTurn {
  turn_id: string
  status: string
  stage: string | null
  draft_id: string | null
  result?: Record<string, any>
  error_code?: string | null
  error_message?: string | null
}

interface AgentEvent {
  seq: number
  event: string
  from_state?: string
  to_state?: string
  payload?: Record<string, any>
  at?: string
}

interface RenderJob {
  render_id: string
  project_id: string
  status: string
  progress: number
  message: string
  options?: { bgm?: boolean; subtitles?: boolean }
  output_path?: string | null
  file_url?: string | null
  file_size_bytes?: number | null
  duration_ms?: number | null
  width?: number | null
  height?: number | null
  video_mime_type?: string | null
  audio_mime_type?: string | null
  video_encoder?: string | null
  audio_encoder?: string | null
  error?: string | null
  error_code?: string | null
  warnings?: string[]
  created_at: string
  started_at?: string | null
  finished_at?: string | null
}

interface CompatCheckResponse {
  available: boolean
  result: {
    ok: boolean
    device?: string
    sdk?: number
    release?: string
    width?: number
    height?: number
    error?: string | null
    at?: string
  } | null
}

const route = useRoute()
const router = useRouter()
const store = useProjectStore()

const projectId = computed(() => String(route.params.projectId || ''))
const project = computed(() =>
  store.currentProject && store.currentProject.id === projectId.value ? store.currentProject : null,
)

const loading = ref(true)
const loadError = ref('')
const actionError = ref('')
const notice = ref('')
const settings = ref<MobileModelSettings | null>(null)

const projection = ref<EditingProjection | null>(null)
const draftId = ref<string | null>(null)
const sessionActiveDraft = ref<string | null>(null)
const sessionId = ref('')
const messages = ref<AgentMessage[]>([])
const inputText = ref('')
const sending = ref(false)
const turn = ref<AgentTurn | null>(null)
const steps = ref<AgentEvent[]>([])
const lastSeq = ref(0)
const draftBusy = ref(false)
const bgmEnabled = ref(true)
const renderJob = ref<RenderJob | null>(null)
const renderError = ref('')
const renderBusy = ref(false)
const compatCheck = ref<CompatCheckResponse | null>(null)
const fallbackOpen = ref(false)
const fallbackPlaying = ref(false)
const fallbackClipIndex = ref(0)
const fallbackGlobalMs = ref(0)
const fallbackVideo = ref<HTMLVideoElement | null>(null)
const fallbackAudio = ref<HTMLAudioElement | null>(null)

let pollTimer: ReturnType<typeof setInterval> | null = null
let polling = false
let renderPollTimer: ReturnType<typeof setInterval> | null = null
let renderPolling = false

const suggestions = [
  '按分析结果剪一个 15 秒左右的成片，并加上字幕',
  '按精确镜头表剪：只用分析好的视频，从头开始剪 10 秒',
  '删掉第一个片段',
]

const missingAgentPurposes = computed(() => {
  if (!settings.value) return []
  return settings.value.purposes.filter((p) => ['director', 'editor'].includes(p.purpose) && !p.configured).map((p) => p.label)
})

const turnActive = computed(() => !!turn.value && ['queued', 'running'].includes(turn.value.status))
const busy = computed(() => sending.value || turnActive.value)

const tracksWithItems = computed(() =>
  (projection.value?.sequence?.tracks ?? []).filter((track) => (track.items?.length ?? 0) > 0),
)
const videoTrack = computed(() => projection.value?.sequence?.tracks?.find((t) => t.type === 'video') ?? null)
const subtitleTrack = computed(() => projection.value?.sequence?.tracks?.find((t) => t.type === 'subtitle') ?? null)
const timelineDuration = computed(() => Math.max(1, projection.value?.duration_ms ?? 0))
const hasTimeline = computed(() => (projection.value?.counts?.items ?? 0) > 0)
const renderActive = computed(() => !!renderJob.value && ['queued', 'running'].includes(renderJob.value.status))
const renderStatusLabel = computed(() => {
  const status = renderJob.value?.status || ''
  if (status === 'queued') return '排队中'
  if (status === 'running') return '导出中'
  if (status === 'succeeded') return '导出完成'
  if (status === 'failed') return '导出失败'
  if (status === 'cancelled') return '已取消'
  return status
})
const renderFileUrl = computed(() => {
  const job = renderJob.value
  if (!job || job.status !== 'succeeded' || !job.file_url) return ''
  return `${job.file_url}?v=${encodeURIComponent(job.finished_at || job.render_id)}`
})
const mediaIdByAsset = computed<Record<string, string>>(() => {
  const map: Record<string, string> = {}
  projection.value?.assets?.forEach((asset) => {
    if (asset.media_id) map[asset.asset_id] = asset.media_id
  })
  return map
})
const fallbackClips = computed(() =>
  (videoTrack.value?.items ?? []).filter(
    (item) => item.kind === 'clip' && item.enabled && item.asset_id && item.asset_type !== 'image',
  ),
)
const fallbackSubtitle = computed(() => {
  if (!fallbackOpen.value) return null
  const items = subtitleTrack.value?.items ?? []
  const ms = fallbackGlobalMs.value
  return items.find((item) => ms >= item.timeline_start_ms && ms < item.timeline_start_ms + item.duration_ms) || null
})
const storyboard = computed(() => projection.value?.sequence?.storyboard ?? null)
const activeDraftId = computed(() => draftId.value || sessionActiveDraft.value || '')

function formatClock(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000))
  const minutes = Math.floor(total / 60)
  const seconds = total % 60
  return `${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`
}

function formatSeconds(ms: number): string {
  return `${(ms / 1000).toFixed(1)} 秒`
}

function itemPosition(item: TimelineItem) {
  const total = timelineDuration.value
  return {
    left: `${Math.min(99, (item.timeline_start_ms / total) * 100)}%`,
    width: `${Math.max(1.5, Math.min(100, (item.duration_ms / total) * 100))}%`,
  }
}

function trackTypeLabel(type: string): string {
  if (type === 'video') return '视频轨'
  if (type === 'audio') return '音频轨'
  if (type === 'subtitle') return '字幕轨'
  return '叠加轨'
}

function roleLabel(role: string): string {
  return role === 'user' ? '你' : '导演'
}

function turnStatusText(current: AgentTurn | null): string {
  if (!current) return ''
  if (current.status === 'queued') return '排队中…'
  if (current.status === 'running') {
    return current.stage === 'editor' ? '剪辑执行中…' : '导演思考中…'
  }
  if (current.status === 'completed') return '已完成'
  if (current.status === 'failed') return '失败'
  if (current.status === 'cancelled') return '已取消'
  return current.status
}

function kindLabel(kind: string): string {
  if (kind === 'storyboard') return '故事板'
  if (kind === 'shot_list') return '镜头表'
  if (kind === 'instruction') return '修改指令'
  return kind || '产物'
}

function stageLabel(stage: unknown): string {
  if (stage === 'first_cut') return '粗剪'
  if (stage === 'instruction') return '局部修改'
  if (stage === 'director') return '导演'
  if (stage === 'editor') return '剪辑'
  return String(stage || '')
}

function eventText(ev: AgentEvent): string {
  const p = ev.payload || {}
  switch (ev.event) {
    case 'turn.started':
      return '开始处理你的消息'
    case 'director.step':
      return `导演第 ${p.step ?? '?'} 步：${p.action === 'tool' ? `调用 ${p.tool || '工具'}` : p.action === 'emit' ? `产出 ${p.tool || '产物'}` : p.action || '决策'}${p.reason ? `（${p.reason}）` : ''}`
    case 'director.tool':
      return `导演调用 ${p.tool || '工具'} · ${p.ok ? '成功' : '失败'}`
    case 'director.emit_invalid':
      return `导演产物未通过校验：${p.message || p.code || ''}`
    case 'artifact.created':
      return `导演产出${kindLabel(String(p.kind || ''))}：${p.human_summary || ''}`
    case 'draft.storyboard_attached':
      return `故事板已写入草稿（${p.beats ?? 0} 个段落）`
    case 'editor.stage.started':
      return `剪辑开始：${stageLabel(p.stage)}`
    case 'editor.step':
      return `剪辑第 ${p.step ?? '?'} 步：${p.action === 'tool' ? `调用 ${p.tool || '工具'}` : p.action || '决策'}${p.reason ? `（${p.reason}）` : ''}`
    case 'editor.tool':
      return `剪辑调用 ${p.tool || '工具'} · ${p.ok ? '成功' : '失败'}`
    case 'editor.tool_error':
      return `剪辑工具报错：${p.message || p.code || ''}`
    case 'draft.updated':
      return `草稿已更新（第 ${p.revision ?? '?'} 版）`
    case 'editor.stage.report':
      return `剪辑阶段报告：${p.summary || '已完成'}`
    case 'subtitles.generated':
      return `按分析台词生成字幕 ${p.created ?? 0} 条（跳过 ${p.skipped ?? 0} 条）`
    case 'draft.ready':
      return `草稿就绪：${p.summary || ''}`
    case 'turn.completed':
      return '任务完成'
    case 'turn.failed':
      return `任务失败：${p.error_message || p.error_code || ''}`
    case 'turn.cancel_requested':
      return '已请求取消'
    case 'turn.cancelled':
      return '任务已取消'
    default:
      return ev.event
  }
}

async function apiGet<T>(url: string): Promise<T> {
  const { data } = await apiClient.get<T>(url)
  return data
}

async function apiPost<T>(url: string, body?: unknown): Promise<T> {
  const { data } = await apiClient.post<T>(url, body ?? {})
  return data
}

function stopPolling() {
  if (pollTimer !== null) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

function startPolling() {
  stopPolling()
  pollTimer = setInterval(() => {
    void pollOnce()
  }, 1200)
}

function isTerminal(status: string): boolean {
  return ['completed', 'failed', 'cancelled'].includes(status)
}

async function pollOnce() {
  const current = turn.value
  if (!current || polling) return
  polling = true
  try {
    const job = await apiGet<AgentTurn>(`/projects/${projectId.value}/agent/turns/${current.turn_id}`)
    turn.value = job
    const ev = await apiGet<{ events: AgentEvent[] }>(
      `/projects/${projectId.value}/agent/turns/${current.turn_id}/events?since_seq=${lastSeq.value}`,
    )
    for (const item of ev.events) {
      lastSeq.value = Math.max(lastSeq.value, item.seq)
      steps.value = [...steps.value, item]
    }
    if (isTerminal(job.status)) {
      stopPolling()
      if (job.status === 'failed') actionError.value = job.error_message || 'AI 任务失败'
      if (job.status === 'cancelled') notice.value = '已取消本次 AI 任务'
      await refreshFromServer()
    }
  } catch {
    // transient local-server hiccup: keep polling
  } finally {
    polling = false
  }
}

async function loadProjection(targetDraft: string | null) {
  const url = targetDraft
    ? `/projects/${projectId.value}/editing/project?draft_id=${encodeURIComponent(targetDraft)}`
    : `/projects/${projectId.value}/editing/project`
  const data = await apiGet<EditingProjection>(url)
  projection.value = data
  draftId.value = data.is_draft ? data.draft_id : null
}

async function refreshFromServer() {
  if (!sessionId.value) return
  const data = await apiGet<{
    session_id: string
    active_draft_id: string | null
    current_turn_id: string | null
    messages: AgentMessage[]
  }>(`/projects/${projectId.value}/agent/sessions/${sessionId.value}/messages`)
  messages.value = data.messages
  sessionActiveDraft.value = data.active_draft_id
  await loadProjection(data.active_draft_id || null)
}

async function init() {
  loading.value = true
  loadError.value = ''
  try {
    const session = await apiPost<{ session_id: string; active_draft_id: string | null; current_turn_id: string | null }>(
      `/projects/${projectId.value}/agent/sessions`,
    )
    sessionId.value = session.session_id
    await refreshFromServer()
    const data = await apiGet<{ current_turn_id: string | null }>(
      `/projects/${projectId.value}/agent/sessions/${session.session_id}/messages`,
    )
    if (data.current_turn_id) {
      const job = await apiGet<AgentTurn>(`/projects/${projectId.value}/agent/turns/${data.current_turn_id}`)
      if (!isTerminal(job.status)) {
        turn.value = job
        steps.value = []
        lastSeq.value = 0
        const ev = await apiGet<{ events: AgentEvent[] }>(
          `/projects/${projectId.value}/agent/turns/${job.turn_id}/events?since_seq=0`,
        )
        for (const item of ev.events) {
          lastSeq.value = Math.max(lastSeq.value, item.seq)
          steps.value = [...steps.value, item]
        }
        startPolling()
      }
    }
  } catch (error) {
    loadError.value = extractErrorMessage(error)
  } finally {
    loading.value = false
  }
}

async function send() {
  const text = inputText.value.trim()
  if (!text || busy.value || !sessionId.value) return
  actionError.value = ''
  notice.value = ''
  sending.value = true
  const clientMessageId = `c${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`
  try {
    const res = await apiPost<{ turn_id: string; session_id: string; status: string; duplicate: boolean }>(
      `/projects/${projectId.value}/agent/sessions/${sessionId.value}/messages`,
      { text, client_message_id: clientMessageId },
    )
    inputText.value = ''
    steps.value = []
    lastSeq.value = 0
    turn.value = { turn_id: res.turn_id, status: res.status, stage: null, draft_id: null }
    messages.value = [
      ...messages.value,
      { id: `local-${clientMessageId}`, role: 'user', text, created_at: new Date().toISOString() },
    ]
    startPolling()
  } catch (error) {
    actionError.value = extractErrorMessage(error)
  } finally {
    sending.value = false
  }
}

async function cancelTurn() {
  const current = turn.value
  if (!current || !turnActive.value) return
  try {
    const job = await apiPost<AgentTurn>(`/projects/${projectId.value}/agent/turns/${current.turn_id}/cancel`)
    turn.value = job
    notice.value = '已请求取消，等待任务停止…'
  } catch (error) {
    actionError.value = extractErrorMessage(error)
  }
}

async function keepDraft() {
  const id = activeDraftId.value
  if (!id || draftBusy.value) return
  draftBusy.value = true
  actionError.value = ''
  notice.value = ''
  try {
    await apiPost<{ kept: boolean; revision: number }>(`/projects/${projectId.value}/agent/drafts/${id}/keep`)
    notice.value = '已保留草稿并写入时间线'
    sessionActiveDraft.value = null
    await refreshFromServer()
  } catch (error) {
    actionError.value = extractErrorMessage(error)
  } finally {
    draftBusy.value = false
  }
}

async function discardDraft() {
  const id = activeDraftId.value
  if (!id || draftBusy.value) return
  draftBusy.value = true
  actionError.value = ''
  notice.value = ''
  try {
    await apiPost<{ discarded: boolean }>(`/projects/${projectId.value}/agent/drafts/${id}/discard`)
    notice.value = '已丢弃 AI 草稿，时间线保持原样'
    sessionActiveDraft.value = null
    await refreshFromServer()
  } catch (error) {
    actionError.value = extractErrorMessage(error)
  } finally {
    draftBusy.value = false
  }
}

function useSuggestion(text: string) {
  inputText.value = text
}

function formatBytes(bytes: number): string {
  if (!bytes) return '0 B'
  if (bytes >= 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MB`
  return `${(bytes / 1024).toFixed(0)} KB`
}

function stopRenderPolling() {
  if (renderPollTimer !== null) {
    clearInterval(renderPollTimer)
    renderPollTimer = null
  }
}

function startRenderPolling() {
  if (renderPollTimer !== null) return
  renderPollTimer = setInterval(() => {
    void pollRenderOnce()
  }, 1000)
}

async function pollRenderOnce() {
  const current = renderJob.value
  if (!current || renderPolling) return
  renderPolling = true
  try {
    const job = await apiGet<RenderJob>(`/projects/${projectId.value}/renders/${current.render_id}`)
    renderJob.value = job
    if (!['queued', 'running'].includes(job.status)) {
      stopRenderPolling()
      if (job.status === 'failed') renderError.value = job.error || '导出失败'
      if (job.status === 'cancelled') notice.value = '已取消导出'
      if (job.status === 'succeeded') {
        notice.value = `导出完成：${job.width || ''}×${job.height || ''} · ${formatBytes(job.file_size_bytes || 0)}`
      }
    }
  } catch {
    // transient local-server hiccup: keep polling
  } finally {
    renderPolling = false
  }
}

async function loadRenders() {
  try {
    const jobs = await apiGet<RenderJob[]>(`/projects/${projectId.value}/renders`)
    if (jobs.length) {
      const latest = jobs[0]
      if (!renderJob.value || renderJob.value.render_id !== latest.render_id || renderActive.value) {
        renderJob.value = latest
      }
      if (renderActive.value) startRenderPolling()
    }
  } catch {
    // ignore initial list failure
  }
}

async function startExport() {
  if (renderBusy.value || renderActive.value) return
  renderBusy.value = true
  renderError.value = ''
  notice.value = ''
  try {
    const job = await apiPost<RenderJob>(`/projects/${projectId.value}/renders`, { bgm: bgmEnabled.value, subtitles: true })
    renderJob.value = job
    startRenderPolling()
  } catch (error) {
    renderError.value = extractErrorMessage(error)
  } finally {
    renderBusy.value = false
  }
}

async function cancelExport() {
  const current = renderJob.value
  if (!current || !renderActive.value) return
  try {
    renderJob.value = await apiPost<RenderJob>(`/projects/${projectId.value}/renders/${current.render_id}/cancel`)
  } catch (error) {
    renderError.value = extractErrorMessage(error)
  }
}

async function loadCompatCheck() {
  try {
    compatCheck.value = await apiGet<CompatCheckResponse>('/mobile/p4check')
  } catch {
    compatCheck.value = null
  }
}

function openNativePreview() {
  const bridge = (window as any).SFNative
  if (bridge && typeof bridge.openPreview === 'function') {
    bridge.openPreview(projectId.value, bgmEnabled.value)
    notice.value = '已打开原生预览播放器（CompositionPlayer）'
  } else {
    fallbackOpen.value = true
    notice.value = '当前环境不支持原生预览，已切换网页预览'
  }
}

function openSelfCheck() {
  const bridge = (window as any).SFNative
  if (bridge && typeof bridge.openSelfCheck === 'function') {
    bridge.openSelfCheck()
    notice.value = '已打开 P4 播放兼容性自检'
  } else {
    actionError.value = '当前环境不支持原生自检'
  }
}

function toggleFallback() {
  if (fallbackOpen.value) {
    stopFallbackPlayback(true)
    fallbackOpen.value = false
  } else {
    fallbackOpen.value = true
  }
}

async function startFallbackPlayback() {
  const clips = fallbackClips.value
  const video = fallbackVideo.value
  if (!clips.length || !video) return
  if (fallbackPlaying.value) {
    video.pause()
    fallbackAudio.value?.pause()
    fallbackPlaying.value = false
    return
  }
  fallbackPlaying.value = true
  if (fallbackClipIndex.value >= clips.length) fallbackClipIndex.value = 0
  loadFallbackClip(fallbackClipIndex.value, true)
  const audio = fallbackAudio.value
  if (audio && bgmEnabled.value) {
    audio.volume = 1
    void audio.play().catch(() => undefined)
  }
}

function loadFallbackClip(index: number, autoplay: boolean) {
  const clips = fallbackClips.value
  const video = fallbackVideo.value
  if (!video || index < 0 || index >= clips.length) return
  const clip = clips[index]
  const mediaId = mediaIdByAsset.value[clip.asset_id || '']
  if (!mediaId) return
  fallbackClipIndex.value = index
  fallbackGlobalMs.value = clip.timeline_start_ms
  const url = `/api/projects/${projectId.value}/media/${mediaId}/content`
  const startSec = (clip.source_in_ms || 0) / 1000
  const begin = () => {
    try {
      video.currentTime = startSec
    } catch {
      // ignore seek race
    }
    if (autoplay) void video.play().catch(() => undefined)
  }
  video.onloadedmetadata = begin
  if (video.src.endsWith(url)) {
    if (video.readyState >= 1) begin()
  } else {
    video.src = url
    video.load()
  }
}

function onFallbackTimeUpdate() {
  const clips = fallbackClips.value
  const clip = clips[fallbackClipIndex.value]
  const video = fallbackVideo.value
  if (!clip || !video) return
  const sourceStart = (clip.source_in_ms || 0) / 1000
  const sourceEnd = (clip.source_out_ms || 0) / 1000
  fallbackGlobalMs.value = clip.timeline_start_ms + Math.max(0, (video.currentTime - sourceStart) * 1000)
  if (video.currentTime >= sourceEnd - 0.03) {
    if (fallbackClipIndex.value + 1 < clips.length) {
      loadFallbackClip(fallbackClipIndex.value + 1, true)
    } else {
      stopFallbackPlayback(true)
    }
  }
}

function stopFallbackPlayback(ended = false) {
  fallbackPlaying.value = false
  const video = fallbackVideo.value
  if (video) video.pause()
  fallbackAudio.value?.pause()
  if (ended) {
    fallbackClipIndex.value = 0
    fallbackGlobalMs.value = 0
  }
}

function restartFallback() {
  stopFallbackPlayback(true)
  if (fallbackVideo.value) fallbackVideo.value.currentTime = 0
  void startFallbackPlayback()
}

function fallbackSubtitleStyle(item: TimelineItem) {
  const pos = (item.style as any)?.position || {}
  const x = typeof pos.x_pct === 'number' ? pos.x_pct : 50
  const y = typeof pos.y_pct === 'number' ? pos.y_pct : 82
  return { left: `${x}%`, top: `${y}%` }
}

function goBack() {
  void router.push({ name: 'project-detail', params: { projectId: projectId.value } })
}

function handleResume() {
  if (turnActive.value) void pollOnce()
  else if (sessionId.value) void refreshFromServer().catch(() => undefined)
  void loadCompatCheck()
  if (renderActive.value) void pollRenderOnce()
}

onMounted(() => {
  window.addEventListener('storyforge:resume', handleResume)
  if (projectId.value) void store.loadProject(projectId.value)
  void getMobileSettings()
    .then((value) => {
      settings.value = value
    })
    .catch(() => undefined)
  void init()
  void loadRenders()
  void loadCompatCheck()
})

onBeforeUnmount(() => {
  stopPolling()
  stopRenderPolling()
  stopFallbackPlayback(true)
  window.removeEventListener('storyforge:resume', handleResume)
})
</script>

<template>
  <div class="android-page editor-page">
    <div class="android-page-head">
      <button type="button" class="android-back" @click="goBack">← 素材</button>
      <div>
        <h1 class="android-title">{{ project?.name || projection?.name || 'AI 剪辑' }}</h1>
        <p class="android-subtitle">AI 导演 / 剪辑 · 草稿时间线（EditingDocument 1.7）</p>
      </div>
    </div>

    <div v-if="missingAgentPurposes.length" class="android-banner">
      <span>还缺少模型配置：{{ missingAgentPurposes.join('、') }}。未配置时发送消息会失败并给出提示。</span>
      <RouterLink to="/settings">去设置</RouterLink>
    </div>
    <div v-else-if="settings" class="android-banner is-success">
      <span>导演与剪辑模型均已配置。</span>
      <RouterLink to="/settings">模型设置</RouterLink>
    </div>

    <p v-if="actionError" class="android-error">{{ actionError }}</p>
    <p v-if="notice" class="android-success">{{ notice }}</p>

    <div v-if="loading && !projection" class="android-card loading-card">
      <div class="android-spinner"></div>
      <span>正在读取时间线…</span>
    </div>
    <p v-else-if="loadError" class="android-error">{{ loadError }}</p>

    <template v-else>
      <section class="android-card">
        <div class="section-head">
          <div>
            <h2 class="android-card-title">时间线</h2>
            <p class="android-card-desc">
              草稿由 AI 生成，确认后再写入正式时间线；正式时间线保存在项目目录的 editing/project.json，可直接在 PC 端打开。
            </p>
          </div>
          <span v-if="projection?.is_draft" class="status-chip is-draft">AI 草稿</span>
          <span v-else class="status-chip">正式时间线</span>
        </div>

        <div v-if="projection" class="timeline-meta">
          <span>总时长 {{ formatSeconds(projection.duration_ms) }}</span>
          <span>视频片段 {{ projection.counts.video_clips }}</span>
          <span>字幕 {{ projection.counts.text_items }}</span>
          <span>第 {{ projection.revision }} 版</span>
        </div>

        <div v-if="projection?.is_draft && activeDraftId" class="draft-panel">
          <div class="draft-copy">
            <strong>这是 AI 草稿（尚未写入时间线）</strong>
            <span>保留后覆盖正式时间线并自动保存上一版快照；丢弃则正式时间线不变。</span>
          </div>
          <div class="draft-actions">
            <button type="button" class="android-btn android-btn--accent" :disabled="draftBusy" @click="keepDraft">保留到时间线</button>
            <button type="button" class="android-btn" :disabled="draftBusy" @click="discardDraft">丢弃</button>
          </div>
        </div>

        <div v-if="!hasTimeline" class="android-empty empty-block">
          <p class="android-empty-title">还没有时间线</p>
          <p class="android-empty-desc">
            先从「素材分析」完成素材分析，再在下方告诉导演你想怎么剪，例如「按分析结果剪一个 15 秒左右的成片，并加上字幕」。
          </p>
          <div class="android-actions">
            <RouterLink class="android-btn" :to="{ name: 'project-analysis', params: { projectId: projectId } }">去素材分析</RouterLink>
          </div>
        </div>

        <template v-else>
          <div v-if="storyboard" class="storyboard-block">
            <p class="storyboard-head">
              故事板「{{ storyboard.name }}」 · 目标 {{ formatSeconds(storyboard.target_duration_ms) }}
            </p>
            <div class="beat-chips">
              <span v-for="beat in storyboard.beats || []" :key="beat.id" class="beat-chip" :class="{ 'is-landed': (beat.landed_clips || 0) > 0 }">
                {{ beat.order }}. {{ beat.purpose }}
                <template v-if="beat.duration_range_ms && beat.duration_range_ms.length >= 2">
                  （{{ formatSeconds(beat.duration_range_ms[0]) }}–{{ formatSeconds(beat.duration_range_ms[1]) }}）
                </template>
                · {{ (beat.landed_clips || 0) > 0 ? `已落 ${beat.landed_clips} 段` : '未落地' }}
              </span>
            </div>
          </div>

          <div v-if="videoTrack && (videoTrack.items?.length ?? 0) > 0" class="timeline-bar-wrap">
            <div class="timeline-bar">
              <span
                v-for="(item, index) in videoTrack.items"
                :key="item.id"
                class="bar-clip"
                :class="{ 'is-disabled': !item.enabled }"
                :style="itemPosition(item)"
                :title="`${item.asset_name || item.asset_id} ${formatClock(item.timeline_start_ms)}–${formatClock(item.end_ms)}`"
              >
                {{ index + 1 }}
              </span>
            </div>
            <div v-if="subtitleTrack && (subtitleTrack.items?.length ?? 0) > 0" class="timeline-bar subtitle-bar">
              <span
                v-for="item in subtitleTrack.items"
                :key="item.id"
                class="bar-text"
                :style="itemPosition(item)"
                :title="item.content"
              ></span>
            </div>
          </div>

          <div v-for="track in tracksWithItems" :key="track.id" class="track-block">
            <p class="track-head">{{ track.name }} · {{ trackTypeLabel(track.type) }}（{{ track.items.length }}）</p>
            <ul class="track-items">
              <li v-for="item in track.items" :key="item.id" class="track-item">
                <template v-if="item.kind === 'clip'">
                  <span class="item-time">{{ formatClock(item.timeline_start_ms) }}–{{ formatClock(item.end_ms) }}</span>
                  <span class="item-main">{{ item.asset_name || item.asset_id }}</span>
                  <span class="item-sub">源 {{ formatClock(item.source_in_ms || 0) }}–{{ formatClock(item.source_out_ms || 0) }}</span>
                  <span v-if="item.beat_id" class="item-chip">beat</span>
                  <span v-if="(item.speed || 1) !== 1" class="item-chip">{{ item.speed }}×</span>
                </template>
                <template v-else>
                  <span class="item-time">{{ formatClock(item.timeline_start_ms) }}–{{ formatClock(item.end_ms) }}</span>
                  <span class="item-main">{{ item.content }}</span>
                  <span v-if="item.role && item.role !== 'subtitle'" class="item-chip">{{ item.role }}</span>
                </template>
              </li>
            </ul>
          </div>
        </template>
      </section>

      <section class="android-card">
        <div class="section-head">
          <div>
            <h2 class="android-card-title">预览与导出（720p）</h2>
            <p class="android-card-desc">
              用原生 Media3 CompositionPlayer 预览当前时间线，并导出 720p MP4（H.264 + AAC）。有正式时间线或已保留的草稿后可用。
            </p>
          </div>
        </div>

        <div class="render-toolbar">
          <label class="render-option">
            <input v-model="bgmEnabled" type="checkbox" />
            <span>内置 BGM（自制免版权，循环铺底）</span>
          </label>
          <div class="render-actions">
            <button type="button" class="android-btn android-btn--primary" :disabled="!hasTimeline" @click="openNativePreview">原生预览</button>
            <button type="button" class="android-btn" @click="toggleFallback">{{ fallbackOpen ? '关闭网页预览' : '网页预览（降级）' }}</button>
            <button type="button" class="android-btn" :disabled="!hasTimeline || renderActive || renderBusy" @click="startExport">
              {{ renderBusy ? '提交中…' : renderActive ? '导出中…' : '导出 720p' }}
            </button>
            <button v-if="renderActive" type="button" class="android-btn android-btn--danger" @click="cancelExport">取消导出</button>
          </div>
        </div>

        <p v-if="!hasTimeline" class="fallback-note">时间线为空，先让 AI 剪出草稿并「保留到时间线」。</p>

        <div v-if="renderJob" class="render-status">
          <div class="render-status-head">
            <span class="render-badge" :class="'is-' + renderJob.status">{{ renderStatusLabel }}</span>
            <span class="render-message">{{ renderJob.message || renderJob.error_code || '' }}</span>
            <span v-if="renderJob.status === 'running'" class="render-pct">{{ renderJob.progress }}%</span>
          </div>
          <div v-if="renderActive" class="render-progress">
            <div class="render-progress-bar" :style="{ width: Math.max(0, Math.min(100, renderJob.progress)) + '%' }"></div>
          </div>
          <div v-if="renderJob.status === 'succeeded'" class="render-meta">
            <span>{{ renderJob.width || '?' }}×{{ renderJob.height || '?' }}</span>
            <span>{{ formatSeconds(renderJob.duration_ms || 0) }}</span>
            <span>{{ formatBytes(renderJob.file_size_bytes || 0) }}</span>
            <span>{{ (renderJob.video_mime_type || '').replace('video/', '') }} / {{ (renderJob.audio_mime_type || '').replace('audio/', '') }}</span>
            <span v-if="renderJob.video_encoder">{{ renderJob.video_encoder }}</span>
            <span v-if="renderJob.audio_encoder">{{ renderJob.audio_encoder }}</span>
          </div>
          <p v-if="renderJob.error" class="android-error">
            {{ renderJob.error }}{{ renderJob.error_code ? '（' + renderJob.error_code + '）' : '' }}
          </p>
          <ul v-if="(renderJob.warnings || []).length" class="render-warnings">
            <li v-for="(w, i) in renderJob.warnings" :key="i">{{ w }}</li>
          </ul>
          <video v-if="renderFileUrl" class="render-video" :src="renderFileUrl" controls playsinline preload="metadata"></video>
        </div>
        <p v-if="renderError" class="android-error">{{ renderError }}</p>

        <div v-if="fallbackOpen" class="fallback-panel">
          <p class="fallback-note">
            网页预览为降级方案：按视频轨顺序在 WebView 里依次播放视频片段并叠加字幕与 BGM（忽略空隙与非视频素材），仅用于快速检查内容。
          </p>
          <div class="fallback-stage">
            <video
              ref="fallbackVideo"
              class="fallback-video"
              playsinline
              muted
              preload="metadata"
              @timeupdate="onFallbackTimeUpdate"
              @ended="onFallbackTimeUpdate"
            ></video>
            <div
              v-if="fallbackSubtitle"
              class="fallback-subtitle"
              :style="fallbackSubtitleStyle(fallbackSubtitle)"
            >
              {{ fallbackSubtitle.content }}
            </div>
          </div>
          <audio v-if="bgmEnabled" ref="fallbackAudio" src="/api/mobile/bgm/file" loop preload="auto"></audio>
          <div class="fallback-controls">
            <button
              type="button"
              class="android-btn android-btn--sm android-btn--primary"
              :disabled="!fallbackClips.length"
              @click="startFallbackPlayback"
            >
              {{ fallbackPlaying ? '暂停' : '播放' }}
            </button>
            <button type="button" class="android-btn android-btn--sm" :disabled="!fallbackClips.length" @click="restartFallback">
              从头播放
            </button>
            <span class="android-note">
              片段 {{ fallbackClips.length ? fallbackClipIndex + 1 : 0 }}/{{ fallbackClips.length }} ·
              {{ formatClock(fallbackGlobalMs) }} / {{ formatClock(projection?.duration_ms || 0) }}
            </span>
          </div>
        </div>
      </section>

      <section class="android-card">
        <div class="section-head">
          <div>
            <h2 class="android-card-title">P4 播放兼容性自检</h2>
            <p class="android-card-desc">
              用 CompositionPlayer 播放合成样例（裁切拼接 + 图片 + BGM + 字幕），确认本机原生播放链路可用。
            </p>
          </div>
          <button type="button" class="android-btn android-btn--sm" @click="openSelfCheck">运行自检</button>
        </div>
        <div class="compat-line">
          <template v-if="compatCheck?.available && compatCheck.result">
            <span class="render-badge" :class="compatCheck.result.ok ? 'is-succeeded' : 'is-failed'">
              {{ compatCheck.result.ok ? '自检通过' : '自检失败' }}
            </span>
            <span>
              {{ compatCheck.result.device || '未知设备' }} · SDK {{ compatCheck.result.sdk ?? '?' }} ·
              {{ compatCheck.result.width || '?' }}×{{ compatCheck.result.height || '?' }}
            </span>
          </template>
          <span v-else class="android-note">尚未运行自检（自检完成后会自动显示最近结果）。</span>
        </div>
        <p v-if="compatCheck?.result?.error" class="android-error">{{ compatCheck.result.error }}</p>
        <p v-if="compatCheck?.result?.at" class="android-note">最近自检：{{ compatCheck.result.at }}</p>
      </section>

      <section class="android-card">
        <div class="section-head">
          <div>
            <h2 class="android-card-title">AI 导演 / 剪辑</h2>
            <p class="android-card-desc">
              导演先理解你的意图并产出故事板、镜头表或修改指令；剪辑再把它落成草稿时间线。支持「重剪一个成片」「精确镜头表」「删掉/调整某个片段」等说法。
            </p>
          </div>
        </div>

        <div v-if="!messages.length" class="suggestions">
          <p class="android-note">可以直接点一句试试：</p>
          <button v-for="(item, index) in suggestions" :key="index" type="button" class="suggestion-chip" @click="useSuggestion(item)">
            {{ item }}
          </button>
        </div>

        <div v-if="messages.length" class="chat-list">
          <div v-for="msg in messages" :key="msg.id" class="chat-row" :class="msg.role === 'user' ? 'is-user' : 'is-assistant'">
            <span class="chat-role">{{ roleLabel(msg.role) }}</span>
            <div class="chat-bubble">
              <p class="chat-text">{{ msg.text }}</p>
              <ul v-if="msg.structured?.type === 'question' && Array.isArray(msg.structured?.question?.options)" class="question-options">
                <li v-for="(opt, i) in msg.structured.question.options" :key="i">{{ opt }}</li>
              </ul>
            </div>
          </div>
        </div>

        <div v-if="turn && (turnActive || steps.length)" class="turn-panel">
          <div class="turn-head">
            <div class="turn-status">
              <span v-if="turnActive" class="android-spinner"></span>
              <span>{{ turnStatusText(turn) }}</span>
            </div>
            <button v-if="turnActive" type="button" class="android-btn android-btn--sm android-btn--danger" @click="cancelTurn">取消</button>
          </div>
          <details v-if="steps.length" class="steps" :open="turnActive">
            <summary>执行过程（{{ steps.length }}）</summary>
            <ol class="step-list">
              <li v-for="ev in steps" :key="ev.seq">{{ eventText(ev) }}</li>
            </ol>
          </details>
        </div>

        <div class="composer">
          <textarea
            v-model="inputText"
            class="android-input composer-input"
            rows="2"
            maxlength="20000"
            placeholder="告诉导演你想怎么剪，例如：按分析结果剪一个 15 秒左右的成片，并加上字幕"
            :disabled="busy"
            @keydown.enter.exact.prevent="send"
          ></textarea>
          <div class="composer-actions">
            <span class="android-note">Enter 发送 · Shift+Enter 换行</span>
            <button type="button" class="android-btn android-btn--primary" :disabled="busy || !inputText.trim()" @click="send">
              {{ sending ? '发送中…' : turnActive ? '执行中…' : '发送' }}
            </button>
          </div>
        </div>
      </section>
    </template>
  </div>
</template>

<style scoped>
.editor-page {
  max-width: 900px;
  margin: 0 auto;
}

.loading-card {
  display: flex;
  align-items: center;
  gap: 10px;
  color: var(--android-muted);
  font-size: 13px;
}

.section-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.status-chip {
  flex: none;
  padding: 4px 10px;
  border-radius: 999px;
  font-size: 12px;
  background: rgba(46, 122, 75, 0.12);
  color: var(--android-success);
}

.status-chip.is-draft {
  background: rgba(200, 138, 61, 0.16);
  color: var(--android-accent);
}

.timeline-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 12px;
  font-size: 12px;
  color: #5a5142;
}

.timeline-meta span {
  padding: 4px 9px;
  border-radius: 999px;
  background: rgba(200, 138, 61, 0.12);
}

.draft-panel {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-top: 12px;
  padding: 12px;
  border-radius: 14px;
  border: 1px solid rgba(200, 138, 61, 0.45);
  background: rgba(200, 138, 61, 0.08);
}

.draft-copy {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: #5a5142;
}

.draft-copy strong {
  font-size: 13px;
  color: var(--android-ink);
}

.draft-actions {
  display: flex;
  gap: 8px;
}

.empty-block {
  margin-top: 14px;
}

.storyboard-block {
  margin-top: 14px;
}

.storyboard-head {
  margin: 0 0 8px;
  font-size: 13px;
  color: var(--android-ink);
}

.beat-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.beat-chip {
  padding: 4px 9px;
  border-radius: 999px;
  font-size: 12px;
  border: 1px solid var(--android-line);
  color: var(--android-muted);
}

.beat-chip.is-landed {
  border-color: rgba(46, 122, 75, 0.4);
  color: var(--android-success);
  background: rgba(46, 122, 75, 0.08);
}

.timeline-bar-wrap {
  margin-top: 14px;
}

.timeline-bar {
  position: relative;
  height: 26px;
  border-radius: 8px;
  background: rgba(37, 31, 22, 0.06);
  overflow: hidden;
}

.bar-clip {
  position: absolute;
  top: 0;
  bottom: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 11px;
  color: #fff;
  background: linear-gradient(135deg, #c88a3d, #a86f29);
  border-right: 2px solid var(--android-card);
  box-sizing: border-box;
}

.bar-clip.is-disabled {
  opacity: 0.45;
}

.subtitle-bar {
  height: 14px;
  margin-top: 4px;
  background: rgba(37, 31, 22, 0.04);
}

.bar-text {
  position: absolute;
  top: 3px;
  bottom: 3px;
  border-radius: 3px;
  background: rgba(46, 122, 75, 0.75);
}

.track-block {
  margin-top: 14px;
}

.track-head {
  margin: 0 0 6px;
  font-size: 12px;
  font-weight: 600;
  color: var(--android-muted);
}

.track-items {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.track-item {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding: 8px 10px;
  border-radius: 10px;
  border: 1px solid var(--android-line);
  background: #fffdf9;
  font-size: 13px;
}

.item-time {
  flex: none;
  font-variant-numeric: tabular-nums;
  color: var(--android-muted);
}

.item-main {
  flex: 1 1 140px;
  min-width: 0;
  word-break: break-word;
}

.item-sub {
  flex: none;
  font-size: 12px;
  color: var(--android-muted);
}

.item-chip {
  flex: none;
  padding: 2px 7px;
  border-radius: 999px;
  font-size: 11px;
  background: rgba(200, 138, 61, 0.14);
  color: var(--android-accent);
}

.suggestions {
  margin-top: 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  align-items: flex-start;
}

.suggestion-chip {
  text-align: left;
  padding: 8px 12px;
  border-radius: 12px;
  border: 1px dashed var(--android-line);
  background: transparent;
  color: var(--android-ink);
  font-size: 13px;
}

.chat-list {
  margin-top: 14px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.chat-row {
  display: flex;
  gap: 8px;
  align-items: flex-start;
}

.chat-row.is-user {
  flex-direction: row-reverse;
}

.chat-role {
  flex: none;
  width: 34px;
  padding-top: 6px;
  font-size: 12px;
  color: var(--android-muted);
  text-align: center;
}

.chat-bubble {
  max-width: 82%;
  padding: 9px 12px;
  border-radius: 14px;
  background: #f1ece1;
  font-size: 13px;
  line-height: 1.5;
}

.chat-row.is-user .chat-bubble {
  background: rgba(200, 138, 61, 0.18);
}

.chat-text {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
}

.question-options {
  margin: 6px 0 0;
  padding-left: 18px;
  color: var(--android-muted);
  font-size: 12px;
}

.turn-panel {
  margin-top: 12px;
  padding: 10px 12px;
  border-radius: 12px;
  border: 1px solid var(--android-line);
  background: #fffdf9;
}

.turn-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.turn-status {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--android-ink);
}

.steps {
  margin-top: 8px;
  font-size: 12px;
  color: var(--android-muted);
}

.steps summary {
  cursor: pointer;
}

.step-list {
  margin: 6px 0 0;
  padding-left: 20px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.composer {
  margin-top: 14px;
}

.composer-input {
  width: 100%;
  min-height: 64px;
  resize: vertical;
  box-sizing: border-box;
  font-size: 14px;
  line-height: 1.5;
}

.composer-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-top: 8px;
}

@media (max-width: 520px) {
  .composer-actions .android-note {
    display: none;
  }

  .composer-actions {
    justify-content: flex-end;
  }
}

.render-toolbar {
  margin-top: 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.render-option {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--android-ink);
}

.render-option input {
  width: 16px;
  height: 16px;
}

.render-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.render-status {
  margin-top: 12px;
  padding: 10px 12px;
  border-radius: 12px;
  border: 1px solid var(--android-line);
  background: #fffdf9;
}

.render-status-head {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
}

.render-message {
  flex: 1;
  min-width: 0;
  color: var(--android-muted);
  overflow-wrap: anywhere;
}

.render-pct {
  flex: none;
  font-size: 12px;
  color: var(--android-muted);
}

.render-badge {
  flex: none;
  padding: 3px 9px;
  border-radius: 999px;
  font-size: 12px;
  background: rgba(200, 138, 61, 0.14);
  color: var(--android-accent);
}

.render-badge.is-running,
.render-badge.is-succeeded {
  background: rgba(46, 122, 75, 0.12);
  color: var(--android-success);
}

.render-badge.is-failed {
  background: rgba(180, 60, 50, 0.12);
  color: #b43c32;
}

.render-badge.is-cancelled {
  background: rgba(90, 81, 66, 0.12);
  color: var(--android-muted);
}

.render-progress {
  margin-top: 8px;
  height: 6px;
  border-radius: 999px;
  background: rgba(200, 138, 61, 0.15);
  overflow: hidden;
}

.render-progress-bar {
  height: 100%;
  border-radius: 999px;
  background: var(--android-accent);
  transition: width 0.3s ease;
}

.render-meta {
  margin-top: 8px;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 12px;
  color: #5a5142;
}

.render-meta span {
  padding: 3px 8px;
  border-radius: 999px;
  background: rgba(200, 138, 61, 0.1);
}

.render-warnings {
  margin: 8px 0 0;
  padding-left: 18px;
  font-size: 12px;
  color: var(--android-muted);
}

.render-video {
  display: block;
  width: 100%;
  max-height: 420px;
  margin-top: 10px;
  border-radius: 10px;
  background: #000;
}

.fallback-panel {
  margin-top: 12px;
  padding: 10px 12px;
  border-radius: 12px;
  border: 1px dashed var(--android-line);
  background: #fffdf9;
}

.fallback-note {
  margin: 8px 0 0;
  font-size: 12px;
  line-height: 1.5;
  color: var(--android-muted);
}

.fallback-stage {
  position: relative;
  margin-top: 10px;
  border-radius: 10px;
  overflow: hidden;
  background: #000;
  aspect-ratio: 16 / 9;
}

.fallback-video {
  width: 100%;
  height: 100%;
  object-fit: contain;
  display: block;
}

.fallback-subtitle {
  position: absolute;
  transform: translate(-50%, -50%);
  max-width: 86%;
  padding: 2px 8px;
  border-radius: 6px;
  background: rgba(0, 0, 0, 0.55);
  color: #fff;
  font-size: 16px;
  font-weight: 600;
  line-height: 1.35;
  text-align: center;
  pointer-events: none;
}

.fallback-controls {
  margin-top: 10px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.compat-line {
  margin-top: 10px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--android-ink);
}
</style>
