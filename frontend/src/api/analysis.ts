import { apiClient } from '@/api/client'
import type {
  AnalysisBatchResponse,
  AnalysisIndex,
  AnalysisRun,
  RetrievalResponse,
} from '@/types/analysis'

export async function getProjectAnalysis(projectId: string): Promise<AnalysisRun[]> {
  const { data } = await apiClient.get<AnalysisRun[]>(
    `/projects/${encodeURIComponent(projectId)}/analysis`,
  )
  return data
}

export async function getAnalysisRun(runId: string): Promise<AnalysisRun> {
  const { data } = await apiClient.get<AnalysisRun>(
    `/analysis/runs/${encodeURIComponent(runId)}`,
  )
  return data
}

export async function startAnalysis(
  projectId: string,
  mediaId: string,
  force = false,
): Promise<AnalysisRun> {
  const { data } = await apiClient.post<AnalysisRun>(
    `/projects/${encodeURIComponent(projectId)}/media/${encodeURIComponent(mediaId)}/analysis`,
    null,
    { params: force ? { force: true } : undefined },
  )
  return data
}

export async function startAllAnalysis(
  projectId: string,
): Promise<AnalysisBatchResponse> {
  const { data } = await apiClient.post<AnalysisBatchResponse>(
    `/projects/${encodeURIComponent(projectId)}/analysis/start-all`,
    null,
    { timeout: 60_000 },
  )
  return data
}

export async function reindexAnalysis(runId: string): Promise<AnalysisRun> {
  const { data } = await apiClient.post<AnalysisRun>(
    `/analysis/runs/${encodeURIComponent(runId)}/reindex`,
  )
  return data
}

export async function getAnalysisOverall(runId: string): Promise<AnalysisIndex> {
  const { data } = await apiClient.get<AnalysisIndex>(
    `/analysis/runs/${encodeURIComponent(runId)}/overall`,
  )
  return data
}

export async function searchProjectAnalysis(
  projectId: string,
  query: string,
  topK = 8,
): Promise<RetrievalResponse> {
  const { data } = await apiClient.post<RetrievalResponse>(
    `/projects/${encodeURIComponent(projectId)}/analysis/search`,
    { query, top_k: topK },
  )
  return data
}