<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { Files, MagicStick, VideoPlay } from '@element-plus/icons-vue'

import { getHealth } from '@/api/system'
import BrandMark from '@/components/BrandMark.vue'
import type { HealthResponse } from '@/types/project'

type ConnectionState = 'checking' | 'online' | 'degraded' | 'offline'

const health = ref<HealthResponse | null>(null)
const connectionState = ref<ConnectionState>('checking')
let healthTimer: number | undefined

const connectionLabel = computed(() => {
  switch (connectionState.value) {
    case 'online':
      return '运行中'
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
    return connectionState.value === 'offline' ? '请启动 FastAPI 服务' : '正在连接后端服务'
  }
  return `API v${health.value.version} · DB ${health.value.database === 'ok' ? 'OK' : 'ERR'}`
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
          <span class="brand-sub">AI EDITING STUDIO</span>
        </span>
      </RouterLink>

      <nav class="sidebar-nav" aria-label="主导航">
        <div class="nav-block">
          <p class="nav-label">工作空间</p>
          <RouterLink to="/" class="nav-link nav-link--active">
            <el-icon :size="17"><Files /></el-icon>
            <span>项目工作台</span>
            <span class="nav-marker" aria-hidden="true"></span>
          </RouterLink>
        </div>

        <div class="nav-block nav-block--upcoming">
          <p class="nav-label">即将开放</p>
          <div class="nav-link nav-link--disabled" aria-disabled="true">
            <el-icon :size="17"><MagicStick /></el-icon>
            <span>分析队列</span>
            <span class="soon-tag">SOON</span>
          </div>
          <div class="nav-link nav-link--disabled" aria-disabled="true">
            <el-icon :size="17"><VideoPlay /></el-icon>
            <span>渲染中心</span>
            <span class="soon-tag">SOON</span>
          </div>
        </div>
      </nav>

      <div class="sidebar-quote">
        <span class="quote-rule" aria-hidden="true"></span>
        <p>剪辑的下一站，<br />是故事。</p>
        <span class="quote-code">SF / 01</span>
      </div>

      <div class="sidebar-bottom">
        <div class="engine-card" :class="`engine-card--${connectionState}`">
          <div class="engine-head">
            <span class="signal" :class="`signal--${connectionState}`" aria-hidden="true"></span>
            <span class="engine-title">系统连接</span>
            <span class="engine-state">{{ connectionLabel }}</span>
          </div>
          <p class="engine-detail">{{ connectionDetail }}</p>
        </div>

        <div class="sidebar-footer">
          <span>STORYFORGE</span>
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
      <div class="content-shell">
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
  grid-template-columns: 252px minmax(0, 1fr);
}

.sidebar {
  position: sticky;
  top: 0;
  z-index: 20;
  display: flex;
  height: 100vh;
  flex-direction: column;
  padding: 28px 22px 22px;
  border-right: 1px solid var(--line);
  background:
    linear-gradient(180deg, rgba(237, 139, 85, 0.035), transparent 22%),
    rgba(9, 11, 14, 0.7);
  backdrop-filter: blur(18px);
}

.brand {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 2px 8px;
  border-radius: 12px;
}

.brand-text {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 3px;
}

.brand-name {
  font-family: var(--font-display);
  font-size: 19px;
  font-weight: 600;
  letter-spacing: -0.015em;
  line-height: 1.1;
}

.brand-sub {
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 8px;
  letter-spacing: 0.18em;
  line-height: 1.2;
}

.sidebar-nav {
  display: flex;
  flex-direction: column;
  gap: 30px;
  margin-top: 46px;
}

.nav-block {
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.nav-label {
  padding: 0 10px;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 9px;
  letter-spacing: 0.15em;
  text-transform: uppercase;
}

.nav-link {
  position: relative;
  display: flex;
  align-items: center;
  gap: 11px;
  min-height: 42px;
  padding: 0 11px;
  border: 1px solid transparent;
  border-radius: 10px;
  color: var(--muted);
  font-size: 13px;
  font-weight: 500;
  transition:
    color 160ms ease,
    background 160ms ease,
    border-color 160ms ease;
}

.nav-link--active {
  border-color: rgba(237, 139, 85, 0.14);
  color: var(--text);
  background:
    linear-gradient(90deg, rgba(237, 139, 85, 0.12), rgba(237, 139, 85, 0.025)),
    rgba(255, 255, 255, 0.015);
}

.nav-link--active :deep(.el-icon) {
  color: var(--ember);
}

.nav-marker {
  width: 4px;
  height: 4px;
  margin-left: auto;
  border-radius: 50%;
  background: var(--ember);
  box-shadow: 0 0 8px rgba(237, 139, 85, 0.7);
}

.nav-link--disabled {
  cursor: default;
  color: #575a61;
}

.soon-tag {
  margin-left: auto;
  padding: 2px 5px;
  border: 1px solid rgba(255, 255, 255, 0.06);
  border-radius: 4px;
  color: #4e5158;
  font-family: var(--font-mono);
  font-size: 7px;
  letter-spacing: 0.08em;
}

.sidebar-quote {
  position: relative;
  margin: auto 6px 28px;
  padding-top: 22px;
}

.quote-rule {
  display: block;
  width: 30px;
  height: 1px;
  margin-bottom: 13px;
  background: linear-gradient(90deg, var(--ember), transparent);
}

.sidebar-quote p {
  color: #7d7f85;
  font-family: var(--font-display);
  font-size: 15px;
  font-weight: 400;
  letter-spacing: 0.03em;
  line-height: 1.65;
}

.quote-code {
  display: block;
  margin-top: 12px;
  color: #45474d;
  font-family: var(--font-mono);
  font-size: 8px;
  letter-spacing: 0.14em;
}

.sidebar-bottom {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.engine-card {
  padding: 13px 14px 12px;
  border: 1px solid var(--line);
  border-radius: 12px;
  background: rgba(255, 255, 255, 0.018);
}

.engine-head {
  display: flex;
  align-items: center;
  gap: 8px;
}

.signal {
  width: 6px;
  height: 6px;
  flex: 0 0 auto;
  border-radius: 50%;
  color: #7f8289;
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
  font-family: var(--font-mono);
  font-size: 9px;
  letter-spacing: 0.04em;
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
  margin-top: 7px;
  padding-left: 14px;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 9px;
  letter-spacing: 0.015em;
}

.sidebar-footer {
  display: flex;
  justify-content: space-between;
  padding: 0 4px;
  color: #45474d;
  font-family: var(--font-mono);
  font-size: 8px;
  letter-spacing: 0.1em;
}

.main-area {
  position: relative;
  min-width: 0;
}

.main-area::before {
  position: fixed;
  top: 0;
  left: 252px;
  z-index: -1;
  width: 1px;
  height: 100vh;
  background: linear-gradient(180deg, rgba(237, 139, 85, 0.18), transparent 34%);
  content: "";
  pointer-events: none;
}

.content-shell {
  width: 100%;
  max-width: 1430px;
  min-height: 100vh;
  margin: 0 auto;
  padding: 46px 54px 64px;
}

.mobile-header {
  display: none;
}

@media (max-width: 1120px) {
  .content-shell {
    padding: 36px 32px 56px;
  }
}

@media (max-width: 900px) {
  .app-frame {
    display: block;
  }

  .sidebar {
    display: none;
  }

  .main-area::before {
    display: none;
  }

  .mobile-header {
    position: sticky;
    top: 0;
    z-index: 30;
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 14px 20px;
    border-bottom: 1px solid var(--line);
    background: rgba(8, 9, 12, 0.82);
    backdrop-filter: blur(18px);
  }

  .brand--mobile {
    padding: 0;
    gap: 10px;
  }

  .brand--mobile :deep(.brand-mark) {
    width: 32px;
    height: 32px;
    border-radius: 9px;
  }

  .brand--mobile :deep(.brand-mark svg) {
    width: 22px;
    height: 22px;
  }

  .brand--mobile .brand-name {
    font-size: 17px;
  }

  .mobile-status {
    display: flex;
    align-items: center;
    gap: 7px;
    color: var(--muted);
    font-family: var(--font-mono);
    font-size: 9px;
    letter-spacing: 0.05em;
  }

  .content-shell {
    min-height: auto;
    padding: 28px 20px 48px;
  }
}

@media (max-width: 560px) {
  .content-shell {
    padding: 24px 16px 42px;
  }
}
</style>