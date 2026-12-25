<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { House, FolderOpened, Collection } from '@element-plus/icons-vue'
import SettingsGearIcon from '@/components/icons/SettingsGearIcon.vue'

/**
 * 竖屏底部导航栏：首页 / 我的项目 / 素材库 / 设置。
 * 横屏仍使用左侧 AppSidebar 与左下角设置齿轮。
 */
interface TabEntry {
  key: 'home' | 'projects' | 'library' | 'settings'
  label: string
  to: string
  icon: typeof House | typeof SettingsGearIcon
  /** 手绘齿轮图标自带 viewBox，按自定义 SVG 渲染。 */
  custom?: boolean
}

const tabs: TabEntry[] = [
  { key: 'home', label: '首页', to: '/', icon: House },
  { key: 'projects', label: '我的项目', to: '/projects', icon: FolderOpened },
  { key: 'library', label: '素材库', to: '/library', icon: Collection },
  { key: 'settings', label: '设置', to: '/settings', icon: SettingsGearIcon, custom: true },
]

const route = useRoute()
const router = useRouter()

/**
 * 底部 Tab 互为平级：切换时用 replace，不把每个 Tab 压进浏览器历史，
 * 这样返回键不会在四个 Tab 之间倒着跳（原生 APP 的 Tab 行为）。
 * 再点一次当前 Tab 等于「回到顶部」。
 */
function openTab(event: MouseEvent, tab: TabEntry): void {
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) return
  event.preventDefault()
  if (route.name === tab.key) {
    window.scrollTo({ top: 0, behavior: 'smooth' })
    return
  }
  void router.replace(tab.to)
}

const activeKey = computed(() => {
  if (route.name === 'projects' || route.name === 'project-detail') return 'projects'
  if (route.name === 'library') return 'library'
  if (route.name === 'settings') return 'settings'
  return 'home'
})
</script>

<template>
  <nav class="mobile-tabbar" aria-label="底部导航">
    <RouterLink
      v-for="tab in tabs"
      :key="tab.key"
      :to="tab.to"
      class="mobile-tabbar__item"
      :class="{ 'is-active': activeKey === tab.key }"
      :aria-current="activeKey === tab.key ? 'page' : undefined"
      @click="openTab($event, tab)"
    >
      <SettingsGearIcon v-if="tab.custom" class="mobile-tabbar__icon" />
      <el-icon v-else class="mobile-tabbar__icon"><component :is="tab.icon" /></el-icon>
      <span class="mobile-tabbar__label">{{ tab.label }}</span>
    </RouterLink>
  </nav>
</template>

<style scoped>
.mobile-tabbar {
  position: fixed;
  right: 0;
  bottom: 0;
  left: 0;
  z-index: 60;
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  padding-bottom: env(safe-area-inset-bottom, 0px);
  background-clip: padding-box;
  background: var(--paper-50);
  border-top: 1px solid rgba(35, 28, 22, 0.28);
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.7),
    0 -10px 22px -18px rgba(35, 28, 22, 0.7);
}

.mobile-tabbar__item {
  display: flex;
  min-height: 56px;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 3px;
  color: var(--ink-500);
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.02em;
  transition:
    color var(--dur-fast) var(--ease-paper),
    transform var(--motion-fast, 120ms) var(--motion-spring, cubic-bezier(0.34, 1.56, 0.64, 1));
}

/* 按下整格轻微缩一下 */
.mobile-tabbar__item:active {
  transform: scale(0.92);
}

.mobile-tabbar__icon {
  font-size: 20px;
}

.mobile-tabbar__item.is-active {
  color: var(--ink-900);
}

.mobile-tabbar__item.is-active .mobile-tabbar__icon {
  color: var(--thread-600);
}

/* 选中指示条：常驻但缩成 0 宽，选中时用带过冲的曲线弹出来 */
.mobile-tabbar__item::after {
  width: 18px;
  height: 2px;
  margin-top: 1px;
  background: var(--thread-600);
  border-radius: 2px;
  content: "";
  opacity: 0;
  transform: scaleX(0);
  transition:
    transform 220ms var(--motion-spring, cubic-bezier(0.34, 1.56, 0.64, 1)),
    opacity 160ms var(--ease-paper);
}

.mobile-tabbar__item.is-active::after {
  opacity: 1;
  transform: scaleX(1);
}
</style>
