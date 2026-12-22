<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { Promotion, VideoPause } from '@element-plus/icons-vue'

import DraftTimelinePreview from '@/components/editor/DraftTimelinePreview.vue'
import { useAgentStore } from '@/stores/agent'
import type { AgentEvent } from '@/types/agent'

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
  (event: 'toggle-draft'): void
}>()

const store = useAgentStore()
const input = ref('')
const logRef = ref<HTMLElement | null>(null)
const showEvents = ref(false)
const artifactOpen = ref(false)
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

const visibleEvents = computed(() => store.events.slice(-40).reverse())

// 草稿预览开关原先挂在顶部横幅上；横幅去掉后收到 AI 对话区里。
const draftAvailable = computed(() => Boolean(store.draftProject))

const workingHint = computed(() => {
  const latest = store.events[store.events.length - 1]
  return latest ? eventText(latest) : '正在准备这一轮剪辑…'
})

const canDiscard = computed(
  () => Boolean(store.draftId) && !store.running,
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

function toggleEvents(): void {
  showEvents.value = !showEvents.value
}

const STAGE_CODES: Record<string, string> = {
  first_cut: 'S1',
  fine_cut: 'S2',
  visual: 'S3',
  audio: 'S4',
  subtitles: 'S5',
}

const STAGE_LABELS: Record<string, string> = {
  first_cut: '粗剪',
  fine_cut: '精剪',
  visual: '视觉',
  audio: '音频',
  subtitles: '字幕',
}

function stageText(payload: AgentEvent['payload']): string {
  const stage = String(payload.stage ?? '')
  const label = String(payload.label ?? STAGE_LABELS[stage] ?? stage)
  const code = STAGE_CODES[stage]
  return code ? `${code} ${label}` : label
}

function eventText(event: AgentEvent): string {
  const payload = event.payload
  const number = (key: string): string =>
    typeof payload[key] === 'number' ? String(payload[key]) : '?'
  switch (event.event) {
    case 'turn.started':
      return '开始处理本轮请求'
    case 'director.tool':
      return `导演读取 ${String(payload.tool ?? '')}`
    case 'director.artifact':
      return String(payload.summary ?? '导演产出方案')
    case 'editor.stage.plan':
      return Array.isArray(payload.post_stages) && payload.post_stages.length
        ? `后期阶段：${payload.post_stages
            .map((stage) => STAGE_CODES[String(stage)] ?? String(stage))
            .join(' → ')}`
        : '只做粗剪，不跑后期阶段'
    case 'editor.stage.started':
      return `开始 ${stageText(payload)}`
    case 'editor.stage.report':
      return `${stageText(payload)}阶段报告：${String(payload.summary ?? '完成')}`
    case 'editor.feedback': {
      const issues = Array.isArray(payload.issues)
        ? payload.issues.slice(0, 2).join('；')
        : ''
      return `剪辑没有达成导演目标，回到导演修订${
        issues ? `：${issues}` : ''
      }`
    }
    case 'director.feedback.revised':
      return `导演已修订方案（第 ${String(payload.round ?? '?')} 轮）`
    case 'agent.tool.started':
      return `正在执行 ${String(payload.tool ?? '工具')}…`
    case 'editor.tool': {
      const tool = String(payload.tool ?? '')
      if (payload.ok === false) {
        const summary =
          typeof payload.summary === 'string' ? payload.summary : '执行失败'
        return `剪辑调用 ${tool} 失败：${summary}`
      }
      return `剪辑调用 ${tool}`
    }
    case 'agent.loop_guard':
      return `检测到重复读取 ${
        payload.tool ? String(payload.tool) : ''
      }，已提醒剪辑停止空转`
    case 'agent.final_report':
      return `模型输出异常，已强制生成${stageText(payload)}收尾报告`
    case 'agent.protocol_error':
      return `模型输出格式错误，正在要求重试：${String(
        payload.error ?? '',
      )}`
    case 'agent.llm.started':
      return `等待模型返回（第 ${String(payload.step ?? '?')} 步）…`
    case 'agent.llm.completed':
      return `模型已返回（第 ${String(payload.step ?? '?')} 步，输出 ${String(
        payload.tokens_out ?? '?',
      )} tokens）`
    case 'agent.llm.failed':
      return `模型调用失败：${String(payload.error ?? '')}`
    case 'draft.updated':
      return `草稿 r${number('draft_revision')} · 新增 ${
        Array.isArray(payload.created_item_ids)
          ? payload.created_item_ids.length
          : 0
      } 个片段`
    case 'checkpoint.started':
      return `正在提交 ${stageText(payload)}…`
    case 'checkpoint.committed':
      return `已提交 ${stageText(payload)} · 版本 ${number('revision')}`
    case 'checkpoint.skipped':
      return `${stageText(payload)}没有文档变更，跳过提交`
    case 'checkpoint.failed':
      return `提交失败：${String(payload.error ?? '')}`
    case 'turn.completed':
      return String(payload.summary ?? '任务完成')
    case 'turn.failed':
      return `任务失败：${String(payload.error ?? '')}`
    case 'turn.blocked':
      return `${
        payload.stage ? stageText(payload) : '阶段'
      }校验未通过，草稿未提交`
    case 'turn.cancelled':
      return String(payload.human_summary ?? '已停止')
    case 'turn.interrupted':
      return String(payload.human_summary ?? '服务重启，任务已中断')
    case 'user.question':
      return `需要你确认：${String(payload.text ?? '')}`
    default:
      return event.event
  }
}

async function scrollToBottom(): Promise<void> {
  await nextTick()
  const element = logRef.value
  if (element) element.scrollTop = element.scrollHeight
}

watch(
  () => props.projectId,
  () => {
    store.reset()
    notifiedTurn = null
  },
)

watch(
  () => [store.chat.length, store.events.length],
  () => void scrollToBottom(),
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

const canSubmit = computed(
  () => Boolean(input.value.trim()) && !store.running && !store.starting && !store.busy,
)

const turnSummary = computed(() => {
  const result = store.turn?.result ?? {}
  const value = result.human_summary
  return typeof value === 'string' ? value : ''
})

const scopeLabel = computed(() => {
  const ids = props.selectedItemIds
  if (ids.length === 1 && props.selectedItemLabel) return `已选中 ${props.selectedItemLabel}`
  if (ids.length > 1) return `已选中 ${ids.length} 个对象`
  return '未选中对象 · 在时间线选中后 AI 会改它'
})

function toggleEvents(): void {
  showEvents.value = !showEvents.value
}

<template>
  <section class="ai-panel" :class="{ 'ai-panel--busy': store.running }">
    <div v-if="store.running" class="ai-working" role="status" aria-live="polite">
      <span class="ai-working__dot" aria-hidden="true"></span>
      <strong>AI 正在工作</strong>
      <small>{{ workingHint }}</small>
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

        <div class="ai-events">
          <button type="button" class="ai-events__toggle" @click="toggleEvents">
            {{ showEvents ? '收起进度' : '查看进度' }}
            <span>{{ store.events.length }}</span>
          </button>
          <ol v-if="showEvents">
            <li v-for="event in visibleEvents" :key="event.seq">
              <span class="ai-events__seq">{{ event.seq }}</span>
              <span>{{ eventText(event) }}</span>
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
  align-items: center;
  gap: 6px;
  padding: 4px 8px;
  color: var(--ink-900);
  background: var(--paper-50);
  border: 1px solid var(--ed-line);
  border-left: 3px solid var(--thread-600);
  border-radius: 2px;
  font-size: 11px;
  line-height: 1.4;
}

.ai-working__dot {
  width: 6px;
  height: 6px;
  flex: 0 0 6px;
  background: var(--thread-600);
  border-radius: 50%;
  animation: ai-working-pulse 1.1s ease-in-out infinite;
}

.ai-working strong {
  flex: 0 0 auto;
  font-size: 11px;
  font-weight: 700;
  white-space: nowrap;
}

.ai-working small {
  min-width: 0;
  overflow: hidden;
  color: var(--ink-500);
  font-size: 10px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

@keyframes ai-working-pulse {
  0%,
  100% {
    opacity: 0.22;
  }

  50% {
    opacity: 1;
  }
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

.ai-events__toggle {
  width: 100%;
  padding: 2px 0;
  color: var(--ink-500);
  background: transparent;
  border: 0;
  font-size: 11px;
  text-align: left;
  cursor: pointer;
}

.ai-events__toggle span {
  margin-left: 6px;
  padding: 0 6px;
  background: var(--ed-surface-2);
  border-radius: 999px;
  font-family: var(--font-mono);
  font-size: 9px;
}

.ai-events ol {
  display: flex;
  flex-direction: column;
  gap: 3px;
  margin: 6px 0 0;
  padding: 0;
  color: var(--ink-500);
  font-size: 10.5px;
  list-style: none;
}

.ai-events li {
  display: flex;
  gap: 6px;
}

.ai-events__seq {
  flex: 0 0 22px;
  color: var(--ink-300);
  font-family: var(--font-mono);
  font-size: 9px;
  text-align: right;
  font-variant-numeric: tabular-nums;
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
}
</style>
