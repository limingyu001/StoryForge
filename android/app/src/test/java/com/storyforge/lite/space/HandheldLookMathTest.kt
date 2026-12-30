package com.storyforge.lite.space

import org.junit.Assert.assertEquals
import org.junit.Test

class HandheldLookMathTest {
    private val identity = floatArrayOf(1f, 0f, 0f, 0f, 1f, 0f, 0f, 0f, 1f)

    @Test fun identicalRotationProducesZeroDelta() {
        val v = HandheldLookMath.deltaVector(identity, identity)
        assertEquals(0f, v[0], 1e-5f)
        assertEquals(0f, v[1], 1e-5f)
        assertEquals(0f, v[2], 1e-5f)
    }

    @Test fun leftTurnAroundUpAxisMapsToNegativeYawOffset() {
        // Ry(+0.1)：绕世界 +Y 逆时针（朝左转）
        val cur = OrientationMath.yawRotation(0.1f)
        val v = HandheldLookMath.deltaVector(identity, cur)
        assertEquals(0f, v[0], 1e-4f)
        assertEquals(0.0998f, v[1], 2e-3f)
        assertEquals(0f, v[2], 1e-4f)
        val yp = HandheldLookMath.yawPitchDelta(
            v[0], v[1], v[2],
            0f, 1f, 0f,
            1f, 0f, 0f,
        )
        assertEquals(-0.0998f, yp[0], 2e-3f) // 左转 → 视角右偏航增量为负
        assertEquals(0f, yp[1], 1e-4f)
    }

    @Test fun tiltUpAroundRightAxisMapsToNegativePitchOffset() {
        // 绕相机右轴 +X 正向旋转 0.1：设备抬头
        val cur = floatArrayOf(
            1f, 0f, 0f,
            0f, kotlin.math.cos(0.1f), -kotlin.math.sin(0.1f),
            0f, kotlin.math.sin(0.1f), kotlin.math.cos(0.1f),
        )
        val v = HandheldLookMath.deltaVector(identity, cur)
        assertEquals(0.1f, v[0], 2e-3f)
        val yp = HandheldLookMath.yawPitchDelta(
            v[0], v[1], v[2],
            0f, 1f, 0f,
            1f, 0f, 0f,
        )
        assertEquals(0f, yp[0], 1e-4f)
        assertEquals(-0.1f, yp[1], 2e-3f) // 抬头 → 视角 pitch 负（本工程正 pitch 为向下看）
    }

    @Test fun rollAroundForwardAxisIsIgnoredByYawAndPitchProjection() {
        // 绕世界 +Z（正前方）横滚：偏航/俯仰轴在 XY 平面，投影为 0
        val cur = floatArrayOf(
            kotlin.math.cos(0.15f), -kotlin.math.sin(0.15f), 0f,
            kotlin.math.sin(0.15f), kotlin.math.cos(0.15f), 0f,
            0f, 0f, 1f,
        )
        val v = HandheldLookMath.deltaVector(identity, cur)
        val yp = HandheldLookMath.yawPitchDelta(
            v[0], v[1], v[2],
            0f, 1f, 0f,
            1f, 0f, 0f,
        )
        assertEquals(0f, yp[0], 1e-5f)
        assertEquals(0f, yp[1], 1e-5f)
        assertEquals(0.15f, v[2], 2e-3f)
    }

    @Test fun yawAndPitchProjectOnArbitraryUpAndRightAxes() {
        val yp = HandheldLookMath.yawPitchDelta(
            0f, 0.2f, 0f,
            0f, 0f, 1f,
            1f, 0f, 0f,
        )
        assertEquals(0f, yp[0], 1e-5f)
        assertEquals(0f, yp[1], 1e-5f)
        val yp2 = HandheldLookMath.yawPitchDelta(
            0f, 0.2f, 0f,
            0f, 1f, 0f,
            1f, 0f, 0f,
        )
        assertEquals(-0.2f, yp2[0], 1e-5f)
        val yp3 = HandheldLookMath.yawPitchDelta(
            0f, 0f, 0.2f,
            0f, 0f, 1f,
            1f, 0f, 0f,
        )
        assertEquals(-0.2f, yp3[0], 1e-5f)
        assertEquals(0f, yp3[1], 1e-5f)
    }
}
