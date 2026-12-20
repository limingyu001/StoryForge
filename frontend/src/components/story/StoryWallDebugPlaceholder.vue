<template>
  <div class="wall-debug-placeholder" role="img" :aria-label="`调试占位：${label}`">
    <span class="wall-debug-placeholder__tape" aria-hidden="true"></span>
    <span class="wall-debug-placeholder__pin" aria-hidden="true"></span>
    <span class="wall-debug-placeholder__kicker">DEBUG PREVIEW</span>
    <svg
      class="wall-debug-placeholder__sketch"
      viewBox="0 0 96 78"
      fill="none"
      aria-hidden="true"
    >
      <path
        d="M14.6 30.6c21.5-1.8 44.5-2.6 67.9-2.8.8 0 1.2.5 1.2 1.2-.1 9.6-.4 19.2-1 28.8-.1.7-.5 1.1-1.2 1.1-21.5.6-43 .7-64.4.2-.8 0-1.2-.4-1.3-1.2-.6-9-.8-18-.6-27 0-.4.2-.7.4-.7Z"
      />
      <path
        d="M12.6 13.6c24.4-3 47.4-5 72.4-6.4.5-.1.8.1.9.6l1.5 8.8c.1.6-.1 1-.7 1.1-24 2.6-47.4 5-70.6 7.2-.5 0-.8-.2-.9-.7l-1.8-9.3c-.2-.5-.2-.9.2-1.3Z"
      />
      <path d="M27.4 11.6c2.6 2.6 4.6 5.4 6.2 8.8" />
      <path d="M44.4 9.7c2.6 2.6 4.5 5.5 6 8.8" />
      <path d="M61.4 8c2.5 2.6 4.3 5.6 5.8 8.6" />
      <path d="M38.4 48.4h19.2M48 38.8v19.2" />
    </svg>
    <strong class="wall-debug-placeholder__title">{{ label }}</strong>
    <span class="wall-debug-placeholder__hint">示例占位 · 不写入数据</span>
  </div>
</template>

<script setup lang="ts">
defineProps<{ label: string }>()
</script>

<style scoped>
.wall-debug-placeholder {
  position: relative;
  display: flex;
  width: 100%;
  height: 100%;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 34px 24px 22px;
  color: var(--ink-700);
  background-color: #f7efdf;
  background-image:
    radial-gradient(120% 90% at 16% 0%, rgba(255, 255, 255, 0.6), transparent 58%),
    linear-gradient(166deg, #fbf5e9 0%, #f2e6cf 56%, #ebdcc2 100%);
  border: 1px dashed rgba(94, 66, 34, 0.58);
  border-radius: 3px;
  box-shadow:
    inset 0 1px 0 rgba(255, 252, 240, 0.7),
    0 14px 20px -12px rgba(46, 28, 12, 0.5),
    0 30px 50px -26px rgba(32, 18, 6, 0.55);
  text-align: center;
  transform: rotate(var(--box-rot, 0deg));
  transform-origin: 50% 0;
}

.wall-debug-placeholder::after {
  position: absolute;
  inset: 0;
  border-radius: inherit;
  background-image: var(--grain);
  background-size: 160px 160px;
  content: "";
  mix-blend-mode: multiply;
  opacity: 0.06;
  pointer-events: none;
}

.wall-debug-placeholder__tape {
  position: absolute;
  top: -10px;
  left: 50%;
  width: 70px;
  height: 20px;
  background: linear-gradient(90deg, rgba(229, 207, 157, 0.86), rgba(245, 226, 180, 0.9));
  box-shadow: 0 1px 1px rgba(35, 28, 22, 0.24);
  opacity: 0.92;
  transform: translateX(-50%) rotate(-3deg);
}

.wall-debug-placeholder__pin {
  position: absolute;
  top: -8px;
  left: 50%;
  width: 12px;
  height: 12px;
  background: radial-gradient(circle at 36% 30%, #e56b5e, #a93025 70%);
  border-radius: 50%;
  box-shadow: 0 2px 2px rgba(35, 20, 10, 0.45);
  transform: translateX(-50%);
}

.wall-debug-placeholder__kicker {
  position: relative;
  z-index: 1;
  padding: 3px 8px;
  color: var(--paper-50);
  background: var(--thread-600);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.16em;
}

.wall-debug-placeholder__sketch {
  position: relative;
  z-index: 1;
  width: 58px;
  margin: 12px 0 8px;
  stroke: var(--ink-700);
  stroke-linecap: round;
  stroke-linejoin: round;
  stroke-width: 2.2;
}

.wall-debug-placeholder__title {
  position: relative;
  z-index: 1;
  max-width: 100%;
  overflow: hidden;
  font-family: var(--font-display);
  font-size: 24px;
  font-weight: 700;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.wall-debug-placeholder__hint {
  position: relative;
  z-index: 1;
  margin-top: 6px;
  color: rgba(35, 28, 22, 0.58);
  font-size: 12px;
}
</style>
