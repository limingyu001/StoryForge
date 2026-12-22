import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import {
  executeTransaction,
  exportSrt,
  generateSubtitles,
  parseEditingError,
  updateTextStyle,
} from '@/api/editing'
import { useEditingStore } from '@/stores/editing'
import type {
  EditingTextItem,
  TransactionOperation,
  UpdateTextStylePayload,
} from '@/types/editing'
import { subtitleItemsForTracks } from '@/utils/editorDock'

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

  const subtitleTrack = computed(
    () => editing.sequence?.tracks.find((track) => track.type === 'subtitle') ?? null,
  )

  const subtitleItems = computed<EditingTextItem[]>(() =>
    subtitleItemsForTracks(editing.sequence?.tracks),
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

  async function generate(): Promise<boolean> {
    if (!editing.sequence || busy.value) return false
    busy.value = true
    error.value = ''
    try {
      const result = await generateSubtitles(
        editing.projectId,
        editing.sequence.id,
        {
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

  async function saveTexts(
    updates: Array<{ itemId: string; content: string }>,
  ): Promise<boolean> {
    if (!editing.sequence || busy.value) return false
    if (!updates.length) return true
    busy.value = true
    error.value = ''
    try {
      const operations: TransactionOperation[] = updates.map(
        ({ itemId, content }) => ({
          op: 'update_item',
          item_id: itemId,
          payload: { content },
        }),
      )
      const response = await executeTransaction(editing.projectId, {
        operations,
        sequence_id: editing.sequence.id,
        expected_revision: editing.sequence.revision,
        idempotency_key: newKey(),
      })
      if (!response.valid) {
        error.value = response.issues.join('；') || '批量保存失败'
        return false
      }
      warnings.value = response.warnings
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
    subtitleTrack,
    subtitleItems,
    subtitleWarnings,
    generate,
    saveTexts,
    updateStyle,
    exportText,
  }
})
