import { createSSRApp, defineComponent, h } from 'vue'
import { renderToString } from '@vue/server-renderer'
import ElementPlus, { ID_INJECTION_KEY, ZINDEX_INJECTION_KEY } from 'element-plus'
import { describe, expect, it } from 'vitest'

import LibraryAssetCard from '@/components/library/LibraryAssetCard.vue'
import type { LibraryAssetCard as LibraryAssetCardType } from '@/types/assetLibrary'

function makeItem(overrides: Partial<LibraryAssetCardType> = {}): LibraryAssetCardType {
  return {
    id: 'bgm_warm',
    type: 'bgm',
    kind: 'file',
    name: 'Warm Wedding',
    description: '温暖的婚礼开场背景音乐',
    tags: ['婚礼', '温暖'],
    format: 'mp3',
    size: 1024,
    duration_ms: 90000,
    structured: { genre: 'folk', bpm: 96, mood: 'warm', duration_ms: 90000 },
    license: 'CC-BY',
    attribution: 'Test Author',
    recall_reason: '关键词命中：婚礼',
    imported: false,
    installed: false,
    preview_url: '/api/asset-library/assets/bgm_warm/content',
    content_url: '/api/asset-library/assets/bgm_warm/content',
    ...overrides,
  }
}

async function renderCard(item: LibraryAssetCardType, projectId: string | null = 'project_1'): Promise<string> {
  const app = createSSRApp(
    defineComponent({
      setup: () => () => h(LibraryAssetCard, { item, projectId, importing: false }),
    }),
  )
  app.use(ElementPlus)
  app.provide(ID_INJECTION_KEY, { prefix: 1, current: 0 })
  app.provide(ZINDEX_INJECTION_KEY, { current: 0 })
  return renderToString(app)
}

describe('LibraryAssetCard (SSR)', () => {
  it('renders facts, license, recall reason and a click-to-load audio control', async () => {
    const html = await renderCard(makeItem())
    expect(html).toContain('Warm Wedding')
    expect(html).toContain('风格')
    expect(html).toContain('folk')
    expect(html).toContain('BPM')
    expect(html).toContain('96')
    expect(html).toContain('情绪')
    expect(html).toContain('warm')
    expect(html).toContain('01:30')
    expect(html).toContain('授权：CC-BY')
    expect(html).toContain('Test Author')
    expect(html).toContain('召回：关键词命中：婚礼')
    expect(html).toContain('试听')
    // Audio element is not rendered before the user clicks 试听.
    expect(html).not.toContain('<audio')
  })

  it('marks imported items and disables import when no project is open', async () => {
    const imported = await renderCard(makeItem({ imported: true }), 'project_1')
    expect(imported).toContain('已导入')
    expect(imported).toContain('is-imported')

    const noProject = await renderCard(makeItem({ type: 'filters', format: null, installed: false }), null)
    expect(noProject).toContain('未打开项目')
    expect(noProject).toContain('disabled')
  })
})
