import { apiClient, extractErrorMessage } from '@/api/client'
import type { HealthResponse } from '@/types/project'

export async function getHealth(): Promise<HealthResponse> {
  const { data } = await apiClient.get<HealthResponse>('/health', { timeout: 5_000 })
  return data
}

export type DataDirSource = 'env' | 'config' | 'default'

export interface DataDirState {
  current: string
  default: string
  configured: string | null
  pending: string | null
  source: DataDirSource
  env_override: boolean
  restart_required: boolean
  app_home: string
  app_config_file: string
  message: string
}

export function getDataDirState(): Promise<DataDirState> {
  return apiClient
    .get<DataDirState>('/system/data-dir')
    .then(({ data }) => data)
    .catch((error) => {
      throw new Error(extractErrorMessage(error))
    })
}

export function updateDataDirState(dataDir: string): Promise<DataDirState> {
  return apiClient
    .put<DataDirState>('/system/data-dir', { data_dir: dataDir })
    .then(({ data }) => data)
    .catch((error) => {
      throw new Error(extractErrorMessage(error))
    })
}
