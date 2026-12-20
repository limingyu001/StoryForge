<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox, type UploadFile } from 'element-plus'
import {
  ArrowLeft,
  CircleCheck,
  Delete,
  EditPen,
  FullScreen,
  Link,
  MagicStick,
  Plus,
  RefreshLeft,
  Scissor,
  Upload,
  VideoCamera,
  VideoPause,
  VideoPlay,
  ZoomIn,
  ZoomOut,
} from '@element-plus/icons-vue'

import { extractErrorMessage } from '@/api/client'
import { getSpeechIntervals, validateSequence } from '@/api/editing'
import { deleteMedia, uploadVideo } from '@/api/projects'
import type { EditingAsset, EditingSequence, SpeechInterval } from '@/types/editing'
import AgentPanel from '@/components/editor/AgentPanel.vue'
import InspectorHost, { type InspectorTab } from '@/components/editor/InspectorHost.vue'
import LeftPanelHost, { type LeftPanelTab } from '@/components/editor/LeftPanelHost.vue'
import PreviewStage from '@/components/editor/PreviewStage.vue'
import RenderDialog from '@/components/editor/RenderDialog.vue'
import ShortcutsDialog from '@/components/editor/ShortcutsDialog.vue'
import TimelineCanvas from '@/components/editor/TimelineCanvas.vue'
import VersionPanel from '@/components/editor/VersionPanel.vue'
import { useAgentStore } from '@/stores/agent'
import { useEditingStore } from '@/stores/editing'
import { formatTimecode, msToPx, pxToMs } from '@/utils/time'
import { validateVideoFile, MEDIA_ACCEPT } from '@/utils/upload'

type LeftTab = LeftPanelTab
type RightTab = InspectorTab
type MobileTab = 'assets' | 'library' | 'storyboard' | 'transcript' | 'inspector' | 'versions' | 'ai'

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
const previewPlaying = ref(false)

function togglePreview(): void {
  void previewRef.value?.togglePlayback()
}

function handlePreviewScrub(event: Event): void {
  const value = Number((event.target as HTMLInputElement).value)
  if (!Number.isFinite(value)) return
  store.setPlayhead(value)
}

function handleSlateCommand(command: string): void {
  if (command === 'versions') openVersions()
  else if (command === 'check') void handleCheckProject()
  else if (command === 'refresh') void handleRefresh()
  else if (command === 'shortcuts') shortcutsVisible.value = true
}

const sequenceFormatLabel = computed(() => {
  const format = displaySequence.value?.format
  if (!format) return ''
  return `${format.width}×${format.height} · ${format.fps}fps`
})
const uploading = ref(false)
const uploadProgress = ref(0)
const leftTab = ref<LeftTab>('assets')
const rightTab = ref<RightTab>('clip')
const shortcutsVisible = ref(false)
const renderVisible = ref(false)
const agentVisible = ref(false)
const mobileTab = ref<MobileTab>('assets')
const mobileTabs: Array<{ key: MobileTab; label: string }> = [
  { key: 'assets', label: '素材' },
  { key: 'library', label: '素材库' },
  { key: 'storyboard', label: '分镜' },
  { key: 'transcript', label: '转录' },
  { key: 'inspector', label: '检查' },
  { key: 'versions', label: '版本' },
  { key: 'ai', label: 'AI' },
]
const mobileLeftTab = computed<LeftPanelTab>(() =>
  mobileTab.value === 'assets' ||
  mobileTab.value === 'library' ||
  mobileTab.value === 'storyboard' ||
  mobileTab.value === 'transcript'
    ? mobileTab.value
    : 'assets',
)
const isPhone = ref(false)
let phoneQuery: MediaQueryList | null = null

function syncPhoneMode(): void {
  isPhone.value = Boolean(phoneQuery?.matches)
}

function openAgent(): void {
  if (isPhone.value) mobileTab.value = 'ai'
  else agentVisible.value = true
}

function openVersions(): void {
  if (isPhone.value) mobileTab.value = 'versions'
  else rightTab.value = 'versions'
}

const projectCheck = ref<{ valid: boolean; issues: string[]; warnings: string[] } | null>(null)
const projectCheckOpen = ref(false)
const checkingProject = ref(false)

