/**
 * 故事桌的陈列脚本。
 *
 * 桌子是故事墙下方的「实体叙事」：项目从 0 张的第一笔草稿，到 10 张时的十格杀青长卷，
 * 每个数量都有自己的一套桌面物件、位置与姿态，不靠随机。坐标沿用桌面组件的约定：
 * `left` 是可见桌面宽度的百分比，`width` / `bottom` 是设计像素，`rotate` 是角度。
 * 动态照片、首项目胶片与校样册由 StoryDesk.vue 按这里的索引从真实项目取帧。
 */

export interface DeskPlacement {
  left: number
  width: number
  bottom: number
  rotate: number
  z?: number
}

export interface DeskPropPlacement extends DeskPlacement {
  asset: string
  flipX?: boolean
  opacity?: number
}

export type DeskPhotoVariant = 'polaroid' | 'mini'

export interface DeskPrintPlacement extends DeskPlacement {
  /** 取第几个真实项目的首帧；0 是墙上最新的项目。 */
  projectIndex: number
  variant: DeskPhotoVariant
}

export type DeskMemoTone = 'butter' | 'blush' | 'sage' | 'sky' | 'apricot'

export interface DeskMemoPlacement extends DeskPlacement {
  projectIndex: number
  tone: DeskMemoTone
  /** 原始便签照片：贴纸本身保留真实纸张的卷角与投影，颜色由 CSS 轻染。 */
  asset: 'decor/sticky-note-01' | 'decor/sticky-note-03'
}

export interface DeskFilmPlacement {
  kind: 'hero3' | 'projects'
  projectIndexes: readonly number[]
  left?: number
  right?: number
  bottom: number
  rotate: number
  frameWidth: number
  gap: number
  padX: number
  padY: number
}

export interface DeskScene {
  id:
    | 'first-draft'
    | 'first-take'
    | 'double-bill'
    | 'rough-cut'
    | 'contact-sheet'
    | 'color-notes'
    | 'clue-and-key'
    | 'archive'
    | 'proof-book'
    | 'final-review'
    | 'wrap-reel'
  title: string
  props: readonly DeskPropPlacement[]
  prints?: readonly DeskPrintPlacement[]
  memos?: readonly DeskMemoPlacement[]
  film?: DeskFilmPlacement
  /** 归档场景里的主标签：文字压在真实牛皮纸贴图上，随纸张一起倾斜。 */
  archiveTag?: DeskPlacement
  /** 八格校样册：八张真实项目首帧排成一张被夹住的小样。 */
  proofSheet?: DeskPlacement & { projectIndexes: readonly number[] }
}

