import { existsSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

import { useStoryWallDebug } from '@/components/story/useStoryWallDebug'
import { stickerAssetKey } from '@/utils/storyWallAssets'
import { STORY_WALL_LAYOUT_10 } from '@/utils/storyWallLayout10'
import { STORY_WALL_LAYOUT_9 } from '@/utils/storyWallLayout9'
import {
  getWallLayout,
  MAX_WALL_NOTES,
  pickWallPlan,
  STORY_WALL_LAYOUTS,
} from '@/utils/storyWallLayouts'
import type {
  NoteSpec,
  SlotBox,
  StickerSpec,
  WallLayout,
  WallShape,
} from '@/utils/storyWallLayouts'

const ASSET_ROOT = fileURLToPath(new URL('../../assets/', import.meta.url))
const SHAPES = ['wide', 'tall'] as const
const TONES = new Set(['butter', 'blush', 'sage', 'sky', 'cream'])
const STICKERS = new Set(['tape', 'pin', 'clip'])
const MEDIA_LAYOUTS = new Set(['feature', 'mosaic', 'triptych', 'duo', 'editorial'])

const CASES = [
  { count: 9, moduleLayout: STORY_WALL_LAYOUT_9 },
  { count: 10, moduleLayout: STORY_WALL_LAYOUT_10 },
] as const

function isFinitePositive(value: number): boolean {
  return Number.isFinite(value) && value > 0
}

function area(box: SlotBox): number {
  return box.w * box.h
}

/** 两个未旋转外接矩形的交叠面积占较小矩形的比例；只用来拦截大块遮挡。 */
function overlapRatio(a: SlotBox, b: SlotBox): number {
  const width = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x)
  const height = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y)
  if (width <= 0 || height <= 0) return 0
  return (width * height) / Math.min(area(a), area(b))
}

function expectExistingAsset(key: string): void {
  expect(key, `unexpected empty asset key`).toMatch(/^(decor\/|img\/)/)
  expect(existsSync(join(ASSET_ROOT, `${key}.png`)), `missing asset: ${key}.png`).toBe(true)
}

function expectValidSticker(sticker: StickerSpec, label: string): void {
  expect(STICKERS.has(sticker.kind), `${label}: invalid sticker kind`).toBe(true)
  expect(sticker.x, `${label}: sticker x`).toBeGreaterThanOrEqual(0)
  expect(sticker.x, `${label}: sticker x`).toBeLessThanOrEqual(1)
  expect(Number.isFinite(sticker.rotate), `${label}: sticker rotation`).toBe(true)
  expect(sticker.size, `${label}: sticker size`).toBeGreaterThan(0)
  expect(Number.isInteger(sticker.variant), `${label}: sticker variant`).toBe(true)
  expectExistingAsset(stickerAssetKey(sticker.kind, sticker.variant))
}

function expectValidGeometry(box: SlotBox, label: string, maxTilt = 8): void {
  for (const [field, value] of [
    ['x', box.x],
    ['y', box.y],
    ['w', box.w],
    ['h', box.h],
    ['rotate', box.rotate],
  ] as const) {
    expect(Number.isFinite(value), `${label}.${field} must be finite`).toBe(true)
  }
  expect(isFinitePositive(box.w), `${label}.w must be positive`).toBe(true)
  expect(isFinitePositive(box.h), `${label}.h must be positive`).toBe(true)
  expect(Math.abs(box.rotate), `${label}.rotate should stay gentle`).toBeLessThanOrEqual(maxTilt)
  if (box.z !== undefined) expect(Number.isFinite(box.z), `${label}.z must be finite`).toBe(true)
}

