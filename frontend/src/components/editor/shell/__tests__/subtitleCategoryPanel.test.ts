import { createSSRApp, defineComponent, h } from 'vue'
import { renderToString } from '@vue/server-renderer'
import { createPinia, setActivePinia } from 'pinia'
import ElementPlus, { ID_INJECTION_KEY, ZINDEX_INJECTION_KEY } from 'element-plus'
import { describe, expect, it } from 'vitest'

import SubtitleCategoryPanel from '@/components/editor/shell/SubtitleCategoryPanel.vue'
import { useEditingStore } from '@/stores/editing'
import type { EditingProject, EditingTextItem, EditingTrack } from '@/types/editing'

async function render(
  props: Record<string, unknown> = {},
  seed?: (ctx: { pinia: ReturnType<typeof createPinia> }) => void,
): Promise<string> {
  const app = createSSRApp(
    defineComponent({
      setup: () => () => h(SubtitleCategoryPanel, props),
    }),
  )
  const pinia = createPinia()
  app.use(pinia)
  app.use(ElementPlus)
  app.provide(ID_INJECTION_KEY, { prefix: 1, current: 0 })
  app.provide(ZINDEX_INJECTION_KEY, { current: 0 })
  setActivePinia(pinia)
  seed?.({ pinia })
  return renderToString(app)
}

function subtitleItem(
  id: string,
  start: number,
  end: number,
  content: string,
): EditingTextItem {
  return {
    id,
    kind: 'text',
    enabled: true,
    timeline_start_ms: start,
    timeline_end_ms: end,
    duration_ms: end - start,
    text: { content, role: 'subtitle', style_id: null, text_style: null },
  } as unknown as EditingTextItem
}

function subtitleTrack(items: EditingTextItem[]): EditingTrack {
  return {
    id: 'st1',
    type: 'subtitle',
    name: 'S1',
    index: 0,
    state: { locked: false, muted: false, solo: false, hidden: false },
    items,
  } as unknown as EditingTrack
}

function seedProject(tracks: EditingTrack[]): void {
  const store = useEditingStore()
  store.project = {
    schema_version: '1',
    project_id: 'p1',
    project_name: '测试工程',
    revision: 3,
    recovered_from: null,
    settings: { default_text_style_id: null },
    assets: [],
    fonts: [],
    sequences: [
      {
        id: 'seq1',
        name: '主序列',
        revision: 5,
        duration_ms: 6000,
        tracks,
      },
    ],
    storyboards: [],
    text_styles: [],
    transcripts: [],
    warnings: [],
  } as unknown as EditingProject
}

describe('SubtitleCategoryPanel', () => {
  it('shows the generate empty state with read-only timecode hint', async () => {
    const html = await render()
    expect(html).toContain('subtitle-panel')
    expect(html).toContain('还没有字幕')
    expect(html).toContain('点击生成字幕，会识别当前时间线音频并写入字幕轨。')
    expect(html).toContain('生成字幕')
    expect(html).toContain('导出 SRT')
    expect(html).toContain('时间码只读；调整字幕时间请在时间线上拖动片段。')
    expect(html).not.toContain('去转录面板生成')
  })

  it('lists timeline subtitle items with read-only timecode and editable text', async () => {
    const html = await render({}, () => {
      seedProject([
        subtitleTrack([
          subtitleItem('s2', 4000, 6000, '第二句'),
          subtitleItem('s1', 1000, 2500, '第一句'),
        ]),
      ])
    })
    expect(html).toContain('2 条')
    expect(html).toContain('重新生成')
    expect(html).toContain('第一句')
    expect(html).toContain('第二句')
    expect(html).toContain('00:01')
    expect(html).toContain('00:04')
    expect(html).toContain('subtitle-panel__time')
    expect(html).toContain('type="button"')
    // 时间码必须是只读按钮，不允许出现时间输入控件
    expect(html).not.toContain('type="time"')
    expect(html).not.toContain('subtitle-panel__time"><input')
    // 按时间线顺序排列
    expect(html.indexOf('第一句')).toBeLessThan(html.indexOf('第二句'))
  })
})
