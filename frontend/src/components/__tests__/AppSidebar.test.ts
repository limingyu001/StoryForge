import { createSSRApp, defineComponent, h, type Component } from 'vue'
import { renderToString } from '@vue/server-renderer'
import { createMemoryHistory, createRouter } from 'vue-router'
import { describe, expect, it } from 'vitest'

import AppSidebar from '@/components/AppSidebar.vue'

async function renderSidebar(): Promise<string> {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', name: 'home', component: { template: '<div>home</div>' } },
      { path: '/projects', name: 'projects', component: { template: '<div>projects</div>' } },
      { path: '/library', name: 'library', component: { template: '<div>library</div>' } },
      { path: '/settings', name: 'settings', component: { template: '<div>settings</div>' } },
    ],
  })
  await router.push('/')
  await router.isReady()

  const app = createSSRApp(
    defineComponent({
      setup: () => () => h(AppSidebar as Component),
    }),
  )
  app.use(router)
  return renderToString(app)
}

describe('AppSidebar', () => {
  it('no longer lists a 设置 text item because the entry lives at the bottom-left corner', async () => {
    const html = await renderSidebar()

    expect(html).toContain('首页')
    expect(html).toContain('我的项目')
    expect(html).toContain('素材库')
    expect(html).toContain('href="/library"')
    expect(html).toContain('回收站')
    expect(html).not.toContain('href="/settings"')
    expect(html).not.toContain('设置')
  })
})
