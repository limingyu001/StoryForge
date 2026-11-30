<template>
  <span class="brand-mark" aria-hidden="true">
    <svg viewBox="0 0 32 32" fill="none">
      <rect
        x="4.5"
        y="7.5"
        width="23"
        height="17"
        rx="4"
        stroke="currentColor"
        stroke-width="1.4"
      />
      <path d="M10 8v16M22 8v16" stroke="currentColor" stroke-opacity=".3" stroke-width="1" />
      <path d="m14.2 12.4 6.2 3.6-6.2 3.6z" fill="currentColor" />
    </svg>
  </span>
</template>

<style scoped>
.brand-mark {
  display: grid;
  width: 38px;
  height: 38px;
  flex: 0 0 auto;
  place-items: center;
  border: 1px solid rgba(237, 139, 85, 0.35);
  border-radius: 11px;
  color: var(--ember);
  background:
    linear-gradient(145deg, rgba(237, 139, 85, 0.16), transparent 65%),
    #121318;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.08);
}

.brand-mark svg {
  width: 26px;
  height: 26px;
}
</style>