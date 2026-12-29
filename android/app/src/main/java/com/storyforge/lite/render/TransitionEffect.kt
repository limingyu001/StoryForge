package com.storyforge.lite.render

import android.content.Context
import android.opengl.GLES20
import androidx.media3.common.VideoFrameProcessingException
import androidx.media3.common.util.GlProgram
import androidx.media3.common.util.GlUtil
import androidx.media3.common.util.Size
import androidx.media3.common.util.UnstableApi
import androidx.media3.effect.BaseGlShaderProgram
import androidx.media3.effect.GlEffect
import com.storyforge.lite.editing.TransitionSupport

/**
 * P12 export-only cross dissolve: the outgoing (primary/top) clip fades its alpha from 1 to 0 over
 * the transition window while the incoming clip window is rendered beneath it by a secondary
 * sequence, so the composite is out*(1-p) + in*p. Preview keeps the hard cut and never mounts this
 * effect. The data model still carries the full transition (type / duration / alignment / curve).
 */
@OptIn(UnstableApi::class)
class CrossDissolveEffect(
    private val startLocalMs: Double,
    private val windowDurationMs: Int,
    private val curve: String,
    private val outgoing: Boolean,
) : GlEffect {
    override fun toGlShaderProgram(context: Context, useHdr: Boolean): BaseGlShaderProgram =
        CrossDissolveShaderProgram(startLocalMs, windowDurationMs, curve, outgoing)
}

/** Pure opacity helper shared with unit tests. */
object CrossDissolveMath {
    fun opacityAt(
        localMs: Double,
        windowDurationMs: Int,
        curve: String,
        startLocalMs: Double = 0.0,
        outgoing: Boolean = false,
    ): Double {
        val duration = windowDurationMs.coerceAtLeast(1).toDouble()
        val raw = ((localMs - startLocalMs) / duration).coerceIn(0.0, 1.0)
        val eased = TransitionSupport.dissolveProgress(curve, raw)
        return if (outgoing) (1.0 - eased).coerceIn(0.0, 1.0) else eased
    }
}

@OptIn(UnstableApi::class)
private class CrossDissolveShaderProgram(
    private val startLocalMs: Double,
    private val windowDurationMs: Int,
    private val curve: String,
    private val outgoing: Boolean,
) : BaseGlShaderProgram(false, 1) {
    private val glProgram: GlProgram

    init {
        try {
            glProgram = GlProgram(VERTEX_SHADER, FRAGMENT_SHADER)
            glProgram.setBufferAttribute(
                "aFramePosition",
                GlUtil.getNormalizedCoordinateBounds(),
                GlUtil.HOMOGENEOUS_COORDINATE_VECTOR_SIZE,
            )
        } catch (e: Exception) {
            throw VideoFrameProcessingException(e)
        }
    }

    override fun configure(inputWidth: Int, inputHeight: Int): Size =
        Size(inputWidth, inputHeight)

    override fun drawFrame(inputTexId: Int, presentationTimeUs: Long) {
        try {
            val opacity = CrossDissolveMath
                .opacityAt(presentationTimeUs / 1000.0, windowDurationMs, curve, startLocalMs, outgoing)
                .toFloat()
            glProgram.use()
            glProgram.setSamplerTexIdUniform("uTexSampler", inputTexId, 0)
            glProgram.setFloatUniform("uOpacity", opacity)
            glProgram.bindAttributesAndUniforms()
            GLES20.glDisable(GLES20.GL_BLEND)
            GLES20.glDrawArrays(GLES20.GL_TRIANGLE_STRIP, 0, 4)
            GlUtil.checkGlError()
        } catch (e: GlUtil.GlException) {
            throw VideoFrameProcessingException(e, presentationTimeUs)
        }
    }

    override fun release() {
        try {
            super.release()
            glProgram.delete()
        } catch (e: GlUtil.GlException) {
            throw VideoFrameProcessingException(e)
        }
    }

    private companion object {
        const val VERTEX_SHADER = """#version 100
attribute vec4 aFramePosition;
varying vec2 vTexCoord;
void main() {
  gl_Position = aFramePosition;
  vTexCoord = aFramePosition.xy * 0.5 + 0.5;
}
"""
        const val FRAGMENT_SHADER = """#version 100
#ifdef GL_FRAGMENT_PRECISION_HIGH
precision highp float;
#else
precision mediump float;
#endif
uniform sampler2D uTexSampler;
uniform float uOpacity;
varying vec2 vTexCoord;
void main() {
  vec4 color = texture2D(uTexSampler, vTexCoord);
  // DefaultVideoCompositor expects straight alpha for secondary/primary inputs.
  gl_FragColor = vec4(color.rgb, color.a * uOpacity);
}
"""
    }
}
