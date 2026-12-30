package com.storyforge.lite.space

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.hypot
import kotlin.math.tan

class StereoWarpMathTest {

    private data class Params(val aspect: Float, val tanHalf: Float, val k1: Float, val k2: Float, val chroma: Float)

    private fun params(
        fovYDeg: Float = 75f,
        aspect: Float = (16f / 9f) / 2f,
        distortionScale: Float = 1f
    ): Params = Params(
        aspect = aspect,
        tanHalf = tan(Math.toRadians(fovYDeg.toDouble() / 2.0).toFloat()),
        k1 = 0.25f * distortionScale,
        k2 = 0.10f * distortionScale,
        chroma = 0.0015f * distortionScale
    )

    @Test
    fun defaultOverscan_coversFullDistortionAtCorners() {
        val p = params()
        val overscan = StereoWarpMath.computeOverscan(0f, 0f, p.aspect, p.k1, p.k2, p.chroma)
        // 四角 r=1：overscan 应为 1 + k1 + k2 + chroma。
        assertEquals(1.3515f, overscan, 1e-4f)
        val srcTan = StereoWarpMath.srcTanHalfY(p.tanHalf, 0f, 0f, p.aspect, p.k1, p.k2, p.chroma)
        assertEquals(p.tanHalf * overscan * StereoWarpMath.SOURCE_SAFETY, srcTan, 1e-6f)
        assertTrue(srcTan > p.tanHalf)
    }

    @Test
    fun opticalCenterAlwaysSamplesTextureCenter_forAnyShift() {
        val shifts = floatArrayOf(-0.12f, -0.05f, 0f, 0.05f, 0.12f)
        for (sx in shifts) for (sy in shifts) {
            for (aspect in floatArrayOf(0.6f, 0.75f, 0.8889f, 1.0f, 1.3f)) {
                for (scale in floatArrayOf(0f, 0.5f, 1f, 1.5f)) {
                    val p = params(75f, aspect, scale)
                    val srcTan = StereoWarpMath.srcTanHalfY(p.tanHalf, sx, sy, aspect, p.k1, p.k2, p.chroma)
                    for (channel in 0..2) {
                        val uv = StereoWarpMath.sampleUv(sx, sy, sx, sy, aspect, p.tanHalf, srcTan, p.k1, p.k2, p.chroma, channel)
                        assertEquals(0.5f, uv[0], 2e-5f)
                        assertEquals(0.5f, uv[1], 2e-5f)
                    }
                }
            }
        }
    }

    @Test
    fun allOutputCornersStayInsideSourceTexture_forFullParameterRanges() {
        val shifts = floatArrayOf(-0.12f, 0f, 0.12f)
        val aspects = floatArrayOf(0.6f, 0.75f, 0.8889f, 1.0f, 1.1667f, 1.3f)
        val fovs = floatArrayOf(60f, 75f, 90f, 100f)
        val scales = floatArrayOf(0f, 0.5f, 1f, 1.5f)
        var checked = 0
        for (sx in shifts) for (sy in shifts) for (aspect in aspects) for (fov in fovs) for (scale in scales) {
            val p = params(fov, aspect, scale)
            val srcTan = StereoWarpMath.srcTanHalfY(p.tanHalf, sx, sy, aspect, p.k1, p.k2, p.chroma)
            for (cx in floatArrayOf(-1f, 1f)) for (cy in floatArrayOf(-1f, 1f)) for (channel in 0..2) {
                val uv = StereoWarpMath.sampleUv(cx, cy, sx, sy, aspect, p.tanHalf, srcTan, p.k1, p.k2, p.chroma, channel)
                assertTrue("uv.x=" + uv[0] + " sx=$sx sy=$sy A=$aspect fov=$fov scale=$scale", uv[0] in 0f..1f)
                assertTrue("uv.y=" + uv[1] + " sx=$sx sy=$sy A=$aspect fov=$fov scale=$scale", uv[1] in 0f..1f)
                checked++
            }
        }
        assertTrue("too few samples", checked > 1000)
    }

    @Test
    fun zeroDistortion_shiftZero_isNearLinearPassthrough() {
        val aspect = 16f / 18f
        val tanHalf = tan(Math.toRadians(37.5).toFloat())
        val srcTan = StereoWarpMath.srcTanHalfY(tanHalf, 0f, 0f, aspect, 0f, 0f, 0f)
        val c = StereoWarpMath.sampleUv(0f, 0f, 0f, 0f, aspect, tanHalf, srcTan, 0f, 0f, 0f, 1)
        assertEquals(0.5f, c[0], 1e-5f)
        assertEquals(0.5f, c[1], 1e-5f)
        val corner = StereoWarpMath.sampleUv(1f, 1f, 0f, 0f, aspect, tanHalf, srcTan, 0f, 0f, 0f, 1)
        val expected = 0.5f + 0.5f / StereoWarpMath.SOURCE_SAFETY
        assertEquals(expected, corner[0], 1e-5f)
        assertEquals(expected, corner[1], 1e-5f)
        val edge = StereoWarpMath.sampleUv(0f, 0.5f, 0f, 0f, aspect, tanHalf, srcTan, 0f, 0f, 0f, 1)
        assertEquals(0.5f + 0.25f / StereoWarpMath.SOURCE_SAFETY, edge[1], 1e-5f)
    }

