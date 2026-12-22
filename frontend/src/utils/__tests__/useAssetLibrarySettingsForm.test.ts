import { createPinia, setActivePinia } from 'pinia'
import { nextTick } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ElMessage } from 'element-plus'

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
import { useAssetLibrarySettingsForm } from '@/utils/useAssetLibrarySettingsForm'
import { SETTINGS_TABS, resolveSettingsTabKey } from '@/utils/settingsTabs'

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

function defer<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

function setupForm(settings: AssetLibrarySettings = makeSettings()) {
  const store = useAssetLibrarySettingsStore()
  store.settings = settings
  const form = useAssetLibrarySettingsForm()
  return { store, form }
}

describe('useAssetLibrarySettingsForm', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    getAssetLibrarySettings.mockReset()
    updateAssetLibrarySettings.mockReset()
    testAssetLibraryConnection.mockReset()
    vi.spyOn(ElMessage, 'success').mockImplementation(() => ({ close() {} }) as any)
    vi.spyOn(ElMessage, 'error').mockImplementation(() => ({ close() {} }) as any)
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('加载时把当前 base_url 填入表单，只有 dirty 时才允许保存与测试连接', async () => {
    const { form } = setupForm()

    expect(form.baseUrl.value).toBe('https://host/storyforge/api/v1')
    expect(form.agentKeyInput.value).toBe('')
    expect(form.dirty.value).toBe(false)
    expect(form.canTest.value).toBe(true)

    await form.saveSettings()
    expect(updateAssetLibrarySettings).not.toHaveBeenCalled()

    form.baseUrl.value = 'https://next-host/storyforge/api/v1'
    await nextTick()
    expect(form.dirty.value).toBe(true)
    expect(form.canTest.value).toBe(false)

    // 有未保存修改时 testConnection 也不会发请求（按钮同时被禁用）。
    await form.testConnection()
    expect(testAssetLibraryConnection).not.toHaveBeenCalled()
  })

  it('保存时只提交变化的 base_url，成功后重置草稿、清旧测试结果并给出即时生效反馈', async () => {
    const { store, form } = setupForm()
    store.testResult = { ok: true, code: null, message: '旧结果', elapsed_ms: 5 }
    form.baseUrl.value = 'https://next-host/storyforge/api/v1'

    const next = makeSettings({
      base_url: { configured: true, value: 'https://next-host/storyforge/api/v1', source: 'settings' },
    })
    updateAssetLibrarySettings.mockResolvedValue(next)

    await form.saveSettings()
    await nextTick()

    expect(updateAssetLibrarySettings).toHaveBeenCalledTimes(1)
    expect(updateAssetLibrarySettings).toHaveBeenCalledWith({
      base_url: 'https://next-host/storyforge/api/v1',
    })
    expect(form.saveNotice.value).toBe('已保存，即时生效')
    expect(ElMessage.success).toHaveBeenCalledWith('已保存，即时生效')
    expect(form.saveErrorLocal.value).toBe('')
    expect(form.baseUrl.value).toBe('https://next-host/storyforge/api/v1')
    expect(form.dirty.value).toBe(false)
    expect(form.canTest.value).toBe(true)
    expect(store.testResult).toBeNull()
  })

  it('清除已保存的 Key 时显示保存后将清除，payload 只带 clear_agent_key', async () => {
    const { store, form } = setupForm()

    form.requestClearKey()
    expect(form.clearAgentKey.value).toBe(true)
    expect(form.agentKeyInput.value).toBe('')
    expect(form.keyStatus.value.text).toBe('保存后将清除')
    expect(form.dirty.value).toBe(true)
    expect(form.canTest.value).toBe(false)

    const cleared = makeSettings({
      agent_key: { configured: false, masked: null, source: 'none' },
      base_url: { configured: true, value: 'https://host/storyforge/api/v1', source: 'settings' },
    })
    updateAssetLibrarySettings.mockResolvedValue(cleared)

    await form.saveSettings()
    await nextTick()

    expect(updateAssetLibrarySettings).toHaveBeenCalledWith({ clear_agent_key: true })
    expect(form.clearAgentKey.value).toBe(false)
    expect(form.keyStatus.value.text).toBe('未配置')
    expect(store.settings?.agent_key.configured).toBe(false)
    expect(ElMessage.success).toHaveBeenCalledWith('已保存，即时生效')
  })

  it('输入新 AI Agent Key 时只提交新 Key，保存成功后清空输入且不保留明文', async () => {
    const { form } = setupForm()

    form.onAgentKeyInput('sk-new-raw-secret-9988')
    expect(form.dirty.value).toBe(true)

    const next = makeSettings({
      agent_key: { configured: true, masked: 'sk-...9988', source: 'settings' },
      base_url: { configured: true, value: 'https://host/storyforge/api/v1', source: 'settings' },
    })
    updateAssetLibrarySettings.mockResolvedValue(next)

    await form.saveSettings()
    await nextTick()

    expect(updateAssetLibrarySettings).toHaveBeenCalledWith({
      agent_key: 'sk-new-raw-secret-9988',
    })
    expect(form.agentKeyInput.value).toBe('')
    expect(form.maskedKey.value).toBe('sk-...9988')
    expect(form.keyPlaceholder.value).toBe('sk-...9988（留空不修改）')
    expect(form.baseUrl.value).not.toContain('sk-new-raw-secret-9988')
  })

  it('保存失败时页内错误与 ElMessage.error 一致，并保留用户输入和未保存状态', async () => {
    const store = useAssetLibrarySettingsStore()
    const original = makeSettings()
    store.settings = original
    const form = useAssetLibrarySettingsForm()
    form.baseUrl.value = 'https://bad-host/api/v1'
    updateAssetLibrarySettings.mockRejectedValue(new Error('素材库地址不合法'))

    await form.saveSettings()
    await nextTick()

    expect(form.saveErrorLocal.value).toBe('素材库地址不合法')
    expect(ElMessage.error).toHaveBeenCalledWith('素材库地址不合法')
    expect(form.baseUrl.value).toBe('https://bad-host/api/v1')
    expect(form.dirty.value).toBe(true)
    expect(form.canTest.value).toBe(false)
    expect(form.saveNotice.value).toBe('')
    expect(store.settings?.base_url.value).toBe('https://host/storyforge/api/v1')
  })

  it('地址格式不合法时前端直接拦截并给出错误，不调用保存接口', async () => {
    const { form } = setupForm()
    form.baseUrl.value = 'not-a-url'

    await form.saveSettings()

    expect(updateAssetLibrarySettings).not.toHaveBeenCalled()
    expect(form.saveErrorLocal.value).toContain('http:// 或 https://')
    expect(ElMessage.error).toHaveBeenCalledWith(form.saveErrorLocal.value)
    expect(form.baseUrl.value).toBe('not-a-url')
  })

  it('测试连接只测已保存配置：loading、成功耗时与失败说明独立展示', async () => {
    const { store, form } = setupForm()

    const pending = defer<AssetLibraryTestResponse>()
    testAssetLibraryConnection.mockReturnValueOnce(pending.promise)
    const testingPromise = form.testConnection()
    expect(store.testing).toBe(true)
    expect(form.canTest.value).toBe(false)

    pending.resolve({
      ok: true,
      code: null,
      message: 'AI Agent Key 可用',
      elapsed_ms: 85,
    })
    await testingPromise
    expect(testAssetLibraryConnection).toHaveBeenCalledWith()
    expect(store.testing).toBe(false)
    expect(form.canTest.value).toBe(true)
    expect(store.testResult?.ok).toBe(true)
    expect(store.testResult?.elapsed_ms).toBe(85)
    expect(form.testFailure.value).toBeNull()

    testAssetLibraryConnection.mockResolvedValueOnce({
      ok: false,
      code: 'ASSET_LIBRARY_AGENT_KEY_NOT_CONFIGURED',
      message: 'AI Agent Key 未配置',
      elapsed_ms: 4,
    })
    await form.testConnection()
    expect(form.testFailure.value).toEqual({
      title: 'AI Agent Key 未配置',
      detail: 'AI Agent Key 未配置',
    })

    testAssetLibraryConnection.mockResolvedValueOnce({
      ok: false,
      code: 'ASSET_LIBRARY_BASE_URL_NOT_CONFIGURED',
      message: '素材库地址未配置',
      elapsed_ms: 2,
    })
    await form.testConnection()
    expect(form.testFailure.value?.title).toContain('素材库地址未配置')
    expect(form.testFailure.value?.title).toContain('AI Agent Key')

    testAssetLibraryConnection.mockResolvedValueOnce({
      ok: false,
      code: 'UPSTREAM_401',
      message: '上游素材库返回 401：AI Agent Key 无效',
      elapsed_ms: 31,
    })
    await form.testConnection()
    expect(form.testFailure.value).toEqual({
      title: 'AI Agent Key 不可用',
      detail: '上游素材库返回 401：AI Agent Key 无效',
    })
  })
})

describe('设置页签工具', () => {
  it('包含模型设置与在线素材库两个页签', () => {
    expect(SETTINGS_TABS.map((tab) => tab.label)).toEqual(['模型设置', '在线素材库'])
    expect(SETTINGS_TABS.map((tab) => tab.id)).toEqual(['models', 'asset-library'])
  })

  it('支持左右循环与 Home/End 键盘导航', () => {
    expect(resolveSettingsTabKey('models', 'ArrowRight')).toBe('asset-library')
    expect(resolveSettingsTabKey('asset-library', 'ArrowRight')).toBe('models')
    expect(resolveSettingsTabKey('models', 'ArrowLeft')).toBe('asset-library')
    expect(resolveSettingsTabKey('asset-library', 'ArrowLeft')).toBe('models')
    expect(resolveSettingsTabKey('asset-library', 'Home')).toBe('models')
    expect(resolveSettingsTabKey('models', 'End')).toBe('asset-library')
    expect(resolveSettingsTabKey('models', 'Enter')).toBeNull()
    expect(resolveSettingsTabKey('models', 'Tab')).toBeNull()
  })
})
