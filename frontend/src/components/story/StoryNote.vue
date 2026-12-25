<script setup lang="ts">
import { computed, ref, watch } from 'vue'

import StatusBadge from '@/components/StatusBadge.vue'
import { useMediaProxyStatuses } from '@/composables/useMediaProxyStatuses'
import WallNoteSticker from '@/components/story/WallNoteSticker.vue'
import { ORIENTATION_ASPECT, type MediaFile, type Project } from '@/types/project'
import { formatShortDate, getProjectMediaCount } from '@/utils/format'
import { getNoteMediaLayout, type NoteSpec } from '@/utils/storyWallLayouts'
import { loadThumbnail } from '@/utils/thumbnail'

/**
 * 墙上的项目便签 —— 一个项目钉在一张大便签上。
 *
 * 纸面上从上到下：标题 + 状态 + 画幅 → 画面编排 → 更新时间。
 * 画面编排跟着卡片宽高比走：竖卡用一张大封面加三张小图，稍方的卡用四宫格，
 * 横卡用三张并排，避免宽卡里的封面被压成一条线。
 * 两种双图版式：`duo` 在页眉页脚之间左右并排两张；`editorial` 把标题与信息
 * 全部收进左栏，让右栏从卡片上沿到下沿都留给最多两张略缩图。
 * 所有画面都是拿项目里的视频现截的。
 * 位置、尺寸、旋转角、纸色、贴纸全部来自版式表里的 `NoteSpec`，没有任何随机排版。
 */

const props = defineProps<{
  project: Project
  spec: NoteSpec
}>()

const { previewUrlFor } = useMediaProxyStatuses(() => props.project.id)

interface Shot {
  key: string
  media: MediaFile
  /** 视频取帧的位置（占整段的 0–1）；图片直接用原图，为 null */
  at: number | null
}

const mediaCount = computed(() => getProjectMediaCount(props.project))
const updatedAt = computed(() => formatShortDate(props.project.updated_at))
const aspect = computed(() => ORIENTATION_ASPECT[props.project.orientation])
const mediaLayout = computed(() => getNoteMediaLayout(props.spec))

/** 双图版式只展示真实存在的不同画面，不为凑数重复截同一段素材。 */
const compactShots = computed<Shot[]>(() => {
  const videos = props.project.media_files.filter((media) => media.file_type === 'video')
  const images = props.project.media_files.filter((media) => media.file_type === 'image')
  const list: Shot[] = []

  for (const media of videos) {
    if (list.length >= 2) break
    list.push({ key: `cover-${media.id}`, media, at: 0.1 })
  }
  for (const media of images) {
    if (list.length >= 2) break
    list.push({ key: `image-${media.id}`, media, at: null })
  }
  return list
})

/** 大便签上要摆的画面：最多四张，具体怎么排交给 mediaLayout。 */
const shots = computed<Shot[]>(() => {
  const videos = props.project.media_files.filter((media) => media.file_type === 'video')
  const images = props.project.media_files.filter((media) => media.file_type === 'image')
  const list: Shot[] = []

  if (videos.length) {
    // 封面：第一段视频 10% 处的一帧。
    list.push({ key: `cover-${videos[0].id}`, media: videos[0], at: 0.1 })
    // 先用别的视频（各截一帧）。
    for (const media of videos.slice(1)) {
      if (list.length >= 4) break
      list.push({ key: `media-${media.id}`, media, at: 0.1 })
    }
    // 视频不够四张时，从已有视频里多截几帧，把四个画面槽位凑满。
    const fillAt = [0.42, 0.7, 0.9]
    let fill = 0
    while (list.length < 4) {
      const media = videos[fill % videos.length] as MediaFile
      list.push({ key: `fill-${fill}-${media.id}`, media, at: fillAt[fill % fillAt.length] })
      fill += 1
    }
  } else {
    // 没有视频时退回项目里的图片：直接用原图。
    for (const media of images.slice(0, 4)) {
      list.push({ key: `image-${media.id}`, media, at: null })
    }
  }
  return list
})

