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

describe('useTimelinePlayer image clips', () => {
  it('marks an image clip slot ready without loading it into a video element', async () => {
    const playhead = { value: 0 }
    const imageUrl = '/api/projects/project_1/media/media_img/content?preview=1'
    const sequence = {
      id: 'seq_1',
      transitions: [],
      tracks: [
        {
          id: 'trk_video',
          type: 'video',
          index: 0,
          state: { hidden: false, muted: false, solo: false },
          items: [
            {
              id: 'itm_img',
              kind: 'clip',
              enabled: true,
              timeline_start_ms: 0,
              timeline_end_ms: 2000,
              duration_ms: 2000,
              speed: 1,
              speed_curve: null,
              effects: [],
              transform: {
                x: 0,
                y: 0,
                scale: 1,
                rotation: 0,
                opacity: 1,
                keyframes: {},
              },
              blend_mode: 'normal',
              source: {
                asset_id: 'ast_img',
                media_id: 'media_img',
                in_ms: 0,
                out_ms: 2000,
              },
            },
          ],
        },
      ],
    }
    const assets = {
      ast_img: {
        id: 'ast_img',
        type: 'image',
        name: 'pic.jpg',
        media_id: 'media_img',
        duration_ms: 2000,
        availability: 'online',
      },
    }
    let player!: ReturnType<typeof useTimelinePlayer>
    const { app, mount } = createHeadlessApp(() => {
      player = useTimelinePlayer({
        projectId: () => 'project_1',
        sequence: () => sequence as never,
        assetsById: () => assets as never,
        mediaUrl: () => imageUrl,
        playheadMs: () => playhead.value,
        onPlayhead: () => undefined,
      })
    })

    mount()
    await nextTick()
    await nextTick()

    expect(player.loadingFrame.value).toBe(false)
    expect(player.videoSlots[0].visible).toBe(true)
    expect(player.videoSlots[0].src).toBe(imageUrl)
    expect(player.videoSlots[0].ready).toBe(true)
    expect(player.activeVideoItem()?.id).toBe('itm_img')
    app.unmount()
  })
})

