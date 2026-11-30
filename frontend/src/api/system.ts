import { apiClient } from '@/api/client'
import type { HealthResponse } from '@/types/project'

export async function getHealth(): Promise<HealthResponse> {
  const { data } = await apiClient.get<HealthResponse>('/health', { timeout: 5_000 })
  return data
}