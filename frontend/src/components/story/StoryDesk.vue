<script setup lang="ts">
import { computed, ref, watch, type CSSProperties } from 'vue'

import { useMultiProjectProxyStatuses } from '@/composables/useMediaProxyStatuses'
import type { Project } from '@/types/project'
import { assetUrl, WOOD_TEXTURE_URL } from '@/utils/storyWallAssets'
import {
  deskScenePosterIndexes,
  getDeskScene,
  type DeskPlacement,
  type DeskPropPlacement,
} from '@/utils/storyDeskScenes'
import { loadThumbnail } from '@/utils/thumbnail'

/**
 * 故事墙最下面的木桌。
 *
 * 台面上的陈列跟着项目数量走，0–10 每个数量一张独立构图：钢笔、场记板、剪刀、
 * 红线轴、黄铜钥匙、归档标签、校样册……从第一笔草稿一路摆到十格杀青长卷。
 * 具体摆位在 `storyDeskScenes.ts`；这里负责把设计坐标、真实项目首帧、首项目胶片
 * 与八格校样册渲染出来。道具只在可见桌面内定位，不拦截点击，也不写入任何项目数据。
 */

const props = defineProps<{
  /** 当前命中的版式，也就是 0–10 的项目数量。 */
  layoutKey?: number
  /** 真实项目列表：动态照片只取这里对应索引的项目首帧。 */
  projects?: Project[]
  /** 超过 10 个项目时，桌面中央还有一张溢出票根；十格长卷让到靠墙一侧。 */
  overflowing?: boolean
}>()

const proxy = useMultiProjectProxyStatuses(() =>
  (props.projects ?? []).map((project) => project.id),
)
const { previewUrlFor, statusFor, errorFor } = proxy

const scene = computed(() => getDeskScene(props.layoutKey))
const film = computed(() => scene.value.film)
const archiveTag = computed(() => scene.value.archiveTag)
const proofSheet = computed(() => scene.value.proofSheet)

const archiveTagUrl = assetUrl('decor/stationery-26')
const proofClipsUrl = assetUrl('decor/stationery-11')
const archiveLead = computed(() => props.projects?.[0]?.name?.trim() || '故事档案')

/** 静态道具：素材缺失时直接不渲染，页面不会留破图。 */
const visibleProps = computed(() =>
  scene.value.props
    .map((item) => ({ ...item, src: assetUrl(item.asset) }))
    .filter((item): item is DeskPropPlacement & { src: string } => Boolean(item.src)),
)

function propStyle(item: DeskPropPlacement): CSSProperties {
  const transform = [item.flipX ? 'scaleX(-1)' : '', `rotate(${item.rotate}deg)`]
    .filter(Boolean)
    .join(' ')
  return {
    left: `${item.left}%`,
    bottom: `${item.bottom}px`,
    width: `${item.width}px`,
    opacity: item.opacity ?? 1,
    zIndex: item.z ?? 2,
    transform,
  }
}

/** 组合类桌面物件（照片、便签、归档牌、校样册）共用的定位变量。 */
function placementStyle(item: DeskPlacement): CSSProperties {
  return {
    '--place-left': `${item.left}%`,
    '--place-w': `${item.width}px`,
    '--place-bottom': `${item.bottom}px`,
    '--place-rot': `${item.rotate}deg`,
    '--place-z': String(item.z ?? 2),
  } as CSSProperties
}

function filmStyle(item: NonNullable<typeof film.value>): CSSProperties {
  return {
    '--film-left': item.left === undefined ? 'auto' : `${item.left}%`,
    '--film-right': item.right === undefined ? 'auto' : `${item.right}%`,
    '--film-bottom': `${item.bottom}px`,
    '--film-rot': `${item.rotate}deg`,
    '--film-frame-w': `${item.frameWidth}px`,
    '--film-gap': `${item.gap}px`,
    '--film-pad-x': `${item.padX}px`,
    '--film-pad-y': `${item.padY}px`,
    '--film-z': String(item.kind === 'projects' ? 4 : 3),
  } as CSSProperties
}

function pad2(value: number): string {
  return String(value + 1).padStart(2, '0')
}

function projectName(index: number): string {
  const name = props.projects?.[index]?.name?.trim()
  return name || `新故事 ${pad2(index)}`
}

/* ---------- 动态首帧：与墙上主图共用 loadThumbnail 的去重与内存缓存 ---------- */

const posterSources = ref<Array<string | null>>(Array.from({ length: 10 }, () => null))
let posterToken = 0

