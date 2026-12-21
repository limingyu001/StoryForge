<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'

import { useModelSettingsStore } from '@/stores/modelSettings'
import { MODEL_PROTOCOL_OPTIONS } from '@/types/modelSettings'
import type { ModelProbeResponse, PurposeModelSettings } from '@/types/modelSettings'
import {
  UNKNOWN_CAPABILITY_NOTICE,
  buildProbePayload,
  buildPurposeUpdatePayload,
  capabilityRangeItems,
  findProvider,
  formFromEntry,
  formatClampedItem,
  formatElapsedMs,
  keyPlaceholder,
  keyStatusBadge,
  modelOptionsFor,
  resolvePresetBaseUrl,
  usesChatSampling,
  validatePurposeForm,
} from '@/utils/modelSettings'
import type { ClampRangeItem, KeyStatusBadge, ModelPurposeForm } from '@/utils/modelSettings'

interface ProviderOption {
  id: string
  label: string
}

interface SettingsCard {
  entry: PurposeModelSettings
  form: ModelPurposeForm
  badge: KeyStatusBadge
  providerOptions: ProviderOption[]
  modelOptions: string[]
  ranges: ClampRangeItem[]
  errors: string[]
  warnings: string[]
  probe: ModelProbeResponse | null
  probeError: string
  saveError: string
  testing: boolean
  chatSampling: boolean
  unknownCapability: boolean
  isEmbedding: boolean
  isAsrTts: boolean
  isVision: boolean
  keyHint: string
}

const store = useModelSettingsStore()

/** 每张卡片一份草稿；草稿里的 api_key 只活在这个页面内存里，不写任何持久化存储。 */
const forms = reactive<Record<string, ModelPurposeForm>>({})
const openPanels = ref<string[]>([])
const formErrors = reactive<Record<string, string[]>>({})

onMounted(() => {
  void bootstrap()
})

/** 只为还没有草稿的用途建表单，刷新列表时不冲掉用户正在编辑的内容。 */
watch(
  () => store.purposes,
  (entries) => {
    for (const entry of entries) {
      if (!forms[entry.purpose]) forms[entry.purpose] = formFromEntry(entry)
    }
  },
  { immediate: true },
)

const isBooting = computed(() => store.loading && !store.hasPurposes)

const cards = computed<SettingsCard[]>(() => {
  const result: SettingsCard[] = []
  for (const entry of store.purposes) {
    const form = forms[entry.purpose]
    if (!form) continue
    const provider = findProvider(store.catalogProviders, form.provider)
    const badge: KeyStatusBadge = form.clear_api_key
      ? { tone: 'unset', text: '保存后清除' }
      : keyStatusBadge(form)
    result.push({
      entry,
      form,
      badge,
      providerOptions: providerOptionsFor(form),
      modelOptions: modelOptionsFor(provider, form),
      ranges: capabilityRangeItems(form.capability, form.purpose),
      errors: formErrors[entry.purpose] ?? [],
      warnings: form.warnings,
      probe: store.testResultFor(entry.purpose),
      probeError: store.testErrorFor(entry.purpose),
      saveError: store.saveErrorFor(entry.purpose),
      testing: store.isTesting(entry.purpose),
      chatSampling: usesChatSampling(form.purpose),
      unknownCapability: !form.capability_known,
      isEmbedding: form.purpose === 'embedding',
      isAsrTts: form.purpose === 'asr' || form.purpose === 'tts',
      isVision: form.purpose === 'vision',
      keyHint: keyPlaceholder(form),
    })
  }
  return result
})

async function bootstrap(): Promise<void> {
  await Promise.all([store.loadSettings(), store.loadCatalog()])
}

function providerOptionsFor(form: ModelPurposeForm): ProviderOption[] {
  const options: ProviderOption[] = store.catalogProviders.map((provider) => ({
    id: provider.id,
    label: provider.label,
  }))
  if (form.provider && !options.some((option) => option.id === form.provider)) {
    options.unshift({ id: form.provider, label: form.provider })
  }
  return options
}

/**
 * 切换厂商预设：只有 base_url 为空、或还停在上一个预设的默认地址时才跟着换，
 * 用户手填过的地址不动。
 */
