import { apiClient, API_BASE_URL } from '@/api/client'
import type {
  MediaFile,
  MediaProxyStatus,
  Project,
  ProjectCreatePayload,
  ProjectProxyStatusResponse,
} from '@/types/project'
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

/** 获取单个素材的预览代理状态；该 GET 会兜底触发检测/生成。 */
export async function getMediaProxyStatus(
  projectId: string,
  mediaId: string,
): Promise<MediaProxyStatus> {
  const { data } = await apiClient.get<MediaProxyStatus>(
    `/projects/${encodeURIComponent(projectId)}/media/${encodeURIComponent(mediaId)}/proxy`,
  )
  return data
}

/** 清除失败状态并重新入队；返回最新代理状态。 */
export async function retryMediaProxy(
  projectId: string,
  mediaId: string,
): Promise<MediaProxyStatus> {
  const { data } = await apiClient.post<MediaProxyStatus>(
    `/projects/${encodeURIComponent(projectId)}/media/${encodeURIComponent(mediaId)}/proxy/retry`,
  )
  return data
}

/** 批量获取项目内视频素材的预览代理状态，并为缺失的代理触发检测/生成。 */
export async function getProjectProxyStatuses(
  projectId: string,
): Promise<ProjectProxyStatusResponse> {
  const { data } = await apiClient.get<ProjectProxyStatusResponse>(
    `/projects/${encodeURIComponent(projectId)}/proxy-status`,
  )
  return data
}

/**
 * 浏览器预览内容地址。仅当代理状态为 direct 或 ready 时才应交给
 * <video>/<audio>/<img>/缩略图加载；revision 作为缓存失效 token 拼进查询串。
 */
export function getMediaPreviewUrl(
  projectId: string,
  mediaId: string,
  revision?: string | null,
): string {
  const base = `${API_BASE_URL}/projects/${encodeURIComponent(projectId)}/media/${encodeURIComponent(mediaId)}/content`
  if (!revision) return `${base}?preview=1`
  return `${base}?preview=1&v=${encodeURIComponent(revision)}`
}