const mediaSources = ref<Array<string | null>>([null, null, null, null])
let loadToken = 0

const isCompactMedia = computed(() => mediaLayout.value === 'duo' || mediaLayout.value === 'editorial')
const activeShots = computed(() => (isCompactMedia.value ? compactShots.value : shots.value))
const coverSrc = computed(() => mediaSources.value[0] ?? null)
const featureSources = computed(() => [1, 2, 3].map((index) => mediaSources.value[index] ?? null))
const triptychSources = computed(() => [0, 1, 2].map((index) => mediaSources.value[index] ?? null))
const mosaicSources = computed(() => [0, 1, 2, 3].map((index) => mediaSources.value[index] ?? null))
/** 双图版式没有可用画面时仍保留一张空框，避免右栏或图片区整块消失。 */
const compactSources = computed<Array<string | null>>(() => {
  if (!compactShots.value.length) return [null]
  return compactShots.value.map((_, index) => mediaSources.value[index] ?? null)
})
const emptyHint = computed(() => (activeShots.value.length ? '画面正在显影…' : '还没有素材'))
const shortHint = computed(() => (activeShots.value.length ? '待显影' : '无素材'))

const shotUrls = computed(() =>
  activeShots.value.map((shot) =>
    previewUrlFor(shot.media.id, shot.media.file_type),
  ),
)

watch(
  () => [activeShots.value, shotUrls.value] as const,
  ([list]) => {
    const token = ++loadToken
    mediaSources.value = [null, null, null, null]

    list.forEach((shot, index) => {
      const url = shotUrls.value[index] ?? ''
      // 视频代理尚未 direct/ready 时不请求预览接口，等状态变化后自动重跑。
      if (!url) return
      const apply = (data: string | null): void => {
        if (token !== loadToken || !data) return
        mediaSources.value = mediaSources.value.map((source, sourceIndex) =>
          sourceIndex === index ? data : source,
        )
      }
      if (shot.at === null) {
        apply(url)
        return
      }
      void loadThumbnail(url, shot.at).then(apply)
    })
  },
  { immediate: true },
)
</script>

