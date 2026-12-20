import { defineStore } from 'pinia'
import { ref } from 'vue'

import {
  createCheckpoint,
  createVersion,
  deleteCheckpoint,
  deleteVersion,
  getChanges,
  listCheckpoints,
  listVersions,
  parseEditingError,
  restoreCheckpoint,
  restoreVersion,
} from '@/api/editing'
import { useEditingStore } from '@/stores/editing'
import type { EditingChangeRecord, EditingVersionEntry } from '@/types/editing'

export const useVersionStore = defineStore('versions', () => {
  const editing = useEditingStore()
  const versions = ref<EditingVersionEntry[]>([])
  const checkpoints = ref<EditingVersionEntry[]>([])
  const changes = ref<EditingChangeRecord[]>([])
  const busy = ref(false)
  const error = ref('')

  function fail(raw: unknown): false {
    const parsed = parseEditingError(raw)
    error.value = editing.handleWriteError(raw) || parsed.message
    return false
  }

  async function loadUnlocked(): Promise<void> {
    versions.value = await listVersions(editing.projectId)
    checkpoints.value = await listCheckpoints(editing.projectId)
  }

  async function load(): Promise<void> {
    if (!editing.projectId || busy.value) return
    busy.value = true
    error.value = ''
    try {
      await loadUnlocked()
    } catch (raw) {
      fail(raw)
    } finally {
      busy.value = false
    }
  }

  async function addVersion(name: string, description?: string): Promise<boolean> {
    if (!editing.projectId || busy.value) return false
    busy.value = true
    error.value = ''
    try {
      await createVersion(editing.projectId, {
        name,
        description: description ?? null,
      })
      await loadUnlocked()
      return true
    } catch (raw) {
      return fail(raw)
    } finally {
      busy.value = false
    }
  }

  async function restore(versionId: string): Promise<boolean> {
    if (!editing.projectId || busy.value) return false
    busy.value = true
    error.value = ''
    try {
      const result = await restoreVersion(editing.projectId, versionId)
      await editing.reload()
      await loadUnlocked()
      return result.revision > 0
    } catch (raw) {
      return fail(raw)
    } finally {
      busy.value = false
    }
  }

  async function remove(versionId: string): Promise<boolean> {
    if (!editing.projectId || busy.value) return false
    busy.value = true
    error.value = ''
    try {
      await deleteVersion(editing.projectId, versionId)
      await loadUnlocked()
      return true
    } catch (raw) {
      return fail(raw)
    } finally {
      busy.value = false
    }
  }

  async function addCheckpoint(name?: string): Promise<boolean> {
    if (!editing.projectId || busy.value) return false
    busy.value = true
    error.value = ''
    try {
      await createCheckpoint(editing.projectId, {
        name: name ?? null,
        session_id: editing.clientId,
      })
      await loadUnlocked()
      return true
    } catch (raw) {
      return fail(raw)
    } finally {
      busy.value = false
    }
  }

  async function restoreFromCheckpoint(checkpointId: string): Promise<boolean> {
    if (!editing.projectId || busy.value) return false
    busy.value = true
    error.value = ''
    try {
      await restoreCheckpoint(editing.projectId, checkpointId)
      await editing.reload()
      await loadUnlocked()
      return true
    } catch (raw) {
      return fail(raw)
    } finally {
      busy.value = false
    }
  }

  async function removeCheckpoint(checkpointId: string): Promise<boolean> {
    if (!editing.projectId || busy.value) return false
    busy.value = true
    error.value = ''
    try {
      await deleteCheckpoint(editing.projectId, checkpointId)
      await loadUnlocked()
      return true
    } catch (raw) {
      return fail(raw)
    } finally {
      busy.value = false
    }
  }

  async function loadChanges(sinceRevision?: number): Promise<void> {
    if (!editing.projectId) return
    const since =
      sinceRevision ?? Math.max(0, (editing.project?.revision ?? 1) - 20)
    try {
      const result = await getChanges(editing.projectId, since, 100)
      changes.value = result.changes
      error.value = ''
    } catch (raw) {
      const parsed = parseEditingError(raw)
      if (parsed.code === 'EDITING_CHANGE_FEED_GAP') {
        try {
          await editing.reload()
          const fresh = await getChanges(editing.projectId, 0, 100)
          changes.value = fresh.changes
          error.value = '变更流出现断档，已重新加载工程与最近变更。'
          return
        } catch (retry) {
          fail(retry)
          return
        }
      }
      fail(raw)
    }
  }

  return {
    versions,
    checkpoints,
    changes,
    busy,
    error,
    load,
    addVersion,
    restore,
    remove,
    addCheckpoint,
    restoreFromCheckpoint,
    removeCheckpoint,
    loadChanges,
  }
})