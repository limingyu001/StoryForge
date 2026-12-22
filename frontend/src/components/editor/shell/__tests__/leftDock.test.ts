import { createSSRApp, defineComponent, h, type Component } from 'vue'
import { renderToString } from '@vue/server-renderer'
import { createPinia, setActivePinia } from 'pinia'
import ElementPlus, { ID_INJECTION_KEY, ZINDEX_INJECTION_KEY } from 'element-plus'
import { describe, expect, it } from 'vitest'

import LeftDock from '@/components/editor/shell/LeftDock.vue'
import { useEditingStore } from '@/stores/editing'

async function render(
  component: Component,
  props: Record<string, unknown>,
  seed?: (ctx: { pinia: ReturnType<typeof createPinia> }) => void,
): Promise<string> {
  const app = createSSRApp(defineComponent({ setup: () => () => h(component, props) }))
  const pinia = createPinia()
  app.use(pinia)
  app.use(ElementPlus)
  app.provide(ID_INJECTION_KEY, { prefix: 1, current: 0 })
  app.provide(ZINDEX_INJECTION_KEY, { current: 0 })
  setActivePinia(pinia)
  seed?.({ pinia })
  return renderToString(app)
}

const baseLeft = {
  category: 'assets',
  tab: 'assets',
  project: null,
  busy: false,
  uploading: false,
  uploadProgress: 0,
  selectedAssetId: null,
  linkAudio: true,
  disabled: false,
}

describe('LeftDock', () => {
  it('offers the three top categories with aria-selected', async () => {
    const html = await render(LeftDock, baseLeft)
    expect(html).toContain('aria-label="素材分类"')
    expect(html).toContain('role="tab"')
    expect(html).toContain('素材')
    expect(html).toContain('字幕')
    expect(html).toContain('转场')
    expect(html).toMatch(/aria-selected="true"[^>]*>\s*素材/)
  })

  it('keeps the asset sub tabs under the assets category', async () => {
    const html = await render(LeftDock, baseLeft)
    expect(html).toContain('素材池')
    expect(html).toContain('素材库')
    expect(html).toContain('分镜')
    expect(html).not.toContain('aria-label="转录"')
    expect(html).toContain('left-subtabs')
    expect(html).not.toContain('left-rail')
  })

  it('swaps to the subtitle panel when the subtitle category is active', async () => {
    const html = await render(LeftDock, { ...baseLeft, category: 'subtitle' })
    expect(html).toContain('subtitle-panel')
    expect(html).toContain('还没有字幕')
    expect(html).toContain('点击生成字幕，会识别当前时间线音频并写入字幕轨。')
    expect(html).toContain('生成字幕')
    expect(html).toContain('时间码只读；调整字幕时间请在时间线上拖动片段。')
    expect(html).not.toContain('去转录面板生成')
    expect(html).not.toContain('left-subtabs')
  })

  it('shows the transition catalog empty state when the catalog is not loaded', async () => {
    const html = await render(LeftDock, { ...baseLeft, category: 'transition' })
    expect(html).toContain('transition-panel')
    expect(html).toContain('转场目录还没加载')
  })

  it('explains why a transition cannot be applied without a selection', async () => {
    const html = await render(
      LeftDock,
      { ...baseLeft, category: 'transition' },
      () => {
        const store = useEditingStore()
        store.transitionCatalog = [
          {
            type: 'cross_dissolve',
            label: '叠化',
            track_types: ['video'],
            renderer: { kind: 'dissolve' },
            default_duration_ms: 400,
            min_duration_ms: 200,
            max_duration_ms: 1200,
            default_alignment: 'center',
            alignments: ['center', 'start', 'end'],
            params: [],
          },
        ]
      },
    )
    expect(html).toContain('叠化')
    expect(html).toContain('没有选中片段')
    expect(html).toContain('0.2s–1.2s')
  })
})
