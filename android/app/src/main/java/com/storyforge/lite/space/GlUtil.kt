package com.storyforge.lite.space

import android.graphics.Bitmap
import android.opengl.GLES30
import android.opengl.GLUtils
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.FloatBuffer
import kotlin.math.min

object GlUtil {
    private const val GL_TEXTURE_MAX_ANISOTROPY_EXT = 0x84FE
    private const val GL_MAX_TEXTURE_MAX_ANISOTROPY_EXT = 0x84FF

    private var anisoQueried = false
    private var supportsAniso = false
    private var maxAniso = 1f

    fun createProgram(vertexSource: String, fragmentSource: String): Int {
        val vs = compileShader(GLES30.GL_VERTEX_SHADER, vertexSource, "vertex")
        val fs = compileShader(GLES30.GL_FRAGMENT_SHADER, fragmentSource, "fragment")
        val program = GLES30.glCreateProgram()
        if (program == 0) {
            GLES30.glDeleteShader(vs)
            GLES30.glDeleteShader(fs)
            throw RuntimeException("glCreateProgram failed")
        }
        GLES30.glAttachShader(program, vs)
        GLES30.glAttachShader(program, fs)
        GLES30.glLinkProgram(program)
        val status = IntArray(1)
        GLES30.glGetProgramiv(program, GLES30.GL_LINK_STATUS, status, 0)
        GLES30.glDeleteShader(vs)
        GLES30.glDeleteShader(fs)
        if (status[0] == 0) {
            val log = GLES30.glGetProgramInfoLog(program)
            GLES30.glDeleteProgram(program)
            throw RuntimeException("Program link failed: $log")
        }
        return program
    }

    private fun compileShader(type: Int, source: String, label: String): Int {
        val shader = GLES30.glCreateShader(type)
        GLES30.glShaderSource(shader, source)
        GLES30.glCompileShader(shader)
        val status = IntArray(1)
        GLES30.glGetShaderiv(shader, GLES30.GL_COMPILE_STATUS, status, 0)
        if (status[0] == 0) {
            val log = GLES30.glGetShaderInfoLog(shader)
            GLES30.glDeleteShader(shader)
            throw RuntimeException("$label shader compile failed: $log")
        }
        return shader
    }

    fun requireNoError(label: String) {
        val err = GLES30.glGetError()
        if (err != GLES30.GL_NO_ERROR) {
            throw RuntimeException("OpenGL error after $label: 0x" + Integer.toHexString(err))
        }
    }

    private fun queryAnisotropy() {
        if (anisoQueried) return
        anisoQueried = true
        val extensions = GLES30.glGetString(GLES30.GL_EXTENSIONS) ?: return
        if (!extensions.contains("GL_EXT_texture_filter_anisotropic")) return
        val arr = FloatArray(1)
        GLES30.glGetFloatv(GL_MAX_TEXTURE_MAX_ANISOTROPY_EXT, arr, 0)
        if (arr[0] > 1f) {
            supportsAniso = true
            maxAniso = arr[0]
        }
    }

    /** 给当前绑定的 GL_TEXTURE_2D 设置参数；必须在 glBindTexture 之后、上传之后调用。 */
    fun configureTexture2D(mipmaps: Boolean, anisotropy: Boolean) {
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_WRAP_S, GLES30.GL_CLAMP_TO_EDGE)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_WRAP_T, GLES30.GL_CLAMP_TO_EDGE)
        GLES30.glTexParameteri(
            GLES30.GL_TEXTURE_2D,
            GLES30.GL_TEXTURE_MIN_FILTER,
            if (mipmaps) GLES30.GL_LINEAR_MIPMAP_LINEAR else GLES30.GL_LINEAR
        )
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_MAG_FILTER, GLES30.GL_LINEAR)
        if (mipmaps) GLES30.glGenerateMipmap(GLES30.GL_TEXTURE_2D)
        if (anisotropy) {
            queryAnisotropy()
            if (supportsAniso) {
                GLES30.glTexParameterf(GLES30.GL_TEXTURE_2D, GL_TEXTURE_MAX_ANISOTROPY_EXT, min(8f, maxAniso))
            }
        }
    }

    /** 由 Bitmap 创建带/不带 mipmap 的 2D 纹理。纹理 V=0 对应 Bitmap 顶行，采样端需翻转 V。 */
    fun createTextureFromBitmap(bitmap: Bitmap, mipmaps: Boolean, anisotropy: Boolean): Int {
        val ids = IntArray(1)
        GLES30.glGenTextures(1, ids, 0)
        if (ids[0] == 0) throw RuntimeException("glGenTextures failed")
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, ids[0])
        GLUtils.texImage2D(GLES30.GL_TEXTURE_2D, 0, bitmap, 0)
        configureTexture2D(mipmaps, anisotropy)
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, 0)
        return ids[0]
    }

    fun deleteTexture(id: Int) {
        if (id != 0) {
            GLES30.glDeleteTextures(1, intArrayOf(id), 0)
        }
    }
}

/** 全屏 / 四边形共用 VAO：位置 [-1,1]^2（location 0），UV [0,1]（location 1），TRIANGLE_STRIP 4 顶点。 */
class QuadVao {
    private var vao = 0
    private var vbo = 0

    fun create() {
        val data = floatArrayOf(
            -1f, -1f, 0f, 0f,
            1f, -1f, 1f, 0f,
            -1f, 1f, 0f, 1f,
            1f, 1f, 1f, 1f
        )
        val buffer: FloatBuffer = ByteBuffer.allocateDirect(data.size * 4)
            .order(ByteOrder.nativeOrder())
            .asFloatBuffer()
            .put(data)
        buffer.position(0)

        val vaos = IntArray(1)
        GLES30.glGenVertexArrays(1, vaos, 0)
        vao = vaos[0]
        val vbos = IntArray(1)
        GLES30.glGenBuffers(1, vbos, 0)
        vbo = vbos[0]

        GLES30.glBindVertexArray(vao)
        GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, vbo)
        GLES30.glBufferData(GLES30.GL_ARRAY_BUFFER, data.size * 4, buffer, GLES30.GL_STATIC_DRAW)
        GLES30.glEnableVertexAttribArray(0)
        GLES30.glVertexAttribPointer(0, 2, GLES30.GL_FLOAT, false, 16, 0)
        GLES30.glEnableVertexAttribArray(1)
        GLES30.glVertexAttribPointer(1, 2, GLES30.GL_FLOAT, false, 16, 8)
        GLES30.glBindVertexArray(0)
        GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, 0)
    }

    fun draw() {
        GLES30.glBindVertexArray(vao)
        GLES30.glDrawArrays(GLES30.GL_TRIANGLE_STRIP, 0, 4)
        GLES30.glBindVertexArray(0)
    }

    fun release() {
        if (vbo != 0) {
            GLES30.glDeleteBuffers(1, intArrayOf(vbo), 0)
            vbo = 0
        }
        if (vao != 0) {
            GLES30.glDeleteVertexArrays(1, intArrayOf(vao), 0)
            vao = 0
        }
    }
}
