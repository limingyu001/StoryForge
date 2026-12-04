<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { Files, MagicStick, VideoPlay } from '@element-plus/icons-vue'

import { getHealth } from '@/api/system'
import BrandMark from '@/components/BrandMark.vue'
import type { HealthResponse } from '@/types/project'

type ConnectionState = 'checking' | 'online' | 'degraded' | 'offline'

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
  <div class="app-frame">
    <aside class="sidebar">
      <RouterLink to="/" class="brand" aria-label="StoryForge 首页">
        <BrandMark />
        <span class="brand-text">
          <span class="brand-name">StoryForge</span>
          <span class="brand-sub">AI 剪辑工作台</span>
        </span>
      </RouterLink>

      <nav class="sidebar-nav" aria-label="主导航">
        <div class="nav-block">
          <p class="nav-label">工作区</p>
          <RouterLink to="/" class="nav-link nav-link--active">
            <el-icon :size="17"><Files /></el-icon>
            <span>我的项目</span>
            <span class="nav-marker" aria-hidden="true"></span>
          </RouterLink>
        </div>

        <div class="nav-block nav-block--upcoming">
          <p class="nav-label">更多功能</p>
          <div class="nav-link nav-link--disabled" aria-disabled="true">
            <el-icon :size="17"><MagicStick /></el-icon>
            <span>分析队列</span>
            <span class="soon-tag">即将开放</span>
          </div>
          <div class="nav-link nav-link--disabled" aria-disabled="true">
            <el-icon :size="17"><VideoPlay /></el-icon>
            <span>渲染中心</span>
            <span class="soon-tag">即将开放</span>
          </div>
        </div>
      </nav>

      <div class="sidebar-quote">
        <span class="quote-rule" aria-hidden="true"></span>
        <p>先放素材，<br />再慢慢讲故事。</p>
      </div>

      <div class="sidebar-bottom">
        <div class="engine-card" :class="`engine-card--${connectionState}`">
          <div class="engine-head">
            <span class="signal" :class="`signal--${connectionState}`" aria-hidden="true"></span>
            <span class="engine-title">服务状态</span>
            <span class="engine-state">{{ connectionLabel }}</span>
          </div>
          <p class="engine-detail">{{ connectionDetail }}</p>
        </div>

        <div class="sidebar-footer">
          <span>StoryForge</span>
          <span>v0.1.0</span>
        </div>
      </div>
    </aside>

    <header class="mobile-header">
      <RouterLink to="/" class="brand brand--mobile">
        <BrandMark />
        <span class="brand-name">StoryForge</span>
      </RouterLink>
      <div class="mobile-status">
        <span class="signal" :class="`signal--${connectionState}`" aria-hidden="true"></span>
        <span>{{ connectionLabel }}</span>
      </div>
    </header>

    <main class="main-area">
      <div class="content-shell" :class="{ 'content-shell--full': isFullWidth }">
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
.app-frame {
  display: grid;
  min-height: 100vh;
  grid-template-columns: 236px minmax(0, 1fr);
}

.sidebar {
  position: sticky;
  top: 0;
  z-index: 20;
  display: flex;
  height: 100vh;
  flex-direction: column;
  padding: 26px 18px 20px;
  border-right: 1px solid var(--line);
  background: #fbfcfa;
}

.brand {
  display: flex;
  align-items: center;
  gap: 11px;
  padding: 2px 8px;
  border-radius: 12px;
}

.brand-text {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 1px;
}

.brand-name {
  font-family: var(--font-display);
  font-size: 18px;
  font-weight: 700;
  letter-spacing: -0.01em;
  line-height: 1.25;
}

.brand-sub {
  color: var(--muted);
  font-size: 10px;
  line-height: 1.3;
}

.sidebar-nav {
  display: flex;
  flex-direction: column;
  gap: 26px;
  margin-top: 40px;
}

