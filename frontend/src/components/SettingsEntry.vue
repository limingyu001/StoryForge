<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'

import SettingsGear from '@/components/icons/SettingsGear.vue'

const route = useRoute()
const isSettings = computed(() => route.name === 'settings')
</script>

<template>
  <div class="settings-entry">
    <el-tooltip
      content="设置"
      effect="light"
      placement="top-start"
      :trigger="['hover', 'focus']"
      :show-after="180"
      :hide-after="60"
      :offset="10"
      popper-class="settings-entry-tooltip"
    >
      <RouterLink
        to="/settings"
        class="settings-entry__button"
        :class="{ 'is-active': isSettings }"
        aria-label="设置"
        :aria-current="isSettings ? 'page' : undefined"
      >
        <SettingsGear class="settings-entry__gear" />
      </RouterLink>
    </el-tooltip>
  </div>
</template>

<style scoped>
/* 固定左下角入口：横屏带侧栏的页面显示（竖屏并入底部导航栏），高于侧栏(30)、低于顶栏(40)。 */
.settings-entry {
  position: fixed;
  bottom: calc(14px + env(safe-area-inset-bottom, 0px));
  left: calc(14px + env(safe-area-inset-left, 0px));
  z-index: 36;
}

.settings-entry__button {
  position: relative;
  display: grid;
  width: 44px;
  height: 44px;
  color: var(--ink-700);
  background: var(--paper-50);
  border: 1px solid rgba(35, 28, 22, 0.36);
  border-radius: 50%;
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.72),
    0 2px 0 rgba(35, 28, 22, 0.14),
    0 10px 18px -12px rgba(35, 28, 22, 0.66);
  place-items: center;
  transition:
    color var(--dur-fast) var(--ease-paper),
    background-color var(--dur-fast) var(--ease-paper),
    border-color var(--dur-fast) var(--ease-paper),
    box-shadow var(--dur-fast) var(--ease-paper),
    transform var(--dur-fast) var(--ease-paper);
}

.settings-entry__button::before {
  position: absolute;
  inset: 0;
  z-index: 0;
  border-radius: inherit;
  background-image: var(--grain);
  background-size: 140px 140px;
  content: "";
  mix-blend-mode: multiply;
  opacity: 0.05;
  pointer-events: none;
}

.settings-entry__button:hover,
.settings-entry__button:focus-visible {
  color: var(--ink-900);
  background: var(--paper-200);
  border-color: rgba(35, 28, 22, 0.54);
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.76),
    0 3px 0 rgba(35, 28, 22, 0.16),
    0 16px 24px -14px rgba(35, 28, 22, 0.7);
  transform: translateY(-2px);
}

/* 选中态沿用侧栏语言：墨色底 + 纸白图标 + 朱砂硬投影。 */
.settings-entry__button.is-active,
.settings-entry__button.is-active:hover,
.settings-entry__button.is-active:focus-visible {
  color: var(--paper-50);
  background: var(--ink-900);
  border-color: var(--ink-900);
  box-shadow: 2px 2px 0 var(--thread-600);
}

.settings-entry__button.is-active:hover,
.settings-entry__button.is-active:focus-visible {
  transform: translateY(-1px);
}

.settings-entry__gear {
  position: relative;
  z-index: 1;
  width: 21px;
  height: 21px;
}

</style>
