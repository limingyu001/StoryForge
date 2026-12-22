import type { AgentEvent } from '@/types/agent'

export type AgentStepKind =
  | 'stage'
  | 'tool'
  | 'llm'
  | 'draft'
  | 'checkpoint'
  | 'turn'
  | 'note'

export type AgentStepStatus = 'running' | 'done' | 'failed' | 'skipped'

export interface AgentStep {
  id: string
  kind: AgentStepKind
  /** 阶段代码（first_cut / fine_cut / visual / audio / subtitles / director）。 */
  phase?: string
  title: string
  detail?: string
  status: AgentStepStatus
  seq: number
  startedAt?: string | null
  durationMs?: number | null
  children?: AgentStep[]
}

export const AGENT_STAGE_CODES: Record<string, string> = {
  first_cut: 'S1',
  fine_cut: 'S2',
  visual: 'S3',
  audio: 'S4',
  subtitles: 'S5',
  instruction: 'IX',
}

export const AGENT_STAGE_LABELS: Record<string, string> = {
  first_cut: '粗剪',
  fine_cut: '精剪',
  visual: '视觉',
  audio: '音频',
  subtitles: '字幕',
  instruction: '指令',
  turn_end: '收尾',
  director: '导演',
}

const TOOL_LABELS: Record<string, string> = {
  execute_operations: '调整片段顺序',
  apply_shots_list: '按镜头清单铺片',
  add_text: '添加文字或字幕',
  run_operation: '执行时间线操作',
  add_track: '新建轨道',
  report_stage: '提交阶段报告',
  import_asset: '导入素材',
  audio_edit: '调整音频',
  duck_audio: '自动闪避人声',
  tts: '合成配音',
  update_text_style: '调整文字样式',
  remove_subtitles: '移除字幕',
  transcribe_timeline: '转录对白字幕',
  read_timeline: '读取时间线',
  read_timeline_summary: '查看时间线概览',
  read_window: '读取片段窗口',
  read_item: '读取片段',
  read_selection: '读取选中项',
  read_storyboard: '读取故事板',
  list_assets: '查看素材',
  get_asset_cards: '查看素材卡片',
  search_material: '搜索素材',
  probe_asset: '探测素材',
  find_items: '查找片段',
  reconcile_storyboard: '核对故事板',
  validate_timeline: '校验时间线',
  read_dependencies: '读取依赖',
  read_capabilities: '查看能力目录',
  list_capabilities: '查看能力列表',
  read_speech_intervals: '读取人声区间',
  search_library: '搜索素材库',
  list_operations: '查看操作目录',
  describe_operation: '查看操作说明',
  get_project_brief: '读取项目简介',
  analyze_timeline_gaps: '分析时间线空洞',
  emit_storyboard: '产出故事板',
  emit_shot_list: '产出镜头清单',
  emit_instruction: '产出剪辑指令',
  ask_user: '向你确认需求',
}

export function agentStageLabel(stage?: string | null): string {
  const key = String(stage ?? '')
  if (!key) return ''
  const label = AGENT_STAGE_LABELS[key] ?? key
  const code = AGENT_STAGE_CODES[key]
  return code ? `${code} ${label}` : label
}

export function agentToolLabel(tool?: string | null): string {
  const key = String(tool ?? '')
  if (!key) return '工具'
  return TOOL_LABELS[key] ?? key
}

function textOf(value: unknown): string | undefined {
  return typeof value === 'string' && value.trim() ? value.trim() : undefined
}

