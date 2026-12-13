<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { Files, MagicStick, VideoPlay } from '@element-plus/icons-vue'

import { getHealth } from '@/api/system'
import BrandMark from '@/components/BrandMark.vue'
import type { HealthResponse } from '@/types/project'

type ConnectionState = 'checking' | 'online' | 'degraded' | 'offline'
type ThemeKey = 'cobalt' | 'coral' | 'mint' | 'lime'

const THEMES: Array<{ key: ThemeKey; label: string; swatch: string }> = [
  { key: 'cobalt', label: '钴蓝', swatch: '#6f8cff' },
  { key: 'coral', label: '珊瑚', swatch: '#ff9a7a' },
  { key: 'mint', label: '薄荷', swatch: '#86f0c8' },
  { key: 'lime', label: '柠檬', swatch: '#d9ff1f' },
]

const THEME_STORAGE_KEY = 'storyforge.bold-theme'

function readStoredTheme(): ThemeKey {
  try {
    const stored = window.localStorage.getItem(THEME_STORAGE_KEY)
    const hit = THEMES.find((entry) => entry.key === stored)
    if (hit) return hit.key
  } catch {
    /* localStorage 不可用时安静回退 */
  }
  return 'cobalt'
}

/** 主色全局只在壳层维护一份：侧栏与页面共用同一套 acid。 */
const theme = ref<ThemeKey>(readStoredTheme())

function setTheme(next: ThemeKey) {
  theme.value = next
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, next)
  } catch {
    /* 忽略写入失败 */
  }
}

const route = useRoute()
const isFullWidth = computed(() => route.meta.fullWidth === true)

const health = ref<HealthResponse | null>(null)
const connectionState = ref<ConnectionState>('checking')
let healthTimer: number | undefined

const connectionLabel = computed(() => {
  switch (connectionState.value) {
    case 'online':
      return '正常'
    case 'degraded':
      return '部分异常'
    case 'offline':
      return '未连接'
    default:
      return '检测中'
  }
})

const connectionDetail = computed(() => {
  if (!health.value) {
    return connectionState.value === 'offline' ? '后端服务还没有启动' : '正在连接服务…'
  }
  return health.value.status === 'ok' ? '服务和数据库都正常' : '有些服务需要检查一下'
})

async function refreshHealth() {
  try {
    const result = await getHealth()
    health.value = result
    connectionState.value = result.status === 'ok' ? 'online' : 'degraded'
  } catch {
    health.value = null
    connectionState.value = 'offline'
  }
}

onMounted(() => {
  void refreshHealth()
  healthTimer = window.setInterval(() => {
    void refreshHealth()
  }, 30_000)
})

onBeforeUnmount(() => {
  if (healthTimer !== undefined) {
    window.clearInterval(healthTimer)
  }
})
</script>

