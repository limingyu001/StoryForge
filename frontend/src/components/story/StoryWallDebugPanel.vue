<template>
  <div
    class="wall-debug"
    :class="{ 'is-open': open, 'is-active': enabled }"
    @keydown.esc.stop="open = false"
  >
    <button
      type="button"
      class="wall-debug__toggle"
      :aria-expanded="open"
      :aria-controls="panelId"
      :aria-label="toggleLabel"
      @click="open = !open"
    >
      <span class="wall-debug__dot" aria-hidden="true"></span>
      <span class="wall-debug__tag">DEBUG</span>
      <span v-if="enabled" class="wall-debug__current">预览 {{ selectedCount }}</span>
      <svg
        class="wall-debug__chevron"
        viewBox="0 0 12 8"
        fill="none"
        aria-hidden="true"
      >
        <path d="M1.5 1.8 6 6.2l4.5-4.4" />
      </svg>
    </button>

    <section
      v-show="open"
      :id="panelId"
      class="wall-debug__panel"
      role="region"
      aria-label="故事墙调试面板"
    >
      <header class="wall-debug__head">
        <div>
          <p class="wall-debug__eyebrow">STORY WALL / DEV</p>
          <h2 class="wall-debug__title">版式预览</h2>
        </div>
        <span class="wall-debug__count" :class="{ 'is-preview': enabled }">
          {{ enabled ? `预览 ${selectedCount}` : `真实 ${realCount}` }}
        </span>
      </header>

      <p class="wall-debug__status" role="status" aria-live="polite">
        <template v-if="enabled">
          正在预览 <strong>{{ selectedCount }}</strong> 个项目的版式；仅改变当前页面展示，不会修改真实项目数据。
        </template>
        <template v-else>
          当前按真实项目数量展示（<strong>{{ realCount }}</strong> 个）。
        </template>
      </p>

      <p :id="rangeLabelId" class="wall-debug__label">
        预览项目数量 <span>0–{{ maxNotes }}</span>
      </p>
      <div
        class="wall-debug__grid"
        role="group"
        :aria-labelledby="rangeLabelId"
      >
        <button
          v-for="option in options"
          :key="option"
          type="button"
          class="wall-debug__option"
          :class="{ 'is-selected': enabled && selectedCount === option }"
          :aria-pressed="enabled && selectedCount === option"
          :aria-label="option === 0 ? '预览 0 个项目（零项目版式）' : `预览 ${option} 个项目`"
          @click="emit('select', option)"
        >
          {{ option }}
        </button>
      </div>

      <button
        type="button"
        class="wall-debug__real"
        :class="{ 'is-selected': !enabled }"
        :aria-pressed="!enabled"
        :aria-label="enabled ? `关闭调试并回到真实项目数量（${realCount} 个）` : `当前为真实项目数量（${realCount} 个）`"
        @click="emit('exit')"
      >
        <span class="wall-debug__real-mark" aria-hidden="true"></span>
        <span>{{ enabled ? '回到真实项目' : '真实项目' }}</span>
        <strong>{{ realCount }}</strong>
      </button>

      <p class="wall-debug__hint">
        <template v-if="realCount === 0">
          当前没有真实项目；预览 1 个及以上时，空槽位仅显示调试占位，不会发起请求或写入数据。
        </template>
        <template v-else>
          真实项目不足时，会循环复用已有项目补足预览；关闭调试即可立即恢复真实项目数量。
        </template>
      </p>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, useId } from 'vue'

const props = defineProps<{
  enabled: boolean
  selectedCount: number
  realCount: number
  maxNotes: number
  options: readonly number[]
}>()

const emit = defineEmits<{
  (event: 'select', count: number): void
  (event: 'exit'): void
}>()

const id = useId()
const panelId = `wall-debug-panel-${id}`
const rangeLabelId = `wall-debug-range-${id}`
const open = ref(false)

const toggleLabel = computed(() => {
  const action = open.value ? '收起' : '打开'
  if (!props.enabled) return `${action}故事墙调试面板`
  return `故事墙调试正在预览 ${props.selectedCount} 个项目，${action}面板`
})
</script>

