import { createSSRApp, defineComponent, h } from 'vue'
import { renderToString } from '@vue/server-renderer'
import { describe, expect, it } from 'vitest'

import StoryWallDebugPanel from '@/components/story/StoryWallDebugPanel.vue'
import {
  buildDebugPreviewSlots,
  clampDebugCount,
  useStoryWallDebug,
} from '@/components/story/useStoryWallDebug'
import type { Project } from '@/types/project'
import { getWallLayout, MAX_WALL_NOTES } from '@/utils/storyWallLayouts'

function project(id: string, patch: Partial<Project> = {}): Project {
  return {
    id,
    name: id,
    status: 'editing',
    orientation: 'landscape',
    agent_mode: null,
    created_at: '2026-12-20T10:00:00+08:00',
    updated_at: '2026-12-20T10:00:00+08:00',
    media_files: [],
    analysis: null,
    ...patch,
  }
}

function renderPanel(
  props: Partial<InstanceType<typeof StoryWallDebugPanel>['$props']> = {},
) {
  const app = createSSRApp(
    defineComponent({
      setup: () => () =>
        h(StoryWallDebugPanel, {
          enabled: false,
          selectedCount: 0,
          realCount: 2,
          maxNotes: MAX_WALL_NOTES,
          options: Array.from({ length: MAX_WALL_NOTES + 1 }, (_, index) => index),
          ...props,
        }),
    }),
  )
  return renderToString(app)
}

describe('story wall debug preview state', () => {
  it('exposes every layout count from 0 through the dynamic maximum', () => {
    const controller = useStoryWallDebug([], MAX_WALL_NOTES)

    expect(controller.options.value).toEqual(
      Array.from({ length: MAX_WALL_NOTES + 1 }, (_, index) => index),
    )
    expect(controller.count.value).toBe(0)
    expect(controller.enabled.value).toBe(false)
    expect(controller.realCount.value).toBe(0)

    controller.select(0)
    expect(controller.enabled.value).toBe(true)
    expect(controller.count.value).toBe(0)
    expect(controller.slots.value).toEqual([])
  })

  it('can preview zero projects while real projects exist, without touching the source', () => {
    const source = [project('p1'), project('p2')]
    const snapshot = source.map((item) => item.id)
    const controller = useStoryWallDebug(source, MAX_WALL_NOTES)

    controller.select(0)

    expect(controller.enabled.value).toBe(true)
    expect(controller.count.value).toBe(0)
    expect(controller.slots.value).toEqual([])
    expect(source.map((item) => item.id)).toEqual(snapshot)
  })

  it('cycles real projects to fill a larger debug preview and exits back to the real count', () => {
    const first = project('p1')
    const second = project('p2')
    const source = [first, second]
    const controller = useStoryWallDebug(source, MAX_WALL_NOTES)

    controller.select(5)

    expect(controller.count.value).toBe(5)
    expect(controller.slots.value).toHaveLength(5)
    expect(controller.slots.value.map((slot) => slot.project?.id)).toEqual([
      'p1',
      'p2',
      'p1',
      'p2',
      'p1',
    ])
    expect(controller.slots.value[2]?.project).not.toBe(first)
    expect(controller.slots.value[2]?.project?.name).toBe('p1')
    expect(source).toEqual([first, second])

    controller.exit()
    expect(controller.enabled.value).toBe(false)
    expect(controller.count.value).toBe(2)
    expect(controller.slots.value.map((slot) => slot.project?.id)).toEqual(['p1', 'p2'])
  })

  it('uses explicit debug placeholder slots when there are no real projects', () => {
    const controller = useStoryWallDebug([], MAX_WALL_NOTES)

    controller.select(3)

    expect(controller.count.value).toBe(3)
    expect(controller.slots.value).toEqual([
      { key: 'debug-empty-0', project: null },
      { key: 'debug-empty-1', project: null },
      { key: 'debug-empty-2', project: null },
    ])
  })

  it('clamps negative, fractional and oversized debug counts to the enumerated range', () => {
    expect(clampDebugCount(-2, MAX_WALL_NOTES)).toBe(0)
    expect(clampDebugCount(2.9, MAX_WALL_NOTES)).toBe(2)
    expect(clampDebugCount(MAX_WALL_NOTES + 10, MAX_WALL_NOTES)).toBe(MAX_WALL_NOTES)

    const controller = useStoryWallDebug([project('p1')], MAX_WALL_NOTES)
    controller.select(MAX_WALL_NOTES + 10)
    expect(controller.count.value).toBe(MAX_WALL_NOTES)
    expect(controller.slots.value).toHaveLength(MAX_WALL_NOTES)
  })

  it('builds preview slots independently and leaves the store array untouched', () => {
    const source = [project('p1'), project('p2')]
    const slots = buildDebugPreviewSlots(source, 4)

    expect(slots.map((slot) => slot.project?.id)).toEqual(['p1', 'p2', 'p1', 'p2'])
    expect(slots[2]?.project).not.toBe(source[0])
    expect(source).toHaveLength(2)
  })

  it('maps the zero-project debug selection to the zero-project layout', () => {
    const controller = useStoryWallDebug([project('p1')], MAX_WALL_NOTES)
    controller.select(0)

    expect(controller.count.value).toBe(0)
    expect(getWallLayout(controller.count.value, 'wide').shown).toBe(0)
    expect(controller.slots.value).toEqual([])
  })
})

describe('StoryWallDebugPanel', () => {
  it('renders a labelled toggle and an accessible, collapsed-by-default panel', async () => {
    const html = await renderPanel({
      enabled: true,
      selectedCount: 8,
      realCount: 2,
      maxNotes: MAX_WALL_NOTES,
    })

    expect(html).toContain('aria-label="故事墙调试正在预览 8 个项目，打开面板"')
    expect(html).toContain('aria-expanded="false"')
    expect(html).toContain('aria-controls="wall-debug-panel-')
    expect(html).toContain('role="region"')
    expect(html).toContain('aria-label="故事墙调试面板"')
    expect(html).toContain('aria-label="预览 8 个项目"')
    expect(html).toContain('aria-label="关闭调试并回到真实项目数量（2 个）"')
    expect(html).toContain('正在预览')
    expect(html).toContain('不会修改真实项目数据')
  })

  it('explains empty-real-project placeholders and renders the range label', async () => {
    const html = await renderPanel({
      enabled: false,
      realCount: 0,
      maxNotes: MAX_WALL_NOTES,
    })

    expect(html).toContain(`0–${MAX_WALL_NOTES}`)
    expect(html).toContain('当前没有真实项目')
    expect(html).toContain('aria-label="预览 0 个项目（零项目版式）"')
  })
})

describe('HomeView debug wiring', () => {
  it('routes 0..MAX_WALL_NOTES through the lookup for both shapes', () => {
    for (let count = 0; count <= MAX_WALL_NOTES; count += 1) {
      const wide = getWallLayout(count, 'wide')
      const tall = getWallLayout(count, 'tall')
      expect(wide.shown).toBe(Math.min(count, wide.layout.slots.length))
      expect(tall.shown).toBe(Math.min(count, tall.layout.slots.length))
      if (count === MAX_WALL_NOTES) {
        expect(wide.layout.slots).toHaveLength(MAX_WALL_NOTES)
        expect(tall.layout.slots).toHaveLength(MAX_WALL_NOTES)
      }
    }
  })
})