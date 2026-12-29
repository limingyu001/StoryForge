<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'

import {
  getMobileDiagnostics,
  getMobileSettings,
  testMobileModel,
  updateMobileSettings,
  type MobileDiagnostics,
  type MobileModelSettings,
  type PurposeSettings,
} from '../api'
import {
  getAssetLibrarySettings,
  testAssetLibraryConnection,
  updateAssetLibrarySettings,
  type AssetLibrarySettings,
} from '../library'

interface PurposeForm {
  base_url: string
  model: string
  api_key: string
}

const settings = ref<MobileModelSettings | null>(null)
const loading = ref(true)
const loadError = ref('')
const forms = reactive<Record<string, PurposeForm>>({})
const busy = reactive<Record<string, boolean>>({})
const messages = reactive<Record<string, string>>({})
const errors = reactive<Record<string, string>>({})

const quickDash = ref('')
const quickMimo = ref('')
const quickSaving = ref(false)
const quickMessage = ref('')
const quickError = ref('')

const diagnostics = ref<MobileDiagnostics | null>(null)
const diagnosticsError = ref('')
const diagnosticsLoading = ref(false)

const librarySettings = ref<AssetLibrarySettings | null>(null)
const libraryBaseUrl = ref('')
const libraryAgentKey = ref('')
const libraryHostHeader = ref('')
const libraryVerifyTls = ref(false)
const libraryBusy = ref(false)
const libraryTesting = ref(false)
const libraryMessage = ref('')
const libraryError = ref('')

function syncLibraryForm(next: AssetLibrarySettings) {
  libraryBaseUrl.value = next.base_url || ''
  libraryHostHeader.value = next.host_header || ''
  libraryVerifyTls.value = !!next.verify_tls
  libraryAgentKey.value = ''
}

async function loadLibrarySettings() {
  try {
    const next = await getAssetLibrarySettings()
    librarySettings.value = next
    if (!libraryBaseUrl.value && !libraryHostHeader.value) syncLibraryForm(next)
    else {
      libraryBaseUrl.value = next.base_url || ''
      libraryHostHeader.value = next.host_header || ''
      libraryVerifyTls.value = !!next.verify_tls
    }
  } catch (caught) {
    libraryError.value = caught instanceof Error ? caught.message : '素材库设置加载失败'
  }
}

function resetLibraryDefaults() {
  const defaults = librarySettings.value?.defaults
  if (!defaults) return
  libraryBaseUrl.value = defaults.base_url
  libraryHostHeader.value = defaults.host_header
  libraryVerifyTls.value = !!defaults.verify_tls
  libraryMessage.value = '已填入默认地址与连接选项，点击「保存」生效'
  libraryError.value = ''
}

async function saveLibrarySettings() {
  libraryBusy.value = true
  libraryError.value = ''
  libraryMessage.value = ''
  try {
    const payload: Record<string, any> = {
      base_url: libraryBaseUrl.value.trim(),
      host_header: libraryHostHeader.value.trim(),
      verify_tls: libraryVerifyTls.value,
    }
    const key = libraryAgentKey.value.trim()
    if (key) payload.agent_key = key
    const next = await updateAssetLibrarySettings(payload)
    librarySettings.value = next
    syncLibraryForm(next)
    libraryMessage.value = '已保存并加密存储；可点「测试连接」验证在线素材库'
  } catch (caught) {
    libraryError.value = caught instanceof Error ? caught.message : '保存素材库设置失败'
  } finally {
    libraryBusy.value = false
  }
}

async function clearLibraryKey() {
  libraryBusy.value = true
  libraryError.value = ''
  libraryMessage.value = ''
  try {
    const next = await updateAssetLibrarySettings({ clear_agent_key: true })
    librarySettings.value = next
    libraryAgentKey.value = ''
    libraryMessage.value = '已清除素材库访问 Key，在线素材库将降级为离线素材库'
  } catch (caught) {
    libraryError.value = caught instanceof Error ? caught.message : '清除 Key 失败'
  } finally {
    libraryBusy.value = false
  }
}

