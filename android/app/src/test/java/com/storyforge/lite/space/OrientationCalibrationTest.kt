package com.storyforge.lite.space

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.sin

/** 新增的完整姿态校准数学测试。 */
class OrientationCalibrationTest {

    private val eps = 1e-4f

    private fun assertVec(expected: Vec3, actual: Vec3, msg: String = "", tol: Float = eps) {
        assertEquals(msg + " x", expected.x, actual.x, tol)
        assertEquals(msg + " y", expected.y, actual.y, tol)
        assertEquals(msg + " z", expected.z, actual.z, tol)
    }

    private fun assertMatEquals(expected: FloatArray, actual: FloatArray, tol: Float = eps) {
        for (i in 0 until 9) assertEquals("index $i", expected[i], actual[i], tol)
    }

    private fun assertOrthonormal(m: FloatArray, tol: Float = eps) {
        for (r in 0 until 3) {
            val v = Vec3(m[r * 3], m[r * 3 + 1], m[r * 3 + 2])
            assertEquals("row $r length", 1f, v.length(), tol)
            for (c in r + 1 until 3) {
                val w = Vec3(m[c * 3], m[c * 3 + 1], m[c * 3 + 2])
                assertEquals("row $r dot $c", 0f, v dot w, tol)
            }
        }
        val det = m[0] * (m[4] * m[8] - m[5] * m[7]) -
            m[1] * (m[3] * m[8] - m[5] * m[6]) +
            m[2] * (m[3] * m[7] - m[4] * m[6])
        assertEquals("det", 1f, det, tol)
    }

    /** 从 3x3 行主序 world→camera 矩阵提取相机在虚拟世界的基向量。 */
    private fun cameraBasis(view: FloatArray): Triple<Vec3, Vec3, Vec3> {
        val right = Vec3(view[0], view[1], view[2]).normalized()
        val up = Vec3(view[3], view[4], view[5]).normalized()
        val forward = Vec3(-view[6], -view[7], -view[8]).normalized()
        return Triple(forward, right, up)
    }

    @Test
    fun facingView_wall0IsIdentity_andAllDirectionsAreLevelAndOrthonormal() {
        val identity = OrientationMath.facingView(Vec3(0f, 0f, -1f))
        assertMatEquals(floatArrayOf(1f, 0f, 0f, 0f, 1f, 0f, 0f, 0f, 1f), identity)

        val dirs = listOf(
            Vec3(1f, 0f, 0f), Vec3(0f, 0f, 1f), Vec3(-1f, 0f, 0f),
            Vec3(-1f, 0.7f, -2.5f), Vec3(1f, 0.7f, -2.5f), Vec3(2.5f, 0.7f, 1f),
            Vec3(-2.5f, 0.7f, 1f), Vec3(0f, 0.7f, 2.5f)
        )
        for (d in dirs) {
            val v = OrientationMath.facingView(d)
            assertOrthonormal(v)
            val (f, r, u) = cameraBasis(v)
            assertVec(d.normalized(), f, "forward for $d")
            // 相机 right 必须水平（无横滚），up 的 world-up 分量为正。
            assertEquals("right.y for $d", 0f, r.y, 1e-4f)
            assertTrue("up.y for $d = " + u.y, u.y > 0f)
            // right × up = back = -forward
            assertVec((-f).normalized(), (r cross u).normalized(), "back for $d")
        }
        // 垂直方向退化时也不产生 NaN / 仍正交。
        val up = OrientationMath.facingView(Vec3(0f, 1f, 0f))
        assertOrthonormal(up)
    }

    @Test
    fun fullPoseCalibration_captureInstantMatchesDesiredVirtualView() {
        val quats = listOf(
            floatArrayOf(0f, 0f, 0f, 1f),
            floatArrayOf(0.2f, -0.3f, 0.1f, 0.9f),
            floatArrayOf(-0.4f, 0.1f, 0.35f, 0.8f),
            floatArrayOf(0.1f, 0.5f, -0.2f, 0.7f)
        )
        val desiredDirs = listOf(
            Vec3(0f, 0f, -1f), Vec3(1f, 0f, 0f), Vec3(0f, 0f, 1f), Vec3(-1f, 0f, 0f),
            Vec3(-1f, 0.7f, -2.5f), Vec3(2.5f, 0.7f, 1f)
        )
        for (q in quats) {
            val w = OrientationMath.deviceToWorldFromQuaternion(q[0], q[1], q[2], q[3])
            assertOrthonormal(w)
            for (d in desiredDirs) {
                val desired = OrientationMath.facingView(d)
                val offset = OrientationMath.calibrationOffset(w, desired)
                val view = OrientationMath.calibratedView(w, offset)
                assertMatEquals(desired, view)
                assertOrthonormal(view)
            }
        }
    }

