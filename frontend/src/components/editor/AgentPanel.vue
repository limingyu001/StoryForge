<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { ElMessageBox } from 'element-plus'
import { Promotion, VideoPause } from '@element-plus/icons-vue'

import DraftTimelinePreview from '@/components/editor/DraftTimelinePreview.vue'
import { useAgentStore } from '@/stores/agent'
import type { AgentKeepDraftResult } from '@/types/agent'
import {
  agentStageLabel,
  countAgentSteps,
  flattenAgentSteps,
  formatStepDuration,
  type AgentStep,
  type AgentStepStatus,
} from '@/utils/agentSteps'

const props = defineProps<{
  projectId: string
  assetsById: Record<string, { name: string }>
  selectedItemIds: string[]
  playheadMs: number
  selectedItemLabel?: string
  draftMode?: boolean
}>()

const emit = defineEmits<{
  (event: 'completed'): void
  (event: 'discarded'): void
  (event: 'kept', result: AgentKeepDraftResult): void
  (event: 'toggle-draft'): void
}>()

const store = useAgentStore()
const input = ref('')
const logRef = ref<HTMLElement | null>(null)
const stepsRef = ref<HTMLElement | null>(null)
const artifactOpen = ref(false)
/** 步骤历史默认收起；运行中保持用户上一次的选择。 */
const showSteps = ref(false)
let notifiedTurn: string | null = null

const statusLabel = computed(() => {
  switch (store.status) {
    case 'queued':
    case 'running':
      return '剪辑中'
    case 'awaiting_user':
      return '等你回答'
    case 'completed':
      return '已完成'
    case 'partial':
      return '部分完成'
    case 'blocked':
      return '需要处理'
    case 'failed':
      return '失败'
    case 'cancelled':
      return '已停止'
    default:
      return '待命'
  }
})

// 草稿预览开关原先挂在顶部横幅上；横幅去掉后收到 AI 对话区里。
const draftAvailable = computed(() => Boolean(store.draftProject))

const canDiscard = computed(
  () => Boolean(store.draftId) && !store.running,
)

// A revision conflict means the formal document changed under the draft;
// keeping it would overwrite those edits, so only discard is offered then.
const canKeep = computed(
  () => canDiscard.value && !Boolean(store.turn?.result?.conflict),
)

const canSubmit = computed(
  () => Boolean(input.value.trim()) && !store.running && !store.starting && !store.busy,
)

const turnSummary = computed(() => {
  const value = store.turn?.result?.human_summary
  return typeof value === 'string' ? value : ''
})

const scopeLabel = computed(() => {
  const ids = props.selectedItemIds
  if (ids.length === 1 && props.selectedItemLabel) return `已选中 ${props.selectedItemLabel}`
  if (ids.length > 1) return `已选中 ${ids.length} 个对象`
  return '未选中对象 · 在时间线选中后 AI 只改它'
})

// --- 步骤历史 ----------------------------------------------------------------

const stepRows = computed(() => flattenAgentSteps(store.steps))
const stepCount = computed(() => countAgentSteps(store.steps))
const executedStepCount = computed(
  () => stepRows.value.filter((row) => row.step.status !== 'running').length,
)
const failedStepCount = computed(
  () => stepRows.value.filter((row) => row.step.status === 'failed').length,
)
const currentStep = computed<AgentStep | null>(() => store.currentStep)

function isCurrentStep(step: AgentStep): boolean {
  const active = currentStep.value
  return Boolean(active) && active!.id === step.id
}

function statusGlyph(status: AgentStepStatus): string {
  switch (status) {
    case 'done':
      return '✓'
    case 'failed':
      return '×'
    case 'skipped':
      return '–'
    default:
      return '●'
  }
}

const runOutcomeLabel = computed(() => {
  switch (store.status) {
    case 'completed':
      return '已完成'
    case 'partial':
      return '部分完成'
    case 'cancelled':
      return '已停止'
    case 'failed':
      return '失败'
    case 'blocked':
      return '需要处理'
    case 'awaiting_user':
      return '等你回答'
    default:
      return '本轮'
  }
})

const stepToggleLabel = computed(() => {
  const verb = showSteps.value ? '收起' : '查看'
  if (store.running) {
    return `${verb}步骤历史 · 已执行 ${executedStepCount.value} 步`
  }
  return `${runOutcomeLabel.value} · 共 ${stepCount.value} 步 · ${verb}步骤历史`
})