async function testLibrary() {
  libraryTesting.value = true
  libraryError.value = ''
  libraryMessage.value = ''
  try {
    const result = await testAssetLibraryConnection()
    if (result.ok) {
      libraryMessage.value = result.message + (result.elapsed_ms > 0 ? ' · ' + result.elapsed_ms + ' ms' : '')
    } else {
      libraryError.value = result.message
    }
  } catch (caught) {
    libraryError.value = caught instanceof Error ? caught.message : '测试连接失败'
  } finally {
    libraryTesting.value = false
  }
}

const noKey = computed(() => settings.value !== null && settings.value.configured_count === 0)
const configuredCount = computed(() => settings.value?.configured_count ?? 0)
const purposeCount = computed(() => settings.value?.purposes.length ?? 6)

function fillForm(purpose: PurposeSettings) {
  forms[purpose.purpose] = {
    base_url: purpose.base_url,
    model: purpose.model,
    api_key: '',
  }
}

function syncAllForms(next: MobileModelSettings) {
  next.purposes.forEach(fillForm)
}

async function loadSettings(initial = false) {
  if (initial) loading.value = true
  loadError.value = ''
  try {
    const next = await getMobileSettings()
    if (initial || !settings.value) {
      syncAllForms(next)
    }
    settings.value = next
  } catch (caught) {
    loadError.value = caught instanceof Error ? caught.message : '模型设置加载失败'
  } finally {
    loading.value = false
  }
}

async function loadDiagnostics() {
  diagnosticsLoading.value = true
  diagnosticsError.value = ''
  try {
    diagnostics.value = await getMobileDiagnostics()
  } catch (caught) {
    diagnosticsError.value = caught instanceof Error ? caught.message : '诊断信息加载失败'
  } finally {
    diagnosticsLoading.value = false
  }
}

function handleResume() {
  void loadSettings()
  void loadDiagnostics()
  void loadLibrarySettings()
}

onMounted(() => {
  window.addEventListener('storyforge:resume', handleResume)
  void loadSettings(true)
  void loadDiagnostics()
  void loadLibrarySettings()
})

onBeforeUnmount(() => window.removeEventListener('storyforge:resume', handleResume))

function keyPlaceholder(purpose: PurposeSettings): string {
  return purpose.api_key_set
    ? '已保存 ' + purpose.api_key_masked + '，留空保持不变'
    : '粘贴 API Key'
}

function kindLabel(purpose: PurposeSettings): string {
  if (purpose.kind === 'chat') return '对话'
  if (purpose.kind === 'embedding') return '向量'
  if (purpose.kind === 'asr') return '语音识别'
  if (purpose.kind === 'tts') return '语音合成'
  return purpose.kind
}

function touch(purpose: string) {
  errors[purpose] = ''
  messages[purpose] = ''
}

async function saveQuick() {
  quickError.value = ''
  quickMessage.value = ''
  const dashscopeKey = quickDash.value.trim()
  const mimoKey = quickMimo.value.trim()
  if (!dashscopeKey && !mimoKey) {
    quickError.value = '请至少填写一个 API Key'
    return
  }
  quickSaving.value = true
  try {
    const payload: {
      quick: { dashscope_api_key?: string; mimo_api_key?: string }
    } = { quick: {} }
    if (dashscopeKey) payload.quick.dashscope_api_key = dashscopeKey
    if (mimoKey) payload.quick.mimo_api_key = mimoKey
    const next = await updateMobileSettings(payload)
    settings.value = next
    quickDash.value = ''
    quickMimo.value = ''
    quickMessage.value = '已保存并加密存储。留空的 Key 保持原值。'
  } catch (caught) {
    quickError.value = caught instanceof Error ? caught.message : '保存失败'
  } finally {
    quickSaving.value = false
  }
}

async function savePurpose(purpose: PurposeSettings) {
  const form = forms[purpose.purpose]
  if (!form) return
  errors[purpose.purpose] = ''
  messages[purpose.purpose] = ''
  busy[purpose.purpose] = true
  try {
    const next = await updateMobileSettings({
      purposes: [
        {
          purpose: purpose.purpose,
          base_url: form.base_url,
          model: form.model,
          api_key: form.api_key,
        },
      ],
    })
    settings.value = next
    const updated = next.purposes.find((item) => item.purpose === purpose.purpose)
    if (updated) fillForm(updated)
    messages[purpose.purpose] = '已保存'
  } catch (caught) {
    errors[purpose.purpose] = caught instanceof Error ? caught.message : '保存失败'
  } finally {
    busy[purpose.purpose] = false
  }
}

