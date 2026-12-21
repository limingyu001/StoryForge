<script setup lang="ts">
import { computed, type Component } from 'vue'
import {
  ChatLineSquare,
  Collection,
  Film,
  FolderOpened,
} from '@element-plus/icons-vue'

import AssetLibraryPanel from '@/components/editor/AssetLibraryPanel.vue'
import AssetPool from '@/components/editor/AssetPool.vue'
import StoryboardPanel from '@/components/editor/StoryboardPanel.vue'
import TranscriptPanel from '@/components/editor/TranscriptPanel.vue'
import type { EditingAsset, EditingProject } from '@/types/editing'

export type LeftPanelTab = 'assets' | 'library' | 'storyboard' | 'transcript'

const props = withDefaults(
  defineProps<{
    tab: LeftPanelTab
    project: EditingProject | null
    busy: boolean
    uploading: boolean
    uploadProgress: number
    selectedAssetId: string | null
    linkAudio: boolean
    mode?: 'rail' | 'subtabs'
  }>(),
  { mode: 'rail' },
)

const isSubtabs = computed(() => props.mode === 'subtabs')

const emit = defineEmits<{
  (event: 'update:tab', value: LeftPanelTab): void
  (event: 'add', payload: { assetId: string; linkAudio: boolean }): void
  (event: 'select', assetId: string): void
  (event: 'update:linkAudio', value: boolean): void
  (event: 'upload', file: File): void
  (event: 'refresh'): void
  (event: 'delete', asset: EditingAsset): void
  (event: 'replace', payload: { assetId: string; file: File }): void
  (event: 'update-library', asset: EditingAsset): void
}>()

const tabs: Array<{ key: LeftPanelTab; label: string; icon: Component }> = [
  { key: 'assets', label: '素材', icon: FolderOpened },
  { key: 'library', label: '素材库', icon: Collection },
  { key: 'storyboard', label: '分镜', icon: Film },
  { key: 'transcript', label: '转录', icon: ChatLineSquare },
]
</script>

<template>
  <div class="left-panel-host" :class="{ 'left-panel-host--subtabs': isSubtabs }">
    <nav
      :class="isSubtabs ? 'left-subtabs' : 'left-rail'"
      role="tablist"
      aria-label="资源面板"
    >
      <button
        v-for="entry in tabs"
        :key="entry.key"
        type="button"
        role="tab"
        :aria-selected="tab === entry.key"
        :aria-label="entry.label"
        :title="entry.label"
        :class="{ active: tab === entry.key }"
        @click="emit('update:tab', entry.key)"
      >
        <el-icon :size="16"><component :is="entry.icon" /></el-icon>
        <span>{{ entry.label }}</span>
      </button>
    </nav>

    <div class="left-panel-body">
      <div v-show="tab === 'assets'" class="left-panel-pane">
        <AssetPool
          :project="project"
          :busy="busy"
          :uploading="uploading"
          :upload-progress="uploadProgress"
          :selected-asset-id="selectedAssetId"
          :link-audio="linkAudio"
          @add="emit('add', $event)"
          @select="emit('select', $event)"
          @update:link-audio="emit('update:linkAudio', $event)"
          @upload="emit('upload', $event)"
          @refresh="emit('refresh')"
          @delete="emit('delete', $event)"
          @replace="emit('replace', $event)"
          @update-library="emit('update-library', $event)"
        />
      </div>
      <div v-show="tab === 'library'" class="left-panel-pane">
        <AssetLibraryPanel />
      </div>
      <div v-show="tab === 'storyboard'" class="left-panel-pane">
        <StoryboardPanel />
      </div>
      <div v-show="tab === 'transcript'" class="left-panel-pane">
        <TranscriptPanel />
      </div>
    </div>
  </div>
</template>

<style scoped>
.left-panel-host {
  display: flex;
  min-height: 0;
  flex: 1 1 auto;
  overflow: hidden;
}

