import type { WallLayout } from './storyWallLayouts'

/**
 * 10 个项目的两张手写版式。
 *
 * wide：沿用 9 项目版式已经确认的左、右两翼与左上 hero，把中列从三张收紧为四张。
 *       右列四张沿用 editorial 编排：标题与信息全部收进左栏，整高右栏留给一到两张略缩图。
 *       四张纸从画布上沿一路错落到下沿，宽、高、落点和倾角各不相同；左右两列保持
 *       原来的呼吸缝，粉色配乐签和底部牛皮小签填进左列与中列之间，让满墙仍有余白。
 * tall：在 9 项目的左右回摆队列末尾再向左收回一张；画布随之下延，红线、小签和
 *       `tenth-media` 批注同步补齐。
 */
export const STORY_WALL_LAYOUT_10: Record<'wide' | 'tall', WallLayout> = {
  wide: {
    width: 2160,
    height: 1080,
    minScale: 0.38,
    maxScale: 1.35,
    slots: [
      // 第 1 张：中列最上方的山脊便签，宽度略收、保持三张画面并排。
      {
        x: 805,
        y: 30,
        w: 581,
        h: 256,
        rotate: -1.9,
        z: 16,
        tone: 'cream',
        mediaLayout: 'triptych',
        sticker: { kind: 'pin', x: 0.86, rotate: -6, variant: 6, size: 38 },
      },
      // 第 2 张：右列第一张，红图钉落在右上方。
      {
        x: 1488,
        y: 118,
        w: 597,
        h: 226,
        rotate: 1.8,
        z: 18,
        tone: 'cream',
        mediaLayout: 'editorial',
        sticker: { kind: 'pin', x: 0.88, rotate: 8, variant: 6, size: 38 },
      },
      // 第 3 张：左列第一张，从 hero 下沿接住视线。
      {
        x: 24,
        y: 560,
        w: 621,
        h: 252,
        rotate: -2.4,
        z: 15,
        tone: 'cream',
        mediaLayout: 'triptych',
        sticker: { kind: 'pin', x: 0.07, rotate: 8, variant: 9, size: 38 },
      },
      // 第 4 张：中列第二张，向左探出一点，与山脊之间只留一道细缝。
      {
        x: 788,
        y: 300,
        w: 602,
        h: 236,
        rotate: 1.35,
        z: 17,
        tone: 'cream',
        mediaLayout: 'triptych',
        sticker: { kind: 'pin', x: 0.07, rotate: 8, variant: 3, size: 36 },
      },
      // 第 5 张：右列第二张，比上下两张略宽一点，像被人随手扶正过。
      {
        x: 1472,
        y: 366,
        w: 610,
        h: 222,
        rotate: -1.5,
        z: 16,
        tone: 'cream',
        mediaLayout: 'editorial',
        sticker: { kind: 'pin', x: 0.92, rotate: -6, variant: 8, size: 38 },
      },
      // 第 6 张：左列第二张，向右回摆，底边压住画布下沿。
      {
        x: 32,
        y: 838,
        w: 624,
        h: 230,
        rotate: 2.1,
        z: 17,
        tone: 'cream',
        mediaLayout: 'triptych',
        sticker: { kind: 'pin', x: 0.92, rotate: 8, variant: 5, size: 38 },
      },
      // 第 7 张：中列第三张，上沿压着一枚旧回形针，和上下的红图钉错开。
      {
        x: 797,
        y: 556,
        w: 594,
        h: 250,
        rotate: -1.55,
        z: 16,
        tone: 'cream',
        mediaLayout: 'triptych',
        sticker: { kind: 'clip', x: 0.94, rotate: 16, variant: 1, size: 48 },
      },
      // 第 8 张：右列第三张，收得最紧凑，给上下留出一线软木底色。
      {
        x: 1499,
        y: 612,
        w: 591,
        h: 214,
        rotate: 2.0,
        z: 16,
        tone: 'cream',
        mediaLayout: 'editorial',
        sticker: { kind: 'pin', x: 0.9, rotate: 8, variant: 5, size: 36 },
      },
      // 第 9 张：右下最后一张，压住右下角，与左下的雨夜卡遥相对望。
      {
        x: 1477,
        y: 848,
        w: 616,
        h: 222,
        rotate: -1.8,
        z: 18,
        tone: 'cream',
        mediaLayout: 'editorial',
        sticker: { kind: 'pin', x: 0.9, rotate: 8, variant: 8, size: 38 },
      },
      // 第 10 张：中列最下方的新增岛屿卡，略向右探，填住原先留白的底部中央。
      {
        x: 826,
        y: 826,
        w: 575,
        h: 238,
        rotate: 1.6,
        z: 18,
        tone: 'cream',
        mediaLayout: 'triptych',
        sticker: { kind: 'pin', x: 0.86, rotate: 8, variant: 8, size: 38 },
      },
    ],
    newNote: {
      x: 54,
      y: 108,
      w: 626,
      h: 440,
      rotate: -1.5,
      z: 12,
      variant: 'hero',
      sticker: { kind: 'pin', x: 0.5, rotate: 8, variant: 2, size: 44 },
    },
    threads: [
      // 新建便签的红图钉越过头顶留白，接到中列最上方红图钉。
      { points: [[367, 108], [473, 76], [621, 72], [810, 58], [999, 26], [1161, 32], [1304, 30]], sag: 8, width: 2.4, z: 2 },
      // 上沿两张横卡之间再搭一线，从顶部牛皮小签背后经过。
      { points: [[1304, 30], [1407, 54], [1566, 86], [1728, 66], [1904, 92], [2014, 118]], sag: 9, width: 2.4, z: 2 },
      // 右外缘垂下，依次串起右侧四张便签。
      { points: [[2014, 118], [2106, 170], [2144, 240], [2126, 320], [2033, 366]], sag: 7, width: 2.3, z: 2 },
      { points: [[2033, 366], [2130, 420], [2147, 500], [2138, 580], [2030, 612]], sag: 7, width: 2.3, z: 2 },
      { points: [[2030, 612], [2130, 680], [2147, 750], [2130, 812], [2030, 848]], sag: 7, width: 2.3, z: 2 },
      // 左侧外缘：hero 图钉绕到左列第一张，再落到左下第二张。
      { points: [[367, 108], [216, 78], [65, 110], [22, 270], [11, 456], [32, 538], [68, 560]], sag: 7, width: 2.3, z: 2 },
      { points: [[68, 560], [30, 644], [11, 718], [27, 794], [162, 820], [405, 834], [606, 838]], sag: 8, width: 2.3, z: 2 },
      // 上方红图钉沿中右缝隙向下，再向左荡到海岸卡的图钉。
      { points: [[1304, 30], [1412, 130], [1418, 220], [1407, 276], [1350, 302], [1148, 294], [945, 306], [830, 300]], sag: 7, width: 2.2, z: 2 },
      // 海岸卡图钉从左侧缝隙一路垂到新增的岛屿卡，把中列四张收成一股。
      { points: [[830, 300], [764, 350], [740, 440], [748, 520], [756, 600], [759, 704], [775, 786], [805, 824], [972, 844], [1148, 816], [1320, 826]], sag: 8, width: 2.2, z: 2 },
      // 最底下一根松线从左下红图钉兜向岛屿卡背后，压在小签和旧票根下面。
      { points: [[606, 838], [667, 922], [756, 984], [878, 1035], [1067, 1046], [1229, 984], [1320, 826]], sag: 9, width: 2.1, z: 2 },
    ],
    decor: [
      // 顶部左侧：手绘星、旧邮戳和标题下划线，占住 hero 上方的天头。
      { asset: 'decor/doodle-21', x: 76, y: 28, w: 34, rotate: 12, z: 1 },
      { asset: 'decor/ticket-stamp-17', x: 160, y: 18, w: 112, rotate: -8, opacity: 0.92, z: 1 },
      { asset: 'decor/doodle-18', x: 329, y: 66, w: 214, rotate: -3, opacity: 0.9, z: 3 },
      // 顶部偏右的两张牛皮小签：写主角项目与第二个项目的真实数据。
      { asset: 'decor/stationery-26', x: 1422, y: 18, w: 136, rotate: 4, z: 24 },
      { asset: 'img/brass-pin-02', x: 1422, y: 18, w: 28, rotate: -5, z: 25 },
      { asset: 'decor/stationery-26', x: 1983, y: 20, w: 128, rotate: -4, z: 24 },
      { asset: 'img/brass-pin-08', x: 1984, y: 20, w: 28, rotate: 6, z: 25 },
      // hero 右下与中列左缘之间的黄色便签：剪辑顺序手记。
      { asset: 'decor/sticky-note-01', x: 693, y: 526, w: 100, rotate: 4, z: 23 },
      { asset: 'img/red-pin-06', x: 735, y: 519, w: 26, rotate: 8, z: 24 },
      // 左下两张与中列之间的粉色便签：配乐手记。
      { asset: 'decor/sticky-note-03', x: 680, y: 778, w: 104, rotate: -4, z: 23 },
      // 底部窄缝：先是一张写着第十个项目素材数的牛皮签，再压一张旧票根。
      { asset: 'decor/stationery-26', x: 689, y: 916, w: 112, rotate: 4, z: 23 },
      { asset: 'img/brass-pin-08', x: 691, y: 914, w: 28, rotate: 6, z: 24 },
      { asset: 'decor/ticket-stamp-01', x: 708, y: 988, w: 80, rotate: -6, opacity: 0.94, z: 22 },
      // 中列上沿左侧的一颗黄铜钉，与右上的红图钉成对。
      { asset: 'img/brass-pin-02', x: 812, y: 22, w: 28, rotate: -6, opacity: 0.94, z: 19 },
    ],
    captions: [
      { text: '十段故事，钉成一面墙', x: 294, y: 32, rotate: -3, size: 23, z: 4 },
      // 两张顶部牛皮小签上的动态批注，文案来自真实项目数据。
      { binding: 'focus-title', x: 1436, y: 34, rotate: 4, size: 13, z: 26 },
      { binding: 'focus-keywords', x: 1434, y: 57, rotate: 4, size: 11.5, z: 26 },
      { binding: 'second-type', x: 1997, y: 36, rotate: -4, size: 13, z: 26 },
      { binding: 'second-keywords', x: 1993, y: 59, rotate: -4, size: 11.5, z: 26 },
      // 黄色便利贴：呼应参考图的剪辑备忘，只是板上的手写装饰。
      { text: '下周剪辑顺序', x: 705, y: 543, rotate: 4, size: 12.5, z: 24 },
      { text: '✓ 开头节奏', x: 706, y: 563, rotate: 4, size: 12, z: 24 },
      { text: '✓ 配乐替换', x: 706, y: 580, rotate: 4, size: 12, z: 24 },
      { text: '✓ 结尾字幕', x: 706, y: 597, rotate: 4, size: 12, z: 24 },
      { text: '□ 调色统一', x: 706, y: 614, rotate: 4, size: 12, z: 24 },
      // 粉色便利贴：配乐手记分三行写。
      { text: '配乐：', x: 696, y: 800, rotate: -4, size: 13.5, z: 24 },
      { text: '用钢琴 +', x: 696, y: 821, rotate: -4, size: 12.5, z: 24 },
      { text: '环境音', x: 696, y: 841, rotate: -4, size: 12.5, z: 24 },
      // 底部牛皮签写第十个项目的真实素材数；票根只作旧物点缀。
      { binding: 'tenth-media', x: 703, y: 934, rotate: 4, size: 12.5, z: 25 },
    ],
  },

  tall: {
    width: 600,
    height: 2744,
    minScale: 0.23,
    maxScale: 1.3,
    slots: [
      // 第 1 张：顶部大便签，和纸胶带贴住左上。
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
      // 第 2 张：向右错开压在第一张下面。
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
      // 第 3 张：在新建便签下方重新回到右边。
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
      // 第 4 张：向左回摆。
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
      // 第 5 张：再向右错开，给左侧的小签留出空位。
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
      // 第 6 张：向左收回，给右侧的小签留位置。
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
      // 第 7 张：再次向右，压住画面中下段。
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
      // 第 8 张：向左压住第八段节奏。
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
      // 第 9 张：向右错开，延续既有的左右回摆。
      {
        x: 144,
        y: 2218,
        w: 438,
        h: 250,
        rotate: -1.8,
        z: 5,
        tone: 'cream',
        mediaLayout: 'triptych',
        sticker: { kind: 'pin', x: 0.14, rotate: 8, variant: 5, size: 38 },
      },
      // 第 10 张：最后一张向左收回，底边留出一截批注空间。
      {
        x: 18,
        y: 2450,
        w: 438,
        h: 250,
        rotate: 1.6,
        z: 5,
        tone: 'cream',
        mediaLayout: 'triptych',
        sticker: { kind: 'pin', x: 0.5, rotate: 8, variant: 8, size: 38 },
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
      { points: [[237, 1990], [314, 2074], [362, 2148], [205, 2218]], sag: 10, width: 2.2, z: 2 },
      { points: [[205, 2222], [288, 2308], [338, 2388], [237, 2450]], sag: 10, width: 2.2, z: 2 },
    ],
    decor: [
      // 顶部大便签上沿的红图钉：第一根红线的起点。
      { asset: 'img/red-pin-06', x: 396, y: 6, w: 28, rotate: 8, z: 8 },
      // 右上留白的牛皮小签和手绘星。
      { asset: 'decor/stationery-26', x: 440, y: 30, w: 150, rotate: 4, z: 7 },
      { asset: 'decor/doodle-21', x: 530, y: 12, w: 34, rotate: 12, z: 1 },
      // 新建便签右侧的黄色便签。
      { asset: 'decor/sticky-note-01', x: 456, y: 604, w: 104, rotate: 6, z: 7 },
      // 指向第二张便签的红色手绘箭头。
      { asset: 'decor/doodle-08', x: 444, y: 118, w: 62, rotate: 48, z: 7 },
      // 左侧留白的粉色配乐便签。
      { asset: 'decor/sticky-note-03', x: 18, y: 916, w: 108, rotate: -4, z: 7 },
      // 右侧和左侧错落排开的同步小签。
      { asset: 'decor/stationery-26', x: 448, y: 1028, w: 132, rotate: -3, z: 7 },
      { asset: 'decor/stationery-26', x: 452, y: 1536, w: 126, rotate: 3, z: 7 },
      { asset: 'decor/stationery-26', x: 452, y: 2000, w: 126, rotate: 3, z: 7 },
      { asset: 'decor/stationery-26', x: 18, y: 1316, w: 120, rotate: 4, z: 7 },
      { asset: 'decor/stationery-26', x: 16, y: 1786, w: 120, rotate: -4, z: 7 },
      { asset: 'decor/stationery-26', x: 18, y: 2248, w: 126, rotate: 4, z: 7 },
      // 第十张回到左侧，续篇小签落在右侧空隙，黄铜钉把它压住。
      { asset: 'decor/stationery-26', x: 448, y: 2472, w: 132, rotate: -3, z: 7 },
      { asset: 'img/brass-pin-08', x: 460, y: 2470, w: 28, rotate: 6, z: 8 },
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
      { binding: 'ninth-media', x: 34, y: 2270, rotate: 4, size: 12.5, z: 8 },
      { binding: 'tenth-media', x: 466, y: 2492, rotate: -3, size: 12.5, z: 9 },
      { text: '十段故事，十条线索', x: 566, y: 620, rotate: 90, size: 16 },
    ],
  },
}