<template>
  <RouterLink
    :to="{ name: 'project-detail', params: { projectId: project.id } }"
    class="story-note"
    :class="[`story-note--${spec.tone}`, `story-note--${mediaLayout}`]"
    :aria-label="`打开项目 ${project.name}`"
  >
    <WallNoteSticker :spec="spec.sticker" />

    <header class="story-note__head">
      <h3 class="story-note__title" :title="project.name">
        <span class="story-note__name">{{ project.name }}</span>
        <svg
          class="story-note__brush"
          viewBox="0 0 240 20"
          preserveAspectRatio="none"
          aria-hidden="true"
        >
          <path
            d="M2 12.6C48 7.6 106 5 164 5.8c30 .4 54-.2 74-2.6.8-.2 1.4.4 1 1.2-2.2 3.4-26 7-56 8-48 1.4-100 1.2-149 4.8-.8.5-1.7-.1-1.4-1.1Z"
          />
          <path class="story-note__brush-accent" d="M24 17.4c44-2.2 94-2.8 142-1.8" />
        </svg>
      </h3>

      <StatusBadge :status="project.status" />
      <span class="story-note__chip">{{ aspect }}</span>
      <span class="story-note__dots" aria-hidden="true">···</span>
    </header>

    <div
      class="story-note__media"
      :class="[
        `story-note__media--${mediaLayout}`,
        { 'is-single': isCompactMedia && compactSources.length === 1 },
      ]"
    >
      <template v-if="isCompactMedia">
        <figure
          v-for="(src, index) in compactSources"
          :key="index"
          class="story-note__frame story-note__mini"
          :class="{ 'is-empty': !src }"
        >
          <img v-if="src" :src="src" alt="" draggable="false" />
          <span v-else class="story-note__hint story-note__hint--small">{{ shortHint }}</span>
          <figcaption v-if="src" class="story-note__mini-index">
            {{ String(index + 1).padStart(2, '0') }}
          </figcaption>
        </figure>
      </template>

      <template v-else-if="mediaLayout === 'feature'">
        <div class="story-note__frame story-note__cover" :class="{ 'is-empty': !coverSrc }">
          <img v-if="coverSrc" :src="coverSrc" alt="" draggable="false" />
          <span v-else class="story-note__hint">{{ emptyHint }}</span>
        </div>

        <ol class="story-note__shots">
          <li v-for="(src, index) in featureSources" :key="index" class="story-note__shot">
            <span class="story-note__frame story-note__shot-frame" :class="{ 'is-empty': !src }">
              <img v-if="src" :src="src" alt="" draggable="false" />
            </span>
            <span class="story-note__shot-cap">
              <b>{{ String(index + 1).padStart(2, '0') }}</b>
              <span>画面</span>
            </span>
          </li>
        </ol>
      </template>

      <template v-else-if="mediaLayout === 'triptych'">
        <figure v-for="(src, index) in triptychSources" :key="index" class="story-note__tile">
          <span class="story-note__frame story-note__tile-frame" :class="{ 'is-empty': !src }">
            <img v-if="src" :src="src" alt="" draggable="false" />
            <span v-else class="story-note__hint story-note__hint--small">{{ shortHint }}</span>
          </span>
          <figcaption class="story-note__shot-cap">
            <b>{{ String(index + 1).padStart(2, '0') }}</b>
            <span>画面</span>
          </figcaption>
        </figure>
      </template>

      <template v-else>
        <figure
          v-for="(src, index) in mosaicSources"
          :key="index"
          class="story-note__frame story-note__mosaic-cell"
          :class="{ 'is-empty': !src }"
        >
          <img v-if="src" :src="src" alt="" draggable="false" />
          <span v-else class="story-note__hint story-note__hint--small">{{ shortHint }}</span>
          <figcaption class="story-note__mosaic-index">
            {{ String(index + 1).padStart(2, '0') }}
          </figcaption>
        </figure>
      </template>
    </div>

    <footer class="story-note__foot">
      <span>{{ mediaCount }} 个素材</span>
      <i class="story-note__foot-dot" aria-hidden="true"></i>
      <span>{{ updatedAt }} 更新</span>
      <span class="story-note__foot-rule" aria-hidden="true"></span>
    </footer>
  </RouterLink>
</template>

<style scoped>
.story-note {
  --note-paper: #fbf5e7;

  position: relative;
  /* 供容器查询用：窄便签自动收一号字 */
  container-type: inline-size;
  display: flex;
  width: 100%;
  height: 100%;
  flex-direction: column;
  padding: 30px 32px 22px;
  color: var(--ink-900);
  background-color: var(--note-paper);
  background-image:
    radial-gradient(120% 80% at 16% 0%, rgba(255, 255, 255, 0.55), transparent 58%),
    linear-gradient(178deg, rgba(255, 255, 255, 0.22), rgba(35, 28, 22, 0.08));
  border: 1px solid rgba(110, 86, 48, 0.32);
  border-radius: 3px;
  box-shadow:
    inset 0 1px 0 rgba(255, 252, 240, 0.7),
    0 1px 1px rgba(35, 28, 22, 0.22),
    0 14px 20px -12px rgba(46, 28, 12, 0.5),
    0 30px 50px -26px rgba(32, 18, 6, 0.55);
  text-decoration: none;
  transform: rotate(var(--box-rot, 0deg));
  transform-origin: 50% 0;
  transition:
    transform 200ms var(--ease-paper),
    box-shadow 200ms var(--ease-paper);
}

