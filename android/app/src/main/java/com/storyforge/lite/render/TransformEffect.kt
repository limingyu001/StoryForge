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
import com.storyforge.lite.editing.TransformSupport
import kotlin.math.cos
import kotlin.math.max
import kotlin.math.sin

/**
 * P11 transform sampling math shared by clip/overlay GL effects. Matches PC geometry:
 * zoom about frame center -> clockwise rotation about center -> translate x/y in format
 * coordinates (output = format scaled) -> opacity. The shader samples with the inverse map
 * in normalized GL coordinates (x right, y up, v=0 bottom).
 */
object TransformGeometry {
    data class Sampling(
        val l00: Double,
        val l01: Double,
        val l10: Double,
        val l11: Double,
        val tx: Double,
        val ty: Double,
        val opacity: Double,
    )

    fun sampling(values: TransformSupport.Evaluated, formatWidth: Int, formatHeight: Int): Sampling {
        val scale = if (values.scale.isFinite() && values.scale > 0.0) values.scale else 1.0
        val theta = Math.toRadians(values.rotation)
        val c = cos(theta)
        val s = sin(theta)
        return Sampling(
            l00 = c / scale,
            l01 = -s / scale,
            l10 = s / scale,
            l11 = c / scale,
            tx = values.x / max(1, formatWidth).toDouble(),
            ty = -values.y / max(1, formatHeight).toDouble(),
            opacity = values.opacity.coerceIn(0.0, 1.0),
        )
    }

    fun sourceU(sampling: Sampling, u: Double, v: Double, aspect: Double = 1.0): Double {
        val a = if (aspect.isFinite() && aspect > 0.0) aspect else 1.0
        val dx = (u - 0.5 - sampling.tx) * a
        val dy = v - 0.5 - sampling.ty
        return 0.5 + (sampling.l00 * dx + sampling.l01 * dy) / a
    }

    fun sourceV(sampling: Sampling, u: Double, v: Double, aspect: Double = 1.0): Double {
        val a = if (aspect.isFinite() && aspect > 0.0) aspect else 1.0
        val dx = (u - 0.5 - sampling.tx) * a
        val dy = v - 0.5 - sampling.ty
        return 0.5 + (sampling.l10 * dx + sampling.l11 * dy)
    }

}

/** Per-clip P11 transform effect (V1 video/image clips) evaluated at presentationTimeUs. */
@OptIn(UnstableApi::class)
class ClipTransformEffect(
    private val spec: TransformSupport.TransformSpec,
    private val formatWidth: Int,
    private val formatHeight: Int,
) : GlEffect {
    override fun toGlShaderProgram(context: Context, useHdr: Boolean): BaseGlShaderProgram =
        ClipTransformShaderProgram(spec, formatWidth, formatHeight)
}

@OptIn(UnstableApi::class)
private class ClipTransformShaderProgram(
    private val spec: TransformSupport.TransformSpec,
    private val formatWidth: Int,
    private val formatHeight: Int,
) : BaseGlShaderProgram(false, 1) {
    private val glProgram: GlProgram
    private var frameAspect = 1.0f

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

    override fun configure(inputWidth: Int, inputHeight: Int): Size {
        frameAspect = (inputWidth.toFloat() / inputHeight.coerceAtLeast(1).toFloat()).coerceAtLeast(0.01f)
        return Size(inputWidth, inputHeight)
    }

    override fun drawFrame(inputTexId: Int, presentationTimeUs: Long) {
        try {
            val localMs = presentationTimeUs / 1000.0
            val values = spec.evaluate(localMs)
            val sampling = TransformGeometry.sampling(values, formatWidth, formatHeight)
            glProgram.use()
            glProgram.setSamplerTexIdUniform("uTexSampler", inputTexId, 0)
            glProgram.setFloatUniform("uL00", sampling.l00.toFloat())
            glProgram.setFloatUniform("uL01", sampling.l01.toFloat())
            glProgram.setFloatUniform("uL10", sampling.l10.toFloat())
            glProgram.setFloatUniform("uL11", sampling.l11.toFloat())
            glProgram.setFloatUniform("uTx", sampling.tx.toFloat())
            glProgram.setFloatUniform("uTy", sampling.ty.toFloat())
            glProgram.setFloatUniform("uOpacity", sampling.opacity.toFloat())
            glProgram.setFloatUniform("uAspect", frameAspect)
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
uniform float uL00;
uniform float uL01;
uniform float uL10;
uniform float uL11;
uniform float uTx;
uniform float uTy;
uniform float uOpacity;
uniform float uAspect;
varying vec2 vTexCoord;
void main() {
  vec2 d = vec2((vTexCoord.x - 0.5 - uTx) * uAspect, vTexCoord.y - 0.5 - uTy);
  vec2 srcQ = vec2(
    uL00 * d.x + uL01 * d.y,
    uL10 * d.x + uL11 * d.y
  );
  vec2 src = vec2(0.5 + srcQ.x / uAspect, 0.5 + srcQ.y);
  if (src.x < 0.0 || src.x > 1.0 || src.y < 0.0 || src.y > 1.0) {
    gl_FragColor = vec4(0.0);
    return;
  }
  vec4 color = texture2D(uTexSampler, src);
  float alpha = color.a * uOpacity;
  gl_FragColor = vec4(color.rgb * uOpacity, alpha);
}
"""
    }
}
