/**
 * 故事墙的「穷举」布局表。
 *
 * 每一种项目数量手写一张版式：墙上每张便签的位置、尺寸、旋转角、纸色、贴纸，
 * 以及纯装饰贴图、红线和手写批注，全部写死在这张表里，不靠任何随机或自动排版。
 *
 * 坐标用「设计画布」单位，页面按可用区域把整块画布等比缩放，
 * 所以同一个项目数量在任何窗口尺寸下构图完全一样：
 *   wide  —— 桌面 / 平板横屏。0–4 个项目用默认 1280 × 640；5–10 个项目需要更密的排布，
 *             横版统一按 2:1 铺宽为 1440 × 720 / 1700 × 850 / 1920 × 960 / 2160 × 1080
 *             （8–10 共用 2160 × 1080），让纸面向左右铺开，而不是加高画布后缩在屏幕中央。
 *   tall  ——  600 × 820（手机竖屏 / 平板竖屏）
 *             （3–10 个项目随张数逐个加高：600 × 1040 / 1360 / 1620 / 1880 / 2020 / 2280 / 2512 / 2744）
 *
 * 记号：
 *   slots[i]  —— 第 i 个项目便签；i = 0 是最近更新过的项目
 *   newNote   —— 「开始新故事」大便签（每张版式都有）
 *   decor     —— 纯装饰贴图，不承载信息、不拦截点击
 *   captions  —— 直接写在软木板上的手写批注；`binding` 会从真实项目数据里取值
 *   threads   —— 从图钉到图钉的红线（默认走在便签下面；`z` 写大一点就压在纸面上）
 *
 * 项目数量超过表里最大的键时，多出来的项目不钉上墙，由页面用溢出小卡片提示
 * 「剩余 x 个项目未显示」（见 getWallLayout / getWallOverflowCount）。
 */

import { STORY_WALL_LAYOUT_9 } from './storyWallLayout9'
import { STORY_WALL_LAYOUT_10 } from './storyWallLayout10'

export type WallShape = 'wide' | 'tall'
export type NoteTone = 'butter' | 'blush' | 'sage' | 'sky' | 'cream'
export type StickerKind = 'tape' | 'pin' | 'clip'
/**
 * 便签里的画面编排：
 * - feature：大图 + 三张小图
 * - mosaic：四宫格
 * - triptych：三张并排
 * - duo：左一右一，两张等大并排（按真实素材数可只显示一张）
 * - editorial：信息全部收进左栏，右栏整高留给一到两张略缩图
 */
export type NoteMediaLayout = 'feature' | 'mosaic' | 'triptych' | 'duo' | 'editorial'

/** 墙上一个物件占的矩形：左上角、宽高（设计单位）与旋转角（度）。 */
export interface SlotBox {
  x: number
  y: number
  w: number
  h: number
  rotate: number
  z?: number
}

export interface StickerSpec {
  kind: StickerKind
  /** 贴纸中心落在便签上边缘的哪个位置（0 = 最左，1 = 最右） */
  x: number
  rotate: number
  /** 同类贴纸里的第几张（从 0 起，超出张数后循环） */
  variant: number
  /** 贴纸宽度（设计单位），高度按图片比例自动算 */
  size: number
}

export interface NoteSpec extends SlotBox {
  tone: NoteTone
  sticker: StickerSpec
  /** 不写时按便签宽高比自动选，写了就锁定成这一种画面编排。 */
  mediaLayout?: NoteMediaLayout
}

export type NewNoteSpec = SlotBox & {
  sticker: StickerSpec
  /** hero = 空墙上的主角版；compact = 有项目时右下角的缩小版 */
  variant?: 'hero' | 'compact'
}

export interface DecorSpec {
  /** storyWallAssets 里的键，例如 `decor/object-01`、`img/red-pin-03` */
  asset: string
  x: number
  y: number
  /** 宽度（设计单位），高度按图片比例自动算 */
  w: number
  rotate?: number
  flipX?: boolean
  opacity?: number
  z?: number
}

/** 会从真实项目数据里取值的批注槽位。 */
export type WallCaptionBinding =
  | 'focus-title'
  | 'focus-keywords'
  | 'second-type'
  | 'second-keywords'
  | 'third-content'
  | 'third-audio'
  | 'fourth-media'
  | 'fifth-media'
  | 'sixth-media'
  | 'seventh-media'
  | 'eighth-media'
  | 'ninth-media'
  | 'tenth-media'

export interface CaptionSpec {
  /** 静态批注；如果写了 `binding`，这里只作为取不到数据时的兜底。 */
  text?: string
  /** 动态批注：由项目名称、分析关键词、内容类型和素材统计填充。 */
  binding?: WallCaptionBinding
  x: number
  y: number
  rotate?: number
  /** 字号（设计单位） */
  size?: number
  /** 压在贴图（例如牛皮小签）上时写大一点；默认 1，和贴图同层时文字排在贴图后面 */
  z?: number
}

/**
 * 一根红线：按顺序穿过这些锚点，每一段自然地下垂一点。
 * 锚点一般压在某个图钉下面（见 decor 里对应的图钉贴图）。
 */
export interface ThreadSpec {
  /** 线经过的锚点（设计坐标），至少两个 */
  points: Array<[number, number]>
  /** 每段往下垂多少（设计单位）：0 = 绷直，越大越松 */
  sag?: number
  /** 线宽（设计单位） */
  width?: number
  opacity?: number
  /** 线的层级：默认 1（走在便签背后）；要压在便签纸面上就写大一点（> 便签的 z） */
  z?: number
}

export interface WallLayout {
  width: number
  height: number
  /** 缩放下限：再小就看不清了，宁可让墙面自己滚动 */
  minScale: number
  /** 缩放上限：超大屏上不让一张便签撑满半个屏幕 */
  maxScale: number
  /** 标题区的位置；有项目便签的版式可以不摆标题，直接省掉这个字段 */
  heading?: { x: number; y: number }
  slots: NoteSpec[]
  newNote: NewNoteSpec
  decor: DecorSpec[]
  captions: CaptionSpec[]
  threads?: ThreadSpec[]
}

export interface WallPlan {
  layout: WallLayout
  /** 版式实际使用的画布形状（请求的形状没有版式时会回退到另一种） */
  shape: WallShape
  /** 命中的是哪一张版式（项目数量） */
  key: number
  /** 墙上贴几张项目便签 */
  shown: number
}

const WIDE = { width: 1280, height: 640 } as const
const TALL = { width: 600, height: 820 } as const

/**
 * 便签里画面的编排方式。
 *
 * 旧版无论卡片高矮都用「一张大封面 + 三张小图」，宽卡片分给封面的高度太少，
 * 大封面就压成了一条线。这里按宽高比换编排：竖卡用 feature，稍方的卡用
 * 2×2 的 mosaic，横卡用三张并排的 triptych；单个槽位也可以在版式表里显式锁定。
 */
export function getNoteMediaLayout(
  spec: Pick<NoteSpec, 'w' | 'h' | 'mediaLayout'>,
): NoteMediaLayout {
  if (spec.mediaLayout) return spec.mediaLayout
  const ratio = spec.w / Math.max(1, spec.h)
  if (ratio >= 1.35) return 'triptych'
  if (ratio >= 1.05) return 'mosaic'
  return 'feature'
}

