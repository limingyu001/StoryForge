package com.storyforge.lite.space

import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * 全息展台上的一张环绕缩略图（纯布局数据，单位米）。
 * 坐标以展台平面上的“英雄照片中心”为原点：u 向右、v 向上；
 * depth 表示沿展台法线向墙内（远离观察者）偏移的距离，用来把外圈放到内圈后面。
 */
data class OrbitTile(
    val photoIndex: Int,
    val ring: Int,
    val u: Float,
    val v: Float,
    val width: Float,
    val height: Float,
    val depth: Float
)

/**
 * 中央大屏与舞台布局（纯 Kotlin，可 JVM 单测）：
 * - 英雄素材居中放大（最大 1.42m × 1.26m，展台距离 1.55m；横屏 16:9 约 49° 宽、竖屏 9:16 约 44° 高，
 *   相对墙面卡片上限 1.60m × 1.20m @ 2.46m 明显更大）；
 * - 其余素材按 1–3 条椭圆轨道环绕，三条轨道都只铺在左侧 260° 圆弧（50°..310°），
 *   右侧留出分析牌预留区 [ANALYSIS_ZONE_*]，所有轨道、按钮牌与英雄大屏均不得遮挡；
 * - 返回素材墙 / 播放暂停按钮牌并排在英雄下方（v = -1.02m），位于全部轨道下方；
 * - 舞台平面放在触发时视线前 [STAGE_DISTANCE] 米并上移 [HERO_CENTER_UP]。
 */
object FocusLayout {
    const val STAGE_DISTANCE = 1.55f
    const val HERO_CENTER_UP = 0.02f
    const val HERO_MAX_WIDTH = 1.42f
    const val HERO_MAX_HEIGHT = 1.26f

    /** 右侧分析牌预留区：信息牌与「开始分析」按钮都必须落在区内，环绕轨道保持避让（左缘保持 0.78m）。 */
    const val ANALYSIS_ZONE_U = 0.99f
    const val ANALYSIS_ZONE_V = 0.05f
    const val ANALYSIS_ZONE_HALF_W = 0.21f
    const val ANALYSIS_ZONE_HALF_H = 0.37f

    /** 分析简略信息牌（竖版 0.41×0.56m）与下方「开始分析」按钮牌，均位于预留区内。 */
    const val ANALYSIS_CARD_CENTER_U = ANALYSIS_ZONE_U
    const val ANALYSIS_CARD_CENTER_V = 0.12f
    const val ANALYSIS_CARD_HALF_W = 0.205f
    const val ANALYSIS_CARD_HALF_H = 0.28f
    const val ANALYSIS_BUTTON_CENTER_U = ANALYSIS_ZONE_U
    const val ANALYSIS_BUTTON_CENTER_V = -0.255f
    const val ANALYSIS_BUTTON_WIDTH = 0.34f
    const val ANALYSIS_BUTTON_HEIGHT = 0.105f

    const val MORPH_HERO_DELAY = 0f

    /** 舞台下方按钮牌：一行五个（返回素材墙 / 播放暂停 / 开始自动剪辑 / 查看成片 / 打开项目编辑）。 */
    const val STAGE_BUTTON_ROW_V = -1.02f
    const val STAGE_BUTTON_WIDTH = 0.42f
    const val STAGE_BUTTON_HEIGHT = 0.145f
    const val BACK_BUTTON_CENTER_U = -0.88f
    const val PLAY_BUTTON_CENTER_U = -0.44f
    const val AUTO_CUT_BUTTON_CENTER_U = 0f
    const val VIEW_RENDER_BUTTON_CENTER_U = 0.44f
    const val OPEN_EDIT_BUTTON_CENTER_U = 0.88f

    const val BACK_CENTER_V = STAGE_BUTTON_ROW_V
    const val BACK_BUTTON_WIDTH = STAGE_BUTTON_WIDTH
    const val BACK_BUTTON_HEIGHT = STAGE_BUTTON_HEIGHT
    const val PLAY_BUTTON_WIDTH = STAGE_BUTTON_WIDTH
    const val PLAY_BUTTON_HEIGHT = STAGE_BUTTON_HEIGHT
    const val AUTO_CUT_BUTTON_WIDTH = STAGE_BUTTON_WIDTH
    const val AUTO_CUT_BUTTON_HEIGHT = STAGE_BUTTON_HEIGHT
    const val VIEW_RENDER_BUTTON_WIDTH = STAGE_BUTTON_WIDTH
    const val VIEW_RENDER_BUTTON_HEIGHT = STAGE_BUTTON_HEIGHT
    const val OPEN_EDIT_BUTTON_WIDTH = STAGE_BUTTON_WIDTH
    const val OPEN_EDIT_BUTTON_HEIGHT = STAGE_BUTTON_HEIGHT