function toggleSteps(): void {
  showSteps.value = !showSteps.value
}

// --- 当前步骤卡 --------------------------------------------------------------

const currentStageLabel = computed(() => {
  const step = currentStep.value
  if (!step?.phase) return ''
  return agentStageLabel(step.phase)
})

const currentActionText = computed(() => {
  const step = currentStep.value
  if (!step) return '正在准备这一轮剪辑…'
  if (step.kind === 'stage') return '阶段进行中'
  return step.title || '正在处理…'
})

const currentDetail = computed(() => currentStep.value?.detail ?? '')

const nowMs = ref(Date.now())
let clockTimer: number | null = null

function startClock(): void {
  if (clockTimer !== null) return
  if (typeof window === 'undefined') return
  clockTimer = window.setInterval(() => {
    nowMs.value = Date.now()
  }, 250)
}

function stopClock(): void {
  if (clockTimer === null) return
  window.clearInterval(clockTimer)
  clockTimer = null
}

const currentElapsedLabel = computed(() => {
  const step = currentStep.value
  // SSR / 未计时时不显示，避免和页面时间产生错位。
  if (!step?.startedAt || clockTimer === null) return ''
  const started = Date.parse(step.startedAt)
  if (!Number.isFinite(started)) return ''
  const elapsed = Math.max(0, nowMs.value - started)
  if (elapsed > 6 * 60 * 60 * 1000) return ''
  return formatStepDuration(elapsed)
})

watch(
  () => store.running,
  (running) => {
    if (running) startClock()
    else stopClock()
  },
  { immediate: true },
)

onBeforeUnmount(stopClock)

async function scrollToBottom(): Promise<void> {
  await nextTick()
  const element = logRef.value
  if (element) element.scrollTop = element.scrollHeight
}

async function scrollStepsToCurrent(): Promise<void> {
  await nextTick()
  const container = stepsRef.value
  if (!container) return
  const active = container.querySelector<HTMLElement>('[data-current="1"]')
  if (active) {
    const top = active.offsetTop
    const bottom = top + active.offsetHeight
    if (top < container.scrollTop) {
      container.scrollTop = Math.max(0, top - 6)
    } else if (bottom > container.scrollTop + container.clientHeight) {
      container.scrollTop = bottom - container.clientHeight + 6
    }
    return
  }
  container.scrollTop = container.scrollHeight
}

watch(
  () => props.projectId,
  () => {
    store.reset()
    notifiedTurn = null
    showSteps.value = false
  },
)

watch(
  () => [store.chat.length, store.events.length, showSteps.value],
  () => void scrollToBottom(),
)

watch(
  () => [stepCount.value, store.status, showSteps.value],
  () => void scrollStepsToCurrent(),
)

watch(
  () => store.status,
  (value) => {
    const turnId = store.turn?.turn_id
    if (
      value === 'completed' &&
      turnId &&
      notifiedTurn !== turnId &&
      store.turn?.result.stage !== 'storyboard_preview'
    ) {
      notifiedTurn = turnId
      emit('completed')
    }
  },
)

async function submit(): Promise<void> {
  const text = input.value.trim()
  if (!text || store.busy || store.starting) return
  input.value = ''
  await store.send(props.projectId, text, {
    itemIds: props.selectedItemIds,
    playheadMs: props.playheadMs,
  })
  await scrollToBottom()
}

async function stop(): Promise<void> {
  await store.cancel(props.projectId)
}

async function discard(): Promise<void> {
  await store.discardDraft(props.projectId)
  emit('discarded')
}

async function keep(): Promise<void> {
  try {
    await ElMessageBox.confirm(
      '该草稿未通过 AI 校验或尚未提交到正式时间线。保留后会直接写入正式文档，校验问题可能仍然存在；可用一次撤销回退。',
      '保留草稿',
      {
        confirmButtonText: '保留草稿',
        cancelButtonText: '取消',
        type: 'warning',
      },
    )
  } catch {
    return
  }
  const result = await store.keepDraft(props.projectId)
  if (result) emit('kept', result)
}

function handleKeydown(event: KeyboardEvent): void {
  if (event.key === 'Enter' && !event.shiftKey) {
    event.preventDefault()
    void submit()
  }
}

const placeholder = computed(() =>
  store.status === 'awaiting_user'
    ? '回答导演的问题…'
    : '告诉 AI 想怎么剪，例如：剪个 30 秒的海边 vlog',
)

