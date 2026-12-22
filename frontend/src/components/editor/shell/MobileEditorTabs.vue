<script setup lang="ts">
import type { Component } from 'vue'
import { ChatLineSquare, EditPen, FolderOpened, Setting, Switch } from '@element-plus/icons-vue'

type MobileEditorTabKey = 'assets' | 'subtitle' | 'transition' | 'edit' | 'ai'

interface MobileEditorTabEntry {
  key: MobileEditorTabKey
  label: string
  icon: Component
}

defineProps<{
  active: MobileEditorTabKey | null
}>()

const emit = defineEmits<{
  (event: 'toggle', tab: MobileEditorTabKey): void
}>()

const tabs: MobileEditorTabEntry[] = [
  { key: 'assets', label: '素材', icon: FolderOpened },
  { key: 'subtitle', label: '字幕', icon: EditPen },
  { key: 'transition', label: '转场', icon: Switch },
  { key: 'edit', label: '编辑', icon: Setting },
  { key: 'ai', label: 'AI', icon: ChatLineSquare },
]
</script>

<template>
  <nav class="mobile-editor-tabs" aria-label="剪辑面板">
    <button
      v-for="entry in tabs"
      :key="entry.key"
      type="button"
      class="mobile-editor-tabs__item"
      :class="{ 'is-active': active === entry.key }"
      :aria-expanded="active === entry.key"
      :aria-label="entry.label"
      :aria-current="active === entry.key ? 'page' : undefined"
      :title="entry.label"
      @click="emit('toggle', entry.key)"
    >
      <el-icon :size="17"><component :is="entry.icon" /></el-icon>
      <span>{{ entry.label }}</span>
    </button>
  </nav>
</template>

<style scoped>
.mobile-editor-tabs {
  display: flex;
  height: calc(56px + env(safe-area-inset-bottom));
  flex: 0 0 auto;
  gap: 2px;
  box-sizing: border-box;
  padding: 0 4px env(safe-area-inset-bottom);
  overflow-x: auto;
  background: var(--paper-50);
  border-top: 1px solid var(--ed-line-strong);
  scrollbar-width: none;
}

.mobile-editor-tabs::-webkit-scrollbar {
  display: none;
}

.mobile-editor-tabs__item {
  position: relative;
  display: flex;
  min-width: 56px;
  min-height: 56px;
  flex: 1 0 56px;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 2px;
  padding: 4px 4px 6px;
  color: var(--ink-500);
  background: transparent;
  border: 0;
  font-family: var(--font-body);
  font-size: 11px;
  line-height: 1.2;
  white-space: nowrap;
  cursor: pointer;
}

.mobile-editor-tabs__item.is-active {
  color: var(--ink-900);
  font-weight: 700;
}

.mobile-editor-tabs__item.is-active::after {
  position: absolute;
  right: 12px;
  bottom: 3px;
  left: 12px;
  height: 2px;
  background: var(--thread-600);
  border-radius: 2px;
  content: "";
}

.mobile-editor-tabs__item:active {
  color: var(--thread-600);
}

.mobile-editor-tabs__item:focus-visible {
  outline: 2px solid var(--thread-600);
  outline-offset: -4px;
}
</style>
