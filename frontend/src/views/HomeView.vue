<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

import CreateProjectDialog from '@/components/CreateProjectDialog.vue'
import ModelKeyNotice from '@/components/settings/ModelKeyNotice.vue'
import NewStoryNote from '@/components/story/NewStoryNote.vue'
import StoryDesk from '@/components/story/StoryDesk.vue'
import StoryNote from '@/components/story/StoryNote.vue'
import StoryWallCanvas from '@/components/story/StoryWallCanvas.vue'
import StoryWallDebugPanel from '@/components/story/StoryWallDebugPanel.vue'
import StoryWallDebugPlaceholder from '@/components/story/StoryWallDebugPlaceholder.vue'
import StoryWallOverflow from '@/components/story/StoryWallOverflow.vue'
import { useStoryWallDebug } from '@/components/story/useStoryWallDebug'
import { useProjectStore } from '@/stores/projects'
import type { Project } from '@/types/project'
import { CORK_TEXTURE_URL } from '@/utils/storyWallAssets'
import { buildWallMemoTexts, captionText } from '@/utils/storyWallCopy'
import {
  fitWallScale,
  getWallOverflowCount,
  MAX_WALL_NOTES,
  pickWallPlan,
} from '@/utils/storyWallLayouts'

const store = useProjectStore()
const router = useRouter()

const showCreateDialog = ref(false)

/** 软木板可用区域（已扣掉内边距），用来决定用横版还是竖版构图、以及缩放多少。 */
const stageEl = ref<HTMLElement | null>(null)
const stageWidth = ref(0)
const stageHeight = ref(0)
let resizeObserver: ResizeObserver | undefined

function measure(): void {
  const el = stageEl.value
  if (!el) return
  const style = window.getComputedStyle(el)
  const paddingX = Number.parseFloat(style.paddingLeft) + Number.parseFloat(style.paddingRight)
  const paddingY = Number.parseFloat(style.paddingTop) + Number.parseFloat(style.paddingBottom)
  stageWidth.value = Math.max(0, el.clientWidth - (Number.isFinite(paddingX) ? paddingX : 0))
  stageHeight.value = Math.max(0, el.clientHeight - (Number.isFinite(paddingY) ? paddingY : 0))
}

watch(
  stageEl,
  (el) => {
    resizeObserver?.disconnect()
    resizeObserver = undefined
    if (!el) return
    measure()
    if (typeof ResizeObserver !== 'undefined') {
      resizeObserver = new ResizeObserver(() => measure())
      resizeObserver.observe(el)
    }
  },
  { flush: 'post' },
)

onBeforeUnmount(() => resizeObserver?.disconnect())

onMounted(() => {
  void store.loadProjects()
})

const projects = computed(() => store.projects)
const isEmpty = computed(() => projects.value.length === 0)
const firstLoading = computed(() => store.loadingProjects && projects.value.length === 0)

/**
 * debug 预览只改变当前页面拿多少项目去查表和展示：不写 store、不发请求。
 * 真实加载中 / 加载失败仍由下面的 firstLoading / listError 分支优先处理。
 */
const wallDebug = useStoryWallDebug(projects, MAX_WALL_NOTES)
const debugEnabled = wallDebug.enabled
const debugSelectedCount = wallDebug.targetCount
const debugRealCount = wallDebug.realCount
const debugOptions = wallDebug.options
const selectDebugCount = wallDebug.select
const exitDebug = wallDebug.exit

/**
 * 墙上贴哪几张、怎么摆：完全由项目数量查表决定。
 * 超过已穷举的最大数量时，多出来的项目直接不显示。
 */
const plan = computed(() =>
  pickWallPlan(wallDebug.count.value, stageWidth.value, stageHeight.value),
)
const layout = computed(() => plan.value.layout)
const scale = computed(() =>
  fitWallScale(layout.value, stageWidth.value, stageHeight.value, plan.value.shape),
)
/** 竖版构图的画布通常比一屏高：按墙宽铺满后靠墙面向下滚动浏览。 */
const wallScrolls = computed(() => scale.value * layout.value.height > stageHeight.value + 1)
/** 超出版式表上限的真实项目不截断数据，只在桌面留一张小票根提示。 */
const hiddenProjectCount = computed(() => getWallOverflowCount(wallDebug.count.value))

/** 画布缩放后实际占多大；外面这层负责居中。 */
const frameStyle = computed(() => ({
  width: `${layout.value.width * scale.value}px`,
  height: `${layout.value.height * scale.value}px`,
}))

