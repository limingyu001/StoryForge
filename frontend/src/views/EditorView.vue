<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'

import { extractErrorMessage } from '@/api/client'
import { getSpeechIntervals, validateSequence } from '@/api/editing'
import { deleteMedia, uploadVideo } from '@/api/projects'
import type { EditingAsset, EditingSequence, SpeechInterval } from '@/types/editing'
import { Close, CopyDocument, Delete, Scissor, Setting } from '@element-plus/icons-vue'

import BackButton from '@/components/BackButton.vue'
import AgentPanel from '@/components/editor/AgentPanel.vue'
import InspectorHost, { type InspectorTab } from '@/components/editor/InspectorHost.vue'
import LeftPanelHost from '@/components/editor/LeftPanelHost.vue'
import RenderDialog from '@/components/editor/RenderDialog.vue'
import ShortcutsDialog from '@/components/editor/ShortcutsDialog.vue'
import CenterStage from '@/components/editor/shell/CenterStage.vue'
import EditorStatusBanners from '@/components/editor/shell/EditorStatusBanners.vue'
import EditorTopBar from '@/components/editor/shell/EditorTopBar.vue'
import LeftDock from '@/components/editor/shell/LeftDock.vue'
import MobileEditorTabs from '@/components/editor/shell/MobileEditorTabs.vue'
import MobileSheet from '@/components/editor/shell/MobileSheet.vue'
import RightDock from '@/components/editor/shell/RightDock.vue'
import SubtitleCategoryPanel from '@/components/editor/shell/SubtitleCategoryPanel.vue'
import TimelinePanel from '@/components/editor/shell/TimelinePanel.vue'
import TransitionCategoryPanel from '@/components/editor/shell/TransitionCategoryPanel.vue'
import { usePortrait } from '@/composables/usePortrait'
import { useRecordingSession } from '@/composables/useRecordingSession'
import { useAgentStore } from '@/stores/agent'
import { useEditingStore } from '@/stores/editing'
import type { AgentKeepDraftResult } from '@/types/agent'
import {
  LAYOUT_RESIZE_STEP,
  clampLeftPanelWidth,
  clampRightPanelWidth,
  clampTimelinePanelHeight,
  editorLayoutStyle,
  readEditorPanelSizes,
  writeEditorPanelSizes,
  type AssetSubTab,
  type EditorPanelSizes,
  type LeftCategory,
} from '@/utils/editorDock'
import { formatTimecode, msToPx, pxToMs } from '@/utils/time'
import { validateVideoFile } from '@/utils/upload'

type LeftTab = AssetSubTab
type RightTab = InspectorTab
/** 竖屏底部抽屉：素材（含素材池/素材库/分镜）、字幕、转场、编辑（8 个检查器子页）、AI。 */
type MobileSheetTab = 'assets' | 'subtitle' | 'transition' | 'edit' | 'ai'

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
const selectedItemLabel = computed(() => {
  const item = selectedItem.value
  if (!item) return ''
  if (item.kind === 'text') return item.text.content.trim().slice(0, 16) || '文字片段'
  if (item.kind === 'overlay') return '叠加片段'
  return store.assetsById[item.source.asset_id]?.name ?? '片段'
})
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

const previewRef = ref<InstanceType<typeof CenterStage> | null>(null)
const { barProps: recordingBarProps, startRecording } = useRecordingSession({
  getPlayer: () => previewRef.value,
})

