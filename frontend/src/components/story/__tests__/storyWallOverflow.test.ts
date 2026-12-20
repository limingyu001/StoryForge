import { createSSRApp, defineComponent, h } from 'vue'
import { renderToString } from '@vue/server-renderer'
import { createMemoryHistory, createRouter } from 'vue-router'
import { describe, expect, it } from 'vitest'

import StoryWallOverflow from '@/components/story/StoryWallOverflow.vue'

async function renderOverflow(hiddenCount: number): Promise<string> {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', name: 'home', component: { template: '<div>wall</div>' } },
      { path: '/projects', name: 'projects', component: { template: '<div>projects</div>' } },
    ],
  })
  await router.push('/')
  await router.isReady()

  const app = createSSRApp(
    defineComponent({
      setup: () => () => h(StoryWallOverflow, { hiddenCount }),
    }),
  )
  app.use(router)
  return renderToString(app)
}

describe('StoryWallOverflow', () => {
  it('shows how many projects are off the wall and links to all projects', async () => {
    const html = await renderOverflow(3)

    expect(html).toContain('剩余 3 个项目未显示')
    expect(html).toContain('href="/projects"')
    expect(html).toContain('aria-label="剩余 3 个项目未显示，前往我的项目"')
  })

  it('normalizes an invalid hidden count to a readable fallback', async () => {
    const html = await renderOverflow(Number.NaN)

    expect(html).toContain('剩余 1 个项目未显示')
    expect(html).not.toContain('NaN')
  })
})
