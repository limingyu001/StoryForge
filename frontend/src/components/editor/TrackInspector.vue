<script setup lang="ts">
import { ElMessage, ElMessageBox } from 'element-plus'

import type { EditingMarker, EditingTrack, EditingTrackState } from '@/types/editing'
import { useEditingStore } from '@/stores/editing'
import { formatDuration } from '@/utils/time'

const editing = useEditingStore()

async function toggle(
  track: EditingTrack,
  field: keyof EditingTrackState,
): Promise<void> {
  const ok = await editing.updateTrackState(track.id, {
    ...track.state,
    [field]: !track.state[field],
  })
  if (!ok && editing.error) ElMessage.error(editing.error)
}

async function renameMarker(marker: EditingMarker): Promise<void> {
  try {
    const { value } = await ElMessageBox.prompt('标记名称', '修改标记', {
      inputValue: marker.name,
      confirmButtonText: '保存',
      cancelButtonText: '取消',
    })
    if (!value || value === marker.name) return
    const ok = await editing.updateMarker(marker, { name: value })
    if (!ok && editing.error) ElMessage.error(editing.error)
  } catch {
    // Cancelled.
  }
}

async function deleteMarker(marker: EditingMarker): Promise<void> {
  try {
    await ElMessageBox.confirm('删除这个标记？', '删除标记', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }
  const ok = await editing.removeMarker(marker.id)
  if (!ok && editing.error) ElMessage.error(editing.error)
}
</script>

<template>
  <section class="track-inspector">
    <header class="panel-head">
      <div>
        <h2>轨道</h2>
        <p>锁定只阻止编辑；静音/隐藏影响选中片段预览</p>
      </div>
    </header>

    <div v-for="track in editing.sequence?.tracks ?? []" :key="track.id" class="track-card">
      <div class="track-title">
        <strong>{{ track.name }}</strong>
        <span>{{ track.type === 'video' ? '画面' : track.type === 'audio' ? '声音' : '字幕' }}</span>
        <span class="track-count">{{ track.items.length }} 段</span>
      </div>
      <div class="track-toggles">
        <button
          type="button"
          :class="{ active: track.state.locked }"
          @click="toggle(track, 'locked')"
        >
          锁定
        </button>
        <button
          type="button"
          :class="{ active: track.state.muted }"
          @click="toggle(track, 'muted')"
        >
          静音
        </button>
        <button
          type="button"
          :class="{ active: track.state.solo }"
          @click="toggle(track, 'solo')"
        >
          独奏
        </button>
        <button
          type="button"
          :class="{ active: track.state.hidden }"
          @click="toggle(track, 'hidden')"
        >
          隐藏
        </button>
      </div>
    </div>

    <div class="marker-block">
      <span class="list-label">标记（锚定绝对时间，不随波纹删除移动）</span>
      <div
        v-for="marker in editing.sequence?.markers ?? []"
        :key="marker.id"
        class="marker-row"
      >
        <button type="button" class="marker-jump" @click="editing.setPlayhead(marker.time_ms)">
          {{ marker.name }} · {{ formatDuration(marker.time_ms) }}
        </button>
        <el-button size="small" text @click="renameMarker(marker)">改名</el-button>
        <el-button size="small" text type="danger" @click="deleteMarker(marker)">
          删除
        </el-button>
      </div>
      <p v-if="!editing.sequence?.markers.length" class="marker-empty">
        还没有标记。播放头放在标尺上按 M 添加。
      </p>
    </div>

    <div v-if="editing.error" class="track-error">{{ editing.error }}</div>
    <p class="track-note">
      P1 只持久化独奏状态，不做完整混音；锁定轨道后拖拽、删除、分割会被拒绝。
    </p>
  </section>
</template>

<style scoped>
.track-inspector {
  display: flex;
  min-height: 0;
  flex-direction: column;
  gap: 7px;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: 16px;
  background: #ffffff;
}

.panel-head {
  padding: 14px 16px 12px;
  border-bottom: 1px solid var(--line);
}

.panel-head h2 {
  font-family: var(--font-display);
  font-size: 16px;
  font-weight: 700;
}

.panel-head p {
  margin-top: 2px;
  color: var(--faint);
  font-size: 10px;
  line-height: 1.5;
}

.track-card {
  margin: 0 14px;
  padding: 9px 10px;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: #fbfcfa;
}

.track-title {
  display: flex;
  align-items: center;
  gap: 6px;
}

.track-title strong {
  font-family: var(--font-mono);
  font-size: 11px;
}

.track-title span {
  color: var(--faint);
  font-size: 9px;
}

.track-count {
  margin-left: auto;
}

.track-toggles {
  display: flex;
  gap: 4px;
  margin-top: 6px;
}

.track-toggles button {
  padding: 3px 8px;
  border: 1px solid var(--line);
  border-radius: 999px;
  color: var(--muted);
  font-size: 9px;
  cursor: pointer;
  background: #ffffff;
}

.track-toggles button.active {
  border-color: var(--ember);
  color: #ffffff;
  background: var(--ember);
}

.marker-block {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 0 14px;
}

.list-label {
  color: var(--faint);
  font-size: 9px;
}

.marker-row {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 4px 6px;
  border: 1px solid var(--line);
  border-radius: 7px;
  background: #fbfcfa;
}

.marker-jump {
  flex: 1;
  overflow: hidden;
  padding: 0;
  border: 0;
  color: var(--text-soft);
  font-size: 9px;
  text-align: left;
  text-overflow: ellipsis;
  white-space: nowrap;
  cursor: pointer;
  background: transparent;
}

.marker-empty {
  color: var(--faint);
  font-size: 9px;
}

.track-error {
  margin: 0 14px;
  padding: 6px 8px;
  border-radius: 7px;
  color: #a8584d;
  font-size: 9px;
  background: #fdf4f2;
}

.track-note {
  padding: 0 16px 12px;
  color: var(--faint);
  font-size: 9px;
  line-height: 1.6;
}
/* ===== Gether Bold UI 皮肤层（追加，靠后覆盖） ===== */

.list-label,
.history-label,
.param-label,
.output-label,
.audio-section-head,
.section-head,
.row-note,
.board-note,
.transcript-meta {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.14em;
  text-transform: uppercase;
}

.panel-head,
.filter-head,
.inspector-head,
.speed-head,
.render-current-head {
  padding-bottom: 8px;
  border-bottom: 2px solid var(--bold-ink, #0a0a0a);
}

.panel-head h2,
.panel-head h3,
.filter-head h2,
.inspector-head h2,
.speed-head h2,
.render-current-head h2 {
  margin: 0;
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-display, sans-serif);
  font-size: 14px;
  font-weight: 900;
  letter-spacing: -0.02em;
}

.empty-mark {
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.14em;
  text-transform: uppercase;
}
.type-chip,
.imported-badge,
.type-badge,
.shot-order,
.shot-state,
.board-status,
.track-count,
.offline-tag,
.preset-chip,
.speed-mode,
.cover-mode,
.output-chip,
.segment-time,
.segment-speaker,
.candidate-time,
.applied-title {
  padding: 1px 6px;
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.08em;
  line-height: 1.6;
  text-transform: uppercase;
  white-space: nowrap;
}

.shot-state--approved,
.board-status--approved,
.shot-state--landed,
.speed-mode--active,
.cover-mode--active,
.output-chip--active,
.preset-chip.is-active,
.type-chip.is-active,
.imported-badge {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
}

.shot-state--deviation {
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-warn, #ffcf6b);
}

.shot-state--missing,
.offline-tag {
  color: #fff;
  background: var(--bold-red, #ff3b30);
}

.track-card {
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  transition:
    transform 0.16s var(--bold-ease, ease),
    box-shadow 0.16s var(--bold-ease, ease),
    background-color 0.16s var(--bold-ease, ease);
}

.track-card:hover {
  box-shadow: 4px 4px 0 var(--bold-ink, #0a0a0a);
  transform: translate(-2px, -2px);
}

.track-title {
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-display, sans-serif);
  font-size: 12px;
  font-weight: 900;
}

.track-inspector :deep(button) {
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-size: 10px;
  font-weight: 800;
  cursor: pointer;
}

.track-inspector :deep(button.is-active) {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
}

.marker-block,
.marker-row {
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-mono, monospace);
  font-size: 10px;
}

.marker-jump {
  color: var(--bold-ink, #0a0a0a);
  border-bottom: 2px solid var(--bold-acid, #6f8cff);
  cursor: pointer;
}

.track-note {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  letter-spacing: 0.06em;
}

.track-error {
  color: #fff;
  background: var(--bold-red, #ff3b30);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-size: 11px;
  font-weight: 700;
}

.marker-empty {
  color: var(--bold-muted, #5f5f57);
  background: var(--bold-paper, #f3f0e4);
  border: 2px dashed var(--bold-ink, #0a0a0a);
  font-size: 12px;
  text-align: center;
}

.track-inspector :deep(.el-button) {
  min-height: 26px;
  padding: 0 9px;
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-body, sans-serif);
  font-size: 11px;
  font-weight: 800;
  box-shadow: none;
}

.track-inspector :deep(.el-button:hover:not(.is-disabled)) {
  color: var(--bold-panel, #fffdf4);
  background: var(--bold-ink, #0a0a0a);
}

.track-inspector :deep(.el-button--primary) {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border-color: var(--bold-ink, #0a0a0a);
}

.track-inspector :deep(.el-input__wrapper),
.track-inspector :deep(.el-select__wrapper),
.track-inspector :deep(.el-textarea__inner),
.track-inspector :deep(.el-input-number) {
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  box-shadow: none;
}</style>