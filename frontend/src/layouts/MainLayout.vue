<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import AppSidebar from '@/components/AppSidebar.vue'
import BrandMark from '@/components/BrandMark.vue'
import MobileTabBar from '@/components/MobileTabBar.vue'
import SettingsEntry from '@/components/SettingsEntry.vue'
import { usePortrait } from '@/composables/usePortrait'
import { pageTransition } from '@/router/pageTransitions'

const route = useRoute()
const router = useRouter()
const { isPortrait } = usePortrait()

const isEditor = computed(() => route.name === 'project-editor')
/** 首页故事墙自己按 --tabbar-h 计算整屏高度，不再重复加底部内边距。 */
const isHome = computed(() => route.name === 'home')
/** 侧边栏只出现在声明了 meta.sidebar 的页面（首页、我的项目、设置）。 */
const isNavRoute = computed(() => route.meta.sidebar === true)
/** 横屏保留左侧导航栏；竖屏改为底部导航栏。 */
const showSidebar = computed(() => isNavRoute.value && !isPortrait.value)
const showTabBar = computed(() => isNavRoute.value && isPortrait.value)

/* ── 手机端原生风格转场 ─────────────────────────────────────────────
   方向由 router/pageTransitions 按历史栈位置与路由层级判定；
   桌面宽屏不做动画（name=none，没有任何 CSS 规则匹配）。 */
const transitionName = computed(() =>
  isPortrait.value && pageTransition.value !== 'none' ? `page-${pageTransition.value}` : 'none',
)

/* ── 左边缘右滑返回（原生返回手势） ─────────────────────────────────
   只在竖屏、非 Tab 根页面、且历史里确实有上一页时生效；
   只接管「从屏幕左 24px 内起手 + 以横向为主」的拖动，竖滑不受影响。 */
const EDGE_ZONE_PX = 24
const BACK_TRIGGER_PX = 88

const dragging = ref(false)
const settling = ref(false)
const dragX = ref(0)
let touch: { id: number; startX: number; startY: number; started: boolean } | null = null
let settleTimer: ReturnType<typeof setTimeout> | undefined

function canSwipeBack(): boolean {
  if (!isPortrait.value) return false
  if (route.meta.tab === true || isNavRoute.value) return false
  if (isEditor.value || route.name === 'not-found') return false
  const state = window.history.state as { back?: string | null } | null
  return Boolean(state?.back)
}

function onTouchStart(event: TouchEvent): void {
  if (event.touches.length !== 1) return
  if (!canSwipeBack()) return
  const point = event.touches[0]
  if (point.clientX > EDGE_ZONE_PX) return
  touch = { id: point.identifier, startX: point.clientX, startY: point.clientY, started: false }
  dragX.value = 0
}

function onTouchMove(event: TouchEvent): void {
  const current = touch
  if (!current) return
  const point = Array.from(event.touches).find((item) => item.identifier === current.id)
  if (!point) return
  const dx = point.clientX - current.startX
  const dy = point.clientY - current.startY
  if (!current.started) {
    // 竖向为主或者还没往右挪够，就当作滚动，不抢手势
    if (Math.abs(dy) > Math.abs(dx) || dx < 8) return
    current.started = true
    dragging.value = true
  }
  if (event.cancelable) event.preventDefault()
  dragX.value = Math.max(0, dx)
}

function finishSwipe(commit: boolean): void {
  const started = touch?.started ?? false
  touch = null
  if (!started) return
  dragging.value = false
  if (commit) {
    dragX.value = 0
    settling.value = false
    void router.back()
    return
  }
  // 没到阈值：弹回原位
  settling.value = true
  dragX.value = 0
  if (settleTimer) clearTimeout(settleTimer)
  settleTimer = setTimeout(() => {
    settling.value = false
  }, 220)
}

function onTouchEnd(): void {
  if (!touch) return
  finishSwipe(touch.started && dragX.value >= BACK_TRIGGER_PX)
}

function onTouchCancel(): void {
  finishSwipe(false)
}

