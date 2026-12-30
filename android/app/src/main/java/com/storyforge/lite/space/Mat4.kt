package com.storyforge.lite.space

import kotlin.math.tan

/** 列主序 4x4 矩阵与 3x3 旋转矩阵转换工具（OpenGL 约定）。 */
object Mat4 {
    fun perspective(fovYRad: Float, aspect: Float, near: Float, far: Float, out: FloatArray = FloatArray(16)): FloatArray {
        val f = 1f / tan(fovYRad * 0.5f)
        java.util.Arrays.fill(out, 0f)
        out[0] = f / aspect
        out[5] = f
        out[10] = (far + near) / (near - far)
        out[11] = -1f
        out[14] = (2f * far * near) / (near - far)
        return out
    }

    /** out = a * b，三者均为列主序；out 不能与 a 或 b 是同一个数组。 */
    fun multiply(a: FloatArray, b: FloatArray, out: FloatArray = FloatArray(16)): FloatArray {
        for (c in 0..3) {
            val b0 = b[c * 4]
            val b1 = b[c * 4 + 1]
            val b2 = b[c * 4 + 2]
            val b3 = b[c * 4 + 3]
            out[c * 4] = a[0] * b0 + a[4] * b1 + a[8] * b2 + a[12] * b3
            out[c * 4 + 1] = a[1] * b0 + a[5] * b1 + a[9] * b2 + a[13] * b3
            out[c * 4 + 2] = a[2] * b0 + a[6] * b1 + a[10] * b2 + a[14] * b3
            out[c * 4 + 3] = a[3] * b0 + a[7] * b1 + a[11] * b2 + a[15] * b3
        }
        return out
    }

    /** 把行主序 3x3 的 world→camera 旋转矩阵转成列主序 4x4 视图矩阵（无平移）。 */
    fun viewFromRotationRowMajor(rot: FloatArray, out: FloatArray = FloatArray(16)): FloatArray {
        out[0] = rot[0]; out[1] = rot[3]; out[2] = rot[6]; out[3] = 0f
        out[4] = rot[1]; out[5] = rot[4]; out[6] = rot[7]; out[7] = 0f
        out[8] = rot[2]; out[9] = rot[5]; out[10] = rot[8]; out[11] = 0f
        out[12] = 0f; out[13] = 0f; out[14] = 0f; out[15] = 1f
        return out
    }

    /**
     * 眼位视图 = T(-eyeOffsetX, 0, 0) * headView。
     * eyeOffsetX 为相机空间内该眼相对双眼中点的 X 偏移（左眼负、右眼正）。
     */
    fun eyeView(headView: FloatArray, eyeOffsetX: Float, out: FloatArray = FloatArray(16)): FloatArray {
        System.arraycopy(headView, 0, out, 0, 16)
        out[12] += -eyeOffsetX
        out[13] += 0f
        out[14] += 0f
        return out
    }

    /**
     * 单位四边形 [-1,1]^2 的模型矩阵：
     * local x 沿 right*halfWidth，local y 沿 up*halfHeight，local z 沿 normal，
     * 原点平移到 origin。
     */
    fun modelFromBasis(
        origin: Vec3,
        right: Vec3,
        up: Vec3,
        normal: Vec3,
        halfWidth: Float,
        halfHeight: Float,
        out: FloatArray = FloatArray(16)
    ): FloatArray {
        out[0] = right.x * halfWidth; out[1] = right.y * halfWidth; out[2] = right.z * halfWidth; out[3] = 0f
        out[4] = up.x * halfHeight; out[5] = up.y * halfHeight; out[6] = up.z * halfHeight; out[7] = 0f
        out[8] = normal.x; out[9] = normal.y; out[10] = normal.z; out[11] = 0f
        out[12] = origin.x; out[13] = origin.y; out[14] = origin.z; out[15] = 1f
        return out
    }
}
