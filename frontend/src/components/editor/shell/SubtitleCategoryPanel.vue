<script setup lang="ts">
import { computed } from 'vue'
import { ElMessage } from 'element-plus'

import { useEditingStore } from '@/stores/editing'
import { useSubtitleStore } from '@/stores/subtitles'
import type { EditingTextItem } from '@/types/editing'
import { subtitleItemsForTracks } from '@/utils/editorDock'
import { formatDuration } from '@/utils/time'

const props = defineProps<{
  disabled?: boolean
}>()

const emit = defineEmits<{
  (event: 'goto-transcript'): void
}>()

const editing = useEditingStore()
const subtitles = useSubtitleStore()

const items = computed<EditingTextItem[]>(() =>
  subtitleItemsForTracks(editing.sequence?.tracks),
)

function durationOf(item: EditingTextItem): number {
  return Math.max(0, item.timeline_end_ms - item.timeline_start_ms)
}

async function exportSrt(): Promise<void> {
  const text = await subtitles.exportText()
  if (text === null) {
    if (subtitles.error) ElMessage.error(subtitles.error)
    return
  }
  const blob = new Blob([text], { type: 'text/plain;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `${editing.sequence?.name || 'subtitles'}.srt`
  link.click()
  URL.revokeObjectURL(url)
}

function generate(): void {
  emit('goto-transcript')
}
</script>

<template>
  <section class="subtitle-panel">
    <header class="subtitle-panel__head">
      <div class="subtitle-panel__title">
        <h2>字幕</h2>
        <span class="subtitle-panel__count">{{ items.length }} 条</span>
      </div>
      <div class="subtitle-panel__actions">
        <el-button
          size="small"
          :loading="subtitles.busy"
          :disabled="props.disabled"
          @click="exportSrt"
        >
          导出 SRT
        </el-button>
        <el-button
          size="small"
          type="primary"
          text
          :disabled="props.disabled"
          title="去转录面板生成"
          @click="generate"
        >
          生成字幕
        </el-button>
      </div>
    </header>

    <p class="subtitle-panel__tip">字幕在转录面板生成，这里只列已经铺到时间线上的字幕。</p>

    <p v-if="subtitles.error" class="subtitle-panel__error">{{ subtitles.error }}</p>

    <div v-if="!items.length" class="subtitle-panel__empty">
      <h3>还没有字幕</h3>
      <p>先导入转录，再让系统按句段铺到 S1 字幕轨上。</p>
      <el-button
        size="small"
        type="primary"
        :disabled="props.disabled"
        @click="generate"
      >
        去转录面板生成
      </el-button>
    </div>

    <ul v-else class="subtitle-panel__list">
      <li v-for="(item, index) in items" :key="item.id">
        <button
          type="button"
          class="subtitle-panel__row"
          :class="{ 'is-active': editing.selectedItemId === item.id }"
          :aria-current="editing.selectedItemId === item.id"
          @click="editing.selectItem(item.id)"
        >
          <span class="subtitle-panel__order">{{ index + 1 }}</span>
          <span class="subtitle-panel__content" :title="item.text.content">
            {{ item.text.content }}
          </span>
          <span class="subtitle-panel__time">
            {{ formatDuration(item.timeline_start_ms) }}–{{ formatDuration(item.timeline_end_ms) }}
          </span>
          <span class="subtitle-panel__duration">{{ formatDuration(durationOf(item)) }}</span>
        </button>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.subtitle-panel {
  display: flex;
  min-width: 0;
  min-height: 0;
  flex: 1 1 auto;
  flex-direction: column;
  overflow: hidden;
  background: var(--ed-surface);
}

.subtitle-panel__head {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  background: var(--ed-surface-2);
  border-bottom: 1px solid var(--ed-line);
}

.subtitle-panel__title {
  display: flex;
  min-width: 0;
  align-items: baseline;
  gap: 6px;
}

.subtitle-panel__title h2 {
  margin: 0;
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 13px;
  font-weight: 700;
}

.subtitle-panel__count {
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
  white-space: nowrap;
}

.subtitle-panel__actions {
  display: flex;
  flex: 0 0 auto;
  gap: 4px;
}

.subtitle-panel__tip {
  flex: 0 0 auto;
  margin: 0;
  padding: 6px 10px;
  color: var(--ink-500);
  border-bottom: 1px solid var(--ed-line);
  font-size: 10px;
  line-height: 1.5;
}

.subtitle-panel__error {
  flex: 0 0 auto;
  margin: 6px 10px 0;
  padding: 6px 8px;
  color: var(--thread-700);
  background: var(--thread-100);
  border: 1px solid rgba(182, 58, 46, 0.4);
  border-radius: 4px;
  font-size: 11px;
  line-height: 1.5;
}

.subtitle-panel__empty {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 28px 18px;
  text-align: center;
}

.subtitle-panel__empty h3 {
  margin: 0;
  color: var(--ink-900);
  font-size: 13px;
  font-weight: 600;
}

.subtitle-panel__empty p {
  margin: 0 0 8px;
  color: var(--ink-500);
  font-size: 11px;
  line-height: 1.6;
}

.subtitle-panel__list {
  display: flex;
  min-height: 0;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 3px;
  margin: 0;
  padding: 8px 8px 10px;
  overflow-y: auto;
  overscroll-behavior: contain;
  list-style: none;
}

.subtitle-panel__row {
  display: grid;
  width: 100%;
  align-items: center;
  gap: 6px;
  padding: 5px 7px;
  color: var(--ink-700);
  background: transparent;
  border: 1px solid transparent;
  border-radius: 4px;
  cursor: pointer;
  font-size: 11px;
  grid-template-columns: 20px minmax(0, 1fr) auto auto;
  text-align: left;
  transition:
    background-color var(--dur-fast),
    border-color var(--dur-fast);
}

.subtitle-panel__row:hover {
  background: var(--paper-50);
  border-color: var(--ed-line);
}

.subtitle-panel__row.is-active {
  color: var(--ink-900);
  background: var(--paper-50);
  border-color: var(--ed-line-strong);
  box-shadow: inset 2px 0 0 var(--thread-600);
  font-weight: 700;
}

.subtitle-panel__order {
  color: var(--ink-300);
  font-family: var(--font-mono);
  font-size: 10px;
  text-align: right;
}

.subtitle-panel__content {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.subtitle-panel__time,
.subtitle-panel__duration {
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 9px;
  white-space: nowrap;
}

.subtitle-panel__duration {
  color: var(--ink-300);
}
</style>
