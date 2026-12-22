<script setup lang="ts">
/**
 * 手绘风八齿齿轮：纸墨线稿，不依赖任何图标库。
 * 外轮廓与中心圆孔分开画，齿距/半径带一点手工抖动，整体轻微倾斜。
 */
</script>

<template>
  <svg
    class="settings-gear"
    viewBox="0 0 32 32"
    fill="none"
    stroke="currentColor"
    stroke-width="1.9"
    stroke-linecap="round"
    stroke-linejoin="round"
    aria-hidden="true"
    focusable="false"
  >
    <g transform="rotate(-2 16 16)">
      <path
        d="M13.2 7.3 L13.7 3.5 A12.7 12.7 0 0 1 17.8 3.4 L18.4 7.2 Q19.4 7.7 20.5 7.8 L23.3 5.9 A12.5 12.5 0 0 1 26.3 8.9 L24.3 11.7 Q24.5 12.5 24.7 13.4 L28.6 13.9 A12.8 12.8 0 0 1 28.6 17.9 L24.8 18.5 Q24.3 19.5 24.2 20.5 L26 23.3 A12.4 12.4 0 0 1 23 26.2 L20.3 24.3 Q19.5 24.5 18.7 24.8 L18.3 28.4 A12.6 12.6 0 0 1 14.1 28.5 L13.5 24.9 Q12.6 24.4 11.5 24.3 L8.6 26.3 A12.7 12.7 0 0 1 5.5 23.2 L7.7 20.3 Q7.5 19.5 7.3 18.7 L3.7 18.1 A12.4 12.4 0 0 1 3.7 14.1 L7.2 13.5 Q7.7 12.5 7.9 11.5 L5.8 8.5 A12.7 12.7 0 0 1 8.9 5.6 L11.8 7.7 Q12.5 7.6 13.2 7.3 Z"
      />
      <path
        d="M16.1 12.7 C17.9 12.65 19.25 14.05 19.25 15.95 C19.3 17.85 17.85 19.2 15.95 19.25 C14.1 19.3 12.8 17.95 12.75 16.05 C12.7 14.2 14.2 12.8 16.1 12.7 Z"
      />
    </g>
  </svg>
</template>

<style scoped>
.settings-gear {
  display: block;
  width: 21px;
  height: 21px;
  fill: none;
  overflow: visible;
}
</style>