/* 纸纹 */
.story-note::after {
  position: absolute;
  inset: 0;
  border-radius: inherit;
  background-image: var(--grain);
  background-size: 160px 160px;
  content: "";
  mix-blend-mode: multiply;
  opacity: 0.05;
  pointer-events: none;
}

/* hover：像手把便签扶正、抬起来一点 */
.story-note:hover,
.story-note:focus-visible {
  box-shadow:
    inset 0 1px 0 rgba(255, 252, 240, 0.76),
    0 2px 3px rgba(35, 28, 22, 0.2),
    0 22px 30px -14px rgba(46, 28, 12, 0.52),
    0 40px 64px -30px rgba(32, 18, 6, 0.58);
  transform: rotate(calc(var(--box-rot, 0deg) * 0.35)) translateY(-4px) scale(1.012);
}

/* 按下：便签往手心里压下去一点 */
.story-note:active {
  transform: rotate(calc(var(--box-rot, 0deg) * 0.6)) translateY(0) scale(0.985);
  transition:
    transform 90ms var(--ease-paper),
    box-shadow 90ms var(--ease-paper);
}

.story-note--butter {
  --note-paper: var(--note-yellow);
}

.story-note--blush {
  --note-paper: var(--note-pink);
}

.story-note--sage {
  --note-paper: var(--note-sage);
}

.story-note--sky {
  --note-paper: var(--note-sky);
}

.story-note--cream {
  --note-paper: #fbf5e7;
}

/* ---------- 抬头：标题 + 状态 + 画幅 ---------- */

.story-note__head {
  position: relative;
  display: flex;
  min-height: 46px;
  flex: 0 0 auto;
  align-items: center;
  gap: 12px;
}

.story-note__title {
  position: relative;
  display: inline-flex;
  min-width: 0;
  max-width: 56%;
  margin: 0;
  font-family: var(--font-display);
  font-size: 44px;
  font-weight: 700;
  line-height: 1.08;
  letter-spacing: 0.03em;
}

.story-note__name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 标题下面那笔手写的红线 */
.story-note__brush {
  position: absolute;
  bottom: -12px;
  left: -4px;
  width: calc(100% + 10px);
  height: 15px;
  overflow: visible;
  fill: var(--thread-600);
  pointer-events: none;
}

.story-note__brush-accent {
  fill: none;
  stroke: var(--thread-600);
  stroke-linecap: round;
  stroke-width: 2;
  opacity: 0.62;
}

.story-note :deep(.status-pill) {
  flex: 0 0 auto;
  padding: 3px 12px 3px 10px;
  border-color: rgba(35, 28, 22, 0.42);
  border-radius: 999px;
  font-family: var(--font-body);
  font-size: 14px;
  font-weight: 700;
  letter-spacing: 0.02em;
  line-height: 1.6;
}

.story-note :deep(.status-dot) {
  width: 7px;
  height: 7px;
}

.story-note__chip {
  flex: 0 0 auto;
  padding: 3px 11px;
  color: rgba(35, 28, 22, 0.76);
  background: rgba(35, 28, 22, 0.075);
  border-radius: 999px;
  font-family: var(--font-mono);
  font-size: 12.5px;
  letter-spacing: 0.04em;
  line-height: 1.55;
  white-space: nowrap;
}

.story-note__dots {
  flex: 0 0 auto;
  margin-left: auto;
  color: rgba(35, 28, 22, 0.46);
  font-family: var(--font-mono);
  font-size: 15px;
  letter-spacing: 0.16em;
  line-height: 1;
  transform: translateY(-4px);
}

/* ---------- 画面编排 ---------- */

.story-note__media {
  flex: 1 1 auto;
  min-height: 0;
  margin-top: 18px;
}

.story-note__frame {
  position: relative;
  display: block;
  overflow: hidden;
  background: #d9cbb2;
  border: 1px solid rgba(35, 28, 22, 0.26);
  border-radius: 2px;
  box-shadow: inset 0 0 0 1px rgba(255, 250, 235, 0.16);
}

