<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox, type UploadFile } from 'element-plus'
import {
  ArrowLeft,
  Delete,
  EditPen,
  FullScreen,
  Link,
  MagicStick,
  Plus,
  QuestionFilled,
  RefreshLeft,
  Scissor,
  Upload,
  VideoCamera,
  ZoomIn,
  ZoomOut,
} from '@element-plus/icons-vue'

import { extractErrorMessage } from '@/api/client'
import { getSpeechIntervals } from '@/api/editing'
import { deleteMedia, uploadVideo } from '@/api/projects'
import type { EditingAsset, EditingSequence, SpeechInterval } from '@/types/editing'
import AgentPanel from '@/components/editor/AgentPanel.vue'
import AssetPool from '@/components/editor/AssetPool.vue'
import ClipInspector from '@/components/editor/ClipInspector.vue'
import EffectInspector from '@/components/editor/EffectInspector.vue'
import FilterInspector from '@/components/editor/FilterInspector.vue'
import PreviewStage from '@/components/editor/PreviewStage.vue'
import RenderDialog from '@/components/editor/RenderDialog.vue'
import ShortcutsDialog from '@/components/editor/ShortcutsDialog.vue'
import StoryboardPanel from '@/components/editor/StoryboardPanel.vue'
import OverlayInspector from '@/components/editor/OverlayInspector.vue'
import TextInspector from '@/components/editor/TextInspector.vue'
import TimelineCanvas from '@/components/editor/TimelineCanvas.vue'
import TrackInspector from '@/components/editor/TrackInspector.vue'
import TranscriptPanel from '@/components/editor/TranscriptPanel.vue'
import TransitionInspector from '@/components/editor/TransitionInspector.vue'
import VersionPanel from '@/components/editor/VersionPanel.vue'
import { useAgentStore } from '@/stores/agent'
import { useEditingStore } from '@/stores/editing'
import { formatTimecode, msToPx, pxToMs } from '@/utils/time'
import { validateVideoFile, MEDIA_ACCEPT } from '@/utils/upload'

type LeftTab = 'assets' | 'storyboard' | 'transcript'
type RightTab =
  | 'clip'
  | 'filter'
  | 'effect'
  | 'subtitle'
  | 'overlay'
  | 'transition'
  | 'track'
  | 'versions'

const route = useRoute()
const router = useRouter()
const store = useEditingStore()
const agent = useAgentStore()

const projectId = computed(() => String(route.params.projectId ?? ''))
const project = computed(() => store.project)
const sequence = computed(() => store.sequence)
const draftProject = computed(() =>
  agent.draftProject?.project_id === projectId.value
    ? agent.draftProject
    : null,
)
const draftHidden = ref(false)
const draftAvailable = computed(() => Boolean(draftProject.value))
const draftMode = computed(
  () => draftAvailable.value && !draftHidden.value,
)
const displayProject = computed(() =>
  draftMode.value ? draftProject.value : project.value,
)
const displaySequence = computed(
  () =>
    (displayProject.value?.sequences?.[0] ??
      sequence.value) as EditingSequence,
)
const displayAssetsById = computed(() => {
  const map: Record<string, EditingAsset> = {}
  for (const asset of displayProject.value?.assets ?? []) map[asset.id] = asset
  return map
})
const displayWarnings = computed(
  () => displayProject.value?.warnings ?? project.value?.warnings ?? [],
)
const selectedItem = computed(() => store.selectedItem)
const selectedAsset = computed(() => store.selectedAsset)
const selectedCount = computed(() => store.selectedItemIds.length)
const fps = computed(() => displaySequence.value?.format.fps ?? 30)
const disabled = computed(
  () => store.saving || store.saveState === 'conflict' || draftMode.value,
)

const selectionLocked = computed(() => {
  const ids = new Set(store.selectedItemIds)
  if (!ids.size) return false
  return (
    sequence.value?.tracks.some(
      (track) => track.state.locked && track.items.some((item) => ids.has(item.id)),
    ) ?? false
  )
})

const previewRef = ref<InstanceType<typeof PreviewStage> | null>(null)
const uploading = ref(false)
const uploadProgress = ref(0)
const leftTab = ref<LeftTab>('assets')
const rightTab = ref<RightTab>('clip')
const shortcutsVisible = ref(false)
const renderVisible = ref(false)
const agentVisible = ref(false)
const speechIntervals = ref<SpeechInterval[]>([])
let speechRequestToken = 0

async function refreshSpeechIntervals(): Promise<void> {
  const id = projectId.value
  const current = sequence.value
  if (!id || !current) {
    speechIntervals.value = []
    return
  }
  const token = ++speechRequestToken
  try {
    const result = await getSpeechIntervals(id, current.id)
    if (token === speechRequestToken) speechIntervals.value = result.intervals
  } catch {
    if (token === speechRequestToken) speechIntervals.value = []
  }
}

// Speech intervals only change when subtitle tracks/items change. Watching a
// narrow signature avoids re-fetching on every unrelated timeline edit.
const speechIntervalSignature = computed(() => {
  const current = sequence.value
  if (!current) return ''
  return current.tracks
    .filter((track) => track.type === 'subtitle')
    .map((track) => {
      const items = track.items
        .map((item) =>
          item.kind === 'text'
            ? `${item.id}:${item.timeline_start_ms}:${item.duration_ms}:${item.enabled ? 1 : 0}`
            : item.id,
        )
        .join(',')
      return `${track.id}:${track.state.hidden ? 1 : 0}:${items}`
    })
    .join('|')
})

watch(
  speechIntervalSignature,
  () => void refreshSpeechIntervals(),
  { immediate: true },
)

const selectedTrackLocked = computed(
  () => store.selectedTrack?.state.locked ?? false,
)

const canSplit = computed(() => {
  const item = selectedItem.value
  if (
    !item ||
    item.kind === 'overlay' ||
    disabled.value ||
    selectedTrackLocked.value
  ) {
    return false
  }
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
    leftTab.value = 'assets'
    rightTab.value = 'clip'
    if (id) void store.loadEditor(id)
  },
  { immediate: true },
)

