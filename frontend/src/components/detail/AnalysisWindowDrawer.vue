<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Search } from '@element-plus/icons-vue'

import { extractErrorMessage } from '@/api/client'
import { getAnalysisWindow, getApiErrorStatus } from '@/api/analysis'
import type {
  AnalysisWindowQuery,
  AnalysisWindowResponse,
  AnalysisSpanRead,
} from '@/types/analysis'
import { formatClock, formatSpan, kindLabel } from './format'

const props = defineProps<{
  modelValue: boolean
  projectId: string
  assetId: string
  assetName: string
}>()

const emit = defineEmits<{
  (event: 'update:modelValue', value: boolean): void
  (event: 'seek', payload: { name: string; startMs: number }): void
}>()

const WINDOW_KINDS = ['scene', 'moment', 'utterance', 'audio_event', 'frame', 'change']

const startSec = ref<number | undefined>(undefined)
const endSec = ref<number | undefined>(undefined)
const maxFrames = ref(8)
const kinds = ref<string[]>([])
const validationError = ref('')

const loading = ref(false)
const error = ref('')
const notFound = ref(false)
const result = ref<AnalysisWindowResponse | null>(null)
const hasLoaded = ref(false)
let requestToken = 0

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value),
})

const isEmpty = computed(() => {
  const data = result.value
  if (!data) return true
  return (
    data.scenes.length === 0 &&
    data.moments.length === 0 &&
    data.utterances.length === 0 &&
    data.audio_events.length === 0 &&
    data.frames.length === 0 &&
    data.changes.length === 0
  )
})

const counts = computed(() => {
  const data = result.value
  if (!data) return []
  return [
    { label: '场景', value: data.scenes.length },
    { label: '瞬间', value: data.moments.length },
    { label: '对白', value: data.utterances.length },
    { label: '声音', value: data.audio_events.length },
    { label: '画面帧', value: data.frames.length },
    { label: '变化', value: data.changes.length },
  ]
})

watch(
  () => [props.modelValue, props.assetId, props.projectId] as const,
  ([open, assetId, projectId]) => {
    if (!open) return
    startSec.value = undefined
    endSec.value = undefined
    maxFrames.value = 8
    kinds.value = []
    validationError.value = ''
    hasLoaded.value = false
    if (!assetId || !projectId) {
      loading.value = false
      result.value = null
      error.value = '还没有选定素材。'
      return
    }
    void loadWindow()
  },
)

async function loadWindow() {
  validationError.value = ''
  error.value = ''
  notFound.value = false

  if (
    typeof startSec.value === 'number' &&
    typeof endSec.value === 'number' &&
    startSec.value >= endSec.value
  ) {
    validationError.value = '起始时间要小于结束时间。'
    return
  }

  const query: AnalysisWindowQuery = {
    max_frames: Math.min(8, Math.max(0, maxFrames.value ?? 8)),
  }
  if (typeof startSec.value === 'number') {
    query.start_ms = Math.max(0, Math.round(startSec.value * 1000))
  }
  if (typeof endSec.value === 'number') {
    query.end_ms = Math.max(0, Math.round(endSec.value * 1000))
  }
  if (kinds.value.length) query.kinds = [...kinds.value]

  const token = ++requestToken
  loading.value = true
  try {
    const data = await getAnalysisWindow(props.projectId, props.assetId, query)
    if (token !== requestToken) return
    result.value = data
    hasLoaded.value = true
  } catch (raw) {
    if (token !== requestToken) return
    result.value = null
    hasLoaded.value = true
    const status = getApiErrorStatus(raw)
    if (status === 404) notFound.value = true
    else error.value = extractErrorMessage(raw)
  } finally {
    if (token === requestToken) loading.value = false
  }
}

function seek(startMs: number | null | undefined) {
  if (startMs == null) return
  emit('seek', { name: props.assetName, startMs: Math.max(0, startMs) })
}

function seekSpan(span: AnalysisSpanRead) {
  seek(span.start_ms)
}
</script>

