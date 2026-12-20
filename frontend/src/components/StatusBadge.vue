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
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 7px;
  color: var(--ink-900);
  background: var(--paper-50);
  border: 1px solid rgba(35, 28, 22, 0.55);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.04em;
  line-height: 1.6;
  white-space: nowrap;
}

.status-dot {
  width: 5px;
  height: 5px;
  flex: 0 0 auto;
  background: currentColor;
  border-radius: 50%;
}

.status-pill--ready {
  color: var(--info);
  background: var(--note-sky);
}

.status-pill--active {
  color: var(--ink-900);
  background: var(--note-yellow);
}

.status-pill--active .status-dot {
  animation: pulse-dot 2s ease-out infinite;
}

.status-pill--done {
  color: var(--paper-50);
  background: var(--success);
  border-color: var(--success);
}

.status-pill--error {
  color: var(--paper-50);
  background: var(--danger);
  border-color: var(--danger);
}

@keyframes pulse-dot {
  0%,
  100% {
    opacity: 1;
  }
  50% {
    opacity: 0.35;
  }
}
</style>