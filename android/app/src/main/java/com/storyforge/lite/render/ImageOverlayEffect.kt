package com.storyforge.lite.render

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Matrix
import android.graphics.Paint
import android.opengl.GLES20
import android.util.Log
import androidx.media3.common.C
import androidx.media3.common.VideoFrameProcessingException
import androidx.media3.common.util.GlProgram
import androidx.media3.common.util.GlUtil
import androidx.media3.common.util.Size
import androidx.media3.common.util.UnstableApi
import androidx.media3.effect.BaseGlShaderProgram
import androidx.media3.effect.GlEffect
import com.storyforge.lite.editing.OverlaySupport
import com.storyforge.lite.editing.TransformSupport
import java.io.File
import java.io.FileInputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.max

/** One active image sticker mapped onto the output timeline in milliseconds (P10 + P11 keyframes). */
data class OverlayImageEntry(
    val id: String,
    val assetId: String,
    val assetName: String,
    val file: File? = null,
    val startMs: Int,
    val endMs: Int,
    val fit: String,
    val blendMode: String,
    val transform: TransformSupport.TransformSpec,
    val preloaded: ImageOverlayBitmapRenderer.DecodedSource? = null,
)

/** Pure-ish Android bitmap helpers for static sticker layers (PC layers.py fit stage). */
object ImageOverlayBitmapRenderer {
    private const val TAG = "ImageOverlay"
    private const val MAX_DECODE_SIDE = 2048

    data class DecodedSource(val bitmap: Bitmap, val width: Int, val height: Int)

    fun isGifHeader(file: File): Boolean {
        return try {
            val header = ByteArray(6)
            FileInputStream(file).use { stream ->
                if (stream.read(header) != 6) return false
            }
            val text = String(header, Charsets.US_ASCII)
            text == "GIF87a" || text == "GIF89a"
        } catch (_: Exception) {
            false
        }
    }

    fun decodeBounds(file: File): Pair<Int, Int>? {
        val options = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        try {
            BitmapFactory.decodeFile(file.path, options)
        } catch (_: Exception) {
            return null
        }
        if (options.outWidth <= 0 || options.outHeight <= 0) return null
        return options.outWidth to options.outHeight
    }

    fun decode(file: File): DecodedSource? {
        val (origW, origH) = decodeBounds(file) ?: return null
        var sample = 1
        while (max(origW, origH) / sample > MAX_DECODE_SIDE) sample *= 2
        val options = BitmapFactory.Options().apply {
            inSampleSize = sample
            inPreferredConfig = Bitmap.Config.ARGB_8888
        }
        val decoded = try {
            BitmapFactory.decodeFile(file.path, options)
        } catch (_: Exception) {
            null
        } ?: return null
        return DecodedSource(decoded, origW, origH)
    }

    /**
     * Stage 1 of PC layers.py fit: fit (contain/cover/original; original scales by
     * output/format) into a full-frame transparent bitmap. Keeping this static lets the GL
     * effect apply animated zoom/rotation/opacity/translation per frame (P11) instead of
     * re-rasterizing the whole frame on the CPU.
     */
    fun renderFitLayer(
        source: DecodedSource,
        frameW: Int,
        frameH: Int,
        formatW: Int,
        formatH: Int,
        fit: String,
    ): Bitmap {
        val origW = source.width.toDouble()
        val origH = source.height.toDouble()
        val decW = source.bitmap.width.toDouble().coerceAtLeast(1.0)
        val decH = source.bitmap.height.toDouble().coerceAtLeast(1.0)
        val placement = OverlaySupport.fitPlacement(
            fit,
            origW,
            origH,
            frameW.toDouble(),
            frameH.toDouble(),
            max(1, formatW).toDouble(),
            max(1, formatH).toDouble(),
        )
        val displayW = placement.width
        val displayH = placement.height
        val fitFrame = Bitmap.createBitmap(frameW, frameH, Bitmap.Config.ARGB_8888)
        val fitCanvas = Canvas(fitFrame)
        val fitPaint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
        val fitMatrix = Matrix()
        fitMatrix.postScale((origW / decW).toFloat(), (origH / decH).toFloat())
        fitMatrix.postScale((displayW / origW).toFloat(), (displayH / origH).toFloat())
        fitMatrix.postTranslate(
            ((frameW - displayW) / 2.0).toFloat(),
            ((frameH - displayH) / 2.0).toFloat(),
        )
        fitCanvas.drawBitmap(source.bitmap, fitMatrix, fitPaint)
        return fitFrame
    }
}