watch(
  () => selectedItem.value?.kind,
  (kind) => {
    if (kind === 'text') rightTab.value = 'subtitle'
    else if (kind === 'overlay') rightTab.value = 'overlay'
    else if (
      kind === 'clip' &&
      (rightTab.value === 'subtitle' || rightTab.value === 'overlay')
    ) {
      rightTab.value = 'clip'
    }
  },
)

watch(
  () => store.selectedTransitionId,
  (value) => {
    if (value) rightTab.value = 'transition'
  },
)

onMounted(() => {
  window.addEventListener('keydown', handleKeydown)
  window.addEventListener('pagehide', flushWorkspace)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleKeydown)
  window.removeEventListener('pagehide', flushWorkspace)
  flushWorkspace()
})

function flushWorkspace(): void {
  store.flushWorkspace()
}

function goBack(): void {
  void router.push({ name: 'project-detail', params: { projectId: projectId.value } })
}

watch(draftMode, (active) => {
  if (active) {
    store.selectItem(null)
    store.selectTransition(null)
  }
})

watch(
  () => agent.turn?.turn_id,
  () => {
    draftHidden.value = false
  },
)

watch(
  () => agent.status,
  (status, previous) => {
    if (agent.projectId !== projectId.value) return
    const result = agent.turn?.result ?? {}
    const committed = Array.isArray(result.committed_checkpoints)
      ? result.committed_checkpoints.length
      : 0
    if (
      status === 'completed' &&
      previous !== 'completed' &&
      result.stage !== 'storyboard_preview'
    ) {
      if (committed === 0) {
        ElMessage.info('AI 已完成本轮处理，没有产生文档变更。')
      } else {
        ElMessage.success(
          committed > 1
            ? `AI 已提交 ${committed} 个阶段；每个阶段可用一次撤销。`
            : 'AI 剪辑已提交；需要回退时可用一次撤销。',
        )
        void store.reload()
      }
      return
    }
    if (
      status === 'cancelled' &&
      previous !== 'cancelled' &&
      committed > 0
    ) {
      ElMessage.info('已停止；已提交的阶段保留在正式文档中。')
      void store.reload()
    }
  },
)

function notifyFailure(): void {
  if (store.saveState !== 'conflict' && store.error) {
    ElMessage.error(store.error)
  }
}

function defaultArtTextSlots(asset: EditingAsset): Record<string, string> {
  const slots: Record<string, string> = {}
  for (const slot of asset.art_text?.slots ?? []) {
    slots[slot.id] = slot.original
  }
  return slots
}

async function addOverlayAsset(
  asset: EditingAsset,
  timelineStartMs?: number,
  trackId?: string | null,
): Promise<void> {
  const ok =
    asset.type === 'art_text'
      ? await store.addOverlay({
          artText: {
            template_asset_id: asset.id,
            slots: defaultArtTextSlots(asset),
          },
          timelineStartMs,
          trackId: trackId ?? null,
        })
      : await store.addOverlay({
          assetId: asset.id,
          timelineStartMs,
          trackId: trackId ?? null,
        })
  if (!ok) {
    notifyFailure()
    return
  }
  rightTab.value = 'overlay'
  ElMessage.success('已加入叠加轨，可在右侧编辑')
}

async function addAsset(payload: { assetId: string; linkAudio: boolean }): Promise<void> {
  const asset = store.assetsById[payload.assetId]
  if (asset && (asset.type === 'art_text' || asset.type === 'image')) {
    await addOverlayAsset(asset)
    return
  }
  const durationKnown = asset?.duration_ms !== null
  const ok = await store.addClip(payload.assetId, undefined, {
    linkAudio: payload.linkAudio,
  })
  if (!ok) {
    notifyFailure()
    return
  }
  if (!durationKnown) {
    ElMessage.warning('素材时长未知，默认按 5 秒加入，加入后再修剪。')
  }
}

function handleDropAdd(payload: {
  assetId: string
  timelineStartMs: number
  trackId?: string
}): void {
  const asset = store.assetsById[payload.assetId]
  if (asset && (asset.type === 'art_text' || asset.type === 'image')) {
    void addOverlayAsset(
      asset,
      payload.timelineStartMs,
      payload.trackId ?? null,
    )
    return
  }
  void store
    .addClip(payload.assetId, payload.timelineStartMs, {
      linkAudio: store.linkAudio,
      trackId: payload.trackId ?? null,
    })
    .then((ok) => {
      if (!ok) notifyFailure()
    })
}

async function handleCreateText(): Promise<void> {
  const ok = await store.createText()
  if (ok) {
    rightTab.value = 'subtitle'
    ElMessage.success('已添加文字，可在右侧编辑内容与样式')
  } else {
    notifyFailure()
  }
}

async function handleAddTrack(
  type: 'video' | 'audio' | 'subtitle' | 'overlay',
): Promise<void> {
  const ok = await store.addTrack(type)
  if (ok) ElMessage.success('轨道已添加')
  else notifyFailure()
}

async function handleDeleteTrack(trackId: string): Promise<void> {
  const ok = await store.deleteTrack(trackId)
  if (ok) ElMessage.success('轨道已删除')
  else notifyFailure()
}

async function handleMoveItemToTrack(payload: {
  itemId: string
  trackId: string
  timelineStartMs?: number
  followupMoves?: Array<{
    itemId: string
    trackId: string
    timelineStartMs: number
  }>
}): Promise<void> {
  const ok = await store.moveItemToTrack(
    payload.itemId,
    payload.trackId,
    payload.timelineStartMs,
  )
  if (!ok) {
    notifyFailure()
    return
  }
  for (const move of payload.followupMoves ?? []) {
    // Move linked partners individually: the batch-move endpoint would expand
    // the linked group again and apply the same delta twice to the primary.
    const followupOk = await store.moveItemToTrack(
      move.itemId,
      move.trackId,
      move.timelineStartMs,
    )
    if (!followupOk) {
      notifyFailure()
      return
    }
  }
}

async function handleMoveItems(payload: {
  moves: Array<{ itemId: string; timelineStartMs: number }>
}): Promise<void> {
  const ok = await store.moveItems(payload.moves)
  if (!ok) notifyFailure()
}

