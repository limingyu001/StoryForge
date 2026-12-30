package com.storyforge.lite.space

import android.opengl.GLES30
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.Random
import kotlin.math.PI
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * 氛围层（每帧在每个眼睛纹理里绘制一次）：
 * - 四面墙顶部的暖色串灯与柔和洗墙光（加法混合公告板，带呼吸闪烁）；
 * - 世界锚定的漂浮光尘（实例化公告板，GPU 中漂移与闪烁，随深度遮挡）。
 */
class AtmosphereLayer {
    private data class Bulb(
        val center: Vec3,
        val size: Float,
        val r: Float,
        val g: Float,
        val b: Float,
        val intensity: Float,
        val twinkleAmp: Float,
        val phase: Float,
        val speed: Float
    )

    private var dustVao = 0
    private var dustQuadVbo = 0
    private var dustInstanceVbo = 0
    private var dustReady = false
    private var bulbs: Array<Bulb> = emptyArray()
    private val model = FloatArray(16)

    fun onSurfaceCreated() {
        release()
        buildBulbs()
        createDust()
        GlUtil.requireNoError("AtmosphereLayer.onSurfaceCreated")
    }

    private fun buildBulbs() {
        val list = ArrayList<Bulb>()
        val colors = arrayOf(
            floatArrayOf(1.0f, 0.86f, 0.62f),
            floatArrayOf(1.0f, 0.64f, 0.28f),
            floatArrayOf(1.0f, 0.75f, 0.48f)
        )
        var idx = 0
        for (wall in 0 until 4) {
            // 洗墙暖光：每面墙顶部中央一团很淡的柔光，让软木墙有受光层次。
            val wash = RoomSpec.wallPoint(wall, 0f, 0.88f, 0.07f)
            list.add(Bulb(wash, 0.62f, 1.0f, 0.66f, 0.36f, 0.075f, 0.20f, wall * 1.7f, 0.45f))
            // 串灯：11 颗暖色小灯珠沿墙顶微微起伏。
            for (i in 0 until BULBS_PER_WALL) {
                val t = i / (BULBS_PER_WALL - 1f)
                val u = -1.95f + 3.90f * t
                val v = 0.965f + 0.030f * sin(i * 1.37f + wall * 1.9f)
                val c = RoomSpec.wallPoint(wall, u, v, 0.11f)
                val col = colors[(idx + wall) % colors.size]
                val size = 0.030f + 0.014f * (((idx * 37) % 11) / 10f)
                val intensity = 0.52f + 0.36f * (((idx * 53) % 13) / 12f)
                val phase = (idx * 1.618f) % (2f * PI.toFloat())
                val speed = 1.1f + 0.9f * (((idx * 17) % 7) / 6f)
                list.add(Bulb(c, size, col[0], col[1], col[2], intensity, 0.30f, phase, speed))
                idx++
            }
        }
        // 工作室生活光：窗口天光、台灯暖光与地面阳光斑的缓慢呼吸（与串灯闪烁叠加）
        list.add(Bulb(Vec3(-1.95f, 0.10f, -0.55f), 0.58f, 1.0f, 0.94f, 0.78f, 0.11f, 0.18f, 0.4f, 0.35f))
        list.add(Bulb(Vec3(1.90f, 0.05f, -0.55f), 0.38f, 1.0f, 0.78f, 0.40f, 0.22f, 0.10f, 1.3f, 0.80f))
        list.add(Bulb(Vec3(-1.60f, -1.46f, -0.20f), 0.90f, 1.0f, 0.85f, 0.55f, 0.085f, 0.16f, 2.1f, 0.28f))
        bulbs = list.toTypedArray()
    }

    private fun createDust() {
        val quad = floatArrayOf(-1f, -1f, 1f, -1f, -1f, 1f, 1f, 1f)
        val quadBuf = ByteBuffer.allocateDirect(quad.size * 4)
            .order(ByteOrder.nativeOrder()).asFloatBuffer().put(quad)
        quadBuf.position(0)

        val rnd = Random(0x5EED1234L)
        val inst = FloatArray(DUST_COUNT * 7)
        var k = 0
        for (i in 0 until DUST_COUNT) {
            var x: Float
            var y: Float
            var z: Float
            var radial: Float
            do {
                x = (rnd.nextFloat() * 2f - 1f) * 2.15f
                y = -0.92f + rnd.nextFloat() * 1.95f
                z = (rnd.nextFloat() * 2f - 1f) * 2.15f
                radial = sqrt(x * x + z * z)
            } while (radial < 0.55f || radial > 2.12f)
            inst[k++] = x
            inst[k++] = y
            inst[k++] = z
            inst[k++] = rnd.nextFloat()
            val sizeBase = rnd.nextFloat()
            inst[k++] = 0.006f + sizeBase * sizeBase * 0.014f
            inst[k++] = 0.45f + rnd.nextFloat() * 0.65f
            inst[k++] = 0.50f + rnd.nextFloat() * 0.50f
        }
        val instBuf = ByteBuffer.allocateDirect(inst.size * 4)
            .order(ByteOrder.nativeOrder()).asFloatBuffer().put(inst)
        instBuf.position(0)

        val vaos = IntArray(1)
        GLES30.glGenVertexArrays(1, vaos, 0)
        dustVao = vaos[0]
        val vbos = IntArray(2)
        GLES30.glGenBuffers(2, vbos, 0)
        dustQuadVbo = vbos[0]
        dustInstanceVbo = vbos[1]

        GLES30.glBindVertexArray(dustVao)
        GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, dustQuadVbo)
        GLES30.glBufferData(GLES30.GL_ARRAY_BUFFER, quad.size * 4, quadBuf, GLES30.GL_STATIC_DRAW)
        GLES30.glEnableVertexAttribArray(0)
        GLES30.glVertexAttribPointer(0, 2, GLES30.GL_FLOAT, false, 8, 0)

        GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, dustInstanceVbo)
        GLES30.glBufferData(GLES30.GL_ARRAY_BUFFER, inst.size * 4, instBuf, GLES30.GL_STATIC_DRAW)
        GLES30.glEnableVertexAttribArray(2)
        GLES30.glVertexAttribPointer(2, 3, GLES30.GL_FLOAT, false, 28, 0)
        GLES30.glVertexAttribDivisor(2, 1)
        GLES30.glEnableVertexAttribArray(3)
        GLES30.glVertexAttribPointer(3, 4, GLES30.GL_FLOAT, false, 28, 12)
        GLES30.glVertexAttribDivisor(3, 1)

        GLES30.glBindVertexArray(0)
        GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, 0)
        dustReady = true
    }

    /**
     * 串灯 + 洗墙柔光：加法混合，不写深度，在环境之后、照片之前绘制。
     */
    fun drawFairyLights(
        res: GlResources,
        viewProj: FloatArray,
        camRight: Vec3,
        camUp: Vec3,
        camForward: Vec3,
        time: Float
    ) {
        if (bulbs.isEmpty()) return
        GLES30.glDisable(GLES30.GL_CULL_FACE)
        GLES30.glDisable(GLES30.GL_DEPTH_TEST)
        GLES30.glDepthMask(false)
        GLES30.glEnable(GLES30.GL_BLEND)
        GLES30.glBlendFunc(GLES30.GL_ONE, GLES30.GL_ONE)

        GLES30.glUseProgram(res.auraProgram)
        GLES30.glUniformMatrix4fv(res.auraViewProjLoc, 1, false, viewProj, 0)
        GLES30.glUniform1f(res.auraFalloffLoc, 2.6f)
        val normal = -camForward
        for (b in bulbs) {
            Mat4.modelFromBasis(b.center, camRight, camUp, normal, b.size, b.size, model)
            GLES30.glUniformMatrix4fv(res.auraModelLoc, 1, false, model, 0)
            val tw = 1f - b.twinkleAmp + b.twinkleAmp * sin(time * b.speed + b.phase)
            GLES30.glUniform4f(res.auraColorLoc, b.r, b.g, b.b, b.intensity * tw)
            res.quad.draw()
        }

        GLES30.glDisable(GLES30.GL_BLEND)
        GLES30.glDepthMask(true)
        GLES30.glEnable(GLES30.GL_DEPTH_TEST)
    }

    /**
     * 漂浮光尘：实例化公告板，启用深度测试（被照片卡片遮挡），不写深度。
     * @param opacity 放大聚焦时由渲染器调低，避免光尘落在放大照片上干扰阅读。
     */
    fun drawDust(
        res: GlResources,
        viewProj: FloatArray,
        right: Vec3,
        up: Vec3,
        time: Float,
        opacity: Float
    ) {
        if (!dustReady || opacity <= 0.01f) return
        GLES30.glDisable(GLES30.GL_CULL_FACE)
        GLES30.glEnable(GLES30.GL_DEPTH_TEST)
        GLES30.glDepthFunc(GLES30.GL_LEQUAL)
        GLES30.glDepthMask(false)
        GLES30.glEnable(GLES30.GL_BLEND)
        GLES30.glBlendFunc(GLES30.GL_ONE, GLES30.GL_ONE)

        GLES30.glUseProgram(res.particleProgram)
        GLES30.glUniformMatrix4fv(res.particleViewProjLoc, 1, false, viewProj, 0)
        GLES30.glUniform1f(res.particleTimeLoc, time)
        GLES30.glUniform3f(res.particleRightLoc, right.x, right.y, right.z)
        GLES30.glUniform3f(res.particleUpLoc, up.x, up.y, up.z)
        GLES30.glUniform1f(res.particleOpacityLoc, opacity)
        GLES30.glBindVertexArray(dustVao)
        GLES30.glDrawArraysInstanced(GLES30.GL_TRIANGLE_STRIP, 0, 4, DUST_COUNT)
        GLES30.glBindVertexArray(0)

        GLES30.glDisable(GLES30.GL_BLEND)
        GLES30.glDepthMask(true)
    }

    fun release() {
        if (dustQuadVbo != 0) {
            GLES30.glDeleteBuffers(1, intArrayOf(dustQuadVbo), 0)
            dustQuadVbo = 0
        }
        if (dustInstanceVbo != 0) {
            GLES30.glDeleteBuffers(1, intArrayOf(dustInstanceVbo), 0)
            dustInstanceVbo = 0
        }
        if (dustVao != 0) {
            GLES30.glDeleteVertexArrays(1, intArrayOf(dustVao), 0)
            dustVao = 0
        }
        dustReady = false
        bulbs = emptyArray()
    }

    companion object {
        private const val BULBS_PER_WALL = 11
        private const val DUST_COUNT = 110
    }
}
