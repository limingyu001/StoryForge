import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import {
  addShot as addShotRequest,
  approveStoryboard,
  bindStoryboard,
  createStoryboard,
  deleteShot as deleteShotRequest,
  parseEditingError,
  reconcileStoryboard,
  updateShot as updateShotRequest,
  updateStoryboard,
  validateStoryboard,
} from '@/api/editing'
import { useEditingStore } from '@/stores/editing'
import type {
  BeatInputPayload,
  EditingCandidateRef,
  EditingReconcileResponse,
  EditingShot,
  StoryboardMode,
  UpdateShotPayload,
  UpdateStoryboardPayload,
} from '@/types/editing'

function newKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `storyboard-${Date.now()}-${Math.random().toString(16).slice(2)}`
}

export const useStoryboardStore = defineStore('storyboard', () => {
  const editing = useEditingStore()
  const busy = ref(false)
  const error = ref('')
  const warnings = ref<string[]>([])
  const validation = ref<{ valid: boolean; issues: string[]; warnings: string[] } | null>(
    null,
  )
  const reconcile = ref<EditingReconcileResponse | null>(null)
  const selectedShotId = ref<string | null>(null)

  const storyboard = computed(() => editing.project?.storyboards?.[0] ?? null)
  const sequence = computed(() => editing.sequence)
  const shots = computed(() => storyboard.value?.shots ?? [])
  const selectedShot = computed(
    () => shots.value.find((shot) => shot.id === selectedShotId.value) ?? null,
  )
  const isStale = computed(() => {
    const ref = sequence.value?.storyboard_ref
    if (!ref || !storyboard.value) return false
    return storyboard.value.revision > ref.revision
  })

  function fail(raw: unknown): false {
    const parsed = parseEditingError(raw)
    error.value = editing.handleWriteError(raw) || parsed.message
    return false
  }

  async function refresh(): Promise<void> {
    await editing.reload()
  }

  async function create(
    name = '主故事板',
    brief = '',
    options: {
      mode?: StoryboardMode
      target_duration_ms?: number
      duration_range_ms?: [number, number]
      beats?: BeatInputPayload[]
    } = {},
  ): Promise<boolean> {
    if (!editing.project || busy.value) return false
    busy.value = true
    error.value = ''
    try {
      await createStoryboard(editing.projectId, {
        name,
        brief,
        platform: '',
        mode: options.mode ?? 'shots',
        target_duration_ms: options.target_duration_ms ?? 0,
        duration_range_ms: options.duration_range_ms ?? [0, 0],
        ...(options.beats ? { beats: options.beats } : {}),
        expected_revision: editing.project.revision,
        idempotency_key: newKey(),
      })
      await refresh()
      return true
    } catch (raw) {
      return fail(raw)
    } finally {
      busy.value = false
    }
  }

  async function update(
    patch: Omit<UpdateStoryboardPayload, 'expected_revision' | 'idempotency_key'>,
  ): Promise<boolean> {
    if (!storyboard.value || busy.value) return false
    busy.value = true
    error.value = ''
    try {
      await updateStoryboard(editing.projectId, storyboard.value.id, {
        ...patch,
        expected_revision: storyboard.value.revision,
        idempotency_key: newKey(),
      })
      await refresh()
      return true
    } catch (raw) {
      return fail(raw)
    } finally {
      busy.value = false
    }
  }

  async function addShot(input: {
    intent: string
    duration_target_ms: number
    duration_range_ms?: [number, number]
    candidate_refs?: EditingCandidateRef[]
  }): Promise<boolean> {
    if (!storyboard.value || busy.value) return false
    busy.value = true
    error.value = ''
    try {
      await addShotRequest(editing.projectId, storyboard.value.id, {
        intent: input.intent,
        duration_target_ms: input.duration_target_ms,
        duration_range_ms: input.duration_range_ms ?? [0, 0],
        candidate_refs: input.candidate_refs ?? [],
        expected_revision: storyboard.value.revision,
        idempotency_key: newKey(),
      })
      await refresh()
      return true
    } catch (raw) {
      return fail(raw)
    } finally {
      busy.value = false
    }
  }

  async function updateShot(
    shotId: string,
    patch: Omit<UpdateShotPayload, 'expected_revision' | 'idempotency_key'>,
  ): Promise<boolean> {
    if (!storyboard.value || busy.value) return false
    busy.value = true
    error.value = ''
    try {
      await updateShotRequest(editing.projectId, storyboard.value.id, shotId, {
        ...patch,
        expected_revision: storyboard.value.revision,
        idempotency_key: newKey(),
      })
      await refresh()
      return true
    } catch (raw) {
      return fail(raw)
    } finally {
      busy.value = false
    }
  }

  async function deleteShot(shotId: string): Promise<boolean> {
    if (!storyboard.value || busy.value) return false
    busy.value = true
    error.value = ''
    try {
      await deleteShotRequest(
        editing.projectId,
        storyboard.value.id,
        shotId,
        storyboard.value.revision,
        newKey(),
      )
      if (selectedShotId.value === shotId) selectedShotId.value = null
      await refresh()
      return true
    } catch (raw) {
      return fail(raw)
    } finally {
      busy.value = false
    }
  }

  async function approve(): Promise<boolean> {
    if (!storyboard.value || busy.value) return false
    busy.value = true
    error.value = ''
    try {
      await approveStoryboard(
        editing.projectId,
        storyboard.value.id,
        storyboard.value.revision,
        newKey(),
      )
      await refresh()
      return true
    } catch (raw) {
      return fail(raw)
    } finally {
      busy.value = false
    }
  }

  async function bind(): Promise<boolean> {
    if (!storyboard.value || !sequence.value || busy.value) return false
    busy.value = true
    error.value = ''
    try {
      await bindStoryboard(editing.projectId, sequence.value.id, {
        storyboard_id: storyboard.value.id,
        storyboard_revision: storyboard.value.revision,
        expected_revision: sequence.value.revision,
        idempotency_key: newKey(),
      })
      await refresh()
      return true
    } catch (raw) {
      return fail(raw)
    } finally {
      busy.value = false
    }
  }

  async function runValidation(): Promise<boolean> {
    if (!storyboard.value || busy.value) return false
    busy.value = true
    error.value = ''
    try {
      validation.value = await validateStoryboard(
        editing.projectId,
        storyboard.value.id,
      )
      return validation.value.valid
    } catch (raw) {
      return fail(raw)
    } finally {
      busy.value = false
    }
  }

  async function loadReconcileUnlocked(): Promise<boolean> {
    if (!sequence.value) return false
    try {
      reconcile.value = await reconcileStoryboard(
        editing.projectId,
        sequence.value.id,
      )
      return true
    } catch (raw) {
      return fail(raw)
    }
  }

  async function loadReconcile(): Promise<boolean> {
    if (!sequence.value || busy.value) return false
    busy.value = true
    error.value = ''
    try {
      return await loadReconcileUnlocked()
    } finally {
      busy.value = false
    }
  }

  async function placeShot(
    shot: EditingShot,
    candidate: EditingCandidateRef,
  ): Promise<boolean> {
    if (busy.value) return false
    busy.value = true
    error.value = ''
    try {
      const ok = await editing.addClip(candidate.asset_id, undefined, {
        linkAudio: true,
        shotId: shot.id,
        sourceInMs: candidate.in_ms,
        sourceOutMs: candidate.out_ms,
      })
      if (!ok) {
        error.value = editing.error || '从镜头铺片失败'
        return false
      }
      warnings.value = editing.lastWarnings
      busy.value = false
      await loadReconcileUnlocked()
      return true
    } finally {
      busy.value = false
    }
  }

  function selectShot(shotId: string | null): void {
    selectedShotId.value = shotId
  }

  return {
    busy,
    error,
    warnings,
    validation,
    reconcile,
    selectedShotId,
    storyboard,
    shots,
    selectedShot,
    isStale,
    create,
    update,
    addShot,
    updateShot,
    deleteShot,
    approve,
    bind,
    runValidation,
    loadReconcile,
    placeShot,
    selectShot,
    refresh,
  }
})