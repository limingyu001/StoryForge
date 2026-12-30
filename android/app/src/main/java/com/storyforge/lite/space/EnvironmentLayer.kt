package com.storyforge.lite.space

import android.opengl.GLES30
import java.io.File
import java.io.FileInputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder

/**
 * 环境层：只负责采样烘焙好的工作室房间 cubemap，每个眼睛一次全屏绘制。
 * 首次进入时由 EnvironmentCache 生成/读取六面原始数据并上传 GPU，之后每帧只采样，不重建。
 */
class EnvironmentLayer {
    private var cubeTex = 0
    private var ready = false

    fun onSurfaceCreated(envDir: File) {
        ready = false
        if (cubeTex != 0) {
            GLES30.glDeleteTextures(1, intArrayOf(cubeTex), 0)
            cubeTex = 0
        }
        val size = StudioEnvironment.SIZE
        val faceSize = size * size * 4
        val ids = IntArray(1)
        GLES30.glGenTextures(1, ids, 0)
        cubeTex = ids[0]
        GLES30.glBindTexture(GLES30.GL_TEXTURE_CUBE_MAP, cubeTex)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_CUBE_MAP, GLES30.GL_TEXTURE_MIN_FILTER, GLES30.GL_LINEAR)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_CUBE_MAP, GLES30.GL_TEXTURE_MAG_FILTER, GLES30.GL_LINEAR)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_CUBE_MAP, GLES30.GL_TEXTURE_WRAP_S, GLES30.GL_CLAMP_TO_EDGE)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_CUBE_MAP, GLES30.GL_TEXTURE_WRAP_T, GLES30.GL_CLAMP_TO_EDGE)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_CUBE_MAP, GLES30.GL_TEXTURE_WRAP_R, GLES30.GL_CLAMP_TO_EDGE)

        var fromFile: Boolean
        try {
            val file = EnvironmentCache.ensureCached(envDir)
            val direct = ByteBuffer.allocateDirect(faceSize).order(ByteOrder.nativeOrder())
            FileInputStream(file).channel.use { channel ->
                for (face in 0 until StudioEnvironment.FACE_COUNT) {
                    direct.clear()
                    var pos = face.toLong() * faceSize.toLong()
                    while (direct.hasRemaining()) {
                        val n = channel.read(direct, pos)
                        if (n <= 0) break
                        pos += n
                    }
                    if (direct.position() != faceSize) throw IllegalStateException("Short read on env face $face")
                    direct.flip()
                    GLES30.glTexImage2D(
                        GLES30.GL_TEXTURE_CUBE_MAP_POSITIVE_X + face, 0, GLES30.GL_RGBA8,
                        size, size, 0, GLES30.GL_RGBA, GLES30.GL_UNSIGNED_BYTE, direct
                    )
                }
            }
            fromFile = true
        } catch (e: Exception) {
            fromFile = false
        }

        if (!fromFile) {
            // 磁盘缓存不可用时仍保证房间可用：直接生成到内存再上传。
            val faces = StudioEnvironment.generate(StudioEnvironment.SIZE)
            val direct = ByteBuffer.allocateDirect(faceSize).order(ByteOrder.nativeOrder())
            for (face in 0 until StudioEnvironment.FACE_COUNT) {
                direct.clear()
                direct.put(faces[face])
                direct.flip()
                GLES30.glTexImage2D(
                    GLES30.GL_TEXTURE_CUBE_MAP_POSITIVE_X + face, 0, GLES30.GL_RGBA8,
                    size, size, 0, GLES30.GL_RGBA, GLES30.GL_UNSIGNED_BYTE, direct
                )
            }
        }

        GLES30.glBindTexture(GLES30.GL_TEXTURE_CUBE_MAP, 0)
        GlUtil.requireNoError("EnvironmentLayer.onSurfaceCreated")
        ready = true
    }

    /**
     * @param viewRotRowMajor 行主序 3x3 world→camera 旋转（GLSL mat3 按列主序接收后恰好是它的转置，
     *                        即 camera→world）
     * @param tanX aspect * srcTanHalfY
     * @param tanY srcTanHalfY（已含畸变 overscan 的源视场）
     */
    fun draw(res: GlResources, viewRotRowMajor: FloatArray, tanX: Float, tanY: Float) {
        if (!ready) return
        GLES30.glDisable(GLES30.GL_DEPTH_TEST)
        GLES30.glDisable(GLES30.GL_BLEND)
        GLES30.glDepthMask(false)

        GLES30.glUseProgram(res.envProgram)
        GLES30.glUniformMatrix3fv(res.envWorldFromCamLoc, 1, false, viewRotRowMajor, 0)
        GLES30.glUniform2f(res.envTanLoc, tanX, tanY)
        GLES30.glActiveTexture(GLES30.GL_TEXTURE0)
        GLES30.glBindTexture(GLES30.GL_TEXTURE_CUBE_MAP, cubeTex)
        GLES30.glUniform1i(res.envCubeLoc, 0)
        res.quad.draw()

        GLES30.glDepthMask(true)
    }

    fun release() {
        if (cubeTex != 0) {
            GLES30.glDeleteTextures(1, intArrayOf(cubeTex), 0)
            cubeTex = 0
        }
        ready = false
    }
}