/**
 * 取项目首张可用画面：先试视频首帧，坏片或空文件直接顺延到下一段视频；
 * 没有视频时直接用第一张图片。正常项目只跑第一个候选，不增加额外解码。
 */
async function loadPosterSource(project: Project): Promise<string | null> {
  const videos = project.media_files.filter((media) => media.file_type === 'video')
  const images = project.media_files.filter((media) => media.file_type === 'image')
  for (const media of videos) {
    const url = previewUrlFor(project.id, media.id, media.file_type)
    if (!url) {
      const status = statusFor(project.id, media.id)
      if (status?.status === 'failed' || errorFor(project.id)) continue
      // 代理仍在检测/生成：保持空白，状态就绪后由下面的 watch 重新取帧。
      return null
    }
    const source = await loadThumbnail(url)
    if (source) return source
  }
  const still = images[0]
  if (!still) return null
  return previewUrlFor(project.id, still.id, still.file_type) || null
}

const proxyStatusKey = computed(() => {
  const projects = props.projects ?? []
  return projects
    .slice(0, 10)
    .map((project) =>
      project.media_files
        .map((media) => {
          const status = statusFor(project.id, media.id)
          const url = previewUrlFor(project.id, media.id, media.file_type)
          return `${media.id}:${status?.status ?? ''}:${status?.revision ?? ''}:${url}`
        })
        .join(','),
    )
    .join('|')
})

watch(
  () => [scene.value.id, props.projects, proxyStatusKey.value] as const,
  ([, projects]) => {
    const token = ++posterToken
    posterSources.value = Array.from({ length: 10 }, () => null)
    const list = projects ?? []

    for (const index of deskScenePosterIndexes(scene.value)) {
      const project = list[index]
      if (!project) continue
      const apply = (source: string | null): void => {
        if (token !== posterToken || !source) return
        posterSources.value = posterSources.value.map((value, slot) =>
          slot === index ? source : value,
        )
      }
      void loadPosterSource(project).then(apply)
    }
  },
  { immediate: true },
)

/* ---------- 首项目三连胶片：只取第一个项目第一段视频的 0 / 0.5 / 1 秒 ---------- */

const STRIP_FRAME_SECONDS = [0, 0.5, 1] as const
const stripFrames = ref<Array<string | null>>([null, null, null])
let stripToken = 0

const stripUrl = computed(() => {
  const first = (props.projects ?? [])[0]
  const video = first?.media_files.find((media) => media.file_type === 'video')
  if (!first || !video) return ''
  return previewUrlFor(first.id, video.id, video.file_type)
})

watch(
  () => [scene.value.id, props.projects, stripUrl.value] as const,
  ([, projects]) => {
    const token = ++stripToken
    stripFrames.value = [null, null, null]
    if (film.value?.kind !== 'hero3') return

    const first = (projects ?? [])[0]
    const video = first?.media_files.find((media) => media.file_type === 'video')
    if (!first || !video) return
    const url = stripUrl.value
    if (!url) return

    STRIP_FRAME_SECONDS.forEach((seconds, index) => {
      void loadThumbnail(url, seconds, 'seconds').then((source) => {
        if (token !== stripToken || !source) return
        const next = [...stripFrames.value]
        next[index] = source
        stripFrames.value = next
      })
    })
  },
  { immediate: true },
)

const filmFrames = computed<Array<string | null>>(() => {
  const current = film.value
  if (!current) return []
  if (current.kind === 'hero3') return stripFrames.value
  return current.projectIndexes.map((index) => posterSources.value[index] ?? null)
})
</script>

