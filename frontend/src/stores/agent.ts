import { computed, ref } from 'vue'
import { defineStore } from 'pinia'

import {
  answerAgentTurn,
  cancelAgentTurn,
  createAgentSession,
  discardAgentDraft,
  getAgentArtifact,
  getAgentEvents,
  getAgentTurn,
  getDraftProject,
  getDraftTimeline,
  sendAgentMessage,
} from '@/api/agent'
import { extractErrorMessage } from '@/api/client'
import type {
  AgentArtifact,
  AgentDraftTimeline,
  AgentEvent,
  AgentSession,
  AgentStoryboardBeat,
  AgentTurn,
} from '@/types/agent'
import type { EditingProject } from '@/types/editing'

export interface AgentChatMessage {
  id: string
  role: 'user' | 'assistant' | 'system'
  text: string
  at: string
}

const TERMINAL = new Set([
  'completed',
  'partial',
  'failed',
  'cancelled',
  'blocked',
  'awaiting_user',
])

function nowIso(): string {
  return new Date().toISOString()
}

export const useAgentStore = defineStore('agent', () => {
  const projectId = ref<string | null>(null)
  const session = ref<AgentSession | null>(null)
  const turn = ref<AgentTurn | null>(null)
  const events = ref<AgentEvent[]>([])
  const draftTimeline = ref<AgentDraftTimeline | null>(null)
  const draftProject = ref<EditingProject | null>(null)
  const draftRevision = ref<number | null>(null)
  const artifact = ref<AgentArtifact | null>(null)
  const storyboardBeats = ref<AgentStoryboardBeat[]>([])
  const chat = ref<AgentChatMessage[]>([])
  const busy = ref(false)
  const starting = ref(false)
  const error = ref<string | null>(null)
  const lastSeq = ref(0)
  let pollTimer: number | null = null

  const status = computed(() => turn.value?.status ?? 'idle')
  const running = computed(() =>
    ['queued', 'running', 'cancelling'].includes(status.value),
  )
  const draftId = computed(() => {
    // A completed/cancelled/failed turn has already released its draft.
    if (['completed', 'cancelled', 'failed'].includes(status.value)) return null
    return turn.value?.draft_id ?? session.value?.active_draft_id ?? null
  })
  const pendingQuestion = computed(() => {
    const value = turn.value?.result?.question
    return value && typeof value === 'object'
      ? (value as Record<string, unknown>)
      : null
  })

  function reset(): void {
    stopPolling()
    projectId.value = null
    session.value = null
    turn.value = null
    events.value = []
    draftTimeline.value = null
    draftProject.value = null
    draftRevision.value = null
    artifact.value = null
    storyboardBeats.value = []
    chat.value = []
    busy.value = false
    starting.value = false
    error.value = null
    lastSeq.value = 0
  }

  async function ensureSession(id: string): Promise<AgentSession> {
    if (session.value && projectId.value === id) return session.value
    if (projectId.value !== null && projectId.value !== id) reset()
    projectId.value = id
    const created = await createAgentSession(id)
    session.value = created
    return created
  }

  async function send(id: string, text: string, context?: {
    itemIds?: string[]
    playheadMs?: number
  }): Promise<void> {
    const content = text.trim()
    if (!content || busy.value || starting.value) return
    error.value = null
    starting.value = true
    chat.value.push({
      id: `u-${Date.now()}`,
      role: 'user',
      text: content,
      at: nowIso(),
    })
    try {
      const current = await ensureSession(id)
      const answering = turn.value?.status === 'awaiting_user'
      const accepted = answering
        ? await answerAgentTurn(id, turn.value!.turn_id, content)
        : await sendAgentMessage(id, current.session_id, {
            text: content,
            client_message_id: `web-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
            selection: context?.itemIds?.length
              ? { item_ids: context.itemIds, asset_ids: [] }
              : null,
            playhead_ms: context?.playheadMs ?? null,
          })
      events.value = []
      lastSeq.value = 0
      draftTimeline.value = null
      draftProject.value = null
      draftRevision.value = null
      artifact.value = null
      storyboardBeats.value = []
      await pollTurn(id, accepted.turn_id)
    } catch (reason) {
      error.value = extractErrorMessage(reason)
      starting.value = false
      busy.value = false
    }
  }

  function stopPolling(): void {
    if (pollTimer !== null) {
      window.clearTimeout(pollTimer)
      pollTimer = null
    }
  }

  function schedule(id: string, turnId: string): void {
    stopPolling()
    pollTimer = window.setTimeout(() => {
      pollTimer = null
      void pollTurn(id, turnId)
    }, 700)
  }

  async function pollTurn(id: string, turnId: string): Promise<void> {
    starting.value = false
    busy.value = true
    try {
      const [nextTurn, eventPage] = await Promise.all([
        getAgentTurn(id, turnId),
        getAgentEvents(id, turnId, lastSeq.value),
      ])
      turn.value = nextTurn
      if (eventPage.events.length) {
        events.value = [...events.value, ...eventPage.events].slice(-300)
        lastSeq.value = eventPage.events[eventPage.events.length - 1].seq
      }
      await syncDraft(id, nextTurn, eventPage.events)
      const artifactId = findArtifactId(eventPage.events)
      if (artifactId) await loadArtifact(id, artifactId)
      if (TERMINAL.has(nextTurn.status)) {
        busy.value = false
        stopPolling()
        if (nextTurn.status === 'awaiting_user') {
          const question = extractQuestion(nextTurn)
          if (question) {
            chat.value.push({
              id: `q-${Date.now()}`,
              role: 'system',
              text: question,
              at: nowIso(),
            })
          }
        } else if (nextTurn.status === 'completed') {
          const previewOnly = nextTurn.result.stage === 'storyboard_preview'
          const summary = previewOnly
            ? '已产出 storyboard 预览，尚未开始剪辑。需要执行时再告诉我。'
            : typeof nextTurn.result.human_summary === 'string'
              ? nextTurn.result.human_summary
              : '剪辑完成，已提交正式文档。'
          chat.value.push({
            id: `a-${Date.now()}`,
            role: 'assistant',
            text: summary,
            at: nowIso(),
          })
        } else if (nextTurn.status === 'partial' || nextTurn.status === 'blocked') {
          const summary =
            typeof nextTurn.result.human_summary === 'string'
              ? nextTurn.result.human_summary
              : nextTurn.error_message || '阶段没有通过校验，草稿未提交。'
          chat.value.push({
            id: `a-${Date.now()}`,
            role: 'assistant',
            text: summary,
            at: nowIso(),
          })
        }
        if (
          !['partial', 'blocked', 'awaiting_user'].includes(nextTurn.status)
        ) {
          draftTimeline.value = null
          draftProject.value = null
          draftRevision.value = null
          if (session.value) session.value.active_draft_id = null
        }
        return
      }
      schedule(id, turnId)
    } catch (reason) {
      error.value = extractErrorMessage(reason)
      busy.value = false
      schedule(id, turnId)
    }
  }

  async function syncDraft(
    id: string,
    nextTurn: AgentTurn,
    newEvents: AgentEvent[],
  ): Promise<void> {
    const touched = newEvents.some(
      (event) =>
        event.event === 'draft.updated' ||
        event.event === 'draft.diff' ||
        event.event === 'editor.stage.started',
    )
    const currentDraft = nextTurn.draft_id
    if (!currentDraft) {
      draftTimeline.value = null
      draftProject.value = null
      draftRevision.value = null
      return
    }
    if (!touched && draftTimeline.value && draftProject.value) return
    const [timelineResult, projectResult] = await Promise.allSettled([
      getDraftTimeline(id, currentDraft),
      getDraftProject(id, currentDraft),
    ])
    if (timelineResult.status === 'fulfilled') {
      draftTimeline.value = timelineResult.value
      draftRevision.value = timelineResult.value.draft_revision
    } else {
      draftTimeline.value = null
    }
    if (projectResult.status === 'fulfilled') {
      draftProject.value = projectResult.value
    } else {
      // A committed turn discards its draft; the formal timeline takes over.
      draftProject.value = null
    }
  }

  async function loadArtifact(id: string, artifactId: string): Promise<void> {
    try {
      artifact.value = await getAgentArtifact(id, artifactId)
      const payload = artifact.value.payload as {
        storyboard?: { beats?: AgentStoryboardBeat[] }
      }
      const beats = payload?.storyboard?.beats
      storyboardBeats.value = Array.isArray(beats) ? beats : []
    } catch {
      artifact.value = null
    }
  }

  function findArtifactId(newEvents: AgentEvent[]): string | null {
    for (let index = newEvents.length - 1; index >= 0; index -= 1) {
      const payload = newEvents[index].payload
      if (typeof payload.artifact_id === 'string' && payload.artifact_id) {
        return payload.artifact_id
      }
    }
    return null
  }

  function extractQuestion(nextTurn: AgentTurn): string {
    const question = nextTurn.result?.question
    if (question && typeof question === 'object') {
      const text = (question as Record<string, unknown>).text
      if (typeof text === 'string' && text) return text
    }
    return ''
  }

  async function cancel(id: string): Promise<void> {
    if (!turn.value) return
    error.value = null
    try {
      const updated = await cancelAgentTurn(id, turn.value.turn_id)
      turn.value = updated
      if (TERMINAL.has(updated.status)) {
        stopPolling()
        busy.value = false
        return
      }
      busy.value = true
      schedule(id, updated.turn_id)
    } catch (reason) {
      error.value = extractErrorMessage(reason)
    }
  }

  async function discardDraft(id: string): Promise<void> {
    const current = draftId.value
    if (!current) return
    try {
      await discardAgentDraft(id, current)
      draftTimeline.value = null
      draftProject.value = null
      draftRevision.value = null
      if (session.value) session.value.active_draft_id = null
      chat.value.push({
        id: `s-${Date.now()}`,
        role: 'system',
        text: '草稿已丢弃，正式文档未变。',
        at: nowIso(),
      })
    } catch (reason) {
      error.value = extractErrorMessage(reason)
    }
  }

  return {
    projectId,
    session,
    turn,
    events,
    draftTimeline,
    draftProject,
    draftRevision,
    artifact,
    storyboardBeats,
    chat,
    busy,
    starting,
    error,
    status,
    running,
    draftId,
    pendingQuestion,
    reset,
    ensureSession,
    send,
    pollTurn,
    cancel,
    discardDraft,
  }
})