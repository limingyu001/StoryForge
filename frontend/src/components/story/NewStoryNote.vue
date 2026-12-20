<script setup lang="ts">
import { computed } from 'vue'

import WallNoteSticker from '@/components/story/WallNoteSticker.vue'
import type { NewNoteSpec } from '@/utils/storyWallLayouts'

/**
 * 「开始新故事」便签。
 *
 * 位置、尺寸、旋转角都由版式表给出（外层 .wall-slot 负责定位），这里只管纸面本身
 * 和内容；旋转角走 --box-rot，hover 时才能「扶正」而不是被外层 transform 覆盖。
 *
 * 所有项目数量共用同一套暖白纸面、纸纹、折角与阴影；版式只决定内容怎么排：
 *   hero    —— 空墙或宽版里的主角：墨印章 + 「开始新故事」+ 圈加号 + 说明 + 票根编号
 *   compact —— 有项目时的小字条：场记板速写 + 「开始新故事」+ 圈加号 + 一句说明
 */

const props = defineProps<{
  spec: NewNoteSpec
}>()

const compact = computed(() => props.spec.variant === 'compact')

const emit = defineEmits<{ (event: 'create'): void }>()
</script>

<template>
  <button
    v-if="compact"
    type="button"
    class="new-note new-note--compact"
    @click="emit('create')"
  >
    <WallNoteSticker :spec="spec.sticker" />
    <span class="new-note__fold" aria-hidden="true"></span>

    <span class="new-note__kicker">NEW STORY</span>

    <span class="new-note__clapper" aria-hidden="true">
      <svg viewBox="0 0 96 78" fill="none">
        <path
          d="M14.6 30.6c21.5-1.8 44.5-2.6 67.9-2.8.8 0 1.2.5 1.2 1.2-.1 9.6-.4 19.2-1 28.8-.1.7-.5 1.1-1.2 1.1-21.5.6-43 .7-64.4.2-.8 0-1.2-.4-1.3-1.2-.6-9-.8-18-.6-27 0-.4.2-.7.4-.7Z"
        />
        <path
          d="M12.6 13.6c24.4-3 47.4-5 72.4-6.4.5-.1.8.1.9.6l1.5 8.8c.1.6-.1 1-.7 1.1-24 2.6-47.4 5-70.6 7.2-.5 0-.8-.2-.9-.7l-1.8-9.3c-.2-.5-.2-.9.2-1.3Z"
        />
        <path d="M27.4 11.6c2.6 2.6 4.6 5.4 6.2 8.8" />
        <path d="M44.4 9.7c2.6 2.6 4.5 5.5 6 8.8" />
        <path d="M61.4 8c2.5 2.6 4.3 5.6 5.8 8.6" />
        <path
          class="new-note__clapper-play"
          d="M40.4 39.4c5.6 2.4 11 4.7 16.4 7.2.5.2.5.9 0 1.2-5.2 3-10.2 5.6-15.2 8.4-.6.3-1.2 0-1.2-.7-.3-5.4-.4-10.6-.4-15.6 0-.5.2-.7.4-.5Z"
        />
        <path d="M6.6 25.4l-3.2 2.2M90 33.4l3.6 1.2" />
      </svg>
    </span>

    <strong class="new-note__title">开始新故事</strong>

    <span class="new-note__plus" aria-hidden="true">
      <svg viewBox="0 0 36 36" fill="none">
        <circle cx="18" cy="18" r="15.4" />
        <path d="M18 10.4c.4 4.9.6 9.8.5 15.2M10.4 18.2c4.9-.3 9.8-.4 15.2-.4" />
      </svg>
    </span>

    <span class="new-note__sub">从一句话开始，生成你的故事板</span>
  </button>

  <button v-else type="button" class="new-note" @click="emit('create')">
    <WallNoteSticker :spec="spec.sticker" />
    <span class="new-note__fold" aria-hidden="true"></span>

    <span class="new-note__kicker">NEW STORY <i aria-hidden="true">·</i> 新故事</span>

    <span class="new-note__seal" aria-hidden="true">
      <svg viewBox="0 0 36 36" fill="none">
        <path d="M18 7.6c.7 6.9 1 13.8.9 21" />
        <path d="M7.4 18.9c7-.6 14.2-.8 21.2-.9" />
      </svg>
    </span>

    <strong class="new-note__title">开始新故事</strong>

    <span class="new-note__plus" aria-hidden="true">
      <svg viewBox="0 0 36 36" fill="none">
        <circle cx="18" cy="18" r="15.4" />
        <path d="M18 10.4c.4 4.9.6 9.8.5 15.2M10.4 18.2c4.9-.3 9.8-.4 15.2-.4" />
      </svg>
    </span>

    <span class="new-note__sub">一句话，一段素材，把第一张便签钉上墙。</span>

    <span class="new-note__foot" aria-hidden="true">
      <span>NO. 001</span>
      <i class="new-note__foot-rule"></i>
      <span>TAKE ONE</span>
    </span>
  </button>
