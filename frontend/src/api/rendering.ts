import { apiClient, API_BASE_URL } from '@/api/client'
import type { RenderJob, RenderListResponse } from '@/types/editing'

function base(projectId: string): string {
  return `/projects/${encodeURIComponent(projectId)}/editing/renders`
}

export async function startRender(projectId: string): Promise<RenderJob> {
  const { data } = await apiClient.post<RenderJob>(base(projectId))
  return data
}

export async function listRenders(projectId: string): Promise<RenderJob[]> {
  const { data } = await apiClient.get<RenderListResponse>(base(projectId))
  return data.jobs
}

export async function getRender(projectId: string, jobId: string): Promise<RenderJob> {
  const { data } = await apiClient.get<RenderJob>(
    `${base(projectId)}/${encodeURIComponent(jobId)}`,
  )
  return data
}

export function renderFileUrl(projectId: string, jobId: string): string {
  return `${API_BASE_URL}${base(projectId)}/${encodeURIComponent(jobId)}/file`
}