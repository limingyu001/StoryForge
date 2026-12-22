import { createSSRApp, defineComponent, h, type Component } from 'vue'
import { renderToString } from '@vue/server-renderer'
import { createPinia, setActivePinia } from 'pinia'
import ElementPlus, { ID_INJECTION_KEY, ZINDEX_INJECTION_KEY } from 'element-plus'
import { describe, expect, it } from 'vitest'

import FilterInspector from '@/components/editor/FilterInspector.vue'
import StoryboardPanel from '@/components/editor/StoryboardPanel.vue'
import TransitionInspector from '@/components/editor/TransitionInspector.vue'
import VersionPanel from '@/components/editor/VersionPanel.vue'

async function render(component: Component): Promise<string> {
  const app = createSSRApp(defineComponent({ setup: () => () => h(component) }))
  const pinia = createPinia()
  app.use(pinia)
  app.use(ElementPlus)
  app.provide(ID_INJECTION_KEY, { prefix: 1, current: 0 })
  app.provide(ZINDEX_INJECTION_KEY, { current: 0 })
  setActivePinia(pinia)
  return renderToString(app)
}

describe('editor panels layout', () => {
  it('wraps the storyboard content in a scrollable body below the fixed header', async () => {
    const html = await render(StoryboardPanel)
    const headerEnd = html.indexOf('</header>')
    const bodyAt = html.indexOf('board-body')
    const emptyAt = html.indexOf('逐个写镜头')
    expect(headerEnd).toBeGreaterThan(-1)
    expect(bodyAt).toBeGreaterThan(headerEnd)
    expect(emptyAt).toBeGreaterThan(bodyAt)
  })

  it('drops the redundant filter header row', async () => {
    const html = await render(FilterInspector)
    expect(html).not.toContain('filter-head')
    expect(html).toContain('先选中一个视频片段')
  })

  it('renders transition controls with inline label spans', async () => {
    const html = await render(TransitionInspector)
    expect(html).toContain('transition-add')
    expect(html).toContain('transition-controls')
    expect(html).toMatch(/<span[^>]*>类型<\/span>/)
    expect(html).toMatch(/<span[^>]*>对齐<\/span>/)
  })

  it('collapses the version header into the two-row create block', async () => {
    const html = await render(VersionPanel)
    expect(html).not.toContain('panel-head')
    expect(html).toContain('version-create__row')
    expect(html).toContain('aria-label="刷新版本列表"')
  })
})