<template>
  <div class="app-frame" :data-theme="theme">
    <aside class="sf-aside">
      <RouterLink to="/" class="sf-brand" aria-label="StoryForge 首页">
        <BrandMark />
        <span class="sf-brand-text">
          <span class="sf-brand-name">StoryForge</span>
          <span class="sf-brand-sub">AI CUTTING BENCH</span>
        </span>
      </RouterLink>

      <nav class="sf-nav" aria-label="主导航">
        <div class="sf-nav-block">
          <p class="sf-nav-label">工作区</p>
          <RouterLink to="/" class="sf-nav-link sf-nav-link--active">
            <el-icon :size="16"><Files /></el-icon>
            <span>我的项目</span>
            <span class="sf-nav-dot" aria-hidden="true"></span>
          </RouterLink>
        </div>

        <div class="sf-nav-block">
          <p class="sf-nav-label">更多功能</p>
          <div class="sf-nav-link sf-nav-link--disabled" aria-disabled="true">
            <el-icon :size="16"><MagicStick /></el-icon>
            <span>分析队列</span>
            <span class="sf-soon">即将</span>
          </div>
          <div class="sf-nav-link sf-nav-link--disabled" aria-disabled="true">
            <el-icon :size="16"><VideoPlay /></el-icon>
            <span>渲染中心</span>
            <span class="sf-soon">即将</span>
          </div>
        </div>
      </nav>

      <div class="sf-quote">
        <span class="sf-quote-rule" aria-hidden="true"></span>
        <p>先放素材，<br />再慢慢讲故事。</p>
      </div>

      <div class="sf-aside-bottom">
        <div class="sf-theme">
          <span class="sf-aside-label">主色</span>
          <div class="sf-swatches" role="group" aria-label="主题主色">
            <button
              v-for="entry in THEMES"
              :key="entry.key"
              type="button"
              :style="{ background: entry.swatch }"
              :aria-label="`切换到${entry.label}主色`"
              :aria-pressed="theme === entry.key"
              :title="entry.label"
              @click="setTheme(entry.key)"
            ></button>
          </div>
        </div>

        <div class="sf-engine" :class="`sf-engine--${connectionState}`">
          <div class="sf-engine-head">
            <span class="sf-signal" :class="`sf-signal--${connectionState}`" aria-hidden="true"></span>
            <span class="sf-engine-title">服务状态</span>
            <span class="sf-engine-state">{{ connectionLabel }}</span>
          </div>
          <p class="sf-engine-detail">{{ connectionDetail }}</p>
        </div>

        <div class="sf-aside-foot">
          <span>StoryForge</span>
          <span>v0.1.0</span>
        </div>
      </div>
    </aside>

    <header class="sf-mobile-head">
      <RouterLink to="/" class="sf-brand sf-brand--mobile">
        <BrandMark />
        <span class="sf-brand-name">StoryForge</span>
      </RouterLink>

      <div class="sf-mobile-right">
        <div class="sf-swatches sf-swatches--mobile" role="group" aria-label="主题主色">
          <button
            v-for="entry in THEMES"
            :key="entry.key"
            type="button"
            :style="{ background: entry.swatch }"
            :aria-label="`切换到${entry.label}主色`"
            :aria-pressed="theme === entry.key"
            @click="setTheme(entry.key)"
          ></button>
        </div>
        <span class="sf-mobile-status">
          <span class="sf-signal" :class="`sf-signal--${connectionState}`" aria-hidden="true"></span>
          {{ connectionLabel }}
        </span>
      </div>
    </header>

    <main class="sf-main">
      <div class="sf-shell" :class="{ 'sf-shell--full': isFullWidth }">
        <RouterView v-slot="{ Component }">
          <Transition name="page" mode="out-in">
            <component :is="Component" />
          </Transition>
        </RouterView>
      </div>
    </main>
  </div>
</template>

<style scoped>
/*
 * Gether Bold UI 外壳：墨黑侧栏 264px + 纸白内容区，0 圆角、2px 硬边、偏移硬阴影。
 * 主色（acid）在壳层定义一次，页面只引用，不再各自维护。
 */
.app-frame {
  --bold-ink: #0a0a0a;
  --bold-paper: #f3f0e4;
  --bold-panel: #fffdf4;
  --bold-red: #ff3b30;
  --bold-red-text: #ff6b60;
  --bold-muted: #5f5f57;
  --bold-warn: #ffcf6b;
  --bold-ease: cubic-bezier(0.2, 0.8, 0.2, 1);
  --bold-display: "Unbounded", "Arial Black", "Noto Sans SC", "PingFang SC", "Microsoft YaHei",
    sans-serif;
  --bold-body: "Noto Sans SC", "PingFang SC", "Microsoft YaHei", system-ui, sans-serif;
  --bold-serif: "Noto Serif SC", "Songti SC", "SimSun", serif;
  --bold-mono: "Courier New", ui-monospace, SFMono-Regular, Menlo, monospace;
  --bold-aside: 264px;
  --bold-shadow-sm: 4px 4px 0 var(--bold-ink);

  /* 让页面内的 Element Plus 组件（开关、复选、滑杆）跟着主题主色走 */
  --el-color-primary: var(--bold-acid);
  --bold-shadow-md: 8px 8px 0 var(--bold-ink);

  display: grid;
  grid-template-columns: var(--bold-aside) minmax(0, 1fr);
  min-height: 100vh;
  color: var(--bold-ink);
  background: var(--bold-paper);
  font-family: var(--bold-body);
  font-size: 14px;
  line-height: 1.6;
}

.app-frame[data-theme="cobalt"] {
  --bold-acid: #6f8cff;
  --bold-acid-text: #b3c4ff;
  --bold-acid-ink: #080b20;
  --bold-acid-muted: #101838;
}

.app-frame[data-theme="coral"] {
  --bold-acid: #ff9a7a;
  --bold-acid-text: #ffb59d;
  --bold-acid-ink: #2a0d06;
  --bold-acid-muted: #4a1a10;
}

.app-frame[data-theme="mint"] {
  --bold-acid: #86f0c8;
  --bold-acid-text: #a9f7dc;
  --bold-acid-ink: #062018;
  --bold-acid-muted: #0d3a2a;
}

