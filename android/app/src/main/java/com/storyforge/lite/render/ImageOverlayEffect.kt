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
import java.io.File
import java.io.FileInputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/** One active static image sticker mapped onto the output timeline in milliseconds. */
data class OverlayImageEntry(
    val id: String,
    val assetId: String,
    val assetName: String,
    val file: File,
    val startMs: Int,
    val endMs: Int,
    val fit: String,
    val blendMode: String,
    val transform: OverlaySupport.TransformValues,
)

/** Pure-ish Android bitmap helpers for static sticker layers (PC layers.py fit/transform rules). */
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
     * Renders the sticker into a full-frame ARGB bitmap at frameW x frameH following PC
     * layers.py: fit (contain/cover/original; original scales by output/format), then zoom about
     * the frame center, clockwise rotation, opacity and x/y translation in format coordinates.
     */
    fun render(
        source: DecodedSource,
        frameW: Int,
        frameH: Int,
        formatW: Int,
        formatH: Int,
        entry: OverlayImageEntry,
    ): Bitmap {
        val opacity = entry.transform.opacity.coerceIn(0.0, 1.0)
        val origW = source.width.toDouble()
        val origH = source.height.toDouble()
        val decW = source.bitmap.width.toDouble().coerceAtLeast(1.0)
        val decH = source.bitmap.height.toDouble().coerceAtLeast(1.0)
        val scaleX = frameW.toDouble() / max(1, formatW).toDouble()
        val scaleY = frameH.toDouble() / max(1, formatH).toDouble()
        val placement = OverlaySupport.fitPlacement(
            entry.fit,
            origW,
            origH,
            frameW.toDouble(),
            frameH.toDouble(),
            max(1, formatW).toDouble(),
            max(1, formatH).toDouble(),
        )
        val displayW = placement.width
        val displayH = placement.height
        // Stage 1: PC _fit_overlay_image() crops/fits into a full-frame transparent layer first.
        // Keeping this separate is essential for fit=cover (overflow is clipped before zoom).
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

        // Stage 2: PC apply_static_transform() zoom -> rotate clockwise -> translate x/y.
        val full = Bitmap.createBitmap(frameW, frameH, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(full)
        val paint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG).apply {
            alpha = (opacity * 255.0).roundToInt().coerceIn(0, 255)
        }
        val matrix = Matrix()
        val userScale = entry.transform.scale
        if (kotlin.math.abs(userScale - 1.0) > 0.0005) {
            matrix.postScale(userScale.toFloat(), userScale.toFloat(), frameW / 2f, frameH / 2f)
        }
        if (kotlin.math.abs(entry.transform.rotation) > 0.0005) {
            matrix.postRotate(entry.transform.rotation.toFloat(), frameW / 2f, frameH / 2f)
        }
        val tx = entry.transform.x * scaleX
        val ty = entry.transform.y * scaleY
        if (kotlin.math.abs(tx) > 0.0005 || kotlin.math.abs(ty) > 0.0005) {
            matrix.postTranslate(tx.toFloat(), ty.toFloat())
        }
        canvas.drawBitmap(fitFrame, matrix, paint)
        fitFrame.recycle()
        return full
    }
}

/**
 * P10 custom GL effect for one static image overlay. Uses the PC alpha-aware blend formula for
 * normal/multiply/screen/overlay; unsupported PC blend modes fall back to normal before this
 * effect is built (with a warning in CompositionBuilder).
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
    private var decoded: ImageOverlayBitmapRenderer.DecodedSource? = null
    private var cachedBitmap: Bitmap? = null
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
            cachedBitmap = null
            cachedGeneration = -1
        }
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

    private fun overlayTextureFor(presentationTimeUs: Long): Int {
        if (failed) return C.INDEX_UNSET
        val ms = presentationTimeUs / 1000L
        if (ms < entry.startMs || ms >= entry.endMs) return C.INDEX_UNSET
        if (frameWidth <= 0 || frameHeight <= 0) return C.INDEX_UNSET
        var bitmap = cachedBitmap
        if (bitmap == null || bitmap.isRecycled) {
            val source = decoded ?: ImageOverlayBitmapRenderer.decode(entry.file).also { decoded = it }
            if (source == null) {
                failed = true
                Log.w("ImageOverlay", "decode_failed file=${entry.file.name} asset=${entry.assetId}")
                return C.INDEX_UNSET
            }
            bitmap = ImageOverlayBitmapRenderer.render(source, frameWidth, frameHeight, formatWidth, formatHeight, entry)
            cachedBitmap = bitmap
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
            glProgram.use()
            glProgram.setSamplerTexIdUniform("uVideoTexSampler", inputTexId, 0)
            glProgram.setSamplerTexIdUniform(
                "uOverlayTexSampler",
                if (active) overlayTex else inputTexId,
                1,
            )
            glProgram.setIntUniform("uBlendMode", OverlaySupport.blendModeIndex(entry.blendMode))
            glProgram.setFloatUniform("uOverlayActive", if (active) 1f else 0f)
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
        cachedBitmap = null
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
  vec4 top = texture2D(uOverlayTexSampler, vTexCoord);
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
