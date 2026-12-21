import { apiClient, extractErrorMessage } from '@/api/client'
import type {
  ModelCatalogResponse,
  ModelProbeResponse,
  ModelSettingsResponse,
  ModelSettingsUpdatePayload,
  PurposeSettingsTestPayload,
} from '@/types/modelSettings'

/** 测试连接可能真的等模型回话，单独放宽 axios 默认的 30 秒。 */
const PROBE_TIMEOUT_MS = 120_000

async function run<T>(call: () => Promise<{ data: T }>): Promise<T> {
  try {
    const { data } = await call()
    return data
  } catch (error) {
    // detail 可能是字符串也可能是数组（FastAPI 校验错误），统一交给 extractErrorMessage。
    throw new Error(extractErrorMessage(error))
  }
}

export function getModelSettings(): Promise<ModelSettingsResponse> {
  return run(() => apiClient.get<ModelSettingsResponse>('/settings/models'))
}

export function getModelCatalog(): Promise<ModelCatalogResponse> {
  return run(() => apiClient.get<ModelCatalogResponse>('/settings/models/catalog'))
}

export function updateModelSettings(
  payload: ModelSettingsUpdatePayload,
): Promise<ModelSettingsResponse> {
  return run(() => apiClient.put<ModelSettingsResponse>('/settings/models', payload))
}

export function testModelConnection(
  payload: PurposeSettingsTestPayload,
): Promise<ModelProbeResponse> {
  return run(() =>
    apiClient.post<ModelProbeResponse>('/settings/models/test', payload, {
      timeout: PROBE_TIMEOUT_MS,
    }),
  )
}
