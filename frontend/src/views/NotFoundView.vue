<script setup lang="ts">
import { ArrowLeft } from '@element-plus/icons-vue'
</script>

<template>
  <section class="not-found">
    <span class="nf-ghost" aria-hidden="true">404</span>

    <div class="nf-card">
      <div class="nf-card-head">
        <p class="nf-kicker">404 / NOT FOUND</p>
        <span class="nf-mark" aria-hidden="true">?</span>
      </div>

      <h1>没找到你想看的内容。</h1>
      <p class="nf-lede">
        页面可能被移动了，或者这个项目从来没有存在过。<br />
        回到工作台，继续看看别的故事吧。
      </p>

      <RouterLink to="/" custom v-slot="{ navigate }">
        <button type="button" class="nf-btn" @click="navigate">
          <el-icon><ArrowLeft /></el-icon>
          回到我的项目
        </button>
      </RouterLink>
    </div>
  </section>
</template>

<style scoped>
/* Gether Bold UI：纸白 + 墨黑 + 单一主色，0 圆角、2px 硬边、偏移硬阴影。 */
.not-found {
  --bold-ink: #0a0a0a;
  --bold-paper: #f3f0e4;
  --bold-panel: #fffdf4;
  --bold-mono: "Courier New", ui-monospace, SFMono-Regular, Menlo, monospace;
  --bold-display: "Unbounded", "Arial Black", "Noto Sans SC", "PingFang SC", "Microsoft YaHei",
    sans-serif;
  --bold-body: "Noto Sans SC", "PingFang SC", "Microsoft YaHei", system-ui, sans-serif;
  --bold-ease: cubic-bezier(0.2, 0.8, 0.2, 1);

  position: relative;
  display: flex;
  overflow: hidden;
  min-height: 72vh;
  align-items: center;
  flex-direction: column;
  justify-content: center;
  padding: 40px 20px;
  color: var(--bold-ink);
  font-family: var(--bold-body);
}

.nf-ghost {
  position: absolute;
  top: 50%;
  left: 50%;
  color: rgb(10 10 10 / 7%);
  font-family: var(--bold-display);
  font-size: clamp(200px, 30vw, 400px);
  font-weight: 900;
  letter-spacing: -0.08em;
  line-height: 1;
  transform: translate(-50%, -50%);
  pointer-events: none;
  user-select: none;
}

.nf-card {
  position: relative;
  width: min(560px, 100%);
  padding: 22px 22px 20px;
  background: var(--bold-panel);
  border: 2px solid var(--bold-ink);
  box-shadow: 8px 8px 0 var(--bold-ink);
}

.nf-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 18px;
  padding-bottom: 12px;
  border-bottom: 2px solid var(--bold-ink);
}

.nf-kicker {
  margin: 0;
  padding: 5px 8px;
  color: var(--bold-acid-text, #b3c4ff);
  background: var(--bold-ink);
  font-family: var(--bold-mono);
  font-size: 10px;
  font-weight: 800;
  letter-spacing: 0.18em;
  text-transform: uppercase;
}

.nf-mark {
  display: grid;
  width: 28px;
  height: 28px;
  place-items: center;
  color: #fff;
  background: var(--bold-red, #ff3b30);
  border: 2px solid var(--bold-ink);
  font-family: var(--bold-display);
  font-size: 16px;
  font-weight: 900;
  line-height: 1;
}

.not-found h1 {
  margin: 0;
  color: var(--bold-ink);
  font-family: var(--bold-display);
  font-size: clamp(30px, 4.6vw, 48px);
  font-weight: 900;
  letter-spacing: -0.04em;
  line-height: 1.05;
  text-wrap: balance;
}

.nf-lede {
  margin: 14px 0 22px;
  color: var(--bold-muted, #5f5f57);
  font-size: 13px;
  line-height: 1.9;
}

.nf-btn {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-height: 42px;
  padding: 0 18px;
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border: 2px solid var(--bold-ink);
  box-shadow: 4px 4px 0 var(--bold-ink);
  font-family: var(--bold-display);
  font-size: 13px;
  font-weight: 900;
  letter-spacing: 0.02em;
  cursor: pointer;
  transition:
    transform 0.16s var(--bold-ease),
    box-shadow 0.16s var(--bold-ease),
    background-color 0.16s var(--bold-ease),
    color 0.16s var(--bold-ease);
}

.nf-btn:hover {
  color: var(--bold-paper);
  background: var(--bold-ink);
  box-shadow: 6px 6px 0 var(--bold-ink);
  transform: translate(-2px, -2px);
}

.nf-btn:active {
  box-shadow: none;
  transform: translate(2px, 2px);
}

.nf-btn :deep(.el-icon) {
  font-size: 15px;
}

@media (prefers-reduced-motion: reduce) {
  .nf-btn {
    transition: none;
  }
}
</style>