async function testPurpose(purpose: PurposeSettings) {
  const form = forms[purpose.purpose]
  if (!form) return
  errors[purpose.purpose] = ''
  messages[purpose.purpose] = '正在测试…'
  busy[purpose.purpose] = true
  try {
    const result = await testMobileModel({
      purpose: purpose.purpose,
      base_url: form.base_url,
      model: form.model,
      api_key: form.api_key,
    })
    if (result.ok) {
      messages[purpose.purpose] =
        result.message + (result.latency_ms > 0 ? ' · ' + result.latency_ms + ' ms' : '')
    } else {
      messages[purpose.purpose] = ''
      errors[purpose.purpose] = result.message
    }
  } catch (caught) {
    messages[purpose.purpose] = ''
    errors[purpose.purpose] = caught instanceof Error ? caught.message : '测试连接失败'
  } finally {
    busy[purpose.purpose] = false
  }
}

function formatTime(value?: string | null): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', { hour12: false })
}
</script>

<template>
  <div class="android-page settings-page">
    <div class="settings-head">
      <div>
        <h1 class="android-title">设置</h1>
        <p class="android-subtitle">模型 API 与本地服务诊断 · P1</p>
      </div>
      <span class="summary-chip" :class="{ 'is-warn': noKey, 'is-ok': settings && !noKey }">
        {{ settings ? configuredCount + '/' + purposeCount + ' 已配置' : '加载中' }}
      </span>
    </div>

    <div v-if="noKey" class="android-banner">
      <span>尚未配置模型 API Key：本地建项目、导入、播放可用；AI 功能需要先在这里配置。</span>
    </div>
    <div v-else-if="settings && configuredCount > 0" class="android-banner is-success">
      <span>已配置 {{ configuredCount }}/{{ purposeCount }} 个模型用途。AI 分析、Agent 与检索将在 P2–P3 启用。</span>
    </div>

    <div v-if="loading" class="android-card loading-card">
      <div class="android-spinner"></div>
      <span>正在读取设置…</span>
    </div>
    <div v-else-if="loadError" class="android-card">
      <p class="android-error">{{ loadError }}</p>
      <button type="button" class="android-btn" @click="loadSettings(true)">重试</button>
    </div>

    <template v-else>
      <section class="android-card quick-card">
        <h2 class="android-card-title">快速配置</h2>
        <p class="android-card-desc">
          按 PC 版默认地址填入：DashScope 用于导演/剪辑/视觉/向量；MiMo 用于语音识别/TTS。Key 只保存在本机
          Android Keystore AES-GCM 加密存储中，不回显明文。
        </p>

        <div class="quick-grid">
          <label class="android-field">
            <span class="android-label">DashScope API Key</span>
            <input
              v-model="quickDash"
              class="android-input"
              type="password"
              autocomplete="new-password"
              autocapitalize="off"
              spellcheck="false"
              :placeholder="
                settings?.quick.dashscope_api_key_set
                  ? '已保存 ' + settings.quick.dashscope_api_key_masked + '，留空保持不变'
                  : '粘贴 DashScope API Key'
              "
            />
            <span class="android-note">应用到：导演、剪辑、视觉、向量（4 个用途）</span>
          </label>
          <label class="android-field">
            <span class="android-label">MiMo API Key</span>
            <input
              v-model="quickMimo"
              class="android-input"
              type="password"
              autocomplete="new-password"
              autocapitalize="off"
              spellcheck="false"
              :placeholder="
                settings?.quick.mimo_api_key_set
                  ? '已保存 ' + settings.quick.mimo_api_key_masked + '，留空保持不变'
                  : '粘贴 MiMo API Key'
              "
            />
            <span class="android-note">应用到：ASR、TTS（2 个用途）</span>
          </label>
        </div>

        <div class="android-actions quick-actions">
          <button
            type="button"
            class="android-btn android-btn--primary"
            :disabled="quickSaving"
            @click="saveQuick"
          >
            {{ quickSaving ? '保存中…' : '保存快速配置' }}
          </button>
        </div>
        <p v-if="quickError" class="android-error">{{ quickError }}</p>
        <p v-if="quickMessage" class="android-success">{{ quickMessage }}</p>
      </section>

      <section class="android-card library-card">
        <h2 class="android-card-title">在线素材库</h2>
        <p class="android-card-desc">
          索引与素材来自线上素材库（默认使用当前线上地址），检索在本地完成；断网或拉取失败时自动降级为随包离线素材库。访问 Key 只保存在本机加密存储，不写入安装包。
        </p>
        <label class="android-field">
          <span class="android-label">素材库地址（API 根地址，如 https://host/storyforge/api/v1）</span>
          <input
            v-model="libraryBaseUrl"
            class="android-input"
            type="url"
            inputmode="url"
            autocapitalize="off"
            spellcheck="false"
            :placeholder="librarySettings?.defaults?.base_url || 'https://host/storyforge/api/v1'"
          />
        </label>
        <label class="android-field">
          <span class="android-label">素材库访问 Key（Bearer，留空保持不变）</span>
          <input
            v-model="libraryAgentKey"
            class="android-input"
            type="password"
            autocomplete="new-password"
            autocapitalize="off"
            spellcheck="false"
            :placeholder="
              librarySettings?.agent_key_set
                ? '已保存 ' + librarySettings.agent_key_masked + '，留空保持不变'
                : '粘贴素材库只读 Agent Key'
            "
          />
          <span class="android-note">在线素材库需要鉴权；未填写 Key 时只使用离线素材库，不会报错崩溃。</span>
        </label>
        <details class="purpose-card">
          <summary class="purpose-summary">
            <span class="purpose-title"><strong>连接选项（Host 头 / TLS）</strong></span>
            <span class="key-chip">{{ libraryVerifyTls ? '校验 TLS' : '跳过 TLS 校验' }}</span>
          </summary>
          <div class="purpose-body">
            <label class="android-field">
              <span class="android-label">Host 头覆盖（可选，仅主机名或 主机名:端口）</span>
              <input
                v-model="libraryHostHeader"
                class="android-input"
                type="text"
                autocapitalize="off"
                spellcheck="false"
                placeholder="例如 storyforge.example.com"
              />
            </label>
            <label class="android-field android-check-row">
              <input v-model="libraryVerifyTls" type="checkbox" />
              <span>校验 HTTPS 证书（使用 IP 直连自签名证书时关闭）</span>
            </label>
          </div>
        </details>
        <div class="android-actions quick-actions">
          <button type="button" class="android-btn android-btn--primary" :disabled="libraryBusy" @click="saveLibrarySettings">
            {{ libraryBusy ? '保存中…' : '保存素材库设置' }}
          </button>
          <button type="button" class="android-btn android-btn--sm" :disabled="libraryTesting" @click="testLibrary">
            {{ libraryTesting ? '测试中…' : '测试连接' }}
          </button>
          <button type="button" class="android-btn android-btn--sm" :disabled="libraryBusy" @click="resetLibraryDefaults">填入默认</button>
          <button
            type="button"
            class="android-btn android-btn--sm"
            :disabled="libraryBusy || !librarySettings?.agent_key_set"
            @click="clearLibraryKey"
          >清除 Key</button>
        </div>
        <p v-if="libraryError" class="android-error">{{ libraryError }}</p>
        <p v-if="libraryMessage" class="android-success">{{ libraryMessage }}</p>
      </section>

      <section class="android-card purposes-card">
        <h2 class="android-card-title">按用途高级配置</h2>
        <p class="android-card-desc">
          与 PC 版 model_settings schema v2 同构（六用途）。可单独修改 base_url、模型名与 Key；Key 输入框留空表示保持已保存值。
        </p>

        <details
          v-for="purpose in settings?.purposes || []"
          :key="purpose.purpose"
          class="purpose-card"
          :open="purpose.purpose === 'director' || purpose.purpose === 'embedding'"
        >
          <summary class="purpose-summary">
            <span class="purpose-title">
              <strong>{{ purpose.label }}</strong>
              <small>{{ kindLabel(purpose) }} · {{ purpose.provider }}</small>
            </span>
            <span class="key-chip" :class="{ 'is-set': purpose.api_key_set }">
              {{ purpose.api_key_set ? '已保存 ' + purpose.api_key_masked : '未配置' }}
            </span>
          </summary>

          <div v-if="forms[purpose.purpose]" class="purpose-body">
            <label class="android-field">
              <span class="android-label">base_url</span>
              <input
                v-model="forms[purpose.purpose].base_url"
                class="android-input"
                type="url"
                inputmode="url"
                autocapitalize="off"
                spellcheck="false"
                :placeholder="purpose.default_base_url"
                @input="touch(purpose.purpose)"
              />
            </label>
            <label class="android-field">
              <span class="android-label">模型名</span>
              <input
                v-model="forms[purpose.purpose].model"
                class="android-input"
                type="text"
                autocapitalize="off"
                spellcheck="false"
                :placeholder="purpose.default_model"
                @input="touch(purpose.purpose)"
              />
            </label>
            <label class="android-field">
              <span class="android-label">API Key</span>
              <input
                v-model="forms[purpose.purpose].api_key"
                class="android-input"
                type="password"
                autocomplete="new-password"
                autocapitalize="off"
                spellcheck="false"
                :placeholder="keyPlaceholder(purpose)"
                @input="touch(purpose.purpose)"
              />
            </label>

            <p v-if="purpose.kind === 'tts'" class="android-note">
              用于工作台「配音」：默认使用 MiMo mimo-v2.5-tts，支持 9 种内置音色与可选风格描述；需要填写 MiMo API Key（也可在上方快速配置中填写）。
            </p>
            <p v-else-if="purpose.purpose === 'embedding'" class="android-note">
              向量固定 {{ settings?.embedding_dim_locked }} 维；默认 DashScope 原生协议，base_url 填兼容模式地址也会自动转换。
            </p>

            <div class="android-actions purpose-actions">
              <button
                type="button"
                class="android-btn android-btn--primary android-btn--sm"
                :disabled="busy[purpose.purpose]"
                @click="savePurpose(purpose)"
              >
                保存
              </button>
              <button
                type="button"
                class="android-btn android-btn--sm"
                :disabled="busy[purpose.purpose]"
                @click="testPurpose(purpose)"
              >
                测试连接
              </button>
              <span class="purpose-hint">留空 Key 使用已保存值</span>
            </div>
            <p v-if="errors[purpose.purpose]" class="android-error">{{ errors[purpose.purpose] }}</p>
            <p v-if="messages[purpose.purpose]" class="android-success">
              {{ messages[purpose.purpose] }}
            </p>
          </div>
        </details>

        <p class="android-note storage-note">存储位置：{{ settings?.storage || '应用私有目录' }}</p>
      </section>

      <section class="android-card diagnostics-card">
        <div class="diag-head">
          <div>
            <h2 class="android-card-title">本地服务诊断</h2>
            <p class="android-card-desc">
              用于验证 P1 恢复：每次进程启动都会重新分配端口与 Cookie；业务状态只存在 SQLite 与项目目录。
            </p>
          </div>
          <button
            type="button"
            class="android-btn android-btn--sm"
            :disabled="diagnosticsLoading"
            @click="loadDiagnostics"
          >
            {{ diagnosticsLoading ? '刷新中…' : '刷新' }}
          </button>
        </div>

        <p v-if="diagnosticsError" class="android-error">{{ diagnosticsError }}</p>
        <div v-else-if="diagnostics" class="diag-grid">
          <div class="diag-item">
            <span>服务状态</span>
            <strong>{{ diagnostics.server_state }}</strong>
          </div>
          <div class="diag-item">
            <span>本地端口</span>
            <strong>{{ diagnostics.port }}</strong>
          </div>
          <div class="diag-item">
            <span>服务代数</span>
            <strong>{{ diagnostics.generation || '—' }}</strong>
          </div>
          <div class="diag-item">
            <span>绑定地址</span>
            <strong>{{ diagnostics.bind_host }}</strong>
          </div>
          <div class="diag-item">
            <span>进程启动</span>
            <strong>{{ formatTime(diagnostics.process_started_at) }}</strong>
          </div>
          <div class="diag-item">
            <span>回到前台次数</span>
            <strong>{{ diagnostics.resume_count }}</strong>
          </div>
          <div class="diag-item">
            <span>中断任务对账</span>
            <strong>{{ diagnostics.interrupted_runs_reconciled }}</strong>
          </div>
          <div class="diag-item">
            <span>项目数量</span>
            <strong>{{ diagnostics.projects_count }}</strong>
          </div>
          <div class="diag-item diag-wide">
            <span>数据目录</span>
            <strong>{{ diagnostics.data_dir }}</strong>
          </div>
        </div>
        <p v-if="diagnostics?.last_error" class="android-error">上次启动错误：{{ diagnostics.last_error }}</p>
        <p class="android-note">
          P1 专项验证：切后台 5 分钟回来、导入/运行中杀进程后重启、连续冷启动，观察端口变化、数据保留与中断对账；步骤见
          docs/android-lite/README.md。
        </p>
      </section>
    </template>
  </div>
