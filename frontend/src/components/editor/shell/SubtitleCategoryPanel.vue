<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'

import { useEditingStore } from '@/stores/editing'
import { useSubtitleStore } from '@/stores/subtitles'
import type { EditingTextItem } from '@/types/editing'
import { subtitleItemsForTracks } from '@/utils/editorDock'
import { formatDuration } from '@/utils/time'

const props = defineProps<{
  disabled?: boolean
}>()

const editing = useEditingStore()
const subtitles = useSubtitleStore()

const items = computed<EditingTextItem[]>(() =>
  subtitleItemsForTracks(editing.sequence?.tracks),
)
const locked = computed(() => Boolean(props.disabled) || editing.readOnly)

/** edits[id] 是用户当前输入框里的草稿；known 记录草稿同步时对应的服务端内容。 */
const edits = reactive<Record<string, string>>({})
const known = reactive<Record<string, string>>({})
const savingIds = reactive<Record<string, boolean>>({})
const pendingSaves: Record<string, Promise<void>> = {}
const savingAll = ref(false)

function syncDrafts(list: EditingTextItem[]): void {
  const present = new Set(list.map((item) => item.id))
  for (const key of Object.keys(edits)) {
    if (!present.has(key)) {
      delete edits[key]
      delete known[key]
    }
  }
  for (const item of list) {
    const content = item.text.content
    const previous = known[item.id]
    if (previous === undefined) {
      known[item.id] = content
      edits[item.id] = content
      continue
    }
    if (previous !== content) {
      known[item.id] = content
      if (edits[item.id] === undefined || edits[item.id] === previous) {
        edits[item.id] = content
      }
    } else if (edits[item.id] === undefined) {
      edits[item.id] = content
    }
  }
}

watch(
  () =>
    items.value.map(
      (item) =>
        [item.id, item.text.content, item.timeline_start_ms, item.timeline_end_ms] as const,
    ),
  () => syncDrafts(items.value),
  { immediate: true },
)

function isDirty(item: EditingTextItem): boolean {
  return edits[item.id] !== undefined && edits[item.id] !== item.text.content
}

const dirtyCount = computed(
  () => items.value.filter((item) => isDirty(item)).length,
)

function seekItem(item: EditingTextItem): void {
  editing.selectItem(item.id)
  editing.setPlayhead(item.timeline_start_ms)
}

function resetDraft(item: EditingTextItem): void {
  known[item.id] = item.text.content
  edits[item.id] = item.text.content
}

async function saveItem(item: EditingTextItem): Promise<void> {
  if (locked.value || savingIds[item.id] || savingAll.value) return
  const raw = edits[item.id] ?? item.text.content
  const content = raw.trim()
  if (!content) {
    ElMessage.warning('字幕文字不能为空')
    resetDraft(item)
    return
  }
  if (content === item.text.content) {
    edits[item.id] = item.text.content
    return
  }
  savingIds[item.id] = true
  const task = (async () => {
    try {
      const ok = await editing.updateClip(item.id, { content })
      if (ok) {
        known[item.id] = content
        edits[item.id] = content
      } else {
        ElMessage.error(editing.error || '字幕保存失败，请稍后重试')
      }
    } finally {
      savingIds[item.id] = false
      delete pendingSaves[item.id]
    }
  })()
  pendingSaves[item.id] = task
  await task
}

