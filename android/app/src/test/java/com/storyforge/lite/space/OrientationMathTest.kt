package com.storyforge.lite.space

import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.sin
import kotlin.math.sqrt
import org.junit.Assert.assertEquals
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test

class OrientationMathTest {
    private val eps = 1e-4f

    private val identity = floatArrayOf(1f, 0f, 0f, 0f, 1f, 0f, 0f, 0f, 1f)
    private val d0 = floatArrayOf(1f, 0f, 0f, 0f, 1f, 0f, 0f, 0f, 1f)
    private val d90 = floatArrayOf(0f, 1f, 0f, -1f, 0f, 0f, 0f, 0f, 1f)
    private val d180 = floatArrayOf(-1f, 0f, 0f, 0f, -1f, 0f, 0f, 0f, 1f)
    private val d270 = floatArrayOf(0f, -1f, 0f, 1f, 0f, 0f, 0f, 0f, 1f)

    private fun assertMatrixEquals(expected: FloatArray, actual: FloatArray, msg: String = "", tolerance: Float = eps) {
        assertEquals(msg + " expected size", 9, expected.size)
        assertEquals(msg + " actual size", 9, actual.size)
        for (i in 0 until 9) {
            assertEquals(msg + " matrix[" + i + "]", expected[i], actual[i], tolerance)
        }
    }

    private fun assertVec(expected: Vec3, actual: Vec3, msg: String = "", tolerance: Float = eps) {
        assertEquals(msg + " x", expected.x, actual.x, tolerance)
        assertEquals(msg + " y", expected.y, actual.y, tolerance)
        assertEquals(msg + " z", expected.z, actual.z, tolerance)
    }

    private fun mulRef(a: FloatArray, b: FloatArray): FloatArray = FloatArray(9) { k ->
        val r = k / 3
        val c = k % 3
        a[r * 3] * b[c] + a[r * 3 + 1] * b[3 + c] + a[r * 3 + 2] * b[6 + c]
    }

    private fun transposeRef(a: FloatArray): FloatArray = FloatArray(9) { k ->
        val r = k / 3
        val c = k % 3
        a[c * 3 + r]
    }

    private fun matVec(m: FloatArray, x: Float, y: Float, z: Float): Vec3 = Vec3(
        m[0] * x + m[1] * y + m[2] * z,
        m[3] * x + m[4] * y + m[5] * z,
        m[6] * x + m[7] * y + m[8] * z
    )

    private fun det3(m: FloatArray): Float =
        m[0] * (m[4] * m[8] - m[5] * m[7]) -
            m[1] * (m[3] * m[8] - m[5] * m[6]) +
            m[2] * (m[3] * m[7] - m[4] * m[6])

    private fun ryRef(yaw: Float): FloatArray {
        val c = cos(yaw)
        val s = sin(yaw)
        return floatArrayOf(
            c, 0f, s,
            0f, 1f, 0f,
            -s, 0f, c
        )
    }

    private fun horizontalLength(v: Vec3): Float = sqrt(v.x * v.x + v.z * v.z)

    private fun assertOrthonormalRightHanded(m: FloatArray, msg: String = "") {
        assertMatrixEquals(identity, mulRef(m, transposeRef(m)), msg + " M*M^T", eps)
        assertMatrixEquals(identity, mulRef(transposeRef(m), m), msg + " M^T*M", eps)
        assertEquals(msg + " det", 1f, det3(m), eps)
    }

    @Test
    fun displayToDevice_fixedTable_andIllegalRotationAsZero() {
        assertMatrixEquals(d0, OrientationMath.displayToDevice(0), "rot0", 0f)
        assertMatrixEquals(d90, OrientationMath.displayToDevice(1), "rot1", 0f)
        assertMatrixEquals(d180, OrientationMath.displayToDevice(2), "rot2", 0f)
        assertMatrixEquals(d270, OrientationMath.displayToDevice(3), "rot3", 0f)
        assertMatrixEquals(d0, OrientationMath.displayToDevice(-1), "rot-1", 0f)
        assertMatrixEquals(d0, OrientationMath.displayToDevice(4), "rot4", 0f)
        assertMatrixEquals(d0, OrientationMath.displayToDevice(99), "rot99", 0f)

        // ROTATION_90: display right = -device Y, display up = +device X
        val d1 = OrientationMath.displayToDevice(1)
        assertVec(Vec3(0f, -1f, 0f), matVec(d1, 1f, 0f, 0f), "D90 display right", 0f)
        assertVec(Vec3(1f, 0f, 0f), matVec(d1, 0f, 1f, 0f), "D90 display up", 0f)
        assertVec(Vec3(0f, 0f, 1f), matVec(d1, 0f, 0f, 1f), "D90 display z", 0f)

        // 四个表项均为右手正交旋转
        for (rot in 0..3) {
            assertOrthonormalRightHanded(OrientationMath.displayToDevice(rot), "D" + rot)
        }

        // 返回副本：修改结果不影响后续调用
        val mutated = OrientationMath.displayToDevice(1)
        mutated[0] = 42f
        mutated[1] = -7f
        assertMatrixEquals(d90, OrientationMath.displayToDevice(1), "D90 fresh copy", 0f)
    }