</template>

<style scoped>
.settings-page {
  max-width: 860px;
  margin: 0 auto;
}

.settings-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
}

.summary-chip {
  flex: none;
  padding: 5px 10px;
  border-radius: 999px;
  border: 1px solid var(--android-line);
  background: rgba(255, 253, 248, 0.8);
  color: var(--android-muted);
  font-size: 11px;
  font-weight: 700;
}

.summary-chip.is-warn {
  border-color: rgba(200, 138, 61, 0.35);
  background: rgba(255, 244, 222, 0.9);
  color: #8c5618;
}

.summary-chip.is-ok {
  border-color: rgba(46, 122, 75, 0.25);
  background: rgba(235, 247, 238, 0.9);
  color: #245d3b;
}

.loading-card {
  display: flex;
  align-items: center;
  gap: 10px;
  color: var(--android-muted);
  font-size: 13px;
}

.quick-grid {
  margin-top: 12px;
}

.quick-actions {
  margin-top: 12px;
}

.purposes-card {
  margin-top: 12px;
}

.purpose-card {
  margin-top: 10px;
  border: 1px solid var(--android-line);
  border-radius: 14px;
  background: rgba(255, 253, 249, 0.75);
  overflow: hidden;
}

.purpose-summary {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  min-height: 46px;
  padding: 9px 11px;
  cursor: pointer;
  list-style: none;
  -webkit-tap-highlight-color: transparent;
}

