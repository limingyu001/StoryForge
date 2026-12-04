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
.status-pill {
  --pill-color: #6f7c75;
  --pill-bg: #f1f5f2;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 9px;
  border-radius: 999px;
  color: var(--pill-color);
  font-family: var(--font-body);
  font-size: 11px;
  font-weight: 500;
  letter-spacing: 0;
  line-height: 1.5;
  white-space: nowrap;
  background: var(--pill-bg);
}

.status-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  color: var(--pill-color);
  background: currentColor;
}

.status-pill--ready {
  --pill-color: #527d9e;
  --pill-bg: #e8f1f8;
}

.status-pill--active {
  --pill-color: #a97623;
  --pill-bg: #fdf1dc;
}

.status-pill--active .status-dot {
  animation: pulse-dot 2s ease-out infinite;
}

.status-pill--done {
  --pill-color: #3f7a5c;
  --pill-bg: #e4f2e9;
}

.status-pill--error {
  --pill-color: #b55f54;
  --pill-bg: #fbe9e7;
}
</style>