function selectProvider(purpose: string, nextProviderId: string): void {
  const form = forms[purpose]
  if (!form || form.provider === nextProviderId) return
  const previous = findProvider(store.catalogProviders, form.provider)
  const next = findProvider(store.catalogProviders, nextProviderId)
  form.base_url = resolvePresetBaseUrl({
    currentBaseUrl: form.base_url,
    previousPresetBaseUrl: previous?.base_url ?? null,
    nextPresetBaseUrl: next?.base_url ?? null,
  })
  form.provider = nextProviderId
}

function clearKey(purpose: string): void {
  const form = forms[purpose]
  if (!form) return
  form.api_key = ''
  form.clear_api_key = true
}

function undoClearKey(purpose: string): void {
  const form = forms[purpose]
  if (form) form.clear_api_key = false
}

function onKeyInput(purpose: string): void {
  const form = forms[purpose]
  if (form?.api_key.trim()) form.clear_api_key = false
}

function resetDraft(purpose: string): void {
  const entry = store.purposes.find((item) => item.purpose === purpose)
  if (!entry) return
  forms[purpose] = formFromEntry(entry)
  formErrors[purpose] = []
  store.clearTestResult(purpose)
}

function validateCard(purpose: string, form: ModelPurposeForm): boolean {
  const issues = validatePurposeForm(form, { lockedEmbeddingDim: store.embeddingDimLocked })
  formErrors[purpose] = issues
  return issues.length === 0
}

async function testCard(purpose: string): Promise<void> {
  const form = forms[purpose]
  if (!form || store.isTesting(purpose) || store.saving) return
  if (!validateCard(purpose, form)) return
  store.clearTestResult(purpose)
  await store.probePurpose(form.purpose, buildProbePayload(form))
}

async function saveCard(purpose: string): Promise<void> {
  const form = forms[purpose]
  if (!form || store.saving) return
  if (!validateCard(purpose, form)) return
  const saved = await store.savePurpose(buildPurposeUpdatePayload(form))
  if (!saved) {
    ElMessage.error(store.saveErrorFor(purpose) || '保存失败')
    return
  }
  // 用后端返回的结果刷新这一张卡片：Key 输入框重新变空，脱敏值以后端为准。
  forms[purpose] = formFromEntry(saved)
  formErrors[purpose] = []
  ElMessage.success('已保存，下次模型调用生效')
}
</script>

