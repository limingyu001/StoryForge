<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { useProjectStore } from '@/stores/projects'

const route = useRoute()
const router = useRouter()
const projectStore = useProjectStore()

const tabs = [
  { key: 'home', label: '故事墙', to: { name: 'home' } },
  { key: 'projects', label: '我的项目', to: { name: 'projects' } },
  { key: 'settings', label: '设置', to: { name: 'settings' } },
] as const

const activeTab = computed(() => {
  if (route.name === 'settings') return 'settings'
  if (
    route.name === 'projects' ||
    route.name === 'project-detail' ||
    route.name === 'project-analysis' ||
    route.name === 'project-editor'
  ) {
    return 'projects'
  }
  return 'home'
})

function goTab(tab: (typeof tabs)[number]) {
  if (route.name !== tab.to.name) router.push(tab.to)
}

function openSpace() {
  const bridge = (window as unknown as { SFNative?: { openSpaceChooser?: () => void } }).SFNative
  bridge?.openSpaceChooser?.()
}

function handleResume() {
  // WebView timers can be throttled in background; re-fetch native state on every resume.
  void projectStore.loadProjects()
}

onMounted(() => window.addEventListener('storyforge:resume', handleResume))
onBeforeUnmount(() => window.removeEventListener('storyforge:resume', handleResume))
</script>

<template>
  <div class="android-shell">
    <header class="android-bar">
      <div class="android-brand">
        <span class="android-brand-mark" aria-hidden="true">S</span>
        <span class="android-brand-name">StoryForge <em>轻剪</em></span>
      </div>
      <div class="android-bar-right">
        <button
          v-if="route.name === 'home'"
          type="button"
          class="android-space-entry"
          @click="openSpace"
        >
          进入空间
        </button>
        <span class="android-bar-stage">P21</span>
      </div>
    </header>

    <main class="android-main">
      <RouterView />
    </main>

    <nav class="android-tabs" aria-label="主导航">
      <button
        v-for="tab in tabs"
        :key="tab.key"
        type="button"
        class="android-tab"
        :class="{ 'is-active': activeTab === tab.key }"
        :aria-current="activeTab === tab.key ? 'page' : undefined"
        @click="goTab(tab)"
      >
        <svg v-if="tab.key === 'home'" viewBox="0 0 24 24" aria-hidden="true">
          <rect x="3" y="3" width="8" height="8" rx="2" />
          <rect x="13" y="3" width="8" height="8" rx="2" />
          <rect x="3" y="13" width="8" height="8" rx="2" />
          <rect x="13" y="13" width="8" height="8" rx="2" />
        </svg>
        <svg v-else-if="tab.key === 'projects'" viewBox="0 0 24 24" aria-hidden="true">
          <path d="M3.5 7.5a2 2 0 0 1 2-2h4l2 2.2h7a2 2 0 0 1 2 2v8.8a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z" />
        </svg>
        <svg v-else viewBox="0 0 24 24" aria-hidden="true">
          <circle cx="12" cy="12" r="3.2" />
          <path d="M12 2.8v2.4M12 18.8v2.4M2.8 12h2.4M18.8 12h2.4M5.5 5.5l1.7 1.7M16.8 16.8l1.7 1.7M18.5 5.5l-1.7 1.7M7.2 16.8l-1.7 1.7" />
        </svg>
        <span>{{ tab.label }}</span>
      </button>
    </nav>
  </div>
</template>