<style scoped>
.wall-debug {
  position: absolute;
  top: 12px;
  right: 14px;
  z-index: 25;
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 8px;
  color: var(--ink-900);
  font-family: var(--font-body);
  pointer-events: none;
}

.wall-debug__toggle,
.wall-debug__panel {
  pointer-events: auto;
}

.wall-debug__toggle {
  display: inline-flex;
  min-height: 30px;
  align-items: center;
  gap: 7px;
  padding: 0 10px;
  color: var(--ink-700);
  background:
    linear-gradient(166deg, rgba(255, 253, 246, 0.96), rgba(243, 232, 208, 0.94));
  border: 1px solid rgba(35, 28, 22, 0.32);
  border-radius: 3px;
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.7),
    0 3px 8px -4px rgba(35, 22, 10, 0.55);
  font-family: var(--font-mono);
  font-size: 10.5px;
  font-weight: 700;
  letter-spacing: 0.14em;
  opacity: 0.84;
  transition:
    opacity 160ms var(--ease-paper),
    transform 160ms var(--ease-paper),
    box-shadow 160ms var(--ease-paper),
    border-color 160ms var(--ease-paper);
}

.wall-debug__toggle:hover,
.wall-debug__toggle:focus-visible,
.wall-debug.is-open .wall-debug__toggle {
  opacity: 1;
  border-color: rgba(35, 28, 22, 0.52);
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.8),
    0 6px 14px -6px rgba(35, 22, 10, 0.65);
  transform: translateY(-1px);
}

.wall-debug__dot {
  width: 7px;
  height: 7px;
  flex: 0 0 auto;
  background: var(--ink-300);
  border-radius: 50%;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.4);
  transition: background-color 160ms var(--ease-paper);
}

.wall-debug.is-active .wall-debug__dot {
  background: var(--thread-600);
  box-shadow:
    0 0 0 2px rgba(182, 58, 46, 0.16),
    inset 0 1px 0 rgba(255, 255, 255, 0.35);
}

.wall-debug.is-active .wall-debug__toggle {
  color: var(--ink-900);
  border-color: rgba(143, 42, 33, 0.55);
}

.wall-debug__current {
  padding-left: 7px;
  color: var(--thread-700);
  border-left: 1px solid rgba(35, 28, 22, 0.22);
  font-family: var(--font-body);
  font-weight: 700;
  letter-spacing: 0.04em;
}

.wall-debug__chevron {
  width: 9px;
  height: 6px;
  margin-left: 1px;
  stroke: currentColor;
  stroke-linecap: round;
  stroke-linejoin: round;
  stroke-width: 1.6;
  transition: transform 160ms var(--ease-paper);
}

.wall-debug.is-open .wall-debug__chevron {
  transform: rotate(180deg);
}

.wall-debug__panel {
  width: min(264px, calc(100vw - var(--sidebar-w) - 24px));
  min-width: 220px;
  padding: 13px 14px 12px;
  background-color: var(--paper-50);
  background-image:
    radial-gradient(130% 80% at 12% 0%, rgba(255, 255, 255, 0.7), transparent 56%),
    linear-gradient(168deg, #fdf9ef 0%, #f4e9d3 100%);
  border: 1px solid rgba(70, 48, 24, 0.42);
  border-radius: 3px;
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.8),
    0 1px 2px rgba(35, 28, 22, 0.28),
    0 18px 32px -16px rgba(30, 17, 7, 0.72),
    3px 3px 0 rgba(182, 58, 46, 0.24);
}

.wall-debug__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.wall-debug__eyebrow {
  color: rgba(35, 28, 22, 0.5);
  font-family: var(--font-mono);
  font-size: 8.5px;
  letter-spacing: 0.16em;
}

.wall-debug__title {
  margin-top: 2px;
  font-family: var(--font-display);
  font-size: 17px;
  font-weight: 700;
  letter-spacing: 0.05em;
  line-height: 1.2;
}

.wall-debug__count {
  flex: 0 0 auto;
  padding: 4px 7px;
  color: var(--ink-700);
  background: rgba(35, 28, 22, 0.07);
  border: 1px solid rgba(35, 28, 22, 0.16);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 9.5px;
  letter-spacing: 0.08em;
  white-space: nowrap;
}

