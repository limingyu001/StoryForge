import { defineStore } from 'pinia'
import { computed, ref, watch } from 'vue'

import { extractErrorMessage, API_BASE_URL } from '@/api/client'
import {
  importLibraryAsset as importLibraryAssetRequest,
} from '@/api/assetLibrary'
import type { ImportLibraryAssetResult } from '@/types/assetLibrary'
import {
  getRender,
  listRenders,
  startRender as startRenderRequest,
} from '@/api/rendering'
import {
  addEffect as addEffectRequest,
  addItem,
  addMarker as addMarkerRequest,
  addTrack as addTrackRequest,
  addTransition as addTransitionRequest,
  batchDeleteItems as batchDeleteItemsRequest,
  batchMoveItems as batchMoveItemsRequest,
  deleteItem,
  deleteTrack as deleteTrackRequest,
  executeTransaction,
  getEditingProject,
  getEffectCatalog,
  getTransitionCatalog,
  getWorkspace,
  linkGroup as linkGroupRequest,
  moveItemToTrack as moveItemToTrackRequest,
  parseEditingError,
  removeEffect as removeEffectRequest,
  removeMarker as removeMarkerRequest,
  removeTransition as removeTransitionRequest,
  replaceAssetContent,
  saveWorkspace,
  uploadRecording as uploadRecordingRequest,
  splitItem,
  undoEditing,
  unlinkGroup as unlinkGroupRequest,
  updateEffect as updateEffectRequest,
  updateItem,
  updateMarker as updateMarkerRequest,
  updateTrack,
  updateTransition as updateTransitionRequest,
  type ParsedEditingError,
} from '@/api/editing'
import type {
  AddMarkerPayload,
  AddTransitionPayload,
  EditingAsset,
  EditingEffect,
  EditingEffectParam,
  EditingItem,
  EditingMarker,
  EditingMutationResponse,
  EditingProject,
  EditingSequence,
  EditingTrackState,
  EditingTransition,
  EditingWorkspaceState,
  RecoveredFrom,
  TransactionOperation,
  EffectCatalogEntry,
  ItemTransform,
  KeyframeEasing,
  RenderCreatePayload,
  RenderJob,
  RecordingLandingResult,
  RecordingUploadResult,
  RippleMode,
  RippleScope,
  SaveState,
  TextVisualStyle,
  TransformProperty,
  TransitionCatalogEntry,
  TrackType,
  UpdateItemPayload,
  UpdateMarkerPayload,
  UpdateTransitionPayload,
} from '@/types/editing'
import {
  evaluateTransform,
  identityTransform,
  removeKeyframe as removeKeyframeUtil,
  upsertKeyframe,
} from '@/utils/keyframes'

const MIN_PX_PER_SECOND = 20
const MAX_PX_PER_SECOND = 240
const DEFAULT_PX_PER_SECOND = 60
const CLIENT_ID_KEY = 'storyforge.editor.client_id'

/**
 * Uploaded recordings keyed by projectId + takeId. Retrying a failed landing
 * reuses the already-uploaded media so a retry never duplicates the asset.
 */
const uploadedRecordings = new Map<string, RecordingUploadResult>()

interface PendingKey {
  signature: string
  key: string
}

function clampZoom(value: number): number {
  return Math.min(MAX_PX_PER_SECOND, Math.max(MIN_PX_PER_SECOND, Math.round(value)))
}

function createKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `ui-${Date.now()}-${Math.random().toString(16).slice(2)}`
}

function zoomStorageKey(projectId: string): string {
  return `storyforge.editor.zoom.${projectId}`
}

function loadClientId(): string {
  try {
    const existing = localStorage.getItem(CLIENT_ID_KEY)
    if (existing && /^[A-Za-z0-9_-]{1,64}$/.test(existing)) return existing
    const suffix =
      typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
        ? crypto.randomUUID().replace(/-/g, '').slice(0, 10)
        : Math.random().toString(36).slice(2, 12)
    const generated = `desktop_${suffix}`
    localStorage.setItem(CLIENT_ID_KEY, generated)
    return generated
  } catch {
    return 'default'
  }
}

interface ClipboardEntry {
  item: EditingItem
  trackId: string
  offsetMs: number
}

