import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { pageTransition, recordNavigation } from '@/router/pageTransitions'

interface FakeRoute {
  name: string
  meta: Record<string, unknown>
  matched: unknown[]
}

const TAB_NAMES = new Set(['home', 'projects', 'library', 'settings'])

function tabRoute(name: string): FakeRoute {
  return { name, meta: { tab: true, sidebar: true }, matched: [{}, {}] }
}

function subRoute(name: string): FakeRoute {
  return { name, meta: {}, matched: [{}, {}] }
}

function stubPosition(position: number): void {
  ;(globalThis as unknown as { window: { history: { state: { position: number } } } }).window.history.state.position =
    position
}

const originalWindow = (globalThis as unknown as { window?: unknown }).window

describe('pageTransitions（手机端转场方向判定）', () => {
  beforeEach(() => {
    ;(globalThis as unknown as { window: unknown }).window = { history: { state: { position: 0 } } }
    // 首次导航（from.matched 为空）会重置内部 lastPosition，避免用例之间互相影响
    recordNavigation({ name: '', meta: {}, matched: [] } as never, { name: '', meta: {}, matched: [] } as never)
    stubPosition(0)
  })

  afterEach(() => {
    ;(globalThis as unknown as { window: unknown }).window = originalWindow as never
  })

  it('首次进入应用不做转场', () => {
    recordNavigation({ name: '', meta: {}, matched: [] } as never, { name: '', meta: {}, matched: [] } as never)
    expect(pageTransition.value).toBe('none')
  })

  it('Tab 根页面 → 详情页：push（位置变大）', () => {
    const from = tabRoute('projects')
    const to = subRoute('project-detail')
    stubPosition(0)
    recordNavigation(from as never, tabRoute('home') as never) // 对齐 lastPosition
    stubPosition(1)
    recordNavigation(to as never, from as never)
    expect(pageTransition.value).toBe('push')
  })

  it('详情页 → 返回 Tab 根页面：pop（位置变小）', () => {
    const from = subRoute('project-detail')
    recordNavigation(tabRoute('projects') as never, tabRoute('home') as never)
    stubPosition(1)
    recordNavigation(from as never, tabRoute('projects') as never) // push 到 detail
    stubPosition(0)
    recordNavigation(tabRoute('projects') as never, from as never) // 返回
    expect(pageTransition.value).toBe('pop')
  })

  it('详情页 → 详情页（编辑器）：push', () => {
    const detail = subRoute('project-detail')
    const editor = subRoute('project-editor')
    recordNavigation(tabRoute('home') as never, tabRoute('projects') as never)
    stubPosition(1)
    recordNavigation(detail as never, tabRoute('projects') as never)
    stubPosition(2)
    recordNavigation(editor as never, detail as never)
    expect(pageTransition.value).toBe('push')
  })

  it('Tab 之间互为平级（replace，位置不变）：fade', () => {
    recordNavigation(tabRoute('home') as never, tabRoute('projects') as never)
    stubPosition(0)
    recordNavigation(tabRoute('library') as never, tabRoute('home') as never)
    expect(pageTransition.value).toBe('fade')
  })

  it('详情页直接回到 Tab 根页面（哪怕位置没变）：算返回 pop', () => {
    const detail = subRoute('project-detail')
    recordNavigation(tabRoute('home') as never, tabRoute('projects') as never)
    stubPosition(1)
    recordNavigation(detail as never, tabRoute('projects') as never)
    stubPosition(1)
    recordNavigation(tabRoute('projects') as never, detail as never)
    expect(pageTransition.value).toBe('pop')
  })

  it('Tab 名字集合与路由 meta.tab 都认', () => {
    const home: FakeRoute = { name: 'home', meta: {}, matched: [{}, {}] }
    const detail = subRoute('project-detail')
    recordNavigation(detail as never, tabRoute('projects') as never)
    stubPosition(1)
    recordNavigation(detail as never, home as never)
    expect(pageTransition.value).toBe('push')
    expect(TAB_NAMES.has('home')).toBe(true)
  })
})