.story-note__frame img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.story-note__frame.is-empty {
  display: grid;
  place-items: center;
  background: rgba(35, 28, 22, 0.045);
  border-style: dashed;
  box-shadow: none;
}

.story-note__hint {
  color: rgba(35, 28, 22, 0.52);
  font-family: var(--wall-hand);
  font-size: 18px;
  letter-spacing: 0.08em;
}

.story-note__hint--small {
  font-size: 12px;
  letter-spacing: 0.04em;
}

/* duo / editorial：都只摆真实画面，最多两张。 */

.story-note__mini {
  min-width: 0;
  min-height: 0;
  height: 100%;
  margin: 0;
}

.story-note__mini-index {
  position: absolute;
  bottom: 6px;
  left: 7px;
  padding: 1px 5px;
  color: var(--ink-900);
  background: rgba(251, 245, 231, 0.86);
  border: 1px solid rgba(35, 28, 22, 0.16);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 11px;
  font-weight: 700;
  line-height: 1.35;
}

/* duo：页眉在上、信息在下，中间两张等大的图左一右一并排。 */

.story-note__media--duo {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  align-items: stretch;
}

.story-note__media--duo.is-single,
.story-note__media--editorial.is-single {
  grid-template-columns: minmax(0, 1fr);
}

/* editorial：左栏一张小报，右栏整块留给一张或两张略缩图。 */

.story-note--editorial {
  display: grid;
  /* 左栏要容得下七个字左右的项目名；右栏再略宽一点留给两张竖略缩图。 */
  grid-template-columns: minmax(0, 0.98fr) minmax(0, 1fr);
  grid-template-rows: auto minmax(0, 1fr) auto;
  column-gap: 20px;
  padding: 24px 24px 22px 30px;
}

.story-note--editorial .story-note__head {
  grid-column: 1;
  grid-row: 1;
  min-height: 0;
  flex-wrap: wrap;
  align-content: flex-start;
  gap: 8px;
}

.story-note--editorial .story-note__title {
  flex: 0 1 100%;
  max-width: 100%;
  font-size: 36px;
  line-height: 1.12;
  letter-spacing: 0.01em;
}

.story-note--editorial .story-note__brush {
  bottom: -10px;
  left: -3px;
  height: 13px;
}

.story-note--editorial :deep(.status-pill) {
  gap: 5px;
  padding: 2px 10px 2px 8px;
  font-size: 13px;
  line-height: 1.55;
}

.story-note--editorial :deep(.status-dot) {
  width: 6px;
  height: 6px;
}

.story-note--editorial .story-note__chip {
  padding: 2px 9px;
  font-size: 12px;
  line-height: 1.55;
}

.story-note--editorial .story-note__dots {
  margin-left: auto;
  font-size: 14px;
  transform: translateY(-2px);
}

.story-note--editorial .story-note__foot {
  grid-column: 1;
  grid-row: 3;
  min-width: 0;
  gap: 8px;
  margin-top: 0;
  font-size: 11.5px;
  letter-spacing: 0.02em;
}

.story-note__media--editorial {
  display: grid;
  grid-column: 2;
  grid-row: 1 / -1;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  min-width: 0;
  height: 100%;
  margin-top: 0;
}

/* feature：竖卡，一张大封面 + 三张小图 */

.story-note__media--feature {
  display: flex;
  flex-direction: column;
}

.story-note__cover {
  flex: 1 1 auto;
  min-height: 0;
}

.story-note__shots {
  display: grid;
  flex: 0 0 auto;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 14px;
  margin: 14px 0 0;
  padding: 0;
  list-style: none;
}

.story-note__shot-frame {
  aspect-ratio: 16 / 9;
}

/* triptych：横卡，三张等宽并排，不再挤一张大封面 */

.story-note__media--triptych {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 14px;
  align-items: stretch;
}

