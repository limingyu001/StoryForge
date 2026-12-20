import { apiClient } from '@/api/client'
import type {
  AnalysisBatchResponse,
  AnalysisDetail,
  AnalysisIndex,
  AnalysisRun,
  AnalysisSearchRequest,
  AnalysisWindowQuery,
  AnalysisWindowResponse,
  AssetCardsQuery,
  AssetCardsResponse,
  RetrievalResponse,
} from '@/types/analysis'

/** Extract the HTTP status from an axios-like error without importing axios. */
export function getApiErrorStatus(error: unknown): number | null {
  if (typeof error !== 'object' || error === null) return null
  const response = (error as { response?: { status?: unknown } }).response
  return response && typeof response.status === 'number' ? response.status : null
}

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

/** Full evidence document; call only on demand (data can be large). */
export async function getAnalysisDetail(runId: string): Promise<AnalysisDetail> {
  const { data } = await apiClient.get<AnalysisDetail>(
    `/analysis/runs/${encodeURIComponent(runId)}/detail`,
    { timeout: 60_000 },
  )
  return data
}

export async function searchProjectAnalysis(
  projectId: string,
  payload: AnalysisSearchRequest,
): Promise<RetrievalResponse> {
  const body: AnalysisSearchRequest = {
    query: payload.query.trim(),
    top_k: payload.top_k ?? 8,
  }
  if (payload.media_id) body.media_id = payload.media_id
  if (payload.kinds && payload.kinds.length) body.kinds = payload.kinds
  if (typeof payload.start_ms === 'number') body.start_ms = payload.start_ms
  if (typeof payload.end_ms === 'number') body.end_ms = payload.end_ms

  const { data } = await apiClient.post<RetrievalResponse>(
    `/projects/${encodeURIComponent(projectId)}/analysis/search`,
    body,
  )
  return data
}

export async function getAssetCards(
  projectId: string,
  query: AssetCardsQuery = {},
): Promise<AssetCardsResponse> {
  const params: Record<string, string | number> = {}
  if (query.ids && query.ids.length) params.ids = query.ids.join(',')
  if (typeof query.max_chars === 'number') params.max_chars = query.max_chars
  const { data } = await apiClient.get<AssetCardsResponse>(
    `/projects/${encodeURIComponent(projectId)}/assets/cards`,
    { params },
  )
  return data
}

export async function getAnalysisWindow(
  projectId: string,
  assetId: string,
  query: AnalysisWindowQuery = {},
): Promise<AnalysisWindowResponse> {
  const params: Record<string, string | number> = {}
  if (typeof query.start_ms === 'number') params.start_ms = query.start_ms
  if (typeof query.end_ms === 'number') params.end_ms = query.end_ms
  if (query.kinds && query.kinds.length) params.kinds = query.kinds.join(',')
  if (typeof query.max_frames === 'number') params.max_frames = query.max_frames
  const { data } = await apiClient.get<AnalysisWindowResponse>(
    `/projects/${encodeURIComponent(projectId)}/assets/${encodeURIComponent(assetId)}/analysis-window`,
    { params },
  )
  return data
}