const beats = computed(() => store.storyboardBeats)

const prompts = [
  '剪成 30 秒节奏短片',
  '去掉停顿，剪掉多余的空白',
  '给这段配一个有情绪的结尾',
]

function usePrompt(text: string): void {
  input.value = text
}

const artifactKindLabel = computed(() => {
  const kind = store.artifact?.kind ?? ''
  if (kind === 'storyboard_beats') return '导演故事板产物'
  if (kind === 'shot_list') return '导演镜头清单产物'
  if (kind === 'instruction') return '导演剪辑指令产物'
  return kind || 'AI 产物'
})

const artifactJson = computed(() => {
  if (!store.artifact) return ''
  try {
    return JSON.stringify(store.artifact.payload, null, 2)
  } catch {
    return String(store.artifact.payload)
  }
})
</script>

<template>
  <section class="ai-panel" :class="{ 'ai-panel--busy': store.running }">
    <div v-if="store.running" class="ai-working ai-stepcard" role="status" aria-live="polite">
      <span class="ai-stepcard__spin" aria-hidden="true"></span>
      <div class="ai-stepcard__body">
        <div class="ai-stepcard__head">
          <strong>AI 正在工作</strong>
          <span v-if="currentStageLabel" class="ai-stepcard__stage">{{ currentStageLabel }}</span>
          <span v-if="currentElapsedLabel" class="ai-stepcard__clock">{{ currentElapsedLabel }}</span>
        </div>
        <p class="ai-stepcard__action">{{ currentActionText }}</p>
        <small v-if="currentDetail" class="ai-stepcard__detail">{{ currentDetail }}</small>
      </div>
    </div>
    <div v-if="draftAvailable" class="ai-draft">
      <span class="ai-draft__label">
        AI 草稿 r{{ store.draftRevision ?? 0 }}
        <template v-if="draftMode"> · 正在预览草稿，正式文档未变</template>
        <template v-else> · 正在看正式文档</template>
      </span>
      <button type="button" class="ai-link" @click="emit('toggle-draft')">
        {{ draftMode ? '查看正式文档' : '查看 AI 草稿' }}
      </button>
    </div>
    <div class="ai-panel__main">
      <div ref="logRef" class="ai-panel__log" aria-live="polite">
        <section v-if="turnSummary || store.artifact" class="ai-recap">
          <span class="ai-recap__mark" aria-hidden="true">✓</span>
          <div class="ai-recap__copy">
            <strong>{{ turnSummary || artifactKindLabel }}</strong>
            <small v-if="store.artifact">
              {{ artifactKindLabel }} · r{{ store.artifact.base_editing_revision }}
            </small>
          </div>
          <button
            v-if="store.artifact"
            type="button"
            class="ai-link"
            @click="artifactOpen = !artifactOpen"
          >
            {{ artifactOpen ? '收起产物' : '查看产物' }}
          </button>
        </section>
        <pre v-if="artifactOpen && store.artifact" class="ai-artifact-json">{{ artifactJson }}</pre>

        <div
          v-if="!store.chat.length && !store.events.length && !store.running"
          class="ai-empty"
        >
          <p>一句话描述目标，AI 会先定故事板，再在草稿上粗剪。</p>
          <div class="ai-prompts">
            <button
              v-for="prompt in prompts"
              :key="prompt"
              type="button"
              class="ai-prompt"
              @click="usePrompt(prompt)"
            >
              {{ prompt }}
            </button>
          </div>
          <p class="ai-empty__hint">
            阶段结束才提交正式文档，一次提交可撤销一次；剪辑期间你仍可继续手动编辑。
          </p>
        </div>

        <div
          v-for="message in store.chat"
          :key="message.id"
          class="ai-message"
          :class="`is-${message.role}`"
        >
          <span class="ai-message__role">
            {{ message.role === 'user' ? '你' : message.role === 'assistant' ? 'AI' : '提示' }}
          </span>
          <p>{{ message.text }}</p>
        </div>

        <section v-if="beats.length" class="ai-beats">
          <header>
            <span>故事板</span>
            <small>{{ beats.length }} 个段落</small>
          </header>
          <ol>
            <li v-for="beat in beats" :key="beat.id">
              <span class="ai-beats__order">{{ beat.order }}</span>
              <div>
                <p>{{ beat.purpose }}</p>
                <small>
                  {{ (beat.duration_range_ms[0] / 1000).toFixed(1) }}–{{
                    (beat.duration_range_ms[1] / 1000).toFixed(1)
                  }}s
                  <template v-if="beat.narrative_role"> · {{ beat.narrative_role }}</template>
                </small>
              </div>
            </li>
          </ol>
        </section>

        <DraftTimelinePreview
          v-if="store.draftTimeline"
          :timeline="store.draftTimeline"
          :assets-by-id="props.assetsById"
        />

        <div v-if="stepCount" class="ai-steps" :class="{ 'ai-steps--failed': failedStepCount > 0 }">
          <button
            type="button"
            class="ai-steps__toggle"
            :aria-expanded="showSteps"
            @click="toggleSteps"
          >
            <span class="ai-steps__caret" aria-hidden="true">{{ showSteps ? '▾' : '▸' }}</span>
            <span class="ai-steps__label">{{ stepToggleLabel }}</span>
            <span v-if="failedStepCount" class="ai-steps__flag">失败 {{ failedStepCount }}</span>
          </button>
          <ol v-if="showSteps" ref="stepsRef" class="ai-steps__list">
            <li
              v-for="row in stepRows"
              :key="row.key"
              class="ai-step"
              :class="[
                `ai-step--${row.step.status}`,
                `ai-step--${row.step.kind}`,
                {
                  'ai-step--child': row.depth > 0,
                  'ai-step--current': isCurrentStep(row.step),
                },
              ]"
              :data-current="isCurrentStep(row.step) ? '1' : null"
            >
              <span class="ai-step__dot" aria-hidden="true">{{ statusGlyph(row.step.status) }}</span>
              <div class="ai-step__body">
                <span class="ai-step__title">{{ row.step.title }}</span>
                <p v-if="row.step.detail" class="ai-step__detail">{{ row.step.detail }}</p>
              </div>
              <span class="ai-step__time">{{ formatStepDuration(row.step.durationMs) }}</span>
            </li>
          </ol>
        </div>
      </div>

      <aside class="ai-panel__side" aria-label="AI 剪辑状态">
        <span class="ai-side__label">AI / {{ statusLabel }}</span>
        <strong class="ai-side__scope">{{ scopeLabel }}</strong>
        <p class="ai-side__policy">草稿先试剪，确认后按阶段提交；不满意随时停止，正式文档不受影响。</p>
        <div v-if="store.draftTimeline" class="ai-side__stat">
          <span>草稿 r{{ store.draftRevision ?? 0 }}</span>
          <span>{{ (store.draftTimeline.total_duration_ms / 1000).toFixed(1) }}s</span>
          <span>{{ store.draftTimeline.total }} 片段</span>
        </div>
      </aside>
    </div>

    <p v-if="store.error" class="ai-panel__error" @click="store.error = null">
      {{ store.error }}
    </p>

    <footer class="ai-panel__foot">
      <el-input
        v-model="input"
        type="textarea"
        :rows="2"
        resize="none"
        :placeholder="placeholder"
        :disabled="store.running || store.starting"
        @keydown="handleKeydown"
      />
      <div class="ai-panel__actions">
        <div class="ai-panel__left">
          <span class="ai-panel__keys">Enter 发送 · Shift+Enter 换行</span>
          <el-button v-if="store.running" size="small" :icon="VideoPause" @click="stop">
            停止
          </el-button>
          <el-button v-if="canKeep" size="small" text type="primary" @click="keep">
            保留草稿
          </el-button>
          <el-button v-if="canDiscard" size="small" text type="danger" @click="discard">
            丢弃草稿
          </el-button>
        </div>
        <el-button
          type="primary"
          size="small"
          :icon="Promotion"
          :loading="store.starting || store.busy"
          :disabled="!canSubmit"
          @click="submit"
        >
          {{ store.status === 'awaiting_user' ? '回答' : '开始剪辑' }}
        </el-button>
      </div>
    </footer>
  </section>
