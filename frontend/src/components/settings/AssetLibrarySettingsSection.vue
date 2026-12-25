<script setup lang="ts">
import { onMounted } from 'vue'

import { useAssetLibrarySettingsStore } from '@/stores/assetLibrarySettings'
import { formatElapsedMs } from '@/utils/modelSettings'
import {
  ASSET_LIBRARY_ENV_NOTICE,
  ASSET_LIBRARY_HOT_APPLY_NOTICE,
} from '@/utils/assetLibrarySettings'
import { useAssetLibrarySettingsForm } from '@/utils/useAssetLibrarySettingsForm'

const store = useAssetLibrarySettingsStore()

const {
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
} = useAssetLibrarySettingsForm()

onMounted(() => {
  void store.loadSettings()
})
</script>

<template>
  <section class="asset-settings" aria-label="在线素材库设置">
    <header class="asset-settings__head">
      <div class="asset-settings__heading">
        <h2 class="asset-settings__title">在线素材库</h2>
        <p class="asset-settings__desc">
          配置上游素材库地址与 AI Agent Key；两项都保存后即时生效，无需重启后端。
        </p>
      </div>
      <div v-if="store.settings" class="asset-settings__summary">
        <span
          class="asset-settings__badge asset-settings__badge--summary"
          :class="`asset-settings__badge--${summary.tone}`"
        >
          {{ summary.label }}
        </span>
        <span class="asset-settings__summary-source">{{ summary.source }}</span>
      </div>
    </header>

    <div class="asset-settings__notices">
      <p class="asset-settings__hot" role="note">{{ ASSET_LIBRARY_HOT_APPLY_NOTICE }}</p>
      <p class="asset-settings__env-note" role="note">{{ ASSET_LIBRARY_ENV_NOTICE }}</p>
    </div>

    <div v-if="store.loadError" class="asset-settings__load-error" role="alert">
      <span class="asset-settings__error-mark" aria-hidden="true">!</span>
      <div>
        <strong>在线素材库设置没有加载出来</strong>
        <p>{{ store.loadError }}</p>
      </div>
      <button
        type="button"
        class="asset-settings__btn"
        :disabled="store.loading"
        @click="store.loadSettings()"
      >
        重试
      </button>
    </div>

    <p v-if="store.loading && !store.settings" class="asset-settings__loading">
      正在读取在线素材库配置…
    </p>

    <p v-else-if="!store.settings && !store.loadError" class="asset-settings__empty">
      还没有读取到在线素材库配置。
    </p>

    <template v-if="store.settings">
      <div class="asset-settings__grid">
        <article class="asset-settings__card" data-field="base-url">
          <header class="asset-settings__card-head">
            <div>
              <h3 class="asset-settings__card-title">素材库地址</h3>
              <p class="asset-settings__card-desc">
                上游 API 根地址，例如 <code>https://host/storyforge/api/v1</code>。
              </p>
            </div>
            <div class="asset-settings__field-status">
              <span
                class="asset-settings__badge"
                :class="baseUrlStatus === '已配置' ? 'asset-settings__badge--set' : 'asset-settings__badge--unset'"
              >
                {{ baseUrlStatus }}
              </span>
              <span class="asset-settings__source">来源：{{ baseUrlSource }}</span>
            </div>
          </header>

          <label class="asset-settings__field">
            <span class="asset-settings__label">素材库地址</span>
            <el-input
              v-model="baseUrl"
              class="asset-settings__control"
              placeholder="https://host/storyforge/api/v1"
              aria-label="素材库地址"
              :disabled="store.saving"
              @input="clearNotices"
            />
          </label>
          <p class="asset-settings__hint">
            加载时填入当前已保存的地址；留空保存可清除已保存的地址。
          </p>
        </article>

        <article class="asset-settings__card" data-field="agent-key">
          <header class="asset-settings__card-head">
            <div>
              <h3 class="asset-settings__card-title">AI Agent Key</h3>
              <p class="asset-settings__card-desc">
                仅用于搜索、浏览和下载素材，供素材面板与导演/剪辑 Agent 使用。
              </p>
            </div>
            <div class="asset-settings__field-status">
              <span
                class="asset-settings__badge"
                :class="keyStatus.tone === 'set' ? 'asset-settings__badge--set' : 'asset-settings__badge--unset'"
              >
                {{ keyStatus.text }}
              </span>
              <span class="asset-settings__source">来源：{{ keySource }}</span>
            </div>
          </header>

          <p v-if="savedKeyConfigured" class="asset-settings__masked">
            当前已保存：<code>{{ maskedKey }}</code>
          </p>
          <p v-else class="asset-settings__masked">当前未保存 AI Agent Key。</p>

          <label class="asset-settings__field">
            <span class="asset-settings__label">AI Agent Key</span>
            <el-input
              v-model="agentKeyInput"
              class="asset-settings__control"
              type="password"
              show-password
              autocomplete="new-password"
              :placeholder="keyPlaceholder"
              aria-label="AI Agent Key"
              :disabled="store.saving"
              @input="onAgentKeyInput"
            />
          </label>
          <p class="asset-settings__hint">
            只显示脱敏值，输入框不回填明文；留空表示不修改，输入新值保存后替换。
          </p>

          <div class="asset-settings__key-actions">
            <button
              v-if="savedKeyConfigured && !clearAgentKey"
              type="button"
              class="asset-settings__btn asset-settings__btn--danger"
              :disabled="store.saving"
              @click="requestClearKey"
            >
              清除已保存的 Key
            </button>
            <button
              v-else-if="clearAgentKey"
              type="button"
              class="asset-settings__btn"
              :disabled="store.saving"
              @click="undoClearKey"
            >
              撤销清除
            </button>
            <span v-if="clearAgentKey" class="asset-settings__clear-note" role="status">
              保存后将清除已保存的 AI Agent Key
            </span>
            <span
              v-else-if="agentKeyInput.trim() && savedKeyConfigured"
              class="asset-settings__clear-note"
            >
              保存后将替换为新 Key
            </span>
          </div>
        </article>
        <article class="asset-settings__card asset-settings__card--wide" data-field="connection-options">
          <header class="asset-settings__card-head">
            <div>
              <h3 class="asset-settings__card-title">连接选项</h3>
              <p class="asset-settings__card-desc">
                上游域名未备案或使用自签名证书时：地址填 IP，Host 头填服务器域名，并关闭 TLS 证书校验。
              </p>
            </div>
          </header>

          <label class="asset-settings__field">
            <span class="asset-settings__label">Host 头（可选）</span>
            <el-input
              v-model="hostHeader"
              class="asset-settings__control"
              placeholder="例如 storyforge.starring.asia"
              aria-label="Host 头"
              :disabled="store.saving"
              @input="clearNotices"
            />
          </label>
          <p class="asset-settings__hint">
            留空表示使用素材库地址中的主机名；IP 直连时填写服务器域名，保存后即时生效。
          </p>

          <div class="asset-settings__switch-row">
            <div>
              <span class="asset-settings__label">跳过 TLS 证书校验</span>
              <p class="asset-settings__hint">
                仅用于自签名证书或 IP 直连场景，会降低连接安全性；服务端换成受信任证书后请关闭。
              </p>
            </div>
            <el-switch
              v-model="verifyTls"
              :active-value="false"
              :inactive-value="true"
              aria-label="跳过 TLS 证书校验"
              :disabled="store.saving"
              @change="clearNotices"
            />
          </div>
        </article>
      </div>

      <footer class="asset-settings__actions">
        <div class="asset-settings__actions-main">
          <button
            type="button"
            class="asset-settings__btn asset-settings__btn--primary"
            :disabled="!dirty || store.saving || store.testing || !store.settings"
            @click="saveSettings"
          >
            {{ store.saving ? '保存中…' : '保存' }}
          </button>
          <button
            type="button"
            class="asset-settings__btn"
            :disabled="!canTest"
            :title="dirty ? '请先保存再测试' : ''"
            @click="testConnection"
          >
            {{ store.testing ? '测试中…' : '测试连接' }}
          </button>
          <span v-if="dirty" class="asset-settings__test-hint" role="status">
            请先保存再测试
          </span>
        </div>
        <span class="asset-settings__spacer"></span>
        <p v-if="saveNotice" class="asset-settings__saved" role="status">{{ saveNotice }}</p>
        <p v-if="saveErrorLocal" class="asset-settings__save-error" role="alert">
          {{ saveErrorLocal }}
        </p>
      </footer>

      <div class="asset-settings__test-panel" aria-live="polite">
        <p v-if="store.testing" class="asset-settings__testing" role="status">
          正在测试已保存的 AI Agent Key…
        </p>
        <div
          v-else-if="store.testResult"
          class="asset-settings__probe"
          :class="store.testResult.ok ? 'asset-settings__probe--ok' : 'asset-settings__probe--bad'"
          role="status"
        >
          <template v-if="store.testResult.ok">
            <p class="asset-settings__probe-head">
              <strong>连接成功</strong>
              <span>AI Agent Key 可用</span>
              <span>耗时 {{ formatElapsedMs(store.testResult.elapsed_ms) }}</span>
            </p>
            <p v-if="store.testResult.message" class="asset-settings__probe-msg">
              {{ store.testResult.message }}
            </p>
          </template>
          <template v-else>
            <p class="asset-settings__probe-head">
              <strong>连接失败</strong>
              <span>{{ testFailure?.title }}</span>
              <span>耗时 {{ formatElapsedMs(store.testResult.elapsed_ms) }}</span>
            </p>
            <p class="asset-settings__probe-msg">{{ testFailure?.detail }}</p>
            <p v-if="store.testResult.code" class="asset-settings__probe-code">
              错误码：{{ store.testResult.code }}
            </p>
          </template>
        </div>
        <p v-else-if="store.testError" class="asset-settings__save-error" role="alert">
          测试请求失败：{{ store.testError }}
        </p>
        <p v-else class="asset-settings__test-idle">
          测试连接只检查服务端已保存的配置，不会使用输入框里未保存的内容。
        </p>
      </div>
    </template>
  </section>