.story-note__tile {
  display: flex;
  min-width: 0;
  min-height: 0;
  flex-direction: column;
  margin: 0;
}

.story-note__tile-frame {
  flex: 1 1 auto;
  min-height: 0;
}

/* mosaic：稍方的卡，四宫格铺满纸面 */

.story-note__media--mosaic {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  grid-template-rows: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.story-note__mosaic-cell {
  min-width: 0;
  min-height: 0;
  margin: 0;
}

.story-note__mosaic-index {
  position: absolute;
  bottom: 5px;
  left: 6px;
  padding: 1px 5px;
  color: var(--ink-900);
  background: rgba(251, 245, 231, 0.84);
  border: 1px solid rgba(35, 28, 22, 0.16);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 10px;
  font-weight: 700;
  line-height: 1.3;
}

.story-note__shot-cap {
  display: flex;
  align-items: baseline;
  gap: 7px;
  margin-top: 6px;
  color: rgba(35, 28, 22, 0.64);
  font-family: var(--font-mono);
  font-size: 12px;
  letter-spacing: 0.05em;
  white-space: nowrap;
}

.story-note__shot-cap b {
  color: var(--ink-900);
  font-weight: 700;
}

/* ---------- 页脚 ---------- */

.story-note__foot {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 12px;
  margin-top: 12px;
  color: rgba(35, 28, 22, 0.62);
  font-family: var(--font-mono);
  font-size: 12px;
  letter-spacing: 0.04em;
  white-space: nowrap;
}

.story-note__foot-dot {
  width: 3px;
  height: 3px;
  border-radius: 50%;
  background: rgba(35, 28, 22, 0.4);
}

.story-note__foot-rule {
  flex: 1 1 auto;
  height: 1px;
  background: rgba(35, 28, 22, 0.18);
}

/* ---------- 窄便签（比如两张便签并排时右边那张）：字号和间距收一档 ---------- */

@container (max-width: 460px) {
  .story-note__head {
    min-height: 38px;
    gap: 9px;
  }

  .story-note__title {
    font-size: 32px;
  }

  .story-note__brush {
    bottom: -9px;
    height: 12px;
  }

  .story-note :deep(.status-pill) {
    padding: 2px 9px 2px 8px;
    font-size: 12px;
  }

  .story-note :deep(.status-dot) {
    width: 6px;
    height: 6px;
  }

  .story-note__chip {
    padding: 2px 9px;
    font-size: 11.5px;
  }

  .story-note__dots {
    display: none;
  }

  .story-note__shots {
    gap: 10px;
  }

  .story-note__media--triptych {
    gap: 10px;
  }

  .story-note__media--mosaic {
    gap: 8px;
  }

  .story-note__shot-cap {
    gap: 5px;
    font-size: 10.5px;
  }

  .story-note__foot {
    gap: 8px;
    font-size: 10.5px;
  }
}
/* ---------- 更窄的便签（比如三张便签并排时右边那两张）：再收一档，尽量让标题完整露出 ---------- */

@container (max-width: 300px) {
  .story-note__head {
    gap: 6px;
  }

  .story-note__title {
    max-width: 66%;
    font-size: 27px;
    letter-spacing: 0.01em;
  }

  .story-note__brush {
    bottom: -8px;
    height: 11px;
  }

  .story-note :deep(.status-pill) {
    gap: 4px;
    padding: 2px 7px 2px 6px;
    font-size: 11px;
  }

  .story-note :deep(.status-dot) {
    width: 5px;
    height: 5px;
  }

  .story-note__chip {
    padding: 2px 7px;
    font-size: 10.5px;
  }

  .story-note__shots {
    gap: 8px;
  }

  .story-note__media--triptych {
    gap: 8px;
  }

  .story-note__media--mosaic {
    gap: 6px;
  }

  .story-note__shot-cap {
    gap: 4px;
    font-size: 10px;
  }

  .story-note__foot {
    gap: 6px;
    font-size: 10px;
  }
}
</style>
