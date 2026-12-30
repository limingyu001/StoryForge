package com.storyforge.lite.space

import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * 头显旋转传感器数学（纯 Kotlin，不依赖 Android）。
 *
 * 3x3 矩阵均为行主序 FloatArray(9)。约定：
 * - display 坐标：相机看向 -Z，屏幕右为 +X，屏幕上为 +Y；
 * - device 坐标：Android 传感器坐标系（rotation vector 的 device→world 旋转矩阵 R）；
 * - D：display→device（随 Surface.ROTATION_0/90/180/270 固定）；
 * - W = R * D：display→world；
 * - camera 世界前向 = W * (0,0,-1) = -W 的第 3 列；
 * - view 矩阵 V = W^T * Ry(yawOffset)，world(虚拟房间)→display/camera，
 *   相机世界前向 = V^T * (0,0,-1) = -row2(V)。
 */
object OrientationMath {
    private val D0 = floatArrayOf(
        1f, 0f, 0f,
        0f, 1f, 0f,
        0f, 0f, 1f
    )

    /** ROTATION_90：display right = -device Y，display up = +device X。 */
    private val D90 = floatArrayOf(
        0f, 1f, 0f,
        -1f, 0f, 0f,
        0f, 0f, 1f
    )

    private val D180 = floatArrayOf(
        -1f, 0f, 0f,
        0f, -1f, 0f,
        0f, 0f, 1f
    )

    /** ROTATION_270。 */
    private val D270 = floatArrayOf(
        0f, -1f, 0f,
        1f, 0f, 0f,
        0f, 0f, 1f
    )

    private fun dMatrix(displayRotation: Int): FloatArray = when (displayRotation) {
        1 -> D90
        2 -> D180
        3 -> D270
        else -> D0
    }

    /** 返回 3x3 行主序 display→device 矩阵 D；rotation 1/2/3 对应 ROTATION_90/180/270，非法按 0。 */
    fun displayToDevice(displayRotation: Int): FloatArray = dMatrix(displayRotation).copyOf()

    /**
     * 四元数 (qx, qy, qz, qw) → 3x3 行主序 device→world 旋转矩阵 R。
     * 四元数自动归一化；与 Android SensorManager.getRotationMatrixFromVector 的标准公式一致。
     */
    fun deviceToWorldFromQuaternion(
        qx: Float,
        qy: Float,
        qz: Float,
        qw: Float,
        out: FloatArray = FloatArray(9)
    ): FloatArray {
        val norm = sqrt(qx * qx + qy * qy + qz * qz + qw * qw)
        if (!norm.isFinite() || norm < 1e-8f) {
            out[0] = 1f; out[1] = 0f; out[2] = 0f
            out[3] = 0f; out[4] = 1f; out[5] = 0f
            out[6] = 0f; out[7] = 0f; out[8] = 1f
            return out
        }
        val inv = 1f / norm
        val x = qx * inv
        val y = qy * inv
        val z = qz * inv
        val w = qw * inv
        val xx = x * x
        val yy = y * y
        val zz = z * z
        val xy = x * y
        val xz = x * z
        val yz = y * z
        val wx = w * x
        val wy = w * y
        val wz = w * z
        out[0] = 1f - 2f * (yy + zz)
        out[1] = 2f * (xy - wz)
        out[2] = 2f * (xz + wy)
        out[3] = 2f * (xy + wz)
        out[4] = 1f - 2f * (xx + zz)
        out[5] = 2f * (yz - wx)
        out[6] = 2f * (xz - wy)
        out[7] = 2f * (yz + wx)
        out[8] = 1f - 2f * (xx + yy)
        return out
    }

    /** 3x3 行主序矩阵乘法 out = a * b；支持 out 与 a 或 b 为同一数组。 */
    fun multiply3(a: FloatArray, b: FloatArray, out: FloatArray = FloatArray(9)): FloatArray {
        val a00 = a[0]; val a01 = a[1]; val a02 = a[2]
        val a10 = a[3]; val a11 = a[4]; val a12 = a[5]
        val a20 = a[6]; val a21 = a[7]; val a22 = a[8]
        val b00 = b[0]; val b01 = b[1]; val b02 = b[2]
        val b10 = b[3]; val b11 = b[4]; val b12 = b[5]
        val b20 = b[6]; val b21 = b[7]; val b22 = b[8]
        out[0] = a00 * b00 + a01 * b10 + a02 * b20
        out[1] = a00 * b01 + a01 * b11 + a02 * b21
        out[2] = a00 * b02 + a01 * b12 + a02 * b22
        out[3] = a10 * b00 + a11 * b10 + a12 * b20
        out[4] = a10 * b01 + a11 * b11 + a12 * b21
        out[5] = a10 * b02 + a11 * b12 + a12 * b22
        out[6] = a20 * b00 + a21 * b10 + a22 * b20
        out[7] = a20 * b01 + a21 * b11 + a22 * b21
        out[8] = a20 * b02 + a21 * b12 + a22 * b22
        return out
    }