export const STORY_WALL_LAYOUTS: Record<number, Partial<Record<WallShape, WallLayout>>> = {
  // ---------- 0 个项目：整面墙只留给一张「新建项目」大便签 ----------
  // 构图：左上导语 + 中间大便签 + 左下工坊圆戳，
  // 一根红线从左边的图钉出发，拉进大便签背后。
  0: {
    wide: {
      ...WIDE,
      minScale: 0.5,
      maxScale: 1.4,
      heading: { x: 54, y: 34 },
      slots: [],
      newNote: {
        x: 408,
        y: 94,
        w: 468,
        h: 456,
        rotate: -1.5,
        z: 3,
        sticker: { kind: 'pin', x: 0.5, rotate: -6, variant: 2, size: 60 },
      },
      threads: [
        { points: [[304, 274], [400, 344], [540, 392]], sag: 18, width: 2.4 },
      ],
      decor: [
        // 左下角：「故事工坊」的红色圆戳（连着邮戳波纹）
        { asset: 'decor/ticket-stamp-17', x: 74, y: 452, w: 132, rotate: -8, opacity: 0.92, z: 1 },
        // 批注下方的红箭头：指向大便签
        { asset: 'decor/doodle-08', x: 250, y: 330, w: 132, rotate: 5, z: 1 },
        // 右上角的一颗红星
        { asset: 'decor/doodle-21', x: 904, y: 48, w: 44, rotate: 10, z: 1 },
        // 红线起点的那颗图钉
        { asset: 'img/red-pin-06', x: 288, y: 238, w: 32, rotate: 10, z: 4 },
      ],
      captions: [{ text: '从这张便签开始', x: 96, y: 262, rotate: -4.5, size: 25 }],
    },
    tall: {
      ...TALL,
      minScale: 0.34,
      maxScale: 1.3,
      heading: { x: 40, y: 26 },
      slots: [],
      newNote: {
        x: 56,
        y: 168,
        w: 488,
        h: 440,
        rotate: -1.2,
        z: 3,
        sticker: { kind: 'pin', x: 0.5, rotate: -6, variant: 2, size: 56 },
      },
      threads: [
        { points: [[308, 678], [420, 648], [500, 560]], sag: 14, width: 2.2 },
      ],
      decor: [
        // 右上角的一颗红星
        { asset: 'decor/doodle-21', x: 508, y: 44, w: 42, rotate: 12, z: 1 },
        // 左下角：「故事工坊」的红色圆戳
        { asset: 'decor/ticket-stamp-17', x: 44, y: 706, w: 118, rotate: -7, opacity: 0.92, z: 1 },
        // 红线起点的那颗图钉
        { asset: 'img/red-pin-06', x: 292, y: 662, w: 32, rotate: 10, z: 4 },
      ],
      captions: [{ text: '从这张便签开始', x: 86, y: 646, rotate: -3, size: 26 }],
    },
  },

  // ---------- 1 个项目：左上是一张钉住项目的大便签，右下角的「新建项目」小字条压住它一角 ----------
  1: {
    wide: {
      ...WIDE,
      minScale: 0.5,
      maxScale: 1.4,
      slots: [
        {
          x: 66,
          y: 26,
          w: 610,
          h: 574,
          rotate: -1.4,
          z: 3,
          tone: 'cream',
          sticker: { kind: 'tape', x: 0.09, rotate: -30, variant: 0, size: 104 },
        },
      ],
      newNote: {
        x: 604,
        y: 302,
        w: 298,
        h: 306,
        rotate: 3.4,
        z: 4,
        variant: 'compact',
        sticker: { kind: 'pin', x: 0.5, rotate: 8, variant: 2, size: 48 },
      },
      threads: [
        // 从「新建项目」上的图钉拉出去，钉到右上角那张牛皮小签上，再连到更右边的一颗图钉
        { points: [[753, 318], [858, 222], [958, 118]], sag: 16, width: 2.4 },
        { points: [[972, 108], [1088, 112], [1204, 152]], sag: 18, width: 2.4 },
      ],
      decor: [
        // 大便签右上角贴的一条和纸胶带
        { asset: 'img/tape-08', x: 606, y: 10, w: 112, rotate: 24, z: 5 },
        // 右上角的牛皮小签 + 压在签孔上的图钉
        { asset: 'decor/stationery-26', x: 950, y: 62, w: 178, rotate: 5, z: 1 },
        { asset: 'img/red-pin-06', x: 950, y: 96, w: 28, rotate: 10, z: 4 },
        // 更右边的一颗图钉：红线到这儿为止
        { asset: 'img/red-pin-09', x: 1190, y: 134, w: 30, rotate: -8, z: 4 },
        // 右侧的一颗手绘红星
        { asset: 'decor/doodle-21', x: 1204, y: 224, w: 44, rotate: 12, z: 1 },
        // 右下角：「故事工坊」的红色圆戳
        { asset: 'decor/ticket-stamp-17', x: 1016, y: 486, w: 126, rotate: -6, opacity: 0.92, z: 1 },
      ],
      captions: [
        { binding: 'focus-title', x: 988, y: 92, rotate: 5, size: 16.5 },
        { text: '下一个故事，等你来写', x: 1000, y: 406, rotate: -3, size: 22 },
      ],
    },
    tall: {
      ...TALL,
      minScale: 0.34,
      maxScale: 1.3,
      slots: [
        {
          x: 24,
          y: 16,
          w: 520,
          h: 548,
          rotate: -1.2,
          z: 3,
          tone: 'cream',
          sticker: { kind: 'tape', x: 0.09, rotate: -30, variant: 0, size: 92 },
        },
      ],
      newNote: {
        x: 300,
        y: 500,
        w: 250,
        h: 260,
        rotate: 3.2,
        z: 4,
        variant: 'compact',
        sticker: { kind: 'pin', x: 0.5, rotate: 8, variant: 2, size: 42 },
      },
      decor: [
        // 大便签右上角贴的一条和纸胶带
        { asset: 'img/tape-08', x: 466, y: 4, w: 96, rotate: 24, z: 5 },
        // 左下角：「故事工坊」的红色圆戳
        { asset: 'decor/ticket-stamp-17', x: 30, y: 668, w: 112, rotate: -6, opacity: 0.92, z: 1 },
        // 右下角的一颗手绘红星
        { asset: 'decor/doodle-21', x: 552, y: 604, w: 38, rotate: 12, z: 1 },
      ],
      captions: [{ text: '下一个故事，等你来写', x: 34, y: 622, rotate: -3, size: 21 }],
    },
  },

  // ---------- 2 个项目：左边一张横向大便签，右边一张竖的大便签，新建项目的小字条压在两张中间 ----------
  2: {
    wide: {
      ...WIDE,
      minScale: 0.5,
      maxScale: 1.4,
      slots: [
        // 第一个项目：左上，横向大便签
        {
          x: 32,
          y: 18,
          w: 540,
          h: 480,
          rotate: -1.3,
          z: 3,
          tone: 'cream',
          sticker: { kind: 'tape', x: 0.09, rotate: -30, variant: 0, size: 96 },
        },
        // 第二个项目：右侧，竖向大便签
        {
          x: 640,
          y: 28,
          w: 372,
          h: 508,
          rotate: 2.2,
          z: 4,
          tone: 'cream',
          sticker: { kind: 'pin', x: 0.16, rotate: 8, variant: 2, size: 46 },
        },
      ],
      newNote: {
        x: 404,
        y: 258,
        w: 310,
        h: 318,
        rotate: -2.2,
        z: 6,
        variant: 'compact',
        sticker: { kind: 'pin', x: 0.5, rotate: 8, variant: 2, size: 46 },
      },
      threads: [
        // 从左边便签上沿的图钉拉出一根红线，从两张便签上方绕过去，钉到右边那张的图钉上
        { points: [[410, 38], [520, 86], [610, 42], [682, 26]], sag: 10, width: 2.4, z: 5 },
        // 再从右边图钉贴着便签左沿垂下，拉回中间「新建项目」的图钉
        { points: [[686, 30], [628, 52], [604, 132], [572, 244]], sag: 10, width: 2.4, z: 5 },
      ],
      decor: [
        // 左上大便签右上角贴的和纸胶带
        { asset: 'img/tape-08', x: 510, y: 2, w: 96, rotate: 24, z: 5 },
        // 红线的起点：钉在左边大便签上沿的小图钉
        { asset: 'img/red-pin-06', x: 386, y: 14, w: 30, rotate: 8, z: 7 },
        // 右上角的牛皮小签 + 压在签孔上的图钉
        { asset: 'decor/stationery-26', x: 1094, y: 54, w: 164, rotate: 5, z: 1 },
        { asset: 'img/red-pin-09', x: 1090, y: 88, w: 26, rotate: -8, z: 7 },
        // 右中一颗手绘红星
        { asset: 'decor/doodle-21', x: 1164, y: 212, w: 42, rotate: 12, z: 1 },
        // 右下角「故事工坊」的红色圆戳
        { asset: 'decor/ticket-stamp-17', x: 1104, y: 468, w: 122, rotate: -6, opacity: 0.92, z: 1 },
        // 左下角另一张牛皮小签 + 图钉
        { asset: 'decor/stationery-26', x: 44, y: 508, w: 156, rotate: -4, z: 1 },
        { asset: 'img/red-pin-06', x: 42, y: 538, w: 24, rotate: 10, z: 7 },
      ],
      captions: [
        { binding: 'second-keywords', x: 1116, y: 80, rotate: 5, size: 14.5 },
        { text: '两段故事，各自成篇', x: 1088, y: 388, rotate: -3, size: 21 },
        { binding: 'focus-title', x: 78, y: 536, rotate: -4, size: 14.5 },
      ],
    },
    tall: {
      ...TALL,
      minScale: 0.34,
      maxScale: 1.3,
      slots: [
        {
          x: 20,
          y: 12,
          w: 500,
          h: 440,
          rotate: -1.3,
          z: 3,
          tone: 'cream',
          sticker: { kind: 'tape', x: 0.09, rotate: -30, variant: 0, size: 84 },
        },
        {
          x: 120,
          y: 430,
          w: 440,
          h: 380,
          rotate: 1.6,
          z: 4,
          tone: 'cream',
          sticker: { kind: 'pin', x: 0.5, rotate: 8, variant: 2, size: 42 },
        },
      ],
      newNote: {
        x: 20,
        y: 506,
        w: 244,
        h: 256,
        rotate: -2.2,
        z: 6,
        variant: 'compact',
        sticker: { kind: 'pin', x: 0.5, rotate: 8, variant: 2, size: 42 },
      },
      threads: [
        // 上面那张便签的图钉拉一根红线下来，钉到下面那张的图钉上
        { points: [[384, 36], [422, 186], [352, 412]], sag: 14, width: 2.2, z: 5 },
      ],
      decor: [
        // 大便签右上角的和纸胶带
        { asset: 'img/tape-08', x: 452, y: -4, w: 92, rotate: 24, z: 5 },
        // 红线起点的图钉
        { asset: 'img/red-pin-06', x: 370, y: 14, w: 28, rotate: 8, z: 7 },
        // 右侧一颗红星
        { asset: 'decor/doodle-21', x: 548, y: 306, w: 38, rotate: 12, z: 1 },
      ],
      captions: [{ text: '两段故事，各自成篇', x: 498, y: 182, rotate: 90, size: 16 }],
    },
  },

  // ---------- 3 个项目：左边一张大便签，右边两张上下叠放，中间插一张「开始新故事」大便签 ----------
  // 构图：三张项目便签围着中间的新建便签，红线从左上小签一路串到右边两张便签的图钉上
  3: {
    wide: {
      ...WIDE,
      minScale: 0.5,
      maxScale: 1.4,
      slots: [
        // 第一个项目（最新）：左侧横向大便签，图钉钉住左上角
        {
          x: 26,
          y: 42,
          w: 464,
          h: 490,
          rotate: -1.5,
          z: 3,
          tone: 'cream',
          sticker: { kind: 'pin', x: 0.07, rotate: 10, variant: 3, size: 44 },
        },
        // 第二个项目：右上角的小便签，图钉钉在左上
        {
          x: 898,
          y: 28,
          w: 344,
          h: 290,
          rotate: 2,
          z: 4,
          tone: 'cream',
          sticker: { kind: 'pin', x: 0.12, rotate: 10, variant: 5, size: 38 },
        },
        // 第三个项目：右下角，比右上那张略宽、向左错开一点，图钉钉在上沿中间
        {
          x: 852,
          y: 330,
          w: 352,
          h: 290,
          rotate: -1.8,
          z: 4,
          tone: 'cream',
          sticker: { kind: 'pin', x: 0.55, rotate: 8, variant: 8, size: 36 },
        },
      ],
      newNote: {
        x: 488,
        y: 84,
        w: 346,
        h: 470,
        rotate: -1.8,
        z: 2,
        variant: 'hero',
        sticker: { kind: 'pin', x: 0.5, rotate: 8, variant: 2, size: 44 },
      },
      threads: [
        // 从「本季度重点」小签上的图钉出发，红线往右掠过新建便签上方，钉到右上角那张便签的图钉
        { points: [[484, 47], [590, 32], [700, 18], [812, 22], [936, 24]], sag: 10, width: 2.4, z: 5 },
        // 再从右上角图钉沿新建便签右沿垂下，拉回右下角那张便签的图钉
        { points: [[939, 25], [874, 108], [858, 200], [880, 286], [980, 321], [1046, 331]], sag: 9, width: 2.4, z: 5 },
        // 从右下角图钉再拉一根短线到右下角的定版小签
        { points: [[1049, 334], [1106, 432], [1158, 522], [1112, 585]], sag: 8, width: 2.2, z: 5 },
      ],
      decor: [
        // 左上大便签右上角别着的牛皮小签：图钉的底座落在签孔上，文字只占用孔右侧的空白纸面。
        { asset: 'decor/stationery-26', x: 404, y: 12, w: 144, rotate: 6, z: 5 },
        { asset: 'img/red-pin-06', x: 410.9, y: 28.3, w: 28, rotate: 8, z: 7 },
        // 右上角的一颗手绘星
        { asset: 'decor/doodle-21', x: 1240, y: 40, w: 32, rotate: 12, z: 1 },
        // 右下角的内容小签：图钉同样压住左端的签孔，文字在孔右侧居中。
        { asset: 'decor/stationery-26', x: 1088, y: 556, w: 144, rotate: -4, z: 5 },
        { asset: 'img/red-pin-06', x: 1094.85, y: 580.9, w: 28, rotate: 8, z: 7 },
        // 左下角：一张复古票根压在便签角下，像贴在墙上的小照片
        { asset: 'decor/ticket-stamp-01', x: 52, y: 520, w: 104, rotate: -5, z: 1 },
        // 左下角：「故事工坊」红色圆戳
        { asset: 'decor/ticket-stamp-17', x: 216, y: 556, w: 108, rotate: -7, opacity: 0.92, z: 1 },
      ],
      captions: [
        { binding: 'focus-title', x: 463.6, y: 45.9, rotate: 6, size: 16.5, z: 6 },
        { binding: 'third-content', x: 1145.1, y: 588.1, rotate: -4, size: 15, z: 6 },
        { text: '三段故事，各成篇章', x: 520, y: 588, rotate: -3, size: 21 },
      ],
    },
    tall: {
      width: 600,
      height: 1040,
      minScale: 0.3,
      maxScale: 1.3,
      slots: [
        // 第一个项目：顶部大便签，和纸胶带贴住左上
        {
          x: 22,
          y: 14,
          w: 436,
          h: 360,
          rotate: -1.2,
          z: 3,
          tone: 'cream',
          sticker: { kind: 'tape', x: 0.09, rotate: -30, variant: 0, size: 86 },
        },
        // 第二个项目：向右错开压在第一张下面，图钉钉在左上
        {
          x: 142,
          y: 384,
          w: 432,
          h: 322,
          rotate: 1.5,
          z: 4,
          tone: 'cream',
          sticker: { kind: 'pin', x: 0.16, rotate: 8, variant: 5, size: 42 },
        },
        // 第三个项目：再回到左边，图钉钉在上沿中间
        {
          x: 20,
          y: 724,
          w: 410,
          h: 296,
          rotate: -1.6,
          z: 4,
          tone: 'cream',
          sticker: { kind: 'pin', x: 0.55, rotate: 8, variant: 8, size: 38 },
        },
      ],
      newNote: {
        x: 344,
        y: 772,
        w: 244,
        h: 262,
        rotate: -2.4,
        z: 2,
        variant: 'compact',
        sticker: { kind: 'pin', x: 0.5, rotate: 8, variant: 2, size: 40 },
      },
      threads: [
        // 从顶部大便签上沿的图钉拉一根红线，绕到第二张便签的图钉
        { points: [[378, 33], [352, 164], [260, 310], [211, 381]], sag: 12, width: 2.2, z: 5 },
        // 再从第二张图钉贴着左边垂下，钉到第三张便签的图钉
        { points: [[211, 382], [152, 420], [106, 520], [118, 646], [245, 722]], sag: 10, width: 2.2, z: 5 },
      ],
      decor: [
        // 顶部大便签上沿的图钉：红线的起点
        { asset: 'img/red-pin-06', x: 364, y: 16, w: 28, rotate: 8, z: 7 },
        // 右上角的一颗手绘星
        { asset: 'decor/doodle-21', x: 552, y: 42, w: 36, rotate: 12, z: 1 },
        // 左侧空隙里的「故事工坊」红色圆戳（避开垂下来的红线）
        { asset: 'decor/ticket-stamp-17', x: 8, y: 596, w: 96, rotate: -7, opacity: 0.92, z: 1 },
      ],
      captions: [
        { text: '三段故事，各成篇章', x: 566, y: 112, rotate: 90, size: 16 },
      ],
    },
  },

  // ---------- 4 个项目：四张项目便签围着中间的新建便签，像一张摊开的导演板 ----------
  // 构图：左上最大的一张横便签压住画面，右侧竖便签拉出纵深；底部左右各一张小横便签，
  // 新建项目的大便签插在四张之间，牛皮签、便利贴和红线把各自的松线头串起来。
  4: {
    wide: {
      ...WIDE,
      minScale: 0.5,
      maxScale: 1.4,
      slots: [
        // 第一个项目：左上横向大便签，左上角和纸胶带，右上角另钉一颗红图钉
        {
          x: 16,
          y: 18,
          w: 520,
          h: 330,
          rotate: -1.4,
          z: 3,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'tape', x: 0.085, rotate: -28, variant: 1, size: 94 },
        },
        // 第二个项目：右侧竖便签，红图钉钉在上沿中间
        {
          x: 950,
          y: 14,
          w: 314,
          h: 366,
          rotate: 1.7,
          z: 4,
          tone: 'cream',
          mediaLayout: 'feature',
          sticker: { kind: 'pin', x: 0.52, rotate: 8, variant: 5, size: 40 },
        },
        // 第三个项目：左下小横便签，和纸胶带贴在上沿
        {
          x: 22,
          y: 382,
          w: 396,
          h: 242,
          rotate: 1.1,
          z: 4,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'tape', x: 0.43, rotate: 12, variant: 2, size: 82 },
        },
        // 第四个项目：右下小横便签，红图钉按在左上角
        {
          x: 862,
          y: 394,
          w: 398,
          h: 240,
          rotate: -1.2,
          z: 4,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.07, rotate: 10, variant: 9, size: 36 },
        },
      ],
      newNote: {
        x: 520,
        y: 134,
        w: 350,
        h: 454,
        rotate: -1.8,
        z: 2,
        variant: 'hero',
        sticker: { kind: 'pin', x: 0.5, rotate: 8, variant: 2, size: 44 },
      },
      threads: [
        // 左上红图钉拉过顶部留白，钉到右侧竖便签的图钉
        { points: [[470, 21], [594, 60], [734, 54], [852, 34], [1114, 24]], sag: 11, width: 2.4, z: 2 },
        // 从右侧图钉沿两张右边便签之间的缝隙垂下去，绕到右下的黄铜钉
        { points: [[1114, 25], [1028, 122], [922, 222], [906, 320], [1006, 374], [1202, 390]], sag: 10, width: 2.4, z: 2 },
        // 新建便签的图钉向左下斜拉一根，钉在左下便签右上角的红图钉上
        { points: [[695, 136], [620, 190], [546, 266], [464, 342], [371, 389]], sag: 13, width: 2.3, z: 2 },
      ],
      decor: [
        // 左上大便签右上角与中段的黄铜钉：一个固定纸角，一个压住长边
        { asset: 'img/red-pin-06', x: 454, y: 5, w: 30, rotate: 8, z: 7 },
        { asset: 'img/brass-pin-02', x: 272, y: 4, w: 30, rotate: -6, z: 7 },
        // 左下便签右上角的红图钉（第三根红线的终点）
        { asset: 'img/red-pin-08', x: 356, y: 374, w: 28, rotate: 8, z: 7 },
        // 右下便签上沿的黄铜钉，同时压住「素材已同步」小签
        { asset: 'img/brass-pin-08', x: 1188, y: 375, w: 30, rotate: 6, z: 7 },
        // 中间偏上的牛皮小签：斜压在新建便签的右上角
        { asset: 'decor/stationery-26', x: 776, y: 86, w: 150, rotate: 5, z: 7 },
        // 右侧黄色便签，写下一条声音备注
        { asset: 'decor/sticky-note-01', x: 816, y: 266, w: 104, rotate: 6, z: 7 },
        // 指向右侧竖便签的手绘红箭头
        { asset: 'decor/doodle-08', x: 902, y: 228, w: 48, rotate: -6, z: 7 },
        // 右下便签上沿的入库小签
        { asset: 'decor/stationery-26', x: 1112, y: 340, w: 140, rotate: -3, z: 7 },
        // 新建便签与左下便签之间的粉色配乐便签
        { asset: 'decor/sticky-note-03', x: 424, y: 486, w: 110, rotate: 4, z: 7 },
        // 右上留白里的一颗手绘星
        { asset: 'decor/doodle-21', x: 888, y: 0, w: 30, rotate: 12, z: 1 },
      ],
      captions: [
        { binding: 'focus-title', x: 826, y: 106, rotate: 4, size: 15, z: 8 },
        { binding: 'focus-keywords', x: 798, y: 133, rotate: 4, size: 14, z: 8 },
        { binding: 'second-type', x: 829, y: 304, rotate: 5, size: 12.5, z: 8 },
        { binding: 'second-keywords', x: 824, y: 330, rotate: 5, size: 12, z: 8 },
        { binding: 'fourth-media', x: 1126, y: 361, rotate: -2, size: 14, z: 8 },
        { binding: 'third-content', x: 442, y: 503, rotate: 4, size: 13.5, z: 8 },
        { binding: 'third-audio', x: 439, y: 529, rotate: 4, size: 12.5, z: 8 },
        { text: '四个故事，慢慢排成一部片子', x: 490, y: 608, rotate: -2, size: 18 },
      ],
    },
    tall: {
      width: 600,
      height: 1360,
      minScale: 0.3,
      maxScale: 1.3,
      slots: [
        // 第一个项目：顶部大便签，和纸胶带贴住左上
        {
          x: 18,
          y: 14,
          w: 440,
          h: 300,
          rotate: -1.2,
          z: 3,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'tape', x: 0.09, rotate: -30, variant: 0, size: 86 },
        },
        // 第二个项目：向右错开压在顶部便签下沿，图钉钉在左上
        {
          x: 144,
          y: 286,
          w: 438,
          h: 286,
          rotate: 1.4,
          z: 4,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.16, rotate: 8, variant: 5, size: 42 },
        },
        // 第三个项目：再向左回摆，上沿中间钉一颗图钉
        {
          x: 144,
          y: 808,
          w: 438,
          h: 276,
          rotate: -1.5,
          z: 4,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.55, rotate: 8, variant: 8, size: 38 },
        },
        // 第四个项目：底部向左收，图钉落在上沿中间
        {
          x: 18,
          y: 1072,
          w: 440,
          h: 266,
          rotate: 1.2,
          z: 4,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.52, rotate: 8, variant: 9, size: 36 },
        },
      ],
      newNote: {
        x: 18,
        y: 540,
        w: 252,
        h: 286,
        rotate: -2.2,
        z: 2,
        variant: 'compact',
        sticker: { kind: 'pin', x: 0.5, rotate: 8, variant: 2, size: 40 },
      },
      threads: [
        // 第一张的图钉牵到第二张的图钉
        { points: [[411, 22], [452, 124], [360, 244], [215, 290]], sag: 13, width: 2.2, z: 2 },
        // 第二张的图钉垂到新建便签的图钉
        { points: [[214, 291], [182, 388], [104, 472], [144, 540]], sag: 10, width: 2.2, z: 2 },
        // 新建便签的图钉再拉到第三张的图钉
        { points: [[145, 542], [282, 642], [350, 740], [385, 812]], sag: 12, width: 2.2, z: 2 },
        // 第三张的图钉一路垂到第四张的图钉
        { points: [[385, 813], [430, 920], [332, 1020], [247, 1076]], sag: 11, width: 2.2, z: 2 },
      ],
      decor: [
        // 顶部大便签右上角的红图钉（第一根红线的起点）
        { asset: 'img/red-pin-06', x: 396, y: 6, w: 28, rotate: 8, z: 7 },
        // 右上留白的牛皮小签
        { asset: 'decor/stationery-26', x: 440, y: 30, w: 150, rotate: 4, z: 7 },
        // 右上角的一颗手绘星
        { asset: 'decor/doodle-21', x: 530, y: 12, w: 34, rotate: 12, z: 1 },
        // 新建便签右侧的黄色声音便签
        { asset: 'decor/sticky-note-01', x: 456, y: 604, w: 104, rotate: 6, z: 7 },
        // 指向第二张便签的红色手绘箭头
        { asset: 'decor/doodle-08', x: 444, y: 118, w: 62, rotate: 48, z: 7 },
        // 第三、四张之间的同步小签
        { asset: 'decor/stationery-26', x: 448, y: 1028, w: 132, rotate: -3, z: 7 },
        // 左下留白的粉色配乐便签
        { asset: 'decor/sticky-note-03', x: 18, y: 916, w: 108, rotate: -4, z: 7 },
      ],
      captions: [
        { binding: 'focus-title', x: 462, y: 46, rotate: 4, size: 14, z: 8 },
        { binding: 'focus-keywords', x: 452, y: 70, rotate: 4, size: 12.5, z: 8 },
        { binding: 'second-type', x: 468, y: 640, rotate: 5, size: 13, z: 8 },
        { binding: 'second-keywords', x: 465, y: 663, rotate: 5, size: 11.5, z: 8 },
        { binding: 'fourth-media', x: 460, y: 1052, rotate: -2, size: 13.5, z: 8 },
        { binding: 'third-content', x: 32, y: 936, rotate: -4, size: 13, z: 8 },
        { binding: 'third-audio', x: 30, y: 961, rotate: -4, size: 12, z: 8 },
        { text: '四段故事，一条线索', x: 560, y: 580, rotate: 90, size: 16 },
      ],
    },
  },

  // ---------- 5 个项目：中间留给新建项目，五张项目便签像分镜纸一样摊满整块板 ----------
  // 构图：左上最大的一张项目便签，右上竖便签；下方左、中、右三张便签错落排开。
  // 竖向构图多出一张便签后单独加高画布，五张便签依次左右回摆。
  5: {
    wide: {
      width: 1440,
      height: 720,
      minScale: 0.48,
      maxScale: 1.4,
      slots: [
        // 第一个项目：左上最大的一张横便签，大封面 + 三张小图
        {
          x: 20,
          y: 18,
          w: 563,
          h: 392,
          rotate: -1.3,
          z: 5,
          tone: 'cream',
          mediaLayout: 'feature',
          sticker: { kind: 'pin', x: 0.055, rotate: 10, variant: 3, size: 42 },
        },
        // 第二个项目：右上竖便签，红图钉钉在左上，右边再压一颗黄铜钉
        {
          x: 1105,
          y: 16,
          w: 315,
          h: 360,
          rotate: 1.7,
          z: 5,
          tone: 'cream',
          mediaLayout: 'feature',
          sticker: { kind: 'pin', x: 0.12, rotate: 8, variant: 5, size: 38 },
        },
        // 第三个项目：左下四宫格，和纸胶带不抢画面，红图钉钉住左上
        {
          x: 20,
          y: 452,
          w: 360,
          // 比同排两张更高，纸角越过画布下沿后被桌面自然压住。
          h: 316,
          rotate: 3.4,
          z: 5,
          tone: 'cream',
          mediaLayout: 'mosaic',
          sticker: { kind: 'pin', x: 0.09, rotate: 10, variant: 8, size: 36 },
        },
        // 第四个项目：下方中间，三张竖画面并排，图钉钉在上沿中间
        {
          x: 484,
          y: 396,
          w: 371,
          h: 300,
          rotate: -2.8,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.5, rotate: 8, variant: 2, size: 34 },
        },
        // 第五个项目：右下横向大便签，三张画面并排
        {
          x: 846,
          y: 418,
          w: 563,
          h: 244,
          rotate: 2.2,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.08, rotate: 10, variant: 9, size: 36 },
        },
      ],
      newNote: {
        x: 585,
        y: 32,
        w: 394,
        h: 420,
        rotate: -1.7,
        z: 4,
        variant: 'hero',
        sticker: { kind: 'pin', x: 0.5, rotate: 8, variant: 2, size: 42 },
      },
      threads: [
        // 左上黄铜钉拉过顶部留白，接到右上竖便签的红图钉
        { points: [[533, 22], [664, 74], [776, 92], [900, 78], [1035, 38], [1143, 24]], sag: 10, width: 2.4, z: 2 },
        // 右上红图钉沿着新建便签右侧的空隙垂到右下便签
        { points: [[1143, 24], [1062, 96], [1019, 186], [1006, 286], [979, 360], [891, 414]], sag: 12, width: 2.4, z: 2 },
        // 新建便签的图钉往左下牵到中间便签
        { points: [[782, 35], [846, 140], [812, 270], [736, 356], [669, 399]], sag: 13, width: 2.3, z: 2 },
        // 中间便签再向左回拉，钉在左下便签的黄铜钉上
        { points: [[669, 400], [602, 500], [473, 510], [333, 458]], sag: 10, width: 2.2, z: 2 },
      ],
      decor: [
        // 几颗黄铜钉，和各张便签左上角的红图钉一起把红线串起来
        { asset: 'img/brass-pin-02', x: 517, y: 2, w: 30, rotate: -6, z: 7 },
        { asset: 'img/brass-pin-08', x: 1377, y: 2, w: 30, rotate: 6, z: 7 },
        { asset: 'img/brass-pin-02', x: 319, y: 442, w: 28, rotate: -6, z: 7 },
        { asset: 'img/brass-pin-08', x: 785, y: 377, w: 28, rotate: 6, z: 7 },
        { asset: 'img/brass-pin-02', x: 1335, y: 411, w: 30, rotate: -5, z: 7 },
        // 顶部牛皮小签：写当前主项目的名字与分析关键词
        { asset: 'decor/stationery-26', x: 923, y: 42, w: 146, rotate: 4, z: 7 },
        { asset: 'img/brass-pin-02', x: 938, y: 43, w: 26, rotate: -5, z: 8 },
        // 左下与中下两张便签之间塞两张窄便签，分别写第二个项目和第三个项目
        { asset: 'decor/sticky-note-01', x: 391, y: 470, w: 96, rotate: -4, z: 7 },
        { asset: 'decor/sticky-note-03', x: 395, y: 586, w: 96, rotate: 3, z: 7 },
        // 中下空白处的素材小签
        { asset: 'decor/stationery-26', x: 392, y: 656, w: 116, rotate: -3, z: 7 },
        // 右下便签上沿的同步小签
        { asset: 'decor/stationery-26', x: 1243, y: 368, w: 130, rotate: 3, z: 7 },
        // 指向第五张便签的手绘红箭头
        { asset: 'decor/doodle-08', x: 1207, y: 278, w: 56, rotate: -18, flipX: true, z: 7 },
        // 右上装饰星
        { asset: 'decor/doodle-21', x: 1046, y: 2, w: 30, rotate: 12, z: 1 },
      ],
      captions: [
        { binding: 'focus-title', x: 957, y: 58, rotate: 4, size: 14.5, z: 8 },
        { binding: 'focus-keywords', x: 939, y: 82, rotate: 4, size: 12, z: 8 },
        { binding: 'second-type', x: 405, y: 487, rotate: -4, size: 12.5, z: 8 },
        { binding: 'second-keywords', x: 402, y: 510, rotate: -4, size: 11.5, z: 8 },
        { binding: 'third-content', x: 408, y: 603, rotate: 3, size: 12.5, z: 8 },
        { binding: 'third-audio', x: 406, y: 627, rotate: 3, size: 11.5, z: 8 },
        { binding: 'fourth-media', x: 404, y: 670, rotate: -3, size: 11.5, z: 8 },
        { binding: 'fifth-media', x: 1257, y: 379, rotate: 3, size: 12.5, z: 8 },
      ],
    },
    tall: {
      width: 600,
      height: 1620,
      minScale: 0.3,
      maxScale: 1.3,
      slots: [
        // 第一个项目：顶部大便签
        {
          x: 18,
          y: 14,
          w: 440,
          h: 300,
          rotate: -1.2,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'tape', x: 0.09, rotate: -30, variant: 0, size: 86 },
        },
        // 第二个项目：向右错开
        {
          x: 144,
          y: 286,
          w: 438,
          h: 286,
          rotate: 1.4,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.16, rotate: 8, variant: 5, size: 42 },
        },
        // 第三个项目：回到右边，上沿中间钉图钉
        {
          x: 144,
          y: 804,
          w: 438,
          h: 300,
          rotate: -2.1,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.55, rotate: 8, variant: 8, size: 38 },
        },
        // 第四个项目：向左回摆
        {
          x: 18,
          y: 1090,
          w: 430,
          h: 236,
          rotate: 2.4,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.52, rotate: 8, variant: 9, size: 36 },
        },
        // 第五个项目：最后一张向右收回到画面边缘
        {
          x: 144,
          y: 1332,
          w: 446,
          h: 272,
          rotate: -1.8,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.14, rotate: 8, variant: 3, size: 38 },
        },
      ],
      newNote: {
        x: 18,
        y: 540,
        w: 252,
        h: 286,
        rotate: -2.2,
        z: 4,
        variant: 'compact',
        sticker: { kind: 'pin', x: 0.5, rotate: 8, variant: 2, size: 40 },
      },
      threads: [
        { points: [[411, 22], [452, 124], [360, 244], [214, 290]], sag: 13, width: 2.2, z: 2 },
        { points: [[214, 291], [182, 388], [104, 472], [144, 540]], sag: 10, width: 2.2, z: 2 },
        { points: [[145, 542], [282, 642], [350, 738], [385, 807]], sag: 12, width: 2.2, z: 2 },
        { points: [[385, 808], [430, 930], [330, 1030], [242, 1093]], sag: 11, width: 2.2, z: 2 },
        { points: [[242, 1094], [310, 1174], [288, 1262], [206, 1336]], sag: 10, width: 2.2, z: 2 },
      ],
      decor: [
        { asset: 'img/red-pin-06', x: 396, y: 6, w: 28, rotate: 8, z: 7 },
        { asset: 'decor/stationery-26', x: 440, y: 30, w: 150, rotate: 4, z: 7 },
        { asset: 'decor/doodle-21', x: 530, y: 12, w: 34, rotate: 12, z: 1 },
        { asset: 'decor/sticky-note-01', x: 456, y: 604, w: 104, rotate: 6, z: 7 },
        { asset: 'decor/doodle-08', x: 444, y: 118, w: 62, rotate: 48, z: 7 },
        { asset: 'decor/sticky-note-03', x: 18, y: 916, w: 108, rotate: -4, z: 7 },
        { asset: 'decor/stationery-26', x: 448, y: 1028, w: 132, rotate: -3, z: 7 },
        { asset: 'decor/stationery-26', x: 448, y: 1268, w: 132, rotate: -3, z: 7 },
      ],
      captions: [
        { binding: 'focus-title', x: 462, y: 46, rotate: 4, size: 14, z: 8 },
        { binding: 'focus-keywords', x: 452, y: 70, rotate: 4, size: 12.5, z: 8 },
        { binding: 'second-type', x: 468, y: 640, rotate: 5, size: 13, z: 8 },
        { binding: 'second-keywords', x: 465, y: 663, rotate: 5, size: 11.5, z: 8 },
        { binding: 'third-content', x: 32, y: 936, rotate: -4, size: 13, z: 8 },
        { binding: 'third-audio', x: 30, y: 961, rotate: -4, size: 12, z: 8 },
        { binding: 'fourth-media', x: 460, y: 1052, rotate: -2, size: 13, z: 8 },
        { binding: 'fifth-media', x: 460, y: 1292, rotate: -2, size: 13, z: 8 },
        { text: '五段故事，五条线索', x: 560, y: 580, rotate: 90, size: 16 },
      ],
    },
  },

  // ---------- 6 个项目：六张项目便签围着中央的新建便签，像一张摊开的六格导演板 ----------
  // 构图：上方三张（左横、中竖、右长竖），左侧一张竖便签，下方左右各一张横便签；
  // 新建便签压在中央，红线和便签条把六张画纸串成一整块板。
  6: {
    wide: {
      width: 1700,
      height: 850,
      minScale: 0.46,
      maxScale: 1.4,
      slots: [
        // 第一个项目：左上横向大便签，三张画面并排
        {
          x: 27,
          y: 12,
          w: 595,
          h: 300,
          rotate: -1.5,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.08, rotate: 10, variant: 3, size: 38 },
        },
        // 第二个项目：上方中间的方形便签，四宫格
        {
          x: 792,
          y: 16,
          w: 348,
          h: 312,
          rotate: 1.8,
          z: 6,
          tone: 'cream',
          mediaLayout: 'mosaic',
          sticker: { kind: 'pin', x: 0.52, rotate: 8, variant: 5, size: 36 },
        },
        // 第三个项目：右上长竖便签，放大并加高，作为右侧的视觉支柱
        {
          x: 1259,
          y: 10,
          w: 414,
          h: 474,
          rotate: 1.4,
          z: 5,
          tone: 'cream',
          mediaLayout: 'feature',
          sticker: { kind: 'pin', x: 0.12, rotate: 8, variant: 8, size: 40 },
        },
        // 第四个项目：左侧竖便签，放大一圈并压住左上大便签的下沿
        {
          x: 24,
          y: 298,
          w: 404,
          h: 292,
          rotate: -2.4,
          z: 7,
          tone: 'cream',
          mediaLayout: 'mosaic',
          sticker: { kind: 'pin', x: 0.1, rotate: 10, variant: 9, size: 38 },
        },
        // 第五个项目：左下横便签，放大到和右侧便签接近的分量
        {
          x: 117,
          y: 596,
          w: 537,
          h: 242,
          rotate: 1.1,
          z: 8,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.16, rotate: 8, variant: 2, size: 38 },
        },
        // 第六个项目：右下横便签，和左下的第五张错开半张纸
        {
          x: 1121,
          y: 566,
          w: 521,
          h: 252,
          rotate: -1.8,
          z: 6,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.52, rotate: 8, variant: 5, size: 36 },
        },
      ],
      newNote: {
        x: 603,
        y: 290,
        w: 486,
        h: 452,
        rotate: -1.2,
        z: 4,
        variant: 'hero',
        sticker: { kind: 'pin', x: 0.5, rotate: 8, variant: 2, size: 42 },
      },
      threads: [
        // 左上红图钉越过顶部留白，接到右上黄铜钉
        {
          points: [[592, 15], [691, 52], [781, 70], [877, 74], [962, 52], [1052, 50], [1155, 32], [1308, 12]],
          sag: 9,
          width: 2.3,
          z: 2,
        },
        // 右上黄铜钉沿右侧外缘绕一圈，垂到右下便签的图钉
        {
          points: [[1310, 12], [1410, 66], [1527, 124], [1631, 210], [1684, 312], [1660, 410], [1583, 470], [1554, 518], [1527, 558], [1395, 568]],
          sag: 13,
          width: 2.4,
          z: 2,
        },
        // 中央新建便签的图钉向左下拉，经过便利贴缝隙，钉在左下便签
        {
          points: [[847, 291], [773, 278], [717, 316], [677, 386], [640, 450], [595, 514], [473, 576], [203, 596]],
          sag: 12,
          width: 2.2,
          z: 2,
        },
        // 中央图钉再向右下牵一条，落到第六张便签上
        {
          points: [[850, 293], [935, 310], [1031, 344], [1084, 412], [1102, 486], [1140, 542], [1222, 566], [1392, 568]],
          sag: 10,
          width: 2.2,
          z: 2,
        },
        // 两张底部横便签之间再绕一道松线，把左右两半收在一起
        {
          points: [[205, 598], [425, 546], [645, 616], [744, 720], [869, 768], [1007, 748], [1137, 676], [1341, 586]],
          sag: 11,
          width: 2.1,
          z: 2,
        },
      ],
      decor: [
        // 红线起点：左上和右上各一颗图钉
        { asset: 'img/red-pin-06', x: 576, y: 2, w: 30, rotate: 8, z: 9 },
        { asset: 'img/brass-pin-08', x: 1609, y: 0, w: 30, rotate: 6, z: 9 },
        // 左侧上下两张便利贴，记录当前主项目和第二个项目的线索
        { asset: 'decor/sticky-note-01', x: 456, y: 344, w: 92, rotate: -4, z: 7 },
        { asset: 'decor/sticky-note-03', x: 456, y: 474, w: 90, rotate: 3, z: 7 },
        // 右侧牛皮小签，补充第三个项目的声音线索
        { asset: 'decor/stationery-26', x: 1128, y: 196, w: 106, rotate: -3, z: 7 },
        { asset: 'decor/stationery-26', x: 1469, y: 488, w: 114, rotate: 4, z: 7 },
        { asset: 'img/brass-pin-02', x: 1471, y: 484, w: 26, rotate: -5, z: 8 },
        // 下方牛皮小签，压在新建便签与第六张便签之间
        { asset: 'decor/stationery-26', x: 705, y: 738, w: 104, rotate: -3, z: 7 },
        // 底部中央的手写批注和红色划线
        { asset: 'decor/doodle-18', x: 756, y: 818, w: 154, rotate: -2, opacity: 0.9, z: 1 },
        // 右上角的一颗手绘星
        { asset: 'decor/doodle-21', x: 1160, y: 0, w: 30, rotate: 12, z: 1 },
        // 右下便签上沿的黄铜钉
        { asset: 'img/brass-pin-08', x: 1585, y: 550, w: 30, rotate: 6, z: 8 },
      ],
      captions: [
        { binding: 'focus-title', x: 470, y: 366, rotate: -4, size: 13.5, z: 8 },
        { binding: 'focus-keywords', x: 469, y: 390, rotate: -4, size: 11.5, z: 8 },
        { binding: 'second-type', x: 470, y: 498, rotate: 3, size: 12.5, z: 8 },
        { binding: 'second-keywords', x: 469, y: 521, rotate: 3, size: 11.5, z: 8 },
        { binding: 'third-content', x: 1142, y: 220, rotate: -3, size: 12.5, z: 8 },
        { binding: 'third-audio', x: 1142, y: 242, rotate: -3, size: 11.5, z: 8 },
        { binding: 'sixth-media', x: 1483, y: 512, rotate: 4, size: 11.5, z: 8 },
        { binding: 'fifth-media', x: 719, y: 758, rotate: -3, size: 11.5, z: 8 },
        { text: '六段故事，六条线索', x: 743, y: 798, rotate: -2, size: 20 },
      ],
    },
    tall: {
      width: 600,
      height: 1880,
      minScale: 0.25,
      maxScale: 1.3,
      slots: [
        // 第一个项目：顶部大便签，和纸胶带贴住左上
        {
          x: 18,
          y: 14,
          w: 440,
          h: 300,
          rotate: -1.2,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'tape', x: 0.09, rotate: -30, variant: 0, size: 86 },
        },
        // 第二个项目：向右错开压在第一张下面
        {
          x: 144,
          y: 286,
          w: 438,
          h: 286,
          rotate: 1.4,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.16, rotate: 8, variant: 5, size: 42 },
        },
        // 第三个项目：在新建便签下方重新回到右边
        {
          x: 144,
          y: 804,
          w: 438,
          h: 300,
          rotate: -2.1,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.55, rotate: 8, variant: 8, size: 38 },
        },
        // 第四个项目：向左回摆
        {
          x: 18,
          y: 1090,
          w: 430,
          h: 262,
          rotate: 2.2,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.52, rotate: 8, variant: 9, size: 36 },
        },
        // 第五个项目：再向右错开，给底部批注留出左侧空白
        {
          x: 144,
          y: 1332,
          w: 438,
          h: 272,
          rotate: -1.6,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.14, rotate: 8, variant: 2, size: 38 },
        },
        // 第六个项目：最后一张向左收回，压住画面底边
        {
          x: 18,
          y: 1588,
          w: 438,
          h: 274,
          rotate: 1.8,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.5, rotate: 8, variant: 5, size: 36 },
        },
      ],
      newNote: {
        x: 18,
        y: 540,
        w: 252,
        h: 286,
        rotate: -2.2,
        z: 4,
        variant: 'compact',
        sticker: { kind: 'pin', x: 0.5, rotate: 8, variant: 2, size: 40 },
      },
      threads: [
        { points: [[411, 18], [452, 124], [360, 244], [214, 286]], sag: 13, width: 2.2, z: 2 },
        { points: [[214, 291], [182, 388], [104, 472], [144, 540]], sag: 10, width: 2.2, z: 2 },
        { points: [[145, 542], [282, 642], [350, 738], [385, 804]], sag: 12, width: 2.2, z: 2 },
        { points: [[385, 808], [430, 930], [330, 1030], [242, 1090]], sag: 11, width: 2.2, z: 2 },
        { points: [[242, 1094], [310, 1174], [288, 1262], [205, 1332]], sag: 10, width: 2.2, z: 2 },
        { points: [[205, 1336], [288, 1440], [344, 1532], [237, 1588]], sag: 11, width: 2.2, z: 2 },
      ],
      decor: [
        // 顶部大便签上沿的红图钉：第一根红线的起点
        { asset: 'img/red-pin-06', x: 396, y: 6, w: 28, rotate: 8, z: 8 },
        // 右上留白的牛皮小签和手绘星
        { asset: 'decor/stationery-26', x: 440, y: 30, w: 150, rotate: 4, z: 7 },
        { asset: 'decor/doodle-21', x: 530, y: 12, w: 34, rotate: 12, z: 1 },
        // 新建便签右侧的黄色声音便签
        { asset: 'decor/sticky-note-01', x: 456, y: 604, w: 104, rotate: 6, z: 7 },
        // 指向第二张便签的红色手绘箭头
        { asset: 'decor/doodle-08', x: 444, y: 118, w: 62, rotate: 48, z: 7 },
        // 左侧留白的粉色配乐便签
        { asset: 'decor/sticky-note-03', x: 18, y: 916, w: 108, rotate: -4, z: 7 },
        // 右侧的同步小签
        { asset: 'decor/stationery-26', x: 448, y: 1028, w: 132, rotate: -3, z: 7 },
        { asset: 'decor/stationery-26', x: 448, y: 1268, w: 132, rotate: -3, z: 7 },
        // 底部第六张便签上沿的归档小签
        { asset: 'decor/stationery-26', x: 452, y: 1536, w: 126, rotate: 3, z: 7 },
      ],
      captions: [
        { binding: 'focus-title', x: 462, y: 54, rotate: 4, size: 14, z: 8 },
        { binding: 'focus-keywords', x: 452, y: 78, rotate: 4, size: 12.5, z: 8 },
        { binding: 'second-type', x: 470, y: 628, rotate: 6, size: 13, z: 8 },
        { binding: 'second-keywords', x: 468, y: 651, rotate: 6, size: 11.5, z: 8 },
        { binding: 'third-content', x: 34, y: 938, rotate: -4, size: 13, z: 8 },
        { binding: 'third-audio', x: 32, y: 961, rotate: -4, size: 12, z: 8 },
        { binding: 'fourth-media', x: 462, y: 1050, rotate: -3, size: 13, z: 8 },
        { binding: 'fifth-media', x: 462, y: 1290, rotate: -3, size: 13, z: 8 },
        { binding: 'sixth-media', x: 464, y: 1558, rotate: 3, size: 12, z: 8 },
        { text: '六段故事，六条线索', x: 566, y: 640, rotate: 90, size: 16 },
      ],
    },
  },

  // ---------- 7 个项目：七张项目便签围着中央的新建便签，像一张摊开的七格导演板 ----------
  // 构图：上方三张、左侧两张、下方两张；第六张从右侧中部插进来，压住右上长卡与右下横卡，
  // 中央新建便签仍然放在最中间，红线沿四周把七张纸串成一整块板。
  7: {
    wide: {
      width: 1920,
      height: 960,
      minScale: 0.4,
      maxScale: 1.35,
      slots: [
        // 第一个项目：左上横向大便签，三张画面并排
        {
          x: 31,
          y: 10,
          w: 755,
          h: 310,
          rotate: -1.5,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.08, rotate: 10, variant: 3, size: 40 },
        },
        // 第二个项目：上方中间的方形便签，四宫格
        {
          x: 850,
          y: 18,
          w: 448,
          h: 306,
          rotate: 1.8,
          z: 6,
          tone: 'cream',
          mediaLayout: 'mosaic',
          sticker: { kind: 'pin', x: 0.52, rotate: 8, variant: 5, size: 38 },
        },
        // 第三个项目：右上长竖便签，铺满右侧上沿
        {
          x: 1359,
          y: 8,
          w: 530,
          h: 450,
          rotate: 1.4,
          z: 5,
          tone: 'cream',
          mediaLayout: 'duo',
          sticker: { kind: 'pin', x: 0.1, rotate: 8, variant: 8, size: 42 },
        },
        // 第四个项目：左侧竖便签，压住左上大便签的下沿
        {
          x: 31,
          y: 300,
          w: 474,
          h: 300,
          rotate: -2.4,
          z: 7,
          tone: 'cream',
          mediaLayout: 'mosaic',
          sticker: { kind: 'pin', x: 0.1, rotate: 10, variant: 9, size: 40 },
        },
        // 第五个项目：左下大横便签，向下压住左下角
        {
          x: 72,
          y: 610,
          w: 640,
          h: 290,
          rotate: 1.1,
          z: 8,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.16, rotate: 8, variant: 2, size: 38 },
        },
        // 第六个项目：中右竖便签，压在两张右侧便签之间
        {
          x: 1188,
          y: 438,
          w: 425,
          h: 286,
          rotate: 1.8,
          z: 9,
          tone: 'cream',
          mediaLayout: 'feature',
          sticker: { kind: 'pin', x: 0.12, rotate: 8, variant: 5, size: 36 },
        },
        // 第七个项目：右下便签拉高成一张更饱满的大卡，底边越过画布后被桌面压住。
        {
          x: 1165,
          y: 714,
          w: 724,
          h: 330,
          rotate: -1.8,
          z: 10,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.52, rotate: 8, variant: 5, size: 36 },
        },
      ],
      newNote: {
        x: 666,
        y: 276,
        w: 499,
        h: 468,
        rotate: -1.2,
        z: 4,
        variant: 'hero',
        sticker: { kind: 'pin', x: 0.5, rotate: 8, variant: 2, size: 42 },
      },
      threads: [
        // 左上红图钉越过顶部留白，接到右上长卡的红图钉
        {
          points: [[783, 17], [870, 52], [966, 70], [1062, 62], [1152, 42], [1254, 44], [1331, 24], [1413, 10]],
          sag: 10,
          width: 2.5,
          z: 2,
        },
        // 右上红图钉沿右侧外缘绕一圈，再垂到右下便签
        {
          points: [[1413, 10], [1510, 62], [1626, 124], [1741, 202], [1833, 300], [1869, 410], [1843, 500], [1805, 570], [1805, 640], [1728, 696], [1626, 710], [1541, 716]],
          sag: 14,
          width: 2.6,
          z: 2,
        },
        // 左侧竖便签沿外缘垂到左下大横便签
        {
          points: [[78, 302], [45, 370], [15, 438], [13, 512], [51, 572], [109, 600], [174, 612]],
          sag: 10,
          width: 2.3,
          z: 2,
        },
        // 中央新建便签的图钉向左下拉，经过便利贴缝隙，钉在左下便签
        {
          points: [[916, 276], [832, 260], [771, 300], [723, 365], [678, 440], [634, 510], [538, 555], [177, 612]],
          sag: 13,
          width: 2.4,
          z: 2,
        },
        // 中央图钉再向右下牵到中右便签
        {
          points: [[916, 278], [1011, 292], [1098, 330], [1160, 390], [1239, 440]],
          sag: 9,
          width: 2.3,
          z: 2,
        },
        // 底部绕线把左下、右下收在一起，压在批注和小签下面
        {
          points: [[179, 615], [435, 560], [691, 650], [755, 780], [819, 875], [947, 900], [1062, 878], [1190, 800], [1357, 744], [1541, 716]],
          sag: 10,
          width: 2.2,
          z: 1,
        },
      ],
      decor: [
        // 左上与右上角的图钉
        { asset: 'img/red-pin-06', x: 767, y: 2, w: 30, rotate: 8, z: 9 },
        { asset: 'img/brass-pin-08', x: 1835, y: 0, w: 30, rotate: 6, z: 9 },
        // 左侧上下两张便利贴
        { asset: 'decor/sticky-note-01', x: 526, y: 332, w: 98, rotate: -4, z: 8 },
        { asset: 'decor/sticky-note-03', x: 525, y: 464, w: 96, rotate: 3, z: 8 },
        // 上方与右上长卡之间的资料小签
        { asset: 'decor/stationery-26', x: 1297, y: 164, w: 122, rotate: -3, z: 7 },
        // 中右竖便签上沿的黄铜钉
        { asset: 'img/brass-pin-02', x: 1589, y: 434, w: 30, rotate: -6, z: 8 },
        // 右侧补充小签
        { asset: 'decor/stationery-26', x: 1646, y: 472, w: 124, rotate: 4, z: 7 },
        { asset: 'img/brass-pin-02', x: 1647, y: 470, w: 26, rotate: -5, z: 8 },
        // 下方中央的小签
        { asset: 'decor/stationery-26', x: 756, y: 744, w: 112, rotate: -3, z: 7 },
        // 右下便签上沿的归档小签
        { asset: 'decor/stationery-26', x: 1692, y: 676, w: 128, rotate: 3, z: 7 },
        { asset: 'img/brass-pin-08', x: 1693, y: 672, w: 26, rotate: 6, z: 8 },
        // 右下便签右上角的黄铜钉
        { asset: 'img/brass-pin-08', x: 1835, y: 700, w: 30, rotate: 6, z: 8 },
        // 左下角压着一张旧票根，补满这一角
        { asset: 'decor/ticket-stamp-01', x: 36, y: 832, w: 112, rotate: -6, opacity: 0.94, z: 1 },
        // 底部中央的手写批注和红色划线
        { asset: 'decor/doodle-18', x: 788, y: 842, w: 178, rotate: -2, opacity: 0.92, z: 1 },
        // 顶部中央的一颗手绘星
        { asset: 'decor/doodle-21', x: 1308, y: 0, w: 32, rotate: 12, z: 1 },
      ],
      captions: [
        { binding: 'focus-title', x: 540, y: 354, rotate: -4, size: 14.5, z: 8 },
        { binding: 'focus-keywords', x: 539, y: 378, rotate: -4, size: 12.5, z: 8 },
        { binding: 'second-type', x: 539, y: 486, rotate: 3, size: 13, z: 8 },
        { binding: 'second-keywords', x: 538, y: 509, rotate: 3, size: 12, z: 8 },
        { binding: 'third-content', x: 1311, y: 190, rotate: -3, size: 12.5, z: 8 },
        { binding: 'third-audio', x: 1311, y: 212, rotate: -3, size: 11.5, z: 8 },
        { binding: 'sixth-media', x: 1662, y: 494, rotate: 4, size: 11.5, z: 8 },
        { binding: 'seventh-media', x: 1708, y: 698, rotate: 3, size: 11.5, z: 8 },
        { binding: 'fifth-media', x: 770, y: 764, rotate: -3, size: 12, z: 8 },
        { text: '七段故事，七条线索', x: 781, y: 812, rotate: -2, size: 23 },
      ],
    },    tall: {
      width: 600,
      height: 2020,
      minScale: 0.25,
      maxScale: 1.3,
      slots: [
        // 第一个项目：顶部大便签，和纸胶带贴住左上
        {
          x: 18,
          y: 14,
          w: 440,
          h: 300,
          rotate: -1.2,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'tape', x: 0.09, rotate: -30, variant: 0, size: 86 },
        },
        // 第二个项目：向右错开压在第一张下面
        {
          x: 144,
          y: 286,
          w: 438,
          h: 286,
          rotate: 1.4,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.16, rotate: 8, variant: 5, size: 42 },
        },
        // 第三个项目：在新建便签下方重新回到右边
        {
          x: 144,
          y: 796,
          w: 438,
          h: 282,
          rotate: -2.1,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.55, rotate: 8, variant: 8, size: 38 },
        },
        // 第四个项目：向左回摆
        {
          x: 18,
          y: 1058,
          w: 430,
          h: 250,
          rotate: 2.2,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.52, rotate: 8, variant: 9, size: 36 },
        },
        // 第五个项目：再向右错开，给底部批注留出左侧空白
        {
          x: 144,
          y: 1290,
          w: 438,
          h: 250,
          rotate: -1.6,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.14, rotate: 8, variant: 2, size: 38 },
        },
        // 第六个项目：向左收回，给最后一张留出右侧的小签位置
        {
          x: 18,
          y: 1522,
          w: 438,
          h: 252,
          rotate: 1.8,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.5, rotate: 8, variant: 5, size: 36 },
        },
        // 第七个项目：最后一张向右收尾，压住画面底边
        {
          x: 144,
          y: 1754,
          w: 438,
          h: 252,
          rotate: -1.8,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.14, rotate: 8, variant: 8, size: 36 },
        },
      ],
      newNote: {
        x: 18,
        y: 540,
        w: 252,
        h: 286,
        rotate: -2.2,
        z: 4,
        variant: 'compact',
        sticker: { kind: 'pin', x: 0.5, rotate: 8, variant: 2, size: 40 },
      },
      threads: [
        { points: [[411, 18], [452, 124], [360, 244], [214, 286]], sag: 13, width: 2.2, z: 2 },
        { points: [[214, 291], [182, 388], [104, 472], [144, 540]], sag: 10, width: 2.2, z: 2 },
        { points: [[145, 542], [282, 638], [350, 730], [385, 796]], sag: 12, width: 2.2, z: 2 },
        { points: [[385, 800], [430, 910], [330, 1000], [242, 1058]], sag: 11, width: 2.2, z: 2 },
        { points: [[242, 1062], [310, 1140], [288, 1222], [205, 1290]], sag: 10, width: 2.2, z: 2 },
        { points: [[205, 1294], [288, 1390], [344, 1474], [237, 1522]], sag: 11, width: 2.2, z: 2 },
        { points: [[237, 1526], [310, 1620], [360, 1706], [205, 1754]], sag: 10, width: 2.2, z: 2 },
      ],
      decor: [
        // 顶部大便签上沿的红图钉：第一根红线的起点
        { asset: 'img/red-pin-06', x: 396, y: 6, w: 28, rotate: 8, z: 8 },
        // 右上留白的牛皮小签和手绘星
        { asset: 'decor/stationery-26', x: 440, y: 30, w: 150, rotate: 4, z: 7 },
        { asset: 'decor/doodle-21', x: 530, y: 12, w: 34, rotate: 12, z: 1 },
        // 新建便签右侧的黄色声音便签
        { asset: 'decor/sticky-note-01', x: 456, y: 604, w: 104, rotate: 6, z: 7 },
        // 指向第二张便签的红色手绘箭头
        { asset: 'decor/doodle-08', x: 444, y: 118, w: 62, rotate: 48, z: 7 },
        // 左侧留白的粉色配乐便签
        { asset: 'decor/sticky-note-03', x: 18, y: 916, w: 108, rotate: -4, z: 7 },
        // 右侧的三张同步小签
        { asset: 'decor/stationery-26', x: 448, y: 1028, w: 132, rotate: -3, z: 7 },
        { asset: 'decor/stationery-26', x: 448, y: 1230, w: 132, rotate: -3, z: 7 },
        { asset: 'decor/stationery-26', x: 448, y: 1464, w: 126, rotate: 3, z: 7 },
        // 底部第七张便签上沿的归档小签
        { asset: 'decor/stationery-26', x: 452, y: 1716, w: 126, rotate: -3, z: 7 },
      ],
      captions: [
        { binding: 'focus-title', x: 462, y: 54, rotate: 4, size: 14, z: 8 },
        { binding: 'focus-keywords', x: 452, y: 78, rotate: 4, size: 12.5, z: 8 },
        { binding: 'second-type', x: 470, y: 628, rotate: 6, size: 13, z: 8 },
        { binding: 'second-keywords', x: 468, y: 651, rotate: 6, size: 11.5, z: 8 },
        { binding: 'third-content', x: 34, y: 938, rotate: -4, size: 13, z: 8 },
        { binding: 'third-audio', x: 32, y: 961, rotate: -4, size: 12, z: 8 },
        { binding: 'fourth-media', x: 462, y: 1050, rotate: -3, size: 13, z: 8 },
        { binding: 'fifth-media', x: 462, y: 1252, rotate: -3, size: 13, z: 8 },
        { binding: 'sixth-media', x: 464, y: 1486, rotate: 3, size: 12, z: 8 },
        { binding: 'seventh-media', x: 466, y: 1738, rotate: -3, size: 12, z: 8 },
        { text: '七段故事，七条线索', x: 566, y: 640, rotate: 90, size: 16 },
      ],
    },
  },

  // ---------- 8 个项目：八张项目便签围着中央的新建便签，像一张铺满软木板的八格导演墙 ----------
  // 构图：上方三张（左横、中方、右横），中部左右各一张竖便签夹住中央新建便签，
  // 下方三张（左横、中竖、右横）收住底边；两张便利贴和几张牛皮小签穿插在缝隙里，
  // 红线沿外缘和底部绕成一整块板。
  8: {
    wide: {
      width: 2160,
      height: 1080,
      minScale: 0.38,
      maxScale: 1.35,
      slots: [
        // 第一个项目：左上横向大便签，三张画面并排
        {
          x: 32,
          y: 32,
          w: 729,
          h: 322,
          rotate: -1.8,
          z: 6,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.12, rotate: 10, variant: 3, size: 40 },
        },
        // 第二个项目：上方中间的方形便签，四宫格
        {
          x: 840,
          y: 14,
          w: 475,
          h: 320,
          rotate: 1.6,
          z: 7,
          tone: 'cream',
          mediaLayout: 'mosaic',
          sticker: { kind: 'pin', x: 0.52, rotate: 8, variant: 5, size: 38 },
        },
        // 第三个项目：右上横向大便签，三张画面并排
        {
          x: 1515,
          y: 28,
          w: 613,
          h: 322,
          rotate: 1.2,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.52, rotate: 8, variant: 8, size: 38 },
        },
        // 第四个项目：中左竖便签，压住左上大便签的下沿
        {
          x: 32,
          y: 390,
          w: 478,
          h: 350,
          rotate: -2.2,
          z: 8,
          tone: 'cream',
          mediaLayout: 'feature',
          sticker: { kind: 'pin', x: 0.56, rotate: 10, variant: 9, size: 38 },
        },
        // 第五个项目：中右竖便签，和第四张隔着新建便签对望
        {
          x: 1666,
          y: 396,
          w: 464,
          h: 350,
          rotate: 2.0,
          z: 8,
          tone: 'cream',
          mediaLayout: 'feature',
          sticker: { kind: 'pin', x: 0.42, rotate: 8, variant: 3, size: 38 },
        },
        // 第六个项目：左下横向大便签，三张画面并排
        {
          x: 103,
          y: 730,
          w: 640,
          h: 294,
          rotate: 1.2,
          z: 9,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.5, rotate: 8, variant: 2, size: 38 },
        },
        // 第七个项目：下方中间的竖便签，大封面加三张小图
        {
          x: 878,
          y: 752,
          w: 483,
          h: 304,
          rotate: -1.8,
          z: 6,
          tone: 'cream',
          mediaLayout: 'feature',
          sticker: { kind: 'pin', x: 0.5, rotate: 8, variant: 5, size: 36 },
        },
        // 第八个项目：右下横向大便签，向右顶到版心边缘
        {
          x: 1474,
          y: 738,
          w: 648,
          h: 302,
          rotate: 1.4,
          z: 9,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.5, rotate: 8, variant: 8, size: 36 },
        },
      ],
      newNote: {
        x: 767,
        y: 310,
        w: 545,
        h: 432,
        rotate: -1.2,
        z: 4,
        variant: 'hero',
        sticker: { kind: 'pin', x: 0.5, rotate: 8, variant: 2, size: 42 },
      },
      threads: [
        // 顶部：左上红图钉绕过中间便签，接到右上红图钉
        {
          points: [[120, 32], [297, 72], [567, 92], [824, 76], [959, 42], [1087, 14], [1256, 52], [1401, 62], [1593, 32], [1833, 28]],
          sag: 10,
          width: 2.5,
          z: 2,
        },
        // 右侧外缘：右上红图钉垂到中右便签，再绕到右下便签
        {
          points: [[1833, 28], [1971, 88], [2086, 170], [2144, 276], [2136, 370], [2036, 420], [1862, 396]],
          sag: 12,
          width: 2.4,
          z: 2,
        },
        {
          points: [[1862, 396], [2036, 448], [2144, 540], [2157, 660], [2087, 716], [1798, 738]],
          sag: 12,
          width: 2.4,
          z: 2,
        },
        // 左侧外缘：左上红图钉沿左边垂到中左便签，再落到左下便签
        {
          points: [[120, 32], [46, 100], [8, 200], [5, 326], [78, 394], [300, 390]],
          sag: 10,
          width: 2.3,
          z: 2,
        },
        {
          points: [[300, 390], [149, 438], [27, 532], [11, 650], [97, 726], [423, 730]],
          sag: 11,
          width: 2.3,
          z: 2,
        },
        // 中央新建便签的图钉向左右各牵一条，落到中左与中右便签
        {
          points: [[1040, 310], [851, 286], [651, 322], [486, 386], [300, 390]],
          sag: 10,
          width: 2.2,
          z: 2,
        },
        {
          points: [[1040, 310], [1218, 302], [1458, 340], [1625, 386], [1862, 396]],
          sag: 10,
          width: 2.2,
          z: 2,
        },
        // 中央图钉向下垂到下方中间便签
        {
          points: [[1040, 310], [934, 440], [840, 580], [940, 712], [1119, 752]],
          sag: 12,
          width: 2.2,
          z: 2,
        },
        // 底部绕线把左下、中下、右下三张便签收在一起
        {
          points: [[423, 730], [581, 804], [729, 884], [878, 812], [1119, 752], [1296, 808], [1409, 870], [1604, 806], [1798, 738]],
          sag: 12,
          width: 2.1,
          z: 1,
        },
      ],
      decor: [
        // 右上与中右两张牛皮小签：写当前主项目和第二个项目的线索
        { asset: 'decor/stationery-26', x: 1358, y: 150, w: 120, rotate: 4, z: 7 },
        { asset: 'img/brass-pin-02', x: 1357, y: 150, w: 26, rotate: -5, z: 8 },
        { asset: 'decor/stationery-26', x: 1395, y: 448, w: 134, rotate: 3, z: 7 },
        { asset: 'img/brass-pin-02', x: 1395, y: 448, w: 26, rotate: -5, z: 8 },
        // 新建便签右下的黄色便利贴与粉色配乐便签
        { asset: 'decor/sticky-note-01', x: 749, y: 826, w: 116, rotate: 4, z: 11 },
        { asset: 'img/red-pin-06', x: 790, y: 820, w: 26, rotate: 8, z: 12 },
        { asset: 'decor/sticky-note-03', x: 783, y: 958, w: 108, rotate: -3, z: 11 },
        // 底部左、中、右三张小签，补满便签缝隙
        { asset: 'decor/stationery-26', x: 615, y: 982, w: 136, rotate: -3, z: 10 },
        { asset: 'decor/stationery-26', x: 1395, y: 788, w: 116, rotate: 4, z: 10 },
        { asset: 'decor/stationery-26', x: 2018, y: 716, w: 112, rotate: 6, z: 11 },
        { asset: 'img/brass-pin-02', x: 2021, y: 714, w: 26, rotate: -5, z: 12 },
        { asset: 'decor/stationery-26', x: 1966, y: 968, w: 128, rotate: 5, z: 11 },
        { asset: 'img/brass-pin-08', x: 1970, y: 966, w: 26, rotate: 6, z: 12 },
        // 左下角压着一张旧票根，底部与右侧留一点手绘线条
        { asset: 'decor/ticket-stamp-01', x: 37, y: 958, w: 104, rotate: -6, opacity: 0.92, z: 1 },
        { asset: 'decor/doodle-18', x: 655, y: 860, w: 132, rotate: -2, opacity: 0.9, z: 10 },
        { asset: 'decor/doodle-08', x: 1380, y: 330, w: 64, rotate: 30, z: 7 },
        { asset: 'decor/doodle-21', x: 1423, y: 2, w: 32, rotate: 12, z: 1 },
      ],
      captions: [
        { binding: 'focus-title', x: 1372, y: 165, rotate: 4, size: 12.5, z: 8 },
        { binding: 'focus-keywords', x: 1368, y: 188, rotate: 4, size: 11.5, z: 8 },
        { binding: 'second-type', x: 1409, y: 464, rotate: 3, size: 13, z: 8 },
        { binding: 'second-keywords', x: 1405, y: 487, rotate: 3, size: 11.5, z: 8 },
        { binding: 'third-content', x: 767, y: 850, rotate: 4, size: 12.5, z: 12 },
        { binding: 'third-audio', x: 765, y: 874, rotate: 4, size: 11.5, z: 12 },
        { binding: 'fourth-media', x: 799, y: 978, rotate: -3, size: 12.5, z: 12 },
        { binding: 'fifth-media', x: 633, y: 1004, rotate: -3, size: 12, z: 11 },
        { binding: 'sixth-media', x: 1411, y: 810, rotate: 4, size: 11.5, z: 11 },
        { binding: 'seventh-media', x: 2032, y: 738, rotate: 6, size: 11.5, z: 12 },
        { binding: 'eighth-media', x: 1986, y: 990, rotate: 5, size: 11.5, z: 12 },
        { text: '八段故事，八条线索', x: 1377, y: 590, rotate: -3, size: 18, z: 2 },
      ],
    },
    tall: {
      width: 600,
      height: 2280,
      minScale: 0.24,
      maxScale: 1.3,
      slots: [
        // 第一个项目：顶部大便签，和纸胶带贴住左上
        {
          x: 18,
          y: 14,
          w: 440,
          h: 300,
          rotate: -1.2,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'tape', x: 0.09, rotate: -30, variant: 0, size: 86 },
        },
        // 第二个项目：向右错开压在第一张下面
        {
          x: 144,
          y: 286,
          w: 438,
          h: 286,
          rotate: 1.4,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.16, rotate: 8, variant: 5, size: 42 },
        },
        // 第三个项目：在新建便签下方重新回到右边
        {
          x: 144,
          y: 796,
          w: 438,
          h: 282,
          rotate: -2.1,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.55, rotate: 8, variant: 8, size: 38 },
        },
        // 第四个项目：向左回摆
        {
          x: 18,
          y: 1058,
          w: 430,
          h: 250,
          rotate: 2.2,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.52, rotate: 8, variant: 9, size: 36 },
        },
        // 第五个项目：再向右错开，给底部批注留出左侧空白
        {
          x: 144,
          y: 1290,
          w: 438,
          h: 250,
          rotate: -1.6,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.14, rotate: 8, variant: 2, size: 38 },
        },
        // 第六个项目：向左收回，给右侧的小签留位置
        {
          x: 18,
          y: 1522,
          w: 438,
          h: 252,
          rotate: 1.8,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.5, rotate: 8, variant: 5, size: 36 },
        },
        // 第七个项目：再次向右，压住画面底边
        {
          x: 144,
          y: 1754,
          w: 438,
          h: 252,
          rotate: -1.8,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.14, rotate: 8, variant: 8, size: 36 },
        },
        // 第八个项目：最后一张向左收尾，底边留出批注空间
        {
          x: 18,
          y: 1986,
          w: 438,
          h: 252,
          rotate: 1.6,
          z: 5,
          tone: 'cream',
          mediaLayout: 'triptych',
          sticker: { kind: 'pin', x: 0.5, rotate: 8, variant: 2, size: 36 },
        },
      ],
      newNote: {
        x: 18,
        y: 540,
        w: 252,
        h: 286,
        rotate: -2.2,
        z: 4,
        variant: 'compact',
        sticker: { kind: 'pin', x: 0.5, rotate: 8, variant: 2, size: 40 },
      },
      threads: [
        { points: [[411, 18], [452, 124], [360, 244], [214, 286]], sag: 13, width: 2.2, z: 2 },
        { points: [[214, 291], [182, 388], [104, 472], [144, 540]], sag: 10, width: 2.2, z: 2 },
        { points: [[145, 542], [282, 638], [350, 730], [385, 796]], sag: 12, width: 2.2, z: 2 },
        { points: [[385, 800], [430, 910], [330, 1000], [242, 1058]], sag: 11, width: 2.2, z: 2 },
        { points: [[242, 1062], [310, 1140], [288, 1222], [205, 1290]], sag: 10, width: 2.2, z: 2 },
        { points: [[205, 1294], [288, 1390], [344, 1474], [237, 1522]], sag: 11, width: 2.2, z: 2 },
        { points: [[237, 1526], [310, 1620], [360, 1706], [205, 1754]], sag: 10, width: 2.2, z: 2 },
        { points: [[205, 1758], [288, 1850], [344, 1938], [237, 1986]], sag: 10, width: 2.2, z: 2 },
      ],
      decor: [
        // 顶部大便签上沿的红图钉：第一根红线的起点
        { asset: 'img/red-pin-06', x: 396, y: 6, w: 28, rotate: 8, z: 8 },
        // 右上留白的牛皮小签和手绘星
        { asset: 'decor/stationery-26', x: 440, y: 30, w: 150, rotate: 4, z: 7 },
        { asset: 'decor/doodle-21', x: 530, y: 12, w: 34, rotate: 12, z: 1 },
        // 新建便签右侧的黄色声音便签
        { asset: 'decor/sticky-note-01', x: 456, y: 604, w: 104, rotate: 6, z: 7 },
        // 指向第二张便签的红色手绘箭头
        { asset: 'decor/doodle-08', x: 444, y: 118, w: 62, rotate: 48, z: 7 },
        // 左侧留白的粉色配乐便签
        { asset: 'decor/sticky-note-03', x: 18, y: 916, w: 108, rotate: -4, z: 7 },
        // 右侧的同步小签
        { asset: 'decor/stationery-26', x: 448, y: 1028, w: 132, rotate: -3, z: 7 },
        { asset: 'decor/stationery-26', x: 452, y: 1536, w: 126, rotate: 3, z: 7 },
        { asset: 'decor/stationery-26', x: 452, y: 2000, w: 126, rotate: 3, z: 7 },
        // 左侧中段和底段的补充小签
        { asset: 'decor/stationery-26', x: 18, y: 1316, w: 120, rotate: 4, z: 7 },
        { asset: 'decor/stationery-26', x: 16, y: 1786, w: 120, rotate: -4, z: 7 },
      ],
      captions: [
        { binding: 'focus-title', x: 462, y: 54, rotate: 4, size: 14, z: 8 },
        { binding: 'focus-keywords', x: 452, y: 78, rotate: 4, size: 12.5, z: 8 },
        { binding: 'second-type', x: 470, y: 628, rotate: 6, size: 13, z: 8 },
        { binding: 'second-keywords', x: 468, y: 651, rotate: 6, size: 11.5, z: 8 },
        { binding: 'third-content', x: 34, y: 938, rotate: -4, size: 13, z: 8 },
        { binding: 'third-audio', x: 32, y: 961, rotate: -4, size: 12, z: 8 },
        { binding: 'fourth-media', x: 462, y: 1050, rotate: -3, size: 13, z: 8 },
        { binding: 'fifth-media', x: 34, y: 1338, rotate: 4, size: 12.5, z: 8 },
        { binding: 'sixth-media', x: 464, y: 1558, rotate: 3, size: 12, z: 8 },
        { binding: 'seventh-media', x: 34, y: 1808, rotate: -4, size: 12, z: 8 },
        { binding: 'eighth-media', x: 466, y: 2022, rotate: 3, size: 12, z: 8 },
        { text: '八段故事，八条线索', x: 566, y: 640, rotate: 90, size: 16 },
      ],
    },
  },
  9: STORY_WALL_LAYOUT_9,
  10: STORY_WALL_LAYOUT_10,
}

