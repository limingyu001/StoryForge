<script setup lang="ts">
import { computed, ref } from 'vue'
import { Close } from '@element-plus/icons-vue'

/**
 * 竖屏剪辑工作台的底部抽屉（Bottom Sheet）。
 * - 两档高度：half（半屏）/ full（接近全屏），点击把手或拖动切换。
 * - 向下拖到底或点 × 收起（update:open=false）。
 * - 只覆盖时间线区域：容器由父级 .editor-mobile 定位，不遮挡预览。
 */
const props = withDefaults(
  defineProps<{
    open: boolean
    title: string
    height?: 'half' | 'full'
  }>(),
  { height: 'half' },
)

const emit = defineEmits<{
  (event: 'update:open', value: boolean): void
  (event: 'update:height', value: 'half' | 'full'): void
  (event: 'close'): void
}>()

const rootRef = ref<HTMLElement | null>(null)
const dragging = ref(false)
const dragHeight = ref<number | null>(null)

let startY = 0
let startHeight = 0
let dragged = false

const sheetStyle = computed(() => {
  const height = dragHeight.value
  if (height === null) return undefined
  return { height: `${Math.round(height)}px` }
})

function close(): void {
  emit('update:open', false)
  emit('close')
}

function onPointerMove(event: PointerEvent): void {
  if (!dragging.value) return
  const delta = startY - event.clientY
  if (!dragged && Math.abs(delta) < 8) return
  dragged = true
  dragHeight.value = Math.max(0, startHeight + delta)
}

function stopDrag(): void {
  if (!dragging.value) return
  dragging.value = false
  window.removeEventListener('pointermove', onPointerMove)
  window.removeEventListener('pointerup', stopDrag)
  window.removeEventListener('pointercancel', stopDrag)
  const height = dragHeight.value
  dragHeight.value = null
  if (!dragged || height === null) return
  // 拖完紧接着会有一次 click，用 dragged 吞掉它；下一次点击前再复位。
  window.setTimeout(() => {
    dragged = false
  }, 0)
  if (height < 140) {
    close()
    return
  }
  const viewport = window.innerHeight || 800
  emit('update:height', height > viewport * 0.66 ? 'full' : 'half')
}

function startDrag(event: PointerEvent): void {
  if (event.button !== 0) return
  const element = rootRef.value
  if (!element) return
  startHeight = element.getBoundingClientRect().height
  startY = event.clientY
  dragged = false
  dragging.value = true
  window.addEventListener('pointermove', onPointerMove)
  window.addEventListener('pointerup', stopDrag)
  window.addEventListener('pointercancel', stopDrag)
}

/** 点把手（没拖动）时在两档之间切换。 */
function handleGripClick(): void {
  if (dragged) {
    dragged = false
    return
  }
  emit('update:height', props.height === 'full' ? 'half' : 'full')
}
</script>

<template>
  <section
    ref="rootRef"
    class="mobile-sheet"
    :class="{
      'is-open': open,
      'is-full': height === 'full',
      'is-dragging': dragging,
    }"
    :style="sheetStyle"
    :aria-hidden="open ? undefined : 'true'"
    :aria-label="title"
  >
    <button
      type="button"
      class="mobile-sheet__grip"
      :title="height === 'full' ? '收起为半屏' : '展开为全屏'"
      :aria-label="height === 'full' ? '收起抽屉' : '展开抽屉'"
      @pointerdown="startDrag"
      @click="handleGripClick"
    >
      <span class="mobile-sheet__grip-bar" aria-hidden="true"></span>
    </button>

    <header class="mobile-sheet__head">
      <strong class="mobile-sheet__title">{{ title }}</strong>
      <button
        type="button"
        class="mobile-sheet__close"
        aria-label="关闭面板"
        title="关闭面板"
        @click="close"
      >
        <el-icon :size="16"><Close /></el-icon>
      </button>
    </header>

    <div class="mobile-sheet__body">
      <slot />
    </div>
  </section>
</template>

<style scoped>
.mobile-sheet {
  display: flex;
  width: 100%;
  height: 46dvh;
  min-height: 0;
  flex-direction: column;
  overflow: hidden;
  background: var(--ed-surface);
  border-top: 1px solid var(--ed-line-strong);
  box-shadow: 0 -14px 24px -22px rgba(35, 28, 22, 0.9);
  transition: height 0.2s ease;
  animation: mobile-sheet-in 0.2s ease;
}

@keyframes mobile-sheet-in {
  from {
    transform: translateY(18px);
    opacity: 0.6;
  }

  to {
    transform: translateY(0);
    opacity: 1;
  }
}

.mobile-sheet.is-full {
  height: 82dvh;
}

.mobile-sheet.is-dragging {
  transition: none;
}

.mobile-sheet__grip {
  display: flex;
  width: 100%;
  height: 36px;
  flex: 0 0 auto;
  align-items: center;
  justify-content: center;
  padding: 0;
  background: var(--paper-100);
  border: 0;
  border-bottom: 1px solid var(--ed-line);
  cursor: row-resize;
  touch-action: none;
}

.mobile-sheet__grip-bar {
  width: 40px;
  height: 4px;
  background: var(--ink-300);
  border-radius: 999px;
}

.mobile-sheet__grip:active .mobile-sheet__grip-bar {
  background: var(--thread-600);
}

.mobile-sheet__head {
  display: flex;
  min-height: 44px;
  flex: 0 0 auto;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 0 4px 0 12px;
  background: var(--paper-50);
  border-bottom: 1px solid var(--ed-line);
}

.mobile-sheet__title {
  min-width: 0;
  overflow: hidden;
  color: var(--ink-900);
  font-family: var(--font-display);
  font-size: 14px;
  font-weight: 700;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mobile-sheet__close {
  display: grid;
  width: 44px;
  height: 44px;
  flex: 0 0 auto;
  padding: 0;
  place-items: center;
  color: var(--ink-700);
  background: transparent;
  border: 0;
  border-radius: 4px;
  cursor: pointer;
}

.mobile-sheet__close:active {
  color: var(--thread-600);
  background: var(--paper-100);
}

.mobile-sheet__body {
  display: flex;
  min-width: 0;
  min-height: 0;
  flex: 1 1 auto;
  flex-direction: column;
  overflow-y: auto;
  overflow-x: hidden;
  overscroll-behavior: contain;
  -webkit-overflow-scrolling: touch;
  padding-bottom: env(safe-area-inset-bottom);
}

.mobile-sheet__body > :deep(*) {
  min-width: 0;
  min-height: 0;
  flex: 1 1 auto;
}
</style>
