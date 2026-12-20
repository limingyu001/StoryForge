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
}>()

const emit = defineEmits<{
  (event: 'completed'): void
  (event: 'discarded'): void
}>()

const store = useAgentStore()
const input = ref('')
const logRef = ref<HTMLElement | null>(null)
const showEvents = ref(false)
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

const statusType = computed(() => {
  switch (store.status) {
    case 'running':
    case 'queued':
      return 'primary'
    case 'completed':
      return 'success'
    case 'awaiting_user':
      return 'warning'
    case 'failed':
    case 'blocked':
      return 'danger'
    default:
      return 'info'
  }
})

const visibleEvents = computed(() => store.events.slice(-40).reverse())

const canDiscard = computed(
  () => Boolean(store.draftId) && !store.running,
)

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
  <section class="agent-panel">
    <header class="agent-panel__head">
      <div>
        <h3>AI 导演 / 剪辑</h3>
        <p>{{ statusLabel }}</p>
      </div>
      <el-tag :type="statusType" size="small" effect="light">
        {{ statusLabel }}
      </el-tag>
    </header>

    <div ref="logRef" class="agent-panel__log">
      <div v-if="!store.chat.length && !store.events.length" class="agent-empty">
        <p>一句话描述想要的片子，AI 会先定故事板，再在草稿上粗剪。</p>
        <ul>
          <li>正式文档只在阶段结束时提交，一次提交可一次撤销。</li>
          <li>剪辑期间你可以继续编辑正式文档，冲突会停下而不是覆盖。</li>
          <li>不满意随时停止，草稿丢弃，正式文档不变。</li>
        </ul>
      </div>

      <div
        v-for="message in store.chat"
        :key="message.id"
        class="agent-message"
        :class="`is-${message.role}`"
      >
        <span class="agent-message__role">
          {{ message.role === 'user' ? '你' : message.role === 'assistant' ? 'AI' : '提示' }}
        </span>
        <p>{{ message.text }}</p>
      </div>

      <section v-if="beats.length" class="agent-beats">
        <header>
          <span>故事板</span>
          <small>{{ beats.length }} 个段落</small>
        </header>
        <ol>
          <li v-for="beat in beats" :key="beat.id">
            <span class="agent-beats__order">{{ beat.order }}</span>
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

      <section v-if="store.artifact" class="agent-artifact">
        <header>
          <span>{{ artifactKindLabel }}</span>
          <small>{{ store.artifact.status }} · 基础版本 r{{ store.artifact.base_editing_revision }}</small>
        </header>
        <p v-if="store.artifact.human_summary">{{ store.artifact.human_summary }}</p>
        <details>
          <summary>查看产物详情</summary>
          <pre>{{ artifactJson }}</pre>
        </details>
      </section>

      <div class="agent-events">
        <button type="button" class="agent-events__toggle" @click="showEvents = !showEvents">
          {{ showEvents ? '收起进度' : '查看进度' }}
          <span>{{ store.events.length }}</span>
        </button>
        <ol v-if="showEvents">
          <li v-for="event in visibleEvents" :key="event.seq">
            <span class="agent-events__seq">{{ event.seq }}</span>
            <span>{{ eventText(event) }}</span>
          </li>
        </ol>
      </div>
    </div>

    <p v-if="store.error" class="agent-panel__error" @click="store.error = null">
      {{ store.error }}
    </p>

    <footer class="agent-panel__foot">
      <el-input
        v-model="input"
        type="textarea"
        :rows="3"
        resize="none"
        :placeholder="placeholder"
        :disabled="store.running || store.starting"
        @keydown="handleKeydown"
      />
      <div class="agent-panel__actions">
        <div class="agent-panel__left">
          <el-button
            v-if="store.running"
            size="small"
            :icon="VideoPause"
            @click="stop"
          >
            停止
          </el-button>
          <el-button
            v-if="canDiscard"
            size="small"
            text
            type="danger"
            @click="discard"
          >
            丢弃草稿
          </el-button>
        </div>
        <el-button
          type="primary"
          size="small"
          :icon="Promotion"
          :loading="store.starting || store.busy"
          :disabled="!input.trim() || store.running"
          @click="submit"
        >
          {{ store.status === 'awaiting_user' ? '回答' : '开始剪辑' }}
        </el-button>
      </div>
    </footer>
  </section>
</template>

<style scoped>
.agent-panel {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  gap: 10px;
}

.agent-panel__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.agent-panel__head h3 {
  margin: 0;
  font-size: 15px;
}