<template>
  <el-drawer
    v-model="visible"
    class="window-drawer"
    size="min(700px, 100vw)"
    append-to-body
    destroy-on-close
  >
    <template #header>
      <div class="drawer-head">
        <span class="drawer-kicker">ANALYSIS WINDOW</span>
        <h2>分析窗口</h2>
        <p v-if="assetName" class="drawer-asset">{{ assetName }}</p>
      </div>
    </template>

    <div class="drawer-body">
      <form class="window-form" @submit.prevent="loadWindow">
        <div class="window-fields">
          <div class="field field--time">
            <span class="field-label">时间窗（秒）</span>
            <div class="time-range">
              <el-input-number
                v-model="startSec"
                :min="0"
                :step="1"
                :controls="false"
                placeholder="起"
                :disabled="loading"
                aria-label="窗口起始时间（秒）"
              />
              <span class="time-dash" aria-hidden="true">—</span>
              <el-input-number
                v-model="endSec"
                :min="0"
                :step="1"
                :controls="false"
                placeholder="止"
                :disabled="loading"
                aria-label="窗口结束时间（秒）"
              />
            </div>
          </div>

          <div class="field field--kinds">
            <span class="field-label">内容类型</span>
            <el-select
              v-model="kinds"
              multiple
              collapse-tags
              collapse-tags-tooltip
              clearable
              placeholder="全部类型"
              :disabled="loading"
              aria-label="窗口内容类型"
            >
              <el-option
                v-for="kind in WINDOW_KINDS"
                :key="kind"
                :label="kindLabel(kind)"
                :value="kind"
              />
            </el-select>
          </div>

          <div class="field field--frames">
            <span class="field-label">最多帧</span>
            <el-input-number
              v-model="maxFrames"
              :min="0"
              :max="8"
              :step="1"
              :controls="false"
              :disabled="loading"
              aria-label="最多返回画面帧"
            />
          </div>

          <el-button
            type="primary"
            native-type="submit"
            :loading="loading"
            class="window-submit"
          >
            <el-icon v-if="!loading"><Search /></el-icon>
            查看窗口
          </el-button>
        </div>
        <p class="form-tip">不填时间就是整段素材；画面帧最多返回 8 帧。</p>
        <p v-if="validationError" class="form-alert" role="alert">{{ validationError }}</p>
      </form>

      <div v-if="loading" class="state-box state-box--loading" aria-live="polite">
        <p>正在切取这个时间窗的分析…</p>
      </div>

      <div v-else-if="notFound" class="state-box">
        <span class="state-code">404</span>
        <h3>分析窗口还没有准备好</h3>
        <p>这个素材还没有生成可用的分析详情，先完成分析再来看看。</p>
        <el-button @click="loadWindow">再试一次</el-button>
      </div>

      <div v-else-if="error" class="state-box state-box--error" role="alert">
        <span class="state-code">!</span>
        <h3>分析窗口没有打开</h3>
        <p>{{ error }}</p>
        <el-button @click="loadWindow">再试一次</el-button>
      </div>

      <div v-else-if="result" class="window-result">
        <div class="window-summary">
          <div class="window-span">
            <span class="summary-label">当前窗口</span>
            <strong>{{ formatSpan(result.window) }}</strong>
          </div>
          <div class="summary-run">
            <span class="summary-label">运行编号</span>
            <code>{{ result.run_id }}</code>
          </div>
        </div>

        <dl class="count-grid">
          <div v-for="item in counts" :key="item.label">
            <dt>{{ item.label }}</dt>
            <dd>{{ item.value }}</dd>
          </div>
        </dl>

        <p v-if="result.truncated" class="truncated-note">
          这个窗口里的内容比较多，部分条目已按上限截断。可以缩小时间窗再看。
        </p>

        <section v-if="result.scenes.length" class="window-section">
          <h3>场景 <span>{{ result.scenes.length }}</span></h3>
          <button
            v-for="(scene, index) in result.scenes"
            :key="scene.ref || index"
            type="button"
            class="window-row"
            @click="seekSpan(scene.span)"
          >
            <span class="row-time">{{ formatSpan(scene.span) }}</span>
            <span class="row-copy">
              <strong>{{ scene.summary || scene.scene_id || '场景' }}</strong>
              <span class="row-tags">
                <span v-if="scene.narrative_role" class="tag">{{ scene.narrative_role }}</span>
                <span v-for="tag in scene.tags" :key="tag" class="tag">{{ tag }}</span>
              </span>
            </span>
          </button>
        </section>

        <section v-if="result.moments.length" class="window-section">
          <h3>关键瞬间 <span>{{ result.moments.length }}</span></h3>
          <button
            v-for="(moment, index) in result.moments"
            :key="moment.ref || index"
            type="button"
            class="window-row"
            @click="seekSpan(moment.span)"
          >
            <span class="row-time">{{ formatSpan(moment.span) }}</span>
            <span class="row-copy">
              <strong>{{ moment.title || moment.moment_id || '关键瞬间' }}</strong>
              <span v-if="moment.reason">{{ moment.reason }}</span>
            </span>
          </button>
        </section>

        <section v-if="result.utterances.length" class="window-section">
          <h3>对白 <span>{{ result.utterances.length }}</span></h3>
          <button
            v-for="(utterance, index) in result.utterances"
            :key="utterance.ref || index"
            type="button"
            class="window-row"
            @click="seekSpan(utterance.span)"
          >
            <span class="row-time">{{ formatSpan(utterance.span) }}</span>
            <span class="row-copy">
              <strong>{{ utterance.text || '（空白转写）' }}</strong>
            </span>
          </button>
        </section>

        <section v-if="result.audio_events.length" class="window-section">
          <h3>声音事件 <span>{{ result.audio_events.length }}</span></h3>
          <button
            v-for="(event, index) in result.audio_events"
            :key="event.ref || index"
            type="button"
            class="window-row"
            @click="seekSpan(event.span)"
          >
            <span class="row-time">{{ formatSpan(event.span) }}</span>
            <span class="row-copy">
              <strong>{{ event.label || event.event_id || '声音事件' }}</strong>
            </span>
          </button>
        </section>

        <section v-if="result.frames.length" class="window-section">
          <h3>画面帧 <span>{{ result.frames.length }}</span></h3>
          <button
            v-for="(frame, index) in result.frames"
            :key="frame.ref || index"
            type="button"
            class="window-row"
            @click="seek(frame.timestamp_ms)"
          >
            <span class="row-time">{{ formatClock(frame.timestamp_ms) }}</span>
            <span class="row-copy">
              <strong>{{ frame.description || '画面帧' }}</strong>
              <span v-if="frame.reason">标注原因：{{ frame.reason }}</span>
            </span>
          </button>
        </section>

        <section v-if="result.changes.length" class="window-section">
          <h3>画面变化 <span>{{ result.changes.length }}</span></h3>
          <button
            v-for="(change, index) in result.changes"
            :key="change.ref || index"
            type="button"
            class="window-row"
            @click="seekSpan(change.span)"
          >
            <span class="row-time">{{ formatSpan(change.span) }}</span>
            <span class="row-copy">
              <strong>{{ change.description || change.change_id || '画面变化' }}</strong>
            </span>
          </button>
        </section>

        <p v-if="isEmpty" class="window-empty">
          这个时间窗里没有对应的分析条目，换个时间范围或类型试试。
        </p>

        <p v-if="result.usable_ranges.length" class="usable-ranges">
          <span class="summary-label">可用区间</span>
          {{ result.usable_ranges.map((range) => formatSpan(range)).join('、') }}
        </p>
      </div>

      <div v-else-if="hasLoaded" class="state-box">
        <p>还没有可展示的分析窗口。</p>
      </div>
    </div>
  </el-drawer>
