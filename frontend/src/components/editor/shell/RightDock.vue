<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'

import AgentPanel from '@/components/editor/AgentPanel.vue'
import InspectorHost, { type InspectorTab } from '@/components/editor/InspectorHost.vue'
import { useAgentStore } from '@/stores/agent'
import type { AgentKeepDraftResult } from '@/types/agent'
import type { EditingAsset, EditingItem, TrackType } from '@/types/editing'
import {
  RIGHT_DOCK_DEFAULT_RATIO,
  RIGHT_DOCK_STORAGE_KEY,
  clampDockRatio,
  readDockRatio,
  rightDockStyleFor,
  writeDockRatio,
} from '@/utils/editorDock'

defineProps<{
  projectId: string
  agentAssetsById: Record<string, { name: string }>
  selectedItemIds: string[]
  playheadMs: number
  selectedItemLabel: string
  tab: InspectorTab
  item: EditingItem | null
  asset: EditingAsset | null
  fps: number
  inspectorDisabled: boolean
  trackType: TrackType | null
  linked: boolean
  draftMode: boolean
}>()

const emit = defineEmits<{
  (event: 'update:tab', value: InspectorTab): void
  (event: 'split'): void
  (event: 'delete'): void
  (event: 'unlink'): void
  (event: 'agent-completed'): void
  (event: 'kept', result: AgentKeepDraftResult): void
  (event: 'toggle-draft'): void
}>()

const agent = useAgentStore()
const rootRef = ref<HTMLElement | null>(null)
const ratio = ref(readDockRatio(RIGHT_DOCK_STORAGE_KEY, RIGHT_DOCK_DEFAULT_RATIO))
const dragging = ref(false)

const agentStatusLabels: Record<string, string> = {
  idle: '待命',
  queued: '排队中',
  running: '剪辑中',
  cancelling: '正在停止',
  awaiting_user: '等你的回答',
  completed: '已完成',
  partial: '部分完成',
  blocked: '需要处理',
  failed: '失败',
  cancelled: '已停止',
}
const agentStatusLabel = computed(() => agentStatusLabels[agent.status] ?? '待命')

const topStyle = computed(() => rightDockStyleFor(ratio.value))
const bottomStyle = computed(() => ({ flexGrow: 1 - clampDockRatio(ratio.value) }))

function applyRatio(next: number): void {
  const clamped = clampDockRatio(next)
  if (clamped === ratio.value) return
  ratio.value = clamped
  writeDockRatio(RIGHT_DOCK_STORAGE_KEY, clamped)
}

function ratioFromPointer(event: PointerEvent): number | null {
  const root = rootRef.value
  if (!root) return null
  const rect = root.getBoundingClientRect()
  if (rect.height <= 0) return null
  return (event.clientY - rect.top) / rect.height
}

function onPointerMove(event: PointerEvent): void {
  if (!dragging.value) return
  const next = ratioFromPointer(event)
  if (next !== null) applyRatio(next)
}

function stopDragging(): void {
  if (!dragging.value) return
  dragging.value = false
  window.removeEventListener('pointermove', onPointerMove)
  window.removeEventListener('pointerup', stopDragging)
  window.removeEventListener('pointercancel', stopDragging)
}

function startDragging(event: PointerEvent): void {
  event.preventDefault()
  dragging.value = true
  window.addEventListener('pointermove', onPointerMove)
  window.addEventListener('pointerup', stopDragging)
  window.addEventListener('pointercancel', stopDragging)
}

function nudgeRatio(delta: number): void {
  applyRatio(ratio.value + delta)
}

onBeforeUnmount(stopDragging)
</script>

<template>
  <div ref="rootRef" class="right-dock">
    <section
      class="right-dock__block right-dock__block--agent"
      :style="topStyle"
      aria-label="AI 导演"
    >
      <header class="right-dock__head">
        <span class="right-dock__badge" aria-hidden="true">AI</span>
        <strong class="right-dock__title">AI 导演</strong>
        <span class="right-dock__state" :class="`right-dock__state--${agent.status}`">
          {{ agentStatusLabel }}
        </span>
      </header>
      <div class="right-dock__body">
        <AgentPanel
          v-if="projectId"
          :project-id="projectId"
          :assets-by-id="agentAssetsById"
          :selected-item-ids="selectedItemIds"
          :playhead-ms="playheadMs"
          :selected-item-label="selectedItemLabel"
          :draft-mode="draftMode"
          @completed="emit('agent-completed')"
          @kept="emit('kept', $event)"
          @toggle-draft="emit('toggle-draft')"
        />
      </div>
    </section>

    <div
      class="right-dock__divider"
      :class="{ 'right-dock__divider--dragging': dragging }"
      role="separator"
      aria-orientation="horizontal"
      aria-label="拖动调整 AI 导演与检查器的高度"
      :aria-valuenow="Math.round(ratio * 100)"
      aria-valuemin="22"
      aria-valuemax="78"
      tabindex="0"
      @pointerdown="startDragging"
      @keydown.up.prevent="nudgeRatio(0.04)"
      @keydown.down.prevent="nudgeRatio(-0.04)"
    ><span class="right-dock__grip" aria-hidden="true"></span></div>

    <section
      class="right-dock__block right-dock__block--inspector"
      :style="bottomStyle"
      aria-label="检查器"
    >
      <div class="right-dock__body right-dock__body--inspector">
        <InspectorHost
          :tab="tab"
          :item="item"
          :asset="asset"
          :fps="fps"
          :playhead-ms="playheadMs"
          :disabled="inspectorDisabled"
          :track-type="trackType"
          :linked="linked"
          @update:tab="emit('update:tab', $event)"
          @split="emit('split')"
          @delete="emit('delete')"
          @unlink="emit('unlink')"
        />
      </div>
    </section>
  </div>