</template>

<style scoped>
.ai-panel {
  display: flex;
  min-width: 0;
  min-height: 0;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 8px;
  padding: 10px 12px 10px;
  color: var(--ink-900);
  font-family: var(--font-body);
}

.ai-working {
  display: flex;
  flex: 0 0 auto;
  align-items: flex-start;
  gap: 7px;
  padding: 5px 9px;
  color: var(--ink-900);
  background: var(--paper-50);
  border: 1px solid var(--ed-line);
  border-left: 3px solid var(--thread-600);
  border-radius: 2px;
  font-size: 11px;
  line-height: 1.4;
}

.ai-stepcard__spin {
  width: 10px;
  height: 10px;
  flex: 0 0 10px;
  margin-top: 2px;
  border: 2px solid var(--thread-100);
  border-top-color: var(--thread-600);
  border-radius: 50%;
  animation: ai-step-spin 0.85s linear infinite;
}

@keyframes ai-step-spin {
  to {
    transform: rotate(360deg);
  }
}

.ai-stepcard__body {
  display: flex;
  min-width: 0;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 2px;
}

.ai-stepcard__head {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex-wrap: wrap;
}

.ai-stepcard__head strong {
  flex: 0 0 auto;
  font-size: 11px;
  font-weight: 700;
  white-space: nowrap;
}