async function handleCheckProject(): Promise<void> {
  const current = store.sequence
  if (!projectId.value || !current || checkingProject.value) return
  checkingProject.value = true
  try {
    const result = await validateSequence(projectId.value, current.id)
    projectCheck.value = result
    projectCheckOpen.value = true
  } catch (reason) {
    ElMessage.error(extractErrorMessage(reason))
  } finally {
    checkingProject.value = false
  }
}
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
  phoneQuery = window.matchMedia('(max-width: 1023px)')
  syncPhoneMode()
  phoneQuery.addEventListener('change', syncPhoneMode)
  if (projectId.value && agent.projectId !== projectId.value) {
    void agent.restore(projectId.value)
  }
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleKeydown)
  window.removeEventListener('pagehide', flushWorkspace)
  phoneQuery?.removeEventListener('change', syncPhoneMode)
  agent.reset()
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
    if (
      !previous ||
      !['queued', 'running', 'cancelling', 'awaiting_user'].includes(previous)
    ) {
      return
    }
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
  <div
    class="editor-view"
    :class="{ 'editor-view--phone': isPhone }"
    @contextmenu="handleRootContextMenu"
  >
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
        <div class="slate-left">
          <button type="button" class="back-link" title="返回项目" aria-label="返回项目" @click="goBack">
            <el-icon><ArrowLeft /></el-icon>
          </button>
          <div class="slate-title">
            <span class="slate-kicker">STORYFORGE · EDIT BAY</span>
            <div class="slate-title-row">
              <h1 :title="project.project_name">{{ project.project_name }}</h1>
              <span class="revision">r{{ project.revision }}</span>
              <span class="save-state" :class="`save-state--${store.saveState}`">
                {{ saveLabel }}
              </span>
            </div>
          </div>
        </div>

        <div class="slate-actions">
          <button
            type="button"
            class="slate-btn slate-btn--icon"
            :disabled="store.saving"
            title="撤销上一步操作（Ctrl+Z）"
            aria-label="撤销"
            @click="handleUndo"
          >
            <el-icon><RefreshLeft /></el-icon>
          </button>

          <button
            type="button"
            class="slate-btn slate-btn--paper"
            aria-label="AI 导演"
            title="打开 AI 导演与剪辑面板"
            @click="openAgent"
          >
            <el-icon><MagicStick /></el-icon>
            <span class="slate-btn__label">AI 导演</span>
          </button>

          <el-dropdown trigger="click" @command="handleSlateCommand">
            <button
              type="button"
              class="slate-btn slate-btn--ghost desktop-only"
              aria-label="更多操作"
              title="更多操作"
            >
              <span>更多</span>
              <span aria-hidden="true">▾</span>
            </button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="versions">版本与快照</el-dropdown-item>
                <el-dropdown-item command="check">检查工程</el-dropdown-item>
                <el-dropdown-item command="refresh">刷新工程</el-dropdown-item>
                <el-dropdown-item divided command="shortcuts">快捷键说明</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>

          <button
            type="button"
            class="slate-btn slate-btn--export"
            :disabled="disabled || !sequence?.duration_ms"
            aria-label="导出成片"
            title="把当前时间线导出为 MP4"
            @click="renderVisible = true"
          >
            <el-icon><VideoCamera /></el-icon>
            <span class="slate-btn__label">导出成片</span>
          </button>

          <el-upload
            class="head-upload desktop-only"
            :auto-upload="false"
            :show-file-list="false"
            :accept="MEDIA_ACCEPT"
            :disabled="uploading || store.saving"
            :on-change="handleUploadChange"
          >
            <button
              type="button"
              class="slate-btn slate-btn--icon"
              title="上传素材"
              aria-label="上传素材"
              :disabled="uploading || store.saving"
            >
              <el-icon><Upload /></el-icon>
            </button>
          </el-upload>
        </div>
      </header>

      <div v-if="store.saveState === 'conflict'" class="editor-banner editor-banner--conflict" role="alert">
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
        <div>
          <span v-if="agent.running">
            <template v-if="draftMode">
              AI 正在草稿上剪辑（r{{ agent.draftRevision ?? 0 }}）。当前时间线和预览是草稿，正式文档未变。
            </template>
            <template v-else>
              AI 草稿在后台继续更新（r{{ agent.draftRevision ?? 0 }}）；你正在编辑正式文档。
            </template>
          </span>
          <span v-else>
            <template v-if="draftMode">
              {{
                agent.status === 'awaiting_user'
                  ? 'AI 正在等你的回答'
                  : 'AI 草稿已停止但未提交'
              }}（r{{ agent.draftRevision ?? 0 }}）；当前显示的是草稿。
            </template>
            <template v-else>
              AI 草稿未提交（r{{ agent.draftRevision ?? 0 }}）；你正在编辑正式文档。
            </template>
          </span>
          <small v-if="draftMode">可以拖动播放头预览；编辑操作已锁定，切回正式文档即可继续手动编辑。</small>
          <small v-else>切回草稿可以预览 AI 的剪辑结果。</small>
        </div>
        <div class="draft-banner-actions">
          <el-button size="small" @click="draftHidden = !draftHidden">
            {{ draftMode ? '查看正式文档' : '查看 AI 草稿' }}
          </el-button>
          <el-button size="small" @click="openAgent">查看 AI 进度</el-button>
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

      <div
        v-if="projectCheckOpen && projectCheck"
        class="editor-banner"
        :class="projectCheck.valid && !projectCheck.warnings.length ? 'editor-banner--ok' : projectCheck.valid ? 'editor-banner--warn' : 'editor-banner--error'"
        role="status"
      >
        <div>
          <span v-if="projectCheck.valid">
            工程检查通过{{ projectCheck.warnings.length ? `，有 ${projectCheck.warnings.length} 条警告` : '' }}。
          </span>
          <span v-else>工程检查发现 {{ projectCheck.issues.length }} 个问题：</span>
          <ul v-if="projectCheck.issues.length || projectCheck.warnings.length" class="changed-list">
            <li v-for="(issue, index) in projectCheck.issues.slice(0, 8)" :key="`issue-${index}`">
              {{ issue }}
            </li>
            <li v-for="(warning, index) in projectCheck.valid ? projectCheck.warnings.slice(0, 8) : []" :key="`warn-${index}`">
              警告：{{ warning }}
            </li>
          </ul>
        </div>
        <el-button size="small" @click="projectCheckOpen = false">关闭</el-button>
      </div>

      <div class="editor-layout">
        <aside v-if="!isPhone" class="left-column">
          <LeftPanelHost
            v-model:tab="leftTab"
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
        </aside>

        <main class="editor-center">
          <section class="stage-console">
            <header class="stage-head">
              <div class="stage-head__title">
                <span class="stage-kicker">SEQUENCE</span>
                <strong>{{ displaySequence.name }}</strong>
                <span class="stage-format">{{ sequenceFormatLabel }}</span>
              </div>
              <div class="stage-head__meta">
                <span class="stage-pill">{{ displaySequence.tracks.length }} 轨</span>
                <span class="stage-pill">
                  {{ displaySequence.tracks.reduce((total, track) => total + track.items.length, 0) }} 片段
                </span>
                <span v-if="draftMode" class="stage-pill stage-pill--draft">
                  AI 草稿 r{{ agent.draftRevision ?? 0 }} · 只读
                </span>
                <span v-else-if="store.saveState === 'conflict'" class="stage-pill stage-pill--danger">
                  冲突只读
                </span>
              </div>
            </header>

            <section class="preview-dock" aria-label="预览">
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
                @update:playing="previewPlaying = $event"
              />
            </section>

            <div class="stage-bar">
              <button
                type="button"
                class="stage-play"
                :disabled="!displaySequence.duration_ms"
                :aria-label="previewPlaying ? '暂停' : '播放'"
                :title="previewPlaying ? '暂停（空格）' : '播放（空格）'"
                @click="togglePreview"
              >
                <el-icon :size="15">
                  <VideoPause v-if="previewPlaying" />
                  <VideoPlay v-else />
                </el-icon>
              </button>
              <div class="stage-time">
                <strong>{{ formatTimecode(store.playheadMs, fps) }}</strong>
                <span>/ {{ formatTimecode(displaySequence.duration_ms, fps) }}</span>
              </div>
              <input
                class="stage-scrub"
                type="range"
                min="0"
                :max="Math.max(1, displaySequence.duration_ms)"
                step="1"
                :value="store.playheadMs"
                :disabled="!displaySequence.duration_ms"
                aria-label="播放进度"
                :style="{ '--progress': `${displaySequence.duration_ms ? Math.min(100, Math.max(0, (store.playheadMs / displaySequence.duration_ms) * 100)) : 0}%` }"
                @input="handlePreviewScrub"
              />
              <span class="stage-hint">
                {{ draftMode ? 'AI 草稿预览' : store.saveState === 'conflict' ? '冲突只读，刷新后继续' : '空格播放 · S 分割 · M 标记' }}
              </span>
            </div>

            <section class="timeline-panel" aria-label="时间线">
              <div class="timeline-toolbar">
                <div class="tool-cluster">
                  <span class="tool-label">编辑</span>
                  <button
                    type="button"
                    class="tl-btn"
                    :disabled="disabled"
                    title="撤销上一步操作（Ctrl+Z）"
                    aria-label="撤销"
                    @click="handleUndo"
                  >
                    <el-icon><RefreshLeft /></el-icon>
                  </button>
                  <button
                    type="button"
                    class="tl-btn"
                    :disabled="!canSplit"
                    title="在播放头处分割（S）"
                    aria-label="分割"
                    @click="handleSplit"
                  >
                    <el-icon><Scissor /></el-icon>
                  </button>
                  <button
                    type="button"
                    class="tl-btn"
                    :disabled="!selectedCount || disabled || selectionLocked"
                    title="删除选中片段（Delete）"
                    aria-label="删除"
                    @click="handleDelete"
                  >
                    <el-icon><Delete /></el-icon>
                    <span v-if="selectedCount > 1" class="tool-badge">{{ selectedCount }}</span>
                  </button>
                  <button
                    v-if="store.selectedGroup"
                    type="button"
                    class="tl-btn"
                    :disabled="disabled"
                    title="解除音视频联动（L）"
                    aria-label="解除联动"
                    @click="handleUnlink"
                  >
                    <el-icon><Link /></el-icon>
                  </button>
                </div>

                <div class="tool-cluster">
                  <span class="tool-label">添加</span>
                  <button
                    type="button"
                    class="tl-btn"
                    :disabled="disabled"
                    title="在播放头处添加文字"
                    aria-label="添加文字"
                    @click="handleCreateText"
                  >
                    <el-icon><EditPen /></el-icon>
                  </button>
                  <button
                    type="button"
                    class="tl-btn"
                    :disabled="disabled"
                    title="在播放头处添加标记（M）"
                    aria-label="添加标记"
                    @click="handleAddMarker"
                  >
                    <el-icon><Plus /></el-icon>
                  </button>
                  <el-dropdown :disabled="disabled" @command="handleAddTrack">
                    <button
                      type="button"
                      class="tl-btn tl-btn--text"
                      :disabled="disabled"
                      title="添加视频/音频/字幕/叠加轨道"
                    >
                      <el-icon><Plus /></el-icon>
                      <span>轨道</span>
                    </button>
                    <template #dropdown>
                      <el-dropdown-menu>
                        <el-dropdown-item command="video">添加视频轨</el-dropdown-item>
                        <el-dropdown-item command="audio">添加音频轨</el-dropdown-item>
                        <el-dropdown-item command="subtitle">添加字幕轨</el-dropdown-item>
                        <el-dropdown-item command="overlay">添加叠加轨</el-dropdown-item>
                      </el-dropdown-menu>
                    </template>
                  </el-dropdown>
                  <button
                    type="button"
                    class="tl-btn"
                    :disabled="checkingProject"
                    title="校验当前序列的片段、轨道和引用"
                    aria-label="检查工程"
                    @click="handleCheckProject"
                  >
                    <el-icon><CircleCheck /></el-icon>
                  </button>
                </div>

                <div class="tool-cluster tool-cluster--right">
                  <span class="toolbar-time">{{ formatTimecode(store.playheadMs, fps) }}</span>
                  <span v-if="selectedCount > 1" class="selection-count">已选 {{ selectedCount }}</span>
                  <label class="tool-select-wrap" title="删除模式">
                    <select v-model="store.rippleMode" class="tool-select" :disabled="disabled">
                      <option value="lift">留空</option>
                      <option value="ripple">波纹</option>
                    </select>
                  </label>
                  <label class="tool-select-wrap" title="波纹范围">
                    <select v-model="store.rippleScope" class="tool-select" :disabled="disabled">
                      <option value="linked">联动组</option>
                      <option value="track">整条轨</option>
                      <option value="all_tracks">所有轨</option>
                    </select>
                  </label>
                  <div class="zoom-cluster">
                    <button
                      type="button"
                      class="tl-btn"
                      :disabled="disabled && !draftMode"
                      title="缩小时间线（Ctrl+滚轮）"
                      aria-label="缩小时间线"
                      @click="zoomOut"
                    >
                      <el-icon><ZoomOut /></el-icon>
                    </button>
                    <span class="zoom-value">{{ Math.round(store.pxPerSecond) }}</span>
                    <button
                      type="button"
                      class="tl-btn"
                      :disabled="disabled && !draftMode"
                      title="放大时间线（Ctrl+滚轮）"
                      aria-label="放大时间线"
                      @click="zoomIn"
                    >
                      <el-icon><ZoomIn /></el-icon>
                    </button>
                    <button
                      type="button"
                      class="tl-btn"
                      :disabled="disabled && !draftMode"
                      title="让整条时间线适配窗口"
                      aria-label="适配时间线"
                      @click="fitTimeline"
                    >
                      <el-icon><FullScreen /></el-icon>
                    </button>
                  </div>
                </div>
              </div>

              <div class="timeline-canvas-host">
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
              </div>
            </section>
          </section>
        </main>

        <aside v-if="!isPhone" class="right-column">
          <InspectorHost
            v-model:tab="rightTab"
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
        </aside>

        <section v-if="isPhone" class="mobile-panel" aria-live="polite">
          <LeftPanelHost
            v-if="
              mobileTab === 'assets' ||
              mobileTab === 'library' ||
              mobileTab === 'storyboard' ||
              mobileTab === 'transcript'
            "
            :tab="mobileLeftTab"
            :project="project"
            :busy="disabled"
            :uploading="uploading"
            :upload-progress="uploadProgress"
            :selected-asset-id="store.selectedAssetId"
            :link-audio="store.linkAudio"
            @update:tab="mobileTab = $event"
            @add="addAsset"
            @select="store.selectAsset"
            @update:link-audio="store.linkAudio = $event"
            @upload="handleUploadFile"
            @refresh="handleRefresh"
            @delete="handleDeleteAsset"
            @replace="handleReplaceAsset"
            @update-library="handleUpdateLibraryAsset"
          />
          <InspectorHost
            v-else-if="mobileTab === 'inspector'"
            v-model:tab="rightTab"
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
          <div v-else-if="mobileTab === 'versions'" class="mobile-panel__scroll">
            <VersionPanel />
          </div>
          <AgentPanel
            v-else-if="mobileTab === 'ai' && projectId"
            :project-id="projectId"
            :assets-by-id="store.assetsById"
            :selected-item-ids="store.selectedItemIds"
            :playhead-ms="store.playheadMs"
          />
        </section>

        <nav v-if="isPhone" class="mobile-tabs" aria-label="编辑面板">
          <button
            v-for="entry in mobileTabs"
            :key="entry.key"
            type="button"
            :class="{ active: mobileTab === entry.key }"
            :aria-current="mobileTab === entry.key ? 'page' : undefined"
            @click="mobileTab = entry.key"
          >
            {{ entry.label }}
          </button>
        </nav>
      </div>
    </template>

    <ShortcutsDialog v-model="shortcutsVisible" />
    <RenderDialog v-model="renderVisible" />

    <el-drawer
      v-if="!isPhone"
      v-model="agentVisible"
      title="AI 剪辑"
      size="440px"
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
  --line: var(--ed-line);
  --line-strong: var(--ed-line-strong);
  --panel: var(--ed-surface);
  --panel-raised: var(--paper-50);
  --panel-soft: var(--ed-surface-2);
  --surface-soft: var(--ed-surface-2);
  --surface-tint: var(--ed-surface-2);
  --text: var(--ink-900);
  --text-soft: var(--ink-700);
  --muted: var(--ink-500);
  --faint: var(--ink-300);
  --ember: var(--thread-600);
  --ember-bright: var(--thread-600);
  --ember-soft: var(--thread-100);

  display: flex;
  height: 100dvh;
  flex-direction: column;
  overflow: hidden;
  color: var(--ink-900);
  background:
    radial-gradient(circle at 20% 0%, rgba(255, 246, 228, 0.5), transparent 46%),
    var(--ed-bg);
  font-family: var(--font-body);
}

