import { createSSRApp, defineComponent, h } from 'vue'
import { renderToString } from '@vue/server-renderer'
import { createPinia, setActivePinia } from 'pinia'
import ElementPlus, { ID_INJECTION_KEY, ZINDEX_INJECTION_KEY } from 'element-plus'
import { describe, expect, it } from 'vitest'

import AnalysisSearchPanel from '@/components/detail/AnalysisSearchPanel.vue'
import type { MediaFile } from '@/types/project'

const MEDIA_FILES: MediaFile[] = [
  {
    id: 'video-1',
    file_name: 'clip.mp4',
    file_type: 'video',
    file_size: 1024,
    created_at: '2026-01-01T00:00:00Z',
  },
  {
    id: 'image-1',
    file_name: 'cover.png',
    file_type: 'image',
    file_size: 512,
    created_at: '2026-01-01T00:00:00Z',
  },
]

async function renderPanel(props: { imageAnalysisEnabled?: boolean } = {}): Promise<string> {
  const app = createSSRApp(
    defineComponent({
      setup: () => () =>
        h(AnalysisSearchPanel, {
          projectId: 'project-1',
          mediaFiles: MEDIA_FILES,
          imageAnalysisEnabled: props.imageAnalysisEnabled,
        }),
    }),
  )
  const pinia = createPinia()
  app.use(pinia)
  app.use(ElementPlus)
  app.provide(ID_INJECTION_KEY, { prefix: 1, current: 0 })
  app.provide(ZINDEX_INJECTION_KEY, { current: 0 })
  setActivePinia(pinia)
  return renderToString(app)
}

describe('AnalysisSearchPanel image analysis switch', () => {
  it('keeps video-only copy by default', async () => {
    const html = await renderPanel()
    expect(html).toContain('全部视频')
    expect(html).not.toContain('全部素材')
    expect(html).not.toContain('仅视频')
    expect(html).not.toContain('视频和图片')
  })

  it('uses generalized copy and allows image media when enabled', async () => {
    const html = await renderPanel({ imageAnalysisEnabled: true })
    expect(html).toContain('全部素材')
    expect(html).toContain('仅视频')
    expect(html).toContain('视频和图片')
  })
})
