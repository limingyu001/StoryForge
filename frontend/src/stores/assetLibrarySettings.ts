import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import {
  getAssetLibrarySettings,
  testAssetLibraryConnection,
  updateAssetLibrarySettings,
} from '@/api/assetLibrarySettings'
import type {
  AssetLibrarySettings,
  AssetLibrarySettingsUpdatePayload,
  AssetLibraryTestResponse,
} from '@/types/assetLibrarySettings'

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback
}

/**
 * 在线素材库设置的唯一数据源。
 * 只保留后端返回的脱敏值；不写 localStorage / sessionStorage，也不缓存用户输入的明文 Key。
 */
export const useAssetLibrarySettingsStore = defineStore('assetLibrarySettings', () => {
  const settings = ref<AssetLibrarySettings | null>(null)
  const loading = ref(false)
  const saving = ref(false)
  const testing = ref(false)
  const loadError = ref('')
  const saveError = ref('')
  const testResult = ref<AssetLibraryTestResponse | null>(null)
  const testError = ref('')

  const hasSettings = computed(() => settings.value !== null)

  async function loadSettings(): Promise<void> {
    loading.value = true
    loadError.value = ''
    try {
      settings.value = await getAssetLibrarySettings()
    } catch (error) {
      const message = errorMessage(error, '在线素材库设置没有加载出来')
      loadError.value = message.includes('404')
        ? `${message}（后端服务可能在运行旧版本，请重启后端后重试）`
        : message
    } finally {
      loading.value = false
    }
  }

  async function saveSettings(
    payload: AssetLibrarySettingsUpdatePayload,
  ): Promise<AssetLibrarySettings | null> {
    saving.value = true
    saveError.value = ''
    try {
      const response = await updateAssetLibrarySettings(payload)
      settings.value = response
      // 配置变了，旧的测试结果不再对应当前配置。
      clearTestResult()
      return response
    } catch (error) {
      saveError.value = errorMessage(error, '保存失败')
      return null
    } finally {
      saving.value = false
    }
  }

  /** 测试连接只测服务端已保存的配置；结果留在内存里，刷新即清空。 */
  async function testSavedSettings(): Promise<AssetLibraryTestResponse | null> {
    testing.value = true
    testError.value = ''
    testResult.value = null
    try {
      const result = await testAssetLibraryConnection()
      testResult.value = result
      return result
    } catch (error) {
      testError.value = errorMessage(error, '测试连接失败')
      return null
    } finally {
      testing.value = false
    }
  }

  function clearTestResult(): void {
    testResult.value = null
    testError.value = ''
  }

  function reset(): void {
    settings.value = null
    loading.value = false
    saving.value = false
    testing.value = false
    loadError.value = ''
    saveError.value = ''
    testResult.value = null
    testError.value = ''
  }

  return {
    settings,
    loading,
    saving,
    testing,
    loadError,
    saveError,
    testResult,
    testError,
    hasSettings,
    loadSettings,
    saveSettings,
    testSavedSettings,
    clearTestResult,
    reset,
  }
})
