import { createSSRApp, defineComponent, h } from 'vue'
import { renderToString } from '@vue/server-renderer'
import { createPinia, setActivePinia } from 'pinia'
import ElementPlus, { ID_INJECTION_KEY, ZINDEX_INJECTION_KEY } from 'element-plus'
import { describe, expect, it } from 'vitest'

import RightDock from '@/components/editor/shell/RightDock.vue'
import { useAgentStore } from '@/stores/agent'
import { rightDockStyleFor } from '@/utils/editorDock'

type RightDockProps = InstanceType<typeof RightDock>['$props']

async function render(
  props: RightDockProps,
  seed?: () => void,
): Promise<string> {
  const app = createSSRApp(
    defineComponent({ setup: () => () => h(RightDock, props) }),
  )
  const pinia = createPinia()
  app.use(pinia)
  app.use(ElementPlus)
  app.provide(ID_INJECTION_KEY, { prefix: 1, current: 0 })
  app.provide(ZINDEX_INJECTION_KEY, { current: 0 })
  setActivePinia(pinia)
  seed?.()
  return renderToString(app)
}

const base = {
  projectId: '',
  agentAssetsById: {},
  selectedItemIds: [],
  playheadMs: 0,
  selectedItemLabel: '',
  tab: 'clip' as const,
  item: null,
  asset: null,
  fps: 30,
  inspectorDisabled: false,
  trackType: null,
  linked: false,
  draftMode: false,
}

describe('RightDock', () => {
  it('stacks the AI director above the inspector', async () => {
    const html = await render(base)
    const agentAt = html.indexOf('aria-label="AI 导演"')
    const inspectorAt = html.indexOf('aria-label="检查器"')
    expect(agentAt).toBeGreaterThan(-1)
    expect(inspectorAt).toBeGreaterThan(agentAt)
  })

  it('renders a keyboard-focusable separator between the two blocks', async () => {
    const html = await render(base)
    expect(html).toContain('role="separator"')
    expect(html).toContain('aria-orientation="horizontal"')
    expect(html).toContain('aria-valuenow')
    expect(html).toContain('tabindex="0"')
  })

  it('shows the agent status pill', async () => {
    const html = await render(base)
    expect(html).toContain('待命')
  })

  it('mounts the inspector host with a compact horizontal tab bar', async () => {
    const html = await render(base)
    expect(html).toContain('检查器类型')
    expect(html).toContain('片段')
    expect(html).toContain('版本')
    expect(html).toContain('inspector-tabs')
    expect(html).not.toContain('inspector-rail')
  })

  it('shows the working strip inside the AI panel while a turn runs', async () => {
    const html = await render({ ...base, projectId: 'p1' }, () => {
      const agent = useAgentStore()
      agent.turn = {
        turn_id: 't1',
        project_id: 'p1',
        session_id: 's1',
        status: 'running',
        stage: null,
        draft_id: null,
        input: {},
        result: {},
        error_code: null,
        error_message: null,
        tokens_in: 0,
        tokens_out: 0,
        cost_usd: 0,
        model: '',
        prompt_version: '',
        started_at: null,
        finished_at: null,
        updated_at: null,
      }
    })
    expect(html).toContain('AI 正在工作')
    expect(html).toContain('ai-working')
  })

  it('hides the working strip when the agent is idle', async () => {
    const html = await render({ ...base, projectId: 'p1' })
    expect(html).not.toContain('AI 正在工作')
  })

  it('offers both keep-draft and discard-draft after a failed validation', async () => {
    const html = await render({ ...base, projectId: 'p1' }, () => {
      const agent = useAgentStore()
      agent.turn = {
        turn_id: 't2',
        project_id: 'p1',
        session_id: 's1',
        status: 'partial',
        stage: null,
        draft_id: 'drf_keep',
        input: {},
        result: { human_summary: '粗剪校验未通过，草稿未提交' },
        error_code: 'AGENT_STAGE_BLOCKED',
        error_message: null,
        tokens_in: 0,
        tokens_out: 0,
        cost_usd: 0,
        model: '',
        prompt_version: '',
        started_at: null,
        finished_at: null,
        updated_at: null,
      }
      agent.draftProject = {
        project_id: 'p1',
        project_name: '港口黄昏',
        schema_version: 1,
        revision: 1,
        assets: [],
        fonts: [],
        text_styles: [],
        sequences: [],
      } as never
      agent.draftRevision = 2
    })
    expect(html).toContain('保留草稿')
    expect(html).toContain('丢弃草稿')
  })

  it('hides keep-draft on a revision conflict so concurrent edits are not overwritten', async () => {
    const html = await render({ ...base, projectId: 'p1' }, () => {
      const agent = useAgentStore()
      agent.turn = {
        turn_id: 't3',
        project_id: 'p1',
        session_id: 's1',
        status: 'partial',
        stage: null,
        draft_id: 'drf_conflict',
        input: {},
        result: { conflict: { changed: [] } },
        error_code: 'AGENT_STAGE_BLOCKED',
        error_message: null,
        tokens_in: 0,
        tokens_out: 0,
        cost_usd: 0,
        model: '',
        prompt_version: '',
        started_at: null,
        finished_at: null,
        updated_at: null,
      }
      agent.draftProject = {
        project_id: 'p1',
        project_name: '港口黄昏',
        schema_version: 1,
        revision: 1,
        assets: [],
        fonts: [],
        text_styles: [],
        sequences: [],
      } as never
      agent.draftRevision = 2
    })
    expect(html).toContain('丢弃草稿')
    expect(html).not.toContain('保留草稿')
  })

  it('carries the draft switch inside the AI panel instead of a top banner', async () => {
    const html = await render({ ...base, projectId: 'p1' }, () => {
      const agent = useAgentStore()
      agent.draftProject = {
        project_id: 'p1',
        project_name: '港口黄昏',
        schema_version: 1,
        revision: 1,
        assets: [],
        fonts: [],
        text_styles: [],
        sequences: [],
      } as never
      agent.draftRevision = 4
    })
    expect(html).toContain('查看 AI 草稿')
    expect(html).toContain('AI 草稿 r4')
    expect(html).not.toContain('editor-banner')
  })
})

describe('right dock ratio style', () => {
  it('gives the two blocks complementary flex-grow values', () => {
    expect(rightDockStyleFor(0.4)).toEqual({ flexGrow: 0.4 })
    expect(rightDockStyleFor(0.4).flexGrow + (1 - rightDockStyleFor(0.4).flexGrow)).toBeCloseTo(1)
  })

  it('clamps out-of-range ratios', () => {
    expect((rightDockStyleFor(5) as { flexGrow: number }).flexGrow).toBeLessThanOrEqual(0.78)
    expect((rightDockStyleFor(-1) as { flexGrow: number }).flexGrow).toBeGreaterThanOrEqual(0.22)
  })
})
