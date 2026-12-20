<script setup lang="ts">
import { computed } from 'vue'
import type { CSSProperties } from 'vue'

import { assetUrl } from '@/utils/storyWallAssets'
import type { CaptionSpec, SlotBox, ThreadSpec, WallLayout } from '@/utils/storyWallLayouts'

/**
 * 故事墙的「设计画布」。
 *
 * 本身没有背景，只负责把版式表里的设计坐标变成 DOM 位置：整块画布按 `scale`
 * 等比缩放，墙上所有东西（便签、贴图、红线、批注）的尺寸和位置都跟着同一个比例走，
 * 所以同一个项目数量在任何窗口尺寸下构图完全一样。
 *
 * 软木板纹理铺在外层页面上，这里保持透明，也不裁剪——便签旋转后可以探出画布边缘。
 */

const props = defineProps<{
  layout: WallLayout
  scale: number
  /** 可选：已经解析成真实项目文案的批注；不传时沿用版式表里的静态文字。 */
  captions?: CaptionSpec[]
}>()

const resolvedCaptions = computed(() => props.captions ?? props.layout.captions)

/**
 * 墙上一个物件的定位。旋转角和层级走 CSS 变量，不直接写 transform / z-index，
 * 这样便签自己的 hover 仍然能接管 transform（扶正、抬起）。
 */
function boxStyle(box: SlotBox): CSSProperties {
  return {
    left: `${box.x}px`,
    top: `${box.y}px`,
    width: `${box.w}px`,
    height: `${box.h}px`,
    '--box-rot': `${box.rotate}deg`,
    '--box-z': String(box.z ?? 2),
  }
}

function decorStyle(item: WallLayout['decor'][number]): CSSProperties {
  const transform = [item.flipX ? 'scaleX(-1)' : '', item.rotate ? `rotate(${item.rotate}deg)` : '']
    .filter(Boolean)
    .join(' ')
  return {
    left: `${item.x}px`,
    top: `${item.y}px`,
    width: `${item.w}px`,
    opacity: item.opacity ?? 1,
    zIndex: item.z ?? 1,
    transform: transform || 'none',
  }
}

/**
 * 把一串锚点连成一根自然下垂的红线：用 Catmull-Rom 样条让线在每个锚点处都是圆滑的，
 * 再把每段的两个控制点一起往下压 `sag`，线就有了重量。
 */
function threadPath(thread: ThreadSpec): string {
  const pts = thread.points
  if (pts.length < 2) return ''
  const sag = thread.sag ?? 12
  const at = (i: number) => pts[Math.max(0, Math.min(pts.length - 1, i))] as [number, number]
  let d = `M ${pts[0][0]} ${pts[0][1]}`
  for (let i = 0; i < pts.length - 1; i++) {
    const p0 = at(i - 1)
    const p1 = at(i)
    const p2 = at(i + 1)
    const p3 = at(i + 2)
    const c1x = p1[0] + (p2[0] - p0[0]) / 6
    const c1y = p1[1] + (p2[1] - p0[1]) / 6 + sag
    const c2x = p2[0] - (p3[0] - p1[0]) / 6
    const c2y = p2[1] - (p3[1] - p1[1]) / 6 + sag
    d += ` C ${c1x.toFixed(1)} ${c1y.toFixed(1)}, ${c2x.toFixed(1)} ${c2y.toFixed(1)}, ${p2[0]} ${p2[1]}`
  }
  return d
}

</script>

<template>
  <div
    class="wall-canvas"
    :style="{
      width: `${layout.width}px`,
      height: `${layout.height}px`,
      transform: `scale(${scale})`,
    }"
  >
    <!-- 红线：一根线一层，`z` 决定它走在便签背后还是压在纸面上 -->
    <svg
      v-for="(thread, index) in layout.threads ?? []"
      :key="`thread-${index}`"
      class="wall-threads"
      :style="{ zIndex: thread.z ?? 1 }"
      :viewBox="`0 0 ${layout.width} ${layout.height}`"
      aria-hidden="true"
      focusable="false"
    >
      <path
        class="wall-thread"
        :d="threadPath(thread)"
        :stroke-width="thread.width ?? 2.4"
        :opacity="thread.opacity ?? 1"
      />
    </svg>

    <!-- 装饰贴图：只是点缀，图片缺失时直接不渲染，也不拦截点击 -->
    <template v-for="(item, index) in layout.decor" :key="`decor-${index}`">
      <img
        v-if="assetUrl(item.asset)"
        class="wall-decor"
        :src="assetUrl(item.asset) ?? ''"
        :style="decorStyle(item)"
        alt=""
        aria-hidden="true"
        draggable="false"
      />
    </template>

    <!-- 直接写在板子上的手写批注 -->
    <p
      v-for="(caption, index) in resolvedCaptions"
      :key="`caption-${index}`"
      class="wall-caption"
      :style="{
        left: `${caption.x}px`,
        top: `${caption.y}px`,
        transform: caption.rotate ? `rotate(${caption.rotate}deg)` : undefined,
        fontSize: `${caption.size ?? 24}px`,
        zIndex: caption.z,
      }"
    >
      {{ caption.text ?? '' }}
    </p>

    <slot :box-style="boxStyle" />
  </div>
</template>

<style scoped>
.wall-canvas {
  position: absolute;
  top: 0;
  left: 0;
  transform-origin: 0 0;
}

.wall-threads {
  position: absolute;
  inset: 0;
  z-index: 1;
  width: 100%;
  height: 100%;
  overflow: visible;
  pointer-events: none;
}

.wall-thread {
  fill: none;
  stroke: var(--thread-600);
  stroke-linecap: round;
  stroke-linejoin: round;
  filter: drop-shadow(0 1px 1px rgba(40, 20, 8, 0.4));
}

.wall-decor {
  position: absolute;
  height: auto;
  pointer-events: none;
  user-select: none;
  /* 贴图贴在软木板上的一点点投影，别太重，别抢便签的阴影 */
  filter: drop-shadow(0 3px 3px rgba(28, 14, 4, 0.3));
}

.wall-caption {
  position: absolute;
  z-index: 1;
  color: rgba(35, 28, 22, 0.84);
  font-family: var(--wall-hand);
  line-height: 1.2;
  white-space: nowrap;
  text-shadow: 0 1px 0 rgba(255, 240, 210, 0.18);
  pointer-events: none;
}
</style>
