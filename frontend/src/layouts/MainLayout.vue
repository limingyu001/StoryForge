<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'

import AppSidebar from '@/components/AppSidebar.vue'
import BrandMark from '@/components/BrandMark.vue'

const route = useRoute()
const isEditor = computed(() => route.name === 'project-editor')
/** 侧边栏只出现在声明了 meta.sidebar 的页面（主页、我的项目）。 */
const showSidebar = computed(() => route.meta.sidebar === true)
/** 项目片库在手机上把侧栏收成顶部导航，把整屏宽度留给作品卡片。 */
const useCompactNav = computed(() => route.name === 'projects')
</script>

<template>
  <div class="app-frame" :class="{ 'app-frame--editor': isEditor }">
    <header v-if="!isEditor" class="site-header">
      <div class="site-header__inner">
        <RouterLink to="/" class="brand" aria-label="StoryForge 首页">
          <BrandMark />
          <span class="brand__name">StoryForge</span>
        </RouterLink>
      </div>
    </header>

    <div class="site-body" :class="{ 'site-body--compact-nav': useCompactNav }">
      <AppSidebar v-if="showSidebar" />
      <main class="site-main">
        <RouterView v-slot="{ Component }">
          <component :is="Component" />
        </RouterView>
      </main>
    </div>
  </div>
</template>

<style scoped>
.app-frame {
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
  .site-header__inner {
    min-height: var(--topbar-h);
    padding: 0 14px;
  }

  .brand :deep(.brand-mark) {
    width: 30px;
    height: 30px;
  }

  .brand__name {
    font-size: 17px;
  }

  .site-body--compact-nav {
    flex-direction: column;
  }

  .site-body--compact-nav :deep(.app-sidebar) {
    position: sticky;
    top: var(--topbar-h);
    z-index: 35;
    width: 100%;
    height: auto;
    flex: 0 0 auto;
    padding: 0 10px;
    overflow-x: auto;
    overflow-y: hidden;
    border-right: 0;
    border-bottom: 1px solid rgba(35, 28, 22, 0.2);
    box-shadow: 0 8px 18px -16px rgba(35, 28, 22, 0.72);
    scrollbar-width: none;
  }

  .site-body--compact-nav :deep(.app-sidebar::-webkit-scrollbar) {
    display: none;
  }

  .site-body--compact-nav :deep(.app-sidebar__nav) {
    min-height: 48px;
    flex-direction: row;
    align-items: center;
    justify-content: space-between;
    gap: 4px;
  }

  .site-body--compact-nav :deep(.app-sidebar__list) {
    display: flex;
    align-items: center;
    gap: 2px;
  }

  .site-body--compact-nav :deep(.app-sidebar__item) {
    display: inline-flex;
    width: auto;
    min-height: 34px;
    align-items: center;
    padding: 0 11px;
    font-size: 12.5px;
    white-space: nowrap;
  }

  .site-body--compact-nav :deep(.app-sidebar__divider) {
    width: 1px;
    height: 20px;
    flex: 0 0 1px;
    margin: 0 6px;
    background: rgba(35, 28, 22, 0.2);
  }
}
</style>
