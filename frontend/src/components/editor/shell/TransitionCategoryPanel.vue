<script setup lang="ts">
import { computed } from 'vue'
import { ElMessage } from 'element-plus'

import { useEditingStore } from '@/stores/editing'
import type { TrackType, TransitionCatalogEntry } from '@/types/editing'
import {
  canApplyTransition,
  cutTargetForSelection,
  transitionDurationLabel,
  transitionEntriesForTrack,
} from '@/utils/editorDock'

const props = defineProps<{
  disabled?: boolean
}>()

const editing = useEditingStore()

const trackTypeLabels: Record<TrackType, string> = {
  video: '画面',
  audio: '声音',
  subtitle: '字幕',
  overlay: '叠加',
}

const entries = computed<TransitionCatalogEntry[]>(() =>
  transitionEntriesForTrack(editing.transitionCatalog, editing.selectedTrack?.type ?? null),
)

const catalogErrors = computed(() => editing.transitionCatalogErrors.slice(0, 2))

const applicable = computed(() =>
  canApplyTransition(editing.selectedTrack, editing.selectedItem, editing.transitionCatalog),
)

const blockReason = computed<string>(() => {
  if (!editing.selectedTrack || !editing.selectedItem) return '没有选中片段'
  const target = cutTargetForSelection(editing.selectedTrack, editing.selectedItem)
  if (!target) return '选中片段与下一片段不紧邻'
  if (!entries.value.length) return '该轨道类型没有可用转场'
  return ''
})

const applyDisabled = computed(
  () => Boolean(props.disabled) || !applicable.value || Boolean(blockReason.value),
)

function trackTypeLabel(type: TrackType): string {
  return trackTypeLabels[type] ?? type
}

function durationValue(entry: TransitionCatalogEntry): number {
  const clamped = Math.max(
    entry.min_duration_ms,
    Math.min(entry.max_duration_ms, entry.default_duration_ms),
  )
  return Math.round(clamped)
}

function defaultParams(entry: TransitionCatalogEntry): Record<string, unknown> {
  const params: Record<string, unknown> = {}
  for (const definition of entry.params) params[definition.name] = definition.default
  return params
}

async function apply(entry: TransitionCatalogEntry): Promise<void> {
  const track = editing.selectedTrack
  const item = editing.selectedItem
  if (!track || !item || applyDisabled.value) return
  const target = cutTargetForSelection(track, item)
  if (!target) return
  const ok = await editing.addTransition({
    track_id: track.id,
    from_item_id: target.from.id,
    to_item_id: target.to.id,
    type: entry.type,
    duration_ms: durationValue(entry),
    alignment: entry.default_alignment,
    params: defaultParams(entry),
  })
  if (ok) ElMessage.success('转场已添加')
  else if (editing.error) ElMessage.error(editing.error)
}
</script>

<template>
  <section class="transition-panel">
    <header class="transition-panel__head">
      <h2>转场</h2>
      <span class="transition-panel__count">{{ entries.length }} 个可用</span>
    </header>

    <p v-if="catalogErrors.length" class="transition-panel__warn">
      <span v-for="(message, index) in catalogErrors" :key="index">{{ message }}</span>
    </p>

    <p v-if="blockReason && entries.length" class="transition-panel__hint">
      {{ blockReason }}
    </p>

    <div v-if="!editing.transitionCatalog.length" class="transition-panel__empty">
      <h3>转场目录还没加载</h3>
      <p>转场类型来自后端的转场目录，等工程加载完成后再看。</p>
    </div>

    <div v-else-if="!entries.length" class="transition-panel__empty">
      <h3>这条轨道没有可用转场</h3>
      <p>换一条轨道上的片段，或者看看别的转场类型。</p>
    </div>

    <ul v-else class="transition-panel__list">
      <li v-for="entry in entries" :key="entry.type">
        <article class="transition-card">
          <div class="transition-card__head">
            <strong :title="entry.label">{{ entry.label }}</strong>
            <span class="transition-card__duration">{{ transitionDurationLabel(entry) }}</span>
          </div>
          <p v-if="entry.description" class="transition-card__desc" :title="entry.description">
            {{ entry.description }}
          </p>
          <p class="transition-card__tracks">
            {{ entry.track_types.map(trackTypeLabel).join(' · ') }}
          </p>
          <el-button
            size="small"
            :disabled="applyDisabled"
            :title="blockReason || '加到选中片段与下一片段之间的切点'"
            @click="apply(entry)"
          >
            应用到切点
          </el-button>
        </article>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.transition-panel {
  display: flex;
  min-width: 0;
  min-height: 0;
  flex: 1 1 auto;
  flex-direction: column;
  overflow: hidden;
  background: var(--ed-surface);
}

.transition-panel__head {
  display: flex;
  flex: 0 0 auto;
  align-items: baseline;
  gap: 6px;
  padding: 8px 10px;
  background: var(--ed-surface-2);
  border-bottom: 1px solid var(--ed-line);
}

.transition-panel__head h2 {
  margin: 0;
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 13px;
  font-weight: 700;
}

.transition-panel__count {
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
  white-space: nowrap;
}

.transition-panel__warn,
.transition-panel__hint {
  display: flex;
  flex: 0 0 auto;
  flex-direction: column;
  gap: 2px;
  margin: 6px 10px 0;
  padding: 5px 8px;
  border-radius: 4px;
  font-size: 10px;
  line-height: 1.5;
}

.transition-panel__warn {
  color: var(--thread-700);
  background: var(--thread-100);
  border: 1px solid rgba(182, 58, 46, 0.4);
}

.transition-panel__hint {
  color: var(--ink-700);
  background: var(--note-yellow);
  border: 1px solid rgba(165, 102, 20, 0.4);
}

.transition-panel__empty {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 28px 18px;
  text-align: center;
}

.transition-panel__empty h3 {
  margin: 0;
  color: var(--ink-900);
  font-size: 13px;
  font-weight: 600;
}

.transition-panel__empty p {
  margin: 0;
  color: var(--ink-500);
  font-size: 11px;
  line-height: 1.6;
}

.transition-panel__list {
  display: flex;
  min-height: 0;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 6px;
  margin: 0;
  padding: 8px 10px 10px;
  overflow-y: auto;
  overscroll-behavior: contain;
  list-style: none;
}

.transition-card {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 8px 9px;
  background: var(--paper-50);
  border: 1px solid var(--ed-line);
  border-radius: 4px;
}

.transition-card__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 6px;
}

.transition-card__head strong {
  overflow: hidden;
  color: var(--ink-900);
  font-size: 12px;
  font-weight: 700;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.transition-card__duration {
  flex: 0 0 auto;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
  white-space: nowrap;
}

.transition-card__desc {
  overflow: hidden;
  margin: 0;
  color: var(--ink-700);
  font-size: 11px;
  line-height: 1.5;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.transition-card__tracks {
  margin: 0;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 9px;
  letter-spacing: 0.06em;
}

.transition-card :deep(.el-button) {
  align-self: flex-start;
  margin-top: 2px;
}
</style>