function handleSelectItems(payload: {
  itemIds: string[]
  additive: boolean
}): void {
  store.selectItems(payload.itemIds, payload.additive)
}

async function trimItem(payload: {
  itemId: string
  timelineStartMs: number
  sourceInMs?: number
  sourceOutMs?: number
  durationMs?: number
}): Promise<void> {
  const patch =
    payload.durationMs !== undefined
      ? {
          timeline_start_ms: payload.timelineStartMs,
          duration_ms: payload.durationMs,
        }
      : {
          timeline_start_ms: payload.timelineStartMs,
          source_in_ms: payload.sourceInMs,
          source_out_ms: payload.sourceOutMs,
        }
  const ok = await store.updateClip(payload.itemId, patch)
  if (!ok) notifyFailure()
}

async function handleSplit(): Promise<void> {
  const item = selectedItem.value
  if (!item) {
    ElMessage.info('先选中一个片段再分割')
    return
  }
  if (item.kind === 'overlay') {
    ElMessage.info('叠加片段暂不支持分割')
    return
  }
  if (selectedTrackLocked.value) {
    ElMessage.warning('轨道已锁定，先解锁再分割')
    return
  }
  if (
    store.playheadMs <= item.timeline_start_ms ||
    store.playheadMs >= item.timeline_end_ms
  ) {
    ElMessage.info('把播放头放到片段内部再分割')
    return
  }
  const ok = await store.splitSelected(true)
  if (!ok) notifyFailure()
}

async function handleDelete(): Promise<void> {
  const ids = store.selectedItemIds
  if (!ids.length) return
  if (selectionLocked.value) {
    ElMessage.warning('选中片段包含锁定轨道，先解锁再删除')
    return
  }
  if (ids.length > 1) {
    const ok = await store.deleteItems(ids)
    if (!ok) notifyFailure()
    return
  }
  const ok = await store.deleteSelected()
  if (!ok) notifyFailure()
}

async function handleAddMarker(): Promise<void> {
  const ok = await store.addMarkerAtPlayhead()
  if (ok) ElMessage.success(`已在 ${formatTimecode(store.playheadMs, fps.value)} 添加标记`)
  else notifyFailure()
}

async function handleAddMarkerAt(ms: number): Promise<void> {
  const ok = await store.addMarkerAt(ms)
  if (ok) ElMessage.success(`已在 ${formatTimecode(ms, fps.value)} 添加标记`)
  else notifyFailure()
}

async function handleUndo(): Promise<void> {
  if (!sequence.value || store.saving) return
  const outcome = await store.undo()
  if (outcome === 'empty') ElMessage.info('没有可撤销的操作')
  else if (outcome === 'error') notifyFailure()
}

function handleCopy(): void {
  if (!store.selectedItemIds.length) {
    ElMessage.info('先选中要复制的片段')
    return
  }
  if (!store.copySelection()) {
    ElMessage.info('这些片段不能复制')
    return
  }
  ElMessage.success(`已复制 ${store.selectedItemIds.length} 个片段`)
}

async function handlePaste(): Promise<void> {
  if (!store.clipboard.length) {
    ElMessage.info('剪贴板还是空的')
    return
  }
  const ok = await store.pasteAtPlayhead()
  if (ok) ElMessage.success('已粘贴到播放头')
  else notifyFailure()
}

async function handleDuplicate(): Promise<void> {
  if (!store.selectedItemIds.length) return
  const ok = await store.duplicateSelection()
  if (ok) ElMessage.success('已复制到片段后面')
  else notifyFailure()
}

async function handleDeleteItemById(itemId: string): Promise<void> {
  if (store.selectedItemIds.length > 1 && store.selectedItemIds.includes(itemId)) {
    await handleDelete()
    return
  }
  store.selectItemOnly(itemId)
  await handleDelete()
}

async function handleSplitItemAt(payload: { itemId: string; atMs: number }): Promise<void> {
  const ok = await store.splitItemAt(payload.itemId, payload.atMs, true)
  if (!ok) notifyFailure()
}

async function handleUnlinkItem(itemId: string): Promise<void> {
  store.selectItemOnly(itemId)
  await handleUnlink()
}

async function handleDeleteMarker(markerId: string): Promise<void> {
  const ok = await store.removeMarker(markerId)
  if (!ok) notifyFailure()
}

async function handleDeleteTransition(transitionId: string): Promise<void> {
  const ok = await store.removeTransition(transitionId)
  if (!ok) notifyFailure()
}

function handleZoomAt(payload: {
  anchorMs: number
  viewportX: number
  pxPerSecond: number
}): void {
  store.setZoom(payload.pxPerSecond)
  const zoom = store.pxPerSecond
  const scrollPx = msToPx(payload.anchorMs, zoom) - payload.viewportX
  store.setScrollMs(pxToMs(Math.max(0, scrollPx), zoom))
}

function handlePlayheadDragStart(): void {
  previewRef.value?.pausePlayback()
}

function handleRootContextMenu(event: MouseEvent): void {
  const target = event.target
  if (
    target instanceof HTMLElement &&
    (target.isContentEditable ||
      target.closest('input, textarea, select, [contenteditable="true"]'))
  ) {
    return
  }
  event.preventDefault()
}

async function handleUnlink(): Promise<void> {
  const ok = await store.unlinkSelected()
  if (ok) ElMessage.success('已解除联动，可单独移动音频')
  else notifyFailure()
}

async function handleUpdateTrack(payload: {
  trackId: string
  state: { locked: boolean; muted: boolean; solo: boolean; hidden: boolean }
}): Promise<void> {
  const ok = await store.updateTrackState(payload.trackId, payload.state)
  if (!ok) notifyFailure()
}

async function handleRefresh(): Promise<void> {
  const ok = await store.reload()
  if (!ok) ElMessage.error(store.error || '刷新失败')
}

