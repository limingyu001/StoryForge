<script setup lang="ts">
import { computed, ref, watch } from 'vue'

import { extractErrorMessage } from '@/api/client'
import { getAnalysisDetail, getApiErrorStatus } from '@/api/analysis'
import type {
  AnalysisDetail,
  AnalysisSpan,
  AnalysisWarning,
} from '@/types/analysis'
import { formatClock, formatSpan } from './format'

const props = defineProps<{
  modelValue: boolean
  runId: string
  mediaId: string
  mediaName: string
}>()

const emit = defineEmits<{
  (event: 'update:modelValue', value: boolean): void
  (event: 'seek', payload: { mediaId: string; startMs: number }): void
}>()

const loading = ref(false)
const detail = ref<AnalysisDetail | null>(null)
const error = ref('')
const notFound = ref(false)
let requestToken = 0

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value),
})

const meta = computed(() => detail.value?.meta)
const overall = computed(() => detail.value?.overall)
const scenes = computed(() => detail.value?.scenes ?? [])
const moments = computed(() => detail.value?.key_moments ?? [])
const utterances = computed(
  () => detail.value?.dimensions?.speech?.utterances ?? [],
)
const audioEvents = computed(() => detail.value?.dimensions?.audio?.events ?? [])
const visualSegments = computed(
  () => detail.value?.dimensions?.visual?.segments ?? [],
)
const warnings = computed(() =>
  (meta.value?.warnings ?? [])
    .map((warning) => warningText(warning))
    .filter((warning) => warning.trim().length > 0),
)

const hasStructuredBody = computed(() => {
  if (!detail.value) return false
  return (
    Boolean(overall.value) ||
    scenes.value.length > 0 ||
    moments.value.length > 0 ||
    utterances.value.length > 0 ||
    audioEvents.value.length > 0 ||
    visualSegments.value.length > 0
  )
})

watch(
  () => [props.modelValue, props.runId] as const,
  ([open, runId]) => {
    if (!open) return
    if (!runId) {
      loading.value = false
      detail.value = null
      notFound.value = false
      error.value = '还没有可查看的分析详情。'
      return
    }
    void loadDetail(runId)
  },
)

function warningText(warning: AnalysisWarning): string {
  if (typeof warning === 'string') return warning
  const message = warning.message
  if (typeof message === 'string' && message) return message
  const code = warning.code
  return typeof code === 'string' ? code : '未知提示'
}

async function loadDetail(runId: string) {
  const token = ++requestToken
  loading.value = true
  detail.value = null
  error.value = ''
  notFound.value = false
  try {
    const result = await getAnalysisDetail(runId)
    if (token !== requestToken) return
    detail.value = result
  } catch (raw) {
    if (token !== requestToken) return
    if (getApiErrorStatus(raw) === 404) {
      notFound.value = true
    } else {
      error.value = extractErrorMessage(raw)
    }
  } finally {
    if (token === requestToken) loading.value = false
  }
}

function seekTo(span: AnalysisSpan | undefined | null) {
  if (!span || span.start_ms == null) return
  emit('seek', { mediaId: props.mediaId, startMs: Math.max(0, span.start_ms) })
}

function typeLabel(value: unknown): string {
  if (value === true) return '有音轨'
  if (value === false) return '无音轨'
  return '—'
}
</script>

