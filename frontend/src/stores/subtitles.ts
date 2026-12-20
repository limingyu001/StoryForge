import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import {
  exportSrt,
  generateSubtitles,
  importTranscript,
  parseEditingError,
  updateTextStyle,
  updateTranscriptSegment,
} from '@/api/editing'
import { useEditingStore } from '@/stores/editing'
import type {
  EditingTextItem,
  GenerateSubtitlesPayload,
  UpdateSegmentPayload,
  UpdateTextStylePayload,
} from '@/types/editing'

function newKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `subtitle-${Date.now()}-${Math.random().toString(16).slice(2)}`
}

export const useSubtitleStore = defineStore('subtitles', () => {
  const editing = useEditingStore()
  const busy = ref(false)
  const error = ref('')
  const warnings = ref<string[]>([])

  const transcript = computed(() => {
    if (!editing.project || !editing.selectedAssetId) return null
    return (
      editing.project.transcripts.find(
        (entry) => entry.asset_id === editing.selectedAssetId,
      ) ?? null
    )
  })

  const segments = computed(() => transcript.value?.segments ?? [])

  const subtitleTrack = computed(
    () => editing.sequence?.tracks.find((track) => track.type === 'subtitle') ?? null,
  )

  const subtitleItems = computed<EditingTextItem[]>(
    () =>
      (subtitleTrack.value?.items ?? []).filter(
        (item): item is EditingTextItem => item.kind === 'text',
      ),
  )

  const subtitleWarnings = computed(() =>
    (editing.project?.warnings ?? []).filter((warning) =>
      warning.includes('字幕'),
    ),
  )

  function fail(raw: unknown): false {
    const parsed = parseEditingError(raw)
    error.value = editing.handleWriteError(raw) || parsed.message
    return false
  }

  async function importForSelectedAsset(force = false): Promise<boolean> {
    if (!editing.selectedAssetId || !editing.project || busy.value) return false
    busy.value = true
    error.value = ''
    try {
      const result = await importTranscript(
        editing.projectId,
        editing.selectedAssetId,
        {
          force,
          expected_revision: editing.project.revision,
          idempotency_key: newKey(),
        },
      )
      warnings.value = result.warnings
      await editing.reload()
      return true
    } catch (raw) {
      return fail(raw)
    } finally {
      busy.value = false
    }
  }

  async function updateSegment(
    segmentId: string,
    patch: Omit<UpdateSegmentPayload, 'expected_revision' | 'idempotency_key'>,
  ): Promise<boolean> {
    if (!transcript.value || busy.value) return false
    busy.value = true
    error.value = ''
    try {
      const result = await updateTranscriptSegment(
        editing.projectId,
        transcript.value.id,
        segmentId,
        {
          ...patch,
          expected_revision: transcript.value.revision,
          idempotency_key: newKey(),
        },
      )
      warnings.value = result.warnings
      await editing.reload()
      return true
    } catch (raw) {
      return fail(raw)
    } finally {
      busy.value = false
    }
  }

  async function generate(
    options: Partial<
      Omit<GenerateSubtitlesPayload, 'transcript_id' | 'expected_revision'>
    > = {},
  ): Promise<boolean> {
    if (!transcript.value || !editing.sequence || busy.value) return false
    busy.value = true
    error.value = ''
    try {
      const result = await generateSubtitles(
        editing.projectId,
        editing.sequence.id,
        {
          transcript_id: transcript.value.id,
          track_id: subtitleTrack.value?.id ?? null,
          max_chars: options.max_chars ?? 18,
          max_cps: options.max_cps ?? 9,
          min_duration_ms: options.min_duration_ms ?? 800,
          max_duration_ms: options.max_duration_ms ?? 6000,
          gap_ms: options.gap_ms ?? 80,
          replace: options.replace ?? false,
          expected_revision: editing.sequence.revision,
          idempotency_key: newKey(),
        },
      )
      warnings.value = result.warnings
      await editing.reload()
      return true
    } catch (raw) {
      return fail(raw)
    } finally {
      busy.value = false
    }
  }

  async function updateStyle(
    styleId: string,
    payload: UpdateTextStylePayload,
  ): Promise<boolean> {
    if (!editing.project || busy.value) return false
    busy.value = true
    error.value = ''
    try {
      const result = await updateTextStyle(editing.projectId, styleId, {
        ...payload,
        expected_revision: editing.project.revision,
        idempotency_key: newKey(),
      })
      warnings.value = result.warnings
      await editing.reload()
      return true
    } catch (raw) {
      return fail(raw)
    } finally {
      busy.value = false
    }
  }

  async function exportText(): Promise<string | null> {
    if (!editing.sequence) return null
    try {
      return await exportSrt(
        editing.projectId,
        editing.sequence.id,
        subtitleTrack.value?.id ?? null,
      )
    } catch (raw) {
      fail(raw)
      return null
    }
  }

  return {
    busy,
    error,
    warnings,
    transcript,
    segments,
    subtitleTrack,
    subtitleItems,
    subtitleWarnings,
    importForSelectedAsset,
    updateSegment,
    generate,
    updateStyle,
    exportText,
  }
})