    @Test
    fun distortionCompressesMoreSceneTowardEdges_butKeepsScreenFov() {
        val p = params(75f, 16f / 18f, 1f)
        val srcTan = StereoWarpMath.srcTanHalfY(p.tanHalf, 0f, 0f, p.aspect, p.k1, p.k2, p.chroma)
        val centerUv = StereoWarpMath.sampleUv(0f, 0f, 0f, 0f, p.aspect, p.tanHalf, srcTan, p.k1, p.k2, p.chroma, 1)
        val midUv = StereoWarpMath.sampleUv(0f, 0.5f, 0f, 0f, p.aspect, p.tanHalf, srcTan, p.k1, p.k2, p.chroma, 1)
        val edgeUv = StereoWarpMath.sampleUv(0f, 1f, 0f, 0f, p.aspect, p.tanHalf, srcTan, p.k1, p.k2, p.chroma, 1)
        val centerTan = (centerUv[1] * 2f - 1f) * srcTan
        val midTan = (midUv[1] * 2f - 1f) * srcTan
        val edgeTan = (edgeUv[1] * 2f - 1f) * srcTan
        // 中心采样光轴方向（正切 0）。
        assertEquals(0f, centerTan, 1e-5f)
        // 屏幕边缘采样到的场景正切大于线性视场，且小于源纹理半视场。
        assertTrue(edgeTan > p.tanHalf)
        assertTrue(edgeTan < srcTan)
        // 中心到中点、中点再到边缘的采样角增量递增（桶形预畸变）。
        val deltaMid = midTan - centerTan
        val deltaEdge = edgeTan - midTan
        assertTrue("expected edge delta > mid delta", deltaEdge > deltaMid * 1.05f)
    }

    @Test
    fun chromaSeparatesRedGreenBlueRadially() {
        val p = params(75f, 16f / 18f, 1f)
        val srcTan = StereoWarpMath.srcTanHalfY(p.tanHalf, 0f, 0f, p.aspect, p.k1, p.k2, p.chroma)
        val r = StereoWarpMath.sampleUv(0.6f, 0.7f, 0f, 0f, p.aspect, p.tanHalf, srcTan, p.k1, p.k2, p.chroma, StereoWarpMath.CHANNEL_RED)
        val g = StereoWarpMath.sampleUv(0.6f, 0.7f, 0f, 0f, p.aspect, p.tanHalf, srcTan, p.k1, p.k2, p.chroma, StereoWarpMath.CHANNEL_GREEN)
        val b = StereoWarpMath.sampleUv(0.6f, 0.7f, 0f, 0f, p.aspect, p.tanHalf, srcTan, p.k1, p.k2, p.chroma, StereoWarpMath.CHANNEL_BLUE)
        val radR = hypot(r[0] - 0.5f, r[1] - 0.5f)
        val radG = hypot(g[0] - 0.5f, g[1] - 0.5f)
        val radB = hypot(b[0] - 0.5f, b[1] - 0.5f)
        assertTrue(radR > radG)
        assertTrue(radG > radB)
        assertTrue(radG - radB < 0.01f)
        // 零色差时三通道完全一致。
        val z = params(75f, 16f / 18f, 0f)
        val zSrc = StereoWarpMath.srcTanHalfY(z.tanHalf, 0f, 0f, z.aspect, 0f, 0f, 0f)
        val zr = StereoWarpMath.sampleUv(0.6f, 0.7f, 0f, 0f, z.aspect, z.tanHalf, zSrc, 0f, 0f, 0f, 0)
        val zg = StereoWarpMath.sampleUv(0.6f, 0.7f, 0f, 0f, z.aspect, z.tanHalf, zSrc, 0f, 0f, 0f, 1)
        assertEquals(zg[0], zr[0], 1e-6f)
        assertEquals(zg[1], zr[1], 1e-6f)
    }

