<script setup lang="ts">
import { ArrowLeft } from '@element-plus/icons-vue'
</script>

<template>
  <section class="not-found">
    <span class="ghost-code" aria-hidden="true">404</span>
    <p class="eyebrow">Lost frame / 404</p>
    <h1>这一帧不在时间线上。</h1>
    <p class="not-found-lede">
      页面可能已被移动，或者这个项目从未存在。<br />
      回到工作台，继续寻找你的故事。
    </p>
    <RouterLink to="/" custom v-slot="{ navigate }">
      <el-button type="primary" class="not-found-button" @click="navigate">
        <el-icon><ArrowLeft /></el-icon>
        返回项目工作台
      </el-button>
    </RouterLink>
    <span class="frame-code">SF / END OF SEQUENCE</span>
  </section>
</template>

<style scoped>
.not-found {
  position: relative;
  display: flex;
  overflow: hidden;
  min-height: 72vh;
  align-items: center;
  flex-direction: column;
  justify-content: center;
  padding: 50px 20px;
  text-align: center;
}

.ghost-code {
  position: absolute;
  top: 50%;
  left: 50%;
  color: rgba(255, 255, 255, 0.024);
  font-family: var(--font-display);
  font-size: clamp(220px, 36vw, 520px);
  font-weight: 700;
  letter-spacing: -0.09em;
  line-height: 1;
  transform: translate(-50%, -50%);
  pointer-events: none;
  user-select: none;
}

.not-found h1 {
  position: relative;
  margin-top: 18px;
  font-family: var(--font-display);
  font-size: clamp(32px, 5vw, 58px);
  font-weight: 600;
  letter-spacing: -0.035em;
  line-height: 1.15;
}

.not-found-lede {
  position: relative;
  margin: 16px 0 26px;
  color: var(--muted);
  font-size: 12px;
  line-height: 1.9;
}

.not-found-button {
  position: relative;
}

.frame-code {
  position: relative;
  margin-top: 55px;
  color: #404349;
  font-family: var(--font-mono);
  font-size: 7px;
  letter-spacing: 0.14em;
}
</style>