</template>

<style scoped>
:global(.window-drawer .el-drawer__header) {
  margin-bottom: 0;
  padding: 16px 22px 14px;
  border-bottom: 1px solid var(--ink-100);
}

:global(.window-drawer .el-drawer__body) {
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

.drawer-asset {
  overflow: hidden;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.drawer-body {
  min-height: 100%;
  padding: 16px 22px 30px;
  color: var(--ink-900);
  background-color: var(--paper-100);
  background-image: var(--grain);
  background-size: 160px 160px;
}

.window-form {
  display: grid;
  gap: 8px;
  padding: 13px 14px;
  margin-bottom: 14px;
  background: var(--paper-50);
  border: 1px solid rgba(35, 28, 22, 0.22);
  border-radius: 4px;
  box-shadow: var(--shadow-paper-sm);
}

.window-fields {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 10px;
}

.field {
  display: grid;
  gap: 4px;
  min-width: 0;
}

.field--time {
  flex: 1 1 180px;
}

.field--kinds {
  flex: 1 1 160px;
}

.field--frames {
  flex: 0 0 78px;
}

.field-label,
.summary-label {
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
  letter-spacing: 0.04em;
}

.field :deep(.el-select),
.field :deep(.el-input-number) {
  width: 100%;
}

.field :deep(.el-input-number .el-input__inner) {
  text-align: left;
}

.time-range {
  display: flex;
  align-items: center;
  gap: 6px;
}

.time-range > :deep(.el-input-number) {
  min-width: 0;
  flex: 1 1 0;
}

.time-dash {
  flex: 0 0 auto;
  color: var(--ink-300);
  font-family: var(--font-mono);
  font-size: 11px;
}

.window-submit {
  flex: 0 0 auto;
  min-height: 34px;
}

.form-tip {
  color: var(--ink-300);
  font-size: 10px;
}

.form-alert {
  padding: 6px 9px;
  color: var(--danger);
  background: var(--paper-100);
  border-left: 3px solid var(--danger);
  font-size: 11px;
}

.window-result {
  display: grid;
  gap: 12px;
}

.window-summary {
  display: grid;
  gap: 8px;
  padding: 12px 14px;
  background: linear-gradient(180deg, var(--paper-50), var(--paper-100));
  border: 1px solid rgba(35, 28, 22, 0.22);
  border-radius: 4px;
}

.window-span,
.summary-run {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 6px 10px;
}

.window-span strong {
  color: var(--thread-700);
  font-family: var(--font-mono);
  font-size: 15px;
}

.summary-run code {
  overflow-wrap: anywhere;
  color: var(--ink-700);
  font-family: var(--font-mono);
  font-size: 10px;
}

.count-grid {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: 6px;
  margin: 0;
}

.count-grid div {
  padding: 6px 4px;
  text-align: center;
  background: var(--paper-50);
  border: 1px solid var(--ink-100);
  border-radius: 2px;
}

.count-grid dt {
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 9px;
}

.count-grid dd {
  margin: 1px 0 0;
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 17px;
  font-weight: 700;
  line-height: 1.2;
}

.truncated-note {
  padding: 8px 10px;
  color: var(--ink-700);
  background: var(--paper-50);
  border-left: 3px solid var(--warning);
  border-radius: 2px;
  font-size: 11px;
}

.window-section {
  display: grid;
  gap: 6px;
  padding: 12px 13px;
  background: linear-gradient(180deg, var(--paper-50), var(--paper-100));
  border: 1px solid rgba(35, 28, 22, 0.22);
  border-radius: 4px;
  box-shadow: var(--shadow-paper-sm);
}

.window-section h3 {
  display: flex;
  align-items: center;
  gap: 6px;
  padding-bottom: 7px;
  margin-bottom: 2px;
  color: var(--ink-900);
  border-bottom: 1px dashed var(--ink-100);
  font-family: var(--font-display);
  font-size: 15px;
}

.window-section h3 span {
  padding: 1px 5px;
  color: var(--paper-50);
  background: var(--ink-900);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 9px;
}

.window-row {
  display: grid;
  grid-template-columns: 92px minmax(0, 1fr);
  gap: 9px;
  align-items: start;
  width: 100%;
  padding: 7px 8px;
  color: var(--ink-900);
  background: var(--paper-50);
  border: 1px solid rgba(35, 28, 22, 0.14);
  border-radius: 3px;
  text-align: left;
  transition: border-color var(--dur-fast) var(--ease-paper);
}

.window-row:hover,
.window-row:focus-visible {
  border-color: var(--thread-600);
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
  gap: 2px;
  min-width: 0;
  color: var(--ink-700);
  font-size: 12px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}

.row-copy strong {
  color: var(--ink-900);
  font-size: 12px;
  font-weight: 700;
}

.row-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.tag {
  padding: 1px 5px;
  color: var(--ink-700);
  background: var(--paper-200);
  border: 1px solid rgba(35, 28, 22, 0.12);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 9px;
}

.window-empty,
.usable-ranges {
  padding: 10px 12px;
  color: var(--ink-500);
  background: rgba(252, 248, 238, 0.55);
  border: 1px dashed var(--ink-100);
  border-radius: 3px;
  font-size: 11px;
  line-height: 1.7;
}

.usable-ranges {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 8px;
  font-family: var(--font-mono);
}

.state-box {
  display: grid;
  justify-items: center;
  gap: 8px;
  padding: 28px 18px;
  text-align: center;
  background: var(--paper-50);
  border: 1px dashed var(--ink-300);
  border-radius: 4px;
}

.state-box--error {
  border-color: var(--danger);
}

.state-box--loading p {
  color: var(--ink-500);
  font-size: 12px;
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

@media (max-width: 767px) {
  :global(.window-drawer .el-drawer__header) {
    padding: 12px 14px;
  }

  .drawer-body {
    padding: 12px 12px 24px;
  }

  .window-fields {
    display: grid;
    grid-template-columns: 1fr 1fr;
  }

  .field--time,
  .field--kinds {
    grid-column: 1 / -1;
  }

  .window-submit {
    grid-column: 1 / -1;
    min-height: 44px;
  }

  .field :deep(.el-select__wrapper),
  .field :deep(.el-input__wrapper) {
    min-height: 44px;
  }

  .count-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }

  .window-row {
    grid-template-columns: 1fr;
    gap: 3px;
    min-height: 44px;
  }
}
</style>