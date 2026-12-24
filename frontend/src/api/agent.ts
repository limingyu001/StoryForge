import { apiClient } from '@/api/client'
import type {
  AgentArtifact,
  AgentDraftTimeline,
  AgentEventsResponse,
  AgentKeepDraftResult,
  AgentMessagePayload,
  AgentSession,
  AgentTurn,
  AgentTurnAccepted,
} from '@/types/agent'
import type { EditingProject } from '@/types/editing'

function base(projectId: string): string {
  return `/projects/${projectId}/agent`
}

export async function createAgentSession(projectId: string): Promise<AgentSession> {
  const { data } = await apiClient.post<AgentSession>(`${base(projectId)}/sessions`)
  return data
}

export async function sendAgentMessage(
  projectId: string,
  sessionId: string,
  payload: AgentMessagePayload,
): Promise<AgentTurnAccepted> {
  const { data } = await apiClient.post<AgentTurnAccepted>(
    `${base(projectId)}/sessions/${sessionId}/messages`,
    payload,
  )
  return data
}

export async function getAgentTurn(projectId: string, turnId: string): Promise<AgentTurn> {
  const { data } = await apiClient.get<AgentTurn>(`${base(projectId)}/turns/${turnId}`)
  return data
}

export async function getAgentEvents(
  projectId: string,
  turnId: string,
  sinceSeq = 0,
): Promise<AgentEventsResponse> {
  const { data } = await apiClient.get<AgentEventsResponse>(
    `${base(projectId)}/turns/${turnId}/events`,
    { params: { since_seq: sinceSeq, limit: 500 } },
  )
  return data
}

export async function cancelAgentTurn(projectId: string, turnId: string): Promise<AgentTurn> {
  const { data } = await apiClient.post<AgentTurn>(`${base(projectId)}/turns/${turnId}/cancel`)
  return data
}

export async function answerAgentTurn(
  projectId: string,
  turnId: string,
  answer: string,
): Promise<AgentTurnAccepted> {
  const { data } = await apiClient.post<AgentTurnAccepted>(
    `${base(projectId)}/turns/${turnId}/answers`,
    { answer },
  )
  return data
}

export async function getAgentArtifact(
  projectId: string,
  artifactId: string,
): Promise<AgentArtifact> {
  const { data } = await apiClient.get<AgentArtifact>(
    `${base(projectId)}/artifacts/${artifactId}`,
  )
  return data
}

export async function getDraftTimeline(
  projectId: string,
  draftId: string,
): Promise<AgentDraftTimeline> {
  const { data } = await apiClient.get<AgentDraftTimeline>(
    `${base(projectId)}/drafts/${draftId}/timeline`,
    { params: { page_size: 200 } },
  )
  return data
}

export async function getDraftProject(
  projectId: string,
  draftId: string,
): Promise<EditingProject> {
  const { data } = await apiClient.get<EditingProject>(
    `${base(projectId)}/drafts/${draftId}/project`,
  )
  return data
}

export async function discardAgentDraft(projectId: string, draftId: string): Promise<void> {
  await apiClient.post(`${base(projectId)}/drafts/${draftId}/discard`)
}

export async function keepAgentDraft(
  projectId: string,
  draftId: string,
): Promise<AgentKeepDraftResult> {
  const { data } = await apiClient.post<AgentKeepDraftResult>(
    `${base(projectId)}/drafts/${draftId}/keep`,
  )
  return data
}