export const useEditingStore = defineStore('editing', () => {
  const clientId = ref(loadClientId())
  const projectId = ref('')
  const project = ref<EditingProject | null>(null)
  const loading = ref(false)
  const saving = ref(false)
  const saveState = ref<SaveState>('idle')
  const error = ref('')
  const conflict = ref<ParsedEditingError | null>(null)
  const selectedItemId = ref<string | null>(null)
  const selectedItemIds = ref<string[]>([])
  const selectedAssetId = ref<string | null>(null)
  const selectedTransitionId = ref<string | null>(null)
  const playheadMs = ref(0)
  const pxPerSecond = ref(DEFAULT_PX_PER_SECOND)
  const scrollMs = ref(0)
  const lastWarnings = ref<string[]>([])
  const rippleMode = ref<RippleMode>('lift')
  const rippleScope = ref<RippleScope>('linked')
  const linkAudio = ref(true)
  const clipboard = ref<ClipboardEntry[]>([])
  const effectCatalog = ref<EffectCatalogEntry[]>([])
  const effectCatalogErrors = ref<string[]>([])
  const transitionCatalog = ref<TransitionCatalogEntry[]>([])
  const transitionCatalogErrors = ref<string[]>([])
  const renderJobs = ref<RenderJob[]>([])
  const currentRender = ref<RenderJob | null>(null)
  const workspaceReady = ref(false)
  const recordingLocked = ref(false)

  let pendingKey: PendingKey | null = null
  let workspaceTimer: number | undefined
  let workspaceLoading = false

  const sequence = computed<EditingSequence | null>(
    () => project.value?.sequences[0] ?? null,
  )

  const assetsById = computed<Record<string, EditingAsset>>(() => {
    const map: Record<string, EditingAsset> = {}
    for (const asset of project.value?.assets ?? []) {
      map[asset.id] = asset
    }
    return map
  })

  const textStylesById = computed<Record<string, import('@/types/editing').EditingTextStyle>>(() => {
    const map: Record<string, import('@/types/editing').EditingTextStyle> = {}
    for (const style of project.value?.text_styles ?? []) {
      map[style.id] = style
    }
    return map
  })

  const defaultTextStyle = computed(() => {
    const id = project.value?.settings.default_text_style_id
    if (id && textStylesById.value[id]) return textStylesById.value[id]
    return project.value?.text_styles?.[0] ?? null
  })

  const allItems = computed<EditingItem[]>(() => {
    const items: EditingItem[] = []
    for (const track of sequence.value?.tracks ?? []) {
      items.push(...track.items)
    }
    return items
  })

  const selectedItem = computed<EditingItem | null>(() => {
    if (!selectedItemId.value) return null
    return allItems.value.find((item) => item.id === selectedItemId.value) ?? null
  })

  const selectedItems = computed<EditingItem[]>(() => {
    const byId = new Map(allItems.value.map((item) => [item.id, item]))
    return selectedItemIds.value
      .map((itemId) => byId.get(itemId))
      .filter((item): item is EditingItem => Boolean(item))
  })

  const selectedTrack = computed(() => {
    if (!selectedItemId.value || !sequence.value) return null
    return (
      sequence.value.tracks.find((track) =>
        track.items.some((item) => item.id === selectedItemId.value),
      ) ?? null
    )
  })

  const selectedAsset = computed<EditingAsset | null>(() => {
    if (selectedAssetId.value && assetsById.value[selectedAssetId.value]) {
      return assetsById.value[selectedAssetId.value]
    }
    const item = selectedItem.value
    if (item && item.kind === 'clip') {
      return assetsById.value[item.source.asset_id] ?? null
    }
    return null
  })

  const selectedGroup = computed(() => {
    const groupId = selectedItem.value?.linked_group_id
    if (!groupId || !sequence.value) return null
    return sequence.value.linked_groups.find((group) => group.id === groupId) ?? null
  })

  const selectedTransition = computed<EditingTransition | null>(() => {
    if (!selectedTransitionId.value || !sequence.value) return null
    return (
      sequence.value.transitions.find(
        (transition) => transition.id === selectedTransitionId.value,
      ) ?? null
    )
  })

  const readOnly = computed(() => saveState.value === 'conflict')

  /** Surface edit-domain errors from any store; conflicts must enter the global read-only state. */
  function handleWriteError(raw: unknown): string {
    const parsed = parseEditingError(raw)
    if (parsed.code === 'EDITING_REVISION_CONFLICT') {
      conflict.value = parsed
      error.value = ''
      saveState.value = 'conflict'
    } else if (parsed.code === 'EDITING_PROJECT_BUSY') {
      error.value = parsed.message || '工程正在被占用，请稍后重试'
    }
    return parsed.message
  }

  function keyFor(signature: string): string {
    if (pendingKey && pendingKey.signature === signature) {
      return pendingKey.key
    }
    const key = createKey()
    pendingKey = { signature, key }
    return key
  }

  function clearPending(key: string): void {
    if (pendingKey?.key === key) pendingKey = null
  }

  function pruneSelection(): void {
    const existing = new Set(allItems.value.map((item) => item.id))
    const next = selectedItemIds.value.filter((itemId) => existing.has(itemId))
    if (next.length !== selectedItemIds.value.length) {
      selectedItemIds.value = next
    }
    if (selectedItemId.value && !existing.has(selectedItemId.value)) {
      selectedItemId.value = next.at(-1) ?? null
    }
    if (!selectedItemIds.value.length && selectedItemId.value) {
      selectedItemIds.value = [selectedItemId.value]
    }
  }

  function applyMutation(response: {
    sequence: EditingSequence | null
    revision: number
    recovered_from?: RecoveredFrom
  }): void {
    if (!project.value || !response.sequence) return
    const nextSequence = response.sequence
    const index = project.value.sequences.findIndex(
      (item) => item.id === nextSequence.id,
    )
    if (index >= 0) {
      project.value.sequences[index] = nextSequence
    } else {
      project.value.sequences = [nextSequence]
    }
    project.value.revision = response.revision
    if (response.recovered_from) {
      project.value.recovered_from = response.recovered_from
    }
    pruneSelection()
  }

  async function perform(
    signature: string,
    call: (key: string) => Promise<EditingMutationResponse>,
    after?: (response: EditingMutationResponse) => void,
  ): Promise<boolean> {
    if (saving.value) return false
    const key = keyFor(signature)
    saving.value = true
    saveState.value = 'saving'
    error.value = ''

    try {
      const response = await call(key)
      applyMutation(response)
      after?.(response)
      clearPending(key)
      lastWarnings.value = response.warnings
      saveState.value = 'saved'
      scheduleWorkspaceSave()
      return true
    } catch (raw) {
      const parsed = parseEditingError(raw)
      if (parsed.code === 'EDITING_REVISION_CONFLICT') {
        conflict.value = parsed
        error.value = ''
        saveState.value = 'conflict'
      } else {
        const issueText = parsed.issues.length ? `（${parsed.issues.join('；')}）` : ''
        error.value = `${parsed.message}${issueText}`
        saveState.value = 'error'
      }
      return false
    } finally {
      saving.value = false
    }
  }

  function restoreZoom(id: string): void {
    try {
      const raw = localStorage.getItem(zoomStorageKey(id))
      if (raw) {
        const value = Number(raw)
        if (Number.isFinite(value)) {
          pxPerSecond.value = clampZoom(value)
          return
        }
      }
    } catch {
      // localStorage can be unavailable in private modes; use the default.
    }
    pxPerSecond.value = DEFAULT_PX_PER_SECOND
  }

  async function loadEffectCatalog(): Promise<void> {
    if (!projectId.value) return
    try {
      const catalog = await getEffectCatalog(projectId.value)
      effectCatalog.value = catalog.types
      effectCatalogErrors.value = catalog.errors ?? []
    } catch {
      effectCatalog.value = []
      effectCatalogErrors.value = []
    }
  }

  async function refreshLibraries(): Promise<void> {
    await Promise.all([loadEffectCatalog(), loadTransitionCatalog()])
  }

  async function loadTransitionCatalog(): Promise<void> {
    if (!projectId.value) return
    try {
      const catalog = await getTransitionCatalog(projectId.value)
      transitionCatalog.value = catalog.types
      transitionCatalogErrors.value = catalog.errors ?? []
    } catch {
      transitionCatalog.value = []
      transitionCatalogErrors.value = []
    }
  }

  async function loadEditor(id: string): Promise<boolean> {
    projectId.value = id
    loading.value = true
    error.value = ''
    conflict.value = null
    saveState.value = 'idle'
    workspaceReady.value = false
    workspaceLoading = true

    try {
      const data = await getEditingProject(id)
      project.value = data
      restoreZoom(id)

      const items = data.sequences.flatMap((entry) =>
        entry.tracks.flatMap((track) => track.items),
      )
      const validItemIds = new Set(items.map((item) => item.id))
      selectedItemIds.value = selectedItemIds.value.filter((itemId) =>
        validItemIds.has(itemId),
      )
      if (selectedItemId.value && !validItemIds.has(selectedItemId.value)) {
        selectedItemId.value = selectedItemIds.value.at(-1) ?? null
      }
      if (
        selectedItemId.value &&
        !selectedItemIds.value.includes(selectedItemId.value)
      ) {
        selectedItemIds.value = [selectedItemId.value]
      }
      if (
        selectedAssetId.value &&
        !data.assets.some((asset) => asset.id === selectedAssetId.value)
      ) {
        selectedAssetId.value = null
      }
      if (!selectedAssetId.value && data.assets.length) {
        selectedAssetId.value = data.assets[0].id
      }
      const duration = data.sequences[0]?.duration_ms ?? 0
      if (selectedItemId.value) {
        const item = items.find((entry) => entry.id === selectedItemId.value)
        if (item) playheadMs.value = item.timeline_start_ms
      } else if (playheadMs.value > duration) {
        playheadMs.value = duration
      }
      lastWarnings.value = data.warnings
      saveState.value = 'saved'
      await loadEffectCatalog()
      await loadTransitionCatalog()
      await loadWorkspace()
      await refreshRenders()
      workspaceReady.value = true
      return true
    } catch (raw) {
      project.value = null
      error.value = extractErrorMessage(raw)
      saveState.value = 'error'
      return false
    } finally {
      loading.value = false
      workspaceLoading = false
    }
  }

  async function reload(): Promise<boolean> {
    if (!projectId.value) return false
    return loadEditor(projectId.value)
  }

  /**
   * Refresh the project document without unmounting the editor.
   *
   * Used after server-side asset generation (TTS): ``GET /editing`` syncs the
   * new media into ``project.json`` and returns the updated document, but the
   * full ``loadEditor`` path would show the loading skeleton and destroy local
   * inspector state (including the generated voice audition).
   */
  async function syncAssets(): Promise<boolean> {
    if (!projectId.value) return false
    try {
      const data = await getEditingProject(projectId.value)
      if (!project.value) {
        project.value = data
        return true
      }
      project.value = {
        ...project.value,
        assets: data.assets,
        fonts: data.fonts,
        sequences: data.sequences,
        storyboards: data.storyboards,
        text_styles: data.text_styles,
        transcripts: data.transcripts,
        revision: data.revision,
        warnings: data.warnings,
        recovered_from: data.recovered_from,
      }
      pruneSelection()
      return true
    } catch (raw) {
      error.value = extractErrorMessage(raw)
      return false
    }
  }

  /**
   * Import an online-library asset into this project.
   *
   * Audio/video/image imports land in the project asset pool; fonts refresh
   * the project font list; filters/transitions refresh the effect catalogs.
   */
  async function importLibraryAsset(
    libraryAssetId: string,
    options: { replace?: boolean } = {},
  ): Promise<ImportLibraryAssetResult | null> {
    if (!projectId.value || saving.value) return null
    saving.value = true
    saveState.value = 'saving'
    error.value = ''
    try {
      const result = await importLibraryAssetRequest(
        projectId.value,
        libraryAssetId,
        options,
      )
      if (result.kind === 'effect') {
        await refreshLibraries()
      } else if (options.replace) {
        const reloaded = await reload()
        if (!reloaded) {
          throw new Error(error.value || '素材更新后刷新工程失败')
        }
        if (result.kind === 'asset' && result.asset) {
          selectedAssetId.value = result.asset.id
        }
      } else {
        const synced = await syncAssets()
        if (!synced) {
          throw new Error(error.value || '素材同步失败，请刷新后再试')
        }
        if (result.kind === 'asset' && result.asset) {
          selectedAssetId.value = result.asset.id
        }
      }
      saveState.value = 'saved'
      return result
    } catch (raw) {
      error.value = extractErrorMessage(raw)
      saveState.value = 'error'
      return null
    } finally {
      saving.value = false
    }
  }

  async function replaceAsset(
    assetId: string,
    file: File,
    clamp = false,
  ): Promise<boolean> {
    if (!projectId.value || saving.value) return false
    saving.value = true
    saveState.value = 'saving'
    error.value = ''
    try {
      const result = await replaceAssetContent(projectId.value, assetId, file, {
        clamp,
        expectedRevision: project.value?.revision ?? null,
      })
      await reload()
      lastWarnings.value = result.warnings ?? []
      selectedAssetId.value = assetId
      saveState.value = 'saved'
      return true
    } catch (raw) {
      const parsed = parseEditingError(raw)
      if (parsed.code === 'EDITING_REVISION_CONFLICT') {
        conflict.value = parsed
        error.value = ''
        saveState.value = 'conflict'
      } else {
        const issueText = parsed.issues.length
          ? `（${parsed.issues.join('；')}）`
          : ''
        error.value = `${parsed.message}${issueText}`
        saveState.value = 'error'
      }
      return false
    } finally {
      saving.value = false
    }
  }

  type UndoOutcome = 'ok' | 'empty' | 'error'

  /**
   * Restore the document before the last edit. The backend owns the history
   * so deletes, splits and linked A/V edits are restored exactly, including
   * their original ids and linked groups.
   */
  async function undo(): Promise<UndoOutcome> {
    if (!project.value || saving.value) return 'error'
    saving.value = true
    saveState.value = 'saving'
    error.value = ''

    try {
      const data = await undoEditing(projectId.value)
      project.value = data
      pendingKey = null
      pruneSelection()

      if (
        selectedAssetId.value &&
        !data.assets.some((asset) => asset.id === selectedAssetId.value)
      ) {
        selectedAssetId.value = data.assets[0]?.id ?? null
      }
      if (
        selectedTransitionId.value &&
        !data.sequences.some((entry) =>
          entry.transitions.some(
            (transition) => transition.id === selectedTransitionId.value,
          ),
        )
      ) {
        selectedTransitionId.value = null
      }

      const duration = data.sequences[0]?.duration_ms ?? 0
      playheadMs.value = Math.min(playheadMs.value, duration)
      lastWarnings.value = data.warnings
      saveState.value = 'saved'
      scheduleWorkspaceSave()
      return 'ok'
    } catch (raw) {
      const parsed = parseEditingError(raw)
      if (parsed.code === 'EDITING_UNDO_UNAVAILABLE') {
        saveState.value = 'saved'
        return 'empty'
      }
      const issueText = parsed.issues.length ? `（${parsed.issues.join('；')}）` : ''
      error.value = `${parsed.message}${issueText}`
      saveState.value = 'error'
      return 'error'
    } finally {
      saving.value = false
    }
  }

  function selectItem(itemId: string | null): void {
    if (!itemId) {
      selectedItemId.value = null
      selectedItemIds.value = []
      return
    }
    const item = allItems.value.find((entry) => entry.id === itemId)
    if (!item) return
    selectedItemId.value = item.id
    selectedItemIds.value = [item.id]
    selectedTransitionId.value = null
    if (item.kind === 'clip') selectedAssetId.value = item.source.asset_id
    playheadMs.value = item.timeline_start_ms
  }

  /** Select a clip without moving the playhead (used by context menus). */
  function selectItemOnly(itemId: string | null): void {
    if (!itemId) {
      selectedItemId.value = null
      selectedItemIds.value = []
      return
    }
    const item = allItems.value.find((entry) => entry.id === itemId)
    if (!item) return
    selectedItemId.value = item.id
    selectedItemIds.value = [item.id]
    selectedTransitionId.value = null
    if (item.kind === 'clip') selectedAssetId.value = item.source.asset_id
  }

  function selectItems(itemIds: string[], additive = false): void {
    const valid = new Set(allItems.value.map((item) => item.id))
    const incoming = Array.from(new Set(itemIds)).filter((itemId) => valid.has(itemId))
    const next = additive
      ? Array.from(new Set([...selectedItemIds.value, ...incoming]))
      : incoming
    selectedItemIds.value = next
    selectedItemId.value = next.at(-1) ?? null
    selectedTransitionId.value = null
    const primary = selectedItem.value
    if (primary && primary.kind === 'clip') {
      selectedAssetId.value = primary.source.asset_id
    }
  }

  function toggleItemSelection(itemId: string): void {
    const item = allItems.value.find((entry) => entry.id === itemId)
    if (!item) return
    selectedTransitionId.value = null
    if (selectedItemIds.value.includes(itemId)) {
      const next = selectedItemIds.value.filter((entry) => entry !== itemId)
      selectedItemIds.value = next
      selectedItemId.value = next.at(-1) ?? null
    } else {
      selectedItemIds.value = [...selectedItemIds.value, itemId]
      selectedItemId.value = itemId
    }
    const primary = selectedItem.value
    if (primary && primary.kind === 'clip') {
      selectedAssetId.value = primary.source.asset_id
    }
  }

  function selectAsset(assetId: string | null): void {
    selectedAssetId.value = assetId
  }

  function selectTransition(transitionId: string | null): void {
    selectedTransitionId.value = transitionId
    if (transitionId) {
      selectedItemId.value = null
      selectedItemIds.value = []
    }
  }

  function setPlayhead(ms: number): void {
    const next = Math.max(0, Math.round(ms))
    playheadMs.value = next
    const current = selectedItem.value
    if (
      current &&
      next >= current.timeline_start_ms &&
      next < current.timeline_end_ms
    ) {
      return
    }
    const hit = allItems.value.find(
      (item) => next >= item.timeline_start_ms && next < item.timeline_end_ms,
    )
    if (hit) {
      selectedItemId.value = hit.id
      selectedItemIds.value = [hit.id]
      if (hit.kind === 'clip') selectedAssetId.value = hit.source.asset_id
    } else {
      selectedItemId.value = null
      selectedItemIds.value = []
    }
  }

  /**
   * Move the playhead without touching the selection. Playback uses this so a
   * running timeline does not steal the clip the user is inspecting.
   */
  function setPlayheadQuiet(ms: number): void {
    playheadMs.value = Math.max(0, Math.round(ms))
  }

  function setScrollMs(value: number): void {
    scrollMs.value = Math.max(0, Math.round(value))
  }

  function setZoom(value: number): void {
    pxPerSecond.value = clampZoom(value)
    if (!projectId.value) return
    try {
      localStorage.setItem(zoomStorageKey(projectId.value), String(pxPerSecond.value))
    } catch {
      // Ignore storage failures; zoom is a view preference only.
    }
    scheduleWorkspaceSave()
  }

  function fitToSequence(viewportWidth = 900): void {
    const duration = Math.max(sequence.value?.duration_ms ?? 0, 5000)
    const usableWidth = Math.max(viewportWidth - 24, 320)
    setZoom(usableWidth / (duration / 1000))
  }

  function addClip(
    assetId: string,
    timelineStartMs?: number,
    options?: {
      linkAudio?: boolean
      shotId?: string | null
      sourceInMs?: number
      sourceOutMs?: number
      trackId?: string | null
      // Keep the current selection/playhead, e.g. when TTS inserts a voiceover
      // while the user is still editing the source text item.
      select?: boolean
    },
  ): Promise<boolean> {
    const current = sequence.value
    if (!current) return Promise.resolve(false)
    const asset = assetsById.value[assetId]
    const signature = `add:${assetId}:${timelineStartMs ?? 'end'}:${options?.sourceInMs ?? 0}:${options?.sourceOutMs ?? 'end'}:${options?.trackId ?? 'auto'}`
    const linkAudioValue =
      asset?.type === 'audio'
        ? false
        : (options?.linkAudio ?? linkAudio.value)

    return perform(
      signature,
      (key) =>
        addItem(projectId.value, current.id, {
          kind: 'clip',
          asset_id: assetId,
          track_id: options?.trackId ?? null,
          timeline_start_ms: timelineStartMs ?? null,
          source_in_ms: options?.sourceInMs ?? null,
          source_out_ms: options?.sourceOutMs ?? null,
          link_audio: linkAudioValue,
          shot_id: options?.shotId ?? null,
          expected_revision: current.revision,
          idempotency_key: key,
        }),
      (response) => {
        if (response.created_item && options?.select !== false) {
          selectedItemId.value = response.created_item.id
          selectedItemIds.value = [response.created_item.id]
          playheadMs.value = response.created_item.timeline_start_ms
          if (response.created_item.kind === 'clip') {
            selectedAssetId.value = response.created_item.source.asset_id
          }
        }
      },
    )
  }

  function addOverlay(options: {
    assetId?: string | null
    artText?: {
      template_asset_id: string
      slots?: Record<string, string>
    } | null
    timelineStartMs?: number
    durationMs?: number
    trackId?: string | null
    fit?: 'contain' | 'cover' | 'original'
    select?: boolean
  }): Promise<boolean> {
    const current = sequence.value
    if (!current) return Promise.resolve(false)
    const signature = `overlay-add:${options.assetId ?? ''}:${options.artText?.template_asset_id ?? ''}:${JSON.stringify(options.artText?.slots ?? {})}:${options.timelineStartMs ?? 'end'}:${options.trackId ?? 'auto'}`
    return perform(
      signature,
      (key) =>
        addItem(projectId.value, current.id, {
          kind: 'overlay',
          asset_id: options.assetId ?? null,
          art_text: options.artText
            ? {
                template_asset_id: options.artText.template_asset_id,
                slots: options.artText.slots ?? {},
              }
            : null,
          track_id: options.trackId ?? null,
          timeline_start_ms: options.timelineStartMs ?? null,
          duration_ms: options.durationMs ?? 3000,
          fit: options.fit ?? 'contain',
          expected_revision: current.revision,
          idempotency_key: key,
        }),
      (response) => {
        if (response.created_item && options.select !== false) {
          selectedItemId.value = response.created_item.id
          selectedItemIds.value = [response.created_item.id]
          playheadMs.value = response.created_item.timeline_start_ms
        }
      },
    )
  }

  function updateClip(
    itemId: string,
    patch: Omit<UpdateItemPayload, 'expected_revision' | 'idempotency_key'>,
  ): Promise<boolean> {
    const current = sequence.value
    if (!current) return Promise.resolve(false)
    const signature = `update:${itemId}:${JSON.stringify(patch)}`

    return perform(signature, (key) =>
      updateItem(projectId.value, current.id, itemId, {
        ...patch,
        expected_revision: current.revision,
        idempotency_key: key,
      }),
    )
  }

  function visualStyleFrom(style: TextVisualStyle): TextVisualStyle {
    return {
      font: { ...style.font },
      fill: { ...style.fill },
      stroke: { ...style.stroke },
      shadow: { ...style.shadow },
      background: { ...style.background },
      position: { ...style.position },
      alignment: style.alignment,
      line_height: style.line_height,
      max_chars_per_line: style.max_chars_per_line,
      safe_area: { ...style.safe_area },
      animation: style.animation ? { ...style.animation } : null,
    }
  }

  function createText(content = '新文字'): Promise<boolean> {
    const current = sequence.value
    if (!current) return Promise.resolve(false)
    const styleSource =
      defaultTextStyle.value ??
      project.value?.text_styles[0] ??
      null
    const textStyle = styleSource ? visualStyleFrom(styleSource) : null
    if (textStyle) {
      textStyle.position = { x_pct: 50, y_pct: 50, anchor: 'center' }
      textStyle.font = { ...textStyle.font, size_px: 72, weight: 700 }
    }
    const signature = `text-add:${Math.round(playheadMs.value)}:${content}`
    return perform(
      signature,
      (key) =>
        addItem(projectId.value, current.id, {
          kind: 'text',
          content,
          role: 'title',
          duration_ms: 3000,
          timeline_start_ms: Math.round(playheadMs.value),
          text_style: textStyle,
          transform: identityTransform(),
          style_id: styleSource?.id ?? null,
          expected_revision: current.revision,
          idempotency_key: key,
        }),
      (response) => {
        if (response.created_item) {
          selectedItemId.value = response.created_item.id
          selectedItemIds.value = [response.created_item.id]
          playheadMs.value = response.created_item.timeline_start_ms
        }
      },
    )
  }

  function updateTransform(
    itemId: string,
    patch: Partial<ItemTransform>,
  ): Promise<boolean> {
    const item = allItems.value.find((entry) => entry.id === itemId)
    if (!item) return Promise.resolve(false)
    return updateClip(itemId, {
      transform: { ...item.transform, ...patch },
    })
  }

  /**
   * Commit one preview direct-manipulation gesture. The full transform
   * (including any keyframe edits) is sent once; linked A/V twins are not
   * touched because position changes are visual-only.
   */
  function commitPreviewTransform(
    itemId: string,
    transform: ItemTransform,
  ): Promise<boolean> {
    const item = allItems.value.find((entry) => entry.id === itemId)
    if (!item) return Promise.resolve(false)
    return updateClip(itemId, { transform, linked: false })
  }

  function addTransformKeyframe(
    itemId: string,
    property: TransformProperty,
    atMs: number,
    value?: number,
    easing: KeyframeEasing = 'linear',
  ): Promise<boolean> {
    const item = allItems.value.find((entry) => entry.id === itemId)
    if (!item) return Promise.resolve(false)
    const localMs = Math.max(0, Math.round(atMs - item.timeline_start_ms))
    const current = evaluateTransform(item.transform, localMs)
    const next = upsertKeyframe(
      item.transform,
      property,
      localMs,
      value ?? current[property],
      easing,
    )
    return updateClip(itemId, { transform: next })
  }

  function removeTransformKeyframe(
    itemId: string,
    property: TransformProperty,
    atMs: number,
  ): Promise<boolean> {
    const item = allItems.value.find((entry) => entry.id === itemId)
    if (!item) return Promise.resolve(false)
    const localMs = Math.max(0, Math.round(atMs - item.timeline_start_ms))
    return updateClip(itemId, {
      transform: removeKeyframeUtil(item.transform, property, localMs),
    })
  }

  function splitItemAt(itemId: string, atMs: number, linked = true): Promise<boolean> {
    const current = sequence.value
    const item = allItems.value.find((entry) => entry.id === itemId)
    if (!current || !item) return Promise.resolve(false)

    const splitAt = Math.round(atMs)
    if (splitAt <= item.timeline_start_ms || splitAt >= item.timeline_end_ms) {
      return Promise.resolve(false)
    }
    const signature = `split:${item.id}:${splitAt}`

    return perform(
      signature,
      (key) =>
        splitItem(projectId.value, current.id, item.id, {
          at_ms: splitAt,
          linked,
          expected_revision: current.revision,
          idempotency_key: key,
        }),
      (response) => {
        if (response.created_item) {
          selectedItemId.value = response.created_item.id
          selectedItemIds.value = [response.created_item.id]
          playheadMs.value = response.created_item.timeline_start_ms
        }
      },
    )
  }

  function splitSelected(linked = true): Promise<boolean> {
    const item = selectedItem.value
    if (!item) return Promise.resolve(false)
    return splitItemAt(item.id, playheadMs.value, linked)
  }

  function deleteSelected(): Promise<boolean> {
    const current = sequence.value
    const item = selectedItem.value
    if (!current || !item) return Promise.resolve(false)
    const signature = `delete:${item.id}:${rippleMode.value}:${rippleScope.value}`

    return perform(
      signature,
      (key) =>
        deleteItem(
          projectId.value,
          current.id,
          item.id,
          current.revision,
          key,
          rippleMode.value,
          rippleScope.value,
        ),
      () => {
        selectedItemId.value = null
        selectedItemIds.value = []
        selectedTransitionId.value = null
      },
    )
  }

  function deleteItems(itemIds: string[]): Promise<boolean> {
    const current = sequence.value
    const ids = Array.from(new Set(itemIds))
    if (!current || !ids.length) return Promise.resolve(false)
    const signature = `batch-delete:${ids.join(',')}:${rippleMode.value}:${rippleScope.value}`

    return perform(
      signature,
      (key) =>
        batchDeleteItemsRequest(projectId.value, current.id, {
          item_ids: ids,
          mode: rippleMode.value,
          ripple_scope: rippleScope.value,
          expected_revision: current.revision,
          idempotency_key: key,
        }),
      () => {
        selectedItemId.value = null
        selectedItemIds.value = []
        selectedTransitionId.value = null
      },
    )
  }

  function cloneValue<T>(value: T): T {
    return JSON.parse(JSON.stringify(value)) as T
  }

  function addPayloadForItem(
    item: EditingItem,
    trackId: string,
    startMs: number,
  ): Record<string, unknown> {
    const payload: Record<string, unknown> = {
      kind: item.kind,
      track_id: trackId,
      timeline_start_ms: Math.max(0, Math.round(startMs)),
      link_audio: false,
      name: item.name,
      enabled: item.enabled,
      transform: cloneValue(item.transform),
      effects: item.effects.map((effect) => ({
        type: effect.type,
        enabled: effect.enabled,
        params: cloneValue(effect.params),
      })),
    }
    if (item.kind === 'clip') {
      payload.asset_id = item.source.asset_id
      payload.source_in_ms = item.source.in_ms
      payload.source_out_ms = item.source.out_ms
      payload.speed = item.speed
      payload.speed_curve = item.speed_curve
        ? cloneValue(item.speed_curve)
        : null
      payload.blend_mode = item.blend_mode
      payload.fade_in_ms = item.fade_in_ms ?? 0
      payload.fade_out_ms = item.fade_out_ms ?? 0
      payload.audio_envelope = item.audio_envelope
        ? cloneValue(item.audio_envelope)
        : null
    } else if (item.kind === 'text') {
      payload.content = item.text.content
      payload.role = item.text.role
      payload.style_id = item.text.style_id
      payload.text_style = item.text.style
        ? cloneValue(item.text.style)
        : null
      payload.duration_ms = item.duration_ms
      payload.language = item.text.language
      payload.speaker = item.text.speaker
    } else {
      payload.asset_id = item.overlay.asset_id
      payload.art_text = item.overlay.art_text
        ? cloneValue(item.overlay.art_text)
        : null
      payload.fit = item.overlay.fit
      payload.blend_mode = item.blend_mode
      payload.duration_ms = item.duration_ms
    }
    return payload
  }

  async function performTransaction(
    operations: TransactionOperation[],
    signature: string,
    options?: {
      expectedRevision?: number
      idempotencyKey?: string
      skipBusyCheck?: boolean
    },
  ): Promise<boolean> {
    const current = sequence.value
    if (
      !current ||
      !operations.length ||
      (saving.value && !options?.skipBusyCheck)
    ) {
      return false
    }
    const key = options?.idempotencyKey ?? keyFor(`transaction:${signature}`)
    saving.value = true
    saveState.value = 'saving'
    error.value = ''
    try {
      const response = await executeTransaction(projectId.value, {
        operations,
        sequence_id: current.id,
        expected_revision: options?.expectedRevision ?? current.revision,
        idempotency_key: key,
      })
      if (!response.valid) {
        error.value = response.issues.join('；') || '批量编辑失败'
        saveState.value = 'error'
        return false
      }
      applyMutation({
        sequence: response.sequence,
        revision: response.revision,
      })
      clearPending(key)
      lastWarnings.value = response.warnings
      saveState.value = 'saved'
      scheduleWorkspaceSave()
      if (response.created_items.length) {
        selectedItemIds.value = response.created_items.map(
          (item) => item.id,
        )
        selectedItemId.value = response.created_items.at(-1)?.id ?? null
        const last = response.created_items.at(-1)
        if (last) playheadMs.value = last.timeline_start_ms
      }
      return true
    } catch (raw) {
      const parsed = parseEditingError(raw)
      if (parsed.code === 'EDITING_REVISION_CONFLICT') {
        conflict.value = parsed
        error.value = ''
        saveState.value = 'conflict'
      } else {
        const issueText = parsed.issues.length
          ? `（${parsed.issues.join('；')}）`
          : ''
        error.value = `${parsed.message}${issueText}`
        saveState.value = 'error'
      }
      return false
    } finally {
      saving.value = false
    }
  }

  async function landRecording(options: {
    blob: Blob
    name: string
    durationMs: number
    timelineStartMs: number
    takeId: string
  }): Promise<RecordingLandingResult | null> {
    const current = sequence.value
    if (!projectId.value || !project.value || !current) return null
    if (saving.value) return null
    const takeName = options.name.trim()
    if (!takeName) {
      error.value = '录音名称不能为空'
      return null
    }
    const cacheKey = `${projectId.value}:${options.takeId}`
    saving.value = true
    saveState.value = 'saving'
    error.value = ''
    try {
      let uploaded = uploadedRecordings.get(cacheKey)
      if (!uploaded) {
        uploaded = await uploadRecordingRequest(projectId.value, options.blob, {
          name: takeName,
          durationMs: options.durationMs,
        })
        uploadedRecordings.set(cacheKey, uploaded)
      }

      const synced = await syncAssets()
      if (!synced) {
        throw new Error(error.value || '录音素材同步失败，请刷新后再试')
      }
      const asset = project.value?.assets.find(
        (item) => item.media_id === uploaded.media_id,
      )
      if (!asset) {
        throw new Error('录音素材还没有同步到工程里，请刷新后再试')
      }

      const latestSequence = sequence.value
      // The transaction API checks expected_revision against the sequence's
      // revision (not the document-level project revision): syncAssets() above
      // bumps the document revision when it adds the recording asset, while the
      // sequence revision stays unchanged until the transaction lands.
      const latestRevision = latestSequence?.revision
      if (!latestSequence || typeof latestRevision !== 'number') {
        throw new Error('当前工程尚未准备好，请稍后重试')
      }
      const trackIdsBefore = new Set(
        latestSequence.tracks.map((track) => track.id),
      )
      const startMs = Math.max(0, Math.round(options.timelineStartMs))
      const placed = await performTransaction(
        [
          {
            op: 'add_item',
            payload: {
              kind: 'clip',
              asset_id: asset.id,
              track_id: null,
              timeline_start_ms: startMs,
              source_in_ms: 0,
              source_out_ms: uploaded.duration_ms,
              link_audio: false,
              name: uploaded.name || takeName,
            },
          },
        ],
        `recording:${options.takeId}:${asset.id}:${startMs}`,
        {
          expectedRevision: latestRevision,
          idempotencyKey: `recording:${options.takeId}`,
          skipBusyCheck: true,
        },
      )
      if (!placed) return null

      const landedItemId = selectedItemId.value
      const landedSequence = sequence.value
      let trackName = ''
      let createdTrack = false
      let landedDurationMs = uploaded.duration_ms
      if (landedItemId && landedSequence) {
        for (const track of landedSequence.tracks) {
          const item = track.items.find((entry) => entry.id === landedItemId)
          if (!item) continue
          trackName = track.name
          createdTrack = !trackIdsBefore.has(track.id)
          if (item.duration_ms > 0) landedDurationMs = item.duration_ms
          break
        }
      }
      saveState.value = 'saved'
      return {
        assetId: asset.id,
        itemId: landedItemId ?? '',
        trackName,
        durationMs: landedDurationMs,
        createdTrack,
      }
    } catch (raw) {
      error.value = extractErrorMessage(raw)
      saveState.value = 'error'
      return null
    } finally {
      saving.value = false
    }
  }

  function copySelection(): boolean {
    const current = sequence.value
    if (!current) return false
    const selected = new Set(selectedItemIds.value)
    if (!selected.size) return false
    const entries: ClipboardEntry[] = []
    for (const track of current.tracks) {
      for (const item of track.items) {
        if (!selected.has(item.id)) continue
        entries.push({
          item: cloneValue(item),
          trackId: track.id,
          offsetMs: 0,
        })
      }
    }
    if (!entries.length) return false
    const earliest = Math.min(
      ...entries.map((entry) => entry.item.timeline_start_ms),
    )
    clipboard.value = entries.map((entry) => ({
      ...entry,
      offsetMs: entry.item.timeline_start_ms - earliest,
    }))
    return true
  }

  function pasteAtPlayhead(): Promise<boolean> {
    const current = sequence.value
    if (!current || !clipboard.value.length) return Promise.resolve(false)
    const operations: TransactionOperation[] = clipboard.value.map(
      (entry) => ({
        op: 'add_item',
        payload: addPayloadForItem(
          entry.item,
          entry.trackId,
          playheadMs.value + entry.offsetMs,
        ),
      }),
    )
    return performTransaction(
      operations,
      `paste:${JSON.stringify(operations)}`,
    )
  }

  function duplicateSelection(offsetMs?: number): Promise<boolean> {
    const current = sequence.value
    if (!current) return Promise.resolve(false)
    const selected = new Set(selectedItemIds.value)
    const picked: Array<{ item: EditingItem; trackId: string }> = []
    for (const track of current.tracks) {
      for (const item of track.items) {
        if (selected.has(item.id)) {
          picked.push({ item, trackId: track.id })
        }
      }
    }
    if (!picked.length) return Promise.resolve(false)
    const starts = picked.map((entry) => entry.item.timeline_start_ms)
    const ends = picked.map(
      (entry) => entry.item.timeline_start_ms + entry.item.duration_ms,
    )
    const span = Math.max(...ends) - Math.min(...starts)
    const offset =
      offsetMs ?? (picked.length === 1 ? picked[0].item.duration_ms : span)
    const operations: TransactionOperation[] = picked.map((entry) => ({
      op: 'add_item',
      payload: addPayloadForItem(
        entry.item,
        entry.trackId,
        entry.item.timeline_start_ms + offset,
      ),
    }))
    return performTransaction(
      operations,
      `duplicate:${JSON.stringify(operations)}`,
    )
  }

  function moveItems(
    moves: Array<{ itemId: string; timelineStartMs: number }>,
  ): Promise<boolean> {
    const current = sequence.value
    if (!current || !moves.length) return Promise.resolve(false)
    const signature = `batch-move:${JSON.stringify(moves)}`

    return perform(signature, (key) =>
      batchMoveItemsRequest(projectId.value, current.id, {
        moves: moves.map((move) => ({
          item_id: move.itemId,
          timeline_start_ms: move.timelineStartMs,
        })),
        expected_revision: current.revision,
        idempotency_key: key,
      }),
    )
  }

  function updateTrackState(trackId: string, state: EditingTrackState): Promise<boolean> {
    const current = sequence.value
    if (!current) return Promise.resolve(false)
    const signature = `track:${trackId}:${JSON.stringify(state)}`
    return perform(signature, (key) =>
      updateTrack(projectId.value, current.id, trackId, {
        state,
        expected_revision: current.revision,
        idempotency_key: key,
      }),
    )
  }

  function addTrack(type: TrackType, name?: string): Promise<boolean> {
    const current = sequence.value
    if (!current) return Promise.resolve(false)
    const signature = `track-add:${type}:${name ?? ''}`
    return perform(signature, (key) =>
      addTrackRequest(projectId.value, current.id, {
        type,
        name: name ?? null,
        expected_revision: current.revision,
        idempotency_key: key,
      }),
    )
  }

  function deleteTrack(trackId: string): Promise<boolean> {
    const current = sequence.value
    if (!current) return Promise.resolve(false)
    const signature = `track-delete:${trackId}`
    return perform(signature, (key) =>
      deleteTrackRequest(
        projectId.value,
        current.id,
        trackId,
        current.revision,
        key,
      ),
    )
  }

  function moveItemToTrack(
    itemId: string,
    trackId: string,
    timelineStartMs?: number,
  ): Promise<boolean> {
    const current = sequence.value
    if (!current) return Promise.resolve(false)
    const signature = `move-track:${itemId}:${trackId}:${timelineStartMs ?? 'keep'}`
    return perform(signature, (key) =>
      moveItemToTrackRequest(projectId.value, current.id, itemId, {
        track_id: trackId,
        timeline_start_ms: timelineStartMs ?? null,
        expected_revision: current.revision,
        idempotency_key: key,
      }),
    )
  }

  function unlinkSelected(): Promise<boolean> {
    const current = sequence.value
    const group = selectedGroup.value
    if (!current || !group) return Promise.resolve(false)
    const signature = `unlink:${group.id}`
    return perform(signature, (key) =>
      unlinkGroupRequest(
        projectId.value,
        current.id,
        group.id,
        current.revision,
        key,
      ),
    )
  }

  function linkSelectedTo(itemId: string): Promise<boolean> {
    const current = sequence.value
    const item = selectedItem.value
    if (!current || !item) return Promise.resolve(false)
    const signature = `link:${item.id}:${itemId}`
    return perform(signature, (key) =>
      linkGroupRequest(projectId.value, current.id, {
        item_ids: [item.id, itemId],
        expected_revision: current.revision,
        idempotency_key: key,
      }),
    )
  }

  function addEffect(
    itemId: string,
    type: string,
    params: Record<string, EditingEffectParam>,
  ): Promise<boolean> {
    const current = sequence.value
    if (!current) return Promise.resolve(false)
    const signature = `effect-add:${itemId}:${type}:${JSON.stringify(params)}`
    return perform(signature, (key) =>
      addEffectRequest(projectId.value, current.id, itemId, {
        type,
        params,
        expected_revision: current.revision,
        idempotency_key: key,
      }),
    )
  }

  function updateEffect(
    itemId: string,
    effect: EditingEffect,
    patch: { enabled?: boolean; params?: Record<string, EditingEffectParam> },
  ): Promise<boolean> {
    const current = sequence.value
    if (!current) return Promise.resolve(false)
    const signature = `effect-update:${effect.id}:${JSON.stringify(patch)}`
    return perform(signature, (key) =>
      updateEffectRequest(projectId.value, current.id, itemId, effect.id, {
        ...patch,
        expected_revision: current.revision,
        idempotency_key: key,
      }),
    )
  }

  function removeEffect(itemId: string, effectId: string): Promise<boolean> {
    const current = sequence.value
    if (!current) return Promise.resolve(false)
    return perform(`effect-remove:${effectId}`, (key) =>
      removeEffectRequest(
        projectId.value,
        current.id,
        itemId,
        effectId,
        current.revision,
        key,
      ),
    )
  }

  function addTransition(payload: Omit<AddTransitionPayload, 'expected_revision' | 'idempotency_key'>): Promise<boolean> {
    const current = sequence.value
    if (!current) return Promise.resolve(false)
    const signature = `transition-add:${payload.from_item_id}:${payload.to_item_id}`
    return perform(
      signature,
      (key) =>
        addTransitionRequest(projectId.value, current.id, {
          ...payload,
          expected_revision: current.revision,
          idempotency_key: key,
        }),
      (response) => {
        const last = response.sequence.transitions.at(-1)
        if (last) selectedTransitionId.value = last.id
      },
    )
  }

  function updateTransition(
    transitionId: string,
    patch: Omit<UpdateTransitionPayload, 'expected_revision' | 'idempotency_key'>,
  ): Promise<boolean> {
    const current = sequence.value
    if (!current) return Promise.resolve(false)
    return perform(`transition-update:${transitionId}:${JSON.stringify(patch)}`, (key) =>
      updateTransitionRequest(projectId.value, current.id, transitionId, {
        ...patch,
        expected_revision: current.revision,
        idempotency_key: key,
      }),
    )
  }

  function removeTransition(transitionId: string): Promise<boolean> {
    const current = sequence.value
    if (!current) return Promise.resolve(false)
    return perform(`transition-remove:${transitionId}`, (key) =>
      removeTransitionRequest(
        projectId.value,
        current.id,
        transitionId,
        current.revision,
        key,
      ),
    )
  }

  async function refreshRenders(): Promise<void> {
    if (!projectId.value) return
    try {
      renderJobs.value = await listRenders(projectId.value)
    } catch {
      renderJobs.value = []
    }
  }

  async function startRenderJob(
    payload?: RenderCreatePayload,
  ): Promise<RenderJob | null> {
    if (!projectId.value) return null
    error.value = ''
    try {
      const job = await startRenderRequest(projectId.value, payload)
      currentRender.value = job
      renderJobs.value = [job, ...renderJobs.value.filter((entry) => entry.job_id !== job.job_id)]
      return job
    } catch (raw) {
      error.value = extractErrorMessage(raw)
      return null
    }
  }

  async function pollRenderJob(jobId: string): Promise<RenderJob | null> {
    if (!projectId.value) return null
    try {
      const job = await getRender(projectId.value, jobId)
      currentRender.value = job
      const index = renderJobs.value.findIndex((entry) => entry.job_id === jobId)
      if (index >= 0) renderJobs.value[index] = job
      else renderJobs.value = [job, ...renderJobs.value]
      return job
    } catch (raw) {
      const status = (raw as { response?: { status?: number } })?.response?.status
      if (status === 404) {
        // The backend restarted or the job was deleted; do not leave the UI
        // stuck on a job that no longer exists.
        currentRender.value = null
        renderJobs.value = renderJobs.value.filter(
          (entry) => entry.job_id !== jobId,
        )
      }
      return null
    }
  }

  function addMarkerAt(timeMs: number, name = '标记'): Promise<boolean> {
    const current = sequence.value
    if (!current) return Promise.resolve(false)
    const payload: AddMarkerPayload = {
      time_ms: Math.max(0, Math.round(timeMs)),
      name,
      color: 'yellow',
      expected_revision: current.revision,
      idempotency_key: undefined,
    }
    return perform(`marker-add:${payload.time_ms}`, (key) =>
      addMarkerRequest(projectId.value, current.id, {
        ...payload,
        idempotency_key: key,
      }),
    )
  }

  function addMarkerAtPlayhead(name = '标记'): Promise<boolean> {
    return addMarkerAt(playheadMs.value, name)
  }

  function updateMarker(
    marker: EditingMarker,
    patch: Omit<UpdateMarkerPayload, 'expected_revision' | 'idempotency_key'>,
  ): Promise<boolean> {
    const current = sequence.value
    if (!current) return Promise.resolve(false)
    return perform(`marker-update:${marker.id}:${JSON.stringify(patch)}`, (key) =>
      updateMarkerRequest(projectId.value, current.id, marker.id, {
        ...patch,
        expected_revision: current.revision,
        idempotency_key: key,
      }),
    )
  }

  function removeMarker(markerId: string): Promise<boolean> {
    const current = sequence.value
    if (!current) return Promise.resolve(false)
    return perform(`marker-remove:${markerId}`, (key) =>
      removeMarkerRequest(
        projectId.value,
        current.id,
        markerId,
        current.revision,
        key,
      ),
    )
  }

  // --- Workspace ----------------------------------------------------------

  function workspaceState(): EditingWorkspaceState {
    return {
      active_sequence_id: sequence.value?.id,
      active_storyboard_id: project.value?.storyboards?.[0]?.id ?? null,
      playhead: sequence.value
        ? { sequence_id: sequence.value.id, time_ms: Math.round(playheadMs.value) }
        : undefined,
      timeline_view: {
        zoom_px_per_second: pxPerSecond.value,
        scroll_ms: scrollMs.value,
        ripple_mode: rippleMode.value,
      },
      selection: {
        item_ids: [...selectedItemIds.value],
        asset_ids: selectedAssetId.value ? [selectedAssetId.value] : [],
      },
    }
  }

  async function loadWorkspace(): Promise<void> {
    if (!projectId.value) return
    try {
      const workspace = await getWorkspace(projectId.value, clientId.value)
      const state = workspace.state ?? {}
      if (state.timeline_view?.zoom_px_per_second) {
        pxPerSecond.value = clampZoom(state.timeline_view.zoom_px_per_second)
      }
      if (state.timeline_view?.scroll_ms != null) {
        scrollMs.value = Math.max(0, state.timeline_view.scroll_ms)
      }
      if (state.timeline_view?.ripple_mode === 'ripple') {
        rippleMode.value = 'ripple'
      }
      if (state.playhead?.time_ms != null) {
        const duration = sequence.value?.duration_ms ?? 0
        playheadMs.value = Math.max(0, Math.min(state.playhead.time_ms, duration))
      }
      const itemIds = (state.selection?.item_ids ?? []).filter((itemId) =>
        allItems.value.some((item) => item.id === itemId),
      )
      if (itemIds.length) {
        selectedItemIds.value = Array.from(new Set(itemIds))
        selectedItemId.value = selectedItemIds.value.at(-1) ?? null
      }
      const assetId = state.selection?.asset_ids?.[0]
      if (assetId && assetsById.value[assetId]) {
        selectedAssetId.value = assetId
      }
    } catch {
      // Workspace is optional; editing must keep working if it is unavailable.
    }
  }

  function scheduleWorkspaceSave(): void {
    if (!workspaceReady.value || !projectId.value || workspaceLoading) return
    if (workspaceTimer !== undefined) window.clearTimeout(workspaceTimer)
    workspaceTimer = window.setTimeout(() => {
      void saveWorkspace(projectId.value, clientId.value, workspaceState()).catch(
        () => undefined,
      )
    }, 500)
  }

  function flushWorkspace(): void {
    if (!projectId.value) return
    try {
      fetch(
        `${API_BASE_URL}/projects/${encodeURIComponent(projectId.value)}/editing/workspace`,
        {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            client_id: clientId.value,
            state: workspaceState(),
          }),
          keepalive: true,
        },
      ).catch(() => undefined)
    } catch {
      // Ignore; workspace is a view preference only.
    }
  }

  watch(
    [
      playheadMs,
      pxPerSecond,
      scrollMs,
      selectedItemId,
      selectedItemIds,
      selectedAssetId,
      rippleMode,
      selectedTransitionId,
    ],
    () => {
      if (workspaceReady.value) scheduleWorkspaceSave()
    },
  )

  function resetForProject(): void {
    project.value = null
    selectedItemId.value = null
    selectedItemIds.value = []
    selectedAssetId.value = null
    selectedTransitionId.value = null
    playheadMs.value = 0
    scrollMs.value = 0
    lastWarnings.value = []
    conflict.value = null
    error.value = ''
    saveState.value = 'idle'
    workspaceReady.value = false
    renderJobs.value = []
    currentRender.value = null
    clipboard.value = []
    recordingLocked.value = false
    uploadedRecordings.clear()
  }

  // Workspace can only be saved after the first load has applied its state.
  watch(
    () => project.value?.project_id,
    (value) => {
      if (value && !workspaceLoading) {
        workspaceReady.value = true
      }
    },
  )

  return {
    clientId,
    projectId,
    project,
    loading,
    saving,
    saveState,
    error,
    conflict,
    recordingLocked,
    selectedItemId,
    selectedItemIds,
    selectedAssetId,
    selectedTransitionId,
    playheadMs,
    pxPerSecond,
    scrollMs,
    lastWarnings,
    rippleMode,
    rippleScope,
    linkAudio,
    clipboard,
    copySelection,
    pasteAtPlayhead,
    duplicateSelection,
    effectCatalog,
    effectCatalogErrors,
    refreshLibraries,
    transitionCatalog,
    transitionCatalogErrors,
    renderJobs,
    currentRender,
    sequence,
    assetsById,
    textStylesById,
    defaultTextStyle,
    allItems,
    selectedItem,
    selectedItems,
    selectedTrack,
    selectedAsset,
    selectedGroup,
    selectedTransition,
    readOnly,
    handleWriteError,
    loadEditor,
    reload,
    syncAssets,
    importLibraryAsset,
    replaceAsset,
    landRecording,
    undo,
    selectItem,
    selectItemOnly,
    selectItems,
    toggleItemSelection,
    selectAsset,
    selectTransition,
    setPlayhead,
    setPlayheadQuiet,
    setScrollMs,
    setZoom,
    fitToSequence,
    addClip,
    addOverlay,
    createText,
    updateClip,
    updateTransform,
    commitPreviewTransform,
    addTransformKeyframe,
    removeTransformKeyframe,
    splitSelected,
    splitItemAt,
    deleteSelected,
    deleteItems,
    moveItems,
    updateTrackState,
    addTrack,
    deleteTrack,
    moveItemToTrack,
    unlinkSelected,
    linkSelectedTo,
    addEffect,
    updateEffect,
    removeEffect,
    addTransition,
    updateTransition,
    removeTransition,
    refreshRenders,
    startRenderJob,
    pollRenderJob,
    addMarkerAtPlayhead,
    addMarkerAt,
    updateMarker,
    removeMarker,
    loadWorkspace,
    scheduleWorkspaceSave,
    flushWorkspace,
    resetForProject,
  }
})