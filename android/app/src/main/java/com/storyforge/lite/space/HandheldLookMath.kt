package com.storyforge.lite.space

/**
 * 手持模式姿态增量数学（纯 Kotlin/JVM，可单测）：
 * 相邻旋转矩阵 R_prev、R_cur（device→world，行主序）的世界系增量 R_delta = R_cur * R_prev^T
 * 取小角度轴角向量 v，再投影到世界竖直轴与相机右轴，得到无横滚的偏航/俯仰增量。
 */
object HandheldLookMath {
    /** 输出世界系小角度旋转向量 out[0..2]（弧度），out 默认新数组。 */
    fun deltaVector(prev: FloatArray, cur: FloatArray, out: FloatArray = FloatArray(3)): FloatArray {
        val r00 = cur[0]; val r01 = cur[1]; val r02 = cur[2]
        val r10 = cur[3]; val r11 = cur[4]; val r12 = cur[5]
        val r20 = cur[6]; val r21 = cur[7]; val r22 = cur[8]
        val p00 = prev[0]; val p01 = prev[1]; val p02 = prev[2]
        val p10 = prev[3]; val p11 = prev[4]; val p12 = prev[5]
        val p20 = prev[6]; val p21 = prev[7]; val p22 = prev[8]
        // M = cur * prev^T
        val m00 = r00 * p00 + r01 * p01 + r02 * p02
        val m01 = r00 * p10 + r01 * p11 + r02 * p12
        val m02 = r00 * p20 + r01 * p21 + r02 * p22
        val m10 = r10 * p00 + r11 * p01 + r12 * p02
        val m12 = r10 * p20 + r11 * p21 + r12 * p22
        val m20 = r20 * p00 + r21 * p01 + r22 * p02
        val m21 = r20 * p10 + r21 * p11 + r22 * p12
        out[0] = (m21 - m12) * 0.5f
        out[1] = (m02 - m20) * 0.5f
        out[2] = (m10 - m01) * 0.5f
        return out
    }

    /**
     * 把世界系旋转向量投影为视角偏移增量：
     * out[0] 偏航（右转为正，叠加到视角 yaw），out[1] 俯仰（下为正，叠加到视角 pitch）。
     */
    fun yawPitchDelta(
        vx: Float, vy: Float, vz: Float,
        upX: Float, upY: Float, upZ: Float,
        rightX: Float, rightY: Float, rightZ: Float,
        out: FloatArray = FloatArray(2),
    ): FloatArray {
        val yawAroundUp = vx * upX + vy * upY + vz * upZ
        val pitchAroundRight = vx * rightX + vy * rightY + vz * rightZ
        out[0] = -yawAroundUp
        out[1] = -pitchAroundRight
        return out
    }
}