.wall-debug__count.is-preview {
  color: var(--paper-50);
  background: var(--thread-600);
  border-color: var(--thread-700);
}

.wall-debug__status {
  margin-top: 9px;
  padding: 7px 8px;
  color: var(--ink-700);
  background: rgba(35, 28, 22, 0.045);
  border-left: 2px solid rgba(35, 28, 22, 0.28);
  font-size: 11px;
  line-height: 1.55;
}

.wall-debug.is-active .wall-debug__status {
  background: rgba(182, 58, 46, 0.075);
  border-left-color: var(--thread-600);
}

.wall-debug__status strong {
  color: var(--ink-900);
  font-weight: 700;
}

.wall-debug__label {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  margin-top: 11px;
  color: var(--ink-700);
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.02em;
}

.wall-debug__label span {
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 9px;
  font-weight: 400;
  letter-spacing: 0.04em;
}

.wall-debug__grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 5px;
  margin-top: 6px;
}

.wall-debug__option {
  display: inline-flex;
  min-height: 29px;
  align-items: center;
  justify-content: center;
  padding: 0;
  color: var(--ink-700);
  background: rgba(255, 253, 247, 0.72);
  border: 1px solid rgba(35, 28, 22, 0.26);
  border-radius: 2px;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.6);
  font-family: var(--font-mono);
  font-size: 12px;
  font-weight: 700;
  transition:
    color 140ms var(--ease-paper),
    background-color 140ms var(--ease-paper),
    border-color 140ms var(--ease-paper),
    box-shadow 140ms var(--ease-paper),
    transform 140ms var(--ease-paper);
}

.wall-debug__option:hover,
.wall-debug__option:focus-visible {
  color: var(--ink-900);
  background: var(--paper-100);
  border-color: rgba(35, 28, 22, 0.58);
  transform: translateY(-1px);
}

.wall-debug__option.is-selected {
  color: var(--paper-50);
  background: var(--ink-900);
  border-color: var(--ink-900);
  box-shadow:
    2px 2px 0 var(--thread-600),
    inset 0 1px 0 rgba(255, 255, 255, 0.12);
}

.wall-debug__option.is-selected:hover,
.wall-debug__option.is-selected:focus-visible {
  color: var(--paper-50);
  background: var(--ink-900);
  border-color: var(--ink-900);
}

.wall-debug__real {
  display: flex;
  width: 100%;
  min-height: 32px;
  align-items: center;
  gap: 7px;
  margin-top: 9px;
  padding: 0 9px;
  color: var(--ink-700);
  background: rgba(255, 253, 247, 0.62);
  border: 1px dashed rgba(35, 28, 22, 0.36);
  border-radius: 2px;
  font-size: 11px;
  font-weight: 700;
  text-align: left;
  transition:
    background-color 140ms var(--ease-paper),
    border-color 140ms var(--ease-paper),
    color 140ms var(--ease-paper);
}

.wall-debug__real:hover,
.wall-debug__real:focus-visible {
  color: var(--ink-900);
  background: var(--paper-100);
  border-color: rgba(35, 28, 22, 0.58);
}

.wall-debug__real.is-selected {
  background: rgba(35, 28, 22, 0.065);
  border-style: solid;
  border-color: rgba(35, 28, 22, 0.34);
}

.wall-debug__real-mark {
  width: 6px;
  height: 6px;
  flex: 0 0 auto;
  background: var(--ink-300);
  border-radius: 50%;
}

.wall-debug__real:not(.is-selected) .wall-debug__real-mark {
  background: var(--thread-600);
}

.wall-debug__real strong {
  margin-left: auto;
  font-family: var(--font-mono);
  font-size: 11px;
}

.wall-debug__hint {
  margin-top: 8px;
  color: rgba(35, 28, 22, 0.58);
  font-size: 9.5px;
  line-height: 1.55;
}

@media (max-width: 767px) {
  .wall-debug {
    top: 9px;
    right: 9px;
  }

  .wall-debug__toggle {
    min-height: 29px;
    padding: 0 8px;
    font-size: 9.5px;
  }

  .wall-debug__panel {
    width: min(252px, calc(100vw - var(--sidebar-w) - 18px));
    min-width: 0;
  }
}
</style>
