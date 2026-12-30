package com.storyforge.lite.space

import android.opengl.GLES30
import kotlin.math.cos
import kotlin.math.sin

/**
 * 空间里的 AI 光球（程序化、无人物形象）：
 * - 待机缓慢呼吸；
 * - 说话时按 TTS 实时音量起伏；
 * - 思考时旋转环绕光点并变色；
 * - 仅使用 auraProgram 的加色柔光，不新增外部纹理；位于视线前方偏左上，
 *   手持与头显双眼均可见。
 */
class SpaceOrbLayer(private val res: GlResources) {
    private val model = FloatArray(16)

    fun draw(
        viewProj: FloatArray,
        forward: Vec3,
        right: Vec3,
        up: Vec3,
        time: Float,
        ui: SpaceVoiceUi,
        dt: Float,
    ) {
        val f = forward.normalized()
        val r = right.normalized()
        val u = up.normalized()
        val normal = (r cross u).normalized()
        val center = f * ORB_DISTANCE - r * ORB_SIDE + u * ORB_UP

        val mode = ui.orbMode
        val amp = ui.amplitude.coerceIn(0f, 1f)
        val breathe = 1f + 0.08f * sin(time * 1.5f)
        val speaking = if (mode == SpaceOrbMode.SPEAKING) 1f + 0.42f * amp else 1f
        val scale = when (mode) {
            SpaceOrbMode.OFF -> 0.72f
            SpaceOrbMode.IDLE -> 0.94f * breathe
            SpaceOrbMode.LISTENING -> (0.98f + 0.05f * sin(time * 3.2f))
            SpaceOrbMode.THINKING -> 0.96f + 0.04f * sin(time * 5.0f)
            SpaceOrbMode.SPEAKING -> breathe * speaking
            SpaceOrbMode.CONFIRM -> 0.98f + 0.05f * sin(time * 4.0f)
            SpaceOrbMode.ERROR -> 0.90f * breathe
        }

        val (cr, cg, cb) = baseColor(mode, time)
        val brightness = when (mode) {
            SpaceOrbMode.OFF -> 0.45f
            SpaceOrbMode.IDLE -> 0.86f + 0.08f * sin(time * 1.5f)
            SpaceOrbMode.LISTENING -> 0.92f
            SpaceOrbMode.THINKING -> 0.95f
            SpaceOrbMode.SPEAKING -> 1.05f + 0.45f * amp
            SpaceOrbMode.CONFIRM -> 0.92f
            SpaceOrbMode.ERROR -> 0.88f
        }

        // 光晕与核心（加色柔光）
        auraSphere(viewProj, center, r, u, normal, 0.205f * scale, cr, cg, cb, 0.34f * brightness, 2.4f)
        auraSphere(viewProj, center, r, u, normal, 0.075f * scale, cr, cg, cb, 0.95f * brightness, 7.5f)
        auraSphere(viewProj, center + normal * 0.002f, r, u, normal, 0.038f * scale, 1f, 0.96f, 0.86f, 0.55f * brightness, 10f)

        if (mode == SpaceOrbMode.THINKING) {
            // 三个环绕光点旋转，颜色在青与暖金之间循环
            val orbitR = 0.155f * scale
            val phase = time * 2.7f
            for (i in 0 until 3) {
                val a = phase + i * (Math.PI.toFloat() * 2f / 3f)
                val p = center + r * (cos(a) * orbitR) + u * (sin(a) * orbitR)
                val mix = 0.5f + 0.5f * sin(time * 2.2f + i * 1.3f)
                val dr = 0.36f + 0.64f * mix
                val dg = 0.80f - 0.10f * mix
                val db = 0.86f - 0.42f * mix
                auraSphere(viewProj, p, r, u, normal, 0.036f, dr, dg, db, 0.60f, 9f)
            }
        } else if (mode == SpaceOrbMode.LISTENING) {
            // 聆听状态：外围一明一暗的呼吸圈
            val pulse = 0.92f + 0.12f * sin(time * 3.2f)
            auraSphere(viewProj, center, r, u, normal, 0.265f * pulse, cr, cg, cb, 0.10f, 1.6f)
        } else if (mode == SpaceOrbMode.CONFIRM) {
            // 确认卡期间：暖色闪烁提示等待确认
            val pulse = 0.5f + 0.5f * sin(time * 5.2f)
            auraSphere(viewProj, center, r, u, normal, 0.24f * scale, 1f, 0.66f, 0.28f, 0.20f + 0.16f * pulse, 2.0f)
        }
    }

    private fun baseColor(mode: SpaceOrbMode, time: Float): Triple<Float, Float, Float> = when (mode) {
        SpaceOrbMode.OFF -> Triple(0.58f, 0.56f, 0.52f)
        SpaceOrbMode.IDLE -> Triple(1.0f, 0.78f, 0.40f)
        SpaceOrbMode.LISTENING -> Triple(0.42f, 0.88f, 0.84f)
        SpaceOrbMode.THINKING -> {
            val mix = 0.5f + 0.5f * sin(time * 2.2f)
            Triple(0.42f + 0.56f * mix, 0.84f - 0.10f * mix, 0.86f - 0.42f * mix)
        }
        SpaceOrbMode.SPEAKING -> Triple(1.0f, 0.84f, 0.52f)
        SpaceOrbMode.CONFIRM -> Triple(1.0f, 0.70f, 0.34f)
        SpaceOrbMode.ERROR -> Triple(1.0f, 0.44f, 0.36f)
    }

    private fun auraSphere(
        viewProj: FloatArray,
        center: Vec3,
        right: Vec3,
        up: Vec3,
        normal: Vec3,
        half: Float,
        r: Float,
        g: Float,
        b: Float,
        alpha: Float,
        falloff: Float,
    ) {
        if (alpha <= 0.003f) return
        Mat4.modelFromBasis(center, right, up, normal, half, half, model)
        GLES30.glDisable(GLES30.GL_DEPTH_TEST)
        GLES30.glDisable(GLES30.GL_CULL_FACE)
        GLES30.glDepthMask(false)
        GLES30.glEnable(GLES30.GL_BLEND)
        GLES30.glBlendFunc(GLES30.GL_ONE, GLES30.GL_ONE)
        GLES30.glUseProgram(res.auraProgram)
        GLES30.glUniformMatrix4fv(res.auraViewProjLoc, 1, false, viewProj, 0)
        GLES30.glUniformMatrix4fv(res.auraModelLoc, 1, false, model, 0)
        GLES30.glUniform1f(res.auraFalloffLoc, falloff)
        GLES30.glUniform4f(res.auraColorLoc, r, g, b, alpha)
        res.quad.draw()
        GLES30.glDisable(GLES30.GL_BLEND)
        GLES30.glDepthMask(true)
        GLES30.glEnable(GLES30.GL_DEPTH_TEST)
    }

    companion object {
        const val ORB_DISTANCE = 1.62f
        const val ORB_SIDE = 0.45f
        const val ORB_UP = 0.68f
    }
}