async function handleDeleteAsset(asset: EditingAsset): Promise<void> {
  if (!projectId.value || !asset.media_id) return
  try {
    await ElMessageBox.confirm(
      `确定从项目中删除「${asset.name}」吗？源文件和分析结果会一并删除。时间线仍在使用时无法删除。`,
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
    await deleteMedia(
      projectId.value,
      asset.media_id,
      project.value?.revision ?? null,
    )
    const reloaded = await store.reload()
    if (!reloaded) {
      ElMessage.warning('素材已删除，但编辑器刷新失败，请重新打开项目')
    } else {
      ElMessage.success('素材已删除')
    }
  } catch (raw) {
    ElMessage.error(extractErrorMessage(raw))
  }
}

async function handleReplaceAsset(payload: {
  assetId: string
  file: File
}): Promise<void> {
  if (store.saving) return
  let ok = await store.replaceAsset(payload.assetId, payload.file)
  if (!ok && store.error.includes('clamp')) {
    try {
      await ElMessageBox.confirm(
        '新素材比部分片段使用的素材范围短。是否自动把片段出点裁剪到新素材时长？',
        '替换素材',
        {
          confirmButtonText: '自动裁剪',
          cancelButtonText: '取消',
          type: 'warning',
        },
      )
    } catch {
      return
    }
    ok = await store.replaceAsset(payload.assetId, payload.file, true)
  }
  if (!ok) {
    notifyFailure()
    return
  }
  const warnings = store.lastWarnings
  ElMessage.success(
    warnings.length
      ? `素材已替换；${warnings.slice(0, 2).join('；')}`
      : '素材已替换，时间线引用保持不变',
  )
}

async function handleUpdateLibraryAsset(asset: EditingAsset): Promise<void> {
  const libraryId = asset.library?.asset_id
  if (!libraryId) return
  try {
    await ElMessageBox.confirm(
      `重新下载「${asset.name}」的最新版本并覆盖项目副本？素材 ID 与时间线引用会保留。`,
      '更新在线素材',
      {
        confirmButtonText: '更新',
        cancelButtonText: '取消',
        type: 'warning',
      },
    )
  } catch {
    return
  }
  const result = await store.importLibraryAsset(libraryId, { replace: true })
  if (!result) {
    notifyFailure()
    return
  }
  const warnings = result.warnings ?? []
  ElMessage.success(
    warnings.length
      ? `素材已更新；${warnings.slice(0, 2).join('；')}`
      : '素材已更新到最新版本',
  )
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
      ElMessage.success('素材已上传，素材池已刷新')
    } else {
      ElMessage.warning('素材已上传，但素材池刷新失败，请点“刷新素材”重试')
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
  store.fitToSequence(Math.max(window.innerWidth - 900, 420))
}

function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  const tag = target.tagName.toLowerCase()
  return (
    tag === 'input' ||
    tag === 'textarea' ||
    tag === 'select' ||
    target.isContentEditable
  )
}

function handleKeydown(event: KeyboardEvent): void {
  if (isTypingTarget(event.target)) return
  if (event.target instanceof HTMLVideoElement || event.target instanceof HTMLAudioElement) {
    return
  }
  if (store.saveState === 'conflict') return
  if (draftMode.value && event.key !== 'Escape') return
  if (shortcutsVisible.value && event.key !== 'Escape') return

  const plain = !event.ctrlKey && !event.metaKey && !event.altKey

  if ((event.ctrlKey || event.metaKey) && !event.shiftKey && event.key.toLowerCase() === 'z') {
    event.preventDefault()
    void handleUndo()
  } else if (
    (event.ctrlKey || event.metaKey) &&
    !event.shiftKey &&
    event.key.toLowerCase() === 'c'
  ) {
    event.preventDefault()
    handleCopy()
  } else if (
    (event.ctrlKey || event.metaKey) &&
    !event.shiftKey &&
    event.key.toLowerCase() === 'v'
  ) {
    event.preventDefault()
    void handlePaste()
  } else if (
    (event.ctrlKey || event.metaKey) &&
    !event.shiftKey &&
    event.key.toLowerCase() === 'd'
  ) {
    event.preventDefault()
    void handleDuplicate()
  } else if (event.key === '?') {
    event.preventDefault()
    shortcutsVisible.value = true
  } else if (event.key === 'Escape') {
    if (shortcutsVisible.value) {
      shortcutsVisible.value = false
      return
    }
    store.selectItem(null)
    store.selectTransition(null)
  } else if (event.key === 'Delete' || event.key === 'Backspace') {
    event.preventDefault()
    void handleDelete()
  } else if (plain && (event.key === 's' || event.key === 'S')) {
    event.preventDefault()
    void handleSplit()
  } else if (plain && (event.key === 'm' || event.key === 'M')) {
    event.preventDefault()
    void handleAddMarker()
  } else if (plain && (event.key === 'l' || event.key === 'L')) {
    event.preventDefault()
    if (store.selectedGroup) void handleUnlink()
    else ElMessage.info('选中的片段还没有联动')
  } else if (plain && event.key === ' ') {
    event.preventDefault()
    void previewRef.value?.togglePlayback()
  }
}
</script>