.nav-block {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.nav-label {
  padding: 0 10px;
  color: var(--faint);
  font-size: 11px;
  font-weight: 500;
  letter-spacing: 0;
}

.nav-link {
  position: relative;
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 42px;
  padding: 0 11px;
  border: 1px solid transparent;
  border-radius: 11px;
  color: var(--muted);
  font-size: 13px;
  font-weight: 500;
  transition:
    color 160ms ease,
    background 160ms ease,
    border-color 160ms ease;
}

.nav-link--active {
  border-color: #dcebe3;
  color: var(--ember-bright);
  background: var(--ember-soft);
}

.nav-link--active :deep(.el-icon) {
  color: var(--ember);
}

.nav-marker {
  width: 5px;
  height: 5px;
  margin-left: auto;
  border-radius: 50%;
  background: var(--ember);
}

.nav-link--disabled {
  cursor: default;
  color: #b0b9b3;
}

.soon-tag {
  margin-left: auto;
  padding: 1px 6px;
  border-radius: 6px;
  color: var(--faint);
  font-size: 9px;
  background: var(--surface-soft);
}

.sidebar-quote {
  margin: auto 8px 26px;
  padding-top: 20px;
}

.quote-rule {
  display: block;
  width: 26px;
  height: 2px;
  margin-bottom: 12px;
  border-radius: 2px;
  background: var(--ember-soft);
}

.sidebar-quote p {
  color: var(--muted);
  font-size: 13px;
  font-weight: 500;
  letter-spacing: 0.02em;
  line-height: 1.7;
}

.sidebar-bottom {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.engine-card {
  padding: 12px 13px;
  border: 1px solid var(--line);
  border-radius: 14px;
  background: #ffffff;
}

.engine-head {
  display: flex;
  align-items: center;
  gap: 7px;
}

.signal {
  width: 7px;
  height: 7px;
  flex: 0 0 auto;
  border-radius: 50%;
  color: #b0b9b3;
  background: currentColor;
}

.signal--online {
  color: var(--success);
}

.signal--degraded {
  color: var(--el-color-warning);
}

.signal--offline {
  color: var(--danger);
}

.signal--checking {
  color: var(--muted);
  animation: pulse-dot 1.8s ease-out infinite;
}

.engine-title {
  color: var(--text-soft);
  font-size: 11px;
  font-weight: 500;
}

.engine-state {
  margin-left: auto;
  color: var(--muted);
  font-size: 11px;
}

.engine-card--online .engine-state {
  color: var(--success);
}

.engine-card--degraded .engine-state {
  color: var(--el-color-warning);
}

.engine-card--offline .engine-state {
  color: var(--danger);
}

.engine-detail {
  margin-top: 6px;
  padding-left: 14px;
  color: var(--faint);
  font-size: 10px;
  line-height: 1.5;
}

.sidebar-footer {
  display: flex;
  justify-content: space-between;
  padding: 0 4px;
  color: var(--faint);
  font-size: 10px;
}

.main-area {
  min-width: 0;
}

.content-shell {
  width: 100%;
  max-width: 1360px;
  min-height: 100vh;
  margin: 0 auto;
  padding: 42px 48px 64px;
}

.content-shell--full {
  max-width: none;
  padding: 22px 24px 24px;
}

.mobile-header {
  display: none;
}

@media (max-width: 1120px) {
  .content-shell {
    padding: 34px 30px 54px;
  }
}

@media (max-width: 900px) {
  .app-frame {
    display: block;
  }

  .sidebar {
    display: none;
  }

  .mobile-header {
    position: sticky;
    top: 0;
    z-index: 30;
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 13px 20px;
    border-bottom: 1px solid var(--line);
    background: rgba(251, 252, 250, 0.92);
    backdrop-filter: blur(12px);
  }

  .brand--mobile {
    padding: 0;
    gap: 10px;
  }

  .brand--mobile :deep(.brand-mark) {
    width: 32px;
    height: 32px;
    border-radius: 10px;
  }

  .brand--mobile :deep(.brand-mark svg) {
    width: 22px;
    height: 22px;
  }

  .brand--mobile .brand-name {
    font-size: 16px;
  }

  .mobile-status {
    display: flex;
    align-items: center;
    gap: 6px;
    color: var(--muted);
    font-size: 11px;
  }

  .content-shell {
    min-height: auto;
    padding: 26px 20px 48px;
  }
}

@media (max-width: 560px) {
  .content-shell {
    padding: 22px 16px 42px;
  }
}
</style>