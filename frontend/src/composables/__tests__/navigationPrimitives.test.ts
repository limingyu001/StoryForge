import { createSSRApp, defineComponent, h } from 'vue'
import { renderToString } from '@vue/server-renderer'
import ElementPlus, { ID_INJECTION_KEY, ZINDEX_INJECTION_KEY } from 'element-plus'
import { createMemoryHistory, createRouter } from 'vue-router'
import { describe, expect, it } from 'vitest'

import { PORTRAIT_MEDIA_QUERY, usePortrait } from '@/composables/usePortrait'
import MobileTabBar from '@/components/MobileTabBar.vue'
import BackButton from '@/components/BackButton.vue'

async function createTestRouter(path: string, extraRoutes: Parameters<typeof createRouter>[0]['routes'] = []) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', name: 'home', component: { template: '<div>home</div>' } },
      { path: '/projects', name: 'projects', component: { template: '<div>projects</div>' } },
      { path: '/settings', name: 'settings', component: { template: '<div>settings</div>' } },
      ...extraRoutes,
    ],
  })
  await router.push(path)
  await router.isReady()
  return router
}

async function renderAt(component: object, props: Record<string, unknown>, path = '/') {
  const router = await createTestRouter(path)
  const app = createSSRApp(defineComponent({ setup: () => () => h(component, props) }))
  app.use(router)
  app.use(ElementPlus)
  app.provide(ID_INJECTION_KEY, { prefix: 1, current: 0 })
  app.provide(ZINDEX_INJECTION_KEY, { current: 0 })
  return renderToString(app)
}

describe('usePortrait', () => {
  it('queries the shared portrait media query and returns false without matchMedia', async () => {
    expect(PORTRAIT_MEDIA_QUERY).toBe('(max-width: 1023px) and (orientation: portrait)')
    const html = await renderAt(
      defineComponent({
        setup() {
          const { isPortrait } = usePortrait()
          return () => h('span', isPortrait.value ? 'portrait' : 'landscape')
        },
      }),
      {},
    )
    expect(html).toContain('landscape')
  })
})

describe('MobileTabBar', () => {
  it('renders home, projects and settings entries', async () => {
    const html = await renderAt(MobileTabBar, {})
    expect(html).toContain('mobile-tabbar')
    expect(html).toContain('href="/"')
    expect(html).toContain('href="/projects"')
    expect(html).toContain('href="/settings"')
    expect(html).toContain('首页')
    expect(html).toContain('我的项目')
    expect(html).toContain('设置')
  })

  it('marks the active tab for each main route', async () => {
    const onProjects = await renderAt(MobileTabBar, {}, '/projects')
    expect(onProjects).toMatch(
      /<a(?=[^>]*class="[^"]*mobile-tabbar__item[^"]*is-active[^"]*")(?=[^>]*aria-current="page")(?=[^>]*href="\/projects")[^>]*>/,
    )
    const onSettings = await renderAt(MobileTabBar, {}, '/settings')
    expect(onSettings).toMatch(
      /<a(?=[^>]*class="[^"]*mobile-tabbar__item[^"]*is-active[^"]*")(?=[^>]*aria-current="page")(?=[^>]*href="\/settings")[^>]*>/,
    )
    const onHome = await renderAt(MobileTabBar, {}, '/')
    expect(onHome).toMatch(
      /<a(?=[^>]*class="[^"]*mobile-tabbar__item[^"]*is-active[^"]*")(?=[^>]*aria-current="page")(?=[^>]*href="\/")[^>]*>/,
    )
  })
})

describe('BackButton', () => {
  it('renders a router link when given a destination', async () => {
    const html = await renderAt(BackButton, { to: '/projects', label: '我的项目' })
    expect(html).toMatch(/<a(?=[^>]*class="[^"]*back-button[^"]*")(?=[^>]*href="\/projects")[^>]*>/)
    expect(html).toContain('我的项目')
    expect(html).toContain('back-button__icon')
    expect(html).toContain('<svg')
  })

  it('renders a compact icon-only button without a label', async () => {
    const html = await renderAt(BackButton, { compact: true, label: '返回' })
    expect(html).toContain('<button')
    expect(html).toContain('back-button--compact')
    expect(html).toContain('aria-label="返回"')
    expect(html).not.toContain('back-button__label')
  })
})
