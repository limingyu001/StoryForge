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
  --pill-color: #a2a5ac;
  --pill-bg: rgba(255, 255, 255, 0.055);
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 4px 10px;
  border: 1px solid color-mix(in srgb, var(--pill-color) 18%, transparent);
  border-radius: 999px;
  color: var(--pill-color);
  font-family: var(--font-mono);
  font-size: 10px;
  font-weight: 500;
  letter-spacing: 0.05em;
  line-height: 1.5;
  white-space: nowrap;
  background: var(--pill-bg);
  backdrop-filter: blur(8px);
}

.status-dot {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  color: var(--pill-color);
  background: currentColor;
}

.status-pill--ready {
  --pill-color: #9db8cf;
  --pill-bg: rgba(126, 162, 197, 0.1);
}

.status-pill--active {
  --pill-color: #ffa26b;
  --pill-bg: rgba(237, 139, 85, 0.11);
}

.status-pill--active .status-dot {
  animation: pulse-dot 2s ease-out infinite;
}

.status-pill--done {
  --pill-color: #89c7a9;
  --pill-bg: rgba(123, 189, 157, 0.1);
}

.status-pill--error {
  --pill-color: #e09289;
  --pill-bg: rgba(222, 123, 112, 0.1);
}
</style>