<template>
  <div class="editor-view" @contextmenu="handleRootContextMenu">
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
            <button type="button" class="version-link" @click="rightTab = 'versions'">
              版本库
            </button>
            <button
              type="button"
              class="version-link shortcut-link"
              title="查看所有快捷键（?）"
              @click="shortcutsVisible = true"
            >
              <el-icon><QuestionFilled /></el-icon>
              快捷键
            </button>
          </div>
        </div>
        <div class="head-actions">
          <el-button
            type="primary"
            plain
            title="让 AI 导演定故事板，剪辑在草稿上粗剪"
            @click="agentVisible = true"
          >
            <el-icon><MagicStick /></el-icon>
            AI 剪辑
          </el-button>
          <el-button
            :disabled="disabled || !sequence?.duration_ms"
            title="把当前时间线导出为 MP4"
            @click="renderVisible = true"
          >
            <el-icon><VideoCamera /></el-icon>
            导出成片
          </el-button>
          <el-upload
            :auto-upload="false"
            :show-file-list="false"
            :accept="MEDIA_ACCEPT"
            :disabled="uploading || store.saving"
            :on-change="handleUploadChange"
          >
            <el-button type="primary" :loading="uploading">
              <el-icon><Upload /></el-icon>
              上传素材
            </el-button>
          </el-upload>
        </div>
      </header>

      <div v-if="store.saveState === 'conflict'" class="editor-banner editor-banner--conflict">
        <div>
          <span>这个项目在另一个窗口被改过。刷新后继续。</span>
          <ul v-if="store.conflict?.changed.length" class="changed-list">
            <li
              v-for="(change, index) in store.conflict.changed.slice(0, 10)"
              :key="`${change.path}-${index}`"
            >
              {{ change.path }} · {{ change.actor || 'unknown' }}
            </li>
          </ul>
        </div>
        <el-button size="small" type="primary" @click="handleRefresh">刷新</el-button>
      </div>

      <div v-if="draftAvailable" class="editor-banner editor-banner--draft">
        <div v-if="agent.running">
          <span v-if="draftMode">
            AI 正在草稿上剪辑（r{{ agent.draftRevision ?? 0 }}）。当前时间线和预览是草稿，正式文档未变。
          </span>
          <span v-else>
            AI 草稿在后台继续更新（r{{ agent.draftRevision ?? 0 }}）；你正在编辑正式文档。
          </span>
          <small v-if="draftMode">
            可以拖动播放头预览；编辑操作已暂时锁定，切回正式文档即可继续手动编辑。
          </small>
          <small v-else>切回草稿可以预览 AI 的剪辑结果。</small>
        </div>
        <div v-else>
          <span v-if="draftMode">
            {{
              agent.status === 'awaiting_user'
                ? 'AI 正在等你的回答'
                : 'AI 草稿已停止但未提交'
            }}（r{{ agent.draftRevision ?? 0 }}）；当前显示的是草稿。
          </span>
          <span v-else>
            AI 草稿未提交（r{{ agent.draftRevision ?? 0 }}）；你正在编辑正式文档。
          </span>
          <small>
            可以预览或丢弃草稿；丢弃后正式文档保持不变。
          </small>
        </div>
        <div class="draft-banner-actions">
          <el-button size="small" @click="draftHidden = !draftHidden">
            {{ draftMode ? '查看正式文档' : '查看 AI 草稿' }}
          </el-button>
          <el-button size="small" @click="agentVisible = true">查看 AI 进度</el-button>
          <el-button
            v-if="agent.running"
            size="small"
            text
            type="warning"
            @click="agent.cancel(projectId)"
          >
            停止
          </el-button>
          <el-button
            v-else
            size="small"
            text
            type="danger"
            @click="agent.discardDraft(projectId)"
          >
            丢弃草稿
          </el-button>
        </div>
      </div>

      <div v-if="project.recovered_from" class="editor-banner editor-banner--recover">
        工程文件损坏，已从{{ project.recovered_from === 'snapshot' ? '快照' : '备份' }}恢复。请检查最近一次编辑。
      </div>

      <div v-if="store.saveState === 'error' && store.error" class="editor-banner editor-banner--error">
        {{ store.error }}
      </div>

      <div class="editor-grid">
        <div class="left-column">
          <div class="tab-bar">
            <button
              type="button"
              :class="{ active: leftTab === 'assets' }"
              @click="leftTab = 'assets'"
            >
              素材
            </button>
            <button
              type="button"
              :class="{ active: leftTab === 'storyboard' }"
              @click="leftTab = 'storyboard'"
            >
              故事板
            </button>
            <button
              type="button"
              :class="{ active: leftTab === 'transcript' }"
              @click="leftTab = 'transcript'"
            >
              转录
            </button>
          </div>

          <AssetPool
            v-if="leftTab === 'assets'"
            :project="project"
            :busy="disabled"
            :uploading="uploading"
            :upload-progress="uploadProgress"
            :selected-asset-id="store.selectedAssetId"
            :link-audio="store.linkAudio"
            @add="addAsset"
            @select="store.selectAsset"
            @update:link-audio="store.linkAudio = $event"
            @upload="handleUploadFile"
            @refresh="handleRefresh"
            @delete="handleDeleteAsset"
            @replace="handleReplaceAsset"
            @update-library="handleUpdateLibraryAsset"
          />
          <StoryboardPanel v-else-if="leftTab === 'storyboard'" />
          <TranscriptPanel v-else />
        </div>

        <div class="editor-center">
          <PreviewStage
            ref="previewRef"
            :project-id="projectId"
            :playhead-ms="store.playheadMs"
            :fps="fps"
            :sequence="displaySequence"
            :assets-by-id="displayAssetsById"
            :fonts="displayProject?.fonts ?? []"
            :text-styles="displayProject?.text_styles ?? []"
            :default-style-id="displayProject?.settings.default_text_style_id ?? null"
            @update-playhead="store.setPlayheadQuiet"
            @seek-playhead="store.setPlayhead"
            @show-shortcuts="shortcutsVisible = true"
          />

          <section class="timeline-panel">
            <div class="timeline-toolbar">
              <div class="toolbar-group">
                <el-button
                  size="small"
                  :disabled="disabled"
                  title="撤销上一步操作（Ctrl+Z）"
                  @click="handleUndo"
                >
                  <el-icon><RefreshLeft /></el-icon>
                  撤销
                </el-button>
                <el-button
                  size="small"
                  :disabled="!canSplit"
                  title="在播放头处分割主选中片段（S）"
                  @click="handleSplit"
                >
                  <el-icon><Scissor /></el-icon>
                  分割
                </el-button>
                <el-button
                  size="small"
                  :disabled="!selectedCount || disabled || selectionLocked"
                  title="删除选中片段（Delete / Backspace）"
                  @click="handleDelete"
                >
                  <el-icon><Delete /></el-icon>
                  删除
                  <span v-if="selectedCount > 1" class="button-count">{{ selectedCount }}</span>
                </el-button>
                <el-button
                  size="small"
                  :disabled="disabled"
                  title="在播放头处添加标记（M）"
                  @click="handleAddMarker"
                >
                  <el-icon><Plus /></el-icon>
                  标记
                </el-button>
                <el-button
                  size="small"
                  :disabled="disabled"
                  title="在播放头处添加一条自定义文字"
                  @click="handleCreateText"
                >
                  <el-icon><EditPen /></el-icon>
                  文字
                </el-button>
                <el-dropdown :disabled="disabled" @command="handleAddTrack">
                  <el-button size="small" :disabled="disabled" title="添加视频/音频/字幕轨道">
                    <el-icon><Plus /></el-icon>
                    轨道
                  </el-button>
                  <template #dropdown>
                    <el-dropdown-menu>
                      <el-dropdown-item command="video">添加视频轨</el-dropdown-item>
                      <el-dropdown-item command="audio">添加音频轨</el-dropdown-item>
                      <el-dropdown-item command="subtitle">添加字幕轨</el-dropdown-item>
                    </el-dropdown-menu>
                  </template>
                </el-dropdown>
                <el-button
                  v-if="store.selectedGroup"
                  size="small"
                  :disabled="disabled"
                  title="解除音视频联动（L）"
                  @click="handleUnlink"
                >
                  <el-icon><Link /></el-icon>
                  解除联动
                </el-button>
              </div>

              <span class="toolbar-time">{{ formatTimecode(store.playheadMs, fps) }}</span>
              <span v-if="selectedCount > 1" class="selection-count">
                已选 {{ selectedCount }} 个片段
              </span>

              <div class="toolbar-group">
                <el-select
                  v-model="store.rippleMode"
                  size="small"
                  class="mode-select"
                  :disabled="disabled"
                >
                  <el-option label="留空删除" value="lift" />
                  <el-option label="波纹删除" value="ripple" />
                </el-select>
                <el-select
                  v-model="store.rippleScope"
                  size="small"
                  class="scope-select"
                  :disabled="disabled"
                >
                  <el-option label="联动组" value="linked" />
                  <el-option label="整条轨" value="track" />
                  <el-option label="所有轨" value="all_tracks" />
                </el-select>
                <el-button
                  size="small"
                  circle
                  :disabled="disabled && !draftMode"
                  title="缩小时间线（也可在轨道区使用 Ctrl+滚轮）"
                  @click="zoomOut"
                >
                  <el-icon><ZoomOut /></el-icon>
                </el-button>
                <span class="zoom-value">{{ Math.round(store.pxPerSecond) }} px/s</span>
                <el-button
                  size="small"
                  circle
                  :disabled="disabled && !draftMode"
                  title="放大时间线（也可在轨道区使用 Ctrl+滚轮）"
                  @click="zoomIn"
                >
                  <el-icon><ZoomIn /></el-icon>
                </el-button>
                <el-button
                  size="small"
                  :disabled="disabled && !draftMode"
                  title="让整条时间线适配窗口"
                  @click="fitTimeline"
                >
                  <el-icon><FullScreen /></el-icon>
                  适配
                </el-button>
              </div>
            </div>

            <TimelineCanvas
              :project-id="projectId"
              :sequence="displaySequence"
              :assets-by-id="displayAssetsById"
              :transition-catalog="store.transitionCatalog"
              :playhead-ms="store.playheadMs"
              :px-per-second="store.pxPerSecond"
              :scroll-ms="store.scrollMs"
              :selected-item-id="store.selectedItemId"
              :selected-item-ids="store.selectedItemIds"
              :selected-transition-id="store.selectedTransitionId"
              :disabled="disabled && !draftMode"
              :readonly="draftMode"
              :warnings="displayWarnings"
              :speech-intervals="speechIntervals"
              :has-clipboard="store.clipboard.length > 0"
              @select-item="store.selectItem"
              @select-item-only="store.selectItemOnly"
              @toggle-select="store.toggleItemSelection"
              @select-items="handleSelectItems"
              @select-transition="store.selectTransition"
              @set-playhead="store.setPlayhead"
              @scroll="store.setScrollMs"
              @add-asset="handleDropAdd"
              @move-items="handleMoveItems"
              @trim-item="trimItem"
              @update-track="handleUpdateTrack"
              @delete-item="handleDeleteItemById"
              @split-item-at="handleSplitItemAt"
              @unlink-item="handleUnlinkItem"
              @delete-marker="handleDeleteMarker"
              @delete-transition="handleDeleteTransition"
              @add-marker-at="handleAddMarkerAt"
              @fit-timeline="fitTimeline"
              @show-shortcuts="shortcutsVisible = true"
              @undo="handleUndo"
              @copy-selection="handleCopy"
              @paste-at-playhead="handlePaste"
              @duplicate-selection="handleDuplicate"
              @zoom-at="handleZoomAt"
              @playhead-drag-start="handlePlayheadDragStart"
              @add-track="handleAddTrack"
              @delete-track="handleDeleteTrack"
              @move-item-to-track="handleMoveItemToTrack"
            />
          </section>
        </div>

        <div class="right-column">
          <div class="tab-bar tab-bar--right">
            <button
              type="button"
              :class="{ active: rightTab === 'clip' }"
              @click="rightTab = 'clip'"
            >
              片段
            </button>
            <button
              type="button"
              :class="{ active: rightTab === 'filter' }"
              @click="rightTab = 'filter'"
            >
              滤镜
            </button>
            <button
              type="button"
              :class="{ active: rightTab === 'effect' }"
              @click="rightTab = 'effect'"
            >
              效果
            </button>
            <button
              type="button"
              :class="{ active: rightTab === 'subtitle' }"
              @click="rightTab = 'subtitle'"
            >
              文字
            </button>
            <button
              type="button"
              :class="{ active: rightTab === 'overlay' }"
              @click="rightTab = 'overlay'"
            >
              叠加
            </button>
            <button
              type="button"
              :class="{ active: rightTab === 'transition' }"
              @click="rightTab = 'transition'"
            >
              转场
            </button>
            <button
              type="button"
              :class="{ active: rightTab === 'track' }"
              @click="rightTab = 'track'"
            >
              轨道
            </button>
            <button
              type="button"
              :class="{ active: rightTab === 'versions' }"
              @click="rightTab = 'versions'"
            >
              版本
            </button>
          </div>

          <ClipInspector
            v-if="rightTab === 'clip'"
            :item="selectedItem"
            :asset="selectedAsset"
            :fps="fps"
            :playhead-ms="store.playheadMs"
            :disabled="disabled || selectedTrackLocked"
            :track-type="store.selectedTrack?.type ?? null"
            :linked="Boolean(store.selectedGroup)"
            @split="handleSplit"
            @delete="handleDelete"
            @unlink="handleUnlink"
          />
          <FilterInspector v-else-if="rightTab === 'filter'" />
          <EffectInspector v-else-if="rightTab === 'effect'" />
          <TextInspector v-else-if="rightTab === 'subtitle'" />
          <OverlayInspector v-else-if="rightTab === 'overlay'" />
          <TransitionInspector v-else-if="rightTab === 'transition'" />
          <TrackInspector v-else-if="rightTab === 'track'" />
          <VersionPanel v-else />
        </div>
      </div>
    </template>

    <ShortcutsDialog v-model="shortcutsVisible" />
    <RenderDialog v-model="renderVisible" />

    <el-drawer
      v-model="agentVisible"
      title="AI 剪辑"
      size="460px"
      append-to-body
      class="agent-drawer"
    >
      <AgentPanel
        v-if="projectId"
        :project-id="projectId"
        :assets-by-id="store.assetsById"
        :selected-item-ids="store.selectedItemIds"
        :playhead-ms="store.playheadMs"
      />
    </el-drawer>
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