    @Test
    fun physicalExample_rotation90_facingWall0() {
        val h = sqrt(0.5f)
        // ROTATION_90 横屏面向 0 号墙：device→world R = 绕 Z +90° = [[0,-1,0],[1,0,0],[0,0,1]]
        val r = OrientationMath.deviceToWorldFromQuaternion(0f, 0f, h, h)
        val expectedR = floatArrayOf(0f, -1f, 0f, 1f, 0f, 0f, 0f, 0f, 1f)
        assertMatrixEquals(expectedR, r, "R physical", 1e-5f)

        assertMatrixEquals(d90, OrientationMath.displayToDevice(1), "D(1)", 0f)

        // rawForward = W*(0,0,-1) ≈ (0,0,-1)
        val raw = OrientationMath.rawForward(r, 1)
        assertVec(Vec3(0f, 0f, -1f), raw, "rawForward", eps)
        assertVec(
            matVec(mulRef(r, OrientationMath.displayToDevice(1)), 0f, 0f, -1f),
            raw, "rawForward formula", eps
        )

        // yawOffset = 0，recenter 后 view = I
        val yaw = OrientationMath.yawOffsetForForward(raw)
        assertEquals(0f, yaw, eps)
        val v = OrientationMath.viewRotation(r, 1, yaw)
        assertMatrixEquals(identity, v, "view physical", eps)
        assertOrthonormalRightHanded(v, "view physical")

        // 四元数等比例缩放（自动归一化）得到同一 R
        val rScaled = OrientationMath.deviceToWorldFromQuaternion(0f, 0f, h * 2.5f, h * 2.5f)
        assertMatrixEquals(expectedR, rScaled, "R auto-normalized", 1e-5f)
    }

    @Test
    fun allRotations_yawSweep_rawForwardYawAndRecenter() {
        val yaws = floatArrayOf(
            -2.9f, -1.5707964f, -0.9f, -0.3f, 0f, 0.4f, 1.0f, 1.5707964f, 2.2f, PI.toFloat()
        )
        for (rot in 0..3) {
            val d = OrientationMath.displayToDevice(rot)
            val dt = transposeRef(d)
            for (theta in yaws) {
                // 相机从初始方向偏航 theta：R = Ry(theta) * D^T
                val r = mulRef(ryRef(theta), dt)
                val raw = OrientationMath.rawForward(r, rot)
                val expX = -sin(theta)
                val expZ = -cos(theta)
                assertVec(Vec3(expX, 0f, expZ), raw, "rot=" + rot + " theta=" + theta + " raw", eps)
                assertVec(
                    matVec(mulRef(r, d), 0f, 0f, -1f),
                    raw, "rot=" + rot + " theta=" + theta + " raw formula", eps
                )

                // yawOffset 与水平前向一致：atan2(-x, -z)
                val yaw = OrientationMath.yawOffsetForForward(raw)
                val expectedYaw = atan2(-expX, -expZ)
                assertEquals("rot=" + rot + " theta=" + theta + " yaw", expectedYaw, yaw, 1e-3f)

                // 用 yawOffset 回正：V = (R*D)^T * Ry(yaw) ≈ I（R*D = Ry(theta)）
                val v = OrientationMath.viewRotation(r, rot, yaw)
                assertMatrixEquals(identity, v, "rot=" + rot + " theta=" + theta + " V", eps)
                assertOrthonormalRightHanded(v, "rot=" + rot + " theta=" + theta + " V")

                // 相机世界前向 = V^T * (0,0,-1) = -row2(V)，水平投影 ≈ (0,0,-1)
                val camForward = matVec(transposeRef(v), 0f, 0f, -1f)
                assertVec(Vec3(0f, 0f, -1f), camForward, "rot=" + rot + " theta=" + theta + " camForward", eps)
                val hl = horizontalLength(camForward)
                assertTrue("rot=" + rot + " theta=" + theta + " hl=" + hl, hl > 0.5f)
                assertEquals("rot=" + rot + " theta=" + theta + " recentered x", 0f, camForward.x / hl, eps)
                assertEquals("rot=" + rot + " theta=" + theta + " recentered z", -1f, camForward.z / hl, eps)

                // view 矩阵逐元素与参考公式一致
                val expectedV = mulRef(transposeRef(mulRef(r, d)), ryRef(yaw))
                assertMatrixEquals(expectedV, v, "rot=" + rot + " theta=" + theta + " V formula", eps)
            }
        }
    }

