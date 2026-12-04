import { apiClient } from '@/api/client'
import type {
  DirectorCreatePayload,
  DirectorJob,
  DirectorPlan,
  DirectorProgress,
} from '@/types/director'

function base(projectId: string): string {
  return `/projects/${encodeURIComponent(projectId)}/director`
}

export async function createDirectorJob(
  projectId: string,
  payload: DirectorCreatePayload,
): Promise<DirectorJob> {
  const { data } = await apiClient.post<DirectorJob>(base(projectId), payload, {
    timeout: 60_000,
  })
  return data
}

export async function listDirectorJobs(projectId: string): Promise<DirectorJob[]> {
  const { data } = await apiClient.get<DirectorJob[]>(`${base(projectId)}/jobs`)
  return data
}

export async function getDirectorJob(
  projectId: string,
  jobId: string,
): Promise<DirectorJob> {
  const { data } = await apiClient.get<DirectorJob>(
    `${base(projectId)}/jobs/${encodeURIComponent(jobId)}`,
  )
  return data
}

export async function getDirectorProgress(
  projectId: string,
  jobId: string,
): Promise<DirectorProgress> {
  const { data } = await apiClient.get<DirectorProgress>(
    `${base(projectId)}/jobs/${encodeURIComponent(jobId)}/progress`,
  )
  return data
}

export async function getDirectorPlan(
  projectId: string,
  jobId: string,
): Promise<DirectorPlan> {
  const { data } = await apiClient.get<DirectorPlan>(
    `${base(projectId)}/jobs/${encodeURIComponent(jobId)}/plan`,
  )
  return data
}

export async function cancelDirectorJob(
  projectId: string,
  jobId: string,
): Promise<DirectorJob> {
  const { data } = await apiClient.post<DirectorJob>(
    `${base(projectId)}/jobs/${encodeURIComponent(jobId)}/cancel`,
  )
  return data
}