.version-link {
  padding: 0;
  border: 0;
  color: var(--ember-bright);
  font-size: 10px;
  cursor: pointer;
  background: transparent;
}

.shortcut-link {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-left: 2px;
  color: var(--muted);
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
  align-items: flex-start;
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

.editor-banner--draft {
  border-color: var(--el-color-primary-light-7);
  color: var(--el-color-primary-dark-2);
  background: var(--el-color-primary-light-9);
}

.editor-banner--draft span {
  display: block;
  font-weight: 600;
}

.editor-banner--draft small {
  display: block;
  margin-top: 2px;
  color: var(--el-text-color-secondary);
}

.draft-banner-actions {
  display: flex;
  gap: 6px;
  flex: 0 0 auto;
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

.changed-list {
  margin: 4px 0 0;
  padding-left: 16px;
  color: #a97a73;
  font-family: var(--font-mono);
  font-size: 9px;
  line-height: 1.6;
}

.editor-grid {
  display: grid;
  align-items: start;
  gap: 14px;
  grid-template-columns: 280px minmax(0, 1fr) 300px;
}

.left-column,
.right-column {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 8px;
}

.tab-bar {
  display: flex;
  gap: 2px;
  padding: 3px;
  border-radius: 10px;
  background: var(--surface-soft);
}

.tab-bar button {
  flex: 1;
  min-width: 0;
  padding: 5px 3px;
  border: 0;
  border-radius: 8px;
  color: var(--muted);
  font-size: 10px;
  white-space: nowrap;
  cursor: pointer;
  background: transparent;
}

.tab-dot {
  display: inline-block;
  width: 5px;
  height: 5px;
  margin-left: 3px;
  border-radius: 50%;
  vertical-align: middle;
  background: var(--ember);
}


.tab-bar button.active {
  color: var(--text);
  background: #ffffff;
  box-shadow: 0 1px 3px rgba(38, 50, 45, 0.08);
}

.tab-bar--right {
  overflow-x: auto;
}

.tab-bar--right button {
  flex: 0 0 auto;
  padding-right: 7px;
  padding-left: 7px;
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
  gap: 8px;
  padding: 8px 10px;
  border-bottom: 1px solid var(--line);
}

.toolbar-group {
  display: flex;
  align-items: center;
  gap: 4px;
}

.mode-select {
  width: 88px;
}

.scope-select {
  width: 84px;
}

.toolbar-time {
  color: var(--text-soft);
  font-family: var(--font-mono);
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.02em;
}

.selection-count {
  padding: 2px 8px;
  border-radius: 999px;
  color: var(--ember-bright);
  font-family: var(--font-mono);
  font-size: 9px;
  white-space: nowrap;
  background: var(--ember-soft);
}

.button-count {
  display: inline-grid;
  min-width: 15px;
  height: 15px;
  margin-left: 3px;
  padding: 0 3px;
  border-radius: 999px;
  place-items: center;
  color: var(--ember-bright);
  font-family: var(--font-mono);
  font-size: 9px;
  background: var(--ember-soft);
}

.zoom-value {
  min-width: 48px;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 9px;
  text-align: center;
}

.timeline-panel :deep(.timeline-shell) {
  max-height: min(380px, 48vh);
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
  grid-template-columns: 280px minmax(0, 1fr) 300px;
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

@media (max-width: 1440px) {
  .editor-grid,
  .skeleton-grid {
    grid-template-columns: 240px minmax(0, 1fr) 270px;
  }
}

@media (max-width: 1180px) {
  .editor-grid,
  .skeleton-grid {
    grid-template-columns: 210px minmax(0, 1fr) 240px;
  }

  .mode-select,
  .scope-select {
    width: 78px;
  }
}

@media (max-width: 1080px) {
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
/* ============================================================
 * Gether Bold UI 皮肤层（追加在文件末尾，靠后覆盖原规则）
 * 只改视觉：几何 / 颜色 / 字角色；时间线、拖拽、快捷键逻辑不动。
 * ============================================================ */
.editor-view {
  /* 旧语义变量映射：编辑器里的子组件（时间线、检查器、素材池）读这套变量 */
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

/* 0 圆角：整页（含时间线、检查器与 Element Plus 内部） */
.editor-view :deep(*) {
  border-radius: 0 !important;
}

/* ---------- 顶部工具条 ---------- */
.editor-head {
  gap: 14px;
  padding: 12px 14px;
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  box-shadow: 4px 4px 0 var(--bold-ink, #0a0a0a);
}

.title-group h1,
.title-group h2 {
  margin: 0;
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-display, sans-serif);
  font-size: 18px;
  font-weight: 900;
  letter-spacing: -0.03em;
  line-height: 1.15;
}

.title-group p {
  margin: 3px 0 0;
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

.back-link,
.version-link,
.shortcut-link {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 10px;
  font-weight: 800;
  letter-spacing: 0.1em;
  text-transform: uppercase;
  text-decoration: none;
  border-bottom: 2px solid transparent;
}

.back-link:hover,
.version-link:hover,
.shortcut-link:hover {
  color: var(--bold-ink, #0a0a0a);
  border-bottom-color: var(--bold-acid, #6f8cff);
}

.head-actions,
.toolbar-group,
.draft-banner-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

/* 保存状态 / 版本 / 计数一律等宽小标签 */
.save-state,
.revision,
.selection-count,
.button-count,
.zoom-value,
.toolbar-time,
.mode-select,
.scope-select {
  padding: 2px 7px;
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.1em;
  text-transform: uppercase;
  white-space: nowrap;
}

.save-state--saved {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
}

.save-state--saving {
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-warn, #ffcf6b);
}

.save-state--conflict,
.save-state--error {
  color: #fff;
  background: var(--bold-red, #ff3b30);
}

/* ---------- 横幅 ---------- */
.editor-banner {
  padding: 12px 14px;
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  box-shadow: 4px 4px 0 var(--bold-ink, #0a0a0a);
  font-size: 12px;
}

.editor-banner--draft {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
}

.editor-banner--error {
  color: #fff;
  background: var(--bold-red, #ff3b30);
}

.editor-banner--conflict {
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-warn, #ffcf6b);
}

.changed-list {
  font-family: var(--bold-mono, monospace);
  font-size: 10px;
  letter-spacing: 0.06em;
}

/* ---------- 三栏与面板 ---------- */
.editor-grid {
  gap: 12px;
}

.left-column,
.right-column,
.editor-center {
  gap: 12px;
}

.timeline-panel,
.editor-center > section,
.left-column > section,
.right-column > section {
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.timeline-toolbar {
  padding: 8px 10px;
  color: var(--bold-paper, #f3f0e4);
  background: var(--bold-ink, #0a0a0a);
  border-bottom: 2px solid var(--bold-ink, #0a0a0a);
}

.timeline-toolbar :deep(.el-button) {
  color: var(--bold-paper, #f3f0e4);
  background: transparent;
  border-color: #3a3a34;
}

.timeline-toolbar :deep(.el-button:hover:not(.is-disabled)) {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border-color: var(--bold-acid, #6f8cff);
  box-shadow: none;
  transform: none;
}

.timeline-toolbar .toolbar-time,
.timeline-toolbar .zoom-value,
.timeline-toolbar .selection-count {
  color: var(--bold-paper, #f3f0e4);
  background: transparent;
  border-color: #3a3a34;
}

/* ---------- 页签 ---------- */
.tab-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 0;
  border-bottom: 2px solid var(--bold-ink, #0a0a0a);
}

.tab-bar button {
  padding: 7px 12px;
  color: var(--bold-muted, #5f5f57);
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  border-right-width: 0;
  border-bottom: 0;
  font-family: var(--bold-display, sans-serif);
  font-size: 11px;
  font-weight: 900;
  letter-spacing: -0.01em;
  cursor: pointer;
}

.tab-bar button:last-child {
  border-right-width: 2px;
}

.tab-bar button.active,
.tab-bar button.is-active {
  color: var(--bold-paper, #f3f0e4);
  background: var(--bold-ink, #0a0a0a);
}

.tab-dot {
  border: 1px solid currentColor;
  background: currentColor;
}

/* ---------- 骨架 / 错误 ---------- */
.editor-loading,
.editor-error {
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  box-shadow: 8px 8px 0 var(--bold-ink, #0a0a0a);
}

.editor-error h1 {
  font-family: var(--bold-display, sans-serif);
  font-size: clamp(24px, 3vw, 34px);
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

.skeleton,
.skeleton-head,
.skeleton-panel {
  background: var(--bold-ink, #0a0a0a);
  opacity: 0.1;
  border: 2px solid var(--bold-ink, #0a0a0a);
}

/* ---------- Element Plus 控件 ---------- */
.editor-view :deep(.el-button) {
  min-height: 32px;
  padding: 0 12px;
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-display, sans-serif);
  font-size: 11px;
  font-weight: 900;
  box-shadow: none;
  transition:
    transform 0.16s var(--bold-ease, ease),
    box-shadow 0.16s var(--bold-ease, ease),
    background-color 0.16s var(--bold-ease, ease),
    color 0.16s var(--bold-ease, ease);
}

.editor-view :deep(.el-button:hover:not(.is-disabled)) {
  color: var(--bold-panel, #fffdf4);
  background: var(--bold-ink, #0a0a0a);
  border-color: var(--bold-ink, #0a0a0a);
  box-shadow: 3px 3px 0 var(--bold-acid, #6f8cff);
  transform: translate(-2px, -2px);
}

.editor-view :deep(.el-button--primary) {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border-color: var(--bold-ink, #0a0a0a);
  box-shadow: 3px 3px 0 var(--bold-ink, #0a0a0a);
}

.editor-view :deep(.el-button--primary:hover:not(.is-disabled)) {
  color: var(--bold-acid-text, #b3c4ff);
  background: var(--bold-ink, #0a0a0a);
}

.editor-view :deep(.el-button--danger) {
  color: #fff;
  background: var(--bold-red, #ff3b30);
  border-color: var(--bold-ink, #0a0a0a);
}

.editor-view :deep(.el-button.is-disabled),
.editor-view :deep(.el-button.is-disabled:hover) {
  color: #6f6d64;
  background: #d8d5c8;
  border-color: #6f6d64;
  box-shadow: none;
  transform: none;
}

.editor-view :deep(.el-select__wrapper),
.editor-view :deep(.el-input__wrapper) {
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  box-shadow: none;
  font-weight: 600;
}

.editor-view :deep(.el-select__wrapper.is-focused),
.editor-view :deep(.el-input__wrapper.is-focus) {
  box-shadow: inset 0 -4px 0 var(--bold-acid, #6f8cff);
}

.editor-view :deep(.el-drawer) {
  background: var(--bold-panel, #fffdf4);
  border-left: 3px solid var(--bold-ink, #0a0a0a);
  box-shadow: -10px 0 0 rgb(10 10 10 / 12%);
}

.editor-view :deep(.el-drawer__header) {
  margin-bottom: 0;
  padding-bottom: 10px;
  border-bottom: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-display, sans-serif);
  font-weight: 900;
}

@media (prefers-reduced-motion: reduce) {
  .editor-view :deep(.el-button) {
    transition: none;
  }
}
</style>