import { createSSRApp, defineComponent, h, type Component } from 'vue'
import { renderToString } from '@vue/server-renderer'
import ElementPlus, { ID_INJECTION_KEY, ZINDEX_INJECTION_KEY } from 'element-plus'
import { describe, expect, it } from 'vitest'

import EditorTopBar from '@/components/editor/shell/EditorTopBar.vue'
import MobileEditorTabs from '@/components/editor/shell/MobileEditorTabs.vue'
import MobileSheet from '@/components/editor/shell/MobileSheet.vue'

async function render(component: Component, props: Record<string, unknown>): Promise<string> {
  const app = createSSRApp(defineComponent({ setup: () => () => h(component, props) }))
  app.use(ElementPlus)
  app.provide(ID_INJECTION_KEY, { prefix: 1, current: 0 })
  app.provide(ZINDEX_INJECTION_KEY, { current: 0 })
  return renderToString(app)
}

describe('MobileSheet', () => {
  it('renders the grip, the title and the close button', async () => {
    const html = await render(MobileSheet, { open: true, title: '素材', height: 'half' })
    expect(html).toContain('mobile-sheet')
    expect(html).toContain('素材')
    expect(html).toContain('aria-label="关闭面板"')
    expect(html).toContain('aria-label="展开抽屉"')
  })

  it('switches the grip label to collapse when the sheet is full height', async () => {
    const html = await render(MobileSheet, { open: true, title: '编辑', height: 'full' })
    expect(html).toContain('is-full')
    expect(html).toContain('aria-label="收起抽屉"')
  })
})

describe('EditorTopBar portrait', () => {
  const props = {
    projectName: '港口黄昏',
    revision: 7,
    saveState: 'saved' as const,
    saveLabel: '已保存',
    saving: false,
    uploading: false,
    canExport: true,
    isPhone: true,
    portrait: true,
  }

  it('keeps the app-bar essentials: back, title, undo, more and export', async () => {
    const html = await render(EditorTopBar, props)
    expect(html).toContain('editor-head--portrait')
    expect(html).toContain('港口黄昏')
    expect(html).toContain('aria-label="返回项目"')
    expect(html).toContain('aria-label="撤销"')
    expect(html).toContain('aria-label="更多操作"')
    expect(html).toContain('导出')
  })

  it('leaves the desktop top bar unchanged when portrait is off', async () => {
    const html = await render(EditorTopBar, { ...props, isPhone: false, portrait: false })
    expect(html).not.toContain('editor-head--portrait')
    expect(html).toContain('导出成片')
    expect(html).toContain('更多')
  })
})

describe('MobileEditorTabs', () => {
  it('lists the five primary tabs with the assets tab active', async () => {
    const html = await render(MobileEditorTabs, { active: 'assets' })
    for (const label of ['素材', '字幕', '转场', '编辑', 'AI']) {
      expect(html).toContain(`aria-label="${label}"`)
    }
    expect(html).toMatch(/aria-label="素材"[^>]*aria-current="page"/)
  })

  it('marks nothing active while the sheet is closed', async () => {
    const html = await render(MobileEditorTabs, { active: null })
    expect(html).not.toContain('is-active')
  })
})