    @Test
    fun arbitraryQuaternion_viewOrthogonal_andPitchPreserved() {
        val qx = 0.2f
        val qy = -0.3f
        val qz = 0.1f
        val qw = 0.9f
        val r = OrientationMath.deviceToWorldFromQuaternion(qx, qy, qz, qw)
        assertOrthonormalRightHanded(r, "R arbitrary")

        // 与标准四元数旋转矩阵公式一致（归一化后）
        val norm = sqrt(qx * qx + qy * qy + qz * qz + qw * qw)
        val x = qx / norm
        val y = qy / norm
        val z = qz / norm
        val w = qw / norm
        val expectedR = floatArrayOf(
            1f - 2f * (y * y + z * z), 2f * (x * y - w * z), 2f * (x * z + w * y),
            2f * (x * y + w * z), 1f - 2f * (x * x + z * z), 2f * (y * z - w * x),
            2f * (x * z - w * y), 2f * (y * z + w * x), 1f - 2f * (x * x + y * y)
        )
        assertMatrixEquals(expectedR, r, "R formula", 1e-6f)

        for (rot in 0..3) {
            val d = OrientationMath.displayToDevice(rot)
            val raw = OrientationMath.rawForward(r, rot)
            assertVec(matVec(mulRef(r, d), 0f, 0f, -1f), raw, "rot=" + rot + " raw formula", eps)
            val yaw = OrientationMath.yawOffsetForForward(raw)
            val v = OrientationMath.viewRotation(r, rot, yaw)
            assertOrthonormalRightHanded(v, "rot=" + rot + " arbitrary V")

            // V 与公式 V = (R*D)^T * Ry(yaw) 一致
            val expectedV = mulRef(transposeRef(mulRef(r, d)), ryRef(yaw))
            assertMatrixEquals(expectedV, v, "rot=" + rot + " V formula", eps)

            // 相机世界前向 = V^T*(0,0,-1)
            val camForward = matVec(transposeRef(v), 0f, 0f, -1f)
            assertEquals("rot=" + rot + " unit forward", 1f, camForward.length(), eps)
            // 只做 yaw 校正：俯仰分量不变
            assertEquals("rot=" + rot + " pitch preserved", raw.y, camForward.y, eps)
            val hl = horizontalLength(camForward)
            assertTrue("rot=" + rot + " horizontal length " + hl, hl > 0.5f)
            assertEquals("rot=" + rot + " recentered x", 0f, camForward.x / hl, eps)
            assertEquals("rot=" + rot + " recentered z", -1f, camForward.z / hl, eps)
        }

        // displayRotation 确实参与 view 计算：rotation 0 与 1 的 V 不同
        val yaw0 = OrientationMath.yawOffsetForForward(OrientationMath.rawForward(r, 0))
        val v0 = OrientationMath.viewRotation(r, 0, yaw0)
        val v1 = OrientationMath.viewRotation(r, 1, yaw0)
        var diff = 0f
        for (i in 0 until 9) diff += abs(v0[i] - v1[i])
        assertTrue("display rotation should affect view matrix, diff=" + diff, diff > 1e-2f)
    }

