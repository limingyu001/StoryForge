import { ref } from 'vue'
import type { RouteLocationNormalized } from 'vue-router'

/**
 * 手机端页面转场方向。
 *
 * 浏览器的历史栈只有「前进 / 后退」两个动作，没有「层级」概念；APP 需要的是
 * 像原生导航栈那样的三种手感：
 *   - push：进入下一级（详情、编辑器…），新页从右侧滑入
 *   - pop ：回到上一级（返回、返回键、边缘右滑），当前页向右滑出
 *   - fade：同级切换（底部 Tab 互为平级），淡入淡出
 *
 * 判定依据是 vue-router 写进 history.state 的 position：push 会让它变大，
 * back/forward 会让它变小或变回原值；再叠加「Tab 根页面互为平级、从任意页
 * 回到 Tab 根页面算返回」这两条路由语义规则。
 */
export type PageTransition = 'push' | 'pop' | 'fade' | 'none'

export const pageTransition = ref<PageTransition>('none')

const TAB_ROUTE_NAMES = new Set(['home', 'projects', 'library', 'settings'])

function isTabRoute(route: RouteLocationNormalized): boolean {
  return route.meta.tab === true || TAB_ROUTE_NAMES.has(String(route.name ?? ''))
}

/** vue-router 4 会把历史栈位置写进 history.state.position（replace 时不变）。 */
function historyPosition(): number {
  if (typeof window === 'undefined') return 0
  const state = window.history.state as { position?: number } | null
  return typeof state?.position === 'number' ? state.position : 0
}

let lastPosition: number | null = null

/** 每次导航确认后调用，决定这一跳该用哪套转场。 */
export function recordNavigation(
  to: RouteLocationNormalized,
  from: RouteLocationNormalized,
): void {
  const position = historyPosition()
  const isFirstNavigation = from.matched.length === 0

  if (isFirstNavigation || lastPosition === null) {
    pageTransition.value = 'none'
    lastPosition = position
    return
  }

  const moved = position - lastPosition
  lastPosition = position

  const toTab = isTabRoute(to)
  const fromTab = isTabRoute(from)

  if (toTab && fromTab) {
    // Tab 之间互为平级：Tab 栏用 replace 切换，位置不变 → fade
    pageTransition.value = moved > 0 ? 'push' : moved < 0 ? 'pop' : 'fade'
    return
  }

  if (toTab && !fromTab) {
    // 从详情/编辑器回到 Tab 根页面：算「返回」，不是前进
    pageTransition.value = 'pop'
    return
  }

  if (!toTab && fromTab) {
    // 从 Tab 根页面进入下一级
    pageTransition.value = 'push'
    return
  }

  pageTransition.value = moved > 0 ? 'push' : moved < 0 ? 'pop' : 'fade'
}
