package com.storyforge.lite.space

import kotlin.math.exp
import kotlin.math.pow

/**
 * 头显渲染用的轻量动画/插值工具（纯 Kotlin，便于 JVM 单元测试）。
 * 所有函数都对 NaN、负时间或越界输入做安全处理，GL 线程每帧可无分配调用。
 */
object Fx {
    fun clamp01(x: Float): Float = if (x.isNaN()) 0f else x.coerceIn(0f, 1f)

    /**
     * 指数趋近：与帧率无关的平滑阻尼。
     * rate 越大越快，dt 为帧间隔（秒）。
     */
    fun approach(current: Float, target: Float, rate: Float, dt: Float): Float {
        if (!current.isFinite()) return target
        if (!target.isFinite()) return current
        if (dt <= 0f || dt.isNaN() || rate <= 0f || rate.isNaN()) return current
        val alpha = 1f - exp((-rate * dt).toDouble()).toFloat()
        return current + (target - current) * alpha
    }

    fun easeOutCubic(t: Float): Float {
        val x = clamp01(t)
        val inv = 1f - x
        return 1f - inv * inv * inv
    }

    fun easeInOutCubic(t: Float): Float {
        val x = clamp01(t)
        return if (x < 0.5f) {
            4f * x * x * x
        } else {
            val inv = -2f * x + 2f
            1f - inv * inv * inv * 0.5f
        }
    }

    /** 回弹缓出：略微超过 1 再回落，用于放大/提示条入场。 */
    fun easeOutBack(t: Float, overshoot: Float = 1.70158f): Float {
        val x = clamp01(t)
        val c3 = overshoot + 1f
        val u = x - 1f
        return 1f + c3 * u * u * u + overshoot * u * u
    }

    /**
     * 触发后的单次脉冲：在 elapsed ∈ [0, duration) 内从 1 线性衰减到 0，其余时间返回 0。
     * 着色器用 1 - uPulse 作为扩散进度。
     */
    fun pulse(elapsed: Float, duration: Float): Float {
        if (!elapsed.isFinite() || elapsed < 0f || duration <= 0f) return 0f
        if (elapsed >= duration) return 0f
        return 1f - elapsed / duration
    }

    /**
     * 带淡入淡出的显示透明度：elapsed 在 [0, duration) 内先淡入 fadeIn 秒，
     * 最后 fadeOut 秒淡出，中间保持 1。
     */
    fun fadeInOut(elapsed: Float, duration: Float, fadeIn: Float, fadeOut: Float): Float {
        if (!elapsed.isFinite() || duration <= 0f || elapsed < 0f || elapsed >= duration) return 0f
        val inT = if (fadeIn <= 0f) 1f else clamp01(elapsed / fadeIn)
        val outT = if (fadeOut <= 0f) 1f else clamp01((duration - elapsed) / fadeOut)
        return smoothstep(0f, 1f, inT) * smoothstep(0f, 1f, outT)
    }

    fun smoothstep(edge0: Float, edge1: Float, x: Float): Float {
        if (edge0 == edge1) return if (x < edge0) 0f else 1f
        val t = clamp01((x - edge0) / (edge1 - edge0))
        return t * t * (3f - 2f * t)
    }
}