async function saveAll(): Promise<void> {
  if (locked.value || savingAll.value || subtitles.busy) return
  savingAll.value = true
  try {
    // 点击“保存全部”会先让输入框失焦并触发单句保存，先等在途请求落库再收集脏行。
    const pending = Object.values(pendingSaves)
    if (pending.length) await Promise.all(pending)
    const dirty = items.value.filter((item) => isDirty(item))
    if (!dirty.length) return
    const updates: Array<{ itemId: string; content: string }> = []
    const applied: Record<string, string> = {}
    const emptyIds: string[] = []
    for (const item of dirty) {
      const content = (edits[item.id] ?? item.text.content).trim()
      if (!content) {
        emptyIds.push(item.id)
        continue
      }
      if (content === item.text.content) {
        edits[item.id] = item.text.content
        continue
      }
      updates.push({ itemId: item.id, content })
      applied[item.id] = content
    }
    if (emptyIds.length) {
      for (const id of emptyIds) {
        const item = items.value.find((entry) => entry.id === id)
        if (item) resetDraft(item)
      }
      ElMessage.warning('字幕文字不能为空，已跳过空行')
    }
    if (!updates.length) return
    const ok = await subtitles.saveTexts(updates)
    if (ok) {
      for (const [id, content] of Object.entries(applied)) {
        known[id] = content
        edits[id] = content
      }
      ElMessage.success('字幕已保存')
    } else {
      ElMessage.error(subtitles.error || editing.error || '字幕保存失败，请稍后重试')
    }
  } finally {
    savingAll.value = false
  }
}

async function generateSubtitles(): Promise<void> {
  if (locked.value || subtitles.busy) return
  if (items.value.length) {
    try {
      await ElMessageBox.confirm(
        '重新生成会替换现有字幕轨上的字幕句，其他文字不受影响。继续吗？',
        '重新生成字幕',
        {
          confirmButtonText: '重新生成',
          cancelButtonText: '取消',
          type: 'warning',
        },
      )
    } catch {
      return
    }
  }
  const ok = await subtitles.generate()
  if (ok) {
    for (const key of Object.keys(edits)) delete edits[key]
    for (const key of Object.keys(known)) delete known[key]
    syncDrafts(items.value)
    ElMessage.success('字幕已生成到时间线')
  } else if (subtitles.error) {
    ElMessage.error(subtitles.error)
  }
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
          v-if="dirtyCount > 0"
          size="small"
          type="primary"
          :loading="savingAll"
          :disabled="locked"
          @click="saveAll"
        >
          保存全部
        </el-button>
        <el-button
          size="small"
          :loading="subtitles.busy"
          :disabled="locked || !items.length"
          @click="exportSrt"
        >
          导出 SRT
        </el-button>
        <el-button
          size="small"
          type="primary"
          text
          :loading="subtitles.busy"
          :disabled="locked || subtitles.busy"
          :title="items.length ? '识别当前时间线音频并重新生成字幕' : '识别当前时间线音频并生成字幕'"
          @click="generateSubtitles"
        >
          {{ items.length ? '重新生成' : '生成字幕' }}
        </el-button>
      </div>
    </header>

    <p v-if="subtitles.error" class="subtitle-panel__error">{{ subtitles.error }}</p>
    <p
      v-for="(warning, index) in subtitles.warnings.slice(0, 3)"
      :key="index"
      class="subtitle-panel__warning"
    >
      {{ warning }}
    </p>

    <div v-if="!items.length" class="subtitle-panel__empty">
      <h3>还没有字幕</h3>
      <p>点击生成字幕，会识别当前时间线音频并写入字幕轨。</p>
      <el-button
        size="small"
        type="primary"
        :loading="subtitles.busy"
        :disabled="locked || subtitles.busy"
        @click="generateSubtitles"
      >
        生成字幕
      </el-button>
    </div>

    <ul v-else class="subtitle-panel__list">
      <li
        v-for="(item, index) in items"
        :key="item.id"
        class="subtitle-panel__row"
        :title="edits[item.id] ?? item.text.content"
        :class="{
          'is-active': editing.selectedItemId === item.id,
          'is-dirty': isDirty(item),
        }"
      >
        <span class="subtitle-panel__order">{{ index + 1 }}</span>
        <button
          type="button"
          class="subtitle-panel__time"
          title="点击定位到这句字幕"
          @click="seekItem(item)"
        >
          {{ formatDuration(item.timeline_start_ms) }} – {{ formatDuration(item.timeline_end_ms) }}
        </button>
        <el-input
          v-model="edits[item.id]"
          class="subtitle-panel__input"
          size="small"
          :disabled="locked"
          placeholder="字幕文字"
          @blur="saveItem(item)"
          @keyup.enter="saveItem(item)"
        />
        <span class="subtitle-panel__state">
          <span v-if="savingIds[item.id]" class="subtitle-panel__saving">保存中…</span>
          <button
            v-else-if="isDirty(item)"
            type="button"
            class="subtitle-panel__save"
            :disabled="locked"
            @click="saveItem(item)"
          >
            保存
          </button>
        </span>
      </li>
    </ul>

    <footer class="subtitle-panel__foot">
      时间码只读；调整字幕时间请在时间线上拖动片段。
    </footer>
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
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 4px;
}