<template>
  <el-drawer
    v-model="visible"
    class="analysis-drawer"
    size="min(780px, 100vw)"
    append-to-body
    destroy-on-close
  >
    <template #header>
      <div class="drawer-head">
        <span class="drawer-kicker">FULL ANALYSIS DETAIL</span>
        <h2>完整分析详情</h2>
        <p v-if="mediaName" class="drawer-media">{{ mediaName }}</p>
      </div>
    </template>

    <div class="drawer-body">
      <div v-if="loading" class="detail-loading" aria-live="polite">
        <p>正在读取完整分析详情…</p>
        <span class="loading-line"></span>
        <span class="loading-line"></span>
        <span class="loading-line loading-line--short"></span>
      </div>

      <div v-else-if="notFound" class="state-box">
        <span class="state-code">404</span>
        <h3>完整分析详情还没生成</h3>
        <p>
          这份详情可能还在整理，或者这次运行没有保留详情文件。摘要和场景列表仍然可以正常查看。
        </p>
        <el-button @click="loadDetail(runId)">再试一次</el-button>
      </div>

      <div v-else-if="error" class="state-box state-box--error" role="alert">
        <span class="state-code">!</span>
        <h3>详情没有打开</h3>
        <p>{{ error }}</p>
        <el-button @click="loadDetail(runId)">再试一次</el-button>
      </div>

      <div v-else-if="detail" class="detail-content">
        <section class="sheet">
          <header class="sheet-head">
            <span class="sheet-index">01</span>
            <h3>整体摘要</h3>
            <span class="sheet-count">
              {{ overall?.title || mediaName || detail.meta?.source_video || '未命名' }}
            </span>
          </header>

          <dl class="meta-grid">
            <div>
              <dt>时长</dt>
              <dd>{{ meta?.duration_ms != null ? formatClock(meta.duration_ms) : '—' }}</dd>
            </div>
            <div>
              <dt>音轨</dt>
              <dd>{{ typeLabel(meta?.has_audio) }}</dd>
            </div>
            <div>
              <dt>分析时间</dt>
              <dd>{{ meta?.analyzed_at_utc || '—' }}</dd>
            </div>
            <div>
              <dt>文档版本</dt>
              <dd>{{ detail.schema_version || '—' }}</dd>
            </div>
          </dl>

          <template v-if="overall">
            <h4 class="detail-title">{{ overall.title || mediaName }}</h4>
            <p v-if="overall.one_line_summary" class="one-line">
              {{ overall.one_line_summary }}
            </p>
            <p v-if="overall.summary" class="long-summary">{{ overall.summary }}</p>

            <div v-if="overall.content_type || overall.tone?.length" class="tag-row">
              <span v-if="overall.content_type" class="tag tag--accent">
                {{ overall.content_type }}
              </span>
              <span
                v-for="tone in (overall.tone ?? []).slice(0, 6)"
                :key="tone"
                class="tag"
              >
                {{ tone }}
              </span>
            </div>

            <div v-if="overall.keywords?.length" class="keyword-row">
              <span v-for="keyword in (overall.keywords ?? []).slice(0, 12)" :key="keyword">
                # {{ keyword }}
              </span>
            </div>

            <div
              v-if="overall.main_subjects?.length || overall.locations?.length"
              class="entity-grid"
            >
              <div v-if="overall.main_subjects?.length" class="entity-group">
                <span class="entity-label">主要对象</span>
                <ul>
                  <li v-for="(subject, index) in overall.main_subjects" :key="index">
                    <strong>{{ subject.name || '未命名' }}</strong>
                    <span v-if="subject.description"> · {{ subject.description }}</span>
                  </li>
                </ul>
              </div>
              <div v-if="overall.locations?.length" class="entity-group">
                <span class="entity-label">地点</span>
                <ul>
                  <li v-for="(location, index) in overall.locations" :key="index">
                    <strong>{{ location.name || '未命名' }}</strong>
                    <span v-if="location.description"> · {{ location.description }}</span>
                  </li>
                </ul>
              </div>
            </div>

            <div v-if="overall.narrative_structure?.length" class="sub-block">
              <span class="sub-label">叙事结构</span>
              <div class="stack-list">
                <button
                  v-for="(step, index) in overall.narrative_structure"
                  :key="index"
                  type="button"
                  class="seek-row"
                  :disabled="step.span?.start_ms == null"
                  @click="seekTo(step.span)"
                >
                  <span class="row-time">{{ formatSpan(step.span) }}</span>
                  <span class="row-copy">
                    <strong>{{ step.name || `段落 ${index + 1}` }}</strong>
                    <span v-if="step.description">{{ step.description }}</span>
                  </span>
                </button>
              </div>
            </div>

            <div v-if="overall.cross_modal_insights?.length" class="sub-block">
              <span class="sub-label">声画观察</span>
              <ul class="text-list">
                <li v-for="(insight, index) in overall.cross_modal_insights" :key="index">
                  {{ insight }}
                </li>
              </ul>
            </div>

            <div v-if="overall.editing_suggestions?.length" class="sub-block">
              <span class="sub-label">剪辑建议</span>
              <div class="stack-list">
                <button
                  v-for="(suggestion, index) in overall.editing_suggestions"
                  :key="index"
                  type="button"
                  class="seek-row"
                  :disabled="suggestion.span?.start_ms == null"
                  @click="seekTo(suggestion.span)"
                >
                  <span class="row-time">{{ formatSpan(suggestion.span) }}</span>
                  <span class="row-copy">
                    <strong>{{ suggestion.suggestion || '剪辑建议' }}</strong>
                    <span v-if="suggestion.reason">{{ suggestion.reason }}</span>
                  </span>
                </button>
              </div>
            </div>
          </template>
          <p v-else class="placeholder">详情里没有整体摘要。</p>
        </section>

        <section v-if="warnings.length" class="sheet sheet--warn">
          <header class="sheet-head">
            <span class="sheet-index">!</span>
            <h3>分析提示</h3>
            <span class="sheet-count">{{ warnings.length }} 条</span>
          </header>
          <ul class="text-list">
            <li v-for="(warning, index) in warnings" :key="index">{{ warning }}</li>
          </ul>
        </section>

        <section v-if="scenes.length" class="sheet">
          <header class="sheet-head">
            <span class="sheet-index">02</span>
            <h3>场景</h3>
            <span class="sheet-count">共 {{ scenes.length }} 段</span>
          </header>
          <div class="stack-list">
            <button
              v-for="(scene, index) in scenes"
              :key="scene.scene_id || index"
              type="button"
              class="seek-row seek-row--scene"
              :disabled="scene.span?.start_ms == null"
              @click="seekTo(scene.span)"
            >
              <span class="scene-no">{{ String(index + 1).padStart(2, '0') }}</span>
              <span class="row-time">{{ formatSpan(scene.span) }}</span>
              <span class="row-copy">
                <strong>{{ scene.summary || scene.scene_id || '场景' }}</strong>
                <span v-if="scene.narrative_role || scene.highlight || scene.tags?.length" class="mini-tags">
                  <span v-if="scene.narrative_role" class="tag">{{ scene.narrative_role }}</span>
                  <span v-if="scene.highlight" class="tag tag--accent">高光</span>
                  <span v-for="tag in scene.tags ?? []" :key="tag" class="tag">{{ tag }}</span>
                </span>
                <span
                  v-for="(note, noteIndex) in scene.cross_modal ?? []"
                  :key="noteIndex"
                  class="scene-note"
                >
                  {{ note }}
                </span>
                <span v-if="scene.usable_ranges?.length" class="scene-ranges">
                  可用区间：
                  <template v-for="(range, rangeIndex) in scene.usable_ranges" :key="rangeIndex">
                    {{ formatSpan(range) }}<template v-if="rangeIndex < scene.usable_ranges.length - 1">、</template>
                  </template>
                </span>
              </span>
            </button>
          </div>
        </section>

        <section v-if="moments.length" class="sheet">
          <header class="sheet-head">
            <span class="sheet-index">03</span>
            <h3>关键瞬间</h3>
            <span class="sheet-count">{{ moments.length }} 个</span>
          </header>
          <div class="stack-list">
            <button
              v-for="(moment, index) in moments"
              :key="moment.moment_id || index"
              type="button"
              class="seek-row"
              :disabled="moment.span?.start_ms == null"
              @click="seekTo(moment.span)"
            >
              <span class="row-time">{{ formatSpan(moment.span) }}</span>
              <span class="row-copy">
                <strong>{{ moment.title || moment.moment_id || '关键瞬间' }}</strong>
                <span v-if="moment.description">{{ moment.description }}</span>
                <span v-if="moment.reason" class="row-note">理由：{{ moment.reason }}</span>
              </span>
            </button>
          </div>
        </section>

        <section v-if="utterances.length" class="sheet">
          <header class="sheet-head">
            <span class="sheet-index">04</span>
            <h3>对白 / 转写</h3>
            <span class="sheet-count">{{ utterances.length }} 句</span>
          </header>
          <div class="stack-list">
            <button
              v-for="(utterance, index) in utterances"
              :key="utterance.utterance_id || index"
              type="button"
              class="seek-row"
              :disabled="utterance.span?.start_ms == null"
              @click="seekTo(utterance.span)"
            >
              <span class="row-time">{{ formatSpan(utterance.span) }}</span>
              <span class="row-copy">
                <strong>{{ utterance.text || '（空白转写）' }}</strong>
                <span v-if="utterance.utterance_id" class="row-note">{{ utterance.utterance_id }}</span>
              </span>
            </button>
          </div>
        </section>

        <section v-if="audioEvents.length" class="sheet">
          <header class="sheet-head">
            <span class="sheet-index">05</span>
            <h3>声音事件</h3>
            <span class="sheet-count">{{ audioEvents.length }} 个</span>
          </header>
          <div class="stack-list">
            <button
              v-for="(event, index) in audioEvents"
              :key="event.event_id || index"
              type="button"
              class="seek-row"
              :disabled="event.span?.start_ms == null"
              @click="seekTo(event.span)"
            >
              <span class="row-time">{{ formatSpan(event.span) }}</span>
              <span class="row-copy">
                <strong>{{ event.label || event.event_id || '声音事件' }}</strong>
              </span>
            </button>
          </div>
        </section>

        <section v-if="visualSegments.length" class="sheet">
          <header class="sheet-head">
            <span class="sheet-index">06</span>
            <h3>画面观察</h3>
            <span class="sheet-count">{{ visualSegments.length }} 段</span>
          </header>
          <div class="stack-list">
            <details
              v-for="(segment, index) in visualSegments"
              :key="segment.segment_id || index"
              class="segment-fold"
              :open="index === 0"
            >
              <summary>
                <span class="row-time">{{ formatSpan(segment.span) }}</span>
                <span class="segment-title">{{ segment.segment_id || `画面段 ${index + 1}` }}</span>
                <span class="segment-count">
                  {{ segment.frames?.length ?? 0 }} 帧 · {{ segment.changes?.length ?? 0 }} 处变化
                </span>
              </summary>
              <div class="segment-body">
                <div v-if="segment.frames?.length" class="frame-list">
                  <button
                    v-for="(frame, frameIndex) in segment.frames"
                    :key="frameIndex"
                    type="button"
                    class="frame-item"
                    :disabled="frame.timestamp_ms == null"
                    @click="seekTo({ start_ms: frame.timestamp_ms ?? null, end_ms: null })"
                  >
                    <span class="frame-time">
                      {{ frame.timestamp_ms != null ? formatClock(frame.timestamp_ms) : '--:--' }}
                    </span>
                    <span class="frame-desc">{{ frame.description || '画面帧' }}</span>
                  </button>
                </div>
                <div v-if="segment.changes?.length" class="change-list">
                  <button
                    v-for="(change, changeIndex) in segment.changes"
                    :key="change.change_id || changeIndex"
                    type="button"
                    class="seek-row seek-row--compact"
                    :disabled="change.span?.start_ms == null"
                    @click="seekTo(change.span)"
                  >
                    <span class="row-time">{{ formatSpan(change.span) }}</span>
                    <span class="row-copy">
                      <strong>变化</strong>
                      <span>{{ change.description || change.change_id }}</span>
                    </span>
                  </button>
                </div>
              </div>
            </details>
          </div>
        </section>

        <p v-if="!hasStructuredBody" class="placeholder">
          详情文档里暂时没有可展示的结构化内容。
        </p>
      </div>
    </div>
  </el-drawer>