</template>

<style scoped>
.asset-settings {
  display: grid;
  gap: 14px;
}

.asset-settings__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  padding: 16px 18px;
  gap: 14px;
  background: var(--paper-50);
  border: 1px solid rgba(35, 28, 22, 0.22);
  box-shadow: var(--shadow-paper);
}

.asset-settings__heading {
  min-width: 0;
}

.asset-settings__title {
  margin: 0;
  font-size: 20px;
  letter-spacing: -0.01em;
}

.asset-settings__desc {
  margin: 6px 0 0;
  color: var(--ink-500);
  font-size: 12.5px;
  line-height: 1.7;
}

.asset-settings__summary {
  display: flex;
  flex: 0 0 auto;
  flex-direction: column;
  align-items: flex-end;
  gap: 6px;
}

.asset-settings__summary-source {
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 11px;
  white-space: nowrap;
}

.asset-settings__notices {
  display: grid;
  padding: 10px 14px;
  gap: 4px;
  background: var(--paper-100);
  border: 1px solid var(--paper-300);
  border-left: 3px solid var(--thread-600);
}

.asset-settings__hot,
.asset-settings__env-note {
  margin: 0;
  font-size: 12px;
  line-height: 1.7;
}

.asset-settings__hot {
  color: var(--ink-900);
  font-weight: 600;
}

