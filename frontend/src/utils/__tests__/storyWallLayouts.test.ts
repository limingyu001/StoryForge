import { describe, expect, it } from 'vitest'

import {
  fitWallScale,
  getNoteMediaLayout,
  getWallLayout,
  getWallOverflowCount,
  MAX_WALL_NOTES,
  pickWallPlan,
  STORY_WALL_LAYOUTS,
} from '@/utils/storyWallLayouts'

describe('story wall layouts', () => {
  it('enumerates layouts from zero through ten projects for both canvas shapes', () => {
    expect(MAX_WALL_NOTES).toBe(10)
    expect(Object.keys(STORY_WALL_LAYOUTS).map(Number).sort((a, b) => a - b)).toEqual([
      0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10,
    ])

    // 九、十个项目各有专门的穷举版式，不再复用八项目的构图。
    const wide = getWallLayout(8, 'wide')
    expect(wide.key).toBe(8)
    expect(wide.shape).toBe('wide')
    expect(wide.shown).toBe(8)
    expect(wide.layout.slots).toHaveLength(8)
    expect([wide.layout.width, wide.layout.height]).toEqual([2160, 1080])
    expect(wide.layout.newNote.variant).toBe('hero')
    expect(wide.layout.slots.map((slot) => slot.mediaLayout)).toEqual([
      'triptych',
      'mosaic',
      'triptych',
      'feature',
      'feature',
      'triptych',
      'feature',
      'triptych',
    ])
    // 上三、中二、下三：中左与中右夹住新建便签，底部三张压住画布底边。
    expect(wide.layout.slots[0]).toMatchObject({ x: 32, y: 32, w: 729, h: 322 })
    expect(wide.layout.slots[1]).toMatchObject({ x: 840, y: 14, w: 475, h: 320 })
    expect(wide.layout.slots[2]).toMatchObject({ x: 1515, y: 28, w: 613, h: 322 })
    expect(wide.layout.slots[3]).toMatchObject({ x: 32, y: 390, w: 478, h: 350 })
    expect(wide.layout.slots[4]).toMatchObject({ x: 1666, y: 396, w: 464, h: 350 })
    expect(wide.layout.slots[5]).toMatchObject({ x: 103, y: 730, w: 640, h: 294 })
    expect(wide.layout.slots[6]).toMatchObject({ x: 878, y: 752, w: 483, h: 304 })
    expect(wide.layout.slots[7]).toMatchObject({ x: 1474, y: 738, w: 648, h: 302 })
    expect(wide.layout.decor.some((item) => item.asset === 'decor/sticky-note-01')).toBe(true)
    expect(wide.layout.decor.some((item) => item.asset === 'decor/sticky-note-03')).toBe(true)
    expect(wide.layout.decor.some((item) => item.asset === 'decor/ticket-stamp-01')).toBe(true)
    expect(wide.layout.captions.some((caption) => caption.binding === 'eighth-media')).toBe(true)
    expect(wide.layout.newNote.z ?? 0).toBeLessThan(
      Math.min(...wide.layout.slots.map((slot) => slot.z ?? 0)),
    )
    // 八张便签的可见矩形不能互相压到同一片纸面，中央新建便签也要留出空隙。
    for (let i = 0; i < wide.layout.slots.length; i += 1) {
      for (let j = i + 1; j < wide.layout.slots.length; j += 1) {
        const a = wide.layout.slots[i]!
        const b = wide.layout.slots[j]!
        const overlap =
          Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x) > 24 &&
          Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y) > 24
        expect(overlap, `slot ${i} overlaps slot ${j}`).toBe(false)
      }
    }

    const tall = getWallLayout(8, 'tall')
    expect(tall.key).toBe(8)
    expect(tall.shape).toBe('tall')
    expect(tall.shown).toBe(8)
    expect(tall.layout.slots).toHaveLength(8)
    expect([tall.layout.width, tall.layout.height]).toEqual([600, 2280])
    expect(tall.layout.newNote.variant).toBe('compact')
    expect(tall.layout.slots.every((slot) => slot.mediaLayout === 'triptych')).toBe(true)
    expect(tall.layout.threads).toHaveLength(8)
    expect(tall.layout.captions.some((caption) => caption.binding === 'eighth-media')).toBe(true)
    expect(tall.layout.newNote.z ?? 0).toBeLessThan(
      Math.min(...tall.layout.slots.map((slot) => slot.z ?? 0)),
    )
  })

  it('uses the tuned seven-project composition', () => {

    const wide = getWallLayout(7, 'wide')
    expect(wide.key).toBe(7)
    expect(wide.shape).toBe('wide')
    expect(wide.shown).toBe(7)
    expect(wide.layout.slots).toHaveLength(7)
    expect([wide.layout.width, wide.layout.height]).toEqual([1920, 960])
    expect(wide.layout.newNote.variant).toBe('hero')
    expect(wide.layout.slots.map((slot) => slot.mediaLayout)).toEqual([
      'triptych',
      'mosaic',
      'duo',
      'mosaic',
      'triptych',
      'feature',
      'triptych',
    ])
    // 右上长卡与左下两张卡保持足够分量，中右的第六张插在右侧三张之间。
    expect(wide.layout.slots[2]).toMatchObject({ w: 530, h: 450 })
    expect(wide.layout.slots[3]).toMatchObject({ w: 474, h: 300 })
    expect(wide.layout.slots[4]).toMatchObject({ w: 640, h: 290 })
    expect(wide.layout.slots[5]).toMatchObject({ w: 425, h: 286 })
    expect(wide.layout.slots[6]).toMatchObject({ w: 724, h: 330 })
    // 右下大卡从原来的版心内拉高到越过下沿，由桌子压住伸出的纸角。
    const bottomRight = wide.layout.slots[6]!
    const bottomExtent =
      bottomRight.y +
      Math.abs((bottomRight.w / 2) * Math.sin((bottomRight.rotate * Math.PI) / 180)) +
      bottomRight.h * Math.cos((bottomRight.rotate * Math.PI) / 180)
    expect(bottomExtent).toBeGreaterThan(wide.layout.height + 60)
    expect(bottomExtent).toBeLessThan(wide.layout.height + 120)
    // 顶部整体画面上的空白牛皮签与黄铜钉已移除，其余小签保留。
    expect(
      wide.layout.decor.some(
        (item) => item.asset === 'decor/stationery-26' && item.x === 1043 && item.y === 40,
      ),
    ).toBe(false)
    expect(
      wide.layout.decor.some(
        (item) => item.asset === 'img/brass-pin-02' && item.x === 1048 && item.y === 40,
      ),
    ).toBe(false)
    expect(wide.layout.decor.some((item) => item.asset === 'decor/sticky-note-01')).toBe(true)
    expect(wide.layout.decor.some((item) => item.asset === 'decor/sticky-note-03')).toBe(true)
    expect(wide.layout.decor.some((item) => item.asset === 'decor/ticket-stamp-01')).toBe(true)
    expect(wide.layout.captions.some((caption) => caption.binding === 'seventh-media')).toBe(true)
    expect(wide.layout.newNote.z ?? 0).toBeLessThan(
      Math.min(...wide.layout.slots.map((slot) => slot.z ?? 0)),
    )

    const tall = getWallLayout(7, 'tall')
    expect(tall.key).toBe(7)
    expect(tall.shape).toBe('tall')
    expect(tall.shown).toBe(7)
    expect(tall.layout.slots).toHaveLength(7)
    // 七张便签在竖版里依次回摆，底边留出批注空间。
    expect([tall.layout.width, tall.layout.height]).toEqual([600, 2020])
    expect(tall.layout.newNote.variant).toBe('compact')
    expect(tall.layout.slots.every((slot) => slot.mediaLayout === 'triptych')).toBe(true)
    expect(tall.layout.threads).toHaveLength(7)
    expect(tall.layout.captions.some((caption) => caption.binding === 'seventh-media')).toBe(true)
    expect(tall.layout.newNote.z ?? 0).toBeLessThan(
      Math.min(...tall.layout.slots.map((slot) => slot.z ?? 0)),
    )
  })

  it('uses the tuned six-project composition', () => {
    const wide = getWallLayout(6, 'wide')
    expect(wide.key).toBe(6)
    expect(wide.shown).toBe(6)
    expect(wide.layout.slots).toHaveLength(6)
    expect([wide.layout.width, wide.layout.height]).toEqual([1700, 850])
    expect(wide.layout.newNote.variant).toBe('hero')
    expect(wide.layout.slots.map((slot) => slot.mediaLayout)).toEqual([
      'triptych',
      'mosaic',
      'feature',
      'mosaic',
      'triptych',
      'triptych',
    ])
    expect(wide.layout.slots[2]).toMatchObject({ w: 414, h: 474 })
    expect(wide.layout.slots[3]).toMatchObject({ w: 404, h: 292 })
    expect(wide.layout.slots[4]).toMatchObject({ w: 537, h: 242 })
    expect(wide.layout.captions.some((caption) => caption.binding === 'sixth-media')).toBe(true)
    // 整体画面上方的空白标签牌及其黄铜图钉不再显示。
    expect(
      wide.layout.decor.some(
        (item) => item.asset === 'decor/stationery-26' && item.x === 1049 && item.y === 42,
      ),
    ).toBe(false)
    expect(
      wide.layout.decor.some(
        (item) => item.asset === 'img/brass-pin-02' && item.x === 1053 && item.y === 42,
      ),
    ).toBe(false)
    expect(wide.layout.newNote.z ?? 0).toBeLessThan(
      Math.min(...wide.layout.slots.map((slot) => slot.z ?? 0)),
    )

    const tall = getWallLayout(6, 'tall')
    expect(tall.key).toBe(6)
    expect(tall.shape).toBe('tall')
    expect(tall.shown).toBe(6)
    expect(tall.layout.slots).toHaveLength(6)
    expect([tall.layout.width, tall.layout.height]).toEqual([600, 1880])
    expect(tall.layout.newNote.variant).toBe('compact')
    expect(tall.layout.slots.every((slot) => slot.mediaLayout === 'triptych')).toBe(true)
    expect(tall.layout.newNote.z ?? 0).toBeLessThan(
      Math.min(...tall.layout.slots.map((slot) => slot.z ?? 0)),
    )
  })

  it('uses the tuned five-project composition', () => {
    const wide = getWallLayout(5, 'wide')
    expect(wide.key).toBe(5)
    expect(wide.shown).toBe(5)
    expect(wide.layout.slots).toHaveLength(5)
    expect([wide.layout.width, wide.layout.height]).toEqual([1440, 720])
    expect(wide.layout.newNote.variant).toBe('hero')
    expect(wide.layout.decor.some((item) => item.asset === 'decor/sticky-note-01')).toBe(true)
    expect(wide.layout.slots.map((slot) => slot.mediaLayout)).toEqual([
      'feature',
      'feature',
      'mosaic',
      'triptych',
      'triptych',
    ])
    expect(wide.layout.captions.some((caption) => caption.binding === 'focus-title')).toBe(true)
    expect(wide.layout.captions.some((caption) => caption.binding === 'fifth-media')).toBe(true)
    expect(wide.layout.newNote.z ?? 0).toBeLessThan(
      Math.min(...wide.layout.slots.map((slot) => slot.z ?? 0)),
    )
    const bottomHeights = wide.layout.slots.slice(2).map((slot) => slot.h)
    expect(Math.max(...bottomHeights) - Math.min(...bottomHeights)).toBeGreaterThan(50)
    // 左下卡片比原先更高，旋转后纸角探出墙面一截，再由桌面压住。
    const lowerLeft = wide.layout.slots[2]!
    expect(lowerLeft).toMatchObject({ x: 20, y: 452, w: 360, h: 316 })
    const lowerLeftExtent =
      lowerLeft.y +
      Math.abs((lowerLeft.w / 2) * Math.sin((lowerLeft.rotate * Math.PI) / 180)) +
      lowerLeft.h * Math.cos((lowerLeft.rotate * Math.PI) / 180)
    expect(lowerLeftExtent).toBeGreaterThan(wide.layout.height + 40)
    expect(lowerLeftExtent).toBeLessThan(wide.layout.height + 80)
    const bottomTilts = wide.layout.slots.slice(2).map((slot) => Math.abs(slot.rotate))
    expect(Math.min(...bottomTilts)).toBeGreaterThan(2)

    const tall = getWallLayout(5, 'tall')
    expect(tall.key).toBe(5)
    expect(tall.shape).toBe('tall')
    expect(tall.shown).toBe(5)
    expect(tall.layout.slots).toHaveLength(5)
    // 五张便签竖着排，竖版画布比 4 个项目的 600×1360 再加高一段
    expect([tall.layout.width, tall.layout.height]).toEqual([600, 1620])
    expect(tall.layout.newNote.variant).toBe('compact')
    expect(tall.layout.slots.every((slot) => slot.mediaLayout === 'triptych')).toBe(true)
    expect(tall.layout.newNote.z ?? 0).toBeLessThan(
      Math.min(...tall.layout.slots.map((slot) => slot.z ?? 0)),
    )
  })

  it('keeps the four-project layout intact', () => {
    const wide = getWallLayout(4, 'wide')
    expect(wide.key).toBe(4)
    expect(wide.shown).toBe(4)
    expect(wide.layout.slots).toHaveLength(4)
    expect([wide.layout.width, wide.layout.height]).toEqual([1280, 640])
    expect(wide.layout.slots.map((slot) => slot.mediaLayout)).toEqual([
      'triptych',
      'feature',
      'triptych',
      'triptych',
    ])

    const tall = getWallLayout(4, 'tall')
    expect([tall.layout.width, tall.layout.height]).toEqual([600, 1360])
    expect(tall.layout.slots.every((slot) => slot.mediaLayout === 'triptych')).toBe(true)
  })

  it('keeps the existing layouts for 0, 1 and 2 projects untouched', () => {
    expect(getWallLayout(0, 'wide').key).toBe(0)
    expect(getWallLayout(1, 'tall').key).toBe(1)
    const two = getWallLayout(2, 'wide')
    expect(two.key).toBe(2)
    expect(two.shown).toBe(2)
    expect(two.layout.slots).toHaveLength(2)
  })

  it('keeps the three-project layout intact', () => {
    const wide = getWallLayout(3, 'wide')
    expect(wide.key).toBe(3)
    expect(wide.shown).toBe(3)
    expect(wide.layout.slots).toHaveLength(3)
    // 两枚红图钉的底座分别落在标签牌左端的签孔上，不再压住标题文字。
    expect(
      wide.layout.decor.filter((item) => item.asset === 'decor/stationery-26'),
    ).toEqual([
      expect.objectContaining({ x: 404, y: 12, w: 144, rotate: 6 }),
      expect.objectContaining({ x: 1088, y: 556, w: 144, rotate: -4 }),
    ])
    expect(wide.layout.decor.filter((item) => item.asset === 'img/red-pin-06')).toEqual([
      expect.objectContaining({ x: 410.9, y: 28.3, rotate: 8 }),
      expect.objectContaining({ x: 1094.85, y: 580.9, rotate: 8 }),
    ])
    expect(wide.layout.captions.find((caption) => caption.binding === 'focus-title')).toMatchObject({
      x: 463.6,
      y: 45.9,
      rotate: 6,
      size: 16.5,
    })
    expect(wide.layout.captions.find((caption) => caption.binding === 'third-content')).toMatchObject({
      x: 1145.1,
      y: 588.1,
      rotate: -4,
      size: 15,
    })
    const tall = getWallLayout(3, 'tall')
    expect([tall.layout.width, tall.layout.height]).toEqual([600, 1040])
  })

  it('keeps the new-story note on top for one or two projects, and project cards on top for three or four', () => {
    for (const count of [1, 2]) {
      for (const shape of ['wide', 'tall'] as const) {
        const { layout } = getWallLayout(count, shape)
        const newNoteZ = layout.newNote.z ?? 0
        expect(newNoteZ, `${count}-${shape} new-story layer`).toBeGreaterThan(
          Math.max(...layout.slots.map((slot) => slot.z ?? 0)),
        )
      }
    }

    for (const count of [3, 4]) {
      for (const shape of ['wide', 'tall'] as const) {
        const { layout } = getWallLayout(count, shape)
        expect(layout.newNote.z ?? 0, `${count}-${shape} new-story layer`).toBeLessThan(
          Math.min(...layout.slots.map((slot) => slot.z ?? 0)),
        )
      }
    }
  })

  it('caps projects beyond the largest enumerated layout at ten', () => {
    const wide = getWallLayout(11, 'wide')
    expect(wide.key).toBe(10)
    expect(wide.shown).toBe(10)
    expect(wide.layout.slots).toHaveLength(10)
    const tall = getWallLayout(24, 'tall')
    expect(tall.key).toBe(10)
    expect(tall.shown).toBe(10)
    expect(tall.layout.slots).toHaveLength(10)
  })

  it('counts projects beyond the ten enumerated layouts as overflow', () => {
    for (let count = 0; count <= MAX_WALL_NOTES; count += 1) {
      expect(getWallOverflowCount(count)).toBe(0)
    }
    expect(getWallOverflowCount(11)).toBe(1)
    expect(getWallOverflowCount(24)).toBe(14)
    expect(getWallOverflowCount(10.9)).toBe(0)
    expect(getWallOverflowCount(-3)).toBe(0)
    expect(getWallOverflowCount(Number.NaN)).toBe(0)
  })

  it('chooses a media composition from the note aspect ratio when not pinned', () => {
    expect(getNoteMediaLayout({ w: 610, h: 574 })).toBe('mosaic')
    expect(getNoteMediaLayout({ w: 464, h: 490 })).toBe('feature')
    expect(getNoteMediaLayout({ w: 520, h: 330 })).toBe('triptych')
    expect(getNoteMediaLayout({ w: 300, h: 400, mediaLayout: 'mosaic' })).toBe('mosaic')
  })

  it('picks whichever shape renders larger in the available area', () => {
    // 桌面横屏：宽画布铺得更满
    expect(pickWallPlan(5, 1004, 462).shape).toBe('wide')
    // 平板竖屏：六张便签时竖版更合适
    expect(pickWallPlan(6, 492, 766).shape).toBe('tall')
    // 1024×768 这种偏方的横屏：加高后的竖版反而会缩得很小，应该选宽版
    expect(pickWallPlan(7, 748, 510).shape).toBe('wide')
    // 手机竖屏：墙面被侧栏挤得很窄，仍然要选竖版，否则宽版会被 minScale 托出横向滚动
    expect(pickWallPlan(7, 182, 658).shape).toBe('tall')
    // 八张便签时，桌面横屏继续用宽版；手机竖屏回落到竖版。
    expect(pickWallPlan(8, 1160, 560).shape).toBe('wide')
    expect(pickWallPlan(8, 182, 658).shape).toBe('tall')
    // 还没量到尺寸时按宽版处理
    expect(pickWallPlan(7, 0, 0).shape).toBe('wide')
  })

  it('keeps the tall composition in portrait walls so cards fill the width and the wall scrolls', () => {
    // 手机竖屏（高 ≥ 宽）一律用竖版构图，不再为了塞进一屏去挑宽版。
    for (const count of [4, 5, 6, 7, 8, 10]) {
      expect(pickWallPlan(count, 402, 640).shape, `${count} projects`).toBe('tall')
    }
    // 竖屏下按墙宽铺满：10 个项目的 600 宽画布在 402 宽的墙上应缩到 402/600 ≈ 0.67，
    // 而不是被高度压到 (640-52-56)/2512 ≈ 0.21 那种看不清的尺寸。
    const tall = pickWallPlan(10, 402, 640)
    const scale = fitWallScale(tall.layout, 402, 640, tall.shape)
    expect(scale).toBeCloseTo(402 / tall.layout.width, 5)
    // 画布按宽度缩放后比墙面高 → 交给墙面纵向滚动，而不是继续缩小。
    expect(tall.layout.height * scale).toBeGreaterThan(640)
    // 横屏仍然按整块画布装下的比例缩放，不产生额外滚动。
    const wide = pickWallPlan(10, 1160, 560)
    const wideScale = fitWallScale(wide.layout, 1160, 560, wide.shape)
    expect(wideScale).toBeCloseTo(Math.min(1160 / wide.layout.width, 560 / wide.layout.height), 5)
    expect(wide.layout.height * wideScale).toBeLessThanOrEqual(560 + 0.01)
    // 横屏时哪怕选了竖版构图，也仍按整块装下的比例（避免莫名出现纵向滚动），并受 minScale 兜底。
    const landscapeTall = fitWallScale(tall.layout, 748, 510, 'tall')
    expect(landscapeTall).toBeCloseTo(
      Math.max(
        tall.layout.minScale,
        Math.min(748 / tall.layout.width, 510 / tall.layout.height),
      ),
      5,
    )
  })
})
