<script setup lang="ts">
interface SidebarItem {
  key: string
  label: string
  /** 已实现的页面才给路由，其余先做占位，等待后续页面接入。 */
  to?: string
}

const primaryItems: SidebarItem[] = [
  { key: 'home', label: '首页', to: '/' },
  { key: 'projects', label: '我的项目', to: '/projects' },
  { key: 'library', label: '素材库', to: '/library' },
]

const trashItems: SidebarItem[] = [{ key: 'trash', label: '回收站' }]
</script>

<template>
  <aside class="app-sidebar" aria-label="侧边导航">
    <nav class="app-sidebar__nav">
      <ul class="app-sidebar__list">
        <li v-for="item in primaryItems" :key="item.key">
          <RouterLink
            v-if="item.to"
            :to="item.to"
            class="app-sidebar__item"
            exact-active-class="is-active"
          >
            {{ item.label }}
          </RouterLink>
          <button v-else type="button" class="app-sidebar__item">
            {{ item.label }}
          </button>
        </li>
      </ul>

      <hr class="app-sidebar__divider" />

      <ul class="app-sidebar__list">
        <li v-for="item in trashItems" :key="item.key">
          <button type="button" class="app-sidebar__item">
            {{ item.label }}
          </button>
        </li>
      </ul>
    </nav>
  </aside>
</template>

<style scoped>
/* 浅色纸面侧栏：只做导航，不抢软木板的主体。 */
.app-sidebar {
  position: sticky;
  top: var(--topbar-h);
  z-index: 30;
  display: flex;
  width: var(--sidebar-w);
  height: calc(100vh - var(--topbar-h));
  height: calc(100dvh - var(--topbar-h));
  flex: 0 0 var(--sidebar-w);
  flex-direction: column;
  align-self: flex-start;
  /* 底部留白给左下角的固定设置入口（44px + 14px 边距 + 间隙 + 安全区）。 */
  padding: 22px 14px calc(76px + env(safe-area-inset-bottom, 0px));
  overflow-y: auto;
  background: var(--paper-50);
  border-right: 1px solid rgba(35, 28, 22, 0.24);
  box-shadow: 10px 0 22px -22px rgba(35, 28, 22, 0.7);
  isolation: isolate;
}

.app-sidebar::before {
  position: absolute;
  inset: 0;
  z-index: -1;
  background-image: var(--grain);
  background-size: 160px 160px;
  content: "";
  mix-blend-mode: multiply;
  opacity: 0.045;
  pointer-events: none;
}

.app-sidebar__nav {
  display: flex;
  flex-direction: column;
  min-height: 0;
}

.app-sidebar__list {
  display: grid;
  gap: 4px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.app-sidebar__item {
  display: flex;
  width: 100%;
  min-height: 40px;
  align-items: center;
  padding: 0 12px;
  color: var(--ink-700);
  background: transparent;
  border: 1px solid transparent;
  border-radius: 3px;
  font-size: 14px;
  font-weight: 600;
  letter-spacing: 0.01em;
  text-align: left;
  transition:
    color var(--dur-fast) var(--ease-paper),
    background-color var(--dur-fast) var(--ease-paper),
    box-shadow var(--dur-fast) var(--ease-paper);
}

.app-sidebar__item:hover {
  color: var(--ink-900);
  background: rgba(35, 28, 22, 0.055);
}

.app-sidebar__item.is-active {
  color: var(--paper-50);
  background: var(--ink-900);
  box-shadow: 2px 2px 0 var(--thread-600);
}

.app-sidebar__item.is-active:hover {
  color: var(--paper-50);
  background: var(--ink-900);
}

.app-sidebar__divider {
  height: 1px;
  margin: 14px 4px;
  background: linear-gradient(90deg, rgba(35, 28, 22, 0.28), rgba(35, 28, 22, 0.06));
  border: 0;
}

@media (max-width: 900px) {
  .app-sidebar {
    padding: 18px 10px calc(76px + env(safe-area-inset-bottom, 0px));
  }

  .app-sidebar__item {
    min-height: 38px;
    padding: 0 10px;
    font-size: 13px;
  }
}
</style>
