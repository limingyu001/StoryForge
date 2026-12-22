import { describe, expect, it } from 'vitest'

import type { AgentEvent } from '@/types/agent'
import {
  buildAgentSteps,
  countAgentSteps,
  currentAgentStep,
  describeAgentEvent,
  flattenAgentSteps,
  formatStepDuration,
  type AgentStep,
} from '@/utils/agentSteps'

const BASE = Date.parse('2026-01-01T00:00:00.000Z')

function at(offsetMs: number): string {
  return new Date(BASE + offsetMs).toISOString()
}

function event(
  seq: number,
  name: string,
  payload: Record<string, unknown> = {},
  offsetMs = seq * 1000,
): AgentEvent {
  return {
    seq,
    turn_id: 'turn-1',
    event: name,
    from_state: 'running',
    to_state: 'running',
    payload,
    at: at(offsetMs),
  }
}

function childrenOf(step: AgentStep | undefined): AgentStep[] {
  return step?.children ?? []
}

describe('buildAgentSteps', () => {
  it('returns an empty tree for an empty event list', () => {
    expect(buildAgentSteps([])).toEqual([])
    expect(currentAgentStep([])).toBeNull()
    expect(countAgentSteps([])).toBe(0)
    expect(flattenAgentSteps([])).toEqual([])
  })

  it('aggregates one stage run into a stage node with ordered actions', () => {
    const events: AgentEvent[] = [
      event(1, 'turn.started', { text: '剪成 30 秒' }, 0),
      event(2, 'editor.stage.started', {
        stage: 'first_cut',
        label: '粗剪',
        goal: '铺满每个 beat',
      }),
      event(3, 'agent.tool.started', {
        stage: 'first_cut',
        tool: 'execute_operations',
      }),
      event(4, 'editor.tool', {
        tool: 'execute_operations',
        executed_tool: 'execute_operations',
        ok: true,
        summary: '铺了 6 个片段',
      }),
      event(5, 'agent.llm.started', { stage: 'first_cut', step: 2, model: 'm' }),
      event(6, 'agent.llm.completed', {
        stage: 'first_cut',
        step: 2,
        tokens_out: 820,
      }),
      event(7, 'draft.updated', {
        draft_revision: 3,
        created_item_ids: ['a', 'b'],
        updated_item_ids: [],
        deleted_item_ids: [],
      }),
      event(8, 'checkpoint.started', { stage: 'first_cut' }),
      event(9, 'checkpoint.committed', {
        stage: 'first_cut',
        revision: 4,
        changed_item_ids: ['a', 'b'],
      }),
      event(10, 'editor.stage.report', {
        stage: 'first_cut',
        label: '粗剪',
        summary: '粗剪完成',
        issues: [],
        warnings: [],
      }),
    ]

    const steps = buildAgentSteps(events)
    expect(steps.map((step) => step.kind)).toEqual(['turn', 'stage'])
    const stage = steps[1]
    expect(stage.phase).toBe('first_cut')
    expect(stage.title).toBe('S1 粗剪')
    expect(stage.status).toBe('done')
    expect(stage.detail).toBe('粗剪完成')

    const actions = childrenOf(stage)
    expect(actions.map((action) => action.kind)).toEqual([
      'tool',
      'llm',
      'draft',
      'checkpoint',
    ])
    // 动作按时间正序
    const seqs = actions.map((action) => action.seq)
    expect([...seqs].sort((a, b) => a - b)).toEqual(seqs)

    const tool = actions[0]
    expect(tool.status).toBe('done')
    expect(tool.title).toContain('调整片段顺序')
    expect(tool.detail).toBe('铺了 6 个片段')

    const llm = actions[1]
    expect(llm.status).toBe('done')
    expect(llm.title).toContain('第 2 步')
    expect(llm.detail).toContain('820')

    const draft = actions[2]
    expect(draft.status).toBe('done')
    expect(draft.title).toContain('r3')
    expect(draft.title).toContain('新增 2')

    const checkpoint = actions[3]
    expect(checkpoint.status).toBe('done')
    expect(checkpoint.title).toContain('S1')
    expect(checkpoint.detail).toContain('4')
  })

  it('reports the currently running deepest step while the stage is in flight', () => {
    const events: AgentEvent[] = [
      event(1, 'turn.started', { text: '剪成 30 秒' }, 0),
      event(2, 'editor.stage.started', { stage: 'fine_cut', label: '精剪' }),
      event(3, 'agent.tool.started', { stage: 'fine_cut', tool: 'execute_operations' }),
      event(4, 'editor.tool', {
        tool: 'execute_operations',
        ok: true,
        summary: '修了 3 个切点',
      }),
      event(5, 'agent.llm.started', { stage: 'fine_cut', step: 2 }),
    ]

    const steps = buildAgentSteps(events)
    const current = currentAgentStep(steps)
    expect(current).not.toBeNull()
    expect(current?.kind).toBe('llm')
    expect(current?.status).toBe('running')
    expect(current?.title).toContain('第 2 步')
    expect(current?.durationMs).toBeNull()

    // 阶段节点本身仍在进行中
    const stage = steps.find((step) => step.kind === 'stage')
    expect(stage?.status).toBe('running')
  })

  it('marks the stage and the failing action as failed', () => {
    const events: AgentEvent[] = [
      event(1, 'turn.started', { text: '剪成 30 秒' }, 0),
      event(2, 'editor.stage.started', { stage: 'subtitles', label: '字幕' }),
      event(3, 'checkpoint.started', { stage: 'subtitles' }),
      event(4, 'checkpoint.failed', {
        stage: 'subtitles',
        error: '正式工程在草稿期间被修改',
        code: 'DRAFT_CONFLICT',
      }),
      event(5, 'turn.blocked', { stage: 'subtitles' }, 9000),
    ]

    const steps = buildAgentSteps(events)
    const stage = steps.find((step) => step.kind === 'stage')
    expect(stage?.status).toBe('failed')
    expect(stage?.detail).toContain('正式工程在草稿期间被修改')

    const checkpoint = childrenOf(stage).find((action) => action.kind === 'checkpoint')
    expect(checkpoint?.status).toBe('failed')
    expect(checkpoint?.title).toContain('提交失败')
    expect(checkpoint?.detail).toContain('正式工程在草稿期间被修改')

    // turn.blocked 后不会遗留 running 步骤
    expect(currentAgentStep(steps)).toBeNull()
    const tail = steps[steps.length - 1]
    expect(tail.kind).toBe('turn')
    expect(tail.status).toBe('failed')
  })

  it('marks a stage failed when its report carries issues', () => {
    const events: AgentEvent[] = [
      event(1, 'editor.stage.started', { stage: 'audio', label: '音频' }),
      event(2, 'editor.stage.report', {
        stage: 'audio',
        summary: '音量没有达到要求',
        issues: ['BGM 太响', '人声被压住'],
      }),
    ]
    const stage = buildAgentSteps(events)[0]
    expect(stage.status).toBe('failed')
    expect(stage.detail).toContain('BGM 太响')
  })

  it('derives durations from adjacent event timestamps', () => {
    const events: AgentEvent[] = [
      event(1, 'editor.stage.started', { stage: 'first_cut', label: '粗剪' }, 0),
      event(2, 'agent.tool.started', { stage: 'first_cut', tool: 'execute_operations' }, 100),
      event(3, 'editor.tool', { tool: 'execute_operations', ok: true }, 1300),
      event(4, 'checkpoint.started', { stage: 'first_cut' }, 2000),
      event(5, 'checkpoint.committed', { stage: 'first_cut', revision: 2 }, 3200),
      event(6, 'editor.stage.report', { stage: 'first_cut', summary: '完成' }, 4500),
    ]
    const steps = buildAgentSteps(events)
    const stage = steps[0]
    expect(stage.kind).toBe('stage')
    expect(stage.durationMs).toBe(4500)
    const tool = childrenOf(stage).find((action) => action.kind === 'tool')
    const checkpoint = childrenOf(stage).find(
      (action) => action.kind === 'checkpoint',
    )
    expect(tool?.durationMs).toBe(1200)
    expect(checkpoint?.durationMs).toBe(1200)
  })

  it('leaves duration null when timestamps are missing', () => {
    const missing: AgentEvent[] = [
      { ...event(1, 'agent.tool.started', { tool: 'execute_operations' }), at: null },
      { ...event(2, 'editor.tool', { tool: 'execute_operations', ok: true }), at: null },
    ]
    const steps = buildAgentSteps(missing)
    const tool = childrenOf(steps[0]).find((action) => action.kind === 'tool')
    expect(tool?.durationMs).toBeNull()
    expect(tool?.status).toBe('done')
  })

  it('survives unknown and malformed events', () => {
    const events: AgentEvent[] = [
      event(1, 'brand.new.event', { anything: true }),
      {
        seq: 2,
        turn_id: 'turn-1',
        event: 'editor.stage.started',
        from_state: 'running',
        to_state: 'running',
        payload: {},
        at: null,
      },
      { seq: 3, turn_id: 'turn-1', event: 'whatever', from_state: '', to_state: '', payload: {}, at: null },
    ]
    const steps = buildAgentSteps(events)
    expect(steps).toHaveLength(1)
    expect(steps[0].kind).toBe('stage')
    expect(() => describeAgentEvent(events[0])).not.toThrow()
    expect(describeAgentEvent(events[0])).toBe('brand.new.event')
    expect(() => currentAgentStep(steps)).not.toThrow()
  })

  it('keeps multiple stages as separate top-level nodes in order', () => {
    const events: AgentEvent[] = [
      event(1, 'turn.started', { text: '粗剪再加精剪' }, 0),
      event(2, 'editor.stage.started', { stage: 'first_cut', label: '粗剪' }),
      event(3, 'editor.stage.report', { stage: 'first_cut', summary: '完成' }),
      event(4, 'editor.stage.started', { stage: 'fine_cut', label: '精剪' }),
      event(5, 'editor.stage.report', { stage: 'fine_cut', summary: '完成' }),
      event(6, 'turn.completed', { summary: '干完了' }, 9000),
    ]
    const steps = buildAgentSteps(events)
    expect(steps.map((step) => step.kind)).toEqual(['turn', 'stage', 'stage', 'turn'])
    expect(steps[1].title).toBe('S1 粗剪')
    expect(steps[2].title).toBe('S2 精剪')
    expect(steps[1].status).toBe('done')
    expect(steps[3].status).toBe('done')
    expect(currentAgentStep(steps)).toBeNull()
  })

  it('groups repeated llm steps and tools inside one stage', () => {
    const events: AgentEvent[] = [
      event(1, 'editor.stage.started', { stage: 'first_cut', label: '粗剪' }),
      event(2, 'agent.llm.started', { stage: 'first_cut', step: 1 }),
      event(3, 'agent.llm.completed', { stage: 'first_cut', step: 1 }),
      event(4, 'agent.tool.started', { stage: 'first_cut', tool: 'read_timeline' }),
      event(5, 'editor.tool', { tool: 'read_timeline', ok: true }),
      event(6, 'agent.llm.started', { stage: 'first_cut', step: 2 }),
      event(7, 'agent.llm.completed', { stage: 'first_cut', step: 2 }),
    ]
    const steps = buildAgentSteps(events)
    const stage = steps[0]
    expect(stage.kind).toBe('stage')
    expect(childrenOf(stage).map((action) => action.kind)).toEqual([
      'llm',
      'tool',
      'llm',
    ])
    // 阶段还没有 report，仍在进行中，因此当前步骤回落到阶段节点本身
    const current = currentAgentStep(steps)
    expect(current?.kind).toBe('stage')
    expect(current?.phase).toBe('first_cut')
    // 动作之间没有残留 running
    expect(childrenOf(stage).some((action) => action.status === 'running')).toBe(
      false,
    )
  })
})