<template>
  <div
    class="desk"
    :class="[`desk--${scene.id}`, { 'desk--overflowing': overflowing }]"
    :data-scene="scene.id"
    :data-scene-title="scene.title"
    aria-hidden="true"
  >
    <div class="desk__shadow"></div>
    <div class="desk__surface" :style="{ backgroundImage: `url('${WOOD_TEXTURE_URL}')` }"></div>

    <div class="desk__props">
      <!-- 钢笔、场记板、剪刀、线轴、钥匙、票根、胶片等独立实物 -->
      <img
        v-for="item in visibleProps"
        :key="`${scene.id}-${item.asset}`"
        class="desk__prop"
        :src="item.src"
        :style="propStyle(item)"
        alt=""
        draggable="false"
      />

      <!-- 归档场景：在牛皮纸牌上写主项目的真实名字 -->
      <div
        v-if="archiveTag && archiveTagUrl"
        class="desk__archive-tag"
        :style="placementStyle(archiveTag)"
      >
        <img :src="archiveTagUrl" alt="" draggable="false" />
        <span class="desk__archive-copy">
          <small>STORY ARCHIVE · 07</small>
          <strong>{{ archiveLead }}</strong>
          <i>KEEP THE MOMENTS</i>
        </span>
      </div>

      <!-- 一张或三张真实项目的样片 -->
      <figure
        v-for="print in scene.prints ?? []"
        :key="`${scene.id}-print-${print.projectIndex}`"
        class="desk__print"
        :class="[`desk__print--${print.variant}`, { 'is-empty': !posterSources[print.projectIndex] }]"
        :style="placementStyle(print)"
      >
        <div class="desk__print-window">
          <img
            v-if="posterSources[print.projectIndex]"
            :src="posterSources[print.projectIndex] ?? ''"
            alt=""
            draggable="false"
          />
          <span v-else class="desk__print-placeholder"><i>{{ pad2(print.projectIndex) }}</i></span>
        </div>
        <figcaption>
          <b>{{ pad2(print.projectIndex) }}</b>
          <span>{{ projectName(print.projectIndex) }}</span>
        </figcaption>
      </figure>

      <!-- 五色便签：颜色与真实项目名一一对应 -->
      <div
        v-for="memo in scene.memos ?? []"
        :key="`${scene.id}-memo-${memo.projectIndex}`"
        class="desk__memo"
        :class="`desk__memo--${memo.tone}`"
        :style="placementStyle(memo)"
      >
        <img :src="assetUrl(memo.asset) ?? ''" alt="" draggable="false" />
        <span class="desk__memo-copy">
          <small>{{ pad2(memo.projectIndex) }}</small>
          <strong>{{ projectName(memo.projectIndex) }}</strong>
        </span>
      </div>

      <!-- 八格校样册：八个项目的首帧排成一张，被黑色长尾夹夹在桌沿 -->
      <div v-if="proofSheet" class="desk__proof" :style="placementStyle(proofSheet)">
        <header class="desk__proof-head">
          <span>PROOF SHEET</span>
          <b>08 FRAMES · TAKE 01</b>
        </header>
        <div class="desk__proof-grid">
          <figure
            v-for="(projectIndex, cell) in proofSheet.projectIndexes"
            :key="`proof-${projectIndex}`"
            class="desk__proof-cell"
            :class="{ 'is-empty': !posterSources[projectIndex] }"
          >
            <img
              v-if="posterSources[projectIndex]"
              :src="posterSources[projectIndex] ?? ''"
              alt=""
              draggable="false"
            />
            <span v-else class="desk__proof-empty"><i>{{ pad2(cell) }}</i></span>
            <figcaption>{{ pad2(cell) }}</figcaption>
          </figure>
        </div>
        <img
          v-if="proofClipsUrl"
          class="desk__proof-clips"
          :src="proofClipsUrl"
          alt=""
          draggable="false"
        />
      </div>

      <!-- 深色胶片：首项目的三连帧，或每个项目各取一格的长卷 -->
      <div
        v-if="film"
        class="desk__film"
        :class="[`desk__film--${film.kind}`, { 'desk__film--long': film.kind === 'projects' }]"
        :style="filmStyle(film)"
      >
        <span v-for="(src, index) in filmFrames" :key="`film-${index}`" class="desk__film-frame">
          <img v-if="src" :src="src" alt="" draggable="false" />
          <span v-else class="desk__film-empty"></span>
          <i v-if="film.kind === 'projects'" class="desk__film-no">{{ pad2(index) }}</i>
        </span>
      </div>
    </div>
  </div>
</template>

<style scoped>
.desk {
  position: relative;
  z-index: 2;
  height: var(--desk-h, 150px);
  flex: 0 0 auto;
  /* 台面往左铺到侧边栏底下，由侧边栏盖住 */
  margin-left: calc(var(--sidebar-w) * -1);
  pointer-events: none;
  user-select: none;
}

/* 桌面落在软木板上的投影：贴着台面最深，往上散开 */
.desk__shadow {
  position: absolute;
  right: 0;
  bottom: 100%;
  left: 0;
  height: 72px;
  background: linear-gradient(
    0deg,
    rgba(22, 11, 4, 0.62) 0,
    rgba(22, 11, 4, 0.34) 30%,
    rgba(22, 11, 4, 0.1) 68%,
    rgba(22, 11, 4, 0) 100%
  );
}

