<script setup lang="ts">
import { computed } from 'vue'
import { RouterLink, useRouter, type RouteLocationRaw, type Router } from 'vue-router'
import { ArrowLeft } from '@element-plus/icons-vue'

/**
 * 全项目统一返回按钮。
 * - 图标/文字两种宽度；尺寸 sm(34) / md(40)。
 * - 纸白底 + 墨边 + 3px 圆角 + 右下硬投影，hover 变朱砂并上浮 1px。
 * - 传 to 时渲染 RouterLink，否则点击走 onBack（默认 router.back()）。
 */
const props = withDefaults(
  defineProps<{
    to?: RouteLocationRaw
    label?: string
    ariaLabel?: string
    title?: string
    /** 只显示图标（窄顶栏/竖屏）还是图标 + 文字（宽页头）。 */
    compact?: boolean
    /** 触控场景下命中区放大到 44px。 */
    touch?: boolean
    /** 没有历史记录时回退到的路由，默认首页。 */
    fallback?: RouteLocationRaw
  }>(),
  {
    label: '返回',
    compact: false,
    touch: false,
    fallback: '/',
  },
)

const emit = defineEmits<{
  (event: 'back'): void
}>()

/** 隔离测试（未安装 router）时允许降级为纯按钮，不抛注入警告。 */
let router: Router | null = null
try {
  router = useRouter()
} catch {
  router = null
}
const accessibleLabel = computed(() => props.ariaLabel || props.title || props.label || '返回')

function handleClick(): void {
  emit('back')
  if (props.to || !router) return
  if (typeof window !== 'undefined' && window.history.length > 1) {
    router.back()
  } else {
    void router.push(props.fallback ?? '/')
  }
}
</script>

<template>
  <RouterLink
    v-if="to && router"
    :to="to"
    class="back-button"
    :class="{ 'back-button--compact': compact, 'back-button--touch': touch }"
    :aria-label="accessibleLabel"
    :title="title || accessibleLabel"
  >
    <el-icon class="back-button__icon"><ArrowLeft /></el-icon>
    <span v-if="!compact" class="back-button__label">{{ label }}</span>
  </RouterLink>
  <button
    v-else
    type="button"
    class="back-button"
    :class="{ 'back-button--compact': compact, 'back-button--touch': touch }"
    :aria-label="accessibleLabel"
    :title="title || accessibleLabel"
    @click="handleClick"
  >
    <el-icon class="back-button__icon"><ArrowLeft /></el-icon>
    <span v-if="!compact" class="back-button__label">{{ label }}</span>
  </button>
</template>

<style scoped>
.back-button {
  display: inline-flex;
  min-height: 40px;
  flex: 0 0 auto;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 0 13px 0 10px;
  color: var(--ink-900);
  background: var(--paper-50);
  border: 1px solid var(--ink-900);
  border-radius: 3px;
  box-shadow: 2px 2px 0 rgba(35, 28, 22, 0.78);
  font-family: var(--font-body);
  font-size: 12.5px;
  font-weight: 700;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
  transition:
    color var(--dur-fast) var(--ease-paper),
    background-color var(--dur-fast) var(--ease-paper),
    box-shadow var(--dur-fast) var(--ease-paper),
    transform var(--dur-fast) var(--ease-paper);
}

.back-button:hover,
.back-button:focus-visible {
  color: var(--thread-600);
  box-shadow: 3px 3px 0 rgba(35, 28, 22, 0.82);
  transform: translate(-1px, -1px);
}

.back-button:active {
  box-shadow: 1px 1px 0 rgba(35, 28, 22, 0.82);
  transform: translate(1px, 1px);
}

.back-button--compact {
  width: 34px;
  height: 34px;
  min-height: 34px;
  padding: 0;
}

.back-button--touch {
  width: 44px;
  height: 44px;
  min-height: 44px;
}

.back-button__icon {
  font-size: 16px;
}

.back-button__label {
  letter-spacing: 0.02em;
}
</style>