    /** 3x3 行主序转置 out = a^T；支持 out 与 a 为同一数组。 */
    fun transpose3(a: FloatArray, out: FloatArray = FloatArray(9)): FloatArray {
        val a01 = a[1]
        val a02 = a[2]
        val a10 = a[3]
        val a12 = a[5]
        val a20 = a[6]
        val a21 = a[7]
        out[0] = a[0]
        out[1] = a10
        out[2] = a20
        out[3] = a01
        out[4] = a[4]
        out[5] = a21
        out[6] = a02
        out[7] = a12
        out[8] = a[8]
        return out
    }

    /** W = R * D；返回 W * (0,0,-1)（相机在 display 坐标看 -Z 时的世界前向，未归一化）。 */
    fun rawForward(deviceToWorld: FloatArray, displayRotation: Int): Vec3 {
        val d = dMatrix(displayRotation)
        // W 的第 3 列 = R * D 的第 3 列
        val c2x = deviceToWorld[0] * d[2] + deviceToWorld[1] * d[5] + deviceToWorld[2] * d[8]
        val c2y = deviceToWorld[3] * d[2] + deviceToWorld[4] * d[5] + deviceToWorld[5] * d[8]
        val c2z = deviceToWorld[6] * d[2] + deviceToWorld[7] * d[5] + deviceToWorld[8] * d[8]
        return Vec3(-c2x, -c2y, -c2z)
    }

    /** 若水平分量长度 < 1e-5 返回 0；否则 atan2(-x, -z)。 */
    fun yawOffsetForForward(rawForward: Vec3): Float {
        val horizontal = sqrt(rawForward.x * rawForward.x + rawForward.z * rawForward.z)
        if (horizontal < 1e-5f) return 0f
        return atan2(-rawForward.x, -rawForward.z)
    }

    /** 右手绕 +Y 的偏航旋转 [[cos,0,sin],[0,1,0],[-sin,0,cos]]。 */
    fun yawRotation(yawRad: Float, out: FloatArray = FloatArray(9)): FloatArray {
        val c = cos(yawRad)
        val s = sin(yawRad)
        out[0] = c; out[1] = 0f; out[2] = s
        out[3] = 0f; out[4] = 1f; out[5] = 0f
        out[6] = -s; out[7] = 0f; out[8] = c
        return out
    }

    /**
     * V = (R * D)^T * Ry(yawOffsetRad)，行主序。
     * world(虚拟房间)→display/camera；recenter 后虚拟前向水平投影为 (0,0,-1)。
     */
    fun viewRotation(
        deviceToWorld: FloatArray,
        displayRotation: Int,
        yawOffsetRad: Float,
        out: FloatArray = FloatArray(9)
    ): FloatArray {
        val d = dMatrix(displayRotation)
        val r00 = deviceToWorld[0]; val r01 = deviceToWorld[1]; val r02 = deviceToWorld[2]
        val r10 = deviceToWorld[3]; val r11 = deviceToWorld[4]; val r12 = deviceToWorld[5]
        val r20 = deviceToWorld[6]; val r21 = deviceToWorld[7]; val r22 = deviceToWorld[8]
        val d00 = d[0]; val d01 = d[1]; val d02 = d[2]
        val d10 = d[3]; val d11 = d[4]; val d12 = d[5]
        val d20 = d[6]; val d21 = d[7]; val d22 = d[8]

        // M = R * D
        val m00 = r00 * d00 + r01 * d10 + r02 * d20
        val m01 = r00 * d01 + r01 * d11 + r02 * d21
        val m02 = r00 * d02 + r01 * d12 + r02 * d22
        val m10 = r10 * d00 + r11 * d10 + r12 * d20
        val m11 = r10 * d01 + r11 * d11 + r12 * d21
        val m12 = r10 * d02 + r11 * d12 + r12 * d22
        val m20 = r20 * d00 + r21 * d10 + r22 * d20
        val m21 = r20 * d01 + r21 * d11 + r22 * d21
        val m22 = r20 * d02 + r21 * d12 + r22 * d22

        val c = cos(yawOffsetRad)
        val s = sin(yawOffsetRad)

        // V = M^T * Ry(yaw)
        out[0] = c * m00 - s * m20
        out[1] = m10
        out[2] = s * m00 + c * m20
        out[3] = c * m01 - s * m21
        out[4] = m11
        out[5] = s * m01 + c * m21
        out[6] = c * m02 - s * m22
        out[7] = m12
        out[8] = s * m02 + c * m22
        return out
    }