    @Test
    fun yawOffsetForForward_nearVerticalAndKnownDirections() {
        // 水平分量长度 < 1e-5 → 0
        assertEquals(0f, OrientationMath.yawOffsetForForward(Vec3(0f, 1f, 0f)), 0f)
        assertEquals(0f, OrientationMath.yawOffsetForForward(Vec3(0f, -1f, 0f)), 0f)
        assertEquals(0f, OrientationMath.yawOffsetForForward(Vec3(1e-6f, 1f, -1e-6f)), 0f)
        assertEquals(0f, OrientationMath.yawOffsetForForward(Vec3(6e-6f, 0f, 6e-6f)), 0f) // 长度 8.49e-6

        // 刚超过阈值：不再是 0，按 atan2(-x, -z)
        val over = Vec3(8e-6f, 0f, 8e-6f) // 长度 1.13e-5
        val overYaw = OrientationMath.yawOffsetForForward(over)
        assertEquals(atan2(-over.x, -over.z), overYaw, 1e-5f)
        assertTrue(abs(overYaw) > 1f)

        // 已知方向
        assertEquals(0f, OrientationMath.yawOffsetForForward(Vec3(0f, 0f, -1f)), eps)
        assertEquals(-PI.toFloat() / 2f, OrientationMath.yawOffsetForForward(Vec3(1f, 0f, 0f)), eps)
        assertEquals(PI.toFloat() / 2f, OrientationMath.yawOffsetForForward(Vec3(-1f, 0f, 0f)), eps)
        val behind = OrientationMath.yawOffsetForForward(Vec3(0f, 0f, 1f))
        assertEquals(1f, abs(cos(behind)), eps)
        assertEquals(0f, sin(behind), eps)

        // 一般方向：Ry(yaw) * (0,0,-1) 水平分量与输入水平前向一致
        val dirs = listOf(
            Vec3(0.3f, 0.5f, -0.8f),
            Vec3(-0.7f, -0.2f, 0.4f),
            Vec3(0.2f, 0.1f, 0.95f),
            Vec3(-0.4f, 0f, -0.9f)
        )
        for (d in dirs) {
            val yaw = OrientationMath.yawOffsetForForward(d)
            val rotated = matVec(OrientationMath.yawRotation(yaw), 0f, 0f, -1f)
            val hl = horizontalLength(d)
            assertEquals(d.x / hl, rotated.x, eps)
            assertEquals(d.z / hl, rotated.z, eps)
            assertEquals(0f, rotated.y, 1e-6f)
        }
    }

    @Test
    fun yawRotation_matchesRightHandedAboutY() {
        val yaws = floatArrayOf(0f, 0.3f, -1.2f, PI.toFloat() / 2f, -PI.toFloat())
        for (yaw in yaws) {
            val actual = OrientationMath.yawRotation(yaw)
            assertMatrixEquals(ryRef(yaw), actual, "yaw=" + yaw, 1e-6f)
            assertOrthonormalRightHanded(actual, "ry " + yaw)
        }
        // 右手绕 +Y 90°：+X → -Z，-Z → -X，+Y 不变
        val ry90 = OrientationMath.yawRotation(PI.toFloat() / 2f)
        assertVec(Vec3(0f, 0f, -1f), matVec(ry90, 1f, 0f, 0f), "Ry90 e_x", eps)
        assertVec(Vec3(-1f, 0f, 0f), matVec(ry90, 0f, 0f, -1f), "Ry90 -e_z", eps)
        assertVec(Vec3(0f, 1f, 0f), matVec(ry90, 0f, 1f, 0f), "Ry90 e_y", eps)

        val out = FloatArray(9)
        assertSame(out, OrientationMath.yawRotation(0.5f, out))
        assertMatrixEquals(ryRef(0.5f), out, "yaw out", 1e-6f)
    }

    @Test
    fun multiply3_andTranspose3_matchReference_andHandleAliasing() {
        val a = floatArrayOf(1f, 2f, 3f, 0f, -1f, 4f, 5f, 6f, 0f)
        val b = floatArrayOf(0f, 1f, 0f, -1f, 0f, 0f, 2f, 3f, 1f)
        val expectedAB = mulRef(a, b)
        val expectedBA = mulRef(b, a)
        val expectedAT = transposeRef(a)

        assertMatrixEquals(expectedAB, OrientationMath.multiply3(a, b), "A*B", 0f)
        assertMatrixEquals(expectedBA, OrientationMath.multiply3(b, a), "B*A", 0f)
        assertMatrixEquals(a, OrientationMath.multiply3(a, identity), "A*I", 0f)
        assertMatrixEquals(a, OrientationMath.multiply3(identity, a), "I*A", 0f)

        val out = FloatArray(9)
        assertSame(out, OrientationMath.multiply3(a, b, out))
        assertMatrixEquals(expectedAB, out, "A*B out", 0f)

        // out 与左/右操作数别名时仍然正确
        val aliasA = a.copyOf()
        assertSame(aliasA, OrientationMath.multiply3(aliasA, b, aliasA))
        assertMatrixEquals(expectedAB, aliasA, "alias A*B -> A", 0f)

        val aliasB = b.copyOf()
        assertSame(aliasB, OrientationMath.multiply3(a, aliasB, aliasB))
        assertMatrixEquals(expectedAB, aliasB, "alias A*B -> B", 0f)

        assertMatrixEquals(expectedAT, OrientationMath.transpose3(a), "A^T", 0f)
        val tout = FloatArray(9)
        assertSame(tout, OrientationMath.transpose3(a, tout))
        assertMatrixEquals(expectedAT, tout, "A^T out", 0f)

        val inPlace = a.copyOf()
        assertSame(inPlace, OrientationMath.transpose3(inPlace, inPlace))
        assertMatrixEquals(expectedAT, inPlace, "A^T in place", 0f)
        assertMatrixEquals(a, OrientationMath.transpose3(expectedAT), "A^T^T", 0f)

        // 内部 D 常量未被 out 别名污染
        assertMatrixEquals(d90, OrientationMath.displayToDevice(1), "D90 unchanged", 0f)
    }