.app-frame[data-theme="lime"] {
  --bold-acid: #d9ff1f;
  --bold-acid-text: #d9ff1f;
  --bold-acid-ink: #0a0a0a;
  --bold-acid-muted: #2f3208;
}

/* ---------- 墨黑侧栏 ---------- */
.sf-aside {
  position: sticky;
  top: 0;
  z-index: 20;
  display: flex;
  height: 100vh;
  flex-direction: column;
  gap: 24px;
  padding: 26px 16px 18px;
  overflow-y: auto;
  color: var(--bold-paper);
  background: var(--bold-ink);
}

.sf-brand {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 0 6px;
  color: var(--bold-paper);
  text-decoration: none;
}

.sf-brand :deep(.brand-mark) {
  width: 44px;
  height: 44px;
  border: 2px solid var(--bold-paper);
  border-radius: 0;
  color: var(--bold-acid-ink);
  background: var(--bold-acid);
  box-shadow: 4px 4px 0 var(--bold-paper);
}

.sf-brand :deep(.brand-mark svg) {
  width: 26px;
  height: 26px;
}

.sf-brand-text {
  display: grid;
  min-width: 0;
  gap: 3px;
}

.sf-brand-name {
  color: var(--bold-paper);
  font-family: var(--bold-display);
  font-size: 16px;
  font-weight: 900;
  letter-spacing: -0.03em;
  line-height: 1.1;
}

.sf-brand-sub,
.sf-nav-label,
.sf-aside-label {
  color: #b3b0a4;
  font-family: var(--bold-mono);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.14em;
  text-transform: uppercase;
}

.sf-nav {
  display: grid;
  gap: 22px;
}

.sf-nav-block {
  display: grid;
  gap: 8px;
}

.sf-nav-label {
  margin: 0;
  padding: 0 6px;
}

.sf-nav-link {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 11px 12px;
  color: #d8d5c8;
  border: 2px solid transparent;
  font-size: 13px;
  font-weight: 600;
  text-decoration: none;
  transition:
    transform 0.16s var(--bold-ease),
    background-color 0.16s var(--bold-ease),
    color 0.16s var(--bold-ease),
    border-color 0.16s var(--bold-ease);
}

a.sf-nav-link:hover {
  color: var(--bold-ink);
  background: var(--bold-paper);
  border-color: var(--bold-paper);
  transform: translate(-2px, -2px);
}

.sf-nav-link--active {
  color: var(--bold-ink);
  background: var(--bold-acid);
  border-color: var(--bold-paper);
  font-family: var(--bold-display);
  font-weight: 900;
  letter-spacing: -0.01em;
}

.sf-nav-dot {
  width: 6px;
  height: 6px;
  margin-left: auto;
  background: var(--bold-ink);
}

.sf-nav-link--disabled {
  color: #6f6d64;
  cursor: default;
}

.sf-soon {
  margin-left: auto;
  padding: 1px 5px;
  color: #b3b0a4;
  border: 1px solid #3a3a34;
  font-family: var(--bold-mono);
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.1em;
}

.sf-quote {
  margin: auto 6px 0;
  padding-top: 18px;
  border-top: 1px solid #2c2c28;
}

.sf-quote-rule {
  display: block;
  width: 26px;
  height: 3px;
  margin-bottom: 12px;
  background: var(--bold-acid);
}

.sf-quote p {
  margin: 0;
  color: #b3b0a4;
  font-family: var(--bold-serif);
  font-size: 13px;
  line-height: 1.75;
}

.sf-aside-bottom {
  display: grid;
  gap: 12px;
}

.sf-theme {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 0 6px;
}

.sf-swatches {
  display: flex;
  gap: 6px;
  margin-left: auto;
}

.sf-swatches button {
  width: 20px;
  height: 20px;
  padding: 0;
  border: 2px solid var(--bold-paper);
  transition: transform 0.14s var(--bold-ease);
}

.sf-swatches button:hover {
  transform: translate(-1px, -1px);
}

.sf-swatches button[aria-pressed="true"] {
  outline: 2px solid var(--bold-paper);
  outline-offset: 2px;
}

.sf-engine {
  padding: 12px 13px;
  background: #131311;
  border: 1px solid #2c2c28;
}

.sf-engine-head {
  display: flex;
  align-items: center;
  gap: 8px;
}

