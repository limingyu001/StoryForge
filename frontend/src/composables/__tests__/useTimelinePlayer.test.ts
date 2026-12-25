import { computed, createRenderer, nextTick, type App, type ComputedRef } from 'vue'
import { describe, expect, it } from 'vitest'

import { useTimelinePlayer } from '@/composables/useTimelinePlayer'

function createHeadlessApp(setup: () => void): { app: App; mount: () => void } {
  const renderer = createRenderer<Record<string, unknown>, Record<string, unknown>>({
    patchProp() {},
    insert() {},
    remove() {},
    createElement: () => ({}),
    createText: () => ({}),
    createComment: () => ({}),
    setText() {},
    setElementText() {},
    parentNode: () => null,
    nextSibling: () => null,
  })
  const app = renderer.createApp({
    setup() {
      setup()
      return () => null
    },
  })
  const root = {}
  return { app, mount: () => app.mount(root) }
}

describe('useTimelinePlayer setup ordering', () => {
  it('does not read frameScale before it is initialised during setup', async () => {
    let frameScale!: ComputedRef<number>
    let player!: ReturnType<typeof useTimelinePlayer>
    const { app, mount } = createHeadlessApp(() => {
      player = useTimelinePlayer({
        projectId: () => '',
        sequence: () => null,
        assetsById: () => ({}),
        playheadMs: () => 0,
        frameScale: () => frameScale.value,
        onPlayhead: () => undefined,
      })
      // Mirrors PreviewStage, where frameScale is declared after the player composable.
      frameScale = computed(() => 0.5)
    })

    expect(() => mount()).not.toThrow()
    await nextTick()
    expect(player.isPlaying.value).toBe(false)
    expect(player.durationMs()).toBe(0)
    app.unmount()
  })

  it('accepts mediaUrl/sourceVersion options without reading sourceVersion during setup', async () => {
    let sourceVersion!: ComputedRef<string>
    let player!: ReturnType<typeof useTimelinePlayer>
    const { app, mount } = createHeadlessApp(() => {
      player = useTimelinePlayer({
        projectId: () => 'project_1',
        sequence: () => null,
        assetsById: () => ({}),
        mediaUrl: () => '',
        playheadMs: () => 0,
        sourceVersion: () => sourceVersion.value,
        onPlayhead: () => undefined,
      })
      sourceVersion = computed(() => 'v1')
    })

    expect(() => mount()).not.toThrow()
    await nextTick()
    expect(player.isPlaying.value).toBe(false)
    expect(player.durationMs()).toBe(0)
    app.unmount()
  })
})