.desk__surface {
  position: absolute;
  inset: 0;
  background-color: #6b4226;
  background-repeat: repeat;
  background-position: center 40%;
  background-size: 560px 560px;
}

/* 台面受光：上沿一道亮边 + 一片暖光，两头压暗，下沿沉下去 */
.desk__surface::before {
  position: absolute;
  inset: 0;
  background:
    linear-gradient(180deg, rgba(255, 238, 200, 0.55) 0, rgba(255, 238, 200, 0) 2px),
    linear-gradient(180deg, rgba(255, 214, 156, 0.22) 0, rgba(255, 214, 156, 0) 40px),
    linear-gradient(
      90deg,
      rgba(14, 7, 2, 0.3) 0,
      rgba(14, 7, 2, 0) 13%,
      rgba(255, 222, 172, 0.06) 34%,
      rgba(255, 222, 172, 0) 54%,
      rgba(14, 7, 2, 0.24) 100%
    ),
    linear-gradient(0deg, rgba(14, 7, 2, 0.52) 0, rgba(14, 7, 2, 0) 46%);
  content: "";
}

/* 一层很淡的颗粒，压住木纹的“照片感” */
.desk__surface::after {
  position: absolute;
  inset: 0;
  background-image: var(--grain);
  background-size: 170px 170px;
  content: "";
  mix-blend-mode: overlay;
  opacity: 0.14;
}

/* 道具只在可见区域内定位 */
.desk__props {
  position: absolute;
  top: 0;
  right: 0;
  bottom: 0;
  left: var(--sidebar-w);
}

.desk__prop {
  position: absolute;
  height: auto;
  filter: drop-shadow(0 8px 10px rgba(18, 9, 3, 0.55));
  transform-origin: 50% 100%;
}

/* ---------- 真实项目样片：一小一大两种纸相框 ---------- */

.desk__print,
.desk__memo,
.desk__archive-tag,
.desk__proof {
  position: absolute;
  bottom: var(--place-bottom);
  left: var(--place-left);
  z-index: var(--place-z, 2);
  transform: rotate(var(--place-rot, 0deg));
  transform-origin: 50% 100%;
}

