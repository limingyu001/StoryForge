import { createSSRApp, defineComponent, h } from 'vue'
import { renderToString } from '@vue/server-renderer'
import { createPinia, setActivePinia } from 'pinia'
import ElementPlus, { ID_INJECTION_KEY, ZINDEX_INJECTION_KEY } from 'element-plus'
import { describe, expect, it } from 'vitest'

import RightDock from '@/components/editor/shell/RightDock.vue'
import { rightDockStyleFor } from '@/utils/editorDock'

type RightDockProps = InstanceType<typeof RightDock>['$props']

async function render(props: RightDockProps): Promise<string> {
  const app = createSSRApp(
    defineComponent({ setup: () => () => h(RightDock, props) }),
  )
  const pinia = createPinia()
  app.use(pinia)
  app.use(ElementPlus)
  app.provide(ID_INJECTION_KEY, { prefix: 1, current: 0 })
  app.provide(ZINDEX_INJECTION_KEY, { current: 0 })
  setActivePinia(pinia)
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