.sf-signal {
  width: 7px;
  height: 7px;
  flex: 0 0 auto;
  color: #6f6d64;
  background: currentColor;
}

.sf-signal--online {
  color: var(--bold-acid-text);
}

.sf-signal--degraded {
  color: var(--bold-warn);
}

.sf-signal--offline {
  color: var(--bold-red-text);
}

.sf-signal--checking {
  color: #b3b0a4;
  animation: pulse-dot 1.8s ease-out infinite;
}

.sf-engine-title {
  color: #b3b0a4;
  font-family: var(--bold-mono);
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

.sf-engine-state {
  margin-left: auto;
  color: #d8d5c8;
  font-family: var(--bold-mono);
  font-size: 10px;
  font-weight: 800;
  letter-spacing: 0.08em;
}

.sf-engine--online .sf-engine-state {
  color: var(--bold-acid-text);
}

.sf-engine--degraded .sf-engine-state {
  color: var(--bold-warn);
}

.sf-engine--offline .sf-engine-state {
  color: var(--bold-red-text);
}

.sf-engine-detail {
  margin: 6px 0 0;
  color: #8a877b;
  font-size: 10px;
  line-height: 1.5;
}

.sf-aside-foot {
  display: flex;
  justify-content: space-between;
  padding: 0 6px;
  color: #6f6d64;
  font-family: var(--bold-mono);
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

/* ---------- 内容区 ---------- */
.sf-main {
  min-width: 0;
  background: var(--bold-paper);
}

.sf-shell {
  width: 100%;
  max-width: 1360px;
  min-height: 100vh;
  margin: 0 auto;
  padding: 34px 48px 64px;
}

.sf-shell--full {
  max-width: none;
  padding: 16px 20px 20px;
}

.sf-mobile-head {
  display: none;
}

/* ---------- 响应式 ---------- */
@media (max-width: 1120px) {
  .sf-shell {
    padding: 30px 30px 54px;
  }
}

@media (max-width: 900px) {
  .app-frame {
    display: block;
  }

  .sf-aside {
    display: none;
  }

  .sf-mobile-head {
    position: sticky;
    top: 0;
    z-index: 30;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 14px;
    padding: 10px 16px;
    background: var(--bold-paper);
    border-bottom: 2px solid var(--bold-ink);
  }

  .sf-brand--mobile {
    padding: 0;
    gap: 10px;
  }

  .sf-brand--mobile :deep(.brand-mark) {
    width: 34px;
    height: 34px;
    box-shadow: 3px 3px 0 var(--bold-ink);
  }

  .sf-brand--mobile :deep(.brand-mark svg) {
    width: 21px;
    height: 21px;
  }

  .sf-brand--mobile .sf-brand-name {
    font-size: 15px;
  }

  .sf-mobile-right {
    display: flex;
    align-items: center;
    gap: 12px;
  }

  .sf-swatches--mobile {
    gap: 4px;
    margin-left: 0;
  }

  .sf-swatches--mobile button {
    width: 18px;
    height: 18px;
    border-color: var(--bold-ink);
  }

  .sf-swatches--mobile button[aria-pressed="true"] {
    outline-color: var(--bold-ink);
  }

  .sf-mobile-status {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 3px 7px;
    color: var(--bold-ink);
    background: var(--bold-panel);
    border: 2px solid var(--bold-ink);
    font-family: var(--bold-mono);
    font-size: 9px;
    font-weight: 800;
    letter-spacing: 0.1em;
    text-transform: uppercase;
  }

  .sf-shell,
  .sf-shell--full {
    min-height: auto;
    padding: 22px 16px 44px;
  }
}

@media (max-width: 560px) {
  .sf-shell,
  .sf-shell--full {
    padding: 18px 14px 36px;
  }

  .sf-mobile-status {
    display: none;
  }
}

@media (prefers-reduced-motion: reduce) {
  .app-frame,
  .app-frame :deep(*) {
    animation: none !important;
    transition: none !important;
  }
}
</style>

<style>
/*
 * Element Plus 全局造型统一：这些浮层会被 teleport 到 body，
 * 页面级 scoped 样式够不到，只能在壳层用一段全局样式收口。
 */
:root {
  --el-border-radius-base: 0;
  --el-border-radius-small: 0;
  --el-border-radius-round: 0;
}

.el-message {
  border: 2px solid #0a0a0a;
  border-radius: 0 !important;
  background: #fffdf4;
  box-shadow: 4px 4px 0 #0a0a0a;
}

.el-message__content {
  color: #0a0a0a;
  font-weight: 800;
}

.el-message-box {
  padding: 20px;
  border: 3px solid #0a0a0a;
  border-radius: 0 !important;
  background: #fffdf4;
  box-shadow: 10px 10px 0 #0a0a0a;
}

.el-message-box__title {
  font-family: "Unbounded", "Arial Black", "Noto Sans SC", sans-serif;
  font-size: 20px;
  font-weight: 900;
  letter-spacing: -0.02em;
}

.el-message-box__content {
  color: #5f5f57;
  font-size: 13px;
  line-height: 1.7;
}

.el-message-box__btns .el-button {
  border: 2px solid #0a0a0a;
  border-radius: 0 !important;
  font-weight: 800;
}

.el-message-box__btns .el-button--primary {
  color: #080b20;
  background: #6f8cff;
  border-color: #0a0a0a;
}

.el-overlay {
  background-color: rgb(10 10 10 / 55%);
  backdrop-filter: blur(4px);
}

.el-dialog {
  border: 3px solid #0a0a0a;
  border-radius: 0 !important;
  background: #fffdf4;
  box-shadow: 10px 10px 0 #0a0a0a;
}

/* main.css 的 .sf-dialog.el-dialog 带模糊投影，用更高优先级的三段选择器压回硬阴影 */
.el-overlay .sf-dialog.el-dialog {
  border: 3px solid #0a0a0a !important;
  border-radius: 0 !important;
  background: #fffdf4;
  box-shadow:
    10px 10px 0 #6f8cff,
    15px 15px 0 rgb(10 10 10 / 18%) !important;
}

.sf-dialog.el-dialog .el-dialog__header {
  margin: 0;
  padding: 18px 20px 12px;
  border-bottom: 2px solid #0a0a0a;
}

.sf-dialog.el-dialog .el-dialog__body {
  padding: 18px 20px;
}

.sf-dialog.el-dialog .el-dialog__footer {
  padding: 12px 20px 18px;
  border-top: 2px solid #0a0a0a;
}

.sf-dialog.el-dialog .el-dialog__headerbtn {
  top: 14px;
  right: 14px;
  width: 26px;
  height: 26px;
  border: 2px solid #0a0a0a;
  border-radius: 0;
}

.el-dialog__header {
  padding-bottom: 12px;
  border-bottom: 2px solid #0a0a0a;
}

.el-dialog__title {
  font-family: "Unbounded", "Arial Black", "Noto Sans SC", sans-serif;
  font-size: 20px;
  font-weight: 900;
  letter-spacing: -0.02em;
}

.el-dialog__body {
  color: #0a0a0a;
}

.el-dialog__footer {
  padding-top: 12px;
  border-top: 2px solid #0a0a0a;
}

.el-dialog .el-button,
.el-drawer .el-button,
.el-popper .el-button {
  border: 2px solid #0a0a0a;
  border-radius: 0 !important;
  font-weight: 800;
}

.el-select-dropdown,
.el-dropdown-menu,
.el-popper.is-light {
  border: 2px solid #0a0a0a;
  border-radius: 0 !important;
  background: #fffdf4;
  box-shadow: 4px 4px 0 #0a0a0a;
}

.el-select-dropdown__item,
.el-dropdown-menu__item {
  border-radius: 0;
  font-weight: 600;
}

.el-select-dropdown__item.is-hovering,
.el-dropdown-menu__item:not(.is-disabled):hover {
  color: #0a0a0a;
  background: #f3f0e4;
}

.el-select-dropdown__item.is-selected {
  color: #0a0a0a;
  background: #6f8cff;
  font-weight: 800;
}

.el-tag,
.el-input__wrapper,
.el-textarea__inner,
.el-switch__core,
.el-switch__action,
.el-checkbox__inner,
.el-radio__inner,
.el-slider__runway,
.el-slider__bar,
.el-slider__button {
  border-radius: 0 !important;
}

.el-switch__core,
.el-checkbox__inner,
.el-radio__inner,
.el-slider__button {
  border: 2px solid #0a0a0a;
}

.el-switch.is-checked .el-switch__core,
.el-checkbox__input.is-checked .el-checkbox__inner,
.el-radio__input.is-checked .el-radio__inner,
.el-slider__bar {
  background-color: var(--bold-acid, #6f8cff);
  border-color: #0a0a0a;
}

.el-popper.is-light .el-popper__arrow::before {
  border: 2px solid #0a0a0a;
  background: #fffdf4;
}
</style>