.subtitle-panel__error,
.subtitle-panel__warning {
  flex: 0 0 auto;
  margin: 6px 10px 0;
  padding: 6px 8px;
  border-radius: 4px;
  font-size: 11px;
  line-height: 1.5;
}

.subtitle-panel__error {
  color: var(--thread-700);
  background: var(--thread-100);
  border: 1px solid rgba(182, 58, 46, 0.4);
}

.subtitle-panel__warning {
  color: var(--ink-700);
  background: var(--paper-100);
  border: 1px solid var(--ed-line);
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
  gap: 4px;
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
  font-size: 11px;
  grid-template-columns: 20px auto minmax(0, 1fr) auto;
  transition:
    background-color var(--dur-fast),
    border-color var(--dur-fast);
}

.subtitle-panel__row:hover {
  background: var(--paper-50);
  border-color: var(--ed-line);
}

.subtitle-panel__row.is-active {
  background: var(--paper-50);
  border-color: var(--ed-line-strong);
  box-shadow: inset 2px 0 0 var(--thread-600);
}

.subtitle-panel__row.is-dirty {
  border-color: var(--ed-line-strong);
}

.subtitle-panel__order {
  color: var(--ink-300);
  font-family: var(--font-mono);
  font-size: 10px;
  text-align: right;
}

.subtitle-panel__time {
  padding: 1px 2px;
  color: var(--ink-500);
  background: transparent;
  border: 0;
  border-radius: 3px;
  cursor: pointer;
  font-family: var(--font-mono);
  font-size: 9px;
  line-height: 1.4;
  white-space: nowrap;
}

.subtitle-panel__time:hover,
.subtitle-panel__time:focus-visible {
  color: var(--ink-900);
  background: var(--ed-surface-2);
  outline: 1px solid var(--ed-line-strong);
}

.subtitle-panel__input {
  min-width: 0;
}

.subtitle-panel__input :deep(.el-input__wrapper) {
  min-height: 24px;
  padding: 0 7px;
  background: var(--paper-50);
  border-radius: 4px;
  box-shadow: 0 0 0 1px var(--ed-line) inset;
}

.subtitle-panel__input :deep(.el-input__inner) {
  color: var(--ink-900);
  font-size: 11px;
}

.subtitle-panel__state {
  display: inline-flex;
  min-width: 34px;
  justify-content: flex-end;
  color: var(--ink-500);
  font-size: 9px;
  white-space: nowrap;
}

.subtitle-panel__saving {
  color: var(--ink-500);
}

.subtitle-panel__save {
  padding: 2px 6px;
  color: var(--thread-700);
  background: var(--paper-50);
  border: 1px solid var(--ed-line-strong);
  border-radius: 3px;
  cursor: pointer;
  font-size: 9px;
}

.subtitle-panel__save:hover:not(:disabled) {
  color: var(--paper-50);
  background: var(--thread-700);
}

.subtitle-panel__save:disabled {
  opacity: 0.5;
  cursor: default;
}

.subtitle-panel__foot {
  flex: 0 0 auto;
  padding: 6px 10px;
  color: var(--ink-500);
  background: var(--ed-surface-2);
  border-top: 1px solid var(--ed-line);
  font-size: 10px;
  line-height: 1.5;
}
</style>