    @Test
    fun deviceToWorldFromQuaternion_knownRotations_degenerateAndOut() {
        val h = sqrt(0.5f)
        // 绕 Z +90°
        assertMatrixEquals(
            floatArrayOf(0f, -1f, 0f, 1f, 0f, 0f, 0f, 0f, 1f),
            OrientationMath.deviceToWorldFromQuaternion(0f, 0f, h, h), "Rz+90", 1e-5f
        )
        // 绕 X +90°：(sin45,0,0,cos45) → Y→Z, Z→-Y
        assertMatrixEquals(
            floatArrayOf(1f, 0f, 0f, 0f, 0f, -1f, 0f, 1f, 0f),
            OrientationMath.deviceToWorldFromQuaternion(h, 0f, 0f, h), "Rx+90", 1e-5f
        )
        // 绕 Y 180°：(0,1,0,0) → diag(-1,1,-1)
        assertMatrixEquals(
            floatArrayOf(-1f, 0f, 0f, 0f, 1f, 0f, 0f, 0f, -1f),
            OrientationMath.deviceToWorldFromQuaternion(0f, 1f, 0f, 0f), "Ry180", 1e-5f
        )
        // 单位四元数、零四元数、NaN 退化值
        assertMatrixEquals(identity, OrientationMath.deviceToWorldFromQuaternion(0f, 0f, 0f, 1f), "identity q", 0f)
        assertMatrixEquals(identity, OrientationMath.deviceToWorldFromQuaternion(0f, 0f, 0f, 0f), "zero q", 0f)
        assertMatrixEquals(
            identity,
            OrientationMath.deviceToWorldFromQuaternion(Float.NaN, 0f, 0f, 0f),
            "nan q", 0f
        )

        // out 复用并返回同一实例
        val out = FloatArray(9)
        assertSame(out, OrientationMath.deviceToWorldFromQuaternion(0f, 0f, 0f, 1f, out))
        assertMatrixEquals(identity, out, "out identity", 0f)

        // 任意四元数取反（或任意非零缩放）：归一化后得到同一 R
        val r1 = OrientationMath.deviceToWorldFromQuaternion(0.2f, -0.3f, 0.1f, 0.9f)
        val r2 = OrientationMath.deviceToWorldFromQuaternion(-0.8f, 1.2f, -0.4f, -3.6f)
        assertMatrixEquals(r1, r2, "normalize sign flip", 1e-6f)
    }

    @Test
    fun viewAndRawForward_outParams_andInputAliasing() {
        val r = OrientationMath.deviceToWorldFromQuaternion(0.2f, -0.3f, 0.1f, 0.9f)
        for (rot in 0..3) {
            val d = OrientationMath.displayToDevice(rot)
            val w = mulRef(r, d)
            assertVec(matVec(w, 0f, 0f, -1f), OrientationMath.rawForward(r, rot), "rot=" + rot + " raw", eps)

            val yaw = 0.7f
            val expectedV = mulRef(transposeRef(w), ryRef(yaw))
            val out = FloatArray(9)
            assertSame(out, OrientationMath.viewRotation(r, rot, yaw, out))
            assertMatrixEquals(expectedV, out, "rot=" + rot + " view out", eps)

            // out 与输入 R 为同一数组时仍然正确
            val alias = r.copyOf()
            assertSame(alias, OrientationMath.viewRotation(alias, rot, yaw, alias))
            assertMatrixEquals(expectedV, alias, "rot=" + rot + " view alias", eps)
        }
    }
}
