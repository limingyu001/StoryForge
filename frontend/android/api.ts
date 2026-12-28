import { apiClient, extractErrorMessage } from '@/api/client'

export interface PurposeSettings {
  purpose: string
  label: string
  kind: string
  provider: string
  protocol: string
  base_url: string
  model: string
  auth_header: string
  api_key_set: boolean
  api_key_masked: string
  configured: boolean
  updated_at: string | null
  default_base_url: string
  default_model: string
}

export interface MobileModelSettings {
  schema_version: number
  purposes: PurposeSettings[]
  configured_count: number
  quick: {
    dashscope_api_key_set: boolean
    dashscope_api_key_masked: string
    mimo_api_key_set: boolean
    mimo_api_key_masked: string
  }
  embedding_dim_locked: number
  storage: string
}

export interface PurposeUpdatePayload {
  purpose: string
  base_url?: string
  model?: string
  api_key?: string
  clear_api_key?: boolean
  provider?: string
  protocol?: string
}

export interface MobileModelUpdatePayload {
  quick?: {
    dashscope_api_key?: string
    mimo_api_key?: string
  }
  purposes?: PurposeUpdatePayload[]
}

export interface MobileProbePayload {
  purpose: string
  base_url?: string
  model?: string
  api_key?: string
  provider?: string
  protocol?: string
}

export interface MobileProbeResponse {
  purpose: string
  ok: boolean
  message: string
  latency_ms: number
  supported: boolean
}

export interface MobileDiagnostics {
  server_state: string
  port: number
  generation: string
  server_generation: string
  resume_count: number
  start_attempts: number
  last_error: string
  process_started_at: string
  interrupted_runs_reconciled: number
  projects_count: number
  bind_host: string
  data_dir: string
  app_version: string
}

async function run<T>(call: () => Promise<{ data: T }>): Promise<T> {
  try {
    const { data } = await call()
    return data
  } catch (error) {
    throw new Error(extractErrorMessage(error))
  }
}

export function getMobileSettings(): Promise<MobileModelSettings> {
  return run(() => apiClient.get<MobileModelSettings>('/mobile/settings/models'))
}

export function updateMobileSettings(payload: MobileModelUpdatePayload): Promise<MobileModelSettings> {
  return run(() => apiClient.put<MobileModelSettings>('/mobile/settings/models', payload))
}

export function testMobileModel(payload: MobileProbePayload): Promise<MobileProbeResponse> {
  return run(() =>
    apiClient.post<MobileProbeResponse>('/mobile/settings/models/test', payload, { timeout: 45_000 }),
  )
}

export function getMobileDiagnostics(): Promise<MobileDiagnostics> {
  return run(() => apiClient.get<MobileDiagnostics>('/mobile/diagnostics', { timeout: 10_000 }))
}