</template>

<style scoped>
.new-note {
  /* 新建入口的共用纸色：与 1、2 个项目时的暖白便签一致。 */
  --new-note-paper: #f7efdb;
  --new-note-paper-light: #fcf5e4;
  --new-note-paper-mid: #f6ecd4;
  --new-note-paper-shade: #eee0c0;
  --new-note-fold-light: #fdf7e6;
  --new-note-fold-mid: #f0e5c8;
  --new-note-fold-edge: #ddcda3;

  position: relative;
  display: flex;
  width: 100%;
  height: 100%;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 52px 42px 30px;
  color: var(--ink-900);
  background-color: var(--new-note-paper);
  background-image:
    radial-gradient(120% 90% at 18% 0%, rgba(255, 255, 255, 0.6), transparent 58%),
    linear-gradient(
      166deg,
      var(--new-note-paper-light) 0%,
      var(--new-note-paper-mid) 52%,
      var(--new-note-paper-shade) 100%
    );
  border: 1px solid rgba(110, 86, 48, 0.34);
  border-radius: 3px;
  box-shadow:
    inset 0 1px 0 rgba(255, 252, 240, 0.7),
    0 1px 1px rgba(35, 28, 22, 0.22),
    0 14px 20px -12px rgba(46, 28, 12, 0.5),
    0 30px 50px -26px rgba(32, 18, 6, 0.55);
  font: inherit;
  text-align: center;
  cursor: pointer;
  transform: rotate(var(--box-rot, 0deg));
  transform-origin: 50% 0;
  transition:
    transform 200ms var(--ease-paper),
    box-shadow 200ms var(--ease-paper);
}

/* 纸纹 */
.new-note::after {
  position: absolute;
  inset: 0;
  border-radius: inherit;
  background-image: var(--grain);
  background-size: 160px 160px;
  content: "";
  mix-blend-mode: multiply;
  opacity: 0.055;
  pointer-events: none;
}

/* 右下角翘起的一折：折起来的是背面，沿用同一套暖白纸色 */
.new-note__fold {
  position: absolute;
  right: 0;
  bottom: 0;
  width: 46px;
  height: 46px;
  border-bottom-right-radius: 2px;
  background: linear-gradient(
    135deg,
    rgba(35, 28, 22, 0) 49.2%,
    rgba(80, 60, 24, 0.22) 49.6%,
    var(--new-note-fold-light) 50.4%,
    var(--new-note-fold-mid) 76%,
    var(--new-note-fold-edge) 100%
  );
  filter: drop-shadow(-2px -2px 2px rgba(60, 40, 10, 0.28));
  pointer-events: none;
}

/* hover：像手把便签扶正、抬起来一点 */
.new-note:hover,
.new-note:focus-visible {
  box-shadow:
    inset 0 1px 0 rgba(255, 252, 240, 0.76),
    0 2px 3px rgba(35, 28, 22, 0.2),
    0 22px 30px -14px rgba(46, 28, 12, 0.52),
    0 40px 64px -30px rgba(32, 18, 6, 0.58);
  transform: rotate(calc(var(--box-rot, 0deg) * 0.35)) translateY(-5px) scale(1.015);
}