    /** 舞台右侧语音开关牌：位于分析牌预留列下方、按钮行上方，避让分析与环绕区。 */
    const val VOICE_BUTTON_CENTER_U = ANALYSIS_ZONE_U
    const val VOICE_BUTTON_CENTER_V = -0.62f
    const val VOICE_BUTTON_WIDTH = 0.34f
    const val VOICE_BUTTON_HEIGHT = 0.10f

    /** 干活确认卡：显示在触发时视线前方，确认/取消按钮位于卡片下半部。 */
    const val CONFIRM_DISTANCE = 1.35f
    const val CONFIRM_CARD_HALF_W = 0.56f
    const val CONFIRM_CARD_HALF_H = 0.30f
    const val CONFIRM_BUTTON_HALF_W = 0.18f
    const val CONFIRM_BUTTON_HALF_H = 0.075f
    const val CONFIRM_CONFIRM_U = 0.26f
    const val CONFIRM_CANCEL_U = -0.26f
    const val CONFIRM_BUTTON_V = -0.17f
    const val CONFIRM_GRACE_SECONDS = 0.8f
    const val CONFIRM_AWAY_CANCEL_SECONDS = 0.45f

    /** 三条环绕轨道：半长轴 rx、半短轴 ry、向墙内偏移 depth、容量与单张缩略图长边上限。 */
    val RING_RX = floatArrayOf(0.88f, 0.97f, 1.04f)
    val RING_RY = floatArrayOf(0.80f, 0.81f, 0.82f)
    val RING_DEPTH = floatArrayOf(0.020f, 0.034f, 0.048f)
    val RING_CAPACITY = intArrayOf(16, 24, 30)
    val RING_MAX_TILE = floatArrayOf(0.22f, 0.19f, 0.16f)

    /** 所有轨道统一铺在 50°..310° 圆弧，右侧 100° 区域留给分析牌预留区。 */
    const val INNER_ARC_START_DEG = 50f
    const val INNER_ARC_SWEEP_DEG = 260f
    private const val TILE_FILL = 0.74f
    private const val MIN_TILE = 0.05f
    private const val RING_COUNT = 3

    /** 环绕缩略图的错峰延迟（0.04–0.18，占整段形变进度的比例）；仅由环号与照片序号决定。 */
    fun orbitDelay(ring: Int, photoIndex: Int): Float {
        val m = (((ring * 5 + photoIndex) % 8) + 8) % 8
        return 0.04f + 0.14f * (m / 7f)
    }

    /**
     * 把整段形变线性进度 [linear]（0..1）按单张照片的延迟 [delay] 映射为其自身进度（0..1）：
     * linear = 0 时为 0，linear = 1 时必为 1；延迟越大启动越晚（但会在同一终点前完成）。
     */
    fun morphProgress(linear: Float, delay: Float): Float {
        val l = if (linear.isFinite()) linear.coerceIn(0f, 1f) else 0f
        val d = if (delay.isFinite()) delay.coerceIn(0f, 0.9f) else 0f
        return ((l - d) / (1f - d)).coerceIn(0f, 1f)
    }

    /** 英雄素材按宽高比等比适配到最大 [HERO_MAX_WIDTH] × [HERO_MAX_HEIGHT]，返回 [width, height]。 */
    fun heroSize(aspect: Float): FloatArray {
        val a = WallLayout.sanitizeAspect(aspect)
        val w: Float
        val h: Float
        if (a >= HERO_MAX_WIDTH / HERO_MAX_HEIGHT) {
            w = HERO_MAX_WIDTH
            h = HERO_MAX_WIDTH / a
        } else {
            h = HERO_MAX_HEIGHT
            w = HERO_MAX_HEIGHT * a
        }
        return floatArrayOf(w, h)
    }

    /**
     * 为 [heroIndex] 以外的所有照片计算环绕缩略图布局（按添加顺序分配轨道，输出确定）。
     * heroIndex 越界或没有其他照片时返回空列表。
     */
    fun orbitTiles(aspects: List<Float>, heroIndex: Int): List<OrbitTile> {
        if (heroIndex !in aspects.indices) return emptyList()
        val others = ArrayList<Int>(aspects.size)
        for (i in aspects.indices) if (i != heroIndex) others.add(i)
        if (others.isEmpty()) return emptyList()
        return buildOrbitTiles(aspects, others)
    }