function numberOf(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function listLength(value: unknown): number {
  return Array.isArray(value) ? value.length : 0
}

function stageText(payload: Record<string, unknown>): string {
  const stage = typeof payload.stage === 'string' ? payload.stage : ''
  const label = textOf(payload.label) ?? AGENT_STAGE_LABELS[stage] ?? stage
  const code = AGENT_STAGE_CODES[stage]
  return code ? `${code} ${label}` : label || '阶段'
}

function stageCodesList(value: unknown): string {
  if (!Array.isArray(value) || !value.length) return ''
  return value
    .map((stage) => AGENT_STAGE_CODES[String(stage)] ?? String(stage))
    .join(' → ')
}

function parseTime(at: string | null | undefined): number | null {
  if (!at) return null
  const ms = Date.parse(at)
  return Number.isFinite(ms) ? ms : null
}

function diffMs(
  from: string | null | undefined,
  to: string | null | undefined,
): number | null {
  const start = parseTime(from)
  const end = parseTime(to)
  if (start === null || end === null) return null
  return Math.max(0, end - start)
}

/** 把单条后端事件翻译成一句简短中文（原 AgentPanel.eventText 迁出并补齐）。 */
export function describeAgentEvent(event: AgentEvent): string {
  const payload = event.payload ?? {}
  const number = (key: string): string =>
    typeof payload[key] === 'number' ? String(payload[key]) : '?'
  switch (event.event) {
    case 'turn.started':
      return '开始处理本轮请求'
    case 'agent.turn.plan': {
      const mode = String(payload.mode ?? '')
      const stages = stageCodesList(payload.stages)
      if (mode === 'answer' || mode === 'chat') return '只回答，不改时间线'
      if (mode === 'post') {
        return stages ? `只跑后期阶段：${stages}` : '只跑后期阶段'
      }
      if (mode === 'rebuild') {
        return stages ? `重建粗剪：${stages}` : '重建粗剪'
      }
      return `本轮计划：${mode || '自动'}${stages ? `（${stages}）` : ''}`
    }
    case 'director.tool':
      return `导演读取 ${agentToolLabel(String(payload.tool ?? ''))}`
    case 'director.artifact':
      return String(payload.summary ?? '导演产出方案')
    case 'editor.stage.plan':
      return Array.isArray(payload.post_stages) && payload.post_stages.length
        ? `后期阶段：${stageCodesList(payload.post_stages)}`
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
    case 'editor.auto_repair': {
      const stage = stageText(payload)
      const message = textOf(payload.message) ?? textOf(payload.summary)
      if (payload.ok === false) {
        return `${stage}自动排程不可行${
          message ? `：${message}` : ''
        }`
      }
      return `${stage}已自动重排${message ? `：${message}` : ''}`
    }
    case 'agent.tool.started':
      return `正在执行 ${agentToolLabel(String(payload.tool ?? ''))}…`
    case 'editor.tool': {
      const tool = agentToolLabel(String(payload.tool ?? ''))
      if (payload.ok === false) {
        const summary =
          typeof payload.summary === 'string' ? payload.summary : '执行失败'
        return `剪辑调用 ${tool} 失败：${summary}`
      }
      return `剪辑调用 ${tool}`
    }
    case 'agent.loop_guard':
      return `检测到重复读取 ${
        payload.tool ? agentToolLabel(String(payload.tool)) : ''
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
      return `草稿 r${number('draft_revision')} · 新增 ${listLength(
        payload.created_item_ids,
      )} 个片段`
    case 'draft.diff':
      return `草稿差异 ${listLength(payload.changes)} 处`
    case 'checkpoint.started':
      return `正在提交 ${stageText(payload)}…`
    case 'checkpoint.committed':
      return `已提交 ${stageText(payload)} · 版本 ${number('revision')}`
    case 'checkpoint.skipped':
      return `${stageText(payload)}没有文档变更，跳过提交`
    case 'checkpoint.failed':
      return `提交失败：${String(payload.error ?? '')}`
    case 'turn.completed':
      return String(payload.summary ?? payload.human_summary ?? '任务完成')
    case 'turn.failed':
      return `任务失败：${String(payload.error ?? payload.message ?? '')}`
    case 'turn.blocked':
      return `${
        payload.stage ? stageText(payload) : '阶段'
      }校验未通过，草稿未提交`
    case 'turn.cancelled':
      return String(payload.human_summary ?? '已停止')
    case 'turn.cancel_requested':
      return '已请求停止，等待当前步骤收尾'
    case 'turn.interrupted':
      return String(payload.human_summary ?? '服务重启，任务已中断')
    case 'turn.awaiting_user': {
      const question = payload.question
      let text = ''
      if (question && typeof question === 'object') {
        const value = (question as Record<string, unknown>).text
        if (typeof value === 'string') text = value
      } else if (typeof question === 'string') {
        text = question
      }
      const value = textOf(payload.text) ?? textOf(text)
      return value ? `等你回答：${value}` : '等你回答后再继续'
    }
    case 'user.question':
      return `需要你确认：${String(payload.text ?? '')}`
    default:
      return event.event
  }
}

interface StepBuilder {
  roots: AgentStep[]
  turn: AgentStep | null
  director: AgentStep | null
  stage: AgentStep | null
  pendingLlm: AgentStep | null
  pendingTool: AgentStep | null
  pendingCheckpoint: AgentStep | null
  lastDraft: AgentStep | null
}

function childStep(
  parent: AgentStep,
  input: Omit<AgentStep, 'children'>,
): AgentStep {
  const step: AgentStep = { ...input, children: [] }
  parent.children = parent.children ?? []
  parent.children.push(step)
  return step
}

function activeHost(
  builder: StepBuilder,
  seq: number,
  at: string | null,
): { parent: AgentStep; phase?: string } {
  if (builder.stage) {
    return { parent: builder.stage, phase: builder.stage.phase }
  }
  return { parent: ensureDirector(builder, seq, at), phase: 'director' }
}

function settleRunning(
  nodes: AgentStep[],
  status: AgentStepStatus,
  at: string | null,
  detail?: string,
): void {
  for (const node of nodes) {
    if (node.status === 'running') {
      node.status = status
      node.durationMs = diffMs(node.startedAt, at)
      if (detail && !node.detail) node.detail = detail
    }
    if (node.children?.length) {
      settleRunning(node.children, status, at, detail)
    }
  }
}

function ensureTurn(builder: StepBuilder, seq: number, at: string | null): AgentStep {
  if (!builder.turn) {
    const node: AgentStep = {
      id: `turn-${seq}`,
      kind: 'turn',
      title: '本轮任务',
      status: 'running',
      seq,
      startedAt: at,
      durationMs: null,
      children: [],
    }
    builder.turn = node
    builder.roots.push(node)
  }
  return builder.turn
}

function ensureDirector(builder: StepBuilder, seq: number, at: string | null): AgentStep {
  if (!builder.director) {
    const node: AgentStep = {
      id: `director-${seq}`,
      kind: 'stage',
      phase: 'director',
      title: '导演',
      status: 'running',
      seq,
      startedAt: at,
      durationMs: null,
      children: [],
    }
    builder.director = node
    builder.roots.push(node)
  }
  return builder.director
}

function lastStageNode(builder: StepBuilder, stage: string): AgentStep | null {
  if (builder.stage && (!stage || builder.stage.phase === stage)) {
    return builder.stage
  }
  for (let index = builder.roots.length - 1; index >= 0; index -= 1) {
    const node = builder.roots[index]
    if (node.kind === 'stage' && node.phase !== 'director') {
      if (!stage || node.phase === stage) return node
    }
  }
  return null
}

function stepForLlm(
  builder: StepBuilder,
  seq: number,
  at: string | null,
): AgentStep | null {
  if (builder.pendingLlm) return builder.pendingLlm
  const host = activeHost(builder, seq, at)
  if (!host) return null
  builder.pendingLlm = childStep(host.parent, {
    id: `llm-${seq}`,
    kind: 'llm',
    phase: host.phase,
    title: '模型思考',
    status: 'running',
    seq,
    startedAt: at,
    durationMs: null,
  })
  return builder.pendingLlm
}

function stepForTool(
  builder: StepBuilder,
  seq: number,
  at: string | null,
): AgentStep | null {
  if (builder.pendingTool) return builder.pendingTool
  const host = activeHost(builder, seq, at)
  if (!host) return null
  builder.pendingTool = childStep(host.parent, {
    id: `tool-${seq}`,
    kind: 'tool',
    phase: host.phase,
    title: '调用工具',
    status: 'running',
    seq,
    startedAt: at,
    durationMs: null,
  })
  return builder.pendingTool
}

function stepForCheckpoint(
  builder: StepBuilder,
  seq: number,
  at: string | null,
): AgentStep | null {
  if (builder.pendingCheckpoint) return builder.pendingCheckpoint
  const host = activeHost(builder, seq, at)
  if (!host) return null
  builder.pendingCheckpoint = childStep(host.parent, {
    id: `checkpoint-${seq}`,
    kind: 'checkpoint',
    phase: host.phase,
    title: '提交检查点',
    status: 'running',
    seq,
    startedAt: at,
    durationMs: null,
  })
  return builder.pendingCheckpoint
}

/**
 * 把后端事件流归约为「阶段节点 + 阶段内动作」的步骤树。
 * 顶层按时间正序（最早在上），阶段内动作同样按时间正序。
 */
export function buildAgentSteps(events: AgentEvent[]): AgentStep[] {
  const ordered = [...events].sort((a, b) => a.seq - b.seq)
  const builder: StepBuilder = {
    roots: [],
    turn: null,
    director: null,
    stage: null,
    pendingLlm: null,
    pendingTool: null,
    pendingCheckpoint: null,
    lastDraft: null,
  }

  for (const event of ordered) {
    const payload = event.payload ?? {}
    const at = event.at ?? null
    const seq = event.seq

    switch (event.event) {
      case 'turn.started': {
        const node: AgentStep = {
          id: `turn-${seq}`,
          kind: 'turn',
          title: '开始本轮剪辑',
          detail: textOf(payload.text),
          status: 'running',
          seq,
          startedAt: at,
          durationMs: null,
          children: [],
        }
        builder.turn = node
        builder.director = null
        builder.stage = null
        builder.pendingLlm = null
        builder.pendingTool = null
        builder.pendingCheckpoint = null
        builder.lastDraft = null
        builder.roots.push(node)
        break
      }
      case 'agent.turn.plan':
      case 'editor.stage.plan': {
        const turn = ensureTurn(builder, seq, at)
        childStep(turn, {
          id: `note-${seq}`,
          kind: 'note',
          title: describeAgentEvent(event),
          detail: textOf(payload.reason),
          status: 'done',
          seq,
          startedAt: at,
          durationMs: null,
        })
        break
      }
      case 'editor.stage.started': {
        if (builder.stage && builder.stage.status === 'running') {
          builder.stage.status = 'done'
          builder.stage.durationMs = diffMs(builder.stage.startedAt, at)
        }
        const stage = typeof payload.stage === 'string' ? payload.stage : ''
        const node: AgentStep = {
          id: `stage-${stage || 'unknown'}-${seq}`,
          kind: 'stage',
          phase: stage || undefined,
          title: agentStageLabel(stage) || '剪辑阶段',
          detail: textOf(payload.goal),
          status: 'running',
          seq,
          startedAt: at,
          durationMs: null,
          children: [],
        }
        builder.stage = node
        builder.director = null
        builder.pendingLlm = null
        builder.pendingTool = null
        builder.pendingCheckpoint = null
        builder.lastDraft = null
        builder.roots.push(node)
        break
      }
      case 'editor.stage.report': {
        const stage = typeof payload.stage === 'string' ? payload.stage : ''
        const node = lastStageNode(builder, stage)
        const issues = Array.isArray(payload.issues) ? payload.issues : []
        const summary = textOf(payload.summary)
        if (node) {
          node.status = issues.length ? 'failed' : 'done'
          node.durationMs = diffMs(node.startedAt, at)
          if (issues.length) {
            node.detail = issues
              .slice(0, 2)
              .map((issue) => String(issue))
              .join('；')
          } else if (summary) {
            node.detail = summary
          }
        }
        break
      }
      case 'agent.llm.started': {
        const host = activeHost(builder, seq, at)
        const stepNo = String(payload.step ?? '?')
        const node = childStep(host!.parent, {
          id: `llm-${seq}`,
          kind: 'llm',
          phase: host!.phase,
          title: `等待模型返回（第 ${stepNo} 步）`,
          detail: textOf(payload.model) ? `模型 ${String(payload.model)}` : undefined,
          status: 'running',
          seq,
          startedAt: at,
          durationMs: null,
        })
        builder.pendingLlm = node
        break
      }
      case 'agent.llm.completed': {
        const node = stepForLlm(builder, seq, at)
        if (node) {
          node.status = 'done'
          node.title = `模型已返回（第 ${String(payload.step ?? '?')} 步）`
          const tokensOut = numberOf(payload.tokens_out)
          if (tokensOut !== null) node.detail = `输出 ${tokensOut} tokens`
          node.durationMs = diffMs(node.startedAt, at)
        }
        builder.pendingLlm = null
        break
      }
      case 'agent.llm.failed': {
        const node = stepForLlm(builder, seq, at)
        if (node) {
          node.status = 'failed'
          node.title = '模型调用失败'
          node.detail = textOf(payload.error) ?? node.detail
          node.durationMs = diffMs(node.startedAt, at)
        }
        builder.pendingLlm = null
        break
      }
      case 'agent.protocol_error': {
        const host = activeHost(builder, seq, at)
        childStep(host!.parent, {
          id: `note-${seq}`,
          kind: 'note',
          phase: host!.phase,
          title: describeAgentEvent(event),
          detail: textOf(payload.error),
          status: 'failed',
          seq,
          startedAt: at,
          durationMs: null,
        })
        break
      }
      case 'agent.tool.started': {
        const host = activeHost(builder, seq, at)
        const tool = String(payload.tool ?? '')
        const node = childStep(host!.parent, {
          id: `tool-${seq}`,
          kind: 'tool',
          phase: host!.phase,
          title: `正在调用工具：${agentToolLabel(tool)}`,
          status: 'running',
          seq,
          startedAt: at,
          durationMs: null,
        })
        builder.pendingTool = node
        break
      }
      case 'editor.tool':
      case 'director.tool': {
        const ok = payload.ok !== false
        const tool = String(payload.executed_tool ?? payload.tool ?? '')
        const label = agentToolLabel(tool)
        const node = stepForTool(builder, seq, at)
        if (node) {
          node.status = ok ? 'done' : 'failed'
          node.title = ok
            ? `已调用工具：${label}`
            : `工具调用失败：${label}`
          const summary = textOf(payload.summary)
          if (summary) node.detail = summary
          node.durationMs = diffMs(node.startedAt, at)
        }
        builder.pendingTool = null
        break
      }
      case 'draft.updated': {
        const host = activeHost(builder, seq, at)
        const revision = numberOf(payload.draft_revision)
        const created = listLength(payload.created_item_ids)
        const updated = listLength(payload.updated_item_ids)
        const deleted = listLength(payload.deleted_item_ids)
        const node = childStep(host!.parent, {
          id: `draft-${seq}`,
          kind: 'draft',
          phase: host!.phase,
          title: `草稿 r${revision ?? '?'} · 新增 ${created} / 更新 ${updated} / 删除 ${deleted}`,
          status: 'done',
          seq,
          startedAt: at,
          durationMs: null,
        })
        builder.lastDraft = node
        break
      }
      case 'draft.diff': {
        const changes = listLength(payload.changes)
        if (builder.lastDraft) {
          builder.lastDraft.detail = `变更 ${changes} 处`
        } else {
          const host = activeHost(builder, seq, at)
          const node = childStep(host!.parent, {
            id: `draft-${seq}`,
            kind: 'draft',
            phase: host!.phase,
            title: `草稿差异 ${changes} 处`,
            status: 'done',
            seq,
            startedAt: at,
            durationMs: null,
          })
          builder.lastDraft = node
        }
        break
      }
      case 'checkpoint.started': {
        const host = activeHost(builder, seq, at)
        const stage = typeof payload.stage === 'string' ? payload.stage : ''
        const node = childStep(host!.parent, {
          id: `checkpoint-${seq}`,
          kind: 'checkpoint',
          phase: host!.phase,
          title: `正在提交 ${agentStageLabel(stage) || '检查点'}`,
          status: 'running',
          seq,
          startedAt: at,
          durationMs: null,
        })
        builder.pendingCheckpoint = node
        break
      }
      case 'checkpoint.committed': {
        const node = stepForCheckpoint(builder, seq, at)
        if (node) {
          const stage = typeof payload.stage === 'string' ? payload.stage : ''
          node.status = 'done'
          node.title = `已提交 ${agentStageLabel(stage) || '检查点'}`
          const revision = numberOf(payload.revision)
          const changed = listLength(payload.changed_item_ids)
          node.detail = `版本 ${
            revision ?? '?'
          } · 变更 ${changed} 项`
          node.durationMs = diffMs(node.startedAt, at)
        }
        builder.pendingCheckpoint = null
        break
      }
      case 'checkpoint.skipped': {
        const node = stepForCheckpoint(builder, seq, at)
        if (node) {
          const stage = typeof payload.stage === 'string' ? payload.stage : ''
          node.status = 'skipped'
          node.title = `跳过提交 ${agentStageLabel(stage) || '检查点'}`
          node.detail = textOf(payload.reason)
          node.durationMs = diffMs(node.startedAt, at)
        }
        builder.pendingCheckpoint = null
        break
      }
      case 'checkpoint.failed': {
        const node = stepForCheckpoint(builder, seq, at)
        const stage = typeof payload.stage === 'string' ? payload.stage : ''
        const message = textOf(payload.error) ?? textOf(payload.message)
        if (node) {
          node.status = 'failed'
          node.title = `提交失败：${agentStageLabel(stage) || '检查点'}`
          node.detail = message
          node.durationMs = diffMs(node.startedAt, at)
        }
        if (builder.stage) {
          builder.stage.status = 'failed'
          builder.stage.durationMs = diffMs(builder.stage.startedAt, at)
          if (message && !builder.stage.detail) builder.stage.detail = message
        }
        builder.pendingCheckpoint = null
        break
      }
      case 'editor.feedback': {
        // 反馈之后导演会重新修订：结束当前阶段，后续模型/工具事件归到新的导演节点。
        if (builder.stage) {
          builder.stage.status = 'done'
          builder.stage.durationMs = diffMs(builder.stage.startedAt, at)
          builder.stage = null
        }
        builder.pendingLlm = null
        builder.pendingTool = null
        builder.pendingCheckpoint = null
        builder.director = null
        const host = ensureTurn(builder, seq, at)
        const issues = Array.isArray(payload.issues) ? payload.issues : []
        childStep(host, {
          id: `note-${seq}`,
          kind: 'note',
          title: describeAgentEvent(event),
          detail: issues
            .slice(0, 2)
            .map((issue) => String(issue))
            .join('；') || undefined,
          status: issues.length ? 'failed' : 'done',
          seq,
          startedAt: at,
          durationMs: null,
        })
        break
      }
      case 'director.feedback.revised':
      case 'director.artifact': {
        const director = ensureDirector(builder, seq, at)
        childStep(director, {
          id: `note-${seq}`,
          kind: 'note',
          phase: 'director',
          title: describeAgentEvent(event),
          status: 'done',
          seq,
          startedAt: at,
          durationMs: null,
        })
        break
      }
      case 'editor.auto_repair': {
        const host = activeHost(builder, seq, at)
        childStep(host!.parent, {
          id: `note-${seq}`,
          kind: 'note',
          phase: host!.phase,
          title: describeAgentEvent(event),
          detail: textOf(payload.message) ?? textOf(payload.summary),
          status: payload.ok === false ? 'failed' : 'done',
          seq,
          startedAt: at,
          durationMs: null,
        })
        break
      }
      case 'agent.loop_guard': {
        const host = activeHost(builder, seq, at)
        childStep(host!.parent, {
          id: `note-${seq}`,
          kind: 'note',
          phase: host!.phase,
          title: describeAgentEvent(event),
          status: 'skipped',
          seq,
          startedAt: at,
          durationMs: null,
        })
        break
      }
      case 'agent.final_report': {
        const host = activeHost(builder, seq, at)
        childStep(host!.parent, {
          id: `note-${seq}`,
          kind: 'note',
          phase: host!.phase,
          title: describeAgentEvent(event),
          detail: textOf(payload.summary),
          status: 'done',
          seq,
          startedAt: at,
          durationMs: null,
        })
        break
      }
      case 'user.question': {
        const turn = ensureTurn(builder, seq, at)
        childStep(turn, {
          id: `note-${seq}`,
          kind: 'note',
          title: describeAgentEvent(event),
          status: 'done',
          seq,
          startedAt: at,
          durationMs: null,
        })
        break
      }
      case 'turn.cancel_requested': {
        const turn = ensureTurn(builder, seq, at)
        childStep(turn, {
          id: `note-${seq}`,
          kind: 'note',
          title: describeAgentEvent(event),
          status: 'skipped',
          seq,
          startedAt: at,
          durationMs: null,
        })
        break
      }
      case 'turn.completed':
      case 'turn.awaiting_user':
      case 'turn.cancelled':
      case 'turn.failed':
      case 'turn.blocked':
      case 'turn.interrupted': {
        const status: AgentStepStatus =
          event.event === 'turn.failed' ||
          event.event === 'turn.blocked' ||
          event.event === 'turn.interrupted'
            ? 'failed'
            : event.event === 'turn.cancelled'
              ? 'skipped'
              : 'done'
        const detail =
          textOf(payload.error) ?? textOf(payload.human_summary) ?? textOf(payload.summary)
        settleRunning(builder.roots, status, at, detail)
        const node: AgentStep = {
          id: `turn-end-${seq}`,
          kind: 'turn',
          title: describeAgentEvent(event),
          detail,
          status,
          seq,
          startedAt: at,
          durationMs: null,
          children: [],
        }
        builder.roots.push(node)
        builder.stage = null
        builder.director = null
        builder.pendingLlm = null
        builder.pendingTool = null
        builder.pendingCheckpoint = null
        builder.lastDraft = null
        break
      }
      default:
        // 未知事件不影响步骤树。
        break
    }
  }

  return builder.roots
}

/** 当前处于 running 的最深节点（同一深度取较新的）。 */
export function currentAgentStep(steps: AgentStep[]): AgentStep | null {
  let best: AgentStep | null = null
  let bestDepth = -1
  const visit = (nodes: AgentStep[], depth: number): void => {
    for (const node of nodes) {
      if (node.status === 'running' && depth >= bestDepth) {
        best = node
        bestDepth = depth
      }
      if (node.children?.length) visit(node.children, depth + 1)
    }
  }
  visit(steps, 0)
  return best
}

export interface AgentStepRow {
  key: string
  depth: number
  step: AgentStep
}

/** 把步骤树摊平成有序行（阶段在前、子动作在后），便于列表渲染。 */
export function flattenAgentSteps(steps: AgentStep[]): AgentStepRow[] {
  const rows: AgentStepRow[] = []
  const walk = (nodes: AgentStep[], depth: number): void => {
    for (const node of nodes) {
      rows.push({ key: `${depth}-${node.id}`, depth, step: node })
      if (node.children?.length) walk(node.children, depth + 1)
    }
  }
  walk(steps, 0)
  return rows
}

export function countAgentSteps(steps: AgentStep[]): number {
  let total = 0
  const walk = (nodes: AgentStep[]): void => {
    for (const node of nodes) {
      total += 1
      if (node.children?.length) walk(node.children)
    }
  }
  walk(steps)
  return total
}

export function formatStepDuration(ms?: number | null): string {
  if (typeof ms !== 'number' || !Number.isFinite(ms) || ms < 0) return ''
  if (ms < 1000) return `${Math.round(ms)}ms`
  if (ms < 60000) return `${(ms / 1000).toFixed(1)}s`
  const minutes = Math.floor(ms / 60000)
  const seconds = Math.round((ms % 60000) / 1000)
  return `${minutes}m${String(seconds).padStart(2, '0')}s`
}
