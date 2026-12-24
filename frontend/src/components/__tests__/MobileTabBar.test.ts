import { createSSRApp, defineComponent, h, type Component } from 'vue'
import { renderToString } from '@vue/server-renderer'
import ElementPlus, { ID_INJECTION_KEY, ZINDEX_INJECTION_KEY } from 'element-plus'
import { createMemoryHistory, createRouter } from 'vue-router'
import { describe, expect, it } from 'vitest'

import MobileTabBar from '@/components/MobileTabBar.vue'

async function renderTabsAt(path: string): Promise<string> {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', name: 'home', component: { template: '<div>home</div>' } },
      { path: '/projects', name: 'projects', component: { template: '<div>projects</div>' } },
      { path: '/library', name: 'library', component: { template: '<div>library</div>' } },
      { path: '/settings', name: 'settings', component: { template: '<div>settings</div>' } },
    ],
  })
  await router.push(path)
  await router.isReady()
  const app = createSSRApp(
    defineComponent({
      setup: () => () => h(MobileTabBar as Component),
    }),
  )
  app.use(router)
  app.use(ElementPlus)
  app.provide(ID_INJECTION_KEY, { prefix: 1, current: 0 })
  app.provide(ZINDEX_INJECTION_KEY, { current: 0 })
  return renderToString(app)
}

describe('MobileTabBar', () => {
  it('includes the library entry and marks it active on /library', async () => {
    const html = await renderTabsAt('/library')
    expect(html).toContain('href="/library"')
    expect(html).toContain('素材库')
    expect(html).toContain('aria-current="page"')
  })
})
