package com.storyforge.lite.space

import android.graphics.SurfaceTexture
import android.opengl.GLES11Ext
import android.opengl.GLES30
import android.os.Handler
import android.os.Looper
import android.view.Surface
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.FloatBuffer

/**
 * 视频外部纹理桥（只在 GL 线程调用公开方法）：
 * 把 ExoPlayer 输出到 SurfaceTexture 的 OES 帧每帧拷进一张 1024×1024 2D FBO 纹理，
 * 供现有 photoProgram（2D 纹理 + 翻 V 采样）直接绘制到中央大屏。
 */
class VideoTextureBridge(private val videoPlayer: SpaceVideoPlayer?) {
    private var oesTex = 0
    private var surfaceTexture: SurfaceTexture? = null
    private var surface: Surface? = null
    private var fboId = 0
    private var fboTex = 0
    private var program = 0
    private var texMatrixLoc = -1
    private val quad = QuadVao()
    private val texMatrix = FloatArray(16)
    private val stMatrixScratch = FloatArray(16)

    @Volatile
    private var frameAvailable = false
    private var glReady = false

    var hasFrame: Boolean = false
        private set

    fun onSurfaceCreated() {
        releaseGl()
        val ids = IntArray(1)
        GLES30.glGenTextures(1, ids, 0)
        oesTex = ids[0]
        GLES30.glBindTexture(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, oesTex)
        GLES30.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES30.GL_TEXTURE_MIN_FILTER, GLES30.GL_LINEAR)
        GLES30.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES30.GL_TEXTURE_MAG_FILTER, GLES30.GL_LINEAR)
        GLES30.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES30.GL_TEXTURE_WRAP_S, GLES30.GL_CLAMP_TO_EDGE)
        GLES30.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES30.GL_TEXTURE_WRAP_T, GLES30.GL_CLAMP_TO_EDGE)
        GLES30.glBindTexture(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, 0)

        val oldSt = surfaceTexture
        val oldSurface = surface
        val st = SurfaceTexture(oesTex)
        st.setOnFrameAvailableListener { frameAvailable = true }
        surfaceTexture = st
        val s = Surface(st)
        surface = s
        videoPlayer?.setSurface(s)
        if (oldSurface != null || oldSt != null) {
            Handler(Looper.getMainLooper()).post {
                runCatching { oldSurface?.release() }
                runCatching { oldSt?.release() }
            }
        }

        GLES30.glGenFramebuffers(1, ids, 0)
        fboId = ids[0]
        GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, fboId)
        GLES30.glGenTextures(1, ids, 0)
        fboTex = ids[0]
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, fboTex)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_MIN_FILTER, GLES30.GL_LINEAR)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_MAG_FILTER, GLES30.GL_LINEAR)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_WRAP_S, GLES30.GL_CLAMP_TO_EDGE)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_WRAP_T, GLES30.GL_CLAMP_TO_EDGE)
        GLES30.glTexImage2D(
            GLES30.GL_TEXTURE_2D, 0, GLES30.GL_RGBA8, FBO_SIZE, FBO_SIZE, 0,
            GLES30.GL_RGBA, GLES30.GL_UNSIGNED_BYTE, null
        )
        GLES30.glFramebufferTexture2D(
            GLES30.GL_FRAMEBUFFER, GLES30.GL_COLOR_ATTACHMENT0, GLES30.GL_TEXTURE_2D, fboTex, 0
        )
        GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, 0)
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, 0)

        program = GlUtil.createProgram(OES_VS, OES_FS)
        texMatrixLoc = GLES30.glGetUniformLocation(program, "uTexMatrix")
        quad.create()
        glReady = true
        frameAvailable = false
        hasFrame = false
    }

    /** 每帧调用：有新帧则更新外部纹理并拷入 FBO；返回当前是否有可用视频帧。 */
    fun updateFrame(): Boolean {
        if (!glReady) return false
        if (frameAvailable) {
            val st = surfaceTexture ?: return hasFrame
            try {
                st.updateTexImage()
                st.getTransformMatrix(stMatrixScratch)
                java.lang.System.arraycopy(stMatrixScratch, 0, texMatrix, 0, 16)
                frameAvailable = false
                blit()
                hasFrame = true
            } catch (_: Exception) {
                frameAvailable = false
            }
        }
        return hasFrame
    }

    private fun blit() {
        GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, fboId)
        GLES30.glViewport(0, 0, FBO_SIZE, FBO_SIZE)
        GLES30.glDisable(GLES30.GL_DEPTH_TEST)
        GLES30.glDisable(GLES30.GL_BLEND)
        GLES30.glColorMask(true, true, true, true)
        GLES30.glClearColor(0f, 0f, 0f, 1f)
        GLES30.glClear(GLES30.GL_COLOR_BUFFER_BIT)
        GLES30.glUseProgram(program)
        GLES30.glActiveTexture(GLES30.GL_TEXTURE0)
        GLES30.glBindTexture(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, oesTex)
        GLES30.glUniform1i(GLES30.glGetUniformLocation(program, "uTex"), 0)
        GLES30.glUniformMatrix4fv(texMatrixLoc, 1, false, texMatrix, 0)
        quad.draw()
        GLES30.glBindTexture(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, 0)
        GLES30.glBindFramebuffer(GLES30.GL_FRAMEBUFFER, 0)
        GLES30.glEnable(GLES30.GL_DEPTH_TEST)
    }

    fun clearFrame() {
        hasFrame = false
        frameAvailable = false
    }

    fun frameTextureId(): Int = if (hasFrame) fboTex else 0

    private fun releaseGl() {
        glReady = false
        if (program != 0) {
            GLES30.glDeleteProgram(program)
            program = 0
        }
        if (fboId != 0) {
            GLES30.glDeleteFramebuffers(1, intArrayOf(fboId), 0)
            fboId = 0
        }
        if (fboTex != 0) {
            GLES30.glDeleteTextures(1, intArrayOf(fboTex), 0)
            fboTex = 0
        }
        if (oesTex != 0) {
            GLES30.glDeleteTextures(1, intArrayOf(oesTex), 0)
            oesTex = 0
        }
        quad.release()
        hasFrame = false
        frameAvailable = false
        val oldSt = surfaceTexture
        val oldSurface = surface
        surfaceTexture = null
        surface = null
        videoPlayer?.setSurface(null)
        if (oldSurface != null || oldSt != null) {
            Handler(Looper.getMainLooper()).post {
                runCatching { oldSurface?.release() }
                runCatching { oldSt?.release() }
            }
        }
    }

    fun release() {
        releaseGl()
    }

    companion object {
        private const val FBO_SIZE = 1024

        private const val OES_VS = """#version 300 es
precision highp float;
layout(location = 0) in vec2 aPos;
layout(location = 1) in vec2 aUv;
out vec2 vUv;
void main() {
    vUv = aUv;
    // 翻转 Y 渲染进 FBO，使 FBO 的 V=0 对应画面上方，与 Bitmap 2D 纹理约定一致。
    gl_Position = vec4(aPos.x, -aPos.y, 0.0, 1.0);
}
"""

        private const val OES_FS = """#version 300 es
#extension GL_OES_EGL_image_external_essl3 : require
precision highp float;
uniform samplerExternalOES uTex;
uniform mat4 uTexMatrix;
in vec2 vUv;
out vec4 fragColor;
void main() {
    vec2 uv = (uTexMatrix * vec4(vUv, 0.0, 1.0)).xy;
    fragColor = texture(uTex, uv);
}
"""
    }
}
