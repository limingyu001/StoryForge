<script setup lang="ts">
import { reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Download, MagicStick, Refresh, Upload } from '@element-plus/icons-vue'

import { isClipItem, type EditingTranscriptSegment } from '@/types/editing'
import { useEditingStore } from '@/stores/editing'
import { useSubtitleStore } from '@/stores/subtitles'
import { timelineLocalMs } from '@/utils/speedCurve'
import { formatDuration } from '@/utils/time'

const editing = useEditingStore()
const subtitles = useSubtitleStore()

const edits = reactive<Record<string, string>>({})
const showGenerate = ref(false)
const maxChars = ref(18)
const maxCps = ref(9)
const minDuration = ref(800)
const maxDuration = ref(6000)
const gap = ref(80)
const replace = ref(false)

watch(
  () => subtitles.segments,
  (segments) => {
    for (const segment of segments) {
      if (edits[segment.id] === undefined) edits[segment.id] = segment.text
    }
  },
  { immediate: true, deep: true },
)

async function importTranscript(): Promise<void> {
  if (!editing.selectedAssetId) {
    ElMessage.warning('先在素材池里点一个视频')
    return
  }
  if (subtitles.transcript) {
    try {
      await ElMessageBox.confirm(
        '重新导入会覆盖现有转录句段；已有字幕会变成软引用。继续吗？',
        '重新导入转录',
        { confirmButtonText: '重新导入', cancelButtonText: '取消', type: 'warning' },
      )
    } catch {
      return
    }
  }
  const ok = await subtitles.importForSelectedAsset(Boolean(subtitles.transcript))
  if (ok) ElMessage.success('转录已经导入')
  else if (subtitles.error) ElMessage.error(subtitles.error)
}

async function saveText(segment: EditingTranscriptSegment): Promise<void> {
  const text = (edits[segment.id] ?? '').trim()
  if (!text || text === segment.text) return
  const ok = await subtitles.updateSegment(segment.id, { text })
  if (!ok && subtitles.error) ElMessage.error(subtitles.error)
}

function seekSegment(segment: EditingTranscriptSegment): void {
  const sequence = editing.sequence
  const assetId = editing.selectedAssetId
  if (!sequence || !assetId) return
  const videoTrack = sequence.tracks.find((track) => track.type === 'video')
  const clip = videoTrack?.items.find(
    (item) =>
      isClipItem(item) &&
      item.source.asset_id === assetId &&
      segment.start_ms >= item.source.in_ms &&
      segment.start_ms < item.source.out_ms,
  )
  if (!clip || !isClipItem(clip)) {
    ElMessage.info('时间线上还没有这个素材的片段，先把片段铺到 V1')
    return
  }
  const timeline =
    clip.timeline_start_ms + Math.round(timelineLocalMs(clip, segment.start_ms))
  editing.setPlayhead(timeline)
}

