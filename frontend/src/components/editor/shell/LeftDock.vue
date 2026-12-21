<script setup lang="ts">
import LeftPanelHost from '@/components/editor/LeftPanelHost.vue'
import SubtitleCategoryPanel from '@/components/editor/shell/SubtitleCategoryPanel.vue'
import TransitionCategoryPanel from '@/components/editor/shell/TransitionCategoryPanel.vue'
import type { EditingAsset, EditingProject } from '@/types/editing'
import {
  LEFT_CATEGORIES,
  type AssetSubTab,
  type LeftCategory,
} from '@/utils/editorDock'

defineProps<{
  category: LeftCategory
  tab: AssetSubTab
  project: EditingProject | null
  busy: boolean
  uploading: boolean
  uploadProgress: number
  selectedAssetId: string | null
  linkAudio: boolean
  disabled: boolean
}>()

const emit = defineEmits<{
  (event: 'update:category', value: LeftCategory): void
  (event: 'update:tab', value: AssetSubTab): void
  (event: 'add', payload: { assetId: string; linkAudio: boolean }): void
  (event: 'select', assetId: string): void
  (event: 'update:linkAudio', value: boolean): void
  (event: 'upload', file: File): void
  (event: 'refresh'): void
  (event: 'delete', asset: EditingAsset): void
  (event: 'replace', payload: { assetId: string; file: File }): void
  (event: 'update-library', asset: EditingAsset): void
}>()

function gotoTranscript(): void {
  emit('update:category', 'assets')
  emit('update:tab', 'transcript')
}
</script>

<template>
  <div class="left-dock">
    <nav class="left-dock__categories" role="tablist" aria-label="素材分类">
      <button
        v-for="entry in LEFT_CATEGORIES"
        :key="entry.key"
        type="button"
        role="tab"
        class="left-dock__category"
        :class="{ 'is-active': category === entry.key }"
        :aria-selected="category === entry.key"
        :aria-label="entry.label"
        :title="entry.label"
        @click="emit('update:category', entry.key)"
      >
        {{ entry.label }}
      </button>
    </nav>

    <div class="left-dock__body">
      <LeftPanelHost
        v-if="category === 'assets'"
        mode="subtabs"
        :tab="tab"
        :project="project"
        :busy="busy"
        :uploading="uploading"
        :upload-progress="uploadProgress"
        :selected-asset-id="selectedAssetId"
        :link-audio="linkAudio"
        @update:tab="emit('update:tab', $event)"
        @add="emit('add', $event)"
        @select="emit('select', $event)"
        @update:link-audio="emit('update:linkAudio', $event)"
        @upload="emit('upload', $event)"
        @refresh="emit('refresh')"
        @delete="emit('delete', $event)"
        @replace="emit('replace', $event)"
        @update-library="emit('update-library', $event)"
      />
      <SubtitleCategoryPanel
        v-else-if="category === 'subtitle'"
        :disabled="disabled"
        @goto-transcript="gotoTranscript"
      />
      <TransitionCategoryPanel v-else :disabled="disabled" />
    </div>
  </div>
</template>

<style scoped>
.left-dock {
  display: flex;
  min-width: 0;
  min-height: 0;
  flex: 1 1 auto;
  flex-direction: column;
  overflow: hidden;
  background: var(--ed-surface);
}

.left-dock__categories {
  display: flex;
  flex: 0 0 auto;
  gap: 2px;
  padding: 6px 8px;
  background: var(--paper-100);
  border-bottom: 1px solid var(--ed-line);
}

.left-dock__category {
  display: inline-flex;
  min-height: 30px;
  flex: 1 1 0;
  align-items: center;
  justify-content: center;
  padding: 4px 10px;
  color: var(--ink-500);
  background: transparent;
  border: 1px solid transparent;
  border-radius: 4px;
  font-size: 12px;
  white-space: nowrap;
  cursor: pointer;
  transition:
    color var(--dur-fast),
    background-color var(--dur-fast),
    border-color var(--dur-fast);
}

.left-dock__category:hover {
  color: var(--ink-900);
  background: rgba(252, 248, 238, 0.7);
}

.left-dock__category:focus-visible {
  outline: 2px solid var(--thread-600);
  outline-offset: -2px;
}

.left-dock__category.is-active {
  color: var(--ink-900);
  background: var(--paper-50);
  border-color: var(--ed-line-strong);
  box-shadow: inset 0 -2px 0 var(--thread-600);
  font-weight: 700;
}

.left-dock__body {
  display: flex;
  min-width: 0;
  min-height: 0;
  flex: 1 1 auto;
  flex-direction: column;
  overflow: hidden;
  background: var(--ed-surface);
}

.left-dock__body > :deep(*) {
  min-width: 0;
  min-height: 0;
  flex: 1 1 auto;
}
</style>
