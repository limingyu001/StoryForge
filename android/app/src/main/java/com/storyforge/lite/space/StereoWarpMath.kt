package com.storyforge.lite.space

import kotlin.math.abs
import kotlin.math.max
import kotlin.math.roundToInt
import kotlin.math.sqrt

/**
 * 桶形畸变预校正的纯数学部分，与 DISTORTION_FS 保持一致，便于 JVM 单测验证：
 * - 输出 NDC -> 偏移后的光学中心坐标 q = s - shift；
 * - 径向缩放 base(r) = 1 + k1 r^2 + k2 r^4（红/蓝通道再叠加 ±chroma r^2 做色差预校正）；
 * - 采样离屏纹理的 UV = 0.5 + p * factor * tanHalfScreenY / (2 * A * srcTanHalfY, 2 * srcTanHalfY)，
 *   其中 p = (q.x * A, q.y)，A 为单眼视口宽高比。
 *
 * 离屏源纹理使用比屏幕视场更宽（乘 overscan）的投影，保证畸变采样不会在边缘越界。
 */
object StereoWarpMath {
    /** 额外保险系数，避免浮点舍入让纹理最外圈坐标略微越界。 */
    const val SOURCE_SAFETY = 1.002f

    const val CHANNEL_RED = 0
    const val CHANNEL_GREEN = 1
    const val CHANNEL_BLUE = 2

    private val CORNERS = floatArrayOf(-1f, -1f, 1f, -1f, -1f, 1f, 1f, 1f)

    /**
     * 覆盖整个（可能经过 shift 平移的）输出视口四角所需的源纹理视场 / 屏幕视场 比值。
     * 最大值一定出现在矩形四角，因为因子随半径单调增加。
     */
    fun computeOverscan(shiftX: Float, shiftY: Float, aspect: Float, k1: Float, k2: Float, chroma: Float): Float {
        val rCorner = sqrt(aspect * aspect + 1f)
        var overscan = 1f
        for (i in 0 until 4) {
            val qx = CORNERS[i * 2] - shiftX
            val qy = CORNERS[i * 2 + 1] - shiftY
            val px = qx * aspect
            val py = qy
            val r = sqrt(px * px + py * py) / rCorner
            val r2 = r * r
            val factor = 1f + k1 * r2 + k2 * r2 * r2 + chroma * r2
            val need = max(abs(py), abs(px) / aspect) * factor
            if (need > overscan) overscan = need
        }
        return overscan
    }

    /**
     * 计算单眼离屏纹理的目标像素尺寸：先按 overscan 放大到能覆盖畸变采样（让屏幕中心接近 1:1 采样），
     * 再限制最大边不超过 [maxEyeDim]（等比例缩小）。overscan 非法时按 1 处理并钳制在 [1, 2]。
     * @return IntArray(width, height)，均不小于 1
     */
    fun eyeTargetSize(halfWidth: Int, height: Int, overscan: Float, maxEyeDim: Float = 2048f): IntArray {
        val hw = max(1, halfWidth)
        val hh = max(1, height)
        val os = if (overscan.isFinite()) overscan.coerceIn(1f, 2f) else 1f
        val desiredW = hw * os
        val desiredH = hh * os
        val largest = max(desiredW, desiredH)
        val cap = if (maxEyeDim > 1f && largest > maxEyeDim) maxEyeDim / largest else 1f
        return intArrayOf(
            max(1, (desiredW * cap).roundToInt()),
            max(1, (desiredH * cap).roundToInt())
        )
    }

    /** 离屏源投影的垂直半视场正切：srcTanHalfY = tanHalfScreenY * overscan * SOURCE_SAFETY。 */
    fun srcTanHalfY(
        tanHalfScreenY: Float,
        shiftX: Float,
        shiftY: Float,
        aspect: Float,
        k1: Float,
        k2: Float,
        chroma: Float
    ): Float = tanHalfScreenY * computeOverscan(shiftX, shiftY, aspect, k1, k2, chroma) * SOURCE_SAFETY

    /**
     * 与畸变片元着色器相同的 UV 映射，供单测检查边界/连续/色差通道。
     * channel: 0=红，1=绿，2=蓝。
     */
    fun sampleUv(
        ndcX: Float,
        ndcY: Float,
        shiftX: Float,
        shiftY: Float,
        aspect: Float,
        tanHalfScreenY: Float,
        srcTanHalfY: Float,
        k1: Float,
        k2: Float,
        chroma: Float,
        channel: Int
    ): FloatArray {
        val qx = ndcX - shiftX
        val qy = ndcY - shiftY
        val px = qx * aspect
        val py = qy
        val rCorner = sqrt(aspect * aspect + 1f)
        val r = sqrt(px * px + py * py) / rCorner
        val r2 = r * r
        var factor = 1f + k1 * r2 + k2 * r2 * r2
        val c = chroma * r2
        factor += when (channel) {
            CHANNEL_RED -> c
            CHANNEL_BLUE -> -c
            else -> 0f
        }
        val uvX = 0.5f + (px * factor * tanHalfScreenY) / (2f * aspect * srcTanHalfY)
        val uvY = 0.5f + (py * factor * tanHalfScreenY) / (2f * srcTanHalfY)
        return floatArrayOf(uvX, uvY)
    }
}
