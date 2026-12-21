import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import {
  getModelCatalog,
  getModelSettings,
  testModelConnection,
  updateModelSettings,
} from '@/api/modelSettings'
import type {
  ModelCatalogResponse,
  ModelProbeResponse,
  ModelPurpose,
  PurposeModelSettings,
  PurposeSettingsTestPayload,
  PurposeSettingsUpdatePayload,
} from '@/types/modelSettings'

/**
 * 模型设置的唯一数据源。
 * 这里只保留后端返回的脱敏值：不写 localStorage / sessionStorage，也不缓存用户输入的草稿 Key，
 * 刷新页面后 Key 输入框必然为空。
 */
export const useModelSettingsStore = defineStore('modelSettings', () => {
  const purposes = ref<PurposeModelSettings[]>([])
  const catalog = ref<ModelCatalogResponse | null>(null)
  const storagePath = ref('')
  const loading = ref(false)
  const saving = ref(false)
  /** 按 purpose 记录的「正在测试」状态。 */
  const testing = ref<Record<string, boolean>>({})
  /** 按 purpose 记录的最近一次测试结果。 */
  const testResults = ref<Record<string, ModelProbeResponse | null>>({})
  /** 按 purpose 记录的最近一次测试错误文案。 */
  const testErrors = ref<Record<string, string>>({})
  const loadError = ref('')
  const saveError = ref<Record<string, string>>({})

  const catalogProviders = computed(() => catalog.value?.providers ?? [])
  const embeddingDimLocked = computed(() => catalog.value?.embedding_dim_locked ?? 1024)
  const hasPurposes = computed(() => purposes.value.length > 0)

  function replacePurpose(entry: PurposeModelSettings) {
    const index = purposes.value.findIndex((item) => item.purpose === entry.purpose)
    if (index >= 0) {
      purposes.value[index] = entry
    } else {
      purposes.value.push(entry)
    }
  }

  async function loadSettings(): Promise<void> {
    loading.value = true
    loadError.value = ''
    try {
      const response = await getModelSettings()
      purposes.value = response.purposes
      storagePath.value = response.storage_path
    } catch (error) {
      const message = error instanceof Error ? error.message : '模型设置没有加载出来'
      // 404 几乎只会发生在后端进程还是旧代码（例如改了路由但没重启）时。
      loadError.value = message.includes('404')
        ? `${message}（后端服务可能在运行旧版本，请重启后端后重试）`
        : message
    } finally {
      loading.value = false
    }
  }

  async function loadCatalog(): Promise<void> {
    try {
      catalog.value = await getModelCatalog()
    } catch (error) {
      loadError.value = error instanceof Error ? error.message : '模型目录没有加载出来'
    }
  }

  /** 保存单张卡片：PUT 只带这一个 purpose，成功后用返回结果刷新它。 */
  async function savePurpose(
    payload: PurposeSettingsUpdatePayload,
  ): Promise<PurposeModelSettings | null> {
    const key = payload.purpose
    saving.value = true
    delete saveError.value[key]
    try {
      const response = await updateModelSettings({ purposes: [payload] })
      for (const entry of response.purposes) {
        if (entry.purpose === key) replacePurpose(entry)
      }
      storagePath.value = response.storage_path
      return response.purposes.find((entry) => entry.purpose === key) ?? null
    } catch (error) {
      saveError.value[key] = error instanceof Error ? error.message : '保存失败'
      return null
    } finally {
      saving.value = false
    }
  }

  /** 测试连接不落盘：结果按 purpose 存在内存里，刷新即清空。 */
  async function probePurpose(
    purpose: ModelPurpose,
    payload: PurposeSettingsTestPayload,
  ): Promise<ModelProbeResponse | null> {
    testing.value = { ...testing.value, [purpose]: true }
    testErrors.value = { ...testErrors.value, [purpose]: '' }
    try {
      const result = await testModelConnection(payload)
      testResults.value = { ...testResults.value, [purpose]: result }
      if (!result.ok) {
        testErrors.value = {
          ...testErrors.value,
          [purpose]: result.error?.message || result.message || '测试连接失败',
        }
      }
      return result
    } catch (error) {
      const message = error instanceof Error ? error.message : '测试连接失败'
      testResults.value = { ...testResults.value, [purpose]: null }
      testErrors.value = { ...testErrors.value, [purpose]: message }
      return null
    } finally {
      testing.value = { ...testing.value, [purpose]: false }
    }
  }

  function isTesting(purpose: string): boolean {
    return Boolean(testing.value[purpose])
  }

  function testResultFor(purpose: string): ModelProbeResponse | null {
    return testResults.value[purpose] ?? null
  }

  function testErrorFor(purpose: string): string {
    return testErrors.value[purpose] ?? ''
  }

  function saveErrorFor(purpose: string): string {
    return saveError.value[purpose] ?? ''
  }

  function clearTestResult(purpose: string) {
    testResults.value = { ...testResults.value, [purpose]: null }
    testErrors.value = { ...testErrors.value, [purpose]: '' }
  }

  function reset() {
    purposes.value = []
    catalog.value = null
    storagePath.value = ''
    testing.value = {}
    testResults.value = {}
    testErrors.value = {}
    loadError.value = ''
    saveError.value = {}
  }

  return {
    purposes,
    catalog,
    storagePath,
    loading,
    saving,
    testing,
    testResults,
    testErrors,
    loadError,
    saveError,
    catalogProviders,
    embeddingDimLocked,
    hasPurposes,
    loadSettings,
    loadCatalog,
    savePurpose,
    probePurpose,
    isTesting,
    testResultFor,
    testErrorFor,
    saveErrorFor,
    clearTestResult,
    reset,
  }
})
