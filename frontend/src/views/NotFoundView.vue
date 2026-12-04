<script setup lang="ts">
import { ArrowLeft } from '@element-plus/icons-vue'
</script>

<template>
  <section class="not-found">
    <span class="ghost-code" aria-hidden="true">404</span>
    <p class="eyebrow">这一页走丢了</p>
    <h1>没找到你想看的内容。</h1>
    <p class="not-found-lede">
      页面可能被移动了，或者这个项目从来没有存在过。<br />
      回到工作台，继续看看别的故事吧。
    </p>
    <RouterLink to="/" custom v-slot="{ navigate }">
      <el-button type="primary" class="not-found-button" @click="navigate">
        <el-icon><ArrowLeft /></el-icon>
        回到我的项目
      </el-button>
    </RouterLink>
  </section>
</template>

<style scoped>
.not-found {
  position: relative;
  display: flex;
  overflow: hidden;
  min-height: 70vh;
  align-items: center;
  flex-direction: column;
  justify-content: center;
  padding: 48px 20px;
  text-align: center;
}

.ghost-code {
  position: absolute;
  top: 50%;
  left: 50%;
  color: #e9efea;
  font-family: var(--font-display);
  font-size: clamp(200px, 32vw, 420px);
  font-weight: 700;
  letter-spacing: -0.08em;
  line-height: 1;
  transform: translate(-50%, -50%);
  pointer-events: none;
  user-select: none;
}

.not-found h1 {
  position: relative;
  margin-top: 14px;
  font-family: var(--font-display);
  font-size: clamp(30px, 4.6vw, 48px);
  font-weight: 700;
  letter-spacing: -0.03em;
  line-height: 1.25;
}

.not-found-lede {
  position: relative;
  margin: 14px 0 24px;
  color: var(--muted);
  font-size: 13px;
  line-height: 1.9;
}

.not-found-button {
  position: relative;
}
</style>