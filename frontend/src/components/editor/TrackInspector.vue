<script setup lang="ts">
import { ref } from 'vue'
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

const editMarkerId = ref<string | null>(null)
const editMarkerName = ref('')
const editMarkerSeconds = ref(0)
const editMarkerColor = ref<EditingMarker['color']>('yellow')
const editMarkerNote = ref('')

function startEditMarker(marker: EditingMarker): void {
  editMarkerId.value = marker.id
  editMarkerName.value = marker.name
  editMarkerSeconds.value = Number((marker.time_ms / 1000).toFixed(3))
  editMarkerColor.value = marker.color
  editMarkerNote.value = marker.note ?? ''
}

function cancelEditMarker(): void {
  editMarkerId.value = null
}

async function saveMarker(marker: EditingMarker): Promise<void> {
  const name = editMarkerName.value.trim()
  const seconds = Number(editMarkerSeconds.value)
  if (!name) {
    ElMessage.warning('标记名称不能为空')
    return
  }
  if (!Number.isFinite(seconds) || seconds < 0) {
    ElMessage.warning('标记时间必须大于等于 0 秒')
    return
  }
  const ok = await editing.updateMarker(marker, {
    name,
    time_ms: Math.round(seconds * 1000),
    color: editMarkerColor.value,
    note: editMarkerNote.value.trim() || null,
  })
  if (ok) {
    editMarkerId.value = null
  } else if (editing.error) {
    ElMessage.error(editing.error)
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
        <span>{{ track.type === 'video' ? '画面' : track.type === 'audio' ? '声音' : track.type === 'overlay' ? '叠加' : '字幕' }}</span>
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
          <span class="marker-color" :class="`marker-color--${marker.color}`" aria-hidden="true"></span>
          {{ marker.name }} · {{ formatDuration(marker.time_ms) }}
        </button>
        <el-button size="small" text @click="startEditMarker(marker)">编辑</el-button>
        <el-button size="small" text type="danger" @click="deleteMarker(marker)">
          删除
        </el-button>
        <div v-if="editMarkerId === marker.id" class="marker-edit">
          <label>
            <span>名称</span>
            <el-input v-model="editMarkerName" size="small" maxlength="80" />
          </label>
          <label>
            <span>时间（秒）</span>
            <el-input-number
              v-model="editMarkerSeconds"
              size="small"
              :min="0"
              :step="0.1"
              :precision="3"
              controls-position="right"
            />
          </label>
          <label>
            <span>颜色</span>
            <select v-model="editMarkerColor">
              <option value="yellow">黄</option>
              <option value="green">绿</option>
              <option value="blue">蓝</option>
              <option value="red">红</option>
              <option value="purple">紫</option>
            </select>
          </label>
          <label class="marker-edit__note">
            <span>备注</span>
            <el-input v-model="editMarkerNote" size="small" placeholder="可选" />
          </label>
          <div class="marker-edit__actions">
            <el-button size="small" @click="cancelEditMarker">取消</el-button>
            <el-button size="small" type="primary" :loading="editing.saving" @click="saveMarker(marker)">
              保存
            </el-button>
          </div>
        </div>
      </div>
      <p v-if="!editing.sequence?.markers.length" class="marker-empty">
        还没有标记。播放头放在标尺上按 M 添加。
      </p>
    </div>

    <div v-if="editing.error" class="track-error">{{ editing.error }}</div>
    <p
      class="track-note"
      title="P1 只持久化独奏状态，不做完整混音；锁定轨道后拖拽、删除、分割会被拒绝。"
    >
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
<style scoped>
.marker-color {
  display: inline-block;
  width: 8px;
  height: 8px;
  margin-right: 4px;
  border: 1px solid var(--ink-900);
  border-radius: 50%;
  background: var(--note-yellow);
  vertical-align: middle;
}

.marker-color--green {
  background: var(--note-sage);
}

.marker-color--blue {
  background: var(--note-sky);
}

.marker-color--red {
  background: var(--thread-600);
}

.marker-color--purple {
  background: #b9a3cf;
}

.marker-row {
  flex-wrap: wrap;
}

.marker-edit {
  display: grid;
  width: 100%;
  grid-template-columns: 1fr 1fr;
  gap: 6px;
  margin-top: 6px;
  padding: 8px;
  background: var(--paper-50);
  border: 1px solid var(--ed-line);
  border-radius: 4px;
  flex-basis: 100%;
}

.marker-edit label {
  display: grid;
  gap: 3px;
  color: var(--ink-500);
  font-size: 10px;
}

.marker-edit select {
  height: 28px;
  padding: 0 4px;
  color: var(--ink-900);
  background: var(--paper-50);
  border: 1px solid var(--ed-line);
  border-radius: 3px;
  font: inherit;
  font-size: 11px;
}

.marker-edit__note,
.marker-edit__actions {
  grid-column: 1 / -1;
}

.marker-edit__actions {
  display: flex;
  justify-content: flex-end;
  gap: 4px;
}

/* —— 紧凑重排：轨道卡片一行放完（名称 + 类型 + 段数 + 开关），标记区去掉整块外框 —— */
.track-card {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0;
  padding: 4px 6px;
  border-radius: 4px;
}

.track-title {
  flex: 1 1 auto;
  min-width: 0;
  gap: 4px;
}

.track-title strong {
  overflow: hidden;
  font-size: 10px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.track-title span {
  flex: 0 0 auto;
  font-size: 8px;
}

.track-title .track-count {
  margin-left: 0;
  padding: 0;
  color: var(--ink-500);
  background: transparent;
  border: 0;
  font-family: var(--font-mono);
  font-size: 8px;
  line-height: 1.2;
}

.track-toggles {
  flex: 0 0 auto;
  flex-wrap: nowrap;
  gap: 2px;
  margin-top: 0;
}

.track-toggles button {
  padding: 1px 5px;
  border: 1px solid var(--ed-line-strong);
  border-radius: 3px;
  color: var(--ink-700);
  font-size: 9px;
  line-height: 1.35;
  white-space: nowrap;
}

.track-toggles button.active {
  color: var(--paper-50);
  background: var(--ink-900);
  border-color: var(--ink-900);
}

.marker-block {
  gap: 3px;
  margin-top: 2px;
  padding: 0;
  background: transparent;
  border: 0;
  font-size: 9px;
}

.marker-row {
  gap: 2px;
  padding: 2px 4px;
  border-width: 1px;
  border-radius: 4px;
}

.marker-jump {
  font-size: 9px;
}

.track-note {
  display: -webkit-box;
  overflow: hidden;
  padding: 0;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 1;
}

.track-error {
  margin: 0;
}
</style>