    /**
     * W = R * D：相机/显示坐标 → 传感器世界坐标（行主序）。
     * W 的列依次为相机 right / up / back 在 raw 世界中的方向。
     */
    fun rawCameraToWorld(
        deviceToWorld: FloatArray,
        displayRotation: Int,
        out: FloatArray = FloatArray(9)
    ): FloatArray = multiply3(deviceToWorld, dMatrix(displayRotation), out)

    /**
     * 生成“无横滚、朝向 direction”的期望视图矩阵 V_des（world→camera，行主序）。
     * 相机前向 = direction，屏幕上方向取世界 +Y 在垂直于前向平面上的投影。
     */
    fun facingView(direction: Vec3, out: FloatArray = FloatArray(9)): FloatArray {
        val forward = direction.normalized()
        var right = (forward cross Vec3.UP).normalized()
        if (right.length() < 1e-5f) right = Vec3.RIGHT
        val up = (right cross forward).normalized()
        val back = -forward
        out[0] = right.x; out[1] = right.y; out[2] = right.z
        out[3] = up.x; out[4] = up.y; out[5] = up.z
        out[6] = back.x; out[7] = back.y; out[8] = back.z
        return out
    }

    /**
     * 完整姿态校准：给定校准瞬间的 raw 相机→世界 W 与期望的虚拟视角 V_des，
     * 求虚拟世界→raw 世界的固定偏移 M = W * V_des。之后 V = W^T * M。
     */
    fun calibrationOffset(
        rawCameraToWorld: FloatArray,
        desiredView: FloatArray,
        out: FloatArray = FloatArray(9)
    ): FloatArray = multiply3(rawCameraToWorld, desiredView, out)

    /** 完整姿态校准生效时的视图矩阵 V = W^T * M（行主序）。 */
    fun calibratedView(
        rawCameraToWorld: FloatArray,
        poseOffset: FloatArray,
        out: FloatArray = FloatArray(9)
    ): FloatArray {
        val wt = transpose3(rawCameraToWorld)
        return multiply3(wt, poseOffset, out)
    }

    /** 仅水平回退模式：V = W^T * Ry(yawOffset)（行主序）。 */
    fun yawOnlyView(
        rawCameraToWorld: FloatArray,
        yawOffsetRad: Float,
        out: FloatArray = FloatArray(9)
    ): FloatArray {
        val wt = transpose3(rawCameraToWorld)
        return multiply3(wt, yawRotation(yawOffsetRad), out)
    }

    /**
     * 世界 +Y（重力反方向）在当前显示/相机坐标系中的分量：
     * (right·Up, up·Up, back·Up)。y 分量接近 1 表示屏幕上方朝上（适合自动校准佩戴姿态）；
     * 手机平放或横屏内容被竖着拿时，y 分量接近 0。
     */
    fun worldUpInDisplay(rawCameraToWorld: FloatArray, out3: FloatArray = FloatArray(3)): FloatArray {
        out3[0] = rawCameraToWorld[3]
        out3[1] = rawCameraToWorld[4]
        out3[2] = rawCameraToWorld[5]
        return out3
    }

    /**
     * 取 forward 的水平投影最近的一面墙中心方向（±X / ±Z 单位向量）。
     * 接近正上/正下（水平投影 < 1e-3）时回退到 0 号墙方向 (0,0,-1)。
     * 墙序：0=(0,0,-1), 1=(1,0,0), 2=(0,0,1), 3=(-1,0,0)。
     */
    fun nearestCardinalWallDirection(forward: Vec3): Vec3 {
        val len = sqrt(forward.x * forward.x + forward.z * forward.z)
        if (len < 1e-3f) return Vec3(0f, 0f, -1f)
        val nx = forward.x / len
        val nz = forward.z / len
        val d0 = -nz
        val d1 = nx
        val d2 = nz
        val d3 = -nx
        var best = 0
        var bestDot = d0
        if (d1 > bestDot) { best = 1; bestDot = d1 }
        if (d2 > bestDot) { best = 2; bestDot = d2 }
        if (d3 > bestDot) { best = 3 }
        return when (best) {
            1 -> Vec3(1f, 0f, 0f)
            2 -> Vec3(0f, 0f, 1f)
            3 -> Vec3(-1f, 0f, 0f)
            else -> Vec3(0f, 0f, -1f)
        }
    }
}
