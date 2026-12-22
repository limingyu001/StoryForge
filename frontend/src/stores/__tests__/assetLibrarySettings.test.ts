import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type {
  AssetLibrarySettings,
  AssetLibraryTestResponse,
} from '@/types/assetLibrarySettings'

const getAssetLibrarySettings = vi.fn<() => Promise<AssetLibrarySettings>>()
const updateAssetLibrarySettings = vi.fn<(payload: unknown) => Promise<AssetLibrarySettings>>()
const testAssetLibraryConnection = vi.fn<() => Promise<AssetLibraryTestResponse>>()

vi.mock('@/api/assetLibrarySettings', () => ({
  getAssetLibrarySettings: () => getAssetLibrarySettings(),
  updateAssetLibrarySettings: (payload: unknown) => updateAssetLibrarySettings(payload),
  testAssetLibraryConnection: () => testAssetLibraryConnection(),
}))

import { useAssetLibrarySettingsStore } from '@/stores/assetLibrarySettings'

function makeSettings(overrides: Partial<AssetLibrarySettings> = {}): AssetLibrarySettings {
  return {
    base_url: { configured: true, value: 'https://host/storyforge/api/v1', source: 'settings' },
    agent_key: { configured: true, masked: 'sf...9f3c', source: 'settings' },
    legacy_migrated_at: null,
    updated_at: '2026-01-01T00:00:00+08:00',
    apply_mode: 'hot',
    restart_required: false,
    ...overrides,
  }
}

describe('useAssetLibrarySettingsStore', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    getAssetLibrarySettings.mockReset()
    updateAssetLibrarySettings.mockReset()
    testAssetLibraryConnection.mockReset()
  })

  it('loadSettings 成功后写入脱敏配置', async () => {
    getAssetLibrarySettings.mockResolvedValue(makeSettings())
    const store = useAssetLibrarySettingsStore()

    await store.loadSettings()

    expect(store.loading).toBe(false)
    expect(store.loadError).toBe('')
    expect(store.settings?.base_url.value).toBe('https://host/storyforge/api/v1')
    expect(store.settings?.agent_key.masked).toBe('sf...9f3c')
  })

  it('loadSettings 失败时给出错误并保留 null 配置', async () => {
    getAssetLibrarySettings.mockRejectedValue(new Error('请求失败（HTTP 404）'))
    const store = useAssetLibrarySettingsStore()

    await store.loadSettings()

    expect(store.settings).toBeNull()
    expect(store.loadError).toContain('404')
    expect(store.loadError).toContain('重启后端')
  })

  it('保存成功后更新 store、清除旧测试结果，并原样转发增量 payload', async () => {
    const store = useAssetLibrarySettingsStore()
    store.settings = makeSettings()
    store.testResult = { ok: true, code: null, message: 'ok', elapsed_ms: 12 }
    const next = makeSettings({
      base_url: { configured: true, value: 'https://next/api/v1', source: 'settings' },
    })
    updateAssetLibrarySettings.mockResolvedValue(next)

    const saved = await store.saveSettings({ base_url: 'https://next/api/v1' })

    expect(updateAssetLibrarySettings).toHaveBeenCalledWith({ base_url: 'https://next/api/v1' })
    expect(saved).toEqual(next)
    expect(store.settings?.base_url.value).toBe('https://next/api/v1')
    expect(store.saveError).toBe('')
    expect(store.testResult).toBeNull()
    expect(store.saving).toBe(false)
  })

  it('保存失败时记录 saveError、保留原配置与测试结果', async () => {
    const store = useAssetLibrarySettingsStore()
    const original = makeSettings()
    store.settings = original
    store.testResult = { ok: true, code: null, message: 'ok', elapsed_ms: 12 }
    updateAssetLibrarySettings.mockRejectedValue(new Error('素材库地址不合法'))

    const saved = await store.saveSettings({ base_url: 'bad' })

    expect(saved).toBeNull()
    expect(store.saveError).toBe('素材库地址不合法')
    expect(store.settings).toEqual(original)
    expect(store.testResult?.ok).toBe(true)
    expect(store.saving).toBe(false)
  })

  it('测试连接只调用已保存配置测试接口，并保存成功/失败结果', async () => {
    const store = useAssetLibrarySettingsStore()
    store.settings = makeSettings()
    const success: AssetLibraryTestResponse = {
      ok: true,
      code: null,
      message: 'AI Agent Key 可用',
      elapsed_ms: 85,
    }
    testAssetLibraryConnection.mockResolvedValue(success)

    const result = await store.testSavedSettings()

    expect(testAssetLibraryConnection).toHaveBeenCalledWith()
    expect(result).toEqual(success)
    expect(store.testResult).toEqual(success)
    expect(store.testError).toBe('')
    expect(store.testing).toBe(false)

    const failure: AssetLibraryTestResponse = {
      ok: false,
      code: 'ASSET_LIBRARY_AGENT_KEY_NOT_CONFIGURED',
      message: 'AI Agent Key 未配置',
      elapsed_ms: 3,
    }
    testAssetLibraryConnection.mockResolvedValue(failure)
    await store.testSavedSettings()
    expect(store.testResult).toEqual(failure)
    expect(store.testError).toBe('')
  })

  it('测试请求本身失败时清空结果并记录 testError', async () => {
    const store = useAssetLibrarySettingsStore()
    store.settings = makeSettings()
    store.testResult = { ok: true, code: null, message: '旧结果', elapsed_ms: 1 }
    testAssetLibraryConnection.mockRejectedValue(new Error('请求超时，请稍后重试'))

    const result = await store.testSavedSettings()

    expect(result).toBeNull()
    expect(store.testResult).toBeNull()
    expect(store.testError).toBe('请求超时，请稍后重试')
    expect(store.testing).toBe(false)
  })
})
