<script setup lang="ts">
import { computed, type Component } from 'vue'
import {
  Clock,
  EditPen,
  Film,
  Grid,
  MagicStick,
  Picture,
  Star,
  Switch,
} from '@element-plus/icons-vue'

import ClipInspector from '@/components/editor/ClipInspector.vue'
import EffectInspector from '@/components/editor/EffectInspector.vue'
import FilterInspector from '@/components/editor/FilterInspector.vue'
import OverlayInspector from '@/components/editor/OverlayInspector.vue'
import TextInspector from '@/components/editor/TextInspector.vue'
import TrackInspector from '@/components/editor/TrackInspector.vue'
import TransitionInspector from '@/components/editor/TransitionInspector.vue'
import VersionPanel from '@/components/editor/VersionPanel.vue'
import type { EditingAsset, EditingItem } from '@/types/editing'

export type InspectorTab =
  | 'clip'
  | 'filter'
  | 'effect'
  | 'subtitle'
  | 'overlay'
  | 'transition'
  | 'track'
  | 'versions'

const props = defineProps<{
  tab: InspectorTab
  item: EditingItem | null
  asset: EditingAsset | null
  fps: number
  playheadMs: number
  disabled: boolean
  trackType: 'video' | 'audio' | 'subtitle' | 'overlay' | null
  linked: boolean
}>()

const emit = defineEmits<{
  (event: 'update:tab', value: InspectorTab): void
  (event: 'split'): void
  (event: 'delete'): void
  (event: 'unlink'): void
}>()

const tabs: Array<{ key: InspectorTab; label: string; icon: Component }> = [
  { key: 'clip', label: '片段', icon: Film },
  { key: 'filter', label: '滤镜', icon: MagicStick },
  { key: 'effect', label: '效果', icon: Star },
  { key: 'subtitle', label: '文字', icon: EditPen },
  { key: 'overlay', label: '叠加', icon: Picture },
  { key: 'transition', label: '转场', icon: Switch },
  { key: 'track', label: '轨道', icon: Grid },
  { key: 'versions', label: '版本', icon: Clock },
]

const selectionHint = computed(() => {
  const item = props.item
  if (!item) {
    if (props.tab === 'versions') return '版本、检查点与变更流'
    if (props.tab === 'track') return '轨道状态与标记'
    return '未选择对象 · 点时间线上的片段'
  }
  if (item.kind === 'clip') {
    const assetName = props.asset?.name
    return assetName ? `片段 · ${assetName}` : '片段'
  }
  if (item.kind === 'text') {
    const preview = item.text.content.trim().slice(0, 18)
    return preview ? `文字 · ${preview}` : '文字片段'
  }
  return '叠加片段'
})
</script>

<template>
  <div class="inspector-host">
    <nav class="inspector-tabs" role="tablist" aria-label="检查器类型">
      <button
        v-for="entry in tabs"
        :key="entry.key"
        type="button"
        role="tab"
        :aria-selected="tab === entry.key"
        :aria-label="entry.label"
        :title="entry.label"
        class="inspector-tab"
        :class="{ active: tab === entry.key }"
        @click="emit('update:tab', entry.key)"
      >
        <el-icon :size="12"><component :is="entry.icon" /></el-icon>
        <span>{{ entry.label }}</span>
      </button>
    </nav>

    <div class="inspector-pane">
      <header class="inspector-pane__head" :title="selectionHint">
        <span class="inspector-pane__kicker">INSPECTOR</span>
        <strong>{{ selectionHint }}</strong>
      </header>
      <div class="inspector-body">
        <ClipInspector
          v-if="tab === 'clip'"
          :item="item"
          :asset="asset"
          :fps="fps"
          :playhead-ms="playheadMs"
          :disabled="disabled"
          :track-type="trackType"
          :linked="linked"
          @split="emit('split')"
          @delete="emit('delete')"
          @unlink="emit('unlink')"
        />
        <FilterInspector v-else-if="tab === 'filter'" />
        <EffectInspector v-else-if="tab === 'effect'" />
        <TextInspector v-else-if="tab === 'subtitle'" />
        <OverlayInspector v-else-if="tab === 'overlay'" />
        <TransitionInspector v-else-if="tab === 'transition'" />
        <TrackInspector v-else-if="tab === 'track'" />
        <VersionPanel v-else />
      </div>
    </div>
  </div>
</template>

<style scoped>
.inspector-host {
  display: flex;
  min-width: 0;
  min-height: 0;
  flex: 1 1 auto;
  flex-direction: column;
  overflow: hidden;
  container-type: inline-size;
}

/* 横向紧凑标签条：给内容腾回左侧那 54px 竖栏的宽度。 */
.inspector-tabs {
  display: flex;
  flex: 0 0 auto;
  align-items: stretch;
  gap: 2px;
  padding: 4px 6px;
  overflow-x: auto;
  background: var(--paper-100);
  border-bottom: 1px solid var(--ed-line);
  scrollbar-width: none;
}

.inspector-tabs::-webkit-scrollbar {
  display: none;
}

.inspector-tab {
  position: relative;
  display: inline-flex;
  min-width: 0;
  min-height: 24px;
  flex: 1 0 auto;
  align-items: center;
  justify-content: center;
  gap: 4px;
  padding: 2px 6px;
  color: var(--ink-500);
  background: transparent;
  border: 1px solid transparent;
  border-radius: 3px;
  font-size: 10px;
  line-height: 1.2;
  white-space: nowrap;
}

.inspector-tab:hover {
  color: var(--ink-900);
  background: rgba(252, 248, 238, 0.7);
}

.inspector-tab.active {
  color: var(--ink-900);
  background: var(--paper-50);
  border-color: var(--ed-line-strong);
  box-shadow: inset 0 -2px 0 var(--thread-600);
  font-weight: 700;
}

/* 柱子窄的时候只留文字，宽时才显示图标。 */
.inspector-tab :deep(.el-icon) {
  display: none;
}

@container (min-width: 430px) {
  .inspector-tab :deep(.el-icon) {
    display: inline-flex;
  }
}

.inspector-pane {
  display: flex;
  min-width: 0;
  min-height: 0;
  flex: 1 1 auto;
  flex-direction: column;
  background: var(--ed-surface);
}

.inspector-pane__head {
  display: flex;
  min-height: 24px;
  flex: 0 0 auto;
  align-items: center;
  gap: 6px;
  padding: 2px 8px;
  overflow: hidden;
  border-bottom: 1px solid var(--ed-line);
  background: var(--ed-surface-2);
}

.inspector-pane__kicker {
  display: none;
  color: var(--ink-300);
  font-family: var(--font-mono);
  font-size: 8px;
  letter-spacing: 0.14em;
}

.inspector-pane__head strong {
  min-width: 0;
  overflow: hidden;
  color: var(--ink-900);
  font-size: 10.5px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.inspector-body {
  min-height: 0;
  flex: 1 1 auto;
  overflow-y: auto;
  overscroll-behavior: contain;
}

@container (min-width: 430px) {
  .inspector-pane__kicker {
    display: inline;
  }
}
</style>
