import { apiClient, API_BASE_URL } from '@/api/client'
import type {
  RenderCreatePayload,
  RenderJob,
  RenderListResponse,
} from '@/types/editing'

function base(projectId: string): string {
  return `/projects/${encodeURIComponent(projectId)}/editing/renders`
}

export async function startRender(
  projectId: string,
  payload?: RenderCreatePayload,
): Promise<RenderJob> {
  const { data } = await apiClient.post<RenderJob>(
    base(projectId),
    payload ?? {},
    { timeout: 30_000 },
  )
  return data
}

export async function uploadCoverImage(
  projectId: string,
  file: File,
): Promise<string> {
  const form = new FormData()
  form.append('file', file)
  const { data } = await apiClient.post<{ cover_id: string }>(
    `${base(projectId)}/covers`,
    form,
    { headers: { 'Content-Type': 'multipart/form-data' }, timeout: 120_000 },
  )
  return data.cover_id
}

export async function previewCoverFrame(
  projectId: string,
  timeMs: number,
  width?: number,
  height?: number,
): Promise<Blob> {
  const { data } = await apiClient.post<Blob>(
    `${base(projectId)}/cover-preview`,
    {
      time_ms: Math.max(0, Math.round(timeMs)),
      ...(width && height ? { width, height } : {}),
    },
    { responseType: 'blob', timeout: 120_000 },
  )
  return data
}

export function uploadedCoverUrl(projectId: string, coverId: string): string {
  return `${API_BASE_URL}${base(projectId)}/covers/${encodeURIComponent(coverId)}/file`
}

export function renderCoverUrl(projectId: string, jobId: string): string {
  return `${API_BASE_URL}${base(projectId)}/${encodeURIComponent(jobId)}/cover`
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