.asset-settings__env-note {
  color: var(--ink-500);
}

.asset-settings__badge {
  flex: 0 0 auto;
  padding: 3px 8px;
  font-family: var(--font-mono);
  font-size: 11px;
  letter-spacing: 0.02em;
  border: 1px solid transparent;
  white-space: nowrap;
}

.asset-settings__badge--set {
  color: var(--paper-50);
  background: var(--success);
  border-color: rgba(35, 28, 22, 0.2);
}

.asset-settings__badge--partial {
  color: var(--ink-900);
  background: rgba(235, 203, 112, 0.42);
  border-color: rgba(165, 102, 20, 0.4);
}

.asset-settings__badge--unset {
  color: var(--ink-500);
  background: var(--paper-200);
  border-color: rgba(35, 28, 22, 0.18);
}

.asset-settings__badge--summary {
  font-size: 11.5px;
  padding: 4px 10px;
}

.asset-settings__load-error {
  display: flex;
  align-items: center;
  padding: 14px 16px;
  gap: 12px;
  background: var(--thread-100);
  border: 1px solid rgba(182, 58, 46, 0.4);
}

.asset-settings__error-mark {
  display: grid;
  width: 26px;
  height: 26px;
  place-items: center;
  color: var(--paper-50);
  background: var(--danger);
  font-family: var(--font-display);
  font-weight: 700;
}

.asset-settings__load-error p {
  margin: 2px 0 0;
  color: var(--thread-700);
  font-size: 12px;
}

.asset-settings__loading,
.asset-settings__empty {
  padding: 26px;
  color: var(--ink-500);
  background: var(--paper-50);
  border: 1px dashed rgba(35, 28, 22, 0.26);
  font-size: 13px;
  text-align: center;
}

.asset-settings__grid {
  display: grid;
  gap: 18px;
  grid-template-columns: repeat(auto-fit, minmax(340px, 1fr));
}

.asset-settings__card {
  display: flex;
  min-width: 0;
  flex-direction: column;
  padding: 18px;
  gap: 12px;
  background: var(--paper-50);
  border: 1px solid rgba(35, 28, 22, 0.22);
  box-shadow: var(--shadow-paper);
}

.asset-settings__card--wide {
  grid-column: 1 / -1;
}

.asset-settings__switch-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 18px;
}

.asset-settings__switch-row > div {
  display: grid;
  gap: 4px;
}

.asset-settings__card-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.asset-settings__card-title {
  margin: 0;
  font-size: 18px;
  letter-spacing: -0.01em;
}

