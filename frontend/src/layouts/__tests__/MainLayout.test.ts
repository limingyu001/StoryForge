import { createSSRApp, defineComponent, h, type Component } from 'vue'
import { renderToString } from '@vue/server-renderer'
import { RouterView, createMemoryHistory, createRouter } from 'vue-router'
import ElementPlus, { ID_INJECTION_KEY, ZINDEX_INJECTION_KEY } from 'element-plus'
import { describe, expect, it } from 'vitest'

import MainLayout from '@/layouts/MainLayout.vue'

const PageStub = defineComponent({
  name: 'PageStub',
  setup: () => () => h('div', 'page'),
})

const routes = [
  {
    path: '/',
    component: MainLayout as Component,
    children: [
      { path: '', name: 'home', component: PageStub, meta: { sidebar: true } },
      { path: 'projects', name: 'projects', component: PageStub, meta: { sidebar: true } },
      { path: 'settings', name: 'settings', component: PageStub, meta: { sidebar: true } },
      { path: 'projects/:projectId', name: 'project-detail', component: PageStub },
      { path: 'projects/:projectId/editor', name: 'project-editor', component: PageStub },
    ],
  },
]

async function renderAt(path: string): Promise<string> {
  const router = createRouter({ history: createMemoryHistory(), routes })
  await router.push(path)
  await router.isReady()

  const app = createSSRApp(
    defineComponent({
      setup: () => () => h(RouterView),
    }),
  )
  app.use(router)
  app.use(ElementPlus)
  app.provide(ID_INJECTION_KEY, { prefix: 1, current: 0 })
  app.provide(ZINDEX_INJECTION_KEY, { current: 0 })
  return renderToString(app)
}

describe('MainLayout landscape navigation', () => {
  // SSR 没有 window.matchMedia，usePortrait 返回 false，等同于横屏/桌面布局。
  it.each(['/', '/projects', '/settings'])(
    'shows the left sidebar and bottom-left settings entry on sidebar route %s',
    async (path) => {
      const html = await renderAt(path)

      expect(html).toContain('href="/settings"')
      expect(html).toContain('settings-entry')
      expect(html).toContain('app-sidebar')
      expect(html).not.toContain('mobile-tabbar')
    },
  )

  it.each(['/projects/project_abc123def456', '/projects/project_abc123def456/editor'])(
    'hides the floating settings entry on non-sidebar route %s',
    async (path) => {
      const html = await renderAt(path)

      expect(html).not.toContain('href="/settings"')
      expect(html).not.toContain('settings-entry')
      expect(html).not.toContain('app-sidebar')
      expect(html).not.toContain('mobile-tabbar')
    },
  )

  it('keeps the active state on the settings route', async () => {
    const html = await renderAt('/settings')

    expect(html).toMatch(
      /<a(?=[^>]*class="[^"]*\bsettings-entry__button\b[^"]*\bis-active\b[^"]*")(?=[^>]*aria-current="page")(?=[^>]*aria-label="设置")[^>]*>/,
    )
  })
})
