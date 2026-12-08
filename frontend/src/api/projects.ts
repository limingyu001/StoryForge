import { apiClient, API_BASE_URL } from '@/api/client'
import type { MediaFile, Project, ProjectCreatePayload } from '@/types/project'
import type { WaveformResponse } from '@/types/editing'

export async function getProjects(): Promise<Project[]> {
  const { data } = await apiClient.get<Project[]>('/projects')
  return data
}

export async function getProject(projectId: string): Promise<Project> {
  const { data } = await apiClient.get<Project>(`/projects/${encodeURIComponent(projectId)}`)
  return data
}

export async function createProject(payload: ProjectCreatePayload): Promise<Project> {
  const { data } = await apiClient.post<Project>('/projects', payload)
  return data
}

export async function deleteProject(projectId: string): Promise<void> {
  await apiClient.delete(`/projects/${encodeURIComponent(projectId)}`)
}

export async function getWaveform(
  projectId: string,
  mediaId: string,
  points = 1200,
): Promise<WaveformResponse> {
  const { data } = await apiClient.get<WaveformResponse>(
    `/projects/${encodeURIComponent(projectId)}/media/${encodeURIComponent(mediaId)}/waveform`,
    { params: { points } },
  )
  return data
}

export async function uploadVideo(
  projectId: string,
  file: File,
  onProgress?: (percent: number) => void,
): Promise<MediaFile> {
  const formData = new FormData()
  formData.append('file', file)

  const { data } = await apiClient.post<MediaFile>(
    `/projects/${encodeURIComponent(projectId)}/upload`,
    formData,
    {
      timeout: 0,
      onUploadProgress: (event) => {
        if (onProgress && event.total) {
          onProgress(Math.min(100, Math.round((event.loaded * 100) / event.total)))
        }
      },
    },
  )
  return data
}

export async function deleteMedia(
  projectId: string,
  mediaId: string,
  expectedRevision?: number | null,
): Promise<void> {
  await apiClient.delete(
    `/projects/${encodeURIComponent(projectId)}/media/${encodeURIComponent(mediaId)}`,
    {
      params: {
        expected_revision: expectedRevision ?? undefined,
      },
    },
  )
}

export function getMediaContentUrl(projectId: string, mediaId: string): string {
  return `${API_BASE_URL}/projects/${encodeURIComponent(projectId)}/media/${encodeURIComponent(mediaId)}/content`
}