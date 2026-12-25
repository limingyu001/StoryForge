import { createSSRApp, defineComponent, h } from 'vue'
import { renderToString } from '@vue/server-renderer'
import { createMemoryHistory, createRouter } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import ElementPlus, { ID_INJECTION_KEY, ZINDEX_INJECTION_KEY } from 'element-plus'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import ProjectDetailView from '@/views/ProjectDetailView.vue'
import { useProjectStore } from '@/stores/projects'
import type { Project } from '@/types/project'

const proxyMock = vi.hoisted(() => ({
  statuses: {} as Record<
    string,
    {
      media_id: string
      required: boolean
      status: string
      error: string | null
      revision: string | null
      progress: number | null
    }
  >,
}))

vi.mock('@/composables/useMediaProxyStatuses', async () => {
  const { computed, ref } = await vi.importActual<typeof import('vue')>('vue')
  const { getMediaContentUrl, getMediaPreviewUrl } =
    await vi.importActual<typeof import('@/api/projects')>('@/api/projects')
  return {
    useMediaProxyStatuses: () => {
      const statuses = computed(() => proxyMock.statuses)
      return {
        statuses,
        error: ref(''),
        loading: ref(false),
        hasLoaded: ref(true),
        statusFor: (mediaId: string) => proxyMock.statuses[mediaId] ?? null,
        previewUrlFor: (mediaId: string, assetType?: string) => {
          const status = proxyMock.statuses[mediaId]
          if (status && (status.status === 'direct' || status.status === 'ready')) {
            return getMediaPreviewUrl('project_1', mediaId, status.revision)
          }
          if (assetType && assetType !== 'video') {
            return getMediaContentUrl('project_1', mediaId)
          }
          return ''
        },
        retry: vi.fn(async () => undefined),
        refresh: vi.fn(async () => undefined),
        isRetrying: () => false,
      }
    },
    useMultiProjectProxyStatuses: () => ({
      statusFor: () => null,
      previewUrlFor: () => '',
      errorFor: () => '',
      retry: vi.fn(async () => undefined),
      refresh: vi.fn(async () => undefined),
    }),
  }
})

vi.mock('@/api/analysis', async () => {
  const actual = await vi.importActual<typeof import('@/api/analysis')>('@/api/analysis')
  return {
    ...actual,
    getProjectAnalysis: vi.fn(async () => []),
    getAnalysisOverall: vi.fn(),
  }
})

vi.mock('@/api/system', () => ({
  getHealth: vi.fn(async () => ({
    status: 'ok',
    service: 'test',
    version: '1',
    database: 'ok',
    storage: 'ok',
  })),
}))

const PROJECT: Project = {
  id: 'project_1',
  name: '测试项目',
  status: 'uploaded',
  orientation: 'landscape',
  agent_mode: null,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-02T00:00:00Z',
  media_files: [
    {
      id: 'm1',
      file_name: 'clip.mov',
      file_type: 'video',
      file_size: 1024,
      created_at: '2026-01-01T00:00:00Z',
    },
    {
      id: 'm2',
      file_name: 'cover.png',
      file_type: 'image',
      file_size: 2048,
      created_at: '2026-01-01T00:00:00Z',
    },
  ],
}

async function renderDetail(): Promise<string> {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/projects', name: 'projects', component: { template: '<div />' } },
      { path: '/projects/:projectId', name: 'project-detail', component: ProjectDetailView },
    ],
  })
  await router.push('/projects/project_1')
  await router.isReady()

  const app = createSSRApp(defineComponent({ setup: () => () => h(ProjectDetailView) }))
  const pinia = createPinia()
  app.use(pinia)
  app.use(router)
  app.use(ElementPlus)
  app.provide(ID_INJECTION_KEY, { prefix: 1, current: 0 })
  app.provide(ZINDEX_INJECTION_KEY, { current: 0 })
  setActivePinia(pinia)

  const store = useProjectStore()
  store.loadProject = (async () => {
    store.currentProject = PROJECT
    return PROJECT
  }) as typeof store.loadProject

  return await renderToString(app)
}

describe('ProjectDetailView preview proxy states', () => {
  beforeEach(() => {
    proxyMock.statuses = {}
  })

  it('feeds only the preview URL to the video element once direct/ready', async () => {
    proxyMock.statuses = {
      m1: {
        media_id: 'm1',
        required: false,
        status: 'direct',
        error: null,
        revision: 'rev-1',
        progress: null,
      },
    }
    const html = await renderDetail()
    expect(html).toContain('/api/projects/project_1/media/m1/content?preview=1&amp;v=rev-1')
    expect(html).not.toContain('正在检查预览状态')
  })

  it('shows a generating placeholder with progress and does not bind the HEVC source', async () => {
    proxyMock.statuses = {
      m1: {
        media_id: 'm1',
        required: true,
        status: 'generating',
        error: null,
        revision: null,
        progress: 42,
      },
    }
    const html = await renderDetail()
    expect(html).toContain('正在生成预览代理…')
    expect(html).toContain('已完成 42%')
    expect(html).not.toContain('/api/projects/project_1/media/m1/content')
  })

  it('shows the proxy error and a retry action on failure', async () => {
    proxyMock.statuses = {
      m1: {
        media_id: 'm1',
        required: true,
        status: 'failed',
        error: 'ffmpeg 转码失败',
        revision: null,
        progress: null,
      },
    }
    const html = await renderDetail()
    expect(html).toContain('ffmpeg 转码失败')
    expect(html).toContain('重试')
    expect(html).not.toContain('/api/projects/project_1/media/m1/content')
  })
})