</template>

<style scoped>
:global(.analysis-drawer .el-drawer__header) {
  margin-bottom: 0;
  padding: 16px 22px 14px;
  border-bottom: 1px solid var(--ink-100);
}

:global(.analysis-drawer .el-drawer__body) {
  padding: 0;
  overflow-y: auto;
}

.drawer-head {
  display: grid;
  gap: 2px;
  min-width: 0;
}

.drawer-kicker {
  color: var(--thread-600);
  font-family: var(--font-mono);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.12em;
}

.drawer-head h2 {
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 22px;
  line-height: 1.25;
}

.drawer-media {
  overflow: hidden;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.drawer-body {
  min-height: 100%;
  padding: 18px 22px 32px;
  color: var(--ink-900);
  background-color: var(--paper-100);
  background-image: var(--grain);
  background-size: 160px 160px;
}

.detail-loading {
  display: grid;
  gap: 10px;
  padding: 8px 0;
  color: var(--ink-500);
  font-size: 12px;
}

.loading-line {
  height: 12px;
  background: var(--paper-300);
  border-radius: 2px;
  opacity: 0.6;
  animation: shimmer 1.4s ease-in-out infinite;
}

.loading-line--short {
  width: 60%;
}

.detail-content {
  display: grid;
  gap: 14px;
}

.sheet {
  padding: 16px 17px;
  background: linear-gradient(180deg, var(--paper-50), var(--paper-100));
  border: 1px solid rgba(35, 28, 22, 0.24);
  border-radius: 4px;
  box-shadow: var(--shadow-paper-sm);
}

.sheet--warn {
  border-left: 3px solid var(--warning);
}

.sheet-head {
  display: flex;
  align-items: center;
  gap: 8px;
  padding-bottom: 10px;
  margin-bottom: 12px;
  border-bottom: 1px dashed var(--ink-100);
}

.sheet-index {
  display: grid;
  width: 22px;
  height: 22px;
  flex: 0 0 auto;
  place-items: center;
  color: var(--paper-50);
  background: var(--ink-900);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 10px;
  font-weight: 700;
}

.sheet-head h3 {
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 17px;
  line-height: 1.2;
}

.sheet-count {
  margin-left: auto;
  overflow: hidden;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.meta-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 14px;
  margin: 0 0 14px;
}

.meta-grid div {
  min-width: 0;
}

.meta-grid dt {
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
  letter-spacing: 0.04em;
}

.meta-grid dd {
  margin: 1px 0 0;
  overflow-wrap: anywhere;
  color: var(--ink-900);
  font-family: var(--font-mono);
  font-size: 11px;
}

.detail-title {
  margin: 0 0 4px;
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 20px;
  line-height: 1.3;
}

.one-line {
  color: var(--ink-700);
  font-size: 14px;
  font-weight: 600;
  line-height: 1.6;
}

.long-summary {
  margin-top: 8px;
  color: var(--ink-700);
  font-size: 13px;
  line-height: 1.85;
  white-space: pre-wrap;
}

.tag-row {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  margin-top: 10px;
}

.tag {
  padding: 1px 6px;
  color: var(--ink-700);
  background: var(--paper-200);
  border: 1px solid rgba(35, 28, 22, 0.14);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 10px;
  line-height: 1.7;
}

.tag--accent {
  color: var(--thread-700);
  background: var(--thread-100);
  border-color: rgba(182, 58, 46, 0.32);
}

.keyword-row {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
  margin-top: 8px;
  color: var(--ink-500);
  font-size: 12px;
}

.entity-grid {
  display: grid;
  gap: 10px;
  margin-top: 12px;
  padding-top: 10px;
  border-top: 1px dashed var(--ink-100);
}

.entity-group {
  display: grid;
  gap: 4px;
}

.entity-label,
.sub-label {
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
  letter-spacing: 0.05em;
}

.entity-group ul,
.text-list {
  display: grid;
  gap: 4px;
  margin: 0;
  padding-left: 16px;
  color: var(--ink-700);
  font-size: 12px;
  line-height: 1.7;
}

.sub-block {
  display: grid;
  gap: 7px;
  margin-top: 14px;
  padding-top: 10px;
  border-top: 1px dashed var(--ink-100);
}

.stack-list {
  display: grid;
  gap: 6px;
}

.seek-row {
  display: grid;
  grid-template-columns: 92px minmax(0, 1fr);
  gap: 10px;
  align-items: start;
  width: 100%;
  padding: 8px 10px;
  color: var(--ink-900);
  background: var(--paper-50);
  border: 1px solid rgba(35, 28, 22, 0.16);
  border-radius: 3px;
  text-align: left;
  transition:
    border-color var(--dur-fast) var(--ease-paper),
    box-shadow var(--dur-fast) var(--ease-paper);
}

.seek-row:hover:not(:disabled),
.seek-row:focus-visible:not(:disabled) {
  border-color: var(--thread-600);
  box-shadow: var(--shadow-paper-sm);
}

.seek-row:disabled {
  cursor: default;
  opacity: 0.85;
}

.seek-row--scene {
  grid-template-columns: 24px 92px minmax(0, 1fr);
}

.seek-row--compact {
  padding: 6px 8px;
}

.scene-no {
  color: var(--ink-300);
  font-family: var(--font-mono);
  font-size: 10px;
  line-height: 1.9;
}

.row-time {
  color: var(--thread-700);
  font-family: var(--font-mono);
  font-size: 10px;
  line-height: 1.8;
  white-space: nowrap;
}

.row-copy {
  display: grid;
  gap: 3px;
  min-width: 0;
  color: var(--ink-700);
  font-size: 12px;
  line-height: 1.65;
  overflow-wrap: anywhere;
}

.row-copy strong {
  color: var(--ink-900);
  font-size: 13px;
  font-weight: 700;
}

.row-note {
  color: var(--ink-500);
  font-size: 11px;
}

.mini-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.scene-note {
  color: var(--ink-500);
  font-size: 11px;
}

.scene-ranges {
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
}

.segment-fold {
  background: var(--paper-50);
  border: 1px solid rgba(35, 28, 22, 0.16);
  border-radius: 3px;
}

.segment-fold > summary {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 10px;
  padding: 9px 10px;
  cursor: pointer;
  list-style: none;
}

.segment-fold > summary::-webkit-details-marker {
  display: none;
}

.segment-fold > summary::before {
  color: var(--thread-600);
  content: "▸";
  font-size: 11px;
}

.segment-fold[open] > summary::before {
  content: "▾";
}

.segment-title {
  color: var(--ink-900);
  font-size: 12px;
  font-weight: 700;
}

.segment-count {
  margin-left: auto;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
}

.segment-body {
  display: grid;
  gap: 6px;
  padding: 0 10px 10px;
  border-top: 1px dashed var(--ink-100);
}

.frame-list,
.change-list {
  display: grid;
  gap: 4px;
  margin-top: 8px;
}

.frame-item {
  display: grid;
  grid-template-columns: 64px minmax(0, 1fr);
  gap: 8px;
  padding: 5px 7px;
  color: var(--ink-700);
  background: transparent;
  border: 1px solid transparent;
  border-radius: 2px;
  font-size: 12px;
  text-align: left;
}

.frame-item:hover:not(:disabled) {
  background: var(--paper-100);
  border-color: var(--ink-100);
}

.frame-item:disabled {
  cursor: default;
}

.frame-time {
  color: var(--thread-700);
  font-family: var(--font-mono);
  font-size: 10px;
  line-height: 1.8;
}

.frame-desc {
  overflow-wrap: anywhere;
}

.state-box {
  display: grid;
  justify-items: center;
  gap: 8px;
  padding: 32px 20px;
  text-align: center;
  background: var(--paper-50);
  border: 1px dashed var(--ink-300);
  border-radius: 4px;
}

.state-box--error {
  border-color: var(--danger);
}

.state-code {
  display: grid;
  width: 34px;
  height: 34px;
  place-items: center;
  color: var(--paper-50);
  background: var(--ink-900);
  border-radius: 3px;
  font-family: var(--font-mono);
  font-size: 12px;
  font-weight: 700;
}

.state-box--error .state-code {
  background: var(--danger);
}

.state-box h3 {
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 18px;
}

.state-box p {
  max-width: 420px;
  color: var(--ink-500);
  font-size: 12px;
  line-height: 1.75;
}

.placeholder {
  padding: 14px;
  color: var(--ink-500);
  background: rgba(252, 248, 238, 0.55);
  border: 1px dashed var(--ink-100);
  border-radius: 3px;
  font-size: 12px;
}

@keyframes shimmer {
  0%,
  100% {
    opacity: 0.45;
  }
  50% {
    opacity: 0.9;
  }
}

@media (max-width: 767px) {
  :global(.analysis-drawer .el-drawer__header) {
    padding: 12px 14px;
  }

  .drawer-body {
    padding: 14px 12px 26px;
  }

  .sheet {
    padding: 13px 12px;
  }

  .meta-grid {
    grid-template-columns: 1fr;
  }

  .seek-row,
  .seek-row--scene {
    grid-template-columns: 1fr;
    gap: 4px;
    min-height: 44px;
  }

  .seek-row--scene {
    grid-template-columns: 22px minmax(0, 1fr);
  }

  .seek-row--scene .row-time {
    grid-column: 2;
  }

  .seek-row--scene .row-copy {
    grid-column: 2;
  }

  .frame-item {
    min-height: 44px;
    align-items: center;
  }

  .segment-fold > summary {
    min-height: 44px;
  }
}
</style>