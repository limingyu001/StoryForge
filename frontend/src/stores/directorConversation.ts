import { computed, ref } from 'vue'
import { defineStore } from 'pinia'

import {
  cancelDirectorArtifact,
  confirmDirectorArtifact,
  createDirectorSession,
  getDirectorArtifact,
  getDirectorSession,
  getDirectorTurnProgress,
  getEditingAgentCapabilities,
  listDirectorMessages,
  regenerateDirectorBrief,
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
    const progressText = ref('')
    const progressElapsedMs = ref(0)
    let progressTimer: number | null = null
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

    function isTimeoutError(raw: unknown): boolean {
      const value = raw as { code?: string; message?: string }
      return (
        value?.code === 'ECONNABORTED' ||
        /timeout/i.test(value?.message || '')
      )
    }

    function stopProgressPolling(): void {
      if (progressTimer !== null) {
        window.clearInterval(progressTimer)
        progressTimer = null
      }
    }

    function resetProgress(): void {
      stopProgressPolling()
      progressText.value = ''
      progressElapsedMs.value = 0
    }

    async function pollProgress(
      projectId: string,
      sessionId: string,
      clientMessageId: string,
    ) {
      try {
        const progress = await getDirectorTurnProgress(
          projectId,
          sessionId,
          clientMessageId,
        )
        if (progress.stage !== 'idle') {
          progressText.value = progress.message
          progressElapsedMs.value = progress.elapsed_ms
        }
        if (progress.done && progress.stage !== 'idle') {
          stopProgressPolling()
        }
        return progress
      } catch {
        return null
      }
    }

    function startProgressPolling(
      projectId: string,
      sessionId: string,
      clientMessageId: string,
    ): void {
      stopProgressPolling()
      void pollProgress(projectId, sessionId, clientMessageId)
      progressTimer = window.setInterval(() => {
        void pollProgress(projectId, sessionId, clientMessageId)
      }, 1200)
    }

    async function waitForTurnCompletion(
      projectId: string,
      sessionId: string,
      clientMessageId: string,
    ): Promise<boolean> {
      const deadline = Date.now() + 10 * 60 * 1000
      let idlePolls = 0
      while (Date.now() < deadline) {
        const progress = await pollProgress(
          projectId,
          sessionId,
          clientMessageId,
        )
        if (progress && progress.stage === 'idle') {
          idlePolls += 1
          if (idlePolls >= 15) return false
        } else {
          idlePolls = 0
        }
        if (progress?.done && progress.stage !== 'idle') {
          if (progress.error) {
            error.value = progress.error
            return false
          }
          return true
        }
        await new Promise((resolve) => window.setTimeout(resolve, 2000))
      }
      return false
    }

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

    async function refreshSession(): Promise<void> {
      const projectId = editing.projectId
      const current = session.value
      if (!projectId || !current) return
      try {
        session.value = await getDirectorSession(projectId, current.id)
      } catch {
        // The artifact status is still authoritative locally.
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
      startProgressPolling(projectId, current.id, clientMessageId)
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
        if (
          turn.artifacts.some((artifact) => artifact.status === 'applied')
        ) {
          // Auto-apply happens inside the chat request; refresh the workbench
          // timeline and the session's binding state without a page reload.
          await editing.reload()
          await refreshSession()
        }
        return true
      } catch (raw) {
        if (isTimeoutError(raw)) {
          // The backend turn may still be running; keep polling progress and
          // reconcile from the server instead of dropping a completed turn.
          error.value = '请求超时，后台可能仍在处理，正在等待结果…'
          const reconciled = await waitForTurnCompletion(
            projectId,
            current.id,
            clientMessageId,
          )
          if (reconciled) {
            await loadMessages()
            await editing.reload()
            await refreshSession()
            error.value = ''
            return true
          }
          if (!error.value) error.value = extractErrorMessage(raw)
        } else {
          error.value = extractErrorMessage(raw)
        }
        messages.value = messages.value.filter(
          (message) => message.id !== optimistic.id,
        )
        return false
      } finally {
        sending.value = false
        resetProgress()
      }
    }

    async function regenerateBrief(_id: string, notes = ''): Promise<boolean> {
      const projectId = editing.projectId
      const current = session.value
      if (!projectId || !current || sending.value) return false
      sending.value = true
      error.value = ''
      try {
        const turn = await regenerateDirectorBrief(projectId, current.id, {
          notes,
        })
        for (const artifact of turn.artifacts) rememberArtifact(artifact)
        messages.value = [...messages.value, turn.message]
        await loadMessages()
        await editing.reload()
        await refreshSession()
        return true
      } catch (raw) {
        error.value = extractErrorMessage(raw)
        return false
      } finally {
        sending.value = false
      }
    }

    const confirming = ref<Record<string, boolean>>({})

    function isConfirming(id: string): boolean {
      return Boolean(confirming.value[id])
    }

    async function confirmArtifact(id: string): Promise<boolean> {
      const projectId = editing.projectId
      const current = session.value
      if (!projectId || !current || confirming.value[id] || sending.value) {
        return false
      }
      const isBrief = artifacts.value[id]?.kind === 'storyline_brief'
      confirming.value = { ...confirming.value, [id]: true }
      sending.value = true
      error.value = ''
      if (isBrief) {
        startProgressPolling(projectId, current.id, `brief:${id}`)
      }
      try {
        const artifact = await confirmDirectorArtifact(projectId, id)
        rememberArtifact(artifact)
        // Confirming a brief creates a new EditProposal message/artifact.
        await loadMessages()
        await editing.reload()
        await refreshSession()
        return true
      } catch (raw) {
        error.value = extractErrorMessage(raw)
        return false
      } finally {
        if (isBrief) resetProgress()
        sending.value = false
        const next = { ...confirming.value }
        delete next[id]
        confirming.value = next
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
      resetProgress()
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
      progressText,
      progressElapsedMs,
      sessionReady,
      pendingArtifacts,
      bindingReady,
      ensureSession,
      loadMessages,
      send,
      confirmArtifact,
      cancelArtifact,
      regenerateBrief,
      isConfirming,
      reset,
    }
  },
)