/** 当前实际挂到墙上的槽位；真实项目不足时 debug 用循环项目，零真实项目时用占位卡。 */
const visibleSlots = computed(() => wallDebug.slots.value.slice(0, plan.value.shown))
const visibleProjects = computed(() =>
  visibleSlots.value
    .map((slot) => slot.project)
    .filter((project): project is Project => project !== null),
)
const memoTexts = computed(() => buildWallMemoTexts(visibleProjects.value))
const resolvedCaptions = computed(() =>
  layout.value.captions.map((caption) => ({
    ...caption,
    text: captionText(caption, memoTexts.value),
  })),
)

function handleCreated(project: Project): void {
  void router.push({ name: 'project-detail', params: { projectId: project.id } })
}
</script>

<template>
  <div class="story-wall">
    <ModelKeyNotice />
    <div
      class="wall-stage"
      :style="{ backgroundImage: `url('${CORK_TEXTURE_URL}')` }"
    >
      <div ref="stageEl" class="wall-scroll" :class="{ 'wall-scroll--scroll': wallScrolls }">
        <p v-if="firstLoading" class="wall-loading" role="status">正在把故事钉上墙…</p>

        <section v-else-if="store.listError && isEmpty" class="wall-fault" role="alert">
          <span class="wall-fault__mark" aria-hidden="true">!</span>
          <div class="wall-fault__copy">
            <strong>故事墙没加载出来</strong>
            <p>{{ store.listError }}</p>
          </div>
          <button type="button" class="wall-fault__retry" @click="store.loadProjects()">重试</button>
        </section>

        <div v-else class="wall-frame" :style="frameStyle">
        <StoryWallCanvas :layout="layout" :scale="scale" :captions="resolvedCaptions">
          <template #default="{ boxStyle }">
            <header
              v-if="layout.heading"
              class="wall-heading"
              :class="{ 'wall-heading--tall': plan.shape === 'tall' }"
              :style="{ left: `${layout.heading.x}px`, top: `${layout.heading.y}px` }"
            >
              <p class="wall-eyebrow">
                <i class="wall-eyebrow__rule" aria-hidden="true"></i>
                <span class="wall-eyebrow__tag">STORY WALL</span>
                <span class="wall-eyebrow__sep" aria-hidden="true">/</span>
                <span class="wall-eyebrow__cn">导演墙</span>
              </p>
              <h1 class="wall-title">
                故事墙
                <svg
                  class="wall-title__brush"
                  viewBox="0 0 240 20"
                  preserveAspectRatio="none"
                  aria-hidden="true"
                >
                  <path d="M2 12.6C48 7.6 106 5 164 5.8c30 .4 54-.2 74-2.6.8-.2 1.4.4 1 1.2-2.2 3.4-26 7-56 8-48 1.4-100 1.2-149 4.8-.8.5-1.7-.1-1.4-1.1Z" />
                  <path class="wall-title__brush-accent" d="M24 17.4c44-2.2 94-2.8 142-1.8" />
                </svg>
              </h1>
              <p class="wall-lede">把镜头、灵感与节拍，钉在同一块板上。</p>
            </header>

            <div
              v-for="(slot, index) in visibleSlots"
              :key="slot.key"
              class="wall-slot"
              :style="boxStyle(layout.slots[index])"
            >
              <StoryNote v-if="slot.project" :project="slot.project" :spec="layout.slots[index]" />
              <StoryWallDebugPlaceholder
                v-else
                :label="`示例项目 ${String(index + 1).padStart(2, '0')}`"
              />
            </div>

            <div class="wall-slot" :style="boxStyle(layout.newNote)">
              <NewStoryNote :spec="layout.newNote" @create="showCreateDialog = true" />
            </div>

          </template>
        </StoryWallCanvas>
        </div>
      </div>
    </div>

    <StoryWallDebugPanel
      :enabled="debugEnabled"
      :selected-count="debugSelectedCount"
      :real-count="debugRealCount"
      :max-notes="MAX_WALL_NOTES"
      :options="debugOptions"
      @select="selectDebugCount"
      @exit="exitDebug"
    />

    <StoryDesk :layout-key="plan.key" :projects="projects" :overflowing="hiddenProjectCount > 0" />

    <div v-if="hiddenProjectCount > 0" class="wall-overflow-slot">
      <StoryWallOverflow :hidden-count="hiddenProjectCount" />
    </div>

    <CreateProjectDialog v-model="showCreateDialog" @created="handleCreated" />
  </div>
</template>

