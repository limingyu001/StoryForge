<template>
  <span class="brand-mark" aria-hidden="true">
    <svg viewBox="0 0 32 32" fill="none">
      <rect
        x="4.5"
        y="7.5"
        width="23"
        height="17"
        rx="4.5"
        stroke="currentColor"
        stroke-width="1.6"
      />
      <path d="M10 8v16M22 8v16" stroke="currentColor" stroke-opacity=".45" stroke-width="1" />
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
  border: 1px solid #d8e9e0;
  border-radius: 12px;
  color: #ffffff;
  background: var(--ember);
  box-shadow: 0 4px 12px rgba(76, 140, 116, 0.18);
}

.brand-mark svg {
  width: 25px;
  height: 25px;
}
</style>