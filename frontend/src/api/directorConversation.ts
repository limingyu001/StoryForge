import { apiClient } from '@/api/client'
import type {
  DirectorArtifact,
  DirectorCapabilities,
  DirectorMessage,
  DirectorMessageMode,
  DirectorSelection,
  DirectorSession,
  DirectorTurn,
  DirectorTurnProgress,
} from '@/types/directorConversation'

function base(projectId: string): string {
  return `/projects/${encodeURIComponent(projectId)}/director`
}

export async function createDirectorSession(
  projectId: string,
  planJobId?: string,
): Promise<DirectorSession> {
  const { data } = await apiClient.post<DirectorSession>(
    `${base(projectId)}/sessions`,
    planJobId ? { plan_job_id: planJobId } : {},
  )
  return data
}

export async function getDirectorSession(
  projectId: string,
  sessionId: string,
): Promise<DirectorSession> {
  const { data } = await apiClient.get<DirectorSession>(
    `${base(projectId)}/sessions/${encodeURIComponent(sessionId)}`,
  )
  return data
}

export async function listDirectorMessages(
  projectId: string,
  sessionId: string,
): Promise<DirectorMessage[]> {
  const { data } = await apiClient.get<DirectorMessage[]>(
    `${base(projectId)}/sessions/${encodeURIComponent(sessionId)}/messages`,
  )
  return data
}

export async function sendDirectorMessage(
  projectId: string,
  sessionId: string,
  payload: {
    text: string
    selection?: DirectorSelection | null
    mode?: DirectorMessageMode
    client_message_id?: string
  },
): Promise<DirectorTurn> {
  const { data } = await apiClient.post<DirectorTurn>(
    `${base(projectId)}/sessions/${encodeURIComponent(sessionId)}/messages`,
    payload,
    { timeout: 300_000 },
  )
  return data
}

export async function getDirectorTurnProgress(
  projectId: string,
  sessionId: string,
  clientMessageId?: string,
): Promise<DirectorTurnProgress> {
  const { data } = await apiClient.get<DirectorTurnProgress>(
    `${base(projectId)}/sessions/${encodeURIComponent(sessionId)}/progress`,
    {
      params: clientMessageId
        ? { client_message_id: clientMessageId }
        : undefined,
      timeout: 5_000,
    },
  )
  return data
}

export async function getDirectorArtifact(
  projectId: string,
  artifactId: string,
): Promise<DirectorArtifact> {
  const { data } = await apiClient.get<DirectorArtifact>(
    `${base(projectId)}/artifacts/${encodeURIComponent(artifactId)}`,
  )
  return data
}

export async function regenerateDirectorBrief(
  projectId: string,
  sessionId: string,
  payload: { notes?: string; client_message_id?: string } = {},
): Promise<DirectorTurn> {
  const { data } = await apiClient.post<DirectorTurn>(
    `${base(projectId)}/sessions/${encodeURIComponent(sessionId)}/brief/regenerate`,
    payload,
    { timeout: 120_000 },
  )
  return data
}

export async function confirmDirectorArtifact(
  projectId: string,
  artifactId: string,
  expectedEditingRevision?: number,
): Promise<DirectorArtifact> {
  const { data } = await apiClient.post<DirectorArtifact>(
    `${base(projectId)}/artifacts/${encodeURIComponent(artifactId)}/confirm`,
    expectedEditingRevision === undefined
      ? {}
      : { expected_editing_revision: expectedEditingRevision },
    { timeout: 600_000 },
  )
  return data
}

export async function cancelDirectorArtifact(
  projectId: string,
  artifactId: string,
): Promise<DirectorArtifact> {
  const { data } = await apiClient.post<DirectorArtifact>(
    `${base(projectId)}/artifacts/${encodeURIComponent(artifactId)}/cancel`,
    {},
  )
  return data
}

export async function getEditingAgentCapabilities(
  projectId: string,
): Promise<DirectorCapabilities> {
  const { data } = await apiClient.get<DirectorCapabilities>(
    `/projects/${encodeURIComponent(projectId)}/editing/agent/capabilities`,
  )
  return data
}