/* ---------- 顶栏：剪辑场记条 ---------- */
.editor-head {
  position: relative;
  z-index: 10;
  display: flex;
  min-height: 58px;
  flex: 0 0 auto;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 8px 16px;
  background: var(--paper-100);
  border-bottom: 1px solid rgba(35, 28, 22, 0.55);
  box-shadow: 0 8px 20px -18px rgba(35, 28, 22, 0.7);
}

.editor-head::after {
  position: absolute;
  right: 0;
  bottom: -2px;
  left: 0;
  height: 4px;
  background-image: var(--grain);
  background-size: 140px 140px;
  content: "";
  mix-blend-mode: multiply;
  opacity: 0.06;
  pointer-events: none;
}

.slate-left {
  display: flex;
  min-width: 0;
  flex: 1 1 auto;
  align-items: center;
  gap: 12px;
}

.back-link {
  display: grid;
  width: 34px;
  height: 34px;
  flex: 0 0 auto;
  padding: 0;
  place-items: center;
  color: var(--ink-900);
  background: var(--paper-50);
  border: 1px solid var(--ink-900);
  border-radius: 3px;
  box-shadow: 2px 2px 0 rgba(35, 28, 22, 0.78);
  transition:
    transform var(--dur-fast) var(--ease-paper),
    box-shadow var(--dur-fast) var(--ease-paper),
    color var(--dur-fast);
}

