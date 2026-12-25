import { createSSRApp, defineComponent, h } from 'vue'
import { renderToString } from '@vue/server-renderer'
import ElementPlus, { ID_INJECTION_KEY, ZINDEX_INJECTION_KEY } from 'element-plus'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import AssetPool from '@/components/editor/AssetPool.vue'
import type { EditingAsset, EditingProject } from '@/types/editing'

const proxyMock = vi.hoisted(() => ({
  status: null as {
    media_id: string
    required: boolean
    status: string
    error: string | null
    revision: string | null
    progress: number | null
  } | null,
  error: '',
  hasLoaded: true,
}))

vi.mock('@/composables/useMediaProxyStatuses', async () => {
  const { computed, ref } = await vi.importActual<typeof import('vue')>('vue')
  return {
    useMediaProxyStatuses: () => ({
      statuses: computed(() =>
        proxyMock.status ? { [proxyMock.status.media_id]: proxyMock.status } : {},
      ),
      error: ref(proxyMock.error),
      loading: ref(false),
      hasLoaded: ref(proxyMock.hasLoaded),
      statusFor: (mediaId: string) =>
        proxyMock.status?.media_id === mediaId ? proxyMock.status : null,
      previewUrlFor: (mediaId: string, assetType?: string) => {
        if (proxyMock.status?.media_id === mediaId) {
          if (
            proxyMock.status.status === 'direct' ||
            proxyMock.status.status === 'ready'
          ) {
            return `/api/projects/project_1/media/${mediaId}/content?preview=1`
          }
          return ''
        }
        if (assetType && assetType !== 'video') {
          return `/api/projects/project_1/media/${mediaId}/content`
        }
        return ''
      },
      retry: vi.fn(async () => undefined),
      refresh: vi.fn(async () => undefined),
      isRetrying: () => false,
    }),
  }
})

vi.mock('@/utils/thumbnail', () => ({
  cachedThumbnail: () => null,
  loadThumbnail: vi.fn(async () => null),
}))

const VIDEO_ASSET: EditingAsset = {
  id: 'asset-1',
  type: 'video',
  name: 'clip.mov',
  media_id: 'm1',
  size_bytes: 1024,
  duration_ms: 5000,
  width: 1920,
  height: 1080,
  fps: 30,
  has_audio: true,
  availability: 'online',
  analysis_status: 'ready',
  tags: [],
  rating: null,
}

const PROJECT = {
  project_id: 'project_1',
  assets: [VIDEO_ASSET],
  warnings: [],
} as unknown as EditingProject

async function renderPool(): Promise<string> {
  const app = createSSRApp(
    defineComponent({
      setup: () => () =>
        h(AssetPool, {
          project: PROJECT,
          busy: false,
          uploading: false,
          uploadProgress: 0,
          selectedAssetId: null,
          linkAudio: true,
        }),
    }),
  )
  app.use(ElementPlus)
  app.provide(ID_INJECTION_KEY, { prefix: 1, current: 0 })
  app.provide(ZINDEX_INJECTION_KEY, { current: 0 })
  return renderToString(app)
}

describe('AssetPool preview proxy states', () => {
  beforeEach(() => {
    proxyMock.status = null
    proxyMock.error = ''
    proxyMock.hasLoaded = true
  })

  it('shows generating placeholder with progress instead of loading the source', async () => {
    proxyMock.status = {
      media_id: 'm1',
      required: true,
      status: 'generating',
      error: null,
      revision: null,
      progress: 35,
    }
    const html = await renderPool()
    expect(html).toContain('生成中 35%')
    expect(html).not.toContain('/api/projects/project_1/media/m1/content')
  })

  it('shows a failure marker and retry button when proxy generation fails', async () => {
    proxyMock.status = {
      media_id: 'm1',
      required: true,
      status: 'failed',
      error: 'transcode failed',
      revision: null,
      progress: null,
    }
    const html = await renderPool()
    expect(html).toContain('预览失败')
    expect(html).toContain('重试')
    expect(html).not.toContain('/api/projects/project_1/media/m1/content')
  })

  it('shows a retryable error when the status endpoint is unavailable', async () => {
    proxyMock.error = '无法连接后端服务'
    proxyMock.hasLoaded = false
    const html = await renderPool()
    expect(html).toContain('预览失败')
    expect(html).toContain('重试')
  })
})