.new-note__kicker {
  display: flex;
  align-items: center;
  gap: 10px;
  color: rgba(35, 28, 22, 0.64);
  font-family: var(--font-mono);
  font-size: 11.5px;
  letter-spacing: 0.26em;
}

.new-note__kicker::before,
.new-note__kicker::after {
  width: 26px;
  height: 1px;
  background: rgba(35, 28, 22, 0.3);
  content: "";
}

.new-note__kicker i {
  font-style: normal;
  opacity: 0.55;
}

/* 墨印章：一块略歪的墨块，中间是手写的加号，右下错出一道朱红 */
.new-note__seal {
  display: grid;
  width: 68px;
  height: 68px;
  margin: 20px 0 16px;
  place-items: center;
  color: var(--paper-50);
  background: linear-gradient(155deg, #2d241b 0%, #1b1510 100%);
  border-radius: 5px;
  box-shadow:
    5px 5px 0 var(--thread-600),
    inset 0 0 0 1px rgba(255, 240, 210, 0.1);
  transform: rotate(-3deg);
}

.new-note__seal svg {
  width: 38px;
  height: 38px;
}

.new-note__seal path {
  stroke: currentColor;
  stroke-width: 3.4;
  stroke-linecap: round;
}

.new-note__title {
  font-family: var(--font-display);
  font-size: 48px;
  font-weight: 700;
  line-height: 1.16;
  letter-spacing: 0.02em;
  text-shadow: 0 1px 0 rgba(255, 250, 230, 0.45);
}

.new-note__sub {
  max-width: 320px;
  margin-top: 14px;
  color: rgba(35, 28, 22, 0.72);
  font-size: 15.5px;
  line-height: 1.8;
  letter-spacing: 0.02em;
}

/* 票根编号：小小一行，只在近处才看得清 */
.new-note__foot {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 24px;
  color: rgba(35, 28, 22, 0.48);
  font-family: var(--font-mono);
  font-size: 10px;
  letter-spacing: 0.24em;
}

.new-note__foot-rule {
  width: 30px;
  height: 1px;
  background: rgba(35, 28, 22, 0.26);
}

/* ---------- compact：有项目时的小字条，只调整排版与折角尺寸 ---------- */

.new-note--compact {
  padding: 46px 26px 24px;
}

.new-note--compact .new-note__fold {
  width: 36px;
  height: 36px;
}

.new-note--compact .new-note__kicker {
  gap: 8px;
  font-size: 10.5px;
  letter-spacing: 0.24em;
}

.new-note--compact .new-note__kicker::before,
.new-note--compact .new-note__kicker::after {
  width: 20px;
}

.new-note__clapper {
  display: block;
  width: 94px;
  margin: 10px 0 4px;
}

.new-note__clapper svg {
  display: block;
  width: 100%;
  height: auto;
  overflow: visible;
  fill: none;
  stroke: var(--ink-900);
  stroke-width: 2.2;
  stroke-linecap: round;
  stroke-linejoin: round;
}

.new-note__clapper .new-note__clapper-play {
  fill: var(--thread-600);
  stroke: none;
}

.new-note--compact .new-note__title {
  font-size: 34px;
  letter-spacing: 0.08em;
  text-indent: 0.08em;
}

.new-note__plus {
  display: block;
  width: 34px;
  height: 34px;
  margin-top: 6px;
  color: var(--ink-900);
  transition: color 160ms var(--ease-paper);
}

.new-note__plus svg {
  display: block;
  width: 100%;
  height: 100%;
  fill: none;
  stroke: currentColor;
  stroke-width: 2;
  stroke-linecap: round;
}

.new-note:hover .new-note__plus {
  color: var(--thread-600);
}

.new-note--compact .new-note__sub {
  max-width: 240px;
  margin-top: 10px;
  font-size: 13px;
  line-height: 1.7;
  letter-spacing: 0.02em;
}
</style>