<template>
  <div class="settings-page">
    <main class="settings-shell">
      <header class="settings-head">
        <p class="settings-kicker">
          <span class="settings-kicker__badge">STORYFORGE</span>
          <i aria-hidden="true"></i>
          MODEL SETTINGS
        </p>
        <h1>模型设置<span aria-hidden="true">.</span></h1>
        <p class="settings-lede">
          六个用途各配一套模型。Key 只保存在后端，前端只显示脱敏值。
        </p>
      </header>

      <div v-if="store.loadError" class="settings-error" role="alert">
        <span class="settings-error__mark" aria-hidden="true">!</span>
        <div>
          <strong>模型设置没有加载出来</strong>
          <p>{{ store.loadError }}</p>
        </div>
        <button type="button" class="settings-btn" :disabled="store.loading" @click="bootstrap">
          重试
        </button>
      </div>

      <p v-if="isBooting" class="settings-loading">正在读取模型配置…</p>

      <p v-else-if="cards.length === 0 && !store.loadError" class="settings-empty">
        还没有可配置的模型用途。
      </p>

      <section v-else class="settings-grid" aria-label="模型用途配置">
        <article
          v-for="card in cards"
          :key="card.entry.purpose"
          class="settings-purpose"
          :class="`settings-purpose--${card.entry.purpose}`"
          :data-purpose="card.entry.purpose"
        >
          <header class="settings-purpose__head">
            <div class="settings-purpose__heading">
              <h2 class="settings-purpose__title">{{ card.entry.label }}</h2>
              <p class="settings-purpose__desc">{{ card.entry.description }}</p>
            </div>
            <span
              class="settings-purpose__badge"
              :class="`settings-purpose__badge--${card.badge.tone}`"
            >
              {{ card.badge.text }}
            </span>
          </header>

          <el-alert
            v-if="card.unknownCapability"
            class="settings-purpose__alert"
            type="warning"
            :closable="false"
            :title="UNKNOWN_CAPABILITY_NOTICE"
          />

          <ul
            v-if="card.warnings.length && !card.unknownCapability"
            class="settings-purpose__warnings"
          >
            <li v-for="warning in card.warnings" :key="warning">{{ warning }}</li>
          </ul>

          <div class="settings-purpose__body">
            <label class="settings-purpose__field">
              <span class="settings-purpose__label">厂商预设</span>
              <el-select
                :model-value="card.form.provider"
                class="settings-purpose__control"
                placeholder="选择厂商预设"
                aria-label="厂商预设"
                @update:model-value="(value: string) => selectProvider(card.entry.purpose, value)"
              >
                <el-option
                  v-for="provider in card.providerOptions"
                  :key="provider.id"
                  :label="provider.label"
                  :value="provider.id"
                />
              </el-select>
            </label>

            <label v-if="card.isEmbedding" class="settings-purpose__field">
              <span class="settings-purpose__label">协议</span>
              <el-select
                v-model="card.form.protocol"
                class="settings-purpose__control"
                aria-label="向量协议"
              >
                <el-option
                  v-for="option in MODEL_PROTOCOL_OPTIONS"
                  :key="option.value"
                  :label="option.label"
                  :value="option.value"
                />
              </el-select>
            </label>

            <label class="settings-purpose__field">
              <span class="settings-purpose__label">Base URL</span>
              <el-input
                v-model="card.form.base_url"
                class="settings-purpose__control"
                placeholder="https://…"
                aria-label="Base URL"
              />
            </label>

            <div class="settings-purpose__field">
              <span class="settings-purpose__label">
                模型
                <span class="settings-purpose__switch">
                  <el-switch v-model="card.form.custom_model" size="small" />
                  <span>自定义模型</span>
                </span>
              </span>
              <el-input
                v-if="card.form.custom_model"
                v-model="card.form.model"
                class="settings-purpose__control"
                placeholder="手填模型名，例如 qwen3.8-flash"
                aria-label="自定义模型"
              />
              <el-select
                v-else
                v-model="card.form.model"
                class="settings-purpose__control"
                filterable
                placeholder="选择模型"
                aria-label="模型"
              >
                <el-option
                  v-for="model in card.modelOptions"
                  :key="model"
                  :label="model"
                  :value="model"
                />
              </el-select>
            </div>

            <label v-if="card.isEmbedding" class="settings-purpose__field">
              <span class="settings-purpose__label">embedding_dim</span>
              <el-input
                class="settings-purpose__control"
                :model-value="String(store.embeddingDimLocked)"
                readonly
                aria-label="embedding_dim"
              />
              <p class="settings-purpose__hint">
                固定，改维度需迁移数据库；更换 embedding 模型后需重新索引。
              </p>
            </label>

            <div class="settings-purpose__field">
              <span class="settings-purpose__label">API Key</span>
              <div class="settings-purpose__keyrow">
                <el-input
                  v-model="card.form.api_key"
                  class="settings-purpose__control"
                  type="password"
                  show-password
                  autocomplete="new-password"
                  :placeholder="card.keyHint"
                  aria-label="API Key"
                  @input="onKeyInput(card.entry.purpose)"
                />
                <button
                  v-if="card.form.api_key_set && !card.form.clear_api_key"
                  type="button"
                  class="settings-btn settings-btn--danger"
                  @click="clearKey(card.entry.purpose)"
                >
                  清除
                </button>
                <button
                  v-else-if="card.form.clear_api_key"
                  type="button"
                  class="settings-btn"
                  @click="undoClearKey(card.entry.purpose)"
                >
                  撤销清除
                </button>
              </div>
              <p class="settings-purpose__hint">
                Key 只保存在后端，前端只显示脱敏值；留空表示不改。
              </p>
            </div>

            <el-collapse v-model="openPanels" class="settings-purpose__advanced">
              <el-collapse-item :name="card.entry.purpose" title="高级参数">
                <div class="settings-purpose__params">
                  <label v-if="card.chatSampling" class="settings-purpose__field">
                    <span class="settings-purpose__label">temperature</span>
                    <el-input-number
                      v-model="card.form.params.temperature"
                      class="settings-purpose__control"
                      :controls="false"
                      :step="0.1"
                      :min="card.form.capability.temperature_min"
                      :max="card.form.capability.temperature_max"
                      aria-label="temperature"
                    />
                  </label>

                  <label v-if="!card.isEmbedding" class="settings-purpose__field">
                    <span class="settings-purpose__label">max_output_tokens</span>
                    <el-input-number
                      v-model="card.form.params.max_output_tokens"
                      class="settings-purpose__control"
                      :controls="false"
                      :step="256"
                      :min="64"
                      :max="card.form.capability.max_output_tokens || 131072"
                      aria-label="max_output_tokens"
                    />
                  </label>

                  <label class="settings-purpose__field">
                    <span class="settings-purpose__label">timeout_seconds</span>
                    <el-input-number
                      v-model="card.form.params.timeout_seconds"
                      class="settings-purpose__control"
                      :controls="false"
                      :step="10"
                      :min="5"
                      :max="600"
                      aria-label="timeout_seconds"
                    />
                  </label>

                  <label class="settings-purpose__field">
                    <span class="settings-purpose__label">max_retries</span>
                    <el-input-number
                      v-model="card.form.params.max_retries"
                      class="settings-purpose__control"
                      :controls="false"
                      :step="1"
                      :min="0"
                      :max="5"
                      aria-label="max_retries"
                    />
                  </label>
                </div>

                <p v-if="card.isEmbedding" class="settings-purpose__hint">
                  向量模型不使用 temperature / max_output_tokens，只保留 embedding_dim 与超时重试。
                </p>

                <ul class="settings-purpose__ranges" aria-label="钳制范围">
                  <li
                    v-for="item in card.ranges"
                    :key="item.key"
                    class="settings-purpose__range"
                  >
                    <span class="settings-purpose__range-label">{{ item.label }}</span>
                    <span class="settings-purpose__range-value">{{ item.value }}</span>
                  </li>
                </ul>
              </el-collapse-item>
            </el-collapse>

            <p v-if="card.isAsrTts" class="settings-purpose__note">
              请求地址由 base_url 推导（{base_url}/chat/completions）。
            </p>

            <p v-if="card.isVision" class="settings-purpose__note">
              图片一律以 base64 data URI 发送；model_frame_max_width / model_frame_jpeg_quality 影响上传体积。
            </p>
          </div>

          <ul v-if="card.errors.length" class="settings-purpose__errors">
            <li v-for="issue in card.errors" :key="issue">{{ issue }}</li>
          </ul>

          <div
            v-if="card.probe"
            class="settings-purpose__probe"
            :class="card.probe.ok ? 'settings-purpose__probe--ok' : 'settings-purpose__probe--bad'"
            role="status"
          >
            <p class="settings-purpose__probe-head">
              <strong>{{ card.probe.ok ? '连接成功' : '连接失败' }}</strong>
              <span>耗时 {{ formatElapsedMs(card.probe.elapsed_ms) }}</span>
              <span v-if="card.probe.echo_model">回声模型 {{ card.probe.echo_model }}</span>
            </p>
            <p v-if="card.probe.message" class="settings-purpose__probe-msg">
              {{ card.probe.message }}
            </p>
            <p v-if="card.probe.error" class="settings-purpose__probe-error">
              {{ card.probe.error.message }}
            </p>
            <ul v-if="card.probe.clamped.length" class="settings-purpose__clamped">
              <li v-for="item in card.probe.clamped" :key="item.field">
                {{ formatClampedItem(item) }}
              </li>
            </ul>
          </div>

          <p v-else-if="card.probeError" class="settings-purpose__probe-error" role="alert">
            {{ card.probeError }}
          </p>

          <p v-if="card.saveError" class="settings-purpose__probe-error" role="alert">
            {{ card.saveError }}
          </p>

          <footer class="settings-purpose__foot">
            <button
              type="button"
              class="settings-btn"
              :disabled="card.testing || store.saving"
              @click="testCard(card.entry.purpose)"
            >
              {{ card.testing ? '测试中…' : '测试连接' }}
            </button>
            <span v-if="card.isAsrTts" class="settings-purpose__cost">
              会发出一次真实小请求，产生少量费用
            </span>
            <span class="settings-purpose__spacer"></span>
            <button
              type="button"
              class="settings-btn settings-btn--ghost"
              :disabled="store.saving"
              @click="resetDraft(card.entry.purpose)"
            >
              还原
            </button>
            <button
              type="button"
              class="settings-btn settings-btn--primary"
              :disabled="store.saving || card.testing"
              @click="saveCard(card.entry.purpose)"
            >
              {{ store.saving ? '保存中…' : '保存' }}
            </button>
          </footer>
        </article>
      </section>
    </main>
  </div>