onMounted(() => {
  window.addEventListener('touchstart', onTouchStart, { passive: true })
  window.addEventListener('touchmove', onTouchMove, { passive: false })
  window.addEventListener('touchend', onTouchEnd, { passive: true })
  window.addEventListener('touchcancel', onTouchCancel, { passive: true })
})

onBeforeUnmount(() => {
  window.removeEventListener('touchstart', onTouchStart)
  window.removeEventListener('touchmove', onTouchMove)
  window.removeEventListener('touchend', onTouchEnd)
  window.removeEventListener('touchcancel', onTouchCancel)
  if (settleTimer) clearTimeout(settleTimer)
})

const pageClass = computed(() => ({
  'page-dragging': dragging.value,
  'page-settling': settling.value,
}))

const pageStyle = computed(() => {
  if (!dragging.value && !settling.value) return undefined
  return {
    transform: `translate3d(${dragX.value}px, 0, 0)`,
    ...(dragging.value ? { transition: 'none' } : {}),
  }
})
</script>

<template>
  <div
    class="app-frame"
    :class="{
      'app-frame--editor': isEditor,
      'app-frame--portrait': showTabBar,
      'app-frame--home': isHome,
    }"
  >
    <header v-if="!isEditor" class="site-header">
      <div class="site-header__inner">
        <RouterLink to="/" class="brand" aria-label="StoryForge 首页">
          <BrandMark />
          <span class="brand__name">StoryForge</span>
        </RouterLink>
      </div>
    </header>

    <div class="site-body">
      <AppSidebar v-if="showSidebar" />
      <main class="site-main">
        <RouterView v-slot="{ Component, route: current }">
          <Transition :name="transitionName" :css="transitionName !== 'none'">
            <component
              :is="Component"
              :key="current.path"
              :class="pageClass"
              :style="pageStyle"
            />
          </Transition>
        </RouterView>
      </main>
    </div>

    <SettingsEntry v-if="showSidebar" />
    <MobileTabBar v-if="showTabBar" />
  </div>
</template>

<style scoped>
.app-frame {
  --tabbar-h: 0px;

  display: flex;
  min-height: 100vh;
  flex-direction: column;
  color: var(--ink-900);
  background-color: var(--cork-500);
  background-image:
    radial-gradient(circle at 18% 12%, rgba(255, 231, 189, 0.25), transparent 46%),
    radial-gradient(circle at 82% 86%, rgba(84, 52, 26, 0.28), transparent 52%),
    var(--grain);
  background-size: auto, auto, 170px 170px;
}

.app-frame--editor {
  height: 100dvh;
  overflow: hidden;
  background: var(--ed-bg);
}

/* 竖屏：没有侧栏，故事墙/桌子按 --sidebar-w=0 铺满，底部给导航栏留出高度。 */
.app-frame--portrait {
  --tabbar-h: calc(56px + env(safe-area-inset-bottom, 0px));
  --sidebar-w: 0px;
}

/* 首页故事墙按整屏高度自己扣掉底栏；其余页面用底部内边距给固定底栏让位。 */
.app-frame--portrait:not(.app-frame--home) .site-main {
  padding-bottom: var(--tabbar-h);
}

/* 顶栏整条盖在侧边栏上方：横向贯穿整个窗口，品牌只占左侧。 */
.site-header {
  position: sticky;
  top: 0;
  z-index: 40;
  background: var(--paper-100);
  /* 底边细线用 inset 阴影画：不占布局高度，顶栏高度严格等于 --topbar-h，
     整屏页面（故事墙）的高度才对得上视口，不会多出 1px 撑出滚动条。 */
  box-shadow:
    inset 0 -1px 0 rgba(35, 28, 22, 0.28),
    0 6px 18px -14px rgba(35, 28, 22, 0.5);
}

.site-header::after {
  position: absolute;
  right: 0;
  bottom: -3px;
  left: 0;
  height: 6px;
  background-image: var(--grain);
  background-size: 160px 160px;
  content: "";
  mix-blend-mode: multiply;
  opacity: 0.06;
  pointer-events: none;
}