    @Test
    fun fullPoseCalibration_relativeHeadTurnTracksCorrectlyInVirtualWorld() {
        val w1 = OrientationMath.deviceToWorldFromQuaternion(0.2f, -0.3f, 0.1f, 0.9f)
        val theta = 0.4f
        // 相机在自身坐标系里向左转 theta：W2 = W1 * Ry(theta)。
        val w2 = OrientationMath.multiply3(w1, OrientationMath.yawRotation(theta))

        // 情况 1：校准到 0 号墙正面（V_des = I）。
        val offset0 = OrientationMath.calibrationOffset(w1, OrientationMath.facingView(Vec3(0f, 0f, -1f)))
        val view0 = OrientationMath.calibratedView(w2, offset0)
        val (f0, _, u0) = cameraBasis(view0)
        // 向左转 → 虚拟前向从 -Z 转向 -X；屏幕上方仍为世界 +Y。
        assertVec(Vec3(-sin(theta), 0f, -cos(theta)), f0, "left turn forward", 2e-4f)
        assertVec(Vec3(0f, 1f, 0f), u0, "left turn up", 2e-4f)

        // 情况 2：校准到 1 号墙中心（+X），同样相对左转应朝 +X 向左偏（转向 -Z 方向）。
        val offset1 = OrientationMath.calibrationOffset(w1, OrientationMath.facingView(Vec3(1f, 0f, 0f)))
        val view1 = OrientationMath.calibratedView(w2, offset1)
        val (f1, _, u1) = cameraBasis(view1)
        assertVec(Vec3(cos(theta), 0f, -sin(theta)), f1, "wall1 turn forward", 2e-4f)
        assertVec(Vec3(0f, 1f, 0f), u1, "wall1 turn up", 2e-4f)
    }

    @Test
    fun worldUpInDisplay_distinguishesUprightLandscapeFromSidewaysAndFlat() {
        // 标准横屏朝前：屏幕上方 = 世界正上方。
        val upright = OrientationMath.facingView(Vec3(0f, 0f, -1f))
        val up1 = OrientationMath.worldUpInDisplay(upright)
        assertEquals(0f, up1[0], eps)
        assertEquals(1f, up1[1], eps)
        assertEquals(0f, up1[2], eps)

        // 竖着拿手机但内容是强制横屏（类似调试截图的情况）：世界上方落在屏幕左侧。
        val sideways = floatArrayOf(0f, 1f, 0f, -1f, 0f, 0f, 0f, 0f, 1f)
        val up2 = OrientationMath.worldUpInDisplay(sideways)
        assertEquals(-1f, up2[0], eps)
        assertEquals(0f, up2[1], eps)
        assertEquals(0f, up2[2], eps)

        // 手机平放屏幕朝上：世界上方落在相机 back 轴，y 分量为 0。
        val flat = floatArrayOf(1f, 0f, 0f, 0f, 0f, 1f, 0f, -1f, 0f)
        val up3 = OrientationMath.worldUpInDisplay(flat)
        assertEquals(0f, up3[0], eps)
        assertEquals(0f, up3[1], eps)
        assertEquals(1f, up3[2], eps)

        // 左右横滚 30° 但仍属“屏幕上方朝上”：y 分量仍 > 0.65。
        val a = Math.toRadians(30.0).toFloat()
        val roll = floatArrayOf(cos(a), -sin(a), 0f, sin(a), cos(a), 0f, 0f, 0f, 1f)
        val up4 = OrientationMath.worldUpInDisplay(roll)
        assertEquals(cos(a), up4[1], 1e-4f)
        assertTrue(up4[1] > 0.65f)
    }

    @Test
    fun nearestCardinalWallDirection_picksExpectedWallAndFallsBackToWall0() {
        assertVec(Vec3(0f, 0f, -1f), OrientationMath.nearestCardinalWallDirection(Vec3(0f, 0f, -1f)))
        assertVec(Vec3(0f, 0f, -1f), OrientationMath.nearestCardinalWallDirection(Vec3(0.2f, 0.3f, -1f)))
        assertVec(Vec3(1f, 0f, 0f), OrientationMath.nearestCardinalWallDirection(Vec3(1f, 0f, 0.3f)))
        assertVec(Vec3(0f, 0f, 1f), OrientationMath.nearestCardinalWallDirection(Vec3(0.2f, -0.5f, 1f)))
        assertVec(Vec3(-1f, 0f, 0f), OrientationMath.nearestCardinalWallDirection(Vec3(-1f, 0f, 0.4f)))
        // 近垂直朝上/朝下：水平投影过小 → 0 号墙。
        assertVec(Vec3(0f, 0f, -1f), OrientationMath.nearestCardinalWallDirection(Vec3(0f, 1f, 0f)))
        assertVec(Vec3(0f, 0f, -1f), OrientationMath.nearestCardinalWallDirection(Vec3(0.0002f, -1f, -0.0001f)))
        // 精确 45° 边界：按 0→1→2→3 顺序先命中 1 号墙，结果稳定。
        val diag = Vec3(1f, 0f, 1f).normalized()
        assertVec(Vec3(1f, 0f, 0f), OrientationMath.nearestCardinalWallDirection(diag))
    }

    @Test
    fun rawCameraToWorld_andYawOnlyView_matchLegacyViewRotation() {
        val q = floatArrayOf(0.15f, -0.35f, 0.25f, 0.88f)
        val r = OrientationMath.deviceToWorldFromQuaternion(q[0], q[1], q[2], q[3])
        for (rotation in 0..3) {
            val w = OrientationMath.rawCameraToWorld(r, rotation)
            assertOrthonormal(w)
            val legacy = OrientationMath.viewRotation(r, rotation, 0.7f)
            val viaW = OrientationMath.yawOnlyView(w, 0.7f)
            for (i in 0 until 9) assertEquals("rot=$rotation i=$i", legacy[i], viaW[i], 1e-4f)
            // 字面量数组不能与输出别名，这里验证默认世界矩阵结果一致。
            assertTrue(abs(w[0]) <= 1.0001f)
        }
    }
}