</template>

<style scoped>
/* 纸面 + 墨线，与项目页同一套令牌：只换内容，不换气质。 */
.settings-page {
  position: relative;
  min-height: calc(100vh - var(--topbar-h));
  color: var(--ink-900);
  background-color: #d2a878;
  background-image:
    radial-gradient(circle at 16% 0%, rgba(255, 238, 207, 0.34), transparent 39%),
    radial-gradient(circle at 91% 84%, rgba(85, 49, 24, 0.3), transparent 46%),
    var(--grain);
  background-size: auto, auto, 170px 170px;
}

.settings-shell {
  width: min(1180px, 100%);
  margin: 0 auto;
  padding: 34px 26px 56px;
}

.settings-head {
  margin-bottom: 22px;
  padding: 20px 22px 18px;
  background: var(--paper-50);
  border: 1px solid rgba(35, 28, 22, 0.2);
  box-shadow: var(--shadow-paper);
}

.settings-kicker {
  display: flex;
  align-items: center;
  margin: 0 0 10px;
  gap: 8px;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 11px;
  letter-spacing: 0.16em;
}

.settings-kicker__badge {
  padding: 2px 7px;
  color: var(--paper-50);
  background: var(--ink-900);
  letter-spacing: 0.1em;
}

.settings-kicker i {
  width: 22px;
  height: 1px;
  background: var(--thread-600);
}