describe('describeAgentEvent', () => {
  it('covers the previously missing event names', () => {
    expect(describeAgentEvent(event(1, 'agent.turn.plan', { mode: 'post', stages: ['subtitles'] })))
      .toContain('S5')
    expect(
      describeAgentEvent(
        event(2, 'turn.awaiting_user', { question: { text: '要横屏还是竖屏？' } }),
      ),
    ).toContain('横屏')
    expect(describeAgentEvent(event(3, 'editor.auto_repair', { stage: 'first_cut', ok: true })))
      .toContain('自动重排')
    expect(describeAgentEvent(event(4, 'turn.cancel_requested'))).toContain('停止')
    expect(describeAgentEvent(event(5, 'turn.cancelled', { human_summary: '已停止' }))).toBe('已停止')
    expect(describeAgentEvent(event(6, 'draft.diff', { changes: [{}, {}] }))).toContain('2')
  })

  it('keeps the existing wording for known events', () => {
    expect(describeAgentEvent(event(1, 'turn.started'))).toBe('开始处理本轮请求')
    expect(
      describeAgentEvent(event(2, 'editor.stage.started', { stage: 'first_cut', label: '粗剪' })),
    ).toBe('开始 S1 粗剪')
    expect(describeAgentEvent(event(3, 'agent.llm.started', { step: 3 }))).toContain('第 3 步')
    expect(
      describeAgentEvent(event(4, 'checkpoint.committed', { stage: 'audio', revision: 7 })),
    ).toContain('版本 7')
  })
})

describe('step helpers', () => {
  it('flattens stages before their children with increasing depth', () => {
    const events: AgentEvent[] = [
      event(1, 'editor.stage.started', { stage: 'first_cut', label: '粗剪' }),
      event(2, 'agent.tool.started', { tool: 'execute_operations' }),
      event(3, 'editor.tool', { tool: 'execute_operations', ok: true }),
    ]
    const rows = flattenAgentSteps(buildAgentSteps(events))
    expect(rows.map((row) => row.depth)).toEqual([0, 1])
    expect(rows[0].step.kind).toBe('stage')
    expect(rows[1].step.kind).toBe('tool')
    expect(countAgentSteps(buildAgentSteps(events))).toBe(2)
  })

  it('formats durations compactly', () => {
    expect(formatStepDuration(null)).toBe('')
    expect(formatStepDuration(450)).toBe('450ms')
    expect(formatStepDuration(1234)).toBe('1.2s')
    expect(formatStepDuration(65000)).toBe('1m05s')
  })
})