const ENUMERATED = Object.keys(STORY_WALL_LAYOUTS)
  .map(Number)
  .sort((a, b) => a - b)

/** 已经穷举到的最大项目数量。 */
export const MAX_WALL_NOTES = ENUMERATED[ENUMERATED.length - 1]

/**
 * 按项目数量取版式。
 *
 * - 数量在表里：直接用那一张。
 * - 数量超过最大值：用最大那一张，多出来的项目留给溢出提示卡片统计。
 * - 表里还有空档（例如只穷举了 0 和 2，当前是 1）：用往上最近的一张，只贴前几个槽位。
 */
export function getWallLayout(count: number, shape: WallShape): WallPlan {
  const safe = Math.max(0, Math.floor(Number.isFinite(count) ? count : 0))
  const key = ENUMERATED.includes(safe)
    ? safe
    : (ENUMERATED.find((item) => item > safe) ?? MAX_WALL_NOTES)
  const group = STORY_WALL_LAYOUTS[key]
  const shapeKey: WallShape = group[shape] ? shape : group.wide ? 'wide' : 'tall'
  const layout = group[shapeKey]
  if (!layout) throw new Error(`故事墙缺少 ${key} 个项目的布局`)
  const shown = Math.min(safe, layout.slots.length)
  return { layout, shape: shapeKey, key, shown }
}