.asset-settings__card-desc {
  margin: 4px 0 0;
  color: var(--ink-500);
  font-size: 12.5px;
  line-height: 1.7;
}

.asset-settings__card-desc code,
.asset-settings__masked code {
  font-family: var(--font-mono);
  font-size: 11.5px;
}

.asset-settings__field-status {
  display: flex;
  flex: 0 0 auto;
  flex-direction: column;
  align-items: flex-end;
  gap: 5px;
}

.asset-settings__source {
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10.5px;
  white-space: nowrap;
}

.asset-settings__field {
  display: grid;
  gap: 5px;
}

.asset-settings__label {
  color: var(--ink-500);
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.02em;
}

.asset-settings__control {
  width: 100%;
}

.asset-settings__masked {
  margin: 0;
  padding: 8px 10px;
  color: var(--ink-700);
  background: var(--paper-100);
  border: 1px dashed var(--paper-300);
  font-size: 12px;
  line-height: 1.7;
}

.asset-settings__hint {
  margin: 0;
  color: var(--ink-500);
  font-size: 11.5px;
  line-height: 1.7;
}

.asset-settings__key-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.asset-settings__clear-note {
  color: var(--thread-700);
  font-size: 11.5px;
  line-height: 1.6;
}

.asset-settings__actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  padding: 12px 14px;
  gap: 10px;
  background: var(--paper-50);
  border: 1px solid rgba(35, 28, 22, 0.22);
  box-shadow: var(--shadow-paper);
}

.asset-settings__actions-main {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.asset-settings__spacer {
  flex: 1 1 auto;
}

.asset-settings__test-hint {
  color: var(--thread-700);
  font-size: 11.5px;
}

.asset-settings__saved {
  margin: 0;
  color: var(--success);
  font-size: 12px;
  font-weight: 600;
}

.asset-settings__save-error {
  margin: 0;
  color: var(--thread-700);
  font-family: var(--font-mono);
  font-size: 11.5px;
  line-height: 1.6;
}

.asset-settings__test-panel {
  display: grid;
  gap: 8px;
}

.asset-settings__testing,
.asset-settings__test-idle {
  margin: 0;
  color: var(--ink-500);
  font-size: 12px;
  line-height: 1.7;
}

.asset-settings__testing {
  padding: 10px 12px;
  background: var(--paper-100);
  border: 1px dashed var(--paper-300);
}

.asset-settings__probe {
  padding: 10px 12px;
  background: var(--paper-100);
  border: 1px solid var(--paper-300);
  font-size: 12px;
  line-height: 1.7;
}

.asset-settings__probe--ok {
  border-color: rgba(62, 106, 78, 0.45);
  background: rgba(62, 106, 78, 0.08);
}

.asset-settings__probe--bad {
  border-color: rgba(166, 47, 37, 0.45);
  background: var(--thread-100);
}

.asset-settings__probe-head {
  display: flex;
  flex-wrap: wrap;
  margin: 0;
  gap: 10px;
  color: var(--ink-900);
  font-family: var(--font-mono);
}

.asset-settings__probe-msg {
  margin: 6px 0 0;
  color: var(--ink-700);
}

.asset-settings__probe-code {
  margin: 4px 0 0;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 11px;
}

.asset-settings__btn {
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

.asset-settings__btn:hover:not(:disabled) {
  color: var(--paper-50);
  background: var(--ink-900);
}

.asset-settings__btn:disabled {
  cursor: not-allowed;
  opacity: 0.55;
}

.asset-settings__btn--primary {
  color: var(--paper-50);
  background: var(--ink-900);
  border-color: var(--ink-900);
  box-shadow: 2px 2px 0 var(--thread-600);
}

.asset-settings__btn--primary:hover:not(:disabled) {
  background: var(--thread-600);
  border-color: var(--thread-600);
}

.asset-settings__btn--danger {
  color: var(--danger);
  background: var(--paper-50);
  border-color: rgba(166, 47, 37, 0.5);
}

.asset-settings__btn--danger:hover:not(:disabled) {
  color: var(--paper-50);
  background: var(--danger);
}

@media (max-width: 720px) {
  .asset-settings__head,
  .asset-settings__card-head {
    flex-direction: column;
  }

  .asset-settings__summary,
  .asset-settings__field-status {
    align-items: flex-start;
  }

  .asset-settings__grid {
    grid-template-columns: 1fr;
  }
}

/* 手机：按钮与输入框按触控尺寸放大 */
@media (max-width: 767px) {
  .settings-btn {
    min-height: 42px;
    padding: 0 16px;
    font-size: 13px;
  }

  :deep(.el-input__wrapper),
  :deep(.el-select__wrapper) {
    min-height: 42px;
  }
}
</style>
