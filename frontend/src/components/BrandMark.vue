<template>
  <span class="brand-mark" aria-hidden="true">
    <svg viewBox="0 0 32 32" fill="none">
      <rect
        x="4.5"
        y="7.5"
        width="23"
        height="17"
        stroke="currentColor"
        stroke-width="2"
      />
      <path d="M10 8v16M22 8v16" stroke="currentColor" stroke-opacity=".45" stroke-width="1" />
      <path d="m14.2 12.4 6.2 3.6-6.2 3.6z" fill="currentColor" />
    </svg>
  </span>
</template>

<style scoped>
/* Gether Bold UI：0 圆角、acid 主色方块 + 墨黑硬边 */
.brand-mark {
  display: grid;
  width: 38px;
  height: 38px;
  flex: 0 0 auto;
  place-items: center;
  border: 2px solid var(--bold-ink, #0a0a0a);
  border-radius: 0;
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  box-shadow: 3px 3px 0 var(--bold-ink, #0a0a0a);
}

.brand-mark svg {
  width: 24px;
  height: 24px;
}
</style>
