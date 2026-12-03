import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import { extractErrorMessage } from '@/api/client'
import {
  addClip as addClipRequest,
  deleteClip as deleteClipRequest,
  getEditingProject,
  parseEditingError,
  splitClip as splitClipRequest,
  updateClip as updateClipRequest,
  type ParsedEditingError,
} from '@/api/editing'
import type {
  EditingAsset,
  EditingItem,
  EditingMutationResponse,
  EditingProject,
  EditingSequence,
  SaveState,
  UpdateClipPayload,
} from '@/types/editing'

const MIN_PX_PER_SECOND = 20
const MAX_PX_PER_SECOND = 240
const DEFAULT_PX_PER_SECOND = 60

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

export const useEditingStore = defineStore('editing', () => {
  const projectId = ref('')
  const project = ref<EditingProject | null>(null)
  const loading = ref(false)
  const saving = ref(false)
  const saveState = ref<SaveState>('idle')
  const error = ref('')
  const conflict = ref<ParsedEditingError | null>(null)
  const selectedItemId = ref<string | null>(null)
  const playheadMs = ref(0)
  const pxPerSecond = ref(DEFAULT_PX_PER_SECOND)
  const lastWarnings = ref<string[]>([])

  let pendingKey: PendingKey | null = null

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

  const selectedAsset = computed<EditingAsset | null>(() => {
    const item = selectedItem.value
    if (!item) return null
    return assetsById.value[item.source.asset_id] ?? null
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
    if (response.recovered_from === 'backup') {
      project.value.recovered_from = 'backup'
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

  async function loadEditor(id: string): Promise<boolean> {
    projectId.value = id
    loading.value = true
    error.value = ''
    conflict.value = null
    saveState.value = 'idle'

    try {
      const data = await getEditingProject(id)
      project.value = data
      restoreZoom(id)

      const items = data.sequences.flatMap((entry) => entry.tracks.flatMap((track) => track.items))
      if (selectedItemId.value && !items.some((item) => item.id === selectedItemId.value)) {
        selectedItemId.value = null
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
      return true
    } catch (raw) {
      project.value = null
      error.value = extractErrorMessage(raw)
      saveState.value = 'error'
      return false
    } finally {
      loading.value = false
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
    playheadMs.value = item.timeline_start_ms
  }

  function setPlayhead(ms: number): void {
    const next = Math.max(0, Math.round(ms))
    playheadMs.value = next
    const hit = allItems.value.find(
      (item) => next >= item.timeline_start_ms && next <= item.timeline_end_ms,
    )
    if (hit) {
      selectedItemId.value = hit.id
    } else {
      selectedItemId.value = null
    }
  }

  function setZoom(value: number): void {
    pxPerSecond.value = clampZoom(value)
    if (!projectId.value) return
    try {
      localStorage.setItem(zoomStorageKey(projectId.value), String(pxPerSecond.value))
    } catch {
      // Ignore storage failures; zoom is a view preference only.
    }
  }

  function fitToSequence(viewportWidth = 900): void {
    const duration = Math.max(sequence.value?.duration_ms ?? 0, 5000)
    const usableWidth = Math.max(viewportWidth - 24, 320)
    setZoom(usableWidth / (duration / 1000))
  }

  function addClip(assetId: string, timelineStartMs?: number): Promise<boolean> {
    const current = sequence.value
    if (!current) return Promise.resolve(false)
    const signature = `add:${assetId}:${timelineStartMs ?? 'end'}`

    return perform(
      signature,
      (key) =>
        addClipRequest(projectId.value, current.id, {
          asset_id: assetId,
          timeline_start_ms: timelineStartMs ?? null,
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

  function updateClip(itemId: string, patch: Omit<UpdateClipPayload, 'expected_revision' | 'idempotency_key'>): Promise<boolean> {
    const current = sequence.value
    if (!current) return Promise.resolve(false)
    const signature = `update:${itemId}:${JSON.stringify(patch)}`

    return perform(signature, (key) =>
      updateClipRequest(projectId.value, current.id, itemId, {
        ...patch,
        expected_revision: current.revision,
        idempotency_key: key,
      }),
    )
  }

  function splitSelected(): Promise<boolean> {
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
        splitClipRequest(projectId.value, current.id, item.id, {
          at_ms: atMs,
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
    const signature = `delete:${item.id}`

    return perform(
      signature,
      (key) =>
        deleteClipRequest(projectId.value, current.id, item.id, current.revision, key),
      () => {
        selectedItemId.value = null
      },
    )
  }

  function resetForProject(): void {
    project.value = null
    selectedItemId.value = null
    playheadMs.value = 0
    lastWarnings.value = []
    conflict.value = null
    error.value = ''
    saveState.value = 'idle'
  }

  return {
    projectId,
    project,
    loading,
    saving,
    saveState,
    error,
    conflict,
    selectedItemId,
    playheadMs,
    pxPerSecond,
    lastWarnings,
    sequence,
    assetsById,
    allItems,
    selectedItem,
    selectedAsset,
    readOnly,
    loadEditor,
    reload,
    selectItem,
    setPlayhead,
    setZoom,
    fitToSequence,
    addClip,
    updateClip,
    splitSelected,
    deleteSelected,
    resetForProject,
  }
})