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
 * 注视选中照片后的“全息展台”布局（纯 Kotlin，可 JVM 单测）：
 * - 英雄照片居中放大（最大 0.94m × 0.64m）；
 * - 其余照片缩小后按 1–3 条椭圆轨道环绕在英雄照片周围；
 *   内圈只铺在左侧 260° 圆弧（v1.2 为右侧展台空间面板预留，保留以错开内外圈起始角），外两圈 360° 并交错起始角；
 * - 全息信息显示为左右两块镜像的头锁定 HUD（[HOLO_LOCK_LEFT_U] / [HOLO_LOCK_RIGHT_U]），
 *   固定在视角两侧、始终面向观察者、无透视倾斜：左栏显示档案标题与示例文本，右栏显示分辨率/画幅/序号，
 *   单块面板比旧单栏更宽且每栏内容更少，可以用更大字号排布；
 * - 返回按钮位于下方（v = -0.62m）。
 *
 * 展台平面放在触发时视线前 [STAGE_DISTANCE] 米，并整体上移 [HERO_CENTER_UP]，
 * 因此英雄照片中心 = forward * STAGE_DISTANCE + up * HERO_CENTER_UP。
 * 进入/退出展台时，每张照片从墙面矩形位置平滑插值到展台目标（英雄居中、其余入轨），
 * 使用 [morphProgress] 与 [orbitDelay] 实现错峰自然过渡。
 */
object FocusLayout {
    const val STAGE_DISTANCE = 1.74f
    const val HERO_CENTER_UP = 0.02f
    const val HERO_MAX_WIDTH = 0.94f
    const val HERO_MAX_HEIGHT = 0.64f

    // v1.2 展台空间内单块面板的历史位置/尺寸：保留用于环绕轨道避让与角度校验，实际渲染已改用下方左右头锁定 HUD。
    const val HOLO_CENTER_U = 0.78f
    const val HOLO_CENTER_V = 0.0f
    const val HOLO_WIDTH = 0.48f
    const val HOLO_HEIGHT = 0.63f

    // 全息 UI 层为左右两块镜像的头锁定 HUD：位于视角前方 HOLO_LOCK_DISTANCE 米，始终平行于视平面（面向观察者、无透视倾斜）。
    // 单块视尺寸 0.450m × 0.5625m（设计坐标 640×800，宽高比 0.8），右栏中心 +HOLO_LOCK_U、左栏中心 -HOLO_LOCK_U：
    // 内缘距中心 0.45m（约 16.7°，在英雄照片左右缘之外并留约 1.7° 间距），外缘距中心 0.90m（约 31.0°）。
    // 相比旧单栏（0.414m × 0.544m）单块更宽，且两栏总显示面积约为旧单栏的 2.25 倍，字号可整体放大一倍左右。
    const val HOLO_LOCK_DISTANCE = 1.50f
    const val HOLO_LOCK_U = 0.675f
    const val HOLO_LOCK_V = 0.017f
    const val HOLO_LOCK_HALF_W = 0.225f
    const val HOLO_LOCK_HALF_H = 0.28125f
    const val HOLO_LOCK_LEFT_U = -HOLO_LOCK_U
    const val HOLO_LOCK_RIGHT_U = HOLO_LOCK_U

    // 展台进出场形变动画：英雄照片立即出发，其余照片按确定性小延迟错峰飞向/飞离环绕轨道。
    const val MORPH_HERO_DELAY = 0f

    const val BACK_CENTER_V = -0.62f
    const val BACK_BUTTON_WIDTH = 0.52f
    const val BACK_BUTTON_HEIGHT = 0.14f
    /** 舞台下方按钮牌：返回素材墙与播放/暂停左右并排。 */
    const val BACK_BUTTON_CENTER_U = -0.28f
    const val PLAY_BUTTON_CENTER_U = 0.28f
    const val PLAY_BUTTON_WIDTH = 0.48f
    const val PLAY_BUTTON_HEIGHT = 0.14f

    /** 三条环绕轨道：半长轴 rx、半短轴 ry、向墙内偏移 depth、容量与单张缩略图长边上限。 */
    val RING_RX = floatArrayOf(0.66f, 0.90f, 1.13f)
    val RING_RY = floatArrayOf(0.42f, 0.58f, 0.73f)
    val RING_DEPTH = floatArrayOf(0.020f, 0.034f, 0.048f)
    val RING_CAPACITY = intArrayOf(16, 24, 30)
    val RING_MAX_TILE = floatArrayOf(0.24f, 0.19f, 0.16f)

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

    /** 英雄照片按宽高比等比适配到最大 0.94m × 0.64m，返回 [width, height]。 */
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
        val n = others.size
        if (n == 0) return emptyList()

        val counts = ringCounts(n)
        val result = ArrayList<OrbitTile>(n)
        var cursor = 0
        for (ring in 0 until RING_COUNT) {
            val count = counts[ring]
            if (count <= 0) continue
            val sweep = if (ring == 0) INNER_ARC_SWEEP_DEG else 360f
            val arcLen = ellipseArcLength(RING_RX[ring], RING_RY[ring], sweep)
            val spacing = arcLen / count
            val tileMax = max(MIN_TILE, min(RING_MAX_TILE[ring], spacing * TILE_FILL))
            val startAngle = if (ring == 0) INNER_ARC_START_DEG else -90f + ring * 17f
            for (k in 0 until count) {
                val idx = others[cursor++]
                val angleDeg = startAngle + sweep * (k + 0.5f) / count
                val rad = Math.toRadians(angleDeg.toDouble())
                val u = RING_RX[ring] * cos(rad).toFloat()
                val v = RING_RY[ring] * sin(rad).toFloat()
                val a = WallLayout.sanitizeAspect(aspects[idx])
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
     * 同项目其他素材的环绕布局：只把 [peers] 中列出的全局下标放入轨道，
     * 每张缩略图按全局下标确定宽高比；输出与 [orbitTiles] 同规则（内圈 260° 弧、外两圈 360°）。
     */
    fun peerOrbitTiles(aspects: List<Float>, peers: List<Int>): List<OrbitTile> {
        val n = peers.size
        if (n == 0) return emptyList()
        val counts = ringCounts(n)
        val result = ArrayList<OrbitTile>(n)
        var cursor = 0
        for (ring in 0 until RING_COUNT) {
            val count = counts[ring]
            if (count <= 0) continue
            val sweep = if (ring == 0) INNER_ARC_SWEEP_DEG else 360f
            val arcLen = ellipseArcLength(RING_RX[ring], RING_RY[ring], sweep)
            val spacing = arcLen / count
            val tileMax = max(MIN_TILE, min(RING_MAX_TILE[ring], spacing * TILE_FILL))
            val startAngle = if (ring == 0) INNER_ARC_START_DEG else -90f + ring * 17f
            for (k in 0 until count) {
                val idx = peers[cursor++]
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