.site-header__inner {
  display: flex;
  min-height: var(--topbar-h);
  align-items: center;
  padding: 0 28px;
}

.brand {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 10px;
  color: var(--ink-900);
}

.brand :deep(.brand-mark) {
  width: 34px;
  height: 34px;
  color: var(--paper-50);
  background: var(--ink-900);
  border-radius: 3px;
  box-shadow: 2px 2px 0 rgba(182, 58, 46, 0.9);
}

.brand :deep(.brand-mark svg) {
  width: 20px;
  height: 20px;
}

.brand__name {
  font-family: var(--font-display);
  font-size: 19px;
  font-weight: 700;
  letter-spacing: -0.01em;
  line-height: 1.1;
}

.site-body {
  display: flex;
  min-width: 0;
  min-height: 0;
  flex: 1 1 auto;
  align-items: stretch;
}

.site-main {
  min-width: 0;
  min-height: 0;
  flex: 1 1 auto;
}

@media (max-width: 767px) {
  .site-header {
    padding-top: env(safe-area-inset-top, 0px);
  }

  .site-header__inner {
    min-height: calc(var(--topbar-h) - env(safe-area-inset-top, 0px));
    padding: 0 14px;
  }

  /* 触控目标 ≥44px：品牌链接整块可点 */
  .brand {
    min-height: 44px;
    padding-right: 8px;
  }

  .brand :deep(.brand-mark) {
    width: 30px;
    height: 30px;
  }

  .brand__name {
    font-size: 17px;
  }
}

/* ── 手机端页面转场（桌面 name=none，不匹配任何规则） ───────────────── */
.site-main {
  position: relative;
  /* 滑入滑出时的横向位移不撑出滚动条；clip 不建立滚动容器，页面里的 sticky 仍然有效 */
  overflow: clip;
}

.page-push-enter-active,
.page-push-leave-active,
.page-pop-enter-active,
.page-pop-leave-active,
.page-fade-enter-active,
.page-fade-leave-active {
  will-change: transform, opacity;
}

/* push：新页从右滑入，旧页向左退让并压暗 */
.page-push-enter-active {
  z-index: 2;
  transition:
    transform 0.3s var(--ease-paper),
    opacity 0.3s var(--ease-paper);
}

.page-push-leave-active {
  position: absolute;
  inset: 0;
  z-index: 1;
  width: 100%;
  transition:
    transform 0.3s var(--ease-paper),
    opacity 0.3s var(--ease-paper);
}

.page-push-enter-from {
  transform: translate3d(100%, 0, 0);
}

.page-push-leave-to {
  transform: translate3d(-22%, 0, 0);
  opacity: 0.55;
}

/* pop：当前页向右滑出，上一级从左侧回来 */
.page-pop-enter-active {
  z-index: 1;
  transition:
    transform 0.3s var(--ease-paper),
    opacity 0.3s var(--ease-paper);
}

.page-pop-leave-active {
  position: absolute;
  inset: 0;
  z-index: 2;
  width: 100%;
  transition:
    transform 0.3s var(--ease-paper),
    opacity 0.3s var(--ease-paper);
}

.page-pop-enter-from {
  transform: translate3d(-22%, 0, 0);
  opacity: 0.55;
}

.page-pop-leave-to {
  transform: translate3d(100%, 0, 0);
}

/* fade：底部 Tab 之间平级切换 */
.page-fade-enter-active,
.page-fade-leave-active {
  transition: opacity 0.18s var(--ease-paper);
}

.page-fade-leave-active {
  position: absolute;
  inset: 0;
  width: 100%;
}

.page-fade-enter-from,
.page-fade-leave-to {
  opacity: 0;
}

/* 左边缘拖动中：跟手平移 + 右侧投影；松手没到阈值时回弹 */
.page-dragging {
  box-shadow: -16px 0 32px -22px rgba(35, 28, 22, 0.65);
}

.page-settling {
  transition: transform 0.2s var(--ease-paper);
}
</style>