.settings-head h1 {
  margin: 0;
  font-size: clamp(26px, 3vw, 34px);
  letter-spacing: -0.02em;
}

.settings-head h1 span {
  color: var(--thread-600);
}

.settings-lede {
  margin: 8px 0 0;
  color: var(--ink-500);
  font-size: 13px;
  line-height: 1.8;
}

.settings-loading,
.settings-empty {
  padding: 26px;
  color: var(--ink-500);
  background: var(--paper-50);
  border: 1px dashed rgba(35, 28, 22, 0.26);
  font-size: 13px;
  text-align: center;
}

.settings-error {
  display: flex;
  align-items: center;
  margin-bottom: 18px;
  padding: 14px 16px;
  gap: 12px;
  background: var(--thread-100);
  border: 1px solid rgba(182, 58, 46, 0.4);
}

.settings-error__mark {
  display: grid;
  width: 26px;
  height: 26px;
  place-items: center;
  color: var(--paper-50);
  background: var(--danger);
  font-family: var(--font-display);
  font-weight: 700;
}

.settings-error p {
  margin: 2px 0 0;
  color: var(--thread-700);
  font-size: 12px;
}

.settings-grid {
  display: grid;
  gap: 18px;
  grid-template-columns: repeat(auto-fit, minmax(340px, 1fr));
}

.settings-purpose {
  display: flex;
  min-width: 0;
  flex-direction: column;
  padding: 18px 18px 14px;
  gap: 12px;
  background: var(--paper-50);
  border: 1px solid rgba(35, 28, 22, 0.22);
  box-shadow: var(--shadow-paper);
}

.settings-purpose__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.settings-purpose__title {
  margin: 0;
  font-size: 19px;
  letter-spacing: -0.01em;
}

.settings-purpose__desc {
  margin: 4px 0 0;
  color: var(--ink-500);
  font-size: 12.5px;
  line-height: 1.7;
}

.settings-purpose__badge {
  flex: 0 0 auto;
  padding: 3px 8px;
  font-family: var(--font-mono);
  font-size: 11px;
  letter-spacing: 0.02em;
  border: 1px solid transparent;
  white-space: nowrap;
}

.settings-purpose__badge--set {
  color: var(--paper-50);
  background: var(--success);
  border-color: rgba(35, 28, 22, 0.2);
}

.settings-purpose__badge--unset {
  color: var(--ink-500);
  background: var(--paper-200);
  border-color: rgba(35, 28, 22, 0.18);
}

.settings-purpose__alert {
  border: 1px solid rgba(165, 102, 20, 0.35);
}

.settings-purpose__body {
  display: grid;
  gap: 12px;
}

.settings-purpose__field {
  display: grid;
  gap: 5px;
}

.settings-purpose__label {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  color: var(--ink-500);
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.02em;
}

.settings-purpose__switch {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--ink-700);
  font-size: 11.5px;
  font-weight: 500;
}

.settings-purpose__control {
  width: 100%;
}

.settings-purpose__keyrow {
  display: flex;
  align-items: center;
  gap: 8px;
}