.left-rail {
  display: flex;
  width: 56px;
  flex: 0 0 56px;
  flex-direction: column;
  gap: 3px;
  padding: 9px 5px;
  background:
    linear-gradient(90deg, transparent, rgba(35, 28, 22, 0.04)),
    var(--paper-100);
  border-right: 1px solid var(--ed-line);
}

.left-rail button {
  position: relative;
  display: flex;
  min-height: 50px;
  flex: 0 0 auto;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 3px;
  padding: 6px 2px;
  color: var(--ink-500);
  background: transparent;
  border: 1px solid transparent;
  border-radius: 4px;
  font-size: 10px;
  line-height: 1.2;
}

.left-rail button:hover {
  color: var(--ink-900);
  background: rgba(252, 248, 238, 0.7);
}

.left-rail button.active {
  color: var(--ink-900);
  background: var(--paper-50);
  border-color: var(--ed-line-strong);
  box-shadow: 0 1px 2px rgba(35, 28, 22, 0.1);
  font-weight: 700;
}

.left-rail button.active::after {
  position: absolute;
  top: 8px;
  bottom: 8px;
  right: -5px;
  width: 3px;
  background: var(--thread-600);
  border-radius: 2px 0 0 2px;
  content: "";
}

.left-subtabs {
  display: flex;
  flex: 0 0 auto;
  gap: 3px;
  padding: 6px 8px;
  overflow-x: auto;
  background: var(--paper-100);
  border-bottom: 1px solid var(--ed-line);
  overscroll-behavior: contain;
}

.left-subtabs button {
  position: relative;
  display: inline-flex;
  min-height: 30px;
  flex: 1 0 auto;
  align-items: center;
  justify-content: center;
  gap: 5px;
  padding: 4px 10px;
  color: var(--ink-500);
  background: transparent;
  border: 1px solid transparent;
  border-radius: 4px;
  font-size: 11px;
  line-height: 1.2;
  white-space: nowrap;
  cursor: pointer;
  transition:
    color var(--dur-fast),
    background-color var(--dur-fast),
    border-color var(--dur-fast);
}

.left-subtabs button:hover {
  color: var(--ink-900);
  background: rgba(252, 248, 238, 0.7);
}

.left-subtabs button:focus-visible {
  outline: 2px solid var(--thread-600);
  outline-offset: -2px;
}

.left-subtabs button.active {
  color: var(--ink-900);
  background: var(--paper-50);
  border-color: var(--ed-line-strong);
  box-shadow: inset 0 -2px 0 var(--thread-600);
  font-weight: 700;
}

.left-panel-host--subtabs {
  flex-direction: column;
}

.left-panel-body {
  display: flex;
  min-width: 0;
  min-height: 0;
  flex: 1 1 auto;
  flex-direction: column;
  overflow: hidden;
  background: var(--ed-surface);
}

.left-panel-pane {
  display: flex;
  min-height: 0;
  flex: 1 1 auto;
  flex-direction: column;
  overflow-y: auto;
  overscroll-behavior: contain;
}

.left-panel-pane > :deep(*) {
  min-height: 0;
  flex: 1 1 auto;
}

@media (max-width: 1023px) {
  .left-panel-host {
    flex-direction: column;
  }

  .left-rail {
    width: auto;
    flex: 0 0 auto;
    flex-direction: row;
    gap: 2px;
    padding: 5px 6px;
    overflow-x: auto;
    border-right: 0;
    border-bottom: 1px solid var(--ed-line);
  }

  .left-rail button {
    min-width: 62px;
    min-height: 44px;
    flex: 0 0 auto;
    flex-direction: row;
    gap: 5px;
    padding: 4px 10px;
    font-size: 11px;
  }

  .left-rail button.active::after {
    top: auto;
    right: 10px;
    bottom: -5px;
    left: 10px;
    width: auto;
    height: 3px;
    border-radius: 2px 2px 0 0;
  }
}
</style>