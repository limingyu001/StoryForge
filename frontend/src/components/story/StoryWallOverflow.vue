<script setup lang="ts">
import { computed } from 'vue'

/**
 * 故事墙放不下时留在桌面上的小票根。
 *
 * 它只负责把「还有多少项目没上墙」说清楚，并把用户带回完整的项目列表。
 * 位置由故事墙页面决定，这里保持内容本身的尺寸，方便桌面和窄屏各自摆放。
 */
const props = defineProps<{
  /** 超出已穷举版式、这次没有上墙的项目数量，应为正整数。 */
  hiddenCount: number
}>()

const safeHiddenCount = computed(() => {
  if (!Number.isFinite(props.hiddenCount)) return 1
  return Math.max(1, Math.floor(props.hiddenCount))
})

const label = computed(() => `剩余 ${safeHiddenCount.value} 个项目未显示`)
</script>

<template>
  <RouterLink
    :to="{ name: 'projects' }"
    class="story-overflow"
    :aria-label="`${label}，前往我的项目`"
  >
    <span class="story-overflow__tab" aria-hidden="true"></span>

    <span class="story-overflow__copy">
      <span class="story-overflow__eyebrow" aria-hidden="true">MORE STORIES</span>
      <strong class="story-overflow__label">{{ label }}</strong>
    </span>

    <span class="story-overflow__go" aria-hidden="true">
      <svg viewBox="0 0 24 24" fill="none">
        <path d="M4 12.2c5.1-.4 10.1-.5 15.2-.3M13.6 6.2c2.2 1.8 4.1 3.8 5.8 6-1.9 2.1-3.7 4-5.6 5.6" />
      </svg>
    </span>
  </RouterLink>
</template>

<style scoped>
.story-overflow {
  --overflow-paper: #f3e1b9;
  --overflow-light: #fff3d7;
  --overflow-shade: #d8ba82;
  --overflow-ink: #342619;

  position: relative;
  display: inline-flex;
  max-width: calc(100vw - 32px);
  min-height: 52px;
  align-items: center;
  gap: 11px;
  padding: 8px 13px 8px 34px;
  color: var(--overflow-ink);
  background-color: var(--overflow-paper);
  background-image:
    radial-gradient(110% 150% at 12% 0%, rgba(255, 250, 228, 0.7), transparent 58%),
    linear-gradient(164deg, var(--overflow-light) 0%, var(--overflow-paper) 52%, var(--overflow-shade) 100%);
  border: 1px solid rgba(88, 58, 27, 0.4);
  border-radius: 3px 5px 5px 3px;
  box-shadow:
    inset 0 1px 0 rgba(255, 252, 238, 0.68),
    2px 2px 0 -1px rgba(242, 224, 185, 0.96),
    4px 4px 0 -2px rgba(205, 173, 117, 0.94),
    0 6px 12px -6px rgba(26, 13, 4, 0.68),
    0 18px 28px -18px rgba(20, 10, 3, 0.72);
  font-family: var(--font-body);
  text-decoration: none;
  white-space: nowrap;
  cursor: pointer;
  transform: rotate(-1.4deg);
  transform-origin: 50% 60%;
  transition:
    transform 180ms var(--ease-paper),
    box-shadow 180ms var(--ease-paper),
    filter 180ms var(--ease-paper);
}

/* 纸面颗粒：和便签是同一层很淡的印刷感。 */
.story-overflow::after {
  position: absolute;
  inset: 0;
  z-index: -1;
  border-radius: inherit;
  background-image: var(--grain);
  background-size: 150px 150px;
  content: "";
  mix-blend-mode: multiply;
  opacity: 0.08;
  pointer-events: none;
}

/* 左侧的装订孔：内圈压暗，外沿留一线纸的高光。 */
.story-overflow::before {
  position: absolute;
  top: 50%;
  left: 13px;
  width: 9px;
  height: 9px;
  background: #58371d;
  border: 1px solid rgba(255, 244, 213, 0.62);
  border-radius: 50%;
  box-shadow:
    inset 1px 1px 2px rgba(20, 10, 3, 0.8),
    0 0 0 2px rgba(111, 76, 34, 0.2);
  content: "";
  transform: translateY(-50%);
}

/* 左上斜贴的一小截红色票根边，和墙上的朱红图钉/批注呼应。 */
.story-overflow__tab {
  position: absolute;
  top: -1px;
  left: 43px;
  width: 25px;
  height: 3px;
  background: var(--thread-600, #a43b2c);
  border-radius: 0 0 2px 2px;
  opacity: 0.82;
}

.story-overflow__copy {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 1px;
  text-align: left;
}

.story-overflow__eyebrow {
  color: rgba(52, 38, 25, 0.58);
  font-family: var(--font-mono);
  font-size: 8.5px;
  font-weight: 700;
  letter-spacing: 0.2em;
  line-height: 1.2;
}

.story-overflow__label {
  font-size: 14px;
  font-weight: 700;
  letter-spacing: 0.02em;
  line-height: 1.45;
  text-shadow: 0 1px 0 rgba(255, 247, 220, 0.5);
}

.story-overflow__go {
  display: grid;
  width: 25px;
  height: 25px;
  flex: 0 0 auto;
  place-items: center;
  color: var(--paper-50, #fff8e8);
  background: var(--thread-600, #a43b2c);
  border-radius: 50%;
  box-shadow:
    inset 0 1px 0 rgba(255, 233, 204, 0.28),
    0 1px 2px rgba(59, 26, 12, 0.34);
  transition: transform 180ms var(--ease-paper);
}

.story-overflow__go svg {
  width: 17px;
  height: 17px;
}

.story-overflow__go path {
  stroke: currentColor;
  stroke-width: 1.9;
  stroke-linecap: round;
  stroke-linejoin: round;
}

.story-overflow:hover,
.story-overflow:focus-visible {
  z-index: 1;
  box-shadow:
    inset 0 1px 0 rgba(255, 252, 238, 0.74),
    2px 2px 0 -1px rgba(242, 224, 185, 0.98),
    4px 4px 0 -2px rgba(205, 173, 117, 0.96),
    0 11px 16px -7px rgba(26, 13, 4, 0.62),
    0 24px 34px -20px rgba(20, 10, 3, 0.7);
  filter: brightness(1.025);
  transform: rotate(0deg) translateY(-3px);
}

.story-overflow:hover .story-overflow__go,
.story-overflow:focus-visible .story-overflow__go {
  transform: translateX(2px);
}

.story-overflow:active {
  transform: rotate(0deg) translateY(0);
}

.story-overflow:focus-visible {
  outline: 2px solid var(--ink-900, #2d241b);
  outline-offset: 4px;
}

@media (max-width: 767px) {
  .story-overflow {
    min-height: 44px;
    gap: 8px;
    padding: 6px 10px 6px 29px;
  }

  .story-overflow::before {
    left: 10px;
    width: 8px;
    height: 8px;
  }

  .story-overflow__tab {
    left: 37px;
  }

  .story-overflow__eyebrow {
    font-size: 7.5px;
  }

  .story-overflow__label {
    font-size: 12px;
  }

  .story-overflow__go {
    width: 22px;
    height: 22px;
  }

  .story-overflow__go svg {
    width: 15px;
    height: 15px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .story-overflow,
  .story-overflow__go {
    transition: none;
  }
}
</style>
