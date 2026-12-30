package com.storyforge.lite.space

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.cos
import kotlin.math.sin

class Mat4Test {

    private fun transform(m: FloatArray, x: Float, y: Float, z: Float, w: Float = 1f): FloatArray {
        return floatArrayOf(
            m[0] * x + m[4] * y + m[8] * z + m[12] * w,
            m[1] * x + m[5] * y + m[9] * z + m[13] * w,
            m[2] * x + m[6] * y + m[10] * z + m[14] * w,
            m[3] * x + m[7] * y + m[11] * z + m[15] * w
        )
    }

    @Test
    fun perspective_mapsFovAndAspectCorrectly() {
        val p = Mat4.perspective(Math.toRadians(90.0).toFloat(), 2f, 1f, 10f)
        val center = transform(p, 0f, 0f, -1f).let { floatArrayOf(it[0] / it[3], it[1] / it[3], it[2] / it[3]) }
        assertEquals(0f, center[0], 1e-6f)
        assertEquals(0f, center[1], 1e-6f)
        // x=aspect (2), z=-1 在 90° 视场下应落在 NDC 右边缘；y=1 落在上边缘。
        val edgeX = transform(p, 2f, 0f, -1f).let { it[0] / it[3] }
        val edgeY = transform(p, 0f, 1f, -1f).let { it[1] / it[3] }
        assertEquals(1f, edgeX, 1e-5f)
        assertEquals(1f, edgeY, 1e-5f)
        // 近/远平面映射到 NDC -1/+1。
        val near = transform(p, 0f, 0f, -1f).let { it[2] / it[3] }
        val far = transform(p, 0f, 0f, -10f).let { it[2] / it[3] }
        assertEquals(-1f, near, 1e-5f)
        assertEquals(1f, far, 1e-5f)
    }

    @Test
    fun eyeOffsets_produceOppositeStereoParallaxForCenterPoint() {
        val headView = Mat4.viewFromRotationRowMajor(floatArrayOf(1f, 0f, 0f, 0f, 1f, 0f, 0f, 0f, 1f))
        val proj = Mat4.perspective(Math.toRadians(90.0).toFloat(), 1f, 0.1f, 50f)
        val ipdHalf = 0.032f
        val leftEyeView = Mat4.eyeView(headView, -ipdHalf)
        val rightEyeView = Mat4.eyeView(headView, +ipdHalf)
        val lp = Mat4.multiply(proj, leftEyeView)
        val rp = Mat4.multiply(proj, rightEyeView)
        val l = transform(lp, 0f, 0f, -2f).let { floatArrayOf(it[0] / it[3], it[1] / it[3]) }
        val r = transform(rp, 0f, 0f, -2f).let { floatArrayOf(it[0] / it[3], it[1] / it[3]) }
        // 正前方 2m 的点：左眼像在右侧（+x），右眼像在左侧（-x），且左右对称。
        assertTrue(l[0] > 0f)
        assertTrue(r[0] < 0f)
        assertEquals(l[0], -r[0], 1e-5f)
        // 90° 视场、2m 距离、3.2cm 半瞳距 → NDC ≈ 0.032/2 = 0.016。
        assertEquals(0.016f, l[0], 1e-4f)
        assertEquals(0f, l[1], 1e-6f)
    }

    @Test
    fun modelFromBasis_placesUnitQuadCorners() {
        val m = Mat4.modelFromBasis(
            Vec3(1f, 2f, 3f), Vec3(1f, 0f, 0f), Vec3(0f, 1f, 0f), Vec3(0f, 0f, 1f), 0.5f, 0.25f
        )
        val corner = transform(m, 1f, 1f, 0f)
        assertEquals(1.5f, corner[0], 1e-6f)
        assertEquals(2.25f, corner[1], 1e-6f)
        assertEquals(3f, corner[2], 1e-6f)
        val opposite = transform(m, -1f, -1f, 0f)
        assertEquals(0.5f, opposite[0], 1e-6f)
        assertEquals(1.75f, opposite[1], 1e-6f)
        assertEquals(3f, opposite[2], 1e-6f)
    }

    @Test
    fun viewFromRotationRowMajor_matchesMatrixVectorProduct() {
        val a = Math.toRadians(60.0).toFloat()
        val c = cos(a)
        val s = sin(a)
        // 行主序 Ry(60°)。
        val rot = floatArrayOf(c, 0f, s, 0f, 1f, 0f, -s, 0f, c)
        val view = Mat4.viewFromRotationRowMajor(rot)
        val x = 0.3f; val y = -0.7f; val z = 1.1f
        val out = transform(view, x, y, z)
        assertEquals(c * x + s * z, out[0], 1e-5f)
        assertEquals(y, out[1], 1e-5f)
        assertEquals(-s * x + c * z, out[2], 1e-5f)
        assertEquals(1f, out[3], 1e-6f)
    }
}
