import { createSSRApp, defineComponent, h, type Component } from 'vue'
import { renderToString } from '@vue/server-renderer'
import { createMemoryHistory, createRouter } from 'vue-router'
import ElementPlus, { ID_INJECTION_KEY, ZINDEX_INJECTION_KEY } from 'element-plus'
import { describe, expect, it } from 'vitest'

import SettingsEntry from '@/components/SettingsEntry.vue'

const routes = [
  { path: '/', name: 'home', component: { template: '<div>home</div>' } },
  { path: '/projects', name: 'projects', component: { template: '<div>projects</div>' } },
  { path: '/settings', name: 'settings', component: { template: '<div>settings</div>' } },
]

async function createTestRouter(path: string) {
  const router = createRouter({ history: createMemoryHistory(), routes })
  await router.push(path)
  await router.isReady()
  return router
}

async function renderAt(
  path: string,
  props: Record<string, unknown> = {},
  options: { withElementPlus?: boolean } = {},
): Promise<string> {
  const router = await createTestRouter(path)
  const app = createSSRApp(
    defineComponent({
      setup: () => () => h(SettingsEntry as Component, props),
    }),
  )
  app.use(router)
  if (options.withElementPlus !== false) {
    app.use(ElementPlus)
    app.provide(ID_INJECTION_KEY, { prefix: 1, current: 0 })
    app.provide(ZINDEX_INJECTION_KEY, { current: 0 })
  }
  return renderToString(app)
}

function renderWithTooltipStub(path: string, props: Record<string, unknown> = {}) {
  const TooltipStub = defineComponent({
    name: 'ElTooltip',
    props: {
      content: String,
      effect: String,
      placement: String,
      popperClass: String,
      showAfter: Number,
      trigger: [String, Array],
    },
    setup(stubProps, { slots }) {
      return () =>
        h(
          'div',
          {
            'data-tooltip': stubProps.content,
            'data-effect': stubProps.effect,
            'data-placement': stubProps.placement,
            'data-popper-class': stubProps.popperClass,
            'data-show-after': String(stubProps.showAfter),
            'data-trigger': Array.isArray(stubProps.trigger)
              ? stubProps.trigger.join(',')
              : stubProps.trigger,
          },
          slots.default?.(),
        )
    },
  })

  return createTestRouter(path).then((router) => {
    const app = createSSRApp(
      defineComponent({
        setup: () => () => h(SettingsEntry as Component, props),
      }),
    )
    app.use(router)
    app.component('ElTooltip', TooltipStub)
    return renderToString(app)
  })
}

describe('SettingsEntry', () => {
  it('renders a custom hand-drawn gear svg inside a /settings link', async () => {
    const html = await renderAt('/')

    expect(html).toMatch(
      /<a(?=[^>]*href="\/settings")(?=[^>]*aria-label="设置")[^>]*>/,
    )
    expect(html).toMatch(
      /<svg[^>]*class="settings-gear[^"]*"[^>]*viewbox="0 0 32 32"/i,
    )
    expect(html).toContain('aria-hidden="true"')
    expect(html).toContain('focusable="false"')
    expect(html).toContain('stroke="currentColor"')
    expect(html).toContain('stroke-width="1.9"')
    // 外轮廓与中心圆孔分开画
    expect(html).toContain('d="M13.2 7.3')
    expect(html).toContain('d="M16.1 12.7')
    // 自定义 SVG，不借用 Element Plus 图标组件
    expect(html).not.toContain('el-icon')
  })

  it('marks the entry as current on the settings route', async () => {
    const html = await renderAt('/settings')

    expect(html).toMatch(
      /<a(?=[^>]*class="[^"]*\bsettings-entry__button\b[^"]*\bis-active\b[^"]*")(?=[^>]*aria-current="page")(?=[^>]*aria-label="设置")[^>]*>/,
    )
  })

  it('keeps the entry inactive outside the settings route', async () => {
    const html = await renderAt('/projects')

    expect(html).toContain('href="/settings"')
    expect(html).not.toContain('is-active')
    expect(html).not.toContain('aria-current')
  })

  it('wires the 设置 tooltip with paper-ink popper styling', async () => {
    const html = await renderWithTooltipStub('/')

    expect(html).toContain('data-tooltip="设置"')
    expect(html).toContain('data-effect="light"')
    expect(html).toContain('data-placement="top-start"')
    expect(html).toContain('data-popper-class="settings-entry-tooltip"')
    expect(html).toContain('data-show-after="180"')
    expect(html).toContain('data-trigger="hover,focus"')
  })
})