.desk__print {
  box-sizing: border-box;
  width: var(--place-w);
  margin: 0;
  border: 1px solid rgba(99, 70, 35, 0.32);
  border-radius: 2px;
  background-color: #f8efd9;
  background-image:
    radial-gradient(120% 80% at 18% 0%, rgba(255, 255, 255, 0.7), transparent 60%),
    linear-gradient(165deg, #fbf4e2 0%, #f3e5c6 100%);
  box-shadow:
    inset 0 1px 0 rgba(255, 253, 240, 0.86),
    0 1px 1px rgba(22, 11, 4, 0.32),
    0 10px 16px -8px rgba(18, 9, 3, 0.72),
    0 22px 28px -20px rgba(18, 9, 3, 0.75);
}

.desk__print--polaroid {
  padding: 9px 10px;
}

.desk__print--mini {
  padding: 5px;
}

.desk__print-window {
  position: relative;
  display: block;
  overflow: hidden;
  aspect-ratio: 16 / 9;
  background: #2a2118;
  border: 1px solid rgba(35, 24, 14, 0.46);
  border-radius: 1px;
  box-shadow: inset 0 0 0 1px rgba(255, 244, 214, 0.12);
}

.desk__print-window img,
.desk__proof-cell img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.desk__print-placeholder,
.desk__proof-empty {
  display: grid;
  width: 100%;
  height: 100%;
  place-items: center;
  background:
    radial-gradient(80% 100% at 25% 15%, #5a4734 0%, transparent 65%),
    linear-gradient(145deg, #3f3226, #241b14);
}

.desk__print-placeholder i,
.desk__proof-empty i {
  color: rgba(248, 230, 196, 0.34);
  font-family: var(--font-mono);
  font-size: 13px;
  font-style: normal;
  letter-spacing: 0.12em;
}

.desk__print figcaption {
  display: flex;
  min-width: 0;
  align-items: baseline;
  gap: 6px;
  margin-top: 6px;
  color: rgba(45, 32, 20, 0.82);
  white-space: nowrap;
}

.desk__print figcaption b {
  flex: 0 0 auto;
  color: #9f3226;
  font-family: var(--font-mono);
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.08em;
}

.desk__print figcaption span {
  min-width: 0;
  overflow: hidden;
  font-family: var(--wall-hand);
  font-size: 13px;
  font-weight: 700;
  line-height: 1.15;
  text-overflow: ellipsis;
}

.desk__print--mini figcaption {
  gap: 4px;
  margin-top: 4px;
}

.desk__print--mini figcaption b {
  font-size: 7.5px;
}

.desk__print--mini figcaption span {
  font-size: 10px;
}

/* ---------- 五色便签：保留真实纸张的折角，用色相轻染成一组色卡 ---------- */

.desk__memo {
  width: var(--place-w);
  color: #302217;
}

.desk__memo > img {
  display: block;
  width: 100%;
  height: auto;
}

.desk__memo--butter > img {
  filter: saturate(0.92) brightness(1.02) drop-shadow(0 7px 8px rgba(18, 9, 3, 0.48));
}

.desk__memo--blush > img {
  filter: saturate(0.92) brightness(1.02) drop-shadow(0 7px 8px rgba(18, 9, 3, 0.48));
}

.desk__memo--sage > img {
  filter: hue-rotate(78deg) saturate(0.58) brightness(0.91) drop-shadow(0 7px 8px rgba(18, 9, 3, 0.48));
}

.desk__memo--sky > img {
  filter: hue-rotate(168deg) saturate(0.54) brightness(1.02) drop-shadow(0 7px 8px rgba(18, 9, 3, 0.48));
}

.desk__memo--apricot > img {
  filter: hue-rotate(-24deg) saturate(0.82) brightness(1.03) drop-shadow(0 7px 8px rgba(18, 9, 3, 0.48));
}

.desk__memo-copy {
  position: absolute;
  top: 20px;
  right: 13px;
  left: 17px;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  text-align: left;
}

.desk__memo-copy small {
  color: rgba(48, 34, 23, 0.58);
  font-family: var(--font-mono);
  font-size: 8px;
  font-weight: 700;
  letter-spacing: 0.14em;
  line-height: 1.1;
}

.desk__memo-copy strong {
  max-width: 100%;
  overflow: hidden;
  font-family: var(--wall-hand);
  font-size: 15px;
  font-weight: 700;
  line-height: 1.25;
  text-overflow: ellipsis;
  text-shadow: 0 1px 0 rgba(255, 247, 220, 0.42);
  white-space: nowrap;
}

/* ---------- 归档牌：牛皮纸贴图上压一行真实主项目名 ---------- */

.desk__archive-tag {
  width: var(--place-w);
}

.desk__archive-tag > img {
  display: block;
  width: 100%;
  height: auto;
  filter: drop-shadow(0 8px 9px rgba(18, 9, 3, 0.56));
}

.desk__archive-copy {
  position: absolute;
  top: 20%;
  right: 7%;
  bottom: 17%;
  left: 29%;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  justify-content: center;
  color: #38281a;
  line-height: 1.1;
  text-align: left;
}

.desk__archive-copy small {
  color: rgba(56, 40, 26, 0.62);
  font-family: var(--font-mono);
  font-size: 7.5px;
  font-weight: 700;
  letter-spacing: 0.12em;
  white-space: nowrap;
}

.desk__archive-copy strong {
  max-width: 100%;
  margin-top: 4px;
  overflow: hidden;
  font-family: var(--wall-hand);
  font-size: 23px;
  font-weight: 700;
  letter-spacing: 0.02em;
  text-overflow: ellipsis;
  text-shadow: 0 1px 0 rgba(255, 242, 206, 0.32);
  white-space: nowrap;
}

.desk__archive-copy i {
  margin-top: 4px;
  color: rgba(56, 40, 26, 0.5);
  font-family: var(--font-mono);
  font-size: 6.5px;
  font-style: normal;
  letter-spacing: 0.16em;
}

/* ---------- 八格校样册：米色相纸小样 + 黑色长尾夹 ---------- */

.desk__proof {
  box-sizing: border-box;
  width: var(--place-w);
  padding: 6px 10px 7px;
  background-color: #f0e0bd;
  background-image:
    radial-gradient(130% 100% at 15% 0%, rgba(255, 249, 226, 0.72), transparent 56%),
    repeating-linear-gradient(0deg, rgba(80, 54, 25, 0.025) 0 1px, transparent 1px 4px),
    linear-gradient(158deg, #f8edcf 0%, #ead5a9 100%);
  border: 1px solid rgba(95, 64, 28, 0.42);
  border-radius: 3px;
  box-shadow:
    inset 0 1px 0 rgba(255, 253, 238, 0.8),
    0 2px 3px rgba(20, 10, 3, 0.42),
    0 12px 20px -10px rgba(18, 9, 3, 0.75),
    0 24px 32px -22px rgba(18, 9, 3, 0.8);
}

.desk__proof-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 4px;
  /* 右上角留给黑色长尾夹，标题不能被夹子压住。 */
  padding: 0 68px 0 2px;
  color: rgba(52, 35, 19, 0.62);
  font-family: var(--font-mono);
  font-size: 7px;
  font-weight: 700;
  letter-spacing: 0.17em;
  line-height: 1.15;
}

.desk__proof-head b {
  color: #9f3226;
  font-weight: 700;
  letter-spacing: 0.12em;
}

.desk__proof-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 5px;
}

.desk__proof-cell {
  position: relative;
  aspect-ratio: 16 / 9;
  margin: 0;
  overflow: hidden;
  background: #2a2118;
  border: 1px solid rgba(45, 30, 16, 0.5);
  border-radius: 1px;
  box-shadow: inset 0 0 0 1px rgba(255, 244, 214, 0.1);
}

.desk__proof-cell figcaption {
  position: absolute;
  bottom: 3px;
  left: 3px;
  padding: 0 3px;
  color: var(--ink-900);
  background: rgba(251, 243, 222, 0.86);
  border: 1px solid rgba(35, 28, 22, 0.16);
  border-radius: 1px;
  font-family: var(--font-mono);
  font-size: 6.5px;
  font-weight: 700;
  line-height: 1.35;
}

.desk__proof-clips {
  position: absolute;
  top: -20px;
  right: 24px;
  z-index: 2;
  width: 58px;
  height: auto;
  filter: drop-shadow(0 5px 5px rgba(18, 9, 3, 0.5));
  transform: rotate(7deg);
  transform-origin: 50% 100%;
}

/* ---------- 深色胶片：首项目三连帧 / 四格印样 / 十格杀青长卷 ---------- */

.desk__film {
  position: absolute;
  right: var(--film-right, auto);
  bottom: var(--film-bottom, 26px);
  left: var(--film-left, auto);
  z-index: var(--film-z, 4);
  display: flex;
  gap: var(--film-gap, 5px);
  padding: var(--film-pad-y, 12px) var(--film-pad-x, 9px);
  background: #17120c;
  border-radius: 2px;
  box-shadow: inset 0 1px 0 rgba(255, 236, 200, 0.14);
  filter: drop-shadow(0 8px 10px rgba(14, 7, 2, 0.55));
  transform: rotate(var(--film-rot, -3deg));
  transform-origin: 50% 100%;
}

.desk__film::before,
.desk__film::after {
  position: absolute;
  right: 6px;
  left: 6px;
  height: 7px;
  background-image: repeating-linear-gradient(
    90deg,
    rgba(240, 231, 210, 0.9) 0 9px,
    transparent 9px 18px
  );
  content: "";
  opacity: 0.92;
}

.desk__film::before {
  top: 2px;
}

.desk__film::after {
  bottom: 2px;
}

.desk__film-frame {
  position: relative;
  display: block;
  flex: 0 0 auto;
  width: var(--film-frame-w, 104px);
  overflow: hidden;
  aspect-ratio: 16 / 9;
  background: #2a2118;
  border-radius: 1px;
}

.desk__film-frame img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.desk__film-empty {
  display: block;
  width: 100%;
  height: 100%;
  background:
    radial-gradient(80% 110% at 28% 18%, #5b4631 0%, transparent 66%),
    linear-gradient(145deg, #3f3226, #211812);
}

.desk__film-no {
  position: absolute;
  bottom: 3px;
  left: 3px;
  padding: 0 3px;
  color: var(--ink-900);
  background: rgba(251, 243, 222, 0.86);
  border: 1px solid rgba(35, 28, 22, 0.16);
  border-radius: 1px;
  font-family: var(--font-mono);
  font-size: 6.5px;
  font-style: normal;
  font-weight: 700;
  line-height: 1.35;
}

/* 超过 10 个项目时，桌面中央要留给「剩余 x 个项目」票根；长卷靠墙摆到后半台面。 */
.desk--wrap-reel.desk--overflowing .desk__film {
  bottom: 92px;
}

@media (max-width: 900px) {
  .desk__props {
    zoom: 0.78;
  }
}

@media (max-width: 560px) {
  .desk__props {
    zoom: 0.62;
  }

  .desk--wrap-reel .desk__props {
    zoom: 0.46;
  }

  .desk--rough-cut .desk__props,
  .desk--contact-sheet .desk__props {
    zoom: 0.58;
  }
}
</style>
