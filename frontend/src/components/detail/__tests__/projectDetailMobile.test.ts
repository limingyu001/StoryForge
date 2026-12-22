import { createSSRApp, defineComponent, h } from 'vue'
import { renderToString } from '@vue/server-renderer'
import { createMemoryHistory, createRouter } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import ElementPlus, { ID_INJECTION_KEY, ZINDEX_INJECTION_KEY } from 'element-plus'
import { describe, expect, it, vi } from 'vitest'

import ProjectDetailView from '@/views/ProjectDetailView.vue'
import { useProjectStore } from '@/stores/projects'
import type { Project } from '@/types/project'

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
      file_name: 'clip.mp4',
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

async function render(portrait: boolean): Promise<string> {
  if (portrait) {
    ;(globalThis as unknown as { window: unknown }).window = {
      matchMedia: () => ({
        matches: true,
        addEventListener: () => undefined,
        removeEventListener: () => undefined,
      }),
      history: { length: 1 },
    }
  }
  try {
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
  } finally {
    if (portrait) delete (globalThis as unknown as { window?: unknown }).window
  }
}

describe('ProjectDetailView portrait layout', () => {
  it('renders the mobile shell and no desktop studio shell', async () => {
    const html = await render(true)
    expect(html).toContain('detail-mobile')
    expect(html).toContain('m-topbar')
    expect(html).toContain('进入剪辑工作台')
    expect(html).toContain('概览')
    expect(html).not.toContain('studio-shell')
    expect(html).not.toContain('project-bar')
  })

  it('mounts every mobile tab panel exactly once', async () => {
    const html = await render(true)
    // 概览
    expect(html).toContain('项目档案')
    expect(html).toContain('剪辑流程')
    expect(html).toContain('素材文件')
    // 分析
    expect(html).toContain('内容分析')
    // 素材卡 / 搜索 复用现有面板，只能有一套实例
    // （每个面板内部只出现 2 次：aria-labelledby + id，两套实例会变成 4 次）
    expect(html.match(/asset-cards-heading/g)?.length).toBe(2)
    expect(html.match(/search-heading/g)?.length).toBe(2)
    // 分段页签
    expect(html.match(/role="tab"/g)?.length).toBe(4)
    expect(html).toContain('m-tabs')
  })

  it('keeps the desktop studio shell in landscape', async () => {
    const html = await render(false)
    expect(html).toContain('studio-grid')
    expect(html).toContain('project-bar')
    expect(html).not.toContain('detail-mobile')
    expect(html.match(/asset-cards-heading/g)?.length).toBe(2)
    expect(html.match(/search-heading/g)?.length).toBe(2)
  })
})