function expectValidNote(slot: NoteSpec, layout: WallLayout, index: number, shape: WallShape): void {
  const label = `${shape} note ${index + 1}`
  expectValidGeometry(slot, label)

  // 便签可以略微探出版心，但不能整块飘在画布外。
  const bleed = 32
  expect(slot.x, `${label}: left edge`).toBeGreaterThanOrEqual(-bleed)
  expect(slot.y, `${label}: top edge`).toBeGreaterThanOrEqual(-bleed)
  expect(slot.x + slot.w, `${label}: right edge`).toBeLessThanOrEqual(layout.width + bleed)
  expect(slot.y + slot.h, `${label}: bottom edge`).toBeLessThanOrEqual(layout.height + bleed)

  expect(TONES.has(slot.tone), `${label}: unknown tone ${slot.tone}`).toBe(true)
  expect(slot.w, `${label}: too narrow to read`).toBeGreaterThanOrEqual(250)
  expect(slot.h, `${label}: too short to read`).toBeGreaterThanOrEqual(170)
  if (slot.mediaLayout !== undefined) {
    expect(MEDIA_LAYOUTS.has(slot.mediaLayout), `${label}: invalid media layout`).toBe(true)
  }
  expectValidSticker(slot.sticker, label)
}

function expectSoundPanels(layout: WallLayout, label: string): void {
  expect(layout.decor.length, `${label}: needs wall decoration`).toBeGreaterThanOrEqual(6)
  expect(
    new Set(layout.decor.map((item) => item.asset)).size,
    `${label}: decoration should be varied`,
  ).toBeGreaterThanOrEqual(4)

  for (const [index, item] of layout.decor.entries()) {
    const itemLabel = `${label} decor ${index + 1}`
    expectExistingAsset(item.asset)
    expect(Number.isFinite(item.x), `${itemLabel}.x`).toBe(true)
    expect(Number.isFinite(item.y), `${itemLabel}.y`).toBe(true)
    expect(item.w, `${itemLabel}.w`).toBeGreaterThan(0)
    if (item.rotate !== undefined) {
      expect(Number.isFinite(item.rotate), `${itemLabel}.rotate`).toBe(true)
    }
    if (item.opacity !== undefined) {
      expect(item.opacity, `${itemLabel}.opacity`).toBeGreaterThanOrEqual(0)
      expect(item.opacity, `${itemLabel}.opacity`).toBeLessThanOrEqual(1)
    }
  }

  expect(layout.captions.length, `${label}: needs handwritten memo captions`).toBeGreaterThan(0)
  for (const [index, caption] of layout.captions.entries()) {
    const captionLabel = `${label} caption ${index + 1}`
    expect(
      Boolean(caption.text?.trim()) || Boolean(caption.binding),
      `${captionLabel}: text or binding is required`,
    ).toBe(true)
    expect(Number.isFinite(caption.x), `${captionLabel}.x`).toBe(true)
    expect(Number.isFinite(caption.y), `${captionLabel}.y`).toBe(true)
    if (caption.rotate !== undefined) {
      expect(Number.isFinite(caption.rotate), `${captionLabel}.rotate`).toBe(true)
    }
    if (caption.size !== undefined) {
      expect(caption.size, `${captionLabel}.size`).toBeGreaterThan(0)
    }
  }

  expect(layout.threads?.length ?? 0, `${label}: red thread should connect the wall`).toBeGreaterThan(0)
  for (const [index, thread] of (layout.threads ?? []).entries()) {
    const threadLabel = `${label} thread ${index + 1}`
    expect(thread.points.length, `${threadLabel}: at least two anchor points`).toBeGreaterThanOrEqual(2)
    for (const [x, y] of thread.points) {
      expect(Number.isFinite(x) && Number.isFinite(y), `${threadLabel}: finite anchors`).toBe(true)
    }
    if (thread.sag !== undefined) expect(thread.sag, `${threadLabel}.sag`).toBeGreaterThanOrEqual(0)
    if (thread.width !== undefined) expect(thread.width, `${threadLabel}.width`).toBeGreaterThan(0)
    if (thread.opacity !== undefined) {
      expect(thread.opacity, `${threadLabel}.opacity`).toBeGreaterThanOrEqual(0)
      expect(thread.opacity, `${threadLabel}.opacity`).toBeLessThanOrEqual(1)
    }
  }
}

