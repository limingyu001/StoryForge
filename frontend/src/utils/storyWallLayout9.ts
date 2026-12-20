import type { WallLayout } from './storyWallLayouts'

/**
 * 9 个项目的两张手写版式。
 *
 * wide：左上是一张完整的新建故事大便签，其余九张项目便签沿左、中、右三列钉满整块板子，
 *       左列两张、中列三张、右列四张。右列四张采用 editorial 编排：标题与信息收进左栏，
 *       整高右栏留给一到两张略缩图。便签之间靠轻微不同的宽高、角度与错位制造手贴感，
 *       纸张只留很窄的呼吸缝；黄、粉两张便利贴和牛皮小签塞进缝隙，给密排留白。
 * tall：延续竖版 600 宽的左右摆动队列，九张 triptych 便签依次向下，画布加高到 2512。
 */
export const STORY_WALL_LAYOUT_9: Record<'wide' | 'tall', WallLayout> = {
  wide: {
    width: 2160,
    height: 1080,
    minScale: 0.38,
    maxScale: 1.35,
    slots: [
      // 第 1 张：上方正中偏右的大横便签，三张画面并排；右上是红图钉，左上另压一颗黄铜钉。
      {
        x: 797,
        y: 46,
        w: 586,
        h: 292,
        rotate: -2.1,
        z: 16,
        tone: 'cream',
        mediaLayout: 'triptych',
        sticker: { kind: 'pin', x: 0.86, rotate: -6, variant: 6, size: 38 },
      },
      // 第 2 张：右上第一张，红图钉压在靠右的上沿。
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
      // 第 3 张：左下第一张，贴在新建便签下沿，向左挑起一点。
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
      // 第 4 张：中部横便签，接住上方大卡，向左上微倾。
      {
        x: 802,
        y: 366,
        w: 567,
        h: 284,
        rotate: 1.7,
        z: 17,
        tone: 'cream',
        mediaLayout: 'triptych',
        sticker: { kind: 'pin', x: 0.07, rotate: 8, variant: 3, size: 38 },
      },
      // 第 5 张：右侧第二张，红图钉换到右上，整张向左轻靠。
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
      // 第 6 张：左下第二张，向右压低，红图钉钉在右上。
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
      // 第 7 张：中列最下面一张，用一枚斜别着的黄铜回形针收尾。
      {
        x: 802,
        y: 676,
        w: 575,
        h: 268,
        rotate: -1.8,
        z: 16,
        tone: 'cream',
        mediaLayout: 'triptych',
        sticker: { kind: 'clip', x: 0.94, rotate: 16, variant: 1, size: 48 },
      },
      // 第 8 张：右侧第三张，尺寸再稍微收紧，向右上轻轻回摆。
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
      // 第 9 张：右下最后一张，压住画布底边，左上角红图钉给整列收束。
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
      // 新建便签的红图钉越过头顶留白，牵到上方正中大卡的右上红图钉。
      { points: [[367, 110], [486, 72], [635, 72], [797, 62], [972, 38], [1121, 56], [1300, 40]], sag: 9, width: 2.4, z: 2 },
      // 上方两张横卡之间再搭一线，穿过顶部牛皮小签背后。
      { points: [[1300, 40], [1431, 74], [1566, 88], [1728, 64], [1890, 74], [2001, 116]], sag: 10, width: 2.4, z: 2 },
      // 沿右外缘垂下，依次串起右侧四张便签，像一根松紧刚好的红线。
      { points: [[2001, 116], [2106, 170], [2144, 250], [2130, 322], [2033, 361]], sag: 7, width: 2.3, z: 2 },
      { points: [[2033, 361], [2130, 410], [2147, 500], [2138, 574], [2030, 618]], sag: 7, width: 2.3, z: 2 },
      { points: [[2030, 618], [2130, 676], [2147, 752], [2130, 812], [2030, 842]], sag: 7, width: 2.3, z: 2 },
      // 新建便签的图钉从左边绕下去，接到左列第一张的红图钉。
      { points: [[367, 110], [216, 78], [62, 114], [19, 290], [11, 480], [41, 554], [68, 568]], sag: 7, width: 2.3, z: 2 },
      // 左列上下两张之间贴边垂落。
      { points: [[68, 568], [32, 638], [11, 720], [24, 800], [162, 824], [405, 838], [606, 845]], sag: 8, width: 2.3, z: 2 },
      // 上方大卡向中列垂一根，穿过两张中列便签之间的缝隙。
      { points: [[1300, 40], [1409, 160], [1407, 320], [1242, 352], [1026, 352], [841, 361]], sag: 8, width: 2.2, z: 2 },
      // 底部红图钉从中间低处兜回来，搭在中列最下面一张的回形针上。
      { points: [[606, 845], [702, 900], [802, 924], [945, 972], [1134, 980], [1256, 930], [1341, 670]], sag: 9, width: 2.2, z: 2 },
    ],
    decor: [
      // 顶部左侧：手绘星、旧邮戳和一小句手写导语，填住 hero 上方留出的天头。
      { asset: 'decor/doodle-21', x: 76, y: 30, w: 34, rotate: 12, z: 1 },
      { asset: 'decor/ticket-stamp-17', x: 160, y: 20, w: 112, rotate: -8, opacity: 0.92, z: 1 },
      { asset: 'decor/doodle-18', x: 335, y: 74, w: 218, rotate: -3, opacity: 0.9, z: 3 },
      // 顶部偏右的牛皮小签：写主角项目的名字与分析关键词。
      { asset: 'decor/stationery-26', x: 1425, y: 20, w: 134, rotate: 5, z: 24 },
      { asset: 'img/brass-pin-02', x: 1425, y: 20, w: 28, rotate: -5, z: 25 },
      // 右上角第二张牛皮小签：写第二个项目的类型和关键词。
      { asset: 'decor/stationery-26', x: 1980, y: 26, w: 128, rotate: -4, z: 24 },
      { asset: 'img/brass-pin-08', x: 1981, y: 26, w: 28, rotate: 6, z: 25 },
      // hero 右下与中列左缘之间的黄色便签：一张手写的剪辑清单。
      { asset: 'decor/sticky-note-01', x: 693, y: 526, w: 100, rotate: 4, z: 23 },
      { asset: 'img/red-pin-06', x: 735, y: 519, w: 26, rotate: 8, z: 24 },
      // 左下两张便签与中列之间的粉色便利贴：一条配乐手记。
      { asset: 'decor/sticky-note-03', x: 680, y: 778, w: 104, rotate: -4, z: 23 },
      // 底部中段：一张斜放的旧票根、一条红色手绘下划线和一张压着黄铜钉的小签。
      { asset: 'decor/ticket-stamp-01', x: 708, y: 976, w: 82, rotate: -6, z: 22 },
      { asset: 'decor/doodle-18', x: 905, y: 1035, w: 190, rotate: -3, opacity: 0.92, z: 3 },
      { asset: 'decor/doodle-44', x: 1142, y: 1004, w: 62, rotate: -6, z: 4 },
      { asset: 'decor/stationery-26', x: 1240, y: 980, w: 140, rotate: 4, z: 23 },
      { asset: 'img/brass-pin-02', x: 1239, y: 980, w: 28, rotate: -5, z: 24 },
      { asset: 'decor/doodle-21', x: 1439, y: 982, w: 28, rotate: 10, z: 1 },
    ],
    captions: [
      { text: '九段故事，钉成一面墙', x: 297, y: 36, rotate: -3, size: 24, z: 4 },
      // 两张顶部牛皮小签上的动态批注，文案来自真实项目数据。
      { binding: 'focus-title', x: 1439, y: 36, rotate: 5, size: 13, z: 26 },
      { binding: 'focus-keywords', x: 1437, y: 59, rotate: 5, size: 11.5, z: 26 },
      { binding: 'second-type', x: 1994, y: 42, rotate: -4, size: 13, z: 26 },
      { binding: 'second-keywords', x: 1990, y: 65, rotate: -4, size: 11.5, z: 26 },
      // 黄色便利贴：呼应参考图的剪辑备忘，只是板上的手写装饰。
      { text: '下周剪辑顺序', x: 705, y: 543, rotate: 4, size: 12.5, z: 24 },
      { text: '✓ 开头节奏', x: 706, y: 563, rotate: 4, size: 12, z: 24 },
      { text: '✓ 配乐替换', x: 706, y: 580, rotate: 4, size: 12, z: 24 },
      { text: '✓ 结尾字幕', x: 706, y: 597, rotate: 4, size: 12, z: 24 },
      { text: '□ 调色统一', x: 706, y: 614, rotate: 4, size: 12, z: 24 },
      // 粉色便利贴：配乐手记分三行写，跟着便签一起轻轻向左歪。
      { text: '配乐：', x: 696, y: 800, rotate: -4, size: 13.5, z: 24 },
      { text: '用钢琴 +', x: 696, y: 821, rotate: -4, size: 12.5, z: 24 },
      { text: '环境音', x: 696, y: 841, rotate: -4, size: 12.5, z: 24 },
      // 底部手写收束语和第九个项目的素材批注。
      { text: '九段故事，九条线索', x: 872, y: 1006, rotate: -3, size: 20, z: 4 },
      { binding: 'ninth-media', x: 1256, y: 998, rotate: 4, size: 13, z: 25 },
    ],
  },

  tall: {
    width: 600,
    height: 2512,
    minScale: 0.24,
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
      // 第 7 张：再次向右，压住画面底段。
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
      // 第 9 张：最后一张向右错开收尾，底边留出一截批注空间。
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
      // 新增：第九张在右侧，所以小签落到左侧空位，接住整条向下的节奏。
      { asset: 'decor/stationery-26', x: 18, y: 2248, w: 126, rotate: 4, z: 7 },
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
      { text: '九段故事，九条线索', x: 566, y: 640, rotate: 90, size: 16 },
    ],
  },
}
