import { computed, ref } from 'vue'
import { defineStore } from 'pinia'

import {
  cancelDirectorArtifact,
  confirmDirectorArtifact,
  createDirectorSession,
  getDirectorArtifact,
  getEditingAgentCapabilities,
  listDirectorMessages,
  sendDirectorMessage,
} from '@/api/directorConversation'
import { extractErrorMessage } from '@/api/client'
import { useEditingStore } from '@/stores/editing'
import type {
  DirectorArtifact,
  DirectorCapabilities,
  DirectorMessage,
  DirectorMessageMode,
  DirectorSelection,
  DirectorSession,
} from '@/types/directorConversation'

function newClientMessageId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `director-${Date.now()}-${Math.random().toString(16).slice(2)}`
}

export const useDirectorConversationStore = defineStore(
  'directorConversation',
  () => {
    const editing = useEditingStore()
    const session = ref<DirectorSession | null>(null)
    const messages = ref<DirectorMessage[]>([])
    const artifacts = ref<Record<string, DirectorArtifact>>({})
    const capabilities = ref<DirectorCapabilities | null>(null)
    const loading = ref(false)
    const sending = ref(false)
    const error = ref('')
    let loadedProjectId = ''

    const sessionReady = computed(() => Boolean(session.value?.id))
    const pendingArtifacts = computed(() =>
      Object.values(artifacts.value).filter((artifact) =>
        ['draft', 'awaiting_confirm', 'awaiting_apply', 'applying'].includes(
          artifact.status,
        ),
      ),
    )
    const bindingReady = computed(() => session.value?.binding_ready ?? false)

    function rememberArtifact(artifact: DirectorArtifact): void {
      artifacts.value = { ...artifacts.value, [artifact.id]: artifact }
    }

    function selectionPayload(): DirectorSelection | null {
      const items = editing.selectedItems
      if (!items.length) return null
      const start = Math.min(...items.map((item) => item.timeline_start_ms))
      const end = Math.max(...items.map((item) => item.timeline_end_ms))
      return {
        item_ids: items.map((item) => item.id),
        storyboard_shot_ids: items
          .map((item) => item.shot_id)
          .filter((id): id is string => Boolean(id)),
        time_range_ms: end > start ? [start, end] : null,
        act_id: null,
        description: items
          .map((item) => item.name)
          .filter((name): name is string => Boolean(name))
          .join('、'),
      }
    }

    async function loadArtifacts(ids: string[]): Promise<void> {
      const projectId = editing.projectId
      if (!projectId) return
      const unique = Array.from(new Set(ids)).filter(
        (id) => !artifacts.value[id],
      )
      const loaded = await Promise.all(
        unique.map((id) =>
          getDirectorArtifact(projectId, id).catch(() => null),
        ),
      )
      const next = { ...artifacts.value }
      for (const artifact of loaded) {
        if (artifact) next[artifact.id] = artifact
      }
      artifacts.value = next
    }

    async function loadMessages(): Promise<void> {
      const projectId = editing.projectId
      const current = session.value
      if (!projectId || !current) return
      messages.value = await listDirectorMessages(projectId, current.id)
      const ids = messages.value.flatMap((message) => message.artifact_ids)
      await loadArtifacts(ids)
    }

    async function ensureSession(): Promise<void> {
      const projectId = editing.projectId
      if (!projectId) return
      if (
        loadedProjectId === projectId &&
        session.value &&
        session.value.project_id === projectId
      ) {
        return
      }
      loading.value = true
      error.value = ''
      try {
        session.value = await createDirectorSession(projectId)
        loadedProjectId = projectId
        capabilities.value = await getEditingAgentCapabilities(projectId).catch(
          () => null,
        )
        await loadMessages()
      } catch (raw) {
        error.value = extractErrorMessage(raw)
        session.value = null
      } finally {
        loading.value = false
      }
    }

    async function send(
      text: string,
      mode: DirectorMessageMode = 'auto',
    ): Promise<boolean> {
      const projectId = editing.projectId
      const current = session.value
      const content = text.trim()
      if (!projectId || !current || !content || sending.value) return false

      sending.value = true
      error.value = ''
      const clientMessageId = newClientMessageId()
      const optimistic: DirectorMessage = {
        id: `local-${clientMessageId}`,
        session_id: current.id,
        role: 'user',
        text: content,
        artifact_ids: [],
        created_at: null,
      }
      messages.value = [...messages.value, optimistic]
      try {
        const turn = await sendDirectorMessage(projectId, current.id, {
          text: content,
          selection: selectionPayload(),
          mode,
          client_message_id: clientMessageId,
        })
        for (const artifact of turn.artifacts) rememberArtifact(artifact)
        messages.value = [
          ...messages.value.filter(
            (message) => message.id !== optimistic.id,
          ),
          {
            ...optimistic,
            id: `local-confirmed-${clientMessageId}`,
          },
          turn.message,
        ]
        if (turn.needs_clarification) {
          error.value = ''
        }
        return true
      } catch (raw) {
        error.value = extractErrorMessage(raw)
        messages.value = messages.value.filter(
          (message) => message.id !== optimistic.id,
        )
        return false
      } finally {
        sending.value = false
      }
    }

    async function confirmArtifact(id: string): Promise<boolean> {
      const projectId = editing.projectId
      if (!projectId) return false
      error.value = ''
      try {
        const artifact = await confirmDirectorArtifact(projectId, id)
        rememberArtifact(artifact)
        await editing.reload()
        return true
      } catch (raw) {
        error.value = extractErrorMessage(raw)
        return false
      }
    }

    async function cancelArtifact(id: string): Promise<boolean> {
      const projectId = editing.projectId
      if (!projectId) return false
      error.value = ''
      try {
        const artifact = await cancelDirectorArtifact(projectId, id)
        rememberArtifact(artifact)
        return true
      } catch (raw) {
        error.value = extractErrorMessage(raw)
        return false
      }
    }

    function reset(): void {
      session.value = null
      messages.value = []
      artifacts.value = {}
      capabilities.value = null
      loading.value = false
      sending.value = false
      error.value = ''
      loadedProjectId = ''
    }

    return {
      session,
      messages,
      artifacts,
      capabilities,
      loading,
      sending,
      error,
      sessionReady,
      pendingArtifacts,
      bindingReady,
      ensureSession,
      loadMessages,
      send,
      confirmArtifact,
      cancelArtifact,
      reset,
    }
  },
)