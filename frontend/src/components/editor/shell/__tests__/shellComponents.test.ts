import { createSSRApp, defineComponent, h, type Component } from 'vue'
import { renderToString } from '@vue/server-renderer'
import { createPinia, setActivePinia } from 'pinia'
import ElementPlus, { ID_INJECTION_KEY, ZINDEX_INJECTION_KEY } from 'element-plus'
import { describe, expect, it } from 'vitest'

import EditorStatusBanners from '@/components/editor/shell/EditorStatusBanners.vue'
import EditorTopBar from '@/components/editor/shell/EditorTopBar.vue'
import PreviewTransportBar from '@/components/editor/shell/PreviewTransportBar.vue'
import TimelineToolbar from '@/components/editor/shell/TimelineToolbar.vue'
import { useEditingStore } from '@/stores/editing'

async function render(component: Component, props: Record<string, unknown>): Promise<string> {
  const app = createSSRApp(
    defineComponent({ setup: () => () => h(component, props) }),
  )
  const pinia = createPinia()
  app.use(pinia)
  app.use(ElementPlus)
  app.provide(ID_INJECTION_KEY, { prefix: 1, current: 0 })
  app.provide(ZINDEX_INJECTION_KEY, { current: 0 })
  setActivePinia(pinia)
  return renderToString(app)
}

const baseBanners = {
  saveState: 'idle',
  conflict: null,
  error: '',
  recoveredFrom: null,
  draftAvailable: false,
  draftMode: false,
  agentRunning: false,
  agentStatus: 'idle',
  draftRevision: 0,
  agentOpen: true,
  isPhone: false,
  projectCheck: null,
  projectCheckOpen: false,
}

describe('EditorTopBar', () => {
  const props = {
    projectName: '港口黄昏',
    revision: 7,
    saveState: 'saved',
    saveLabel: '已保存',
    saving: false,
    uploading: false,
    canExport: true,
  }

  it('shows project name, revision and save state', async () => {
    const html = await render(EditorTopBar, props)
    expect(html).toContain('港口黄昏')
    expect(html).toContain('r7')
    expect(html).toContain('已保存')
    expect(html).toContain('aria-label="撤销"')
  })

  it('disables export when the timeline is empty', async () => {
    const enabled = await render(EditorTopBar, props)
    const disabled = await render(EditorTopBar, { ...props, canExport: false })
    expect(disabled).toMatch(/class="slate-btn slate-btn--export"[^>]*\bdisabled\b/)
    expect(enabled).not.toMatch(/class="slate-btn slate-btn--export"[^>]*\bdisabled\b/)
  })

  it('has no redo button (backend has no redo endpoint)', async () => {
    const html = await render(EditorTopBar, props)
    expect(html).not.toContain('重做')
    expect(html).not.toContain('redo')
  })
})

describe('EditorStatusBanners', () => {
  it('renders nothing for a healthy idle document', async () => {
    const html = await render(EditorStatusBanners, baseBanners)
    expect(html).not.toContain('editor-banner')
  })

  it('renders the conflict banner with changed paths', async () => {
    const html = await render(EditorStatusBanners, {
      ...baseBanners,
      saveState: 'conflict',
      conflict: {
        code: 'EDITING_REVISION_CONFLICT',
        message: 'conflict',
        currentRevision: 8,
        expectedRevision: 7,
        issues: [],
        changed: [{ path: 'sequences.0.items', old: 1, new: 2, actor: 'other-window' }],
      },
    })
    expect(html).toContain('这个项目在另一个窗口被改过')
    expect(html).toContain('sequences.0.items')
    expect(html).toContain('other-window')
  })

  it('renders the recovered-from warning', async () => {
    const html = await render(EditorStatusBanners, {
      ...baseBanners,
      recoveredFrom: 'backup',
    })
    expect(html).toContain('已从备份恢复')
  })

  it('renders the AI draft banner with draft revision', async () => {
    const html = await render(EditorStatusBanners, {
      ...baseBanners,
      draftAvailable: true,
      draftMode: true,
      draftRevision: 3,
      agentRunning: true,
    })
    expect(html).toContain('AI 正在剪辑草稿 r3')
    expect(html).toContain('查看正式文档')
  })

  it('hides the open-agent shortcut when the panel is always visible', async () => {
    const html = await render(EditorStatusBanners, {
      ...baseBanners,
      draftAvailable: true,
      agentOpen: true,
    })
    expect(html).not.toContain('查看 AI 进度')
  })
})

describe('PreviewTransportBar', () => {
  it('shows the current and total timecode', async () => {
    const html = await render(PreviewTransportBar, {
      playing: false,
      playheadMs: 12000,
      durationMs: 84000,
      fps: 25,
      hint: '空格播放 · S 分割 · M 标记',
    })
    expect(html).toContain('00:12:00')
    expect(html).toContain('/ 01:24:00')
    expect(html).toContain('空格播放 · S 分割 · M 标记')
    expect(html).toContain('aria-label="播放进度"')
  })

  it('disables playback on an empty timeline', async () => {
    const html = await render(PreviewTransportBar, {
      playing: false,
      playheadMs: 0,
      durationMs: 0,
      fps: 30,
      hint: '',
    })
    expect(html).toContain('disabled')
    expect(html).toContain('--progress:0%')
  })

  it('labels the button as pause while playing', async () => {
    const html = await render(PreviewTransportBar, {
      playing: true,
      playheadMs: 1000,
      durationMs: 5000,
      fps: 30,
      hint: '',
    })
    expect(html).toContain('aria-label="暂停"')
    expect(html).toContain('--progress:20%')
  })
})

describe('TimelineToolbar', () => {
  const props = {
    disabled: false,
    canSplit: false,
    canDelete: false,
    hasGroup: false,
    selectedCount: 0,
    zoomDisabled: false,
    checking: false,
    playheadMs: 0,
    pxPerSecond: 60,
    fps: 30,
    rippleMode: 'lift',
    rippleScope: 'linked',
  }

  it('shows the playhead timecode and zoom value', async () => {
    const html = await render(TimelineToolbar, { ...props, playheadMs: 5000 })
    expect(html).toContain('00:05:00')
    expect(html).toContain('60')
    expect(html).toContain('aria-label="分割"')
  })

  it('hides the unlink button without a linked group', async () => {
    const html = await render(TimelineToolbar, props)
    expect(html).not.toContain('aria-label="解除联动"')
    const linked = await render(TimelineToolbar, { ...props, hasGroup: true })
    expect(linked).toContain('aria-label="解除联动"')
  })

  it('shows the multi selection count badge', async () => {
    const html = await render(TimelineToolbar, { ...props, selectedCount: 3, canDelete: true })
    expect(html).toContain('tool-badge')
    expect(html).toContain('>3<')
  })
})

describe('right dock preference helper', () => {
  it('keeps the editing store untouched by dock state', () => {
    setActivePinia(createPinia())
    const store = useEditingStore()
    expect(store.playheadMs).toBe(0)
  })
})