/** 超过已穷举版式、没有钉上墙的项目数量；10 个及以内为 0。 */
export function getWallOverflowCount(count: number): number {
  const safe = Math.max(0, Math.floor(Number.isFinite(count) ? count : 0))
  return Math.max(0, safe - MAX_WALL_NOTES)
}

/**
 * 按项目数量 + 当前可用区域，挑出能放得最大的那张版式。
 *
 * - 竖屏墙面（可用区域高 ≥ 宽）：直接用竖版构图。竖版画布本身比屏幕高，
 *   按墙宽铺满后靠墙面内部纵向滚动，不再为了塞进一屏把便签压得特别小。
 * - 横屏墙面：比较两种构图按整块画布缩放后谁放得更大，一样大时优先 wide。
 *   比较时用还没夹 minScale / maxScale 的原始比例：手机那种很窄的墙面，
 *   宽版会被 minScale 托到比墙还宽（要横向滚动），不能拿夹完的数来比大小。
 */
export function pickWallPlan(count: number, width: number, height: number): WallPlan {
  if (width <= 0 || height <= 0) return getWallLayout(count, 'wide')
  const wide = getWallLayout(count, 'wide')
  const tall = getWallLayout(count, 'tall')
  if (wide.layout === tall.layout) return wide
  if (height >= width && tall.shape === 'tall') return tall
  const fit = (layout: WallLayout): number =>
    Math.min(width / layout.width, height / layout.height)
  return fit(tall.layout) > fit(wide.layout) ? tall : wide
}

/**
 * 整块画布的缩放。
 *
 * - 横屏墙面：宽高都要装得下，取两者里小的那个，整面墙一屏看完。
 * - 竖屏墙面 + 竖版构图：只按墙面宽度铺满——卡片尽量占满宽度，剩下的高度交给墙面纵向滚动。
 *   （横屏时即便用了竖版构图，也仍然按整块装下的比例来，避免莫名多出纵向滚动。）
 * 都夹在版式允许的 [minScale, maxScale] 范围内。
 */
export function fitWallScale(
  layout: WallLayout,
  width: number,
  height: number,
  shape: WallShape = 'wide',
): number {
  if (width <= 0 || height <= 0) return layout.minScale
  const fillWidth = shape === 'tall' && height >= width
  const raw = fillWidth
    ? width / layout.width
    : Math.min(width / layout.width, height / layout.height)
  return Math.min(layout.maxScale, Math.max(layout.minScale, raw))
}
