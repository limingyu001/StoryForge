import { defineStore } from 'pinia'
import { computed, ref, watch } from 'vue'

import { extractErrorMessage, API_BASE_URL } from '@/api/client'
import {
  addEffect as addEffectRequest,
  addItem,
  addMarker as addMarkerRequest,
  addTransition as addTransitionRequest,
  deleteItem,
  getEditingProject,
  getEffectCatalog,
  getWorkspace,
  linkGroup as linkGroupRequest,
  parseEditingError,
  removeEffect as removeEffectRequest,
  removeMarker as removeMarkerRequest,
  removeTransition as removeTransitionRequest,
  saveWorkspace,
  splitItem,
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
  EffectCatalogEntry,
  RippleMode,
  RippleScope,
  SaveState,
  UpdateItemPayload,
  UpdateMarkerPayload,
  UpdateTransitionPayload,
} from '@/types/editing'

const MIN_PX_PER_SECOND = 20
const MAX_PX_PER_SECOND = 240
const DEFAULT_PX_PER_SECOND = 60
const CLIENT_ID_KEY = 'storyforge.editor.client_id'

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
  const selectedAssetId = ref<string | null>(null)
  const selectedTransitionId = ref<string | null>(null)
  const playheadMs = ref(0)
  const pxPerSecond = ref(DEFAULT_PX_PER_SECOND)
  const scrollMs = ref(0)
  const lastWarnings = ref<string[]>([])
  const rippleMode = ref<RippleMode>('lift')
  const rippleScope = ref<RippleScope>('linked')
  const linkAudio = ref(true)
  const effectCatalog = ref<EffectCatalogEntry[]>([])
  const workspaceReady = ref(false)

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

  function applyMutation(response: EditingMutationResponse): void {
    if (!project.value) return
    const index = project.value.sequences.findIndex(
      (item) => item.id === response.sequence.id,
    )
    if (index >= 0) {
      project.value.sequences[index] = response.sequence
    } else {
      project.value.sequences = [response.sequence]
    }
    project.value.revision = response.revision
    if (response.recovered_from) {
      project.value.recovered_from = response.recovered_from
    }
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
    } catch {
      effectCatalog.value = []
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
      if (selectedItemId.value && !items.some((item) => item.id === selectedItemId.value)) {
        selectedItemId.value = null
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
      await loadWorkspace()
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

  function selectItem(itemId: string | null): void {
    if (!itemId) {
      selectedItemId.value = null
      return
    }
    const item = allItems.value.find((entry) => entry.id === itemId)
    if (!item) return
    selectedItemId.value = item.id
    selectedTransitionId.value = null
    if (item.kind === 'clip') selectedAssetId.value = item.source.asset_id
    playheadMs.value = item.timeline_start_ms
  }

  function selectAsset(assetId: string | null): void {
    selectedAssetId.value = assetId
  }

  function selectTransition(transitionId: string | null): void {
    selectedTransitionId.value = transitionId
    if (transitionId) selectedItemId.value = null
  }

  function setPlayhead(ms: number): void {
    const next = Math.max(0, Math.round(ms))
    playheadMs.value = next
    const hit = allItems.value.find(
      (item) => next >= item.timeline_start_ms && next < item.timeline_end_ms,
    )
    if (hit) {
      selectedItemId.value = hit.id
      if (hit.kind === 'clip') selectedAssetId.value = hit.source.asset_id
    } else {
      selectedItemId.value = null
    }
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
    },
  ): Promise<boolean> {
    const current = sequence.value
    if (!current) return Promise.resolve(false)
    const signature = `add:${assetId}:${timelineStartMs ?? 'end'}:${options?.sourceInMs ?? 0}:${options?.sourceOutMs ?? 'end'}`
    const linkAudioValue = options?.linkAudio ?? linkAudio.value

    return perform(
      signature,
      (key) =>
        addItem(projectId.value, current.id, {
          kind: 'clip',
          asset_id: assetId,
          timeline_start_ms: timelineStartMs ?? null,
          source_in_ms: options?.sourceInMs ?? null,
          source_out_ms: options?.sourceOutMs ?? null,
          link_audio: linkAudioValue,
          shot_id: options?.shotId ?? null,
          expected_revision: current.revision,
          idempotency_key: key,
        }),
      (response) => {
        if (response.created_item) {
          selectedItemId.value = response.created_item.id
          playheadMs.value = response.created_item.timeline_start_ms
          if (response.created_item.kind === 'clip') {
            selectedAssetId.value = response.created_item.source.asset_id
          }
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

  function splitSelected(linked = true): Promise<boolean> {
    const current = sequence.value
    const item = selectedItem.value
    if (!current || !item) return Promise.resolve(false)

    const atMs = playheadMs.value
    if (atMs <= item.timeline_start_ms || atMs >= item.timeline_end_ms) {
      return Promise.resolve(false)
    }
    const signature = `split:${item.id}:${atMs}`

    return perform(
      signature,
      (key) =>
        splitItem(projectId.value, current.id, item.id, {
          at_ms: atMs,
          linked,
          expected_revision: current.revision,
          idempotency_key: key,
        }),
      (response) => {
        if (response.created_item) {
          selectedItemId.value = response.created_item.id
          playheadMs.value = response.created_item.timeline_start_ms
        }
      },
    )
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
        selectedTransitionId.value = null
      },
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

  function addMarkerAtPlayhead(name = '标记'): Promise<boolean> {
    const current = sequence.value
    if (!current) return Promise.resolve(false)
    const payload: AddMarkerPayload = {
      time_ms: Math.round(playheadMs.value),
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
        item_ids: selectedItemId.value ? [selectedItemId.value] : [],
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
      const itemId = state.selection?.item_ids?.[0]
      if (itemId && allItems.value.some((item) => item.id === itemId)) {
        selectedItemId.value = itemId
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
    [playheadMs, pxPerSecond, scrollMs, selectedItemId, selectedAssetId, rippleMode, selectedTransitionId],
    () => {
      if (workspaceReady.value) scheduleWorkspaceSave()
    },
  )

  function resetForProject(): void {
    project.value = null
    selectedItemId.value = null
    selectedAssetId.value = null
    selectedTransitionId.value = null
    playheadMs.value = 0
    scrollMs.value = 0
    lastWarnings.value = []
    conflict.value = null
    error.value = ''
    saveState.value = 'idle'
    workspaceReady.value = false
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
    selectedItemId,
    selectedAssetId,
    selectedTransitionId,
    playheadMs,
    pxPerSecond,
    scrollMs,
    lastWarnings,
    rippleMode,
    rippleScope,
    linkAudio,
    effectCatalog,
    sequence,
    assetsById,
    textStylesById,
    defaultTextStyle,
    allItems,
    selectedItem,
    selectedTrack,
    selectedAsset,
    selectedGroup,
    selectedTransition,
    readOnly,
    loadEditor,
    reload,
    selectItem,
    selectAsset,
    selectTransition,
    setPlayhead,
    setScrollMs,
    setZoom,
    fitToSequence,
    addClip,
    updateClip,
    splitSelected,
    deleteSelected,
    updateTrackState,
    unlinkSelected,
    linkSelectedTo,
    addEffect,
    updateEffect,
    removeEffect,
    addTransition,
    updateTransition,
    removeTransition,
    addMarkerAtPlayhead,
    updateMarker,
    removeMarker,
    loadWorkspace,
    scheduleWorkspaceSave,
    flushWorkspace,
    resetForProject,
  }
})