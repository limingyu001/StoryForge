<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'

import AppSidebar from '@/components/AppSidebar.vue'
import BrandMark from '@/components/BrandMark.vue'
import MobileTabBar from '@/components/MobileTabBar.vue'
import SettingsEntry from '@/components/SettingsEntry.vue'
import { usePortrait } from '@/composables/usePortrait'

const route = useRoute()
const { isPortrait } = usePortrait()

const isEditor = computed(() => route.name === 'project-editor')
/** 首页故事墙自己按 --tabbar-h 计算整屏高度，不再重复加底部内边距。 */
const isHome = computed(() => route.name === 'home')
/** 侧边栏只出现在声明了 meta.sidebar 的页面（首页、我的项目、设置）。 */
const isNavRoute = computed(() => route.meta.sidebar === true)
/** 横屏保留左侧导航栏；竖屏改为底部导航栏。 */
const showSidebar = computed(() => isNavRoute.value && !isPortrait.value)
const showTabBar = computed(() => isNavRoute.value && isPortrait.value)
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
        <RouterView v-slot="{ Component }">
          <component :is="Component" />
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
</style>