function handleSlateCommand(command: string): void {
  if (command === 'ai') openAgent()
  else if (command === 'versions') openVersions()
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
// 左栏一级分类：素材（内含 素材池/素材库/分镜 子项） / 字幕 / 转场。
const leftCategory = ref<LeftCategory>('assets')

/* ---------- 竖屏剪辑工作台：底部抽屉 tab / 高度档位 / 时间线高度档位 ---------- */
const { isPortrait } = usePortrait()
const mobileSheetTab = ref<MobileSheetTab | null>(null)
const mobileSheetHeight = ref<'half' | 'full'>('half')
const mobileSheetOpen = computed(() => mobileSheetTab.value !== null)
const mobileTimelineTall = ref(false)

const MOBILE_SHEET_TITLES: Record<MobileSheetTab, string> = {
  assets: '素材',
  subtitle: '字幕',
  transition: '转场',
  edit: '编辑',
  ai: 'AI 导演',
}
const mobileSheetTitle = computed(() =>
  mobileSheetTab.value ? MOBILE_SHEET_TITLES[mobileSheetTab.value] : '',
)

function openMobileSheet(tab: MobileSheetTab, height: 'half' | 'full' = 'half'): void {
  mobileSheetTab.value = tab
  mobileSheetHeight.value = height
}

function closeMobileSheet(): void {
  mobileSheetTab.value = null
  mobileSheetHeight.value = 'half'
}

/** 点底部主 tab：同一个 tab 再点一次就是收起。 */
function toggleMobileSheetTab(tab: MobileSheetTab): void {
  if (mobileSheetTab.value === tab) closeMobileSheet()
  else openMobileSheet(tab)
}

function toggleMobileTimelineHeight(): void {
  mobileTimelineTall.value = !mobileTimelineTall.value
}

const mobileSelectionLabel = computed(() => {
  if (selectedCount.value > 1) return `已选 ${selectedCount.value} 项`
  if (store.selectedTransitionId) return '转场'
  return selectedItem.value ? selectedItemLabel.value : ''
})

const hasMobileSelection = computed(
  () => store.selectedItemIds.length > 0 || Boolean(store.selectedTransitionId),
)

function clearMobileSelection(): void {
  store.selectItem(null)
  store.selectTransition(null)
}

/** 打开「编辑」抽屉（InspectorHost 自带 片段/滤镜/效果/文字/叠加/转场/轨道/版本 8 个子页）。 */
function openInspectorSheet(): void {
  openMobileSheet('edit')
}

/**
 * 竖屏：拖动播放头 / 预览进度条时 store 会把播放头下方的片段设为选中，
 * 这会触发「选中即开编辑抽屉」。这类"顺带选中"不该弹抽屉，所以先打个短时抑制窗口。
 */
let sheetAutoOpenMutedUntil = 0

function handlePortraitSeek(ms: number): void {
  sheetAutoOpenMutedUntil = Date.now() + 400
  store.setPlayhead(ms)
}

function handlePortraitPlayhead(ms: number): void {
  sheetAutoOpenMutedUntil = Date.now() + 400
  store.setPlayheadQuiet(ms)
}

/**
 * 竖屏：点时间线上的片段会触发选中，此时自动升起「编辑」抽屉。但拖拽、框选也会选中，
 * 所以指针还按在时间线上时先挂起，等抬手那一刻再决定（拖动超过 12px 视为拖拽，不弹抽屉）。
 */
const timelinePointerDown = ref(false)
let pointerOrigin = { x: 0, y: 0 }
let pendingSheetOpen = false

function detachTimelinePointer(): void {
  window.removeEventListener('pointerup', endTimelinePointer)
  window.removeEventListener('pointercancel', cancelTimelinePointer)
}

function beginTimelinePointer(event: PointerEvent): void {
  detachTimelinePointer()
  timelinePointerDown.value = true
  pointerOrigin = { x: event.clientX, y: event.clientY }
  // 抬手可能落在时间线外面，所以挂在 window 上收尾。
  window.addEventListener('pointerup', endTimelinePointer)
  window.addEventListener('pointercancel', cancelTimelinePointer)
}

function endTimelinePointer(event: PointerEvent): void {
  detachTimelinePointer()
  if (!timelinePointerDown.value) return
  timelinePointerDown.value = false
  const moved =
    Math.hypot(event.clientX - pointerOrigin.x, event.clientY - pointerOrigin.y) > 12
  const pending = pendingSheetOpen
  pendingSheetOpen = false
  if (moved || !pending) return
  if (isPortrait.value && mobileSheetTab.value === null) openMobileSheet('edit')
}

function cancelTimelinePointer(): void {
  detachTimelinePointer()
  timelinePointerDown.value = false
  pendingSheetOpen = false
}

function requestSheetForSelection(): void {
  if (!isPortrait.value) return
  if (Date.now() < sheetAutoOpenMutedUntil) return
  if (mobileSheetTab.value !== null) return
  if (timelinePointerDown.value) {
    pendingSheetOpen = true
    return
  }
  openMobileSheet('edit')
}

function handleMobileDelete(): void {
  const transitionId = store.selectedTransitionId
  if (transitionId) {
    void handleDeleteTransition(transitionId)
    return
  }
  void handleDelete()
}

/* ---------- 分栏拖拽：左栏宽度 / 右栏宽度（预览区宽）/ 时间线高度 ---------- */
type LayoutResizeTarget = 'left' | 'right' | 'timeline'

const layoutRef = ref<HTMLElement | null>(null)
const leftColRef = ref<HTMLElement | null>(null)
const rightColRef = ref<HTMLElement | null>(null)
const timelineDockRef = ref<HTMLElement | null>(null)
const panelSizes = reactive<EditorPanelSizes>(readEditorPanelSizes())
const layoutViewport = reactive({ width: 0, height: 0 })
const resizingPanel = ref<LayoutResizeTarget | null>(null)
let resizeStart: {
  x: number
  y: number
  left: number
  right: number
  timeline: number
} | null = null
let resizePrevious: EditorPanelSizes | null = null
let resizeMoved = false
let layoutObserver: ResizeObserver | null = null

const panelSizesCustomized = computed(
  () =>
    panelSizes.left !== null &&
    panelSizes.right !== null &&
    panelSizes.timeline !== null,
)

const layoutStyle = computed(() => {
  if (isPortrait.value) return {}
  return editorLayoutStyle(panelSizes, layoutViewport.width, layoutViewport.height)
})

function measureLayoutPanels(): EditorPanelSizes {
  return {
    left: leftColRef.value?.getBoundingClientRect().width ?? null,
    right: rightColRef.value?.getBoundingClientRect().width ?? null,
    timeline: timelineDockRef.value?.getBoundingClientRect().height ?? null,
  }
}

/** 第一次拖动时把当前（CSS 默认）尺寸量下来，之后改的就是像素值。 */
function capturePanelSizes(): boolean {
  const measured = measureLayoutPanels()
  if (!measured.left || !measured.right || !measured.timeline) return false
  panelSizes.left = measured.left
  panelSizes.right = measured.right
  panelSizes.timeline = measured.timeline
  return true
}

function clampedPanelSizes(): EditorPanelSizes {
  if (panelSizes.left === null || panelSizes.right === null || panelSizes.timeline === null) {
    return { left: panelSizes.left, right: panelSizes.right, timeline: panelSizes.timeline }
  }
  if (!(layoutViewport.width > 0) || !(layoutViewport.height > 0)) {
    return { left: panelSizes.left, right: panelSizes.right, timeline: panelSizes.timeline }
  }
  const left = clampLeftPanelWidth(panelSizes.left, layoutViewport.width, panelSizes.right)
  const right = clampRightPanelWidth(panelSizes.right, layoutViewport.width, left)
  const timeline = clampTimelinePanelHeight(panelSizes.timeline, layoutViewport.height)
  return { left, right, timeline }
}

function applyClampedSizes(): void {
  const clamped = clampedPanelSizes()
  panelSizes.left = clamped.left
  panelSizes.right = clamped.right
  panelSizes.timeline = clamped.timeline
}

function persistPanelSizes(): void {
  applyClampedSizes()
  writeEditorPanelSizes({
    left: panelSizes.left,
    right: panelSizes.right,
    timeline: panelSizes.timeline,
  })
}

function resetPanelSizes(): void {
  panelSizes.left = null
  panelSizes.right = null
  panelSizes.timeline = null
  writeEditorPanelSizes({ left: null, right: null, timeline: null })
}

function onLayoutPointerMove(event: PointerEvent): void {
  const target = resizingPanel.value
  const start = resizeStart
  if (!target || !start) return
  const dx = event.clientX - start.x
  const dy = event.clientY - start.y
  if (dx !== 0 || dy !== 0) resizeMoved = true
  if (target === 'left') panelSizes.left = start.left + dx
  else if (target === 'right') panelSizes.right = start.right - dx
  else panelSizes.timeline = start.timeline - dy
}

function stopLayoutResize(): void {
  if (!resizingPanel.value) return
  resizingPanel.value = null
  resizeStart = null
  window.removeEventListener('pointermove', onLayoutPointerMove)
  window.removeEventListener('pointerup', stopLayoutResize)
  window.removeEventListener('pointercancel', stopLayoutResize)
  if (!resizeMoved && resizePrevious) {
    // 只是点了一下分隔条（例如为了双击复位）：恢复拖动前状态，不写持久化记录。
    panelSizes.left = resizePrevious.left
    panelSizes.right = resizePrevious.right
    panelSizes.timeline = resizePrevious.timeline
  } else {
    persistPanelSizes()
  }
  resizePrevious = null
  resizeMoved = false
}

function startLayoutResize(target: LayoutResizeTarget, event: PointerEvent): void {
  if (event.button !== 0 || isPortrait.value) return
  event.preventDefault()
  // preventDefault 会挡住默认聚焦，手动聚焦后方向键才能接着微调。
  ;(event.currentTarget as HTMLElement | null)?.focus?.()
  const previous: EditorPanelSizes = {
    left: panelSizes.left,
    right: panelSizes.right,
    timeline: panelSizes.timeline,
  }
  if (panelSizesCustomized.value) {
    applyClampedSizes()
  } else if (!capturePanelSizes()) {
    return
  }
  resizePrevious = previous
  resizeMoved = false
  resizingPanel.value = target
  resizeStart = {
    x: event.clientX,
    y: event.clientY,
    left: panelSizes.left ?? 0,
    right: panelSizes.right ?? 0,
    timeline: panelSizes.timeline ?? 0,
  }
  window.addEventListener('pointermove', onLayoutPointerMove)
  window.addEventListener('pointerup', stopLayoutResize)
  window.addEventListener('pointercancel', stopLayoutResize)
}

function nudgeLayoutPanel(target: LayoutResizeTarget, delta: number): void {
  if (isPortrait.value) return
  if (!panelSizesCustomized.value && !capturePanelSizes()) return
  applyClampedSizes()
  if (!(layoutViewport.width > 0) || !(layoutViewport.height > 0)) return
  const left = panelSizes.left ?? 0
  const right = panelSizes.right ?? 0
  const timeline = panelSizes.timeline ?? 0
  if (target === 'left') {
    panelSizes.left = clampLeftPanelWidth(left + delta, layoutViewport.width, right)
  } else if (target === 'right') {
    panelSizes.right = clampRightPanelWidth(right + delta, layoutViewport.width, left)
  } else {
    panelSizes.timeline = clampTimelinePanelHeight(timeline + delta, layoutViewport.height)
  }
  writeEditorPanelSizes(clampedPanelSizes())
}

watch(layoutRef, (element) => {
  layoutObserver?.disconnect()
  layoutObserver = null
  if (!element || typeof ResizeObserver === 'undefined') return
  layoutObserver = new ResizeObserver((entries) => {
    const rect = entries[0]?.contentRect
    if (!rect) return
    layoutViewport.width = rect.width
    layoutViewport.height = rect.height
  })
  layoutObserver.observe(element)
})

function openAgent(): void {
  // 桌面：AI 导演常驻右栏上块；竖屏：底部「AI」抽屉。
  if (isPortrait.value) openMobileSheet('ai')
}

function openVersions(): void {
  if (isPortrait.value) {
    rightTab.value = 'versions'
    openMobileSheet('edit')
    return
  }
  rightTab.value = 'versions'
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

// 竖屏：在时间线上选中片段/文字/叠加后，自动升起「编辑」抽屉；抽屉已开着就不抢用户当前的面板。
watch(
  () => selectedItem.value?.id,
  (id) => {
    if (!id) return
    requestSheetForSelection()
  },
)

watch(
  () => store.selectedTransitionId,
  (id) => {
    if (!id) return
    requestSheetForSelection()
  },
)

// 竖屏切回桌面（转屏）时收起底部抽屉，避免它悬在桌面三栏之上。
watch(isPortrait, (portrait) => {
  if (!portrait) closeMobileSheet()
})

onMounted(() => {
  window.addEventListener('keydown', handleKeydown)
  window.addEventListener('pagehide', flushWorkspace)
  if (projectId.value && agent.projectId !== projectId.value) {
    void agent.restore(projectId.value)
  }
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleKeydown)
  window.removeEventListener('pagehide', flushWorkspace)
  detachTimelinePointer()
  stopLayoutResize()
  layoutObserver?.disconnect()
  layoutObserver = null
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

async function handleAgentCompleted(): Promise<void> {
  draftHidden.value = false
  // A committed turn always lands on the formal document; reload so the stage
  // and timeline immediately show what AI submitted.
  await store.reload()
}

async function handleAgentKept(result: AgentKeepDraftResult): Promise<void> {
  draftHidden.value = false
  await store.reload()
  if (!result.committed) {
    ElMessage.info('草稿与正式文档一致，已直接收起。')
    return
  }
  const issueNote = result.issues.length
    ? `；仍有 ${result.issues.length} 项校验问题`
    : ''
  ElMessage.success(
    `已按你的选择保留 AI 草稿并写入正式时间线${issueNote}；可用一次撤销回退。`,
  )
}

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
  previewRef.value?.cancelKeyboardNudge?.()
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

function zoomIn(): void {
  store.setZoom(store.pxPerSecond * 1.25)
}

function zoomOut(): void {
  store.setZoom(store.pxPerSecond / 1.25)
}

/**
 * 桌面：画面宽 = 视口宽 - 左右栏 - 留白（历史估算）；竖屏：时间线通栏，
 * 取时间线容器真实宽度（扣掉轨道头 76px）。store.fitToSequence 自己再扣 24px 留白。
 */
function fitTimeline(): void {
  if (isPortrait.value) {
    const width =
      timelineDockRef.value?.clientWidth ||
      window.innerWidth - (window.innerWidth <= 1023 ? 76 : 0)
    store.fitToSequence(Math.max(width - 76, 240))
    return
  }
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
  if (store.recordingLocked) {
    if (event.key === ' ') event.preventDefault()
    return
  }

  const plain = !event.ctrlKey && !event.metaKey && !event.altKey

  const arrowDelta: Record<string, [number, number]> = {
    ArrowLeft: [-1, 0],
    ArrowRight: [1, 0],
    ArrowUp: [0, -1],
    ArrowDown: [0, 1],
  }
  const arrow = arrowDelta[event.key]
  if (arrow && !event.ctrlKey && !event.metaKey && !event.altKey) {
    const step = event.shiftKey ? 10 : 1
    const handled =
      previewRef.value?.nudgeSelected(arrow[0] * step, arrow[1] * step) ?? false
    if (handled) event.preventDefault()
    return
  }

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
    // 竖屏：Esc 先把底部抽屉收起来，再按一次才取消选中。
    if (mobileSheetOpen.value) {
      closeMobileSheet()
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
    :class="{ 'editor-view--portrait': isPortrait }"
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
        <BackButton label="返回项目" @back="goBack" />
      </div>
    </section>

    <template v-else>
      <EditorTopBar
        :project-name="project.project_name"
        :revision="project.revision"
        :save-state="store.saveState"
        :save-label="saveLabel"
        :saving="store.saving"
        :uploading="uploading"
        :can-export="!disabled && Boolean(sequence?.duration_ms)"
        :is-phone="isPortrait"
        :portrait="isPortrait"
        @back="goBack"
        @undo="handleUndo"
        @export="renderVisible = true"
        @upload="handleUploadFile"
        @command="handleSlateCommand"
      />

      <EditorStatusBanners
        :save-state="store.saveState"
        :conflict="store.conflict"
        :error="store.error"
        :recovered-from="project.recovered_from"
        :project-check="projectCheck"
        :project-check-open="projectCheckOpen"
        @refresh="handleRefresh"
        @close-check="projectCheckOpen = false"
      />

      <!-- ---------- 竖屏剪辑工作台：预览 / 选中操作条 / 时间线 / 底部抽屉 + 主 tab ---------- -->
      <div
        v-if="isPortrait"
        class="editor-mobile"
        :class="{
          'editor-mobile--sheet': mobileSheetOpen,
          'editor-mobile--sheet-full': mobileSheetOpen && mobileSheetHeight === 'full',
        }"
      >
        <main class="editor-mobile__preview">
          <CenterStage
            ref="previewRef"
            :project-id="projectId"
            :sequence="displaySequence"
            :assets-by-id="displayAssetsById"
            :fonts="displayProject?.fonts ?? []"
            :text-styles="displayProject?.text_styles ?? []"
            :default-style-id="displayProject?.settings.default_text_style_id ?? null"
            :playhead-ms="store.playheadMs"
            :fps="fps"
            :sequence-format-label="sequenceFormatLabel"
            :draft-mode="draftMode"
            :draft-revision="agent.draftRevision ?? 0"
            :conflict="store.saveState === 'conflict'"
            :recording-locked="store.recordingLocked"
            portrait
            @update-playhead="handlePortraitPlayhead"
            @seek-playhead="handlePortraitSeek"
            @show-shortcuts="shortcutsVisible = true"
          />
        </main>

        <div
          v-if="hasMobileSelection && !mobileSheetOpen"
          class="mobile-actions"
          role="toolbar"
          aria-label="选中对象快捷操作"
        >
          <span class="mobile-actions__label" :title="mobileSelectionLabel">
            {{ mobileSelectionLabel }}
          </span>
          <div class="mobile-actions__buttons">
            <button
              type="button"
              class="mobile-action"
              :disabled="!canSplit"
              aria-label="分割"
              title="在播放头分割"
              @click="handleSplit"
            >
              <el-icon :size="16"><Scissor /></el-icon>
              <span>分割</span>
            </button>
            <button
              type="button"
              class="mobile-action"
              :disabled="disabled || !selectedCount"
              aria-label="复制"
              title="复制选中片段"
              @click="handleCopy"
            >
              <el-icon :size="16"><CopyDocument /></el-icon>
              <span>复制</span>
            </button>
            <button
              type="button"
              class="mobile-action mobile-action--danger"
              :disabled="disabled || selectionLocked"
              aria-label="删除"
              title="删除选中片段"
              @click="handleMobileDelete"
            >
              <el-icon :size="16"><Delete /></el-icon>
              <span>删除</span>
            </button>
            <button
              type="button"
              class="mobile-action"
              aria-label="片段设置"
              title="打开编辑面板"
              @click="openInspectorSheet"
            >
              <el-icon :size="16"><Setting /></el-icon>
              <span>片段设置</span>
            </button>
            <button
              type="button"
              class="mobile-action"
              aria-label="取消选中"
              title="取消选中"
              @click="clearMobileSelection"
            >
              <el-icon :size="16"><Close /></el-icon>
              <span>取消选中</span>
            </button>
          </div>
        </div>

        <div
          v-show="!mobileSheetOpen"
          ref="timelineDockRef"
          class="mobile-timeline"
          :class="{ 'mobile-timeline--tall': mobileTimelineTall }"
          @pointerdown="beginTimelinePointer"
        >
          <button
            type="button"
            class="mobile-timeline__grip"
            :title="mobileTimelineTall ? '收起时间线' : '展开时间线'"
            :aria-label="mobileTimelineTall ? '收起时间线' : '展开时间线'"
            :aria-expanded="mobileTimelineTall"
            @click="toggleMobileTimelineHeight"
          >
            <span aria-hidden="true"></span>
          </button>
          <TimelinePanel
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
            :disabled="disabled"
            :readonly="draftMode"
            :warnings="displayWarnings"
            :speech-intervals="speechIntervals"
            :has-clipboard="store.clipboard.length > 0"
            :ripple-mode="store.rippleMode"
            :ripple-scope="store.rippleScope"
            :can-split="canSplit"
            :can-delete="selectedCount > 0 && !disabled && !selectionLocked"
            :has-group="Boolean(store.selectedGroup)"
            :zoom-disabled="disabled && !draftMode"
            :checking="checkingProject"
            :fps="fps"
            :recording-bar="recordingBarProps"
            :recording-locked="store.recordingLocked"
            @select-item="store.selectItem"
            @select-item-only="store.selectItemOnly"
            @toggle-select="store.toggleItemSelection"
            @select-items="handleSelectItems"
            @select-transition="store.selectTransition"
            @set-playhead="handlePortraitSeek"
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
            @update:ripple-mode="store.rippleMode = $event"
            @update:ripple-scope="store.rippleScope = $event"
            @split="handleSplit"
            @delete="handleDelete"
            @unlink="handleUnlink"
            @create-text="handleCreateText"
            @add-marker="handleAddMarker"
            @record="startRecording"
            @check="handleCheckProject"
            @zoom-in="zoomIn"
            @zoom-out="zoomOut"
          />
        </div>

        <div v-if="mobileSheetOpen" class="mobile-sheet-host">
          <MobileSheet
            :open="mobileSheetOpen"
            :title="mobileSheetTitle"
            :height="mobileSheetHeight"
            @update:height="mobileSheetHeight = $event"
            @close="closeMobileSheet"
          >
            <LeftPanelHost
              v-if="mobileSheetTab === 'assets'"
              mode="subtabs"
              :tab="leftTab"
              :project="project"
              :busy="disabled"
              :uploading="uploading"
              :upload-progress="uploadProgress"
              :selected-asset-id="store.selectedAssetId"
              :link-audio="store.linkAudio"
              @update:tab="leftTab = $event"
              @add="addAsset"
              @select="store.selectAsset"
              @update:link-audio="store.linkAudio = $event"
              @upload="handleUploadFile"
              @refresh="handleRefresh"
              @delete="handleDeleteAsset"
              @replace="handleReplaceAsset"
              @update-library="handleUpdateLibraryAsset"
            />
            <SubtitleCategoryPanel
              v-else-if="mobileSheetTab === 'subtitle'"
              :disabled="disabled"
            />
            <TransitionCategoryPanel
              v-else-if="mobileSheetTab === 'transition'"
              :disabled="disabled"
            />
            <InspectorHost
              v-else-if="mobileSheetTab === 'edit'"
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
            <AgentPanel
              v-else-if="mobileSheetTab === 'ai' && projectId"
              :project-id="projectId"
              :assets-by-id="store.assetsById"
              :selected-item-ids="store.selectedItemIds"
              :playhead-ms="store.playheadMs"
              :selected-item-label="selectedItem ? selectedItemLabel : ''"
              :draft-mode="draftMode"
              @completed="handleAgentCompleted"
              @kept="handleAgentKept"
              @toggle-draft="draftHidden = !draftHidden"
            />
          </MobileSheet>
        </div>

        <MobileEditorTabs :active="mobileSheetTab" @toggle="toggleMobileSheetTab" />
      </div>

      <div
        v-else
        ref="layoutRef"
        class="editor-layout"
        :data-resizing="resizingPanel ?? undefined"
        :style="layoutStyle"
      >
        <aside ref="leftColRef" class="left-column">
          <LeftDock
            v-model:category="leftCategory"
            v-model:tab="leftTab"
            :project="project"
            :busy="disabled"
            :uploading="uploading"
            :upload-progress="uploadProgress"
            :selected-asset-id="store.selectedAssetId"
            :link-audio="store.linkAudio"
            :disabled="disabled"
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
          <CenterStage
            ref="previewRef"
            :project-id="projectId"
            :sequence="displaySequence"
            :assets-by-id="displayAssetsById"
            :fonts="displayProject?.fonts ?? []"
            :text-styles="displayProject?.text_styles ?? []"
            :default-style-id="displayProject?.settings.default_text_style_id ?? null"
            :playhead-ms="store.playheadMs"
            :fps="fps"
            :sequence-format-label="sequenceFormatLabel"
            :draft-mode="draftMode"
            :draft-revision="agent.draftRevision ?? 0"
            :conflict="store.saveState === 'conflict'"
            :recording-locked="store.recordingLocked"
            @update-playhead="store.setPlayheadQuiet"
            @seek-playhead="store.setPlayhead"
            @show-shortcuts="shortcutsVisible = true"
          />
        </main>

        <aside ref="rightColRef" class="right-column">
          <RightDock
            v-model:tab="rightTab"
            :project-id="projectId"
            :agent-assets-by-id="store.assetsById"
            :selected-item-ids="store.selectedItemIds"
            :playhead-ms="store.playheadMs"
            :selected-item-label="selectedItem ? selectedItemLabel : ''"
            :item="selectedItem"
            :asset="selectedAsset"
            :fps="fps"
            :inspector-disabled="disabled || selectedTrackLocked"
            :track-type="store.selectedTrack?.type ?? null"
            :linked="Boolean(store.selectedGroup)"
            :draft-mode="draftMode"
            @split="handleSplit"
            @delete="handleDelete"
            @unlink="handleUnlink"
            @agent-completed="handleAgentCompleted"
            @kept="handleAgentKept"
            @toggle-draft="draftHidden = !draftHidden"
          />
        </aside>

        <div ref="timelineDockRef" class="timeline-dock">
        <TimelinePanel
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
          :disabled="disabled"
          :readonly="draftMode"
          :warnings="displayWarnings"
          :speech-intervals="speechIntervals"
          :has-clipboard="store.clipboard.length > 0"
          :ripple-mode="store.rippleMode"
          :ripple-scope="store.rippleScope"
          :can-split="canSplit"
          :can-delete="selectedCount > 0 && !disabled && !selectionLocked"
          :has-group="Boolean(store.selectedGroup)"
          :zoom-disabled="disabled && !draftMode"
          :checking="checkingProject"
          :fps="fps"
          :recording-bar="recordingBarProps"
          :recording-locked="store.recordingLocked"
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
          @update:ripple-mode="store.rippleMode = $event"
          @update:ripple-scope="store.rippleScope = $event"
          @split="handleSplit"
          @delete="handleDelete"
          @unlink="handleUnlink"
          @create-text="handleCreateText"
          @add-marker="handleAddMarker"
          @record="startRecording"
          @check="handleCheckProject"
          @zoom-in="zoomIn"
          @zoom-out="zoomOut"
        />
        </div>

        <div
          class="layout-splitter layout-splitter--left"
          :class="{ 'layout-splitter--active': resizingPanel === 'left' }"
          role="separator"
          aria-orientation="vertical"
          aria-label="拖动调整左侧面板宽度，双击恢复默认"
          title="拖动调整左侧面板宽度，双击恢复默认"
          tabindex="0"
          @pointerdown.stop="startLayoutResize('left', $event)"
          @keydown.left.prevent="nudgeLayoutPanel('left', -LAYOUT_RESIZE_STEP)"
          @keydown.right.prevent="nudgeLayoutPanel('left', LAYOUT_RESIZE_STEP)"
          @dblclick="resetPanelSizes"
        ><span class="layout-splitter__grip" aria-hidden="true"></span></div>
        <div
          class="layout-splitter layout-splitter--right"
          :class="{ 'layout-splitter--active': resizingPanel === 'right' }"
          role="separator"
          aria-orientation="vertical"
          aria-label="拖动调整预览区和右侧面板的宽度，双击恢复默认"
          title="拖动调整预览区和右侧面板的宽度，双击恢复默认"
          tabindex="0"
          @pointerdown.stop="startLayoutResize('right', $event)"
          @keydown.left.prevent="nudgeLayoutPanel('right', -LAYOUT_RESIZE_STEP)"
          @keydown.right.prevent="nudgeLayoutPanel('right', LAYOUT_RESIZE_STEP)"
          @dblclick="resetPanelSizes"
        ><span class="layout-splitter__grip" aria-hidden="true"></span></div>
        <div
          class="layout-splitter layout-splitter--timeline"
          :class="{ 'layout-splitter--active': resizingPanel === 'timeline' }"
          role="separator"
          aria-orientation="horizontal"
          aria-label="拖动调整时间线高度，双击恢复默认"
          title="拖动调整时间线高度，双击恢复默认"
          tabindex="0"
          @pointerdown.stop="startLayoutResize('timeline', $event)"
          @keydown.up.prevent="nudgeLayoutPanel('timeline', LAYOUT_RESIZE_STEP)"
          @keydown.down.prevent="nudgeLayoutPanel('timeline', -LAYOUT_RESIZE_STEP)"
          @dblclick="resetPanelSizes"
        ><span class="layout-splitter__grip" aria-hidden="true"></span></div>
      </div>
    </template>

    <ShortcutsDialog v-model="shortcutsVisible" />
    <RenderDialog v-model="renderVisible" />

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

/* 竖屏根容器：禁止横向溢出，顶栏自己处理 safe-area-inset-top。 */
.editor-view--portrait {
  overflow-x: hidden;
}

/* ---------- 工作台网格 ----------
   左栏 | 中栏 | 右栏（AI 对话 + 检查器，占满整列高度）
   时间线只在 左栏 + 中栏 下方通栏，不侵入右栏。 */
.editor-layout {
  display: grid;
  min-height: 0;
  flex: 1 1 auto;
  grid-template-columns: minmax(336px, 24vw) minmax(0, 1fr) minmax(326px, 24.5vw);
  grid-template-rows: minmax(0, 1fr) minmax(228px, 30vh);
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

.left-column {
  grid-column: 1;
  grid-row: 1;
}

.editor-center {
  display: flex;
  min-width: 0;
  min-height: 0;
  grid-column: 2;
  grid-row: 1;
}

/* 右栏独占整列高度：上下两块分到的就是这一个整高。 */
.right-column {
  grid-column: 3;
  grid-row: 1 / -1;
}

.timeline-dock {
  display: flex;
  grid-column: 1 / 3;
  grid-row: 2;
  min-height: 0;
  flex-direction: column;
  overflow: hidden;
  background: var(--ed-surface);
  border: 1px solid var(--ed-line-strong);
  border-radius: 6px;
  box-shadow: 0 12px 26px -22px rgba(35, 28, 22, 0.75);
}

.timeline-dock > :deep(*) {
  min-width: 0;
  min-height: 0;
  flex: 1 1 auto;
}

/* ---------- 分栏分隔条：拖左栏宽度 / 右栏宽度（预览区宽）/ 时间线高度 ---------- */
.layout-splitter {
  position: relative;
  z-index: 9;
  display: flex;
  align-items: center;
  justify-content: center;
  touch-action: none;
  outline: none;
}

.layout-splitter--left {
  grid-column: 1;
  grid-row: 1;
  justify-self: end;
  width: 10px;
  /* 正好盖住 .editor-layout 的 10px 列间距 */
  margin-right: -10px;
  cursor: col-resize;
}

.layout-splitter--right {
  grid-column: 2;
  grid-row: 1 / -1;
  justify-self: end;
  width: 10px;
  margin-right: -10px;
  cursor: col-resize;
}

.layout-splitter--timeline {
  grid-column: 1 / 3;
  grid-row: 2;
  align-self: start;
  height: 10px;
  margin-top: -10px;
  cursor: row-resize;
}

.layout-splitter__grip {
  background: var(--ed-line-strong);
  border-radius: 999px;
  transition: background-color var(--dur-fast, 120ms) ease;
}

.layout-splitter--left .layout-splitter__grip,
.layout-splitter--right .layout-splitter__grip {
  width: 3px;
  height: 30px;
}

.layout-splitter--timeline .layout-splitter__grip {
  width: 34px;
  height: 3px;
}

.layout-splitter:hover .layout-splitter__grip,
.layout-splitter:focus-visible .layout-splitter__grip,
.layout-splitter--active .layout-splitter__grip {
  background: var(--thread-600);
}

.layout-splitter:focus-visible {
  outline: 2px solid var(--thread-600);
  outline-offset: -2px;
}

/* 拖动时统一光标并禁止选中文字 */
.editor-layout[data-resizing='left'],
.editor-layout[data-resizing='left'] *,
.editor-layout[data-resizing='right'],
.editor-layout[data-resizing='right'] * {
  cursor: col-resize !important;
  user-select: none;
}

.editor-layout[data-resizing='timeline'],
.editor-layout[data-resizing='timeline'] * {
  cursor: row-resize !important;
  user-select: none;
}

/* ---------- 竖屏剪辑工作台 ----------
   自下而上：底部主 tab（56px）→ 时间线（26dvh，可两档展开）→ 选中快捷操作条
   → 预览（占满剩余高度）。底部抽屉打开时替换时间线（半屏 46dvh / 全屏 82dvh），
   预览始终在上方不被遮挡；全屏档会收起预览与操作条。 */
.editor-mobile {
  position: relative;
  display: flex;
  min-width: 0;
  min-height: 0;
  flex: 1 1 auto;
  flex-direction: column;
  overflow: hidden;
  background: var(--ed-bg);
}

.editor-mobile__preview {
  display: flex;
  min-width: 0;
  min-height: 200px;
  flex: 1 1 auto;
  overflow: hidden;
}

.editor-mobile__preview > :deep(*) {
  min-width: 0;
  min-height: 0;
  flex: 1 1 auto;
}

/* 竖屏预览要占满剩余高度：压掉 CenterStage 在 ≤1023 媒体查询里写的 23dvh 固定高度。 */
.editor-mobile :deep(.center-stage) {
  min-height: 0;
  flex: 1 1 auto;
  border: 0;
  border-bottom: 1px solid var(--ed-line-strong);
  border-radius: 0;
  box-shadow: none;
}

.editor-mobile :deep(.preview-dock) {
  height: auto;
  min-height: 0;
  flex: 1 1 auto;
}

.editor-mobile :deep(.stage-head) {
  min-height: 30px;
  padding: 0 10px;
}

.editor-mobile :deep(.stage-bar) {
  min-height: 46px;
  gap: 8px;
  padding: 0 10px;
}

.editor-mobile :deep(.stage-play) {
  width: 38px;
  height: 38px;
}

.editor-mobile :deep(.stage-time strong) {
  font-size: 12px;
}

.editor-mobile :deep(.stage-scrub) {
  height: 8px;
}

/* 选中上下文操作条：只在选中片段/文字/叠加或转场时出现 */
.mobile-actions {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 6px;
  padding: 6px 8px;
  overflow-x: auto;
  background: var(--paper-100);
  border-top: 1px solid var(--ed-line-strong);
  scrollbar-width: none;
}

.mobile-actions::-webkit-scrollbar {
  display: none;
}

.mobile-actions__label {
  min-width: 0;
  max-width: 26vw;
  flex: 0 0 auto;
  overflow: hidden;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mobile-actions__buttons {
  display: flex;
  flex: 0 0 auto;
  gap: 6px;
}

.mobile-action {
  display: inline-flex;
  min-width: 44px;
  min-height: 44px;
  flex: 0 0 auto;
  align-items: center;
  justify-content: center;
  gap: 5px;
  padding: 0 12px;
  color: var(--ink-900);
  background: var(--paper-50);
  border: 1px solid var(--ink-900);
  border-radius: 4px;
  font-family: var(--font-body);
  font-size: 12px;
  font-weight: 700;
  white-space: nowrap;
  cursor: pointer;
}

.mobile-action:disabled {
  cursor: not-allowed;
  opacity: 0.4;
}

.mobile-action--danger {
  color: var(--thread-700);
}

/* 时间线常驻在底部 tab 之上；两档高度（默认 / 展开），顶部把手可点可拖 */
.mobile-timeline {
  display: flex;
  height: 26dvh;
  min-height: 170px;
  max-height: 34dvh;
  flex: 0 0 auto;
  flex-direction: column;
  overflow: hidden;
  background: var(--ed-surface);
  border-top: 1px solid var(--ed-line-strong);
  transition: height 0.2s ease;
}

.mobile-timeline--tall {
  height: 42dvh;
  max-height: 48dvh;
}

.mobile-timeline__grip {
  display: flex;
  min-height: 22px;
  flex: 0 0 auto;
  align-items: center;
  justify-content: center;
  padding: 0;
  background: var(--paper-100);
  border: 0;
  border-bottom: 1px solid var(--ed-line);
  cursor: row-resize;
  touch-action: none;
}

.mobile-timeline__grip > span {
  width: 40px;
  height: 4px;
  background: var(--ink-300);
  border-radius: 999px;
}

.mobile-timeline__grip:active > span {
  background: var(--thread-600);
}

/* 手机：预览走带播放键 44px、进度条更粗，时间线把手留出可抓的高度。
   注意 .mobile-timeline > :deep(*) 在后文会把子项压成 min-height:0，
   所以这里要用子选择器的优先级把它顶回来。 */
@media (max-width: 767px) {
  .editor-mobile :deep(.stage-play) {
    width: 44px;
    height: 44px;
  }

  .editor-mobile :deep(.stage-play .el-icon) {
    font-size: 20px;
  }

  .editor-mobile :deep(.stage-scrub) {
    height: 10px;
  }

  .mobile-timeline > .mobile-timeline__grip {
    min-height: 32px;
    flex: 0 0 auto;
  }
}


.mobile-timeline > :deep(*) {
  min-width: 0;
  min-height: 0;
  flex: 1 1 auto;
}

/* 底部抽屉：占住时间线的位置并向上长（半屏 46dvh / 全屏 82dvh），预览不被遮住。
   全屏档会先把预览收起来，把整块空间让给抽屉。 */
.mobile-sheet-host {
  display: flex;
  min-width: 0;
  min-height: 0;
  flex: 0 0 auto;
  flex-direction: column;
  overflow: hidden;
}

.mobile-sheet-host > :deep(*) {
  flex: 0 0 auto;
  min-height: 0;
}

/* 抽屉打开时把预览压到最小，保证抽屉 + 底栏都能放下（不出现横向/纵向溢出） */
.editor-mobile--sheet .editor-mobile__preview {
  min-height: 96px;
}

.editor-mobile--sheet-full .editor-mobile__preview {
  display: none;
}

.editor-mobile--sheet-full .mobile-sheet-host {
  min-height: 0;
  flex: 1 1 auto;
}

.editor-mobile--sheet-full .mobile-sheet-host > :deep(.mobile-sheet) {
  flex: 1 1 auto;
  height: auto;
  max-height: 100%;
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
    grid-template-columns: minmax(320px, 23.5vw) minmax(0, 1fr) minmax(310px, 24vw);
  }
}

@media (max-width: 1280px) {
  .editor-layout,
  .skeleton-grid {
    grid-template-columns: minmax(288px, 23vw) minmax(0, 1fr) minmax(290px, 24vw);
  }
}

@media (max-width: 1100px) {
  .editor-layout,
  .skeleton-grid {
    grid-template-columns: 284px minmax(0, 1fr) 296px;
  }
}

/* 竖屏走 .editor-mobile 独立结构，这里的窄屏规则只服务窄横屏（仍走桌面三栏）：
   把三栏和右栏都压窄一点，保证预览区与时间线都还看得见。 */
@media (max-width: 1023px) and (orientation: landscape) {
  .editor-layout {
    grid-template-columns: minmax(200px, 26vw) minmax(0, 1fr) minmax(216px, 28vw);
    grid-template-rows: minmax(0, 1fr) minmax(168px, 30vh);
    gap: 6px;
    padding: 6px 8px 8px;
  }
}
</style>