.back-link:hover {
  color: var(--thread-600);
  box-shadow: 3px 3px 0 rgba(35, 28, 22, 0.82);
  transform: translate(-1px, -1px);
}

.slate-title {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 1px;
}

.slate-kicker {
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 8px;
  letter-spacing: 0.16em;
  white-space: nowrap;
}

.slate-title-row {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 8px;
}

.slate-title h1 {
  overflow: hidden;
  margin: 0;
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 20px;
  font-weight: 700;
  line-height: 1.18;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.revision,
.save-state {
  flex: 0 0 auto;
  padding: 1px 6px;
  color: var(--ink-500);
  background: rgba(252, 248, 238, 0.7);
  border: 1px solid var(--ed-line-strong);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 9px;
  line-height: 1.6;
  white-space: nowrap;
}

.save-state--saved {
  color: var(--success);
  border-color: rgba(62, 106, 78, 0.35);
}

.save-state--saving {
  color: var(--warning);
  border-color: rgba(165, 102, 20, 0.4);
}

.save-state--conflict,
.save-state--error {
  color: var(--thread-700);
  background: var(--thread-100);
  border-color: rgba(182, 58, 46, 0.45);
}

.slate-actions {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 8px;
}

.slate-btn {
  display: inline-flex;
  height: 34px;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 0 12px;
  color: var(--ink-900);
  background: var(--paper-50);
  border: 1px solid var(--ink-900);
  border-radius: 3px;
  box-shadow: 2px 2px 0 rgba(35, 28, 22, 0.78);
  font-size: 12px;
  font-weight: 700;
  white-space: nowrap;
  transition:
    transform var(--dur-fast) var(--ease-paper),
    box-shadow var(--dur-fast) var(--ease-paper),
    background-color var(--dur-fast);
}

.slate-btn:hover:not(:disabled) {
  box-shadow: 3px 3px 0 rgba(35, 28, 22, 0.82);
  transform: translate(-1px, -1px);
}

.slate-btn:active:not(:disabled) {
  box-shadow: 1px 1px 0 rgba(35, 28, 22, 0.82);
  transform: translate(1px, 1px);
}

.slate-btn:disabled {
  cursor: not-allowed;
  opacity: 0.45;
}

.slate-btn--icon {
  width: 34px;
  padding: 0;
}

.slate-btn--paper {
  background: var(--paper-50);
}

.slate-btn--ghost {
  color: var(--ink-700);
  background: transparent;
  border-color: var(--ink-300);
  box-shadow: none;
}

.slate-btn--ghost:hover:not(:disabled) {
  background: var(--paper-50);
  border-color: var(--ink-900);
  box-shadow: none;
  transform: none;
}

.slate-btn--export {
  color: var(--paper-50);
  background: var(--thread-600);
  border-color: var(--thread-700);
  box-shadow: 2px 2px 0 var(--ink-900);
}

.slate-btn--export:hover:not(:disabled) {
  color: var(--paper-50);
  background: var(--thread-700);
  box-shadow: 3px 3px 0 var(--ink-900);
}

.head-upload :deep(.el-upload) {
  display: inline-flex;
}

/* ---------- 横幅 ---------- */
.editor-banner {
  display: flex;
  flex: 0 0 auto;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  margin: 6px 12px 0;
  padding: 7px 10px;
  border: 1px solid var(--ed-line-strong);
  border-radius: 4px;
  background: var(--paper-50);
  font-size: 11px;
  line-height: 1.5;
}

.editor-banner--conflict {
  color: var(--thread-700);
  background: var(--thread-100);
  border-color: rgba(182, 58, 46, 0.5);
}

.editor-banner--draft {
  color: var(--ink-900);
  background: var(--note-yellow);
  border-color: rgba(165, 102, 20, 0.45);
}

.editor-banner--draft span {
  display: block;
  font-weight: 600;
}

.editor-banner--draft small {
  display: block;
  margin-top: 1px;
  color: var(--ink-700);
}

.editor-banner--recover {
  color: var(--ink-700);
  background: var(--paper-100);
}

.editor-banner--error {
  color: var(--danger);
  background: var(--thread-100);
  border-color: rgba(166, 47, 37, 0.4);
}

.editor-banner--ok {
  color: var(--success);
  background: #e6efe5;
  border-color: rgba(62, 106, 78, 0.4);
}

.editor-banner--warn {
  color: var(--warning);
  background: #f8edcf;
  border-color: rgba(165, 102, 20, 0.4);
}

.draft-banner-actions {
  display: flex;
  flex: 0 0 auto;
  flex-wrap: wrap;
  gap: 4px;
}

.changed-list {
  margin: 3px 0 0;
  padding-left: 16px;
  font-family: var(--font-mono);
  font-size: 10px;
  line-height: 1.5;
}

/* ---------- 工作台网格 ---------- */
.editor-layout {
  display: grid;
  min-height: 0;
  flex: 1 1 auto;
  grid-template-columns: minmax(292px, 21.5vw) minmax(0, 1fr) minmax(326px, 24.5vw);
  gap: 10px;
  padding: 10px 12px 12px;
}

.left-column,
.right-column {
  display: flex;
  min-width: 0;
  min-height: 0;
  flex-direction: column;
  overflow: hidden;
  background: var(--ed-surface);
  border: 1px solid var(--ed-line-strong);
  border-radius: 6px;
  box-shadow: 0 12px 26px -22px rgba(35, 28, 22, 0.75);
}

/* ---------- 中央舞台控制台 ---------- */
.editor-center {
  display: flex;
  min-width: 0;
  min-height: 0;
}

.stage-console {
  display: grid;
  min-width: 0;
  min-height: 0;
  flex: 1 1 auto;
  grid-template-rows: 32px minmax(170px, 1.1fr) 38px minmax(210px, 0.9fr);
  overflow: hidden;
  background: var(--ed-surface);
  border: 1px solid var(--ed-line-strong);
  border-radius: 6px;
  box-shadow: 0 14px 30px -24px rgba(35, 28, 22, 0.8);
}

.stage-head {
  display: flex;
  min-width: 0;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 0 12px;
  color: var(--paper-100);
  background: var(--ink-900);
  border-bottom: 1px solid #000;
}

.stage-head__title {
  display: flex;
  min-width: 0;
  align-items: baseline;
  gap: 8px;
}

.stage-kicker {
  color: rgba(246, 238, 221, 0.48);
  font-family: var(--font-mono);
  font-size: 8px;
  letter-spacing: 0.15em;
}

.stage-head__title strong {
  overflow: hidden;
  font-size: 12px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.stage-format {
  color: rgba(246, 238, 221, 0.6);
  font-family: var(--font-mono);
  font-size: 9px;
  white-space: nowrap;
}

.stage-head__meta {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 5px;
}

.stage-pill {
  padding: 1px 6px;
  color: rgba(246, 238, 221, 0.8);
  border: 1px solid rgba(246, 238, 221, 0.22);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 8px;
  white-space: nowrap;
}

.stage-pill--draft {
  color: var(--ink-900);
  background: var(--note-yellow);
  border-color: var(--note-yellow);
}

.stage-pill--danger {
  color: var(--paper-50);
  background: var(--thread-600);
  border-color: var(--thread-600);
}

.preview-dock {
  min-width: 0;
  min-height: 0;
  overflow: hidden;
  background: var(--ed-stage);
}

.preview-dock :deep(.preview-stage) {
  display: flex;
  height: 100%;
  flex-direction: column;
  border: 0;
  border-radius: 0;
  background: var(--ed-stage);
}

.preview-dock :deep(.preview-head),
.preview-dock :deep(.transport),
.preview-dock :deep(.preview-foot) {
  display: none;
}

.preview-dock :deep(.video-stage) {
  height: auto !important;
  min-height: 0;
  flex: 1 1 auto;
  padding: 10px;
  background:
    radial-gradient(circle at 50% 44%, #2b241e 0%, var(--ed-stage) 68%) !important;
  border: 0 !important;
}

.preview-dock :deep(.preview-frame) {
  max-width: 100%;
  max-height: 100%;
  border: 0 !important;
  border-radius: 1px;
  box-shadow: 0 0 0 1px rgba(255, 250, 240, 0.1), 0 22px 44px rgba(0, 0, 0, 0.5);
}

.preview-dock :deep(.frame-play) {
  color: var(--paper-50) !important;
  background: var(--thread-600) !important;
  border: 1px solid rgba(255, 250, 240, 0.85) !important;
  border-radius: 999px !important;
}

/* 走带条 */
.stage-bar {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 10px;
  padding: 0 12px;
  background: var(--paper-100);
  border-top: 1px solid rgba(35, 28, 22, 0.55);
  border-bottom: 1px solid var(--ed-line-strong);
}

.stage-play {
  display: grid;
  width: 28px;
  height: 28px;
  flex: 0 0 auto;
  padding: 0;
  place-items: center;
  color: var(--paper-50);
  background: var(--thread-600);
  border: 1px solid var(--thread-700);
  border-radius: 50%;
  box-shadow: 0 2px 0 rgba(35, 28, 22, 0.45);
}

.stage-play:hover:not(:disabled) {
  background: var(--ink-900);
  border-color: var(--ink-900);
}

.stage-play:disabled {
  cursor: not-allowed;
  opacity: 0.4;
}

.stage-time {
  display: flex;
  flex: 0 0 auto;
  align-items: baseline;
  gap: 4px;
  font-family: var(--font-mono);
  white-space: nowrap;
}

.stage-time strong {
  color: var(--ink-900);
  font-size: 12px;
  font-weight: 700;
}

.stage-time span {
  color: var(--ink-500);
  font-size: 10px;
}

.stage-scrub {
  height: 6px;
  min-width: 30px;
  flex: 1 1 auto;
  appearance: none;
  background: linear-gradient(
    90deg,
    var(--thread-600) var(--progress, 0%),
    var(--paper-300) var(--progress, 0%)
  );
  border: 0;
  border-radius: 999px;
  cursor: pointer;
}

.stage-scrub::-webkit-slider-thumb {
  width: 13px;
  height: 13px;
  appearance: none;
  background: var(--paper-50);
  border: 2px solid var(--thread-600);
  border-radius: 50%;
  box-shadow: 0 1px 2px rgba(35, 28, 22, 0.35);
}

.stage-scrub::-moz-range-thumb {
  width: 13px;
  height: 13px;
  background: var(--paper-50);
  border: 2px solid var(--thread-600);
  border-radius: 50%;
}

.stage-hint {
  max-width: 210px;
  flex: 0 1 auto;
  overflow: hidden;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 9px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 时间线 */
.timeline-panel {
  display: flex;
  min-width: 0;
  min-height: 0;
  flex-direction: column;
  overflow: hidden;
  background: var(--ed-surface);
}

.timeline-toolbar {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 8px;
  padding: 7px 10px;
  overflow-x: auto;
  background: var(--ed-surface-2);
  border-bottom: 1px solid var(--ed-line-strong);
  scrollbar-width: thin;
}

.tool-cluster {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 3px;
  padding-right: 8px;
  border-right: 1px solid var(--ed-line);
}

.tool-cluster--right {
  margin-left: auto;
  padding-right: 0;
  border-right: 0;
}

.tool-label {
  margin-right: 2px;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 8px;
  letter-spacing: 0.08em;
  white-space: nowrap;
}

.tl-btn {
  position: relative;
  display: inline-flex;
  height: 28px;
  min-width: 28px;
  align-items: center;
  justify-content: center;
  gap: 4px;
  padding: 0 6px;
  color: var(--ink-800, var(--ink-900));
  background: var(--paper-50);
  border: 1px solid var(--ed-line);
  border-radius: 3px;
  font-size: 11px;
  font-weight: 600;
  white-space: nowrap;
}

.tl-btn:hover:not(:disabled) {
  color: var(--ink-900);
  background: #fffdf8;
  border-color: var(--ink-900);
}

.tl-btn:disabled {
  cursor: not-allowed;
  opacity: 0.4;
}

.tl-btn--text {
  padding: 0 8px;
}

.tool-badge {
  position: absolute;
  top: -4px;
  right: -4px;
  display: grid;
  min-width: 14px;
  height: 14px;
  padding: 0 3px;
  place-items: center;
  color: var(--paper-50);
  background: var(--thread-600);
  border-radius: 999px;
  font-family: var(--font-mono);
  font-size: 8px;
}

.toolbar-time {
  padding: 2px 7px;
  color: var(--paper-100);
  background: var(--ink-900);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 10px;
  white-space: nowrap;
}

.selection-count {
  color: var(--thread-700);
  font-family: var(--font-mono);
  font-size: 9px;
  white-space: nowrap;
}

.tool-select-wrap {
  display: inline-flex;
}

.tool-select {
  height: 28px;
  padding: 0 18px 0 7px;
  appearance: none;
  color: var(--ink-800, var(--ink-900));
  background:
    url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='8' height='6'%3E%3Cpath d='M1 1l3 3 3-3' fill='none' stroke='%236c5d4d' stroke-width='1.4'/%3E%3C/svg%3E")
      no-repeat right 5px center / 8px 6px,
    var(--paper-50);
  border: 1px solid var(--ed-line);
  border-radius: 3px;
  font: inherit;
  font-size: 10px;
}

.tool-select:disabled {
  opacity: 0.45;
}

.zoom-cluster {
  display: flex;
  align-items: center;
  gap: 2px;
}

.zoom-value {
  min-width: 28px;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 9px;
  text-align: center;
}

.timeline-canvas-host {
  display: flex;
  min-height: 0;
  flex: 1 1 auto;
}

.timeline-canvas-host :deep(.timeline-shell) {
  height: auto;
  max-height: none;
  min-height: 0;
  flex: 1 1 auto;
  border: 0;
  border-radius: 0;
  background: var(--ed-surface);
}

/* ---------- 手机竖屏 ---------- */
.mobile-panel {
  display: flex;
  min-height: 0;
  flex: 1 1 auto;
  flex-direction: column;
  overflow: hidden;
  background: var(--ed-surface);
}

.mobile-panel > :deep(*) {
  min-height: 0;
  flex: 1 1 auto;
}

.mobile-panel__scroll {
  overflow-y: auto;
}

.mobile-tabs {
  display: flex;
  flex: 0 0 auto;
  gap: 2px;
  padding: 5px 6px calc(5px + env(safe-area-inset-bottom));
  overflow-x: auto;
  background: var(--paper-100);
  border-top: 1px solid var(--ink-900);
  scrollbar-width: none;
}

.mobile-tabs::-webkit-scrollbar {
  display: none;
}

.mobile-tabs button {
  min-width: 50px;
  min-height: 42px;
  flex: 1 0 50px;
  padding: 4px 6px;
  color: var(--ink-500);
  background: transparent;
  border: 1px solid transparent;
  border-radius: 3px;
  font-size: 12px;
  white-space: nowrap;
}

.mobile-tabs button.active {
  color: var(--paper-50);
  background: var(--ink-900);
  border-color: var(--ink-900);
  font-weight: 700;
}

/* ---------- 加载 / 错误 ---------- */
.editor-loading {
  padding: 16px;
}

.skeleton {
  display: block;
  border-radius: 5px;
  background: linear-gradient(90deg, #e5dac7 25%, #f2e9d9 50%, #e5dac7 75%);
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
  gap: 10px;
  grid-template-columns: minmax(280px, 21vw) minmax(0, 1fr) minmax(310px, 24vw);
}

.skeleton-panel {
  height: 340px;
}

.skeleton-panel--tall {
  height: 520px;
}

@keyframes shimmer {
  to {
    background-position: -200% 0;
  }
}

.editor-error {
  display: flex;
  min-height: 100%;
  align-items: center;
  flex-direction: column;
  justify-content: center;
  padding: 40px 20px;
  text-align: center;
}

.error-code {
  color: var(--thread-600);
  font-family: var(--font-mono);
  font-size: 11px;
  letter-spacing: 0.08em;
}

.editor-error h1 {
  margin-top: 10px;
  font-family: var(--font-display);
  font-size: clamp(28px, 4vw, 40px);
  font-weight: 700;
}

.editor-error p {
  max-width: 430px;
  margin-top: 10px;
  color: var(--ink-500);
  font-size: 13px;
  line-height: 1.7;
}

.error-actions {
  display: flex;
  gap: 8px;
  margin-top: 18px;
}

/* ---------- 响应式 ---------- */
@media (max-width: 1440px) {
  .editor-layout,
  .skeleton-grid {
    grid-template-columns: minmax(280px, 21vw) minmax(0, 1fr) minmax(310px, 24vw);
  }
}

@media (max-width: 1280px) {
  .editor-layout,
  .skeleton-grid {
    grid-template-columns: minmax(254px, 20vw) minmax(0, 1fr) minmax(290px, 24vw);
  }

  .stage-hint {
    display: none;
  }
}

@media (max-width: 1100px) {
  .editor-layout,
  .skeleton-grid {
    grid-template-columns: 252px minmax(0, 1fr) 296px;
  }
}

@media (max-width: 1023px) {
  .editor-layout,
  .skeleton-grid {
    display: flex;
    min-height: 0;
    flex-direction: column;
    gap: 0;
    padding: 0;
  }

  .left-column,
  .right-column {
    display: none;
  }

  .editor-head {
    min-height: 46px;
    gap: 6px;
    padding: 5px 8px;
  }

  .slate-left {
    gap: 7px;
  }

  .back-link {
    width: 32px;
    height: 32px;
    box-shadow: 1px 1px 0 rgba(35, 28, 22, 0.7);
  }

  .slate-kicker,
  .slate-title .revision {
    display: none;
  }

  .slate-title h1 {
    max-width: 32vw;
    font-size: 15px;
  }

  .save-state {
    max-width: 74px;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .slate-actions {
    gap: 4px;
  }

  .slate-actions .desktop-only,
  .slate-actions .head-upload,
  .slate-btn__label {
    display: none;
  }

  .slate-btn {
    width: 32px;
    height: 32px;
    padding: 0;
    box-shadow: 1px 1px 0 rgba(35, 28, 22, 0.7);
  }

  .editor-banner {
    flex-direction: column;
    gap: 5px;
    margin: 4px 6px 0;
    padding: 6px 8px;
  }

  .draft-banner-actions {
    width: 100%;
  }

  .editor-center {
    height: auto;
    min-height: 0;
    flex: 0 0 auto;
  }

  .stage-console {
    grid-template-rows: 26px minmax(126px, 23dvh) 36px minmax(152px, 25dvh);
    border: 0;
    border-bottom: 1px solid var(--ed-line-strong);
    border-radius: 0;
    box-shadow: none;
  }

  .stage-head {
    padding: 0 8px;
  }

  .stage-kicker,
  .stage-format,
  .stage-head__meta .stage-pill:not(:last-child) {
    display: none;
  }

  .preview-dock :deep(.video-stage) {
    padding: 4px;
  }

  .stage-bar {
    gap: 6px;
    padding: 0 8px;
  }

  .stage-play {
    width: 26px;
    height: 26px;
  }

  .stage-time strong {
    font-size: 11px;
  }

  .stage-time span {
    display: none;
  }

  .timeline-toolbar {
    gap: 5px;
    padding: 4px 6px;
  }

  .tool-label {
    display: none;
  }

  .tool-cluster {
    gap: 2px;
    padding-right: 5px;
  }

  .tl-btn {
    height: 26px;
    min-width: 26px;
    padding: 0 4px;
  }

  .tl-btn--text span {
    display: none;
  }

  .tool-select {
    height: 26px;
    padding: 0 16px 0 5px;
    font-size: 9px;
  }

  .zoom-value {
    display: none;
  }

  .timeline-canvas-host :deep(.track-heads) {
    width: 76px;
    flex-basis: 76px;
  }

  .mobile-panel {
    border-bottom: 0;
  }

  .mobile-tabs {
    position: relative;
    z-index: 5;
  }
}
</style>