async function generate(): Promise<void> {
  if (replace.value) {
    try {
      await ElMessageBox.confirm(
        '会覆盖当前字幕轨上由这份转录生成的字幕，手工字幕不会删除。',
        '生成字幕',
        { confirmButtonText: '生成', cancelButtonText: '取消' },
      )
    } catch {
      return
    }
  }
  const ok = await subtitles.generate({
    max_chars: maxChars.value,
    max_cps: maxCps.value,
    min_duration_ms: minDuration.value,
    max_duration_ms: maxDuration.value,
    gap_ms: gap.value,
    replace: replace.value,
  })
  if (ok) {
    showGenerate.value = false
    ElMessage.success('字幕已经生成到 S1')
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
  <section class="transcript-panel">
    <header class="panel-head">
      <div>
        <h2>转录</h2>
        <p>{{ editing.selectedAsset?.name || '先在素材池里选一个视频' }}</p>
      </div>
      <div class="panel-actions">
        <el-button size="small" :loading="subtitles.busy" @click="importTranscript">
          <el-icon><Upload /></el-icon>
          {{ subtitles.transcript ? '重新导入' : '导入转录' }}
        </el-button>
        <el-button size="small" @click="exportSrt">
          <el-icon><Download /></el-icon>
          导出 SRT
        </el-button>
      </div>
    </header>

    <div v-if="!subtitles.transcript" class="transcript-empty">
      <h3>还没有转录</h3>
      <p>这个素材还没有可用的分析结果，先完成内容分析。</p>
      <el-button
        size="small"
        type="primary"
        :loading="subtitles.busy"
        @click="importTranscript"
      >
        <el-icon><Refresh /></el-icon>
        从分析结果导入
      </el-button>
    </div>

    <template v-else>
      <div class="transcript-meta">
        <span>{{ subtitles.segments.length }} 句 · {{ subtitles.transcript.language }}</span>
        <span>VAD 句段</span>
        <el-button size="small" type="primary" text @click="showGenerate = !showGenerate">
          <el-icon><MagicStick /></el-icon>
          生成字幕
        </el-button>
      </div>

      <div v-if="showGenerate" class="generate-form">
        <div class="generate-grid">
          <label>每行字数<input v-model.number="maxChars" type="number" min="1" /></label>
          <label>最大 CPS<input v-model.number="maxCps" type="number" min="1" /></label>
          <label>最短 ms<input v-model.number="minDuration" type="number" min="1" /></label>
          <label>最长 ms<input v-model.number="maxDuration" type="number" min="1" /></label>
          <label>间隔 ms<input v-model.number="gap" type="number" min="0" /></label>
        </div>
        <label class="replace-row">
          <el-checkbox v-model="replace" size="small" />
          替换这份转录生成的字幕
        </label>
        <div class="generate-actions">
          <el-button size="small" @click="showGenerate = false">取消</el-button>
          <el-button size="small" type="primary" :loading="subtitles.busy" @click="generate">
            生成到 S1
          </el-button>
        </div>
      </div>

      <div class="segment-list">
        <article
          v-for="segment in subtitles.segments"
          :key="segment.id"
          class="segment-row"
        >
          <button type="button" class="segment-time" @click="seekSegment(segment)">
            {{ formatDuration(segment.start_ms) }}
          </button>
          <el-input
            v-model="edits[segment.id]"
            size="small"
            class="segment-input"
            @blur="saveText(segment)"
            @keyup.enter="saveText(segment)"
          />
          <span class="segment-speaker">{{ segment.speaker || '—' }}</span>
        </article>
      </div>

      <div v-if="subtitles.subtitleWarnings.length" class="transcript-warn">
        {{ subtitles.subtitleWarnings.slice(0, 3).join('；') }}
      </div>
      <div v-if="subtitles.error" class="transcript-error">{{ subtitles.error }}</div>
    </template>

    <footer class="panel-foot">
      转录属于素材，不属于时间线片段；修剪/分割后仍然有效。
    </footer>
  </section>
</template>

<style scoped>
.transcript-panel {
  display: flex;
  min-height: 0;
  flex-direction: column;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: 16px;
  background: #ffffff;
}

.panel-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
  padding: 14px 14px 12px;
  border-bottom: 1px solid var(--line);
}

.panel-head h2 {
  font-family: var(--font-display);
  font-size: 16px;
  font-weight: 700;
}

.panel-head p {
  max-width: 120px;
  overflow: hidden;
  margin-top: 2px;
  color: var(--faint);
  font-size: 10px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.panel-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 4px;
}

.transcript-empty {
  display: flex;
  align-items: center;
  flex: 1;
  flex-direction: column;
  justify-content: center;
  padding: 34px 18px;
  text-align: center;
}

.transcript-empty h3 {
  font-size: 13px;
  font-weight: 600;
}

.transcript-empty p {
  margin: 5px 0 14px;
  color: var(--faint);
  font-size: 11px;
  line-height: 1.6;
}

.transcript-meta {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 8px 12px;
  border-bottom: 1px solid var(--line);
  color: var(--faint);
  font-size: 9px;
  background: #fbfcfa;
}

.transcript-meta :deep(.el-button) {
  margin-left: auto;
}

.generate-form {
  padding: 9px 12px;
  border-bottom: 1px solid var(--line);
  background: #fdf8ee;
}

.generate-grid {
  display: grid;
  gap: 6px;
  grid-template-columns: repeat(3, minmax(0, 1fr));
}

.generate-grid label {
  display: flex;
  flex-direction: column;
  gap: 2px;
  color: #8a7560;
  font-size: 8px;
}

.generate-grid input {
  width: 100%;
  padding: 3px 5px;
  border: 1px solid var(--line);
  border-radius: 5px;
  font-size: 10px;
}

.replace-row {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-top: 6px;
  color: #8a7560;
  font-size: 9px;
}

.generate-actions {
  display: flex;
  justify-content: flex-end;
  gap: 4px;
  margin-top: 6px;
}

.segment-list {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 4px;
  overflow-y: auto;
  padding: 8px 10px;
}

.segment-row {
  display: flex;
  align-items: center;
  gap: 6px;
}

.segment-time {
  flex: 0 0 auto;
  padding: 2px 5px;
  border: 1px solid var(--line);
  border-radius: 5px;
  color: var(--ember-bright);
  font-family: var(--font-mono);
  font-size: 8px;
  cursor: pointer;
  background: #ffffff;
}

.segment-input {
  flex: 1;
}

.segment-input :deep(.el-input__wrapper) {
  min-height: 26px;
  border-radius: 7px;
}

.segment-speaker {
  width: 34px;
  overflow: hidden;
  color: var(--faint);
  font-size: 8px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.transcript-warn,
.transcript-error {
  margin: 4px 10px;
  padding: 6px 8px;
  border-radius: 7px;
  color: #8a7560;
  font-size: 9px;
  line-height: 1.5;
  background: #fdf8ee;
}

.transcript-error {
  color: #a8584d;
  background: #fdf4f2;
}

.panel-foot {
  margin-top: auto;
  padding: 8px 12px;
  border-top: 1px solid var(--line);
  color: var(--faint);
  font-size: 9px;
  line-height: 1.5;
  background: #fbfcfa;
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

.segment-row {
  padding: 8px;
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  border-bottom-width: 0;
}

.segment-row:last-child {
  border-bottom-width: 2px;
}

.segment-input {
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-size: 12px;
  font-weight: 500;
}

.generate-form,
.generate-grid,
.replace-row {
  padding: 8px;
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.panel-foot {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  letter-spacing: 0.08em;
  border-top: 2px solid var(--bold-ink, #0a0a0a);
}

.transcript-panel :deep(button) {
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-body, sans-serif);
  font-size: 11px;
  font-weight: 800;
  cursor: pointer;
}

.transcript-error {
  color: #fff;
  background: var(--bold-red, #ff3b30);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-size: 11px;
  font-weight: 700;
}

.transcript-warn {
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-warn, #ffcf6b);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-size: 11px;
  font-weight: 600;
}

.transcript-empty {
  color: var(--bold-muted, #5f5f57);
  background: var(--bold-paper, #f3f0e4);
  border: 2px dashed var(--bold-ink, #0a0a0a);
  font-size: 12px;
  text-align: center;
}

.transcript-panel :deep(.el-button) {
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

.transcript-panel :deep(.el-button:hover:not(.is-disabled)) {
  color: var(--bold-panel, #fffdf4);
  background: var(--bold-ink, #0a0a0a);
}

.transcript-panel :deep(.el-button--primary) {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border-color: var(--bold-ink, #0a0a0a);
}

.transcript-panel :deep(.el-input__wrapper),
.transcript-panel :deep(.el-select__wrapper),
.transcript-panel :deep(.el-textarea__inner),
.transcript-panel :deep(.el-input-number) {
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  box-shadow: none;
}</style>