<style scoped>
.story-wall {
  /* 桌子高度：矮屏和手机上让位给墙面 */
  --desk-h: 150px;

  position: relative;
  display: flex;
  height: calc(100vh - var(--topbar-h) - var(--tabbar-h, 0px));
  height: calc(100dvh - var(--topbar-h) - var(--tabbar-h, 0px));
  flex-direction: column;
  /* 桌面道具会探出台面下沿：在这里裁掉，别让它们把整页撑出滚动条（右方、下方的「边边」） */
  overflow: hidden;
  overflow: clip;
  color: var(--ink-900);
}

/* ---------- 软木板 ---------- */

/* 墙面本体：只负责软木板纹理与光照/暗角。它不滚动，所以暗角不会跟着内容跑。
   真正的滚动发生在外层 .wall-scroll 上。 */
.wall-stage {
  position: relative;
  display: flex;
  min-height: 0;
  flex: 1 1 auto;
  flex-direction: column;
  overflow: hidden;
  background-color: var(--cork-500);
  background-repeat: repeat;
  background-position: center;
  background-size: 640px 640px;
}

/* 滚动容器：竖屏长画布在这里上下滚动；横屏内容一屏装得下，不滚动。 */
.wall-scroll {
  position: relative;
  z-index: 1;
  display: flex;
  min-height: 0;
  flex: 1 1 auto;
  align-items: center;
  justify-content: center;
  /* 留一圈余量：便签旋转后探出画布的角不会顶到裁切边 */
  padding: 26px 30px;
  overflow: auto;
  overscroll-behavior: contain;
  -webkit-overflow-scrolling: touch;
  scrollbar-width: none;
}

.wall-scroll::-webkit-scrollbar {
  display: none;
  width: 0;
  height: 0;
}

/* 竖屏长画布：从顶部开始、上下滚动浏览。
   flex 的 align-items:center 在内容溢出时会顶掉顶部（滚不到最上面），这里改成顶对齐。 */
.wall-scroll--scroll {
  align-items: flex-start;
  justify-content: center;
}

/* 墙面的受光与暗角：盖在纹理之上，不拦截点击。
   左上打一盏暖光、右上一抹反光、右下压暗，顶栏底下留一道浅浅的棚影。 */
.wall-stage::before {
  position: absolute;
  inset: 0;
  z-index: 0;
  background:
    radial-gradient(ellipse 78% 70% at 18% 4%, rgba(255, 236, 196, 0.36), transparent 58%),
    radial-gradient(ellipse 56% 52% at 84% 14%, rgba(255, 196, 128, 0.14), transparent 60%),
    radial-gradient(ellipse 70% 66% at 84% 96%, rgba(34, 18, 6, 0.46), transparent 66%),
    linear-gradient(180deg, rgba(20, 11, 4, 0.26) 0, rgba(20, 11, 4, 0) 64px);
  content: "";
  pointer-events: none;
}

/* 一层很淡的胶片颗粒，让整面墙更有质感 */
.wall-stage::after {
  position: absolute;
  inset: 0;
  z-index: 0;
  background-image: var(--grain);
  background-size: 170px 170px;
  content: "";
  mix-blend-mode: overlay;
  opacity: 0.14;
  pointer-events: none;
}

.wall-frame {
  position: relative;
  z-index: 1;
  flex: 0 0 auto;
  /* 用 margin:auto 居中：画布比可用区域大时仍然能滚到最左边和最上边 */
  margin: auto;
}

/* 超出穷举上限时，留在桌面中央的一张待取票根；在桌面道具之上，不遮挡墙上便签。 */
.wall-overflow-slot {
  position: absolute;
  bottom: 26px;
  left: 50%;
  z-index: 3;
  display: flex;
  justify-content: center;
  transform: translateX(-50%);
  pointer-events: none;
}

.wall-overflow-slot :deep(.story-overflow) {
  pointer-events: auto;
}

/* 墙上一个物件的定位槽：位置和层级来自版式表，旋转交给便签自己 */
.wall-slot {
  position: absolute;
  z-index: var(--box-z, 2);
}

/* ---------- 标题 ---------- */

.wall-heading {
  position: absolute;
  z-index: 1;
  width: max-content;
  pointer-events: none;
}

.wall-eyebrow {
  display: flex;
  align-items: center;
  gap: 10px;
  color: rgba(35, 28, 22, 0.7);
  font-family: var(--font-mono);
  font-size: 11px;
  letter-spacing: 0.2em;
  text-transform: uppercase;
}