export const DESK_SCENES: Readonly<Record<number, DeskScene>> = {
  0: {
    id: 'first-draft',
    title: '灵感起稿',
    props: [
      { asset: 'decor/object-03', left: 24, width: 214, bottom: 6, rotate: -12, z: 2 },
      { asset: 'decor/object-07', left: 62, width: 164, bottom: 16, rotate: 8, z: 2 },
    ],
  },

  1: {
    id: 'first-take',
    title: '第一次开机',
    props: [
      { asset: 'decor/object-01', left: 17, width: 194, bottom: 2, rotate: -4.5, z: 2 },
    ],
    prints: [
      { projectIndex: 0, left: 62, width: 190, bottom: 26, rotate: 4.2, z: 3, variant: 'polaroid' },
    ],
  },

  2: {
    id: 'double-bill',
    title: '双片连映',
    props: [
      { asset: 'decor/object-01', left: 1.6, width: 208, bottom: 2, rotate: -7, z: 2 },
    ],
    film: {
      kind: 'hero3',
      projectIndexes: [0, 0, 0],
      right: 3.2,
      bottom: 26,
      rotate: -3,
      frameWidth: 104,
      gap: 5,
      padX: 9,
      padY: 12,
    },
  },

  3: {
    id: 'rough-cut',
    title: '纸上粗剪',
    props: [
      { asset: 'decor/object-02', left: 4.5, width: 186, bottom: 11, rotate: -4, z: 3 },
      { asset: 'decor/object-06', left: 85.5, width: 124, bottom: 17, rotate: -4, z: 3 },
    ],
    prints: [
      { projectIndex: 0, left: 32, width: 148, bottom: 34, rotate: -5.5, z: 2, variant: 'mini' },
      { projectIndex: 1, left: 45, width: 146, bottom: 27, rotate: 1.8, z: 3, variant: 'mini' },
      { projectIndex: 2, left: 58, width: 148, bottom: 35, rotate: 5.2, z: 4, variant: 'mini' },
    ],
  },

  4: {
    id: 'contact-sheet',
    title: '四格印样',
    props: [
      { asset: 'decor/object-03', left: 16, width: 244, bottom: 4, rotate: -13, z: 2 },
    ],
    film: {
      kind: 'projects',
      projectIndexes: [0, 1, 2, 3],
      right: 4,
      bottom: 26,
      rotate: -2.2,
      frameWidth: 96,
      gap: 5,
      padX: 9,
      padY: 12,
    },
  },

  5: {
    id: 'color-notes',
    title: '五色批注',
    props: [],
    memos: [
      {
        projectIndex: 0,
        left: 18,
        width: 114,
        bottom: 24,
        rotate: -5.5,
        z: 2,
        tone: 'butter',
        asset: 'decor/sticky-note-01',
      },
      {
        projectIndex: 1,
        left: 32,
        width: 108,
        bottom: 36,
        rotate: 3.8,
        z: 3,
        tone: 'blush',
        asset: 'decor/sticky-note-03',
      },
      {
        projectIndex: 2,
        left: 46,
        width: 113,
        bottom: 23,
        rotate: -2.6,
        z: 2,
        tone: 'sage',
        asset: 'decor/sticky-note-01',
      },
      {
        projectIndex: 3,
        left: 60,
        width: 109,
        bottom: 34,
        rotate: 3.2,
        z: 3,
        tone: 'sky',
        asset: 'decor/sticky-note-01',
      },
      {
        projectIndex: 4,
        left: 74,
        width: 114,
        bottom: 23,
        rotate: -3.8,
        z: 2,
        tone: 'apricot',
        asset: 'decor/sticky-note-01',
      },
    ],
  },

  6: {
    id: 'clue-and-key',
    title: '线索之钥',
    props: [
      { asset: 'decor/object-06', left: 28.5, width: 138, bottom: 15, rotate: -4, z: 2 },
      { asset: 'decor/object-08', left: 51.5, width: 238, bottom: 10, rotate: 2.5, z: 3 },
    ],
  },

  7: {
    id: 'archive',
    title: '归档编号',
    props: [
      { asset: 'decor/stationery-24', left: 48, width: 78, bottom: 24, rotate: 7, z: 2 },
      { asset: 'decor/stationery-11', left: 59.5, width: 96, bottom: 16, rotate: -7, z: 4 },
      { asset: 'img/stationery-02', left: 72, width: 74, bottom: 19, rotate: 8, z: 3 },
    ],
    archiveTag: { left: 23.5, width: 224, bottom: 25, rotate: -5, z: 3 },
  },

  8: {
    id: 'proof-book',
    title: '八格校样',
    props: [],
    proofSheet: {
      left: 30.5,
      width: 410,
      bottom: 10,
      rotate: -1.4,
      z: 3,
      projectIndexes: [0, 1, 2, 3, 4, 5, 6, 7],
    },
  },

  9: {
    id: 'final-review',
    title: '终审看片',
    props: [
      { asset: 'decor/film-04', left: 17, width: 112, bottom: 14, rotate: -5, z: 3 },
      { asset: 'decor/ticket-stamp-01', left: 39.5, width: 122, bottom: 20, rotate: 7, z: 2 },
      { asset: 'decor/object-01', left: 65.5, width: 206, bottom: 2, rotate: 5, z: 4 },
    ],
  },

  10: {
    id: 'wrap-reel',
    title: '十格杀青',
    props: [],
    film: {
      kind: 'projects',
      projectIndexes: [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
      left: 15,
      bottom: 28,
      rotate: -1.4,
      frameWidth: 66,
      gap: 4,
      padX: 9,
      padY: 10,
    },
  },
}

export const DESK_SCENE_COUNT = Object.keys(DESK_SCENES).length

/** 实数、负数、空值或超出 10 张的数量都落到 0–10 的已设计场景。 */
export function getDeskScene(layoutKey?: number): DeskScene {
  const safe = Number.isFinite(layoutKey) ? Math.floor(layoutKey as number) : 0
  const key = Math.min(10, Math.max(0, safe))
  return DESK_SCENES[key] as DeskScene
}

/** 一个场景需要从真实项目取首帧的索引（去重、升序）。 */
export function deskScenePosterIndexes(scene: DeskScene): number[] {
  const indexes = new Set<number>()
  for (const print of scene.prints ?? []) indexes.add(print.projectIndex)
  for (const index of scene.film?.kind === 'projects' ? scene.film.projectIndexes : []) {
    indexes.add(index)
  }
  for (const index of scene.proofSheet?.projectIndexes ?? []) indexes.add(index)
  return [...indexes].filter((index) => index >= 0 && index < 10).sort((a, b) => a - b)
}