describe('exhaustive nine and ten project layouts', () => {
  it('enumerates every count through ten in both shapes', () => {
    expect(MAX_WALL_NOTES).toBe(10)
    expect(Object.keys(STORY_WALL_LAYOUTS).map(Number).sort((a, b) => a - b)).toEqual([
      0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10,
    ])
  })

  it.each(CASES)('registers the $count-project modules into the layout table', ({ count, moduleLayout }) => {
    const registered = STORY_WALL_LAYOUTS[count]
    expect(registered).toBeDefined()
    expect(registered?.wide).toBe(moduleLayout.wide)
    expect(registered?.tall).toBe(moduleLayout.tall)

    for (const shape of SHAPES) {
      const plan = getWallLayout(count, shape)
      expect(plan.key).toBe(count)
      expect(plan.shape).toBe(shape)
      expect(plan.shown).toBe(count)
      expect(plan.layout.slots).toHaveLength(count)
    }
  })

  it.each(CASES)('gives the $count-project wall a complete wide and tall composition', ({ count, moduleLayout }) => {
    expect(Object.keys(moduleLayout).sort()).toEqual(['tall', 'wide'])

    for (const shape of SHAPES) {
      const layout = moduleLayout[shape]
      const label = `${count}-${shape}`

      expect(layout.slots, `${label}: slot count`).toHaveLength(count)
      expect(layout.minScale, `${label}: minScale`).toBeGreaterThan(0)
      expect(layout.maxScale, `${label}: maxScale`).toBeGreaterThanOrEqual(layout.minScale)
      expect(layout.maxScale, `${label}: maxScale should be bounded`).toBeLessThanOrEqual(2)

      // 项目便签必须逐张过结构、可读尺寸和素材存在性检查。
      layout.slots.forEach((slot, index) => expectValidNote(slot, layout, index, shape))

      // 新建便签是入口，必须比所有项目便签更靠后（z 更小），不能被纸面压住。
      expectValidGeometry(layout.newNote, `${label} newNote`)
      expectValidSticker(layout.newNote.sticker, `${label} newNote`)
      expect(layout.newNote.w, `${label}: new note should be tappable`).toBeGreaterThanOrEqual(220)
      expect(layout.newNote.h, `${label}: new note should be tappable`).toBeGreaterThanOrEqual(220)
      expect(layout.newNote.z ?? 0, `${label}: new note layer`).toBeLessThan(
        Math.min(...layout.slots.map((slot) => slot.z ?? 0)),
      )

      expectSoundPanels(layout, label)

      // 关键纸面不可互相盖住；允许手贴纸般的小角交叠，但比例必须很小。
      for (let i = 0; i < layout.slots.length; i += 1) {
        const current = layout.slots[i] as NoteSpec
        expect(
          overlapRatio(current, layout.newNote),
          `${label}: note ${i + 1} covers too much of the new-story note`,
        ).toBeLessThanOrEqual(0.12)
        for (let j = i + 1; j < layout.slots.length; j += 1) {
          const other = layout.slots[j] as NoteSpec
          expect(
            overlapRatio(current, other),
            `${label}: notes ${i + 1} and ${j + 1} cover each other`,
          ).toBeLessThanOrEqual(0.12)
        }
      }

      // 自然感来自轻微而多样的手贴角度，不能全部笔直或同角倾斜。
      expect(
        new Set(layout.slots.map((slot) => slot.rotate)).size,
        `${label}: rotation needs variation`,
      ).toBeGreaterThanOrEqual(4)

      // 相同的 x/y 会让便签像规则网格堆叠；竖版允许沿用已确认的左右两列错位。
      expect(new Set(layout.slots.map((slot) => slot.x)).size, `${label}: x positions`).toBeGreaterThanOrEqual(2)
      expect(new Set(layout.slots.map((slot) => slot.y)).size, `${label}: y positions`).toBeGreaterThanOrEqual(4)

      if (shape === 'wide') {
        expect(layout.width, `${label}: desktop canvas width`).toBeGreaterThanOrEqual(1440)
        expect(layout.width, `${label}: desktop canvas width`).toBeLessThanOrEqual(2400)
        expect(layout.height, `${label}: desktop canvas height`).toBeGreaterThanOrEqual(900)
        expect(layout.height, `${label}: desktop canvas height`).toBeLessThanOrEqual(1200)
        // 九、十张横版铺在 2:1 的宽画布上，避免按高度缩放后两侧留下大片空白。
        expect(layout.width / layout.height, `${label}: desktop aspect`).toBeCloseTo(2, 5)
        expect(layout.newNote.variant, `${label}: desktop hero note`).toBe('hero')
        // 参照图里新建入口占左上主位，其余项目便签围着它向右、向下展开。
        expect(layout.newNote.x + layout.newNote.w / 2, `${label}: hero should sit on the left half`).toBeLessThan(
          layout.width / 2,
        )
        expect(layout.newNote.y, `${label}: hero vertical position`).toBeLessThan(layout.height * 0.4)
        // 项目越多越密，但仍要有大小错落的节奏，不能全是一模一样的方格。
        expect(
          new Set(layout.slots.map((slot) => `${slot.w}x${slot.h}`)).size,
          `${label}: note sizes need rhythm`,
        ).toBeGreaterThanOrEqual(3)
        expect(
          new Set(layout.slots.map((slot) => slot.x)).size,
          `${label}: wide layout needs more than simple columns`,
        ).toBeGreaterThanOrEqual(4)
      } else {
        expect(layout.width, `${label}: phone canvas width`).toBe(600)
        expect(layout.height, `${label}: phone canvas height`).toBeGreaterThanOrEqual(count === 9 ? 2400 : 2600)
        expect(layout.height, `${label}: phone canvas height`).toBeLessThanOrEqual(3200)
        expect(layout.newNote.variant, `${label}: compact phone note`).toBe('compact')
        // 竖版延续已确认的 zig-zag 语言：便签更大，统一用三张画面并排的横版构图。
        expect(layout.slots.every((slot) => slot.mediaLayout === 'triptych')).toBe(true)
      }
    }
  })

  it('hides projects beyond ten and never falls back to the eight-project wall', () => {
    for (const count of [11, 12, 20, 999]) {
      for (const shape of SHAPES) {
        const plan = getWallLayout(count, shape)
        expect(plan.key).toBe(10)
        expect(plan.shown).toBe(10)
        expect(plan.layout.slots).toHaveLength(10)
      }
    }
  })

  it.each([9, 10])('puts all card information on the left and gives the right column to media for %i projects', (count) => {
    const wide = getWallLayout(count, 'wide').layout
    // 右上、右中上、右中下、右下：右列固定的四张横卡。
    const rightColumn = [1, 4, 7, 8]

    wide.slots.forEach((slot, index) => {
      expect(slot.mediaLayout).toBe(rightColumn.includes(index) ? 'editorial' : 'triptych')
    })
    for (const index of rightColumn) {
      const slot = wide.slots[index]!
      // editorial 卡沿用原有纸张位置和尺寸，只重排纸内信息与略缩图。
      expect(slot.x).toBeGreaterThanOrEqual(1472)
      expect(slot.w).toBeGreaterThanOrEqual(590)
      expect(slot.h).toBeLessThanOrEqual(226)
    }
    // 竖版手机仍保留已经确认的三图横排。
    expect(getWallLayout(count, 'tall').layout.slots.every((slot) => slot.mediaLayout === 'triptych')).toBe(true)
  })

  it('keeps the updated walls usable at desktop and narrow-phone sizes', () => {
    for (const count of [9, 10]) {
      // 常规桌面可用区：宽画布铺得更满。
      expect(pickWallPlan(count, 1160, 560).shape).toBe('wide')
      expect(pickWallPlan(count, 1600, 1080).shape).toBe('wide')
      // 手机竖屏：高而窄的版式反而能放得更大。
      expect(pickWallPlan(count, 182, 658).shape).toBe('tall')
      expect(pickWallPlan(count, 0, 0).shape).toBe('wide')
    }
  })

  it('offers 0 through 10 in the debug preview and builds ten preview slots', () => {
    const controller = useStoryWallDebug([], MAX_WALL_NOTES)
    expect(controller.options.value).toEqual([0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10])

    controller.select(10)
    expect(controller.count.value).toBe(10)
    expect(controller.slots.value).toHaveLength(10)
    expect(controller.slots.value.at(-1)).toEqual({ key: 'debug-empty-9', project: null })
  })
})