.agent-panel__head p {
  margin: 2px 0 0;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.agent-panel__log {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-right: 4px;
}

.agent-empty {
  padding: 12px;
  border-radius: 10px;
  background: var(--el-fill-color-lighter);
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.6;
}

.agent-empty p {
  margin: 0 0 6px;
  color: var(--el-text-color-regular);
}

.agent-empty ul {
  margin: 0;
  padding-left: 16px;
}

.agent-message {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 8px 10px;
  border-radius: 10px;
  background: var(--el-fill-color-lighter);
  font-size: 13px;
}

.agent-message.is-user {
  align-self: flex-end;
  max-width: 92%;
  background: var(--el-color-primary-light-9);
}

.agent-message.is-system {
  border-left: 3px solid var(--el-color-warning);
}

.agent-message__role {
  font-size: 11px;
  color: var(--el-text-color-secondary);
}

.agent-message p {
  margin: 0;
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-word;
}

.agent-beats {
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 10px;
  padding: 10px 12px;
}

.agent-beats header {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: var(--el-text-color-secondary);
  margin-bottom: 6px;
}

.agent-beats ol {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.agent-beats li {
  display: flex;
  gap: 8px;
  font-size: 12px;
}

.agent-beats__order {
  flex: 0 0 18px;
  height: 18px;
  border-radius: 50%;
  background: var(--el-color-primary-light-8);
  color: var(--el-color-primary);
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 10px;
}

.agent-beats li p {
  margin: 0;
  line-height: 1.4;
}

.agent-beats li small {
  color: var(--el-text-color-secondary);
}

.agent-events__toggle {
  width: 100%;
  border: 0;
  background: transparent;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  text-align: left;
  cursor: pointer;
  padding: 2px 0;
}

.agent-events__toggle span {
  margin-left: 6px;
  padding: 0 6px;
  border-radius: 999px;
  background: var(--el-fill-color);
}

.agent-events ol {
  list-style: none;
  margin: 6px 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 11px;
  color: var(--el-text-color-secondary);
}

.agent-events li {
  display: flex;
  gap: 6px;
}

.agent-events__seq {
  flex: 0 0 22px;
  text-align: right;
  font-variant-numeric: tabular-nums;
  color: var(--el-text-color-placeholder);
}

.agent-panel__error {
  margin: 0;
  padding: 6px 8px;
  border-radius: 8px;
  background: var(--el-color-danger-light-9);
  color: var(--el-color-danger);
  font-size: 12px;
  cursor: pointer;
}

.agent-panel__foot {
  display: flex;
  flex-direction: column;
  gap: 8px;
  border-top: 1px solid var(--el-border-color-lighter);
  padding-top: 10px;
}

.agent-panel__actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.agent-panel__left {
  display: flex;
  gap: 6px;
}

/* ===== Gether Bold UI 皮肤层（追加，靠后覆盖） ===== */

.panel-head,
.transform-head {
  padding-bottom: 8px;
  border-bottom: 2px solid var(--bold-ink, #0a0a0a);
}

.panel-head h2,
.panel-head h3,
.transform-head h2,
.transform-head h3 {
  margin: 0;
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-display, sans-serif);
  font-size: 14px;
  font-weight: 900;
  letter-spacing: -0.02em;
}

.section-title,
.menu-label,
.transform-label,
.subtitle-meta,
.overlay-hint,
.overlay-note,
.transform-hint,
.version-desc,
.change-actor,
.shortcut-note,
.agent-events {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

.agent-drawer {
  background: var(--bold-panel, #fffdf4);
  border-left: 3px solid var(--bold-ink, #0a0a0a);
}

.agent-message {
  padding: 10px;
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-size: 12px;
  line-height: 1.75;
}

.agent-beats {
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-mono, monospace);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.06em;
  border-left: 3px solid var(--bold-acid, #6f8cff);
}

.agent-panel :deep(button) {
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-body, sans-serif);
  font-size: 11px;
  font-weight: 800;
  cursor: pointer;
}

.agent-empty {
  color: var(--bold-muted, #5f5f57);
  background: var(--bold-paper, #f3f0e4);
  border: 2px dashed var(--bold-ink, #0a0a0a);
  font-size: 12px;
  text-align: center;
}

.agent-panel :deep(.el-button) {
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

.agent-panel :deep(.el-button:hover:not(.is-disabled)) {
  color: var(--bold-panel, #fffdf4);
  background: var(--bold-ink, #0a0a0a);
}

.agent-panel :deep(.el-button--primary) {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border-color: var(--bold-ink, #0a0a0a);
}

.agent-panel :deep(.el-input__wrapper),
.agent-panel :deep(.el-select__wrapper),
.agent-panel :deep(.el-textarea__inner),
.agent-panel :deep(.el-input-number) {
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  box-shadow: none;
}</style>

<style>
.agent-drawer .el-drawer__body {
  background: var(--bold-panel, #fffdf4);
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
}
</style>
<style scoped>
.agent-artifact {
  display: grid;
  gap: 6px;
  padding: 9px 10px;
  background: var(--paper-50);
  border: 1px solid var(--ed-line);
  border-radius: 4px;
}

.agent-artifact header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 4px;
}

.agent-artifact header span {
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 13px;
  font-weight: 700;
}

.agent-artifact header small {
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 9px;
}

.agent-artifact p {
  color: var(--ink-700);
  font-size: 11px;
  line-height: 1.6;
}

.agent-artifact details summary {
  color: var(--thread-700);
  font-size: 11px;
  cursor: pointer;
}

.agent-artifact pre {
  max-height: 220px;
  margin: 6px 0 0;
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
</style>