/**
 * P11 custom GL effect for one static/animated image overlay. Fit is baked once into a
 * full-frame texture (P10 lesson: cover overflow is clipped before zoom). Transform values are
 * evaluated per presentation timestamp by TransformSupport (PC animation.py) and passed as
 * inverse-sampling uniforms; blending keeps the PC alpha-aware formulas for v1 modes.
 */
@OptIn(UnstableApi::class)
class ImageOverlayEffect(
    private val entry: OverlayImageEntry,
    private val formatWidth: Int,
    private val formatHeight: Int,
) : GlEffect {
    override fun toGlShaderProgram(context: Context, useHdr: Boolean): BaseGlShaderProgram =
        ImageOverlayShaderProgram(entry, formatWidth, formatHeight)
}

@OptIn(UnstableApi::class)
private class ImageOverlayShaderProgram(
    private val entry: OverlayImageEntry,
    private val formatWidth: Int,
    private val formatHeight: Int,
) : BaseGlShaderProgram(false, 1) {
    private val glProgram: GlProgram
    private var frameWidth = 0
    private var frameHeight = 0
    private var frameAspect = 1.0f
    private var decoded: ImageOverlayBitmapRenderer.DecodedSource? = null
    private var cachedFitBitmap: Bitmap? = null
    private var cachedGeneration = -1
    private var overlayTexId = C.INDEX_UNSET
    private var failed = false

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
        if (frameWidth != inputWidth || frameHeight != inputHeight) {
            frameWidth = inputWidth
            frameHeight = inputHeight
            cachedFitBitmap = null
            cachedGeneration = -1
        }
        frameAspect = (inputWidth.toFloat() / inputHeight.coerceAtLeast(1).toFloat()).coerceAtLeast(0.01f)
        return Size(inputWidth, inputHeight)
    }

    private fun uploadBitmap(texId: Int, bitmap: Bitmap) {
        val width = bitmap.width
        val height = bitmap.height
        val pixels = IntArray(width * height)
        bitmap.getPixels(pixels, 0, width, 0, 0, width, height)
        val buffer = ByteBuffer.allocateDirect(width * height * 4).order(ByteOrder.nativeOrder())
        // Flip rows so GL v=0 matches the bottom of the Android bitmap, aligned with video frames.
        for (y in 0 until height) {
            val sourceRow = height - 1 - y
            val rowOffset = sourceRow * width
            for (x in 0 until width) {
                val color = pixels[rowOffset + x]
                buffer.put(((color ushr 16) and 0xFF).toByte())
                buffer.put(((color ushr 8) and 0xFF).toByte())
                buffer.put((color and 0xFF).toByte())
                buffer.put(((color ushr 24) and 0xFF).toByte())
            }
        }
        buffer.position(0)
        GlUtil.bindTexture(GLES20.GL_TEXTURE_2D, texId, GLES20.GL_LINEAR)
        GLES20.glPixelStorei(GLES20.GL_UNPACK_ALIGNMENT, 1)
        GLES20.glTexImage2D(
            GLES20.GL_TEXTURE_2D,
            0,
            GLES20.GL_RGBA,
            width,
            height,
            0,
            GLES20.GL_RGBA,
            GLES20.GL_UNSIGNED_BYTE,
            buffer,
        )
        GlUtil.checkGlError()
    }

    private fun isActive(ms: Long): Boolean = ms >= entry.startMs && ms < entry.endMs

    private fun overlayTextureFor(presentationTimeUs: Long): Int {
        if (failed) return C.INDEX_UNSET
        val ms = presentationTimeUs / 1000L
        if (!isActive(ms)) return C.INDEX_UNSET
        if (frameWidth <= 0 || frameHeight <= 0) return C.INDEX_UNSET
        var bitmap = cachedFitBitmap
        if (bitmap == null || bitmap.isRecycled) {
            val source = decoded ?: entry.preloaded ?: entry.file?.let { ImageOverlayBitmapRenderer.decode(it).also { decoded = it } }
            if (source == null) {
                failed = true
                Log.w("ImageOverlay", "decode_failed file=${entry.file?.name ?: "art_text"} asset=${entry.assetId}")
                return C.INDEX_UNSET
            }
            bitmap = ImageOverlayBitmapRenderer.renderFitLayer(
                source,
                frameWidth,
                frameHeight,
                formatWidth,
                formatHeight,
                entry.fit,
            )
            cachedFitBitmap = bitmap
            cachedGeneration = -1
        }
        if (bitmap.generationId != cachedGeneration) {
            if (overlayTexId == C.INDEX_UNSET) overlayTexId = GlUtil.generateTexture()
            uploadBitmap(overlayTexId, bitmap)
            cachedGeneration = bitmap.generationId
        }
        return overlayTexId
    }

    override fun drawFrame(inputTexId: Int, presentationTimeUs: Long) {
        try {
            val overlayTex = overlayTextureFor(presentationTimeUs)
            val active = overlayTex != C.INDEX_UNSET
            val sampling = if (active) {
                val localMs = presentationTimeUs / 1000.0 - entry.startMs.toDouble()
                TransformGeometry.sampling(entry.transform.evaluate(localMs), formatWidth, formatHeight)
            } else {
                null
            }
            glProgram.use()
            glProgram.setSamplerTexIdUniform("uVideoTexSampler", inputTexId, 0)
            glProgram.setSamplerTexIdUniform(
                "uOverlayTexSampler",
                if (active) overlayTex else inputTexId,
                1,
            )
            glProgram.setIntUniform("uBlendMode", OverlaySupport.blendModeIndex(entry.blendMode))
            glProgram.setFloatUniform("uOverlayActive", if (active) 1f else 0f)
            if (sampling != null) {
                glProgram.setFloatUniform("uL00", sampling.l00.toFloat())
                glProgram.setFloatUniform("uL01", sampling.l01.toFloat())
                glProgram.setFloatUniform("uL10", sampling.l10.toFloat())
                glProgram.setFloatUniform("uL11", sampling.l11.toFloat())
                glProgram.setFloatUniform("uTx", sampling.tx.toFloat())
                glProgram.setFloatUniform("uTy", sampling.ty.toFloat())
                glProgram.setFloatUniform("uOpacity", sampling.opacity.toFloat())
                glProgram.setFloatUniform("uAspect", frameAspect)
            }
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
            if (overlayTexId != C.INDEX_UNSET) {
                GlUtil.deleteTexture(overlayTexId)
                overlayTexId = C.INDEX_UNSET
            }
        } catch (e: GlUtil.GlException) {
            throw VideoFrameProcessingException(e)
        }
        // Do not recycle bitmaps in release(): Media3 may tear down/recreate shader programs
        // while frames still reference them (same P6 lesson as SubtitleOverlay).
        cachedFitBitmap = null
        decoded = null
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
uniform sampler2D uVideoTexSampler;
uniform sampler2D uOverlayTexSampler;
uniform int uBlendMode;
uniform float uOverlayActive;
uniform float uL00;
uniform float uL01;
uniform float uL10;
uniform float uL11;
uniform float uTx;
uniform float uTy;
uniform float uOpacity;
uniform float uAspect;
varying vec2 vTexCoord;
float pcBlend(float b, float t) {
  if (uBlendMode == 1) {
    return b * t;
  }
  if (uBlendMode == 2) {
    return b + t - b * t;
  }
  if (uBlendMode == 3) {
    if (b <= 0.5) {
      return 2.0 * b * t;
    }
    return 1.0 - 2.0 * (1.0 - b) * (1.0 - t);
  }
  return t;
}
void main() {
  vec4 base = texture2D(uVideoTexSampler, vTexCoord);
  if (uOverlayActive < 0.5) {
    gl_FragColor = base;
    return;
  }
  vec2 d = vec2((vTexCoord.x - 0.5 - uTx) * uAspect, vTexCoord.y - 0.5 - uTy);
  vec2 srcQ = vec2(
    uL00 * d.x + uL01 * d.y,
    uL10 * d.x + uL11 * d.y
  );
  vec2 src = vec2(0.5 + srcQ.x / uAspect, 0.5 + srcQ.y);
  vec4 top = vec4(0.0);
  if (src.x >= 0.0 && src.x <= 1.0 && src.y >= 0.0 && src.y <= 1.0) {
    top = texture2D(uOverlayTexSampler, src);
    top.a *= uOpacity;
  }
  float ba = clamp(base.a, 0.0, 1.0);
  float ta = clamp(top.a, 0.0, 1.0);
  float outA = ta + ba * (1.0 - ta);
  if (outA <= 0.000001) {
    gl_FragColor = vec4(0.0);
    return;
  }
  vec3 blended = vec3(
    pcBlend(base.r, top.r),
    pcBlend(base.g, top.g),
    pcBlend(base.b, top.b)
  );
  vec3 outRgb = (ta * (1.0 - ba) * top.rgb + ta * ba * blended + (1.0 - ta) * ba * base.rgb) / outA;
  gl_FragColor = vec4(clamp(outRgb, 0.0, 1.0), clamp(outA, 0.0, 1.0));
}
"""
    }
}