</template>

<style scoped>
.right-dock {
  display: flex;
  min-width: 0;
  min-height: 0;
  flex: 1 1 auto;
  flex-direction: column;
  overflow: hidden;
  background: var(--ed-surface);
}

.right-dock__block {
  display: flex;
  min-height: 0;
  flex: 1 1 0;
  flex-direction: column;
  overflow: hidden;
  background: var(--ed-surface);
}

/* 右栏宽度由拖拽决定，和视口无关，所以 AI 面板的双列/单列布局按容器宽度判断。 */
.right-dock__block--agent {
  container-type: inline-size;
}

.right-dock__head {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 6px;
  min-height: 26px;
  padding: 0 8px;
  background: var(--ed-surface-2);
  border-bottom: 1px solid var(--ed-line);
}

.right-dock__badge {
  display: inline-grid;
  height: 18px;
  padding: 0 5px;
  place-items: center;
  color: var(--paper-50);
  background: var(--ink-900);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 8px;
  letter-spacing: 0.08em;
}

.right-dock__title {
  flex: 0 0 auto;
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 12px;
  font-weight: 700;
  white-space: nowrap;
}

.right-dock__state {
  margin-left: auto;
  padding: 1px 7px;
  color: var(--ink-700);
  background: var(--paper-50);
  border: 1px solid var(--ed-line-strong);
  border-radius: 999px;
  font-family: var(--font-mono);
  font-size: 9px;
  white-space: nowrap;
}

.right-dock__state--running,
.right-dock__state--queued,
.right-dock__state--cancelling {
  color: var(--thread-700);
  background: var(--thread-100);
  border-color: rgba(182, 58, 46, 0.45);
}

.right-dock__state--awaiting_user {
  color: var(--warning, var(--ink-700));
  background: #f8edcf;
  border-color: rgba(165, 102, 20, 0.4);
}

.right-dock__state--failed,
.right-dock__state--blocked {
  color: var(--danger, var(--thread-700));
  background: var(--thread-100);
  border-color: rgba(166, 47, 37, 0.45);
}

.right-dock__state--completed {
  color: var(--success, var(--ink-700));
  background: #e6efe5;
  border-color: rgba(62, 106, 78, 0.4);
}

.right-dock__body {
  display: flex;
  min-width: 0;
  min-height: 0;
  flex: 1 1 auto;
  overflow: hidden;
  background: var(--ed-surface);
}

.right-dock__body > :deep(*) {
  min-width: 0;
  min-height: 0;
  flex: 1 1 auto;
}

.right-dock__body--inspector {
  overflow: hidden;
}

.right-dock__divider {
  position: relative;
  display: flex;
  height: 8px;
  flex: 0 0 8px;
  align-items: center;
  justify-content: center;
  background: var(--ed-surface-2);
  border-top: 1px solid var(--ed-line);
  border-bottom: 1px solid var(--ed-line);
  cursor: row-resize;
  touch-action: none;
}

.right-dock__divider:hover,
.right-dock__divider:focus-visible {
  background: var(--paper-200);
  outline: none;
}

.right-dock__divider--dragging {
  background: var(--paper-200);
}

.right-dock__grip {
  width: 34px;
  height: 2px;
  background: var(--ed-line-strong);
  border-radius: 999px;
}

.right-dock__divider--dragging .right-dock__grip {
  background: var(--thread-600);
}

@container (max-width: 560px) {
  .right-dock__body :deep(.ai-panel__main) {
    grid-template-columns: minmax(0, 1fr);
  }

  .right-dock__body :deep(.ai-panel__side) {
    display: none;
  }
}

@media (max-width: 1023px) {
  .right-dock {
    display: none;
  }
}
</style>
