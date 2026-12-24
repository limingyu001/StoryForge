import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'

import { useAssetLibrarySettingsStore } from '@/stores/assetLibrarySettings'
import type { AssetLibrarySettings } from '@/types/assetLibrarySettings'
import {
  assetLibrarySourceLabel,
  assetLibraryStatusSummary,
  buildAssetLibraryUpdatePayload,
  describeAssetLibraryTestFailure,
  isAssetLibraryDirty,
  validateAssetLibraryBaseUrl,
  validateAssetLibraryHostHeader,
} from '@/utils/assetLibrarySettings'

/**
 * 在线素材库设置表单的交互逻辑：草稿、dirty、增量保存、清除 Key 与测试连接。
 * 草稿只活在内存里；AI Agent Key 输入框永远不回填明文或脱敏值。
 */
export function useAssetLibrarySettingsForm() {
  const store = useAssetLibrarySettingsStore()

  const baseUrl = ref('')
  const hostHeader = ref('')
  const verifyTls = ref(true)
  const agentKeyInput = ref('')
  const clearAgentKey = ref(false)
  const saveNotice = ref('')
  const saveErrorLocal = ref('')

  function syncFromSettings(settings: AssetLibrarySettings | null): void {
    if (!settings) return
    baseUrl.value = settings.base_url.value ?? ''
    hostHeader.value = settings.host_header ?? ''
    verifyTls.value = settings.verify_tls !== false
    agentKeyInput.value = ''
    clearAgentKey.value = false
    saveErrorLocal.value = ''
  }

  /** 首次加载或保存成功后，用后端返回的配置重置草稿；保存失败时 store 不变，保留用户输入。 */
  watch(
    () => store.settings,
    (settings) => {
      syncFromSettings(settings ?? null)
    },
    { immediate: true },
  )

  const savedBaseUrl = computed(() => store.settings?.base_url.value ?? '')
  const savedHostHeader = computed(() => store.settings?.host_header ?? '')
  const savedVerifyTls = computed(() => store.settings?.verify_tls !== false)
  const savedKeyConfigured = computed(() => Boolean(store.settings?.agent_key.configured))

  const formInput = computed(() => ({
    baseUrl: baseUrl.value,
    savedBaseUrl: savedBaseUrl.value,
    hostHeader: hostHeader.value,
    savedHostHeader: savedHostHeader.value,
    verifyTls: verifyTls.value,
    savedVerifyTls: savedVerifyTls.value,
    agentKeyInput: agentKeyInput.value,
    clearAgentKey: clearAgentKey.value,
    savedAgentKeyConfigured: savedKeyConfigured.value,
  }))

  const dirty = computed(() => isAssetLibraryDirty(formInput.value))
  const summary = computed(() => assetLibraryStatusSummary(store.settings))

  const baseUrlStatus = computed(() => (store.settings?.base_url.configured ? '已配置' : '未配置'))
  const baseUrlSource = computed(() => assetLibrarySourceLabel(store.settings?.base_url.source))
  const keySource = computed(() => assetLibrarySourceLabel(store.settings?.agent_key.source))

  const keyStatus = computed(() => {
    if (clearAgentKey.value && savedKeyConfigured.value) {
      return { tone: 'unset' as const, text: '保存后将清除' }
    }
    if (savedKeyConfigured.value) {
      return { tone: 'set' as const, text: '已配置' }
    }
    return { tone: 'unset' as const, text: '未配置' }
  })

  const maskedKey = computed(() => {
    const masked = (store.settings?.agent_key.masked ?? '').trim()
    return masked || '已配置（已脱敏）'
  })

  const keyPlaceholder = computed(() => {
    if (savedKeyConfigured.value) return `${maskedKey.value}（留空不修改）`
    return '粘贴 AI Agent Key'
  })

  const canTest = computed(
    () => Boolean(store.settings) && !dirty.value && !store.testing && !store.saving,
  )

  const testFailure = computed(() => {
    const result = store.testResult
    if (!result || result.ok) return null
    return describeAssetLibraryTestFailure(result)
  })

  function clearNotices(): void {
    saveNotice.value = ''
    saveErrorLocal.value = ''
  }

  function onAgentKeyInput(value: string): void {
    agentKeyInput.value = value
    if (value.trim()) clearAgentKey.value = false
    clearNotices()
  }

  function requestClearKey(): void {
    if (!savedKeyConfigured.value) return
    clearAgentKey.value = true
    agentKeyInput.value = ''
    clearNotices()
  }

  function undoClearKey(): void {
    clearAgentKey.value = false
    clearNotices()
  }

  async function saveSettings(): Promise<void> {
    if (!store.settings || store.saving || !dirty.value) return
    saveNotice.value = ''
    saveErrorLocal.value = ''

    const payload = buildAssetLibraryUpdatePayload(formInput.value)
    if (Object.keys(payload).length === 0) return

    if (payload.base_url) {
      const urlError = validateAssetLibraryBaseUrl(payload.base_url)
      if (urlError) {
        saveErrorLocal.value = urlError
        ElMessage.error(urlError)
        return
      }
    }

    if (payload.host_header) {
      const hostError = validateAssetLibraryHostHeader(payload.host_header)
      if (hostError) {
        saveErrorLocal.value = hostError
        ElMessage.error(hostError)
        return
      }
    }

    const saved = await store.saveSettings(payload)
    if (!saved) {
      const message = store.saveError || '保存失败'
      saveErrorLocal.value = message
      ElMessage.error(message)
      return
    }

    // store.saveSettings 成功后已清空旧测试结果；这里立即重置草稿，避免等待下一个 tick。
    syncFromSettings(saved)
    saveNotice.value = '已保存，即时生效'
    ElMessage.success('已保存，即时生效')
  }

  async function testConnection(): Promise<void> {
    if (!canTest.value) return
    saveNotice.value = ''
    await store.testSavedSettings()
  }

  return {
    baseUrl,
    hostHeader,
    verifyTls,
    agentKeyInput,
    clearAgentKey,
    saveNotice,
    saveErrorLocal,
    dirty,
    summary,
    baseUrlStatus,
    baseUrlSource,
    keySource,
    keyStatus,
    savedKeyConfigured,
    maskedKey,
    keyPlaceholder,
    canTest,
    testFailure,
    clearNotices,
    onAgentKeyInput,
    requestClearKey,
    undoClearKey,
    saveSettings,
    testConnection,
  }
}
