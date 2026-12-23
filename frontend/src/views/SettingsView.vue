<script setup lang="ts">
import { ref } from 'vue'

import BackButton from '@/components/BackButton.vue'
import AssetLibrarySettingsSection from '@/components/settings/AssetLibrarySettingsSection.vue'
import DataDirectorySection from '@/components/settings/DataDirectorySection.vue'
import ModelKeyNotice from '@/components/settings/ModelKeyNotice.vue'
import ModelSettingsSection from '@/components/settings/ModelSettingsSection.vue'
import { SETTINGS_TABS, resolveSettingsTabKey } from '@/utils/settingsTabs'
import type { SettingsTabId } from '@/utils/settingsTabs'

const tabs = SETTINGS_TABS
const activeTab = ref<SettingsTabId>('models')

function selectTab(tab: SettingsTabId): void {
  activeTab.value = tab
}

function onTabKeydown(event: KeyboardEvent): void {
  const nextTab = resolveSettingsTabKey(activeTab.value, event.key, tabs)
  if (!nextTab) return
  event.preventDefault()
  activeTab.value = nextTab
}
</script>

<template>
  <div class="settings-page">
    <main class="settings-shell">
      <header class="settings-head">
        <div class="settings-head__bar">
          <BackButton compact touch label="返回" fallback="/" />
          <p class="settings-kicker">
            <span class="settings-kicker__badge">STORYFORGE</span>
            <i aria-hidden="true"></i>
            SETTINGS
          </p>
        </div>
        <h1>设置<span aria-hidden="true">.</span></h1>
        <p class="settings-lede">
          模型设置与在线素材库分区配置。Key 只保存在后端，前端只显示脱敏值。
        </p>
      </header>

      <ModelKeyNotice />

      <div class="settings-tabs" role="tablist" aria-label="设置分区">
        <button
          v-for="tab in tabs"
          :id="`settings-tab-${tab.id}`"
          :key="tab.id"
          type="button"
          role="tab"
          class="settings-tab"
          :class="{ 'settings-tab--active': activeTab === tab.id }"
          :aria-selected="activeTab === tab.id"
          :aria-controls="`settings-panel-${tab.id}`"
          :tabindex="activeTab === tab.id ? 0 : -1"
          @click="selectTab(tab.id)"
          @keydown="onTabKeydown($event)"
        >
          {{ tab.label }}
        </button>
      </div>

      <div class="settings-panels">
        <section
          v-show="activeTab === 'models'"
          id="settings-panel-models"
          class="settings-panel"
          role="tabpanel"
          aria-labelledby="settings-tab-models"
        >
          <p class="settings-capability-guide">
            AI 能力与用途：导演 / 剪辑 Agent → 导演、剪辑；视频与图片分析 → 视觉（有音轨还需 ASR）；语义检索 → 向量；配音 → TTS。未填写 Key 不影响本地剪辑与导出。
          </p>
          <ModelSettingsSection />
        </section>

        <section
          v-show="activeTab === 'asset-library'"
          id="settings-panel-asset-library"
          class="settings-panel"
          role="tabpanel"
          aria-labelledby="settings-tab-asset-library"
        >
          <AssetLibrarySettingsSection />
        </section>
      </div>

      <DataDirectorySection />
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

.settings-capability-guide {
  margin: 0 0 14px;
  padding: 10px 14px;
  background: rgba(255, 255, 255, 0.55);
  border-left: 3px solid var(--thread-600, #9a6720);
  font-size: 13px;
  line-height: 1.6;
}

.settings-head {
  margin-bottom: 18px;
  padding: 20px 22px 18px;
  background: var(--paper-50);
  border: 1px solid rgba(35, 28, 22, 0.2);
  box-shadow: var(--shadow-paper);
}

.settings-head__bar {
  display: flex;
  align-items: center;
  gap: 10px;
  margin: 0 0 12px;
}

.settings-kicker {
  display: flex;
  align-items: center;
  margin: 0;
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

.settings-tabs {
  display: flex;
  max-width: 100%;
  align-items: stretch;
  margin-bottom: 16px;
  gap: 6px;
  overflow-x: auto;
  border-bottom: 1px solid rgba(35, 28, 22, 0.24);
  scrollbar-width: thin;
  -webkit-overflow-scrolling: touch;
}

.settings-tab {
  position: relative;
  display: inline-flex;
  flex: 0 0 auto;
  min-height: 40px;
  align-items: center;
  padding: 0 18px;
  color: var(--ink-700);
  background: rgba(252, 248, 238, 0.55);
  border: 1px solid rgba(35, 28, 22, 0.2);
  border-bottom: 0;
  font-size: 13px;
  font-weight: 600;
  letter-spacing: 0.01em;
  white-space: nowrap;
  cursor: pointer;
  transition:
    color var(--dur-fast) var(--ease-paper),
    background-color var(--dur-fast) var(--ease-paper);
}

.settings-tab:hover {
  color: var(--ink-900);
  background: var(--paper-50);
}

.settings-tab--active {
  color: var(--paper-50);
  background: var(--ink-900);
  border-color: var(--ink-900);
}

.settings-tab--active::after {
  position: absolute;
  right: 0;
  bottom: 0;
  left: 0;
  height: 3px;
  background: var(--thread-600);
  content: '';
}

.settings-tab:focus-visible {
  outline: 2px solid var(--thread-600);
  outline-offset: 2px;
}

.settings-panel {
  min-width: 0;
}

@media (max-width: 720px) {
  .settings-shell {
    padding: 16px 12px 32px;
  }

  .settings-head {
    padding: 14px 14px 14px;
  }

  .settings-head h1 {
    font-size: 30px;
  }

  .settings-tabs {
    position: sticky;
    top: var(--topbar-h);
    z-index: 20;
    margin-bottom: 12px;
    padding: 8px 0 2px;
    background: #dab68c;
    border-bottom: 0;
  }

  .settings-tab {
    flex: 1 1 0;
    justify-content: center;
    min-height: 44px;
    padding: 0 10px;
    border-bottom: 1px solid rgba(35, 28, 22, 0.2);
    border-radius: 3px 3px 0 0;
  }

  .settings-tab--active {
    border-bottom-color: var(--ink-900);
  }
}
</style>