.ai-stepcard__stage {
  flex: 0 0 auto;
  padding: 0 5px;
  color: var(--thread-700);
  background: var(--thread-100);
  border: 1px solid rgba(182, 58, 46, 0.28);
  border-radius: 999px;
  font-family: var(--font-mono);
  font-size: 9px;
  line-height: 1.5;
  white-space: nowrap;
}

.ai-stepcard__clock {
  margin-left: auto;
  flex: 0 0 auto;
  color: var(--ink-300);
  font-family: var(--font-mono);
  font-size: 9px;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.ai-stepcard__action {
  margin: 0;
  color: var(--ink-900);
  font-size: 11.5px;
  line-height: 1.35;
  overflow-wrap: anywhere;
}

.ai-stepcard__detail {
  display: block;
  overflow: hidden;
  color: var(--ink-500);
  font-size: 10px;
  line-height: 1.4;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ai-draft {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 3px 8px;
  background: var(--ed-surface-2);
  border: 1px solid var(--ed-line);
  border-radius: 2px;
}

.ai-draft__label {
  min-width: 0;
  overflow: hidden;
  color: var(--ink-700);
  font-family: var(--font-mono);
  font-size: 9px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ai-panel__main {
  display: grid;
  min-width: 0;
  min-height: 0;
  flex: 1 1 auto;
  grid-template-columns: minmax(0, 1fr) minmax(150px, 200px);
  gap: 10px;
}

.ai-panel__log {
  display: flex;
  min-width: 0;
  min-height: 0;
  flex-direction: column;
  gap: 7px;
  padding-right: 4px;
  overflow-y: auto;
  scrollbar-width: thin;
}

.ai-panel__side {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 5px;
  padding: 8px 10px;
  background: var(--paper-50);
  border: 1px solid var(--ed-line);
  border-left: 3px solid var(--thread-600);
  border-radius: 2px;
}

.ai-side__label {
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 8px;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

.ai-side__scope {
  color: var(--ink-900);
  font-size: 12px;
  font-weight: 700;
  line-height: 1.4;
  overflow-wrap: anywhere;
}

.ai-side__policy {
  margin: 0;
  color: var(--ink-500);
  font-size: 11px;
  line-height: 1.55;
}

.ai-side__stat {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 8px;
  margin-top: auto;
  padding-top: 6px;
  border-top: 1px dashed var(--ed-line-strong);
  color: var(--ink-700);
  font-family: var(--font-mono);
  font-size: 9px;
  font-variant-numeric: tabular-nums;
}

.ai-empty {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
  background: var(--paper-50);
  border: 1px dashed var(--ed-line-strong);
  border-radius: 3px;
  color: var(--ink-700);
  font-size: 12px;
  line-height: 1.55;
}

.ai-empty p {
  margin: 0;
}

.ai-empty__hint {
  color: var(--ink-500);
  font-size: 10.5px;
}

.ai-prompts {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.ai-prompt {
  padding: 3px 8px;
  color: var(--ink-700);
  background: var(--ed-surface-2);
  border: 1px solid var(--ed-line);
  border-radius: 999px;
  font-size: 11px;
  cursor: pointer;
  transition:
    color var(--dur-fast),
    background-color var(--dur-fast),
    border-color var(--dur-fast);
}

.ai-prompt:hover {
  color: var(--paper-50);
  background: var(--ink-900);
  border-color: var(--ink-900);
}

.ai-recap {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 8px 10px;
  background: #e6efe5;
  border: 1px solid rgba(62, 106, 78, 0.35);
  border-radius: 3px;
}

.ai-recap__mark {
  display: grid;
  width: 18px;
  height: 18px;
  flex: 0 0 18px;
  place-items: center;
  color: var(--paper-50);
  background: var(--success);
  border-radius: 50%;
  font-size: 10px;
  font-weight: 700;
}

.ai-recap__copy {
  display: flex;
  min-width: 0;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 1px;
}

.ai-recap__copy strong {
  color: var(--ink-900);
  font-size: 12px;
  font-weight: 700;
  line-height: 1.45;
  overflow-wrap: anywhere;
}

.ai-recap__copy small {
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 9px;
}

.ai-link {
  flex: 0 0 auto;
  padding: 0;
  color: var(--thread-700);
  background: none;
  border: 0;
  font-size: 11px;
  text-decoration: underline;
  cursor: pointer;
}

.ai-artifact-json {
  max-height: 160px;
  margin: 0;
  padding: 8px;
  overflow: auto;
  color: var(--ink-700);
  background: var(--ed-surface-2);
  border: 1px solid var(--ed-line);
  border-radius: 3px;
  font-family: var(--font-mono);
  font-size: 10px;
  line-height: 1.5;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.ai-message {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 7px 10px;
  background: var(--paper-50);
  border: 1px solid var(--ed-line);
  border-radius: 3px;
  font-size: 12.5px;
  line-height: 1.6;
}

.ai-message.is-user {
  align-self: flex-end;
  max-width: 86%;
  background: var(--thread-100);
  border-color: rgba(182, 58, 46, 0.3);
}

.ai-message.is-system {
  border-left: 3px solid var(--warning);
}

.ai-message__role {
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 9px;
  letter-spacing: 0.08em;
}

.ai-message p {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
}

.ai-beats {
  padding: 8px 10px;
  background: var(--paper-50);
  border: 1px solid var(--ed-line);
  border-radius: 3px;
}

.ai-beats header {
  display: flex;
  justify-content: space-between;
  margin-bottom: 6px;
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 9px;
  letter-spacing: 0.08em;
}

.ai-beats ol {
  display: flex;
  flex-direction: column;
  gap: 5px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.ai-beats li {
  display: flex;
  gap: 8px;
  font-size: 12px;
}

.ai-beats__order {
  display: grid;
  width: 18px;
  height: 18px;
  flex: 0 0 18px;
  place-items: center;
  color: var(--thread-700);
  background: var(--thread-100);
  border-radius: 50%;
  font-family: var(--font-mono);
  font-size: 9px;
}

.ai-beats li p {
  margin: 0;
  line-height: 1.4;
}

.ai-beats li small {
  color: var(--ink-500);
  font-size: 10px;
}

/* ---------- 步骤历史 ---------- */

.ai-steps {
  display: flex;
  min-width: 0;
  flex-direction: column;
  padding-top: 4px;
  border-top: 1px dashed var(--ed-line-strong);
}

.ai-steps__toggle {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
  min-width: 0;
  padding: 3px 2px;
  color: var(--ink-500);
  background: transparent;
  border: 0;
  font-size: 11px;
  text-align: left;
  cursor: pointer;
}

.ai-steps__toggle:hover {
  color: var(--thread-700);
}

.ai-steps--failed .ai-steps__toggle:hover {
  color: var(--danger);
}

.ai-steps__caret {
  flex: 0 0 auto;
  color: var(--ink-300);
  font-size: 9px;
}

.ai-steps__label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ai-steps__flag {
  margin-left: auto;
  flex: 0 0 auto;
  padding: 0 5px;
  color: var(--danger);
  background: var(--thread-100);
  border-radius: 999px;
  font-family: var(--font-mono);
  font-size: 9px;
  line-height: 1.5;
  white-space: nowrap;
}

.ai-steps__list {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 4px;
  max-height: 220px;
  margin: 5px 0 2px;
  padding: 2px 2px 2px 0;
  overflow-y: auto;
  list-style: none;
  scrollbar-width: thin;
}

.ai-step {
  display: flex;
  min-width: 0;
  align-items: flex-start;
  gap: 6px;
  padding: 2px 0;
}

.ai-step--child {
  padding-left: 15px;
}

.ai-step__dot {
  display: grid;
  width: 14px;
  height: 14px;
  flex: 0 0 14px;
  margin-top: 1px;
  place-items: center;
  color: var(--ink-300);
  background: var(--paper-50);
  border: 1px solid var(--ed-line);
  border-radius: 50%;
  font-family: var(--font-mono);
  font-size: 8px;
  line-height: 1;
}

.ai-step--done > .ai-step__dot {
  color: var(--success);
  border-color: rgba(62, 106, 78, 0.45);
}

.ai-step--failed > .ai-step__dot {
  color: var(--paper-50);
  background: var(--danger);
  border-color: var(--danger);
}

.ai-step--skipped > .ai-step__dot {
  color: var(--ink-300);
  border-style: dashed;
}

.ai-step--running > .ai-step__dot {
  color: var(--thread-600);
  border-color: var(--thread-600);
  animation: ai-step-pulse 1.1s ease-in-out infinite;
}

@keyframes ai-step-pulse {
  0%,
  100% {
    opacity: 0.25;
  }

  50% {
    opacity: 1;
  }
}

.ai-step__body {
  display: flex;
  min-width: 0;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 1px;
}

.ai-step__title {
  color: var(--ink-500);
  font-size: 11px;
  line-height: 1.4;
  overflow-wrap: anywhere;
}

.ai-step--stage > .ai-step__body > .ai-step__title,
.ai-step--turn > .ai-step__body > .ai-step__title {
  color: var(--ink-900);
  font-weight: 700;
}

.ai-step--running > .ai-step__body > .ai-step__title {
  color: var(--ink-900);
}

.ai-step--failed > .ai-step__body > .ai-step__title {
  color: var(--danger);
}

.ai-step__detail {
  margin: 0;
  color: var(--ink-500);
  font-size: 10px;
  line-height: 1.45;
  overflow-wrap: anywhere;
}

.ai-step--failed > .ai-step__body > .ai-step__detail {
  color: var(--danger);
}

.ai-step__time {
  flex: 0 0 auto;
  padding-top: 2px;
  color: var(--ink-300);
  font-family: var(--font-mono);
  font-size: 9px;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.ai-step--current {
  background: rgba(182, 58, 46, 0.06);
  box-shadow: inset 2px 0 0 var(--thread-600);
}

.ai-panel__error {
  margin: 0;
  padding: 6px 9px;
  color: var(--danger);
  background: var(--thread-100);
  border-radius: 3px;
  font-size: 11px;
  cursor: pointer;
}

.ai-panel__foot {
  display: flex;
  flex: 0 0 auto;
  flex-direction: column;
  gap: 7px;
  padding-top: 8px;
  border-top: 1px solid var(--ed-line);
}

.ai-panel__actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.ai-panel__left {
  display: flex;
  min-width: 0;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.ai-panel__keys {
  color: var(--ink-300);
  font-family: var(--font-mono);
  font-size: 9px;
  white-space: nowrap;
}

.ai-panel :deep(.el-textarea__inner) {
  min-height: 46px !important;
  padding: 6px 9px;
  color: var(--ink-900);
  background: var(--paper-50);
  box-shadow: 0 0 0 1px var(--ed-line) inset;
  font-family: var(--font-body);
  font-size: 12.5px;
  line-height: 1.55;
}

.ai-panel :deep(.el-textarea__inner:focus) {
  box-shadow: 0 0 0 2px var(--fill-accent, #6f8cff) inset;
}

.ai-panel :deep(.el-button) {
  height: 26px;
  padding: 0 9px;
  border-radius: 3px;
  font-size: 11px;
  font-weight: 600;
}

.ai-panel :deep(.el-button--primary) {
  color: var(--paper-50);
  background: var(--ink-900);
  border-color: var(--ink-900);
}

.ai-panel :deep(.el-button--primary:hover:not(.is-disabled)) {
  background: var(--thread-600);
  border-color: var(--thread-700);
}

.ai-panel :deep(.el-button--primary.is-disabled) {
  color: var(--ink-500);
  background: var(--ed-surface-2);
  border-color: var(--ed-line);
}

.ai-panel :deep(.el-button.is-text) {
  height: 24px;
  padding: 0 4px;
  background: transparent;
}

@media (max-width: 1279px) {
  .ai-panel__main {
    grid-template-columns: minmax(0, 1fr);
  }

  .ai-panel__side {
    display: none;
  }
}

@media (max-width: 1023px) {
  .ai-panel {
    padding: 8px 10px;
  }

  .ai-step--child {
    padding-left: 10px;
  }
}
</style>
