import { beforeEach, describe, expect, it, vi } from 'vitest'

import type {
  AssetLibrarySettings,
  AssetLibraryTestResponse,
} from '@/types/assetLibrarySettings'

const get = vi.fn<(url: string, config?: unknown) => Promise<{ data: unknown }>>()
const put = vi.fn<(url: string, payload: unknown, config?: unknown) => Promise<{ data: unknown }>>()
const post = vi.fn<(url: string, payload: unknown, config?: unknown) => Promise<{ data: unknown }>>()
const extractErrorMessage = vi.fn<(error: unknown) => string>((error) =>
  error instanceof Error ? error.message : 'unknown',
)

vi.mock('@/api/client', () => ({
  apiClient: {
    get: (url: string, config?: unknown) => get(url, config),
    put: (url: string, payload: unknown, config?: unknown) => put(url, payload, config),
    post: (url: string, payload: unknown, config?: unknown) => post(url, payload, config),
  },
  extractErrorMessage: (error: unknown) => extractErrorMessage(error),
}))

import {
  getAssetLibrarySettings,
  testAssetLibraryConnection,
  updateAssetLibrarySettings,
} from '@/api/assetLibrarySettings'

const SETTINGS: AssetLibrarySettings = {
  base_url: { configured: true, value: 'https://host/storyforge/api/v1', source: 'settings' },
  agent_key: { configured: true, masked: 'sf...9f3c', source: 'settings' },
  legacy_migrated_at: null,
  updated_at: '2026-01-01T00:00:00+08:00',
  apply_mode: 'hot',
  restart_required: false,
}

describe('assetLibrarySettings API', () => {
  beforeEach(() => {
    get.mockReset()
    put.mockReset()
    post.mockReset()
    extractErrorMessage.mockClear()
  })

  it('GET /settings/asset-library 返回脱敏设置', async () => {
    get.mockResolvedValue({ data: SETTINGS })
    await expect(getAssetLibrarySettings()).resolves.toEqual(SETTINGS)
    expect(get).toHaveBeenCalledWith('/settings/asset-library', undefined)
  })

  it('PUT /settings/asset-library 原样发送增量 payload', async () => {
    put.mockResolvedValue({ data: SETTINGS })
    const payload = { base_url: 'https://next/api/v1', clear_agent_key: true }
    await expect(updateAssetLibrarySettings(payload)).resolves.toEqual(SETTINGS)
    expect(put).toHaveBeenCalledWith('/settings/asset-library', payload, undefined)
  })

  it('POST /settings/asset-library/test 发送空请求体并放宽超时', async () => {
    const result: AssetLibraryTestResponse = {
      ok: true,
      code: null,
      message: 'AI Agent Key 可用',
      elapsed_ms: 20,
    }
    post.mockResolvedValue({ data: result })
    await expect(testAssetLibraryConnection()).resolves.toEqual(result)
    expect(post).toHaveBeenCalledWith(
      '/settings/asset-library/test',
      {},
      expect.objectContaining({ timeout: expect.any(Number) }),
    )
  })

  it('请求失败时统一用 extractErrorMessage 抛出可读错误', async () => {
    get.mockRejectedValue(new Error('请求失败（HTTP 422）'))
    await expect(getAssetLibrarySettings()).rejects.toThrow('请求失败（HTTP 422）')
    expect(extractErrorMessage).toHaveBeenCalled()
  })
})