.wall-eyebrow__rule {
  width: 28px;
  height: 2px;
  background: var(--thread-600);
  border-radius: 2px;
  transform: rotate(-1.5deg);
}

.wall-eyebrow__tag {
  color: var(--ink-900);
  font-weight: 700;
  letter-spacing: 0.24em;
}

.wall-eyebrow__sep {
  opacity: 0.4;
}

.wall-eyebrow__cn {
  font-family: var(--font-display);
  font-size: 13px;
  font-weight: 600;
  letter-spacing: 0.34em;
}

.wall-title {
  position: relative;
  display: inline-block;
  margin-top: 10px;
  font-family: var(--font-display);
  font-size: 76px;
  font-weight: 900;
  line-height: 0.98;
  letter-spacing: 0.01em;
  text-shadow:
    0 1px 0 rgba(255, 244, 221, 0.36),
    0 3px 22px rgba(30, 16, 4, 0.26);
}

/* 标题下面那道手写的红笔划：一笔带锋的刷痕 + 一道细细的补笔 */
.wall-title__brush {
  position: absolute;
  right: -14px;
  bottom: -15px;
  left: -6px;
  width: calc(100% + 20px);
  height: 19px;
  overflow: visible;
  fill: var(--thread-600);
  transform: rotate(-1.1deg);
}

.wall-title__brush-accent {
  fill: none;
  stroke: var(--thread-600);
  stroke-linecap: round;
  stroke-width: 2.1;
  opacity: 0.6;
}

/* 竖版画布窄，标题收小一号，别压到大便签上 */
.wall-heading--tall .wall-eyebrow {
  gap: 8px;
  font-size: 10px;
}

.wall-heading--tall .wall-eyebrow__rule {
  width: 22px;
}

.wall-heading--tall .wall-eyebrow__cn {
  font-size: 12px;
}

.wall-heading--tall .wall-title {
  margin-top: 8px;
  font-size: 58px;
}

.wall-heading--tall .wall-title__brush {
  bottom: -12px;
  height: 15px;
}

.wall-heading--tall .wall-lede {
  margin-top: 17px;
  font-size: 16px;
}

.wall-lede {
  margin-top: 25px;
  color: rgba(35, 28, 22, 0.88);
  font-family: var(--wall-hand);
  font-size: 19px;
  letter-spacing: 0.06em;
  text-shadow: 0 1px 0 rgba(255, 240, 210, 0.22);
}


/* ---------- 加载中 / 加载失败 ---------- */

.wall-loading {
  position: relative;
  z-index: 1;
  color: rgba(35, 28, 22, 0.78);
  font-family: var(--wall-hand);
  font-size: 18px;
}

.wall-fault {
  position: relative;
  z-index: 1;
  display: flex;
  width: min(560px, 100%);
  align-items: center;
  gap: 14px;
  margin: auto;
  padding: 20px 22px;
  background: var(--paper-50);
  border: 1px solid rgba(35, 28, 22, 0.24);
  border-radius: 3px;
  box-shadow: var(--note-shadow-rest);
}

.wall-fault__mark {
  display: grid;
  width: 30px;
  height: 30px;
  flex: 0 0 auto;
  place-items: center;
  color: var(--paper-50);
  background: var(--danger);
  border-radius: 50%;
  font-family: var(--font-mono);
  font-weight: 700;
}

.wall-fault__copy {
  flex: 1 1 auto;
  min-width: 0;
}

.wall-fault__copy strong {
  font-size: 14px;
}

.wall-fault__copy p {
  margin-top: 2px;
  color: var(--ink-500);
  font-size: 12px;
  overflow-wrap: anywhere;
}

.wall-fault__retry {
  display: inline-flex;
  min-height: 34px;
  flex: 0 0 auto;
  align-items: center;
  padding: 0 14px;
  color: var(--ink-900);
  background: var(--paper-50);
  border: 1px solid var(--ink-900);
  border-radius: 3px;
  box-shadow: 2px 2px 0 rgba(35, 28, 22, 0.78);
  font-size: 12px;
  font-weight: 700;
}

.wall-fault__retry:hover {
  background: var(--paper-100);
}

/* ---------- 矮屏 / 手机：桌子让位给墙面 ---------- */

@media (max-height: 640px) {
  .story-wall {
    --desk-h: 104px;
  }

  .wall-overflow-slot {
    bottom: 12px;
  }
}

@media (max-width: 767px) {
  .story-wall {
    --desk-h: 92px;
  }

  .wall-scroll {
    padding: 16px 14px;
  }

  .wall-overflow-slot {
    bottom: 12px;
  }
}
</style>
