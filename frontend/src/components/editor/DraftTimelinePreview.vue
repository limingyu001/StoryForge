<script setup lang="ts">
import { computed } from 'vue'

import type { AgentDraftItem, AgentDraftTimeline } from '@/types/agent'

const props = defineProps<{
  timeline: AgentDraftTimeline
  assetsById?: Record<string, { name: string }>
}>()

const duration = computed(() => {
  const ends = props.timeline.tracks.flatMap((track) =>
    track.items.map((item) => item.end_ms),
  )
  return Math.max(props.timeline.total_duration_ms, ...ends, 1000)
})

const rows = computed(() =>
  props.timeline.tracks
    .filter((track) => track.items.length > 0 || track.type === 'video')
    .map((track) => ({
      ...track,
      items: track.items.filter((item) => item.enabled),
    })),
)

function leftPercent(item: AgentDraftItem): number {
  return Math.max(0, (item.start_ms / duration.value) * 100)
}

function widthPercent(item: AgentDraftItem): number {
  const raw = (Math.max(1, item.end_ms - item.start_ms) / duration.value) * 100
  return Math.max(0.6, raw)
}

function itemLabel(item: AgentDraftItem): string {
  if (item.kind === 'text') return item.text_preview || '字幕'
  if (item.kind === 'overlay') return '叠加'
  const asset = item.asset_id ? props.assetsById?.[item.asset_id] : undefined
  return asset?.name || item.asset_id || '片段'
}

function tooltip(item: AgentDraftItem): string {
  const beat = item.beat_id ? ` · ${item.beat_id}` : ''
  const source =
    item.source_in_ms !== null && item.source_out_ms !== null
      ? ` · 源 ${(item.source_in_ms / 1000).toFixed(1)}-${(
          item.source_out_ms / 1000
        ).toFixed(1)}s`
      : ''
  return `${itemLabel(item)} ${(item.start_ms / 1000).toFixed(1)}-${(
    item.end_ms / 1000
  ).toFixed(1)}s${source}${beat}`
}
</script>

<template>
  <section class="draft-preview">
    <header class="draft-preview__head">
      <span class="draft-preview__badge">草稿</span>
      <span class="draft-preview__rev">r{{ timeline.draft_revision ?? 0 }}</span>
      <span class="draft-preview__duration">
        {{ (timeline.total_duration_ms / 1000).toFixed(1) }}s
      </span>
      <span class="draft-preview__meta">{{ timeline.total }} 个片段</span>
    </header>
    <div class="draft-preview__rows">
      <div v-for="track in rows" :key="track.id" class="draft-row">
        <div class="draft-row__label" :class="`is-${track.type}`">
          {{ track.name }}
        </div>
        <div class="draft-row__lane">
          <div
            v-for="item in track.items"
            :key="item.id"
            class="draft-item"
            :class="[`is-${track.type}`, { 'is-user': item.user_modified }]"
            :style="{
              left: `${leftPercent(item)}%`,
              width: `${widthPercent(item)}%`,
            }"
            :title="tooltip(item)"
          >
            <span>{{ itemLabel(item) }}</span>
          </div>
        </div>
      </div>
      <p v-if="!rows.length" class="draft-preview__empty">剪辑正在铺第一条片段…</p>
    </div>
  </section>
</template>

<style scoped>
.draft-preview {
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 10px;
  padding: 10px 12px;
  background: var(--el-fill-color-lighter);
}

.draft-preview__head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.draft-preview__badge {
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--el-color-primary-light-8);
  color: var(--el-color-primary);
  font-weight: 600;
}

.draft-preview__rev {
  font-variant-numeric: tabular-nums;
}

.draft-preview__duration {
  margin-left: auto;
  font-variant-numeric: tabular-nums;
}

.draft-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 5px;
}

.draft-row__label {
  width: 42px;
  flex: 0 0 42px;
  font-size: 11px;
  color: var(--el-text-color-secondary);
  text-align: right;
}

.draft-row__lane {
  position: relative;
  flex: 1;
  height: 22px;
  border-radius: 4px;
  background: var(--el-fill-color);
  overflow: hidden;
}

.draft-item {
  position: absolute;
  top: 2px;
  bottom: 2px;
  border-radius: 3px;
  padding: 0 4px;
  display: flex;
  align-items: center;
  overflow: hidden;
  font-size: 10px;
  white-space: nowrap;
  text-overflow: ellipsis;
  color: #fff;
}

.draft-item > span {
  overflow: hidden;
  text-overflow: ellipsis;
}

.draft-item.is-video {
  background: var(--el-color-primary);
}

.draft-item.is-audio {
  background: var(--el-color-success);
}

.draft-item.is-subtitle {
  background: var(--el-color-warning);
  color: #3a2a00;
}

.draft-item.is-overlay {
  background: var(--el-color-danger);
}

.draft-item.is-user {
  outline: 1px dashed rgba(255, 255, 255, 0.9);
}

.draft-preview__empty {
  margin: 6px 0 2px;
  font-size: 12px;
  color: var(--el-text-color-placeholder);
}
/* ===== Gether Bold UI 皮肤层（追加，靠后覆盖） ===== */

.draft-preview {
  padding: 8px;
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.draft-row {
  padding: 6px 8px;
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  border-bottom-width: 0;
  font-family: var(--bold-mono, monospace);
  font-size: 10px;
  font-weight: 700;
}

.draft-row:last-child {
  border-bottom-width: 2px;
}

.draft-item {
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-acid, #6f8cff);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-size: 10px;
  font-weight: 800;
  letter-spacing: 0.04em;
}</style>