import { computed, ref, toValue, type ComputedRef, type MaybeRefOrGetter, type Ref } from 'vue'

import type { Project } from '@/types/project'

/** 墙上的一个定位槽；`project` 为 null 时是 debug 预览的占位槽位。 */
export interface StoryWallPreviewSlot {
  key: string
  project: Project | null
}

function normalizeCount(value: number, maxNotes: number): number {
  const safeMax = Number.isFinite(maxNotes) ? Math.max(0, Math.floor(maxNotes)) : 0
  const safeValue = Number.isFinite(value) ? Math.floor(value) : 0
  return Math.min(safeMax, Math.max(0, safeValue))
}

/** 把调试数量夹到当前已穷举的版式范围内。 */
export function clampDebugCount(value: number, maxNotes: number): number {
  return normalizeCount(value, maxNotes)
}

/**
 * 生成只用于展示的 debug 项目槽位。
 *
 * - 真实项目不足时循环复用已有项目；复用的项目保留原始 `id`，图片/链接仍指向
 *   真实项目，不会制造额外的接口请求。
 * - 没有任何真实项目时返回 `project: null` 的占位槽位，让每个已穷举版式的
 *   槽位仍能按布局显示出来。
 * - 真实项目数组和对象本身不会被修改。
 */
export function buildDebugPreviewSlots(
  source: readonly Project[],
  count: number,
): StoryWallPreviewSlot[] {
  const safeCount = Number.isFinite(count) ? Math.max(0, Math.floor(count)) : 0
  if (safeCount === 0) return []

  return Array.from({ length: safeCount }, (_, index) => {
    if (source.length === 0) {
      return { key: `debug-empty-${index}`, project: null }
    }
    const original = source[index % source.length] as Project
    const project = index < source.length ? original : { ...original }
    return { key: `debug-${index}-${original.id}`, project }
  })
}

export interface StoryWallDebugController {
  /** 是否处于 debug 预览模式。 */
  enabled: Ref<boolean>
  /** 最近一次选中的调试数量（0..maxNotes）；未开启时也有值，便于面板保持选择。 */
  targetCount: Ref<number>
  /** 当前用于查表的数量：关闭时是真实项目数，开启时是调试选中的数量。 */
  count: ComputedRef<number>
  /** 真实项目数量（来自 store，只读）。 */
  realCount: ComputedRef<number>
  /** 面板里的可选数量：0..MAX_WALL_NOTES，随布局表动态扩展。 */
  options: ComputedRef<number[]>
  /** 当前要交给墙面的展示槽位；关闭时原样对应真实项目。 */
  slots: ComputedRef<StoryWallPreviewSlot[]>
  /** 选择一个数量并进入 debug 预览。 */
  select: (value: number) => void
  /** 退出 debug 预览，回到真实项目数量。 */
  exit: () => void
}

/**
 * 故事墙 debug 预览状态。
 *
 * 所有状态都停留在这个 composable 和组件局部，不写入 Pinia store，也不触发加载；
 * 关闭 debug 时直接回到真实项目列表与真实数量。
 */
export function useStoryWallDebug(
  source: MaybeRefOrGetter<readonly Project[]>,
  maxNotes: number,
): StoryWallDebugController {
  const max = Number.isFinite(maxNotes) ? Math.max(0, Math.floor(maxNotes)) : 0
  const enabled = ref(false)
  const targetCount = ref(0)

  const realProjects = computed(() => toValue(source))
  const realCount = computed(() => realProjects.value.length)

  const count = computed(() =>
    enabled.value ? normalizeCount(targetCount.value, max) : realCount.value,
  )

  const options = computed(() => Array.from({ length: max + 1 }, (_, index) => index))

  const slots = computed<StoryWallPreviewSlot[]>(() => {
    if (!enabled.value) {
      return realProjects.value.map((project) => ({ key: project.id, project }))
    }
    return buildDebugPreviewSlots(realProjects.value, normalizeCount(targetCount.value, max))
  })

  function select(value: number): void {
    targetCount.value = normalizeCount(value, max)
    enabled.value = true
  }

  function exit(): void {
    enabled.value = false
  }

  return {
    enabled,
    targetCount,
    count,
    realCount,
    options,
    slots,
    select,
    exit,
  }
}