.settings-purpose__hint,
.settings-purpose__note,
.settings-purpose__cost {
  margin: 0;
  color: var(--ink-500);
  font-size: 11.5px;
  line-height: 1.7;
}

.settings-purpose__note {
  padding-left: 10px;
  border-left: 2px solid var(--thread-600);
}

.settings-purpose__advanced {
  border-top: 1px solid var(--paper-200);
  border-bottom: 0;
}

.settings-purpose__params {
  display: grid;
  gap: 10px;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  padding-top: 4px;
}

.settings-purpose__ranges {
  display: grid;
  margin: 12px 0 0;
  padding: 10px 0 0;
  gap: 4px;
  list-style: none;
  border-top: 1px dashed var(--paper-300);
}

.settings-purpose__range {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 11.5px;
}

.settings-purpose__range-label {
  color: var(--ink-700);
}

.settings-purpose__warnings {
  margin: 0;
  padding: 8px 10px 8px 24px;
  color: var(--warning);
  background: rgba(235, 203, 112, 0.22);
  border: 1px solid rgba(165, 102, 20, 0.35);
  font-size: 12px;
  line-height: 1.7;
}

.settings-purpose__errors {
  margin: 0;
  padding: 8px 10px 8px 24px;
  color: var(--thread-700);
  background: var(--thread-100);
  border: 1px solid rgba(182, 58, 46, 0.35);
  font-size: 12px;
  line-height: 1.7;
}

.settings-purpose__probe {
  padding: 10px 12px;
  background: var(--paper-100);
  border: 1px solid var(--paper-300);
  font-size: 12px;
  line-height: 1.7;
}

.settings-purpose__probe--ok {
  border-color: rgba(62, 106, 78, 0.45);
  background: rgba(62, 106, 78, 0.08);
}

.settings-purpose__probe--bad {
  border-color: rgba(166, 47, 37, 0.45);
  background: var(--thread-100);
}

.settings-purpose__probe-head {
  display: flex;
  flex-wrap: wrap;
  margin: 0;
  gap: 10px;
  color: var(--ink-900);
  font-family: var(--font-mono);
}

.settings-purpose__probe-msg {
  margin: 6px 0 0;
  color: var(--ink-700);
}

.settings-purpose__probe-error {
  margin: 6px 0 0;
  color: var(--thread-700);
  font-family: var(--font-mono);
  font-size: 11.5px;
}

.settings-purpose__clamped {
  margin: 8px 0 0;
  padding-left: 18px;
  color: var(--warning);
  font-family: var(--font-mono);
  font-size: 11.5px;
}

.settings-purpose__foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  margin-top: auto;
  padding-top: 12px;
  gap: 10px;
  border-top: 1px solid var(--paper-200);
}

.settings-purpose__spacer {
  flex: 1 1 auto;
}

.settings-btn {
  display: inline-flex;
  min-height: 34px;
  align-items: center;
  padding: 0 14px;
  color: var(--ink-900);
  background: var(--paper-100);
  border: 1px solid rgba(35, 28, 22, 0.32);
  font-size: 12.5px;
  font-weight: 600;
  letter-spacing: 0.01em;
  white-space: nowrap;
  transition:
    color var(--dur-fast) var(--ease-paper),
    background-color var(--dur-fast) var(--ease-paper);
}

.settings-btn:hover:not(:disabled) {
  color: var(--paper-50);
  background: var(--ink-900);
}

.settings-btn:disabled {
  cursor: not-allowed;
  opacity: 0.55;
}

.settings-btn--primary {
  color: var(--paper-50);
  background: var(--ink-900);
  border-color: var(--ink-900);
  box-shadow: 2px 2px 0 var(--thread-600);
}

.settings-btn--primary:hover:not(:disabled) {
  background: var(--thread-600);
  border-color: var(--thread-600);
}

.settings-btn--ghost {
  background: transparent;
}

.settings-btn--danger {
  color: var(--danger);
  background: var(--paper-50);
  border-color: rgba(166, 47, 37, 0.5);
}

.settings-btn--danger:hover:not(:disabled) {
  color: var(--paper-50);
  background: var(--danger);
}

@media (max-width: 720px) {
  .settings-shell {
    padding: 20px 14px 40px;
  }

  .settings-grid {
    grid-template-columns: 1fr;
  }
}
</style>