    /**
     * 同项目其他素材的环绕布局：只把 [peers] 中列出的全局下标放入轨道，
     * 每张缩略图按全局下标确定宽高比；输出与 [orbitTiles] 同规则。
     */
    fun peerOrbitTiles(aspects: List<Float>, peers: List<Int>): List<OrbitTile> {
        if (peers.isEmpty()) return emptyList()
        return buildOrbitTiles(aspects, peers)
    }

    private fun buildOrbitTiles(aspects: List<Float>, indices: List<Int>): List<OrbitTile> {
        val n = indices.size
        if (n == 0) return emptyList()
        val counts = ringCounts(n)
        val result = ArrayList<OrbitTile>(n)
        var cursor = 0
        for (ring in 0 until RING_COUNT) {
            val count = counts[ring]
            if (count <= 0) continue
            val sweep = INNER_ARC_SWEEP_DEG
            val arcLen = ellipseArcLength(RING_RX[ring], RING_RY[ring], sweep)
            val spacing = arcLen / count
            val tileMax = max(MIN_TILE, min(RING_MAX_TILE[ring], spacing * TILE_FILL))
            val startAngle = INNER_ARC_START_DEG
            for (k in 0 until count) {
                val idx = indices[cursor++]
                val angleDeg = startAngle + sweep * (k + 0.5f) / count
                val rad = Math.toRadians(angleDeg.toDouble())
                val u = RING_RX[ring] * cos(rad).toFloat()
                val v = RING_RY[ring] * sin(rad).toFloat()
                val a = WallLayout.sanitizeAspect(aspects.getOrElse(idx) { 1f })
                val w: Float
                val h: Float
                if (a >= 1f) {
                    w = tileMax
                    h = tileMax / a
                } else {
                    h = tileMax
                    w = tileMax * a
                }
                result.add(OrbitTile(idx, ring, u, v, w, h, RING_DEPTH[ring]))
            }
        }
        return result
    }

    /**
     * 把 n 张缩略图按容量权重 [16, 24, 30] 分摊到 1–3 条轨道：
     * n ≤ 16 只用内圈；17–40 用两条；> 40 用三条。使用最大余数法，保证总和 = n。
     */
    fun ringCounts(n: Int): IntArray {
        val counts = IntArray(RING_COUNT)
        if (n <= 0) return counts
        if (n <= RING_CAPACITY[0]) {
            counts[0] = n
            return counts
        }
        val ringTotal = if (n <= RING_CAPACITY[0] + RING_CAPACITY[1]) 2 else 3
        var capSum = 0
        for (r in 0 until ringTotal) capSum += RING_CAPACITY[r]
        val remainders = FloatArray(ringTotal)
        var assigned = 0
        for (r in 0 until ringTotal) {
            val exact = n.toFloat() * RING_CAPACITY[r] / capSum
            counts[r] = exact.toInt()
            remainders[r] = exact - counts[r]
            assigned += counts[r]
        }
        while (assigned < n) {
            var best = 0
            var bestRem = -1f
            for (r in 0 until ringTotal) {
                if (remainders[r] > bestRem) {
                    bestRem = remainders[r]
                    best = r
                }
            }
            counts[best]++
            remainders[best] = -1f
            assigned++
        }
        // 理论上分摊结果不会超过 n；此循环仅作健壮性兜底（优先从数量最多的轨道减）。
        while (assigned > n) {
            var worst = -1
            var worstCount = 1
            for (r in 0 until ringTotal) {
                if (counts[r] > worstCount) {
                    worstCount = counts[r]
                    worst = r
                }
            }
            if (worst < 0) break
            counts[worst]--
            assigned--
        }
        return counts
    }

    /** Ramanujan 椭圆周长近似 × 圆弧比例。 */
    private fun ellipseArcLength(rx: Float, ry: Float, sweepDeg: Float): Float {
        val h = ((rx - ry) * (rx - ry)) / ((rx + ry) * (rx + ry))
        val perimeter = PI.toFloat() * (rx + ry) * (1f + 3f * h / (10f + sqrt(4f - 3f * h)))
        return perimeter * (sweepDeg / 360f)
    }
}