    @Test
    fun overscanGrowsWithShiftMagnitude_andNeverBelowOne() {
        val aspect = 16f / 18f
        val base = StereoWarpMath.computeOverscan(0f, 0f, aspect, 0.25f, 0.10f, 0.0015f)
        val shiftedX = StereoWarpMath.computeOverscan(0.12f, 0f, aspect, 0.25f, 0.10f, 0.0015f)
        val shiftedXY = StereoWarpMath.computeOverscan(0.12f, 0.12f, aspect, 0.25f, 0.10f, 0.0015f)
        assertTrue(shiftedX > base)
        assertTrue(shiftedXY > shiftedX)
        // 无畸变无平移时 overscan 恰为 1（之后只乘固定 SOURCE_SAFETY）。
        val zero = StereoWarpMath.computeOverscan(0f, 0f, aspect, 0f, 0f, 0f)
        assertEquals(1f, zero, 1e-6f)
        // 直视边缘 shift=0，任何畸变下都不应小于 1。
        val minVal = StereoWarpMath.computeOverscan(0f, 0f, 1.3f, 0f, 0f, 0f)
        assertTrue(minVal >= 1f - 1e-6f)
    }

    @Test
    fun textureMappingIsSymmetricInX() {
        val p = params(75f, 16f / 18f, 1f)
        val srcTan = StereoWarpMath.srcTanHalfY(p.tanHalf, 0f, 0f, p.aspect, p.k1, p.k2, p.chroma)
        val right = StereoWarpMath.sampleUv(0.8f, 0.4f, 0f, 0f, p.aspect, p.tanHalf, srcTan, p.k1, p.k2, p.chroma, 1)
        val left = StereoWarpMath.sampleUv(-0.8f, 0.4f, 0f, 0f, p.aspect, p.tanHalf, srcTan, p.k1, p.k2, p.chroma, 1)
        assertEquals(1f - right[0], left[0], 1e-5f)
        assertEquals(right[1], left[1], 1e-6f)
    }

    @Test
    fun eyeTargetSize_compensatesOverscanAndCapsAt2048() {
        // 3200×1440 屏幕：单眼 1600×1440，默认标定 overscan≈1.354 → 期望渲染约 2167×1950，被上限 2048 等比截到 2048×1843
        val aspect = 1600f / 1440f
        val over = maxOf(
            StereoWarpMath.computeOverscan(0f, 0f, aspect, 0.25f, 0.10f, 0.0015f),
            StereoWarpMath.computeOverscan(0f, 0f, aspect, 0.25f, 0.10f, 0.0015f)
        ) * StereoWarpMath.SOURCE_SAFETY
        assertTrue("default overscan ~1.354 but was " + over, over > 1.34f && over < 1.37f)
        val hi = StereoWarpMath.eyeTargetSize(1600, 1440, over, 2048f)
        assertEquals(2048, hi[0])
        assertEquals(1843, hi[1])
        // 中心有效像素 / 输出像素 = (texW/halfW) / overscan：应从旧版 1280 上限的约 0.59 提升到约 0.945
        val centerRatio = (hi[0] / 1600f) / over
        assertTrue("center sampling ratio should be near 1:1, was " + centerRatio, centerRatio > 0.92f && centerRatio < 0.98f)
        assertTrue(kotlin.math.max(hi[0], hi[1]) <= 2048)

        // 旧版上限 1280 时中心采样率明显偏低（说明清晰度问题来源）
        val old = StereoWarpMath.eyeTargetSize(1600, 1440, over, 1280f)
        val oldCenter = (old[0] / 1600f) / over
        assertTrue("old center ratio " + oldCenter, oldCenter < 0.61f)

        // 1920×1080 屏幕：单眼 960×1080，未触及 2048 上限，按 overscan 等比放大
        val fhd = StereoWarpMath.eyeTargetSize(960, 1080, over, 2048f)
        assertEquals(Math.round(960 * over).toInt(), fhd[0])
        assertEquals(Math.round(1080 * over).toInt(), fhd[1])
        assertTrue(fhd[0] > 960 && fhd[1] > 1080)

        // 异常/边界输入
        val low = StereoWarpMath.eyeTargetSize(1600, 1440, 0.5f, 2048f) // overscan 被钳到 1
        assertEquals(1600, low[0])
        assertEquals(1440, low[1])
        val huge = StereoWarpMath.eyeTargetSize(1600, 1440, 9f, 2048f) // overscan 被钳到 2 → 3200×2880 → 2048×1843
        assertEquals(2048, huge[0])
        val nan = StereoWarpMath.eyeTargetSize(1600, 1440, Float.NaN, 2048f)
        assertEquals(1600, nan[0])
        assertEquals(1440, nan[1])
        val tiny = StereoWarpMath.eyeTargetSize(0, -5, 1.3f, 2048f)
        assertTrue(tiny[0] >= 1 && tiny[1] >= 1)
    }
}
