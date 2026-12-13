<script setup lang="ts">
import { computed } from 'vue'

import { STATUS_META, type ProjectStatus } from '@/types/project'

const props = defineProps<{
  status: ProjectStatus
}>()

const meta = computed(() => STATUS_META[props.status])
</script>

<template>
  <span class="status-pill" :class="`status-pill--${meta.tone}`" :title="meta.hint">
    <span class="status-dot" aria-hidden="true"></span>
    {{ meta.label }}
  </span>
</template>

<style scoped>
/* Gether Bold UI：直角胶囊 + 2px 墨边 + 等宽大写
   状态用「底色 + 描边 + 文字」三重信号，不只靠颜色 */
.status-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 7px;
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  border-radius: 0;
  font-family: var(--bold-mono, "Courier New", monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.1em;
  line-height: 1.6;
  white-space: nowrap;
}

.status-dot {
  width: 5px;
  height: 5px;
  flex: 0 0 auto;
  border-radius: 0;
  color: currentColor;
  background: currentColor;
}

/* 素材就绪：主色实心 */
.status-pill--ready {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
}

/* 处理中：琥珀底，强调「进行中」 */
.status-pill--active {
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-warn, #ffcf6b);
}

.status-pill--active .status-dot {
  animation: pulse-dot 2s ease-out infinite;
}

/* 完成：墨黑底反白 */
.status-pill--done {
  color: var(--bold-paper, #f3f0e4);
  background: var(--bold-ink, #0a0a0a);
}

/* 失败：只用红色 */
.status-pill--error {
  color: #fff;
  background: var(--bold-red, #ff3b30);
}

@media (prefers-reduced-motion: reduce) {
  .status-pill--active .status-dot {
    animation: none;
  }
}
</style>
