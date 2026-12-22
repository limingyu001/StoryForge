import { apiClient, extractErrorMessage } from '@/api/client'
import type {
  AssetLibrarySettings,
  AssetLibrarySettingsUpdatePayload,
  AssetLibraryTestResponse,
} from '@/types/assetLibrarySettings'

/** 测试连接会真实请求上游素材库，单独放宽 axios 默认的 30 秒。 */
const TEST_TIMEOUT_MS = 120_000

async function run<T>(call: () => Promise<{ data: T }>): Promise<T> {
  try {
    const { data } = await call()
    return data
  } catch (error) {
    // 422 校验错误的 detail 可能是字符串或数组，统一交给 extractErrorMessage。
    throw new Error(extractErrorMessage(error))
  }
}

export function getAssetLibrarySettings(): Promise<AssetLibrarySettings> {
  return run(() => apiClient.get<AssetLibrarySettings>('/settings/asset-library'))
}

export function updateAssetLibrarySettings(
  payload: AssetLibrarySettingsUpdatePayload,
): Promise<AssetLibrarySettings> {
  return run(() =>
    apiClient.put<AssetLibrarySettings>('/settings/asset-library', payload),
  )
}

/** 测试连接只测服务端已保存的配置，请求体为空。 */
export function testAssetLibraryConnection(): Promise<AssetLibraryTestResponse> {
  return run(() =>
    apiClient.post<AssetLibraryTestResponse>('/settings/asset-library/test', {}, {
      timeout: TEST_TIMEOUT_MS,
    }),
  )
}
