import axios from 'axios'

import { apiClient, extractErrorMessage } from '@/api/client'
import type {
  AddClipPayload,
  EditingMutationResponse,
  EditingProject,
  SplitClipPayload,
  UpdateClipPayload,
} from '@/types/editing'

export interface ParsedEditingError {
  code: string | null
  message: string
  currentRevision: number | null
  expectedRevision: number | null
  issues: string[]
}

export async function getEditingProject(projectId: string): Promise<EditingProject> {
  const { data } = await apiClient.get<EditingProject>(
    `/projects/${encodeURIComponent(projectId)}/editing`,
  )
  return data
}

export async function addClip(
  projectId: string,
  sequenceId: string,
  payload: AddClipPayload,
): Promise<EditingMutationResponse> {
  const { data } = await apiClient.post<EditingMutationResponse>(
    `/projects/${encodeURIComponent(projectId)}/editing/sequences/${encodeURIComponent(sequenceId)}/items`,
    payload,
  )
  return data
}

export async function updateClip(
  projectId: string,
  sequenceId: string,
  itemId: string,
  payload: UpdateClipPayload,
): Promise<EditingMutationResponse> {
  const { data } = await apiClient.patch<EditingMutationResponse>(
    `/projects/${encodeURIComponent(projectId)}/editing/sequences/${encodeURIComponent(sequenceId)}/items/${encodeURIComponent(itemId)}`,
    payload,
  )
  return data
}

export async function splitClip(
  projectId: string,
  sequenceId: string,
  itemId: string,
  payload: SplitClipPayload,
): Promise<EditingMutationResponse> {
  const { data } = await apiClient.post<EditingMutationResponse>(
    `/projects/${encodeURIComponent(projectId)}/editing/sequences/${encodeURIComponent(sequenceId)}/items/${encodeURIComponent(itemId)}/split`,
    payload,
  )
  return data
}

export async function deleteClip(
  projectId: string,
  sequenceId: string,
  itemId: string,
  expectedRevision: number,
  idempotencyKey?: string,
): Promise<EditingMutationResponse> {
  const { data } = await apiClient.delete<EditingMutationResponse>(
    `/projects/${encodeURIComponent(projectId)}/editing/sequences/${encodeURIComponent(sequenceId)}/items/${encodeURIComponent(itemId)}`,
    {
      params: {
        expected_revision: expectedRevision,
        idempotency_key: idempotencyKey ?? undefined,
      },
    },
  )
  return data
}

export function parseEditingError(error: unknown): ParsedEditingError {
  if (axios.isAxiosError(error)) {
    const detail = error.response?.data?.detail
    if (detail && typeof detail === 'object' && !Array.isArray(detail)) {
      const record = detail as Record<string, unknown>
      const issues = Array.isArray(record.issues)
        ? record.issues.filter((issue): issue is string => typeof issue === 'string')
        : []
      return {
        code: typeof record.code === 'string' ? record.code : null,
        message:
          typeof record.message === 'string' && record.message
            ? record.message
            : extractErrorMessage(error),
        currentRevision:
          typeof record.current_revision === 'number'
            ? record.current_revision
            : null,
        expectedRevision:
          typeof record.expected_revision === 'number'
            ? record.expected_revision
            : null,
        issues,
      }
    }
  }

  return {
    code: null,
    message: extractErrorMessage(error),
    currentRevision: null,
    expectedRevision: null,
    issues: [],
  }
}