.purpose-summary::-webkit-details-marker {
  display: none;
}

.purpose-title {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.purpose-title strong {
  font-size: 13px;
  font-weight: 700;
}

.purpose-title small {
  color: var(--android-muted);
  font-size: 11px;
}

.key-chip {
  flex: none;
  padding: 3px 8px;
  border-radius: 999px;
  background: rgba(60, 48, 30, 0.06);
  color: var(--android-muted);
  font-size: 10px;
  font-weight: 650;
  max-width: 46vw;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.key-chip.is-set {
  background: rgba(46, 122, 75, 0.1);
  color: #245d3b;
}

.purpose-body {
  padding: 2px 11px 12px;
  border-top: 1px solid rgba(37, 31, 22, 0.07);
}

.purpose-body .android-field:first-child {
  margin-top: 10px;
}

.purpose-actions {
  margin-top: 12px;
}

.purpose-hint {
  color: var(--android-muted);
  font-size: 11px;
}

.storage-note {
  margin-top: 12px;
}

.diagnostics-card {
  margin-top: 12px;
}

.diag-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.diag-head .android-btn {
  flex: none;
}

.diag-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  margin-top: 12px;
}

.diag-item {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 9px 10px;
  border-radius: 12px;
  background: rgba(60, 48, 30, 0.045);
  min-width: 0;
}

.diag-item span {
  color: var(--android-muted);
  font-size: 10px;
  font-weight: 650;
}

.diag-item strong {
  font-size: 12px;
  font-weight: 700;
  word-break: break-all;
}

.diag-wide {
  grid-column: 1 / -1;
}

@media (min-width: 640px) {
  .quick-grid {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 12px;
  }
  .quick-grid .android-field + .android-field {
    margin-top: 0;
  }
}
</style>
