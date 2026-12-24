import { beforeEach, describe, expect, it, vi } from 'vitest'

const get = vi.fn<(url: string, config?: unknown) => Promise<{ data: unknown }>>()
const post = vi.fn<(url: string, payload?: unknown, config?: unknown) => Promise<{ data: unknown }>>()

vi.mock('@/api/client', () => ({
  API_BASE_URL: '/api',
  apiClient: {
    get: (url: string, config?: unknown) => get(url, config),
    post: (url: string, payload?: unknown, config?: unknown) => post(url, payload, config),
  },
  extractErrorMessage: (error: unknown) =>
    error instanceof Error ? error.message : 'unknown',
}))

import {
  browseLibraryAssets,
  getLibraryAssetContentUrl,
  importLibraryAsset,
  listAssetTypes,
  refreshAssetLibrary,
  searchLibraryHybrid,
} from '@/api/assetLibrary'

describe('assetLibrary API', () => {
  beforeEach(() => {
    get.mockReset()
    post.mockReset()
  })

  it('GET /asset-library/search forwards hybrid parameters and cursor', async () => {
    get.mockResolvedValue({ data: { items: [] } })
    await searchLibraryHybrid({
      intent: '温暖的婚礼开场背景音乐',
      type: 'bgm',
      genre: 'folk',
      bpm_min: 80,
      bpm_max: 120,
      duration_min_ms: 30000,
      cursor: 'cursor-1',
      project_id: 'project_1',
    })
    expect(get).toHaveBeenCalledWith(
      '/asset-library/search',
      expect.objectContaining({
        params: expect.objectContaining({
          intent: '温暖的婚礼开场背景音乐',
          type: 'bgm',
          genre: 'folk',
          bpm_min: 80,
          bpm_max: 120,
          duration_min_ms: 30000,
          cursor: 'cursor-1',
          project_id: 'project_1',
        }),
      }),
    )
  })

  it('GET /asset-library/browse forwards type/cursor/project', async () => {
    get.mockResolvedValue({ data: { items: [], total: 0, has_more: false } })
    await browseLibraryAssets({ type: 'sfx', cursor: 'c1', limit: 12, project_id: 'p1' })
    expect(get).toHaveBeenCalledWith('/asset-library/browse', {
      params: { type: 'sfx', cursor: 'c1', limit: 12, project_id: 'p1' },
    })
  })

  it('uses local status and existing import/preview endpoints', async () => {
    get.mockResolvedValueOnce({ data: { items: [], cached_at: '', stale: false } })
    await listAssetTypes()
    expect(get).toHaveBeenCalledWith('/asset-library/types', { params: undefined })

    post.mockResolvedValueOnce({ data: { asset_count: 3 } })
    await refreshAssetLibrary()
    expect(post).toHaveBeenCalledWith('/asset-library/refresh', undefined, undefined)

    post.mockResolvedValueOnce({ data: { kind: 'asset' } })
    await importLibraryAsset('project_1', 'bgm_1')
    expect(post).toHaveBeenCalledWith(
      '/projects/project_1/asset-library/import',
      { library_asset_id: 'bgm_1', replace: false },
      expect.objectContaining({ timeout: expect.any(Number) }),
    )

    expect(getLibraryAssetContentUrl('bgm_1')).toBe('/api/asset-library/assets/bgm_1/content')
  })
})
