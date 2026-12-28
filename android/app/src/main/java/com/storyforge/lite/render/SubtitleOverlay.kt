package com.storyforge.lite.render

import android.graphics.Bitmap
import android.graphics.BlurMaskFilter
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Typeface
import android.os.Build
import androidx.media3.common.OverlaySettings
import androidx.media3.effect.BitmapOverlay
import androidx.media3.effect.StaticOverlaySettings
import com.storyforge.lite.editing.TextStyleSupport
import com.storyforge.lite.editing.TextStyleValues
import com.storyforge.lite.editing.objVal
import com.storyforge.lite.editing.strVal
import kotlinx.serialization.json.JsonObject
import kotlin.math.max
import kotlin.math.roundToInt

/** One text overlay (subtitle/title) mapped onto the output timeline in milliseconds. */
data class OverlayTextEntry(
    val startMs: Int,
    val endMs: Int,
    val content: String,
    val role: String,
    val style: JsonObject?,
    val xPct: Double = 50.0,
    val yPct: Double = 82.0,
    val transformX: Double? = null,
    val transformY: Double? = null,
    val hasTransform: Boolean = false,
)

/**
 * Rasterizes timeline text items into full-frame ARGB bitmaps and lets Media3's OverlayEffect draw
 * the entry active at each presentation timestamp. The drawing follows PC rendering/text_render.py
 * for the P7 static style subset: background rounded box -> shadow -> stroke -> fill, wrapped by
 * safe_area width, with block placement by item.transform+anchor (PC) or style.position (legacy
 * Android documents). A transparent full-frame bitmap is returned outside text ranges so the
 * overlay texture size never changes during playback/export.
 */
class SubtitleBitmapOverlay(
    private val entries: List<OverlayTextEntry>,
    private val width: Int,
    private val height: Int,
    private val formatWidth: Int = 1920,
    private val formatHeight: Int = 1080,
) : BitmapOverlay() {
    private val cache = HashMap<Int, Bitmap>()
    private var blank: Bitmap? = null
    private val settings: OverlaySettings = StaticOverlaySettings.Builder()
        .setScale(1f, 1f)
        .setBackgroundFrameAnchor(0.5f, 0.5f)
        .setOverlayFrameAnchor(0.5f, 0.5f)
        .build()

    private fun blankBitmap(): Bitmap {
        val current = blank
        if (current != null && !current.isRecycled) return current
        return Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888).also { blank = it }
    }

    override fun getBitmap(presentationTimeUs: Long): Bitmap {
        val ms = (presentationTimeUs / 1000L).toInt()
        val index = entries.indexOfFirst { ms >= it.startMs && ms < it.endMs }
        if (index < 0) return blankBitmap()
        val cached = cache[index]
        if (cached != null && !cached.isRecycled) return cached
        return renderEntry(entries[index]).also { cache[index] = it }
    }

    override fun getOverlaySettings(presentationTimeUs: Long): OverlaySettings = settings

    override fun release() {
        // Media3 reuses the same TextureOverlay instance when it tears down and recreates the
        // OverlayShaderProgram at per-item effect boundaries. Do not recycle cached/blank bitmaps
        // here or the next frame in a subtitle gap uploads a recycled bitmap and fails with
        // VIDEO_FRAME_PROCESSING_FAILED. They are reclaimed with this overlay/composition by GC.
        super.release()
    }

    private fun argb(rgb: Int, opacity: Double): Int {
        val alpha = (opacity.coerceIn(0.0, 1.0) * 255.0).roundToInt().coerceIn(0, 255)
        return (alpha shl 24) or (rgb and 0xFFFFFF)
    }

    private fun typefaceFor(values: TextStyleValues): Typeface {
        val familyName = values.family.trim().ifEmpty { TextStyleSupport.DEFAULT_FAMILY }
        val base = runCatching { Typeface.create(familyName, Typeface.NORMAL) }.getOrNull()
            ?: when {
                familyName.contains("serif", ignoreCase = true) ||
                    familyName.contains("宋", ignoreCase = true) ||
                    familyName.contains("楷", ignoreCase = true) ||
                    familyName.equals("Georgia", ignoreCase = true) -> Typeface.create(Typeface.SERIF, Typeface.NORMAL)
                familyName.contains("mono", ignoreCase = true) -> Typeface.create(Typeface.MONOSPACE, Typeface.NORMAL)
                else -> Typeface.create(Typeface.SANS_SERIF, Typeface.NORMAL)
            }
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            runCatching { Typeface.create(base, values.weight, values.italic) }.getOrDefault(base)
        } else {
            val legacyStyle = (if (values.weight >= 600) Typeface.BOLD else Typeface.NORMAL) or
                (if (values.italic) Typeface.ITALIC else 0)
            Typeface.create(base, legacyStyle)
        }
    }

    /** Android BlurMaskFilter radius -> Skia sigma = radius * 0.57735 + 0.5; match Pillow sigma. */
    private fun blurRadiusForSigma(sigma: Float): Float {
        if (sigma <= 0f) return 0f
        return (((sigma - 0.5f) / 0.57735f).coerceAtLeast(0.5f))
    }

    private fun renderEntry(entry: OverlayTextEntry): Bitmap {
        val values = TextStyleSupport.parseStyle(entry.style, entry.role)
        val metrics = TextStyleSupport.scaleMetrics(values, width, height, formatWidth, formatHeight)
        val face = typefaceFor(values)
        val measurePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            typeface = face
            textSize = metrics.fontSizePx.toFloat()
            textAlign = Paint.Align.LEFT
        }
        val lines = TextStyleSupport.wrapText(entry.content, metrics.maxWidthPx) { text -> measurePaint.measureText(text) }
        val lineWidths = lines.map { measurePaint.measureText(it).toInt() }
        val layout = TextStyleSupport.layoutBlock(values, metrics, lines, lineWidths)
        val blockWidth = max(1, layout.blockWidth)
        val blockHeight = max(1, layout.blockHeight)
        val block = Bitmap.createBitmap(blockWidth, blockHeight, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(block)
        val extra = layout.extra.toFloat()
        val textWidth = layout.textWidth.toFloat()
        val padding = metrics.backgroundPaddingPx

        // 1. Background rounded rectangle (PC only draws it when opacity > 0 and padding > 0).
        if (values.backgroundOpacity > 0.0 && padding > 0) {
            val bgPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                color = argb(values.backgroundColor, values.backgroundOpacity)
                style = Paint.Style.FILL
            }
            val pad = padding.toFloat()
            val radius = max(0f, padding / 2f)
            val left = extra - pad
            val top = extra - pad
            val right = extra + layout.textWidth + pad
            val bottom = extra + layout.textHeight + pad
            canvas.drawRoundRect(RectF(left, top, right, bottom), radius, radius, bgPaint)
        }

        val fontMetrics = measurePaint.fontMetrics
        fun lineLeft(index: Int): Float {
            val lineWidth = lineWidths.getOrElse(index) { 0 }.toFloat()
            return when (values.alignment) {
                "left" -> extra
                "right" -> extra + textWidth - lineWidth
                else -> extra + (textWidth - lineWidth) / 2f
            }
        }
        fun baseline(index: Int): Float =
            extra + index * layout.lineHeightPx - fontMetrics.ascent

        // 2. Shadow: glyphs expanded by the stroke width, then blurred by shadow.blur_px.
        if (values.shadowOpacity > 0.0) {
            val shadowPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                typeface = face
                textSize = metrics.fontSizePx.toFloat()
                textAlign = Paint.Align.LEFT
                color = argb(values.shadowColor, values.shadowOpacity)
                style = if (metrics.strokeWidthPx > 0) Paint.Style.FILL_AND_STROKE else Paint.Style.FILL
                strokeWidth = metrics.strokeWidthPx * 2f
                strokeJoin = Paint.Join.ROUND
            }
            if (metrics.shadowBlurPx > 0f) {
                shadowPaint.maskFilter = BlurMaskFilter(blurRadiusForSigma(metrics.shadowBlurPx.toFloat()), BlurMaskFilter.Blur.NORMAL)
            }
            val dx = metrics.shadowOffsetX.toFloat()
            val dy = metrics.shadowOffsetY.toFloat()
            for ((index, line) in lines.withIndex()) {
                if (line.isEmpty()) continue
                canvas.drawText(line, lineLeft(index) + dx, baseline(index) + dy, shadowPaint)
            }
        }

        // 3. Stroke then fill (Pillow draws stroke_width outward; Android stroke is centered, so 2x).
        if (metrics.strokeWidthPx > 0 && values.strokeOpacity > 0.0) {
            val strokePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                typeface = face
                textSize = metrics.fontSizePx.toFloat()
                textAlign = Paint.Align.LEFT
                color = argb(values.strokeColor, values.strokeOpacity)
                style = Paint.Style.STROKE
                strokeWidth = metrics.strokeWidthPx * 2f
                strokeJoin = Paint.Join.ROUND
            }
            for ((index, line) in lines.withIndex()) {
                if (line.isEmpty()) continue
                canvas.drawText(line, lineLeft(index), baseline(index), strokePaint)
            }
        }
        val fillPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            typeface = face
            textSize = metrics.fontSizePx.toFloat()
            textAlign = Paint.Align.LEFT
            color = argb(values.fillColor, values.fillOpacity)
            style = Paint.Style.FILL
        }
        for ((index, line) in lines.withIndex()) {
            if (line.isEmpty()) continue
            canvas.drawText(line, lineLeft(index), baseline(index), fillPaint)
        }

        val full = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
        val (left, top) = TextStyleSupport.blockOrigin(
            values = values,
            metrics = metrics,
            layout = layout,
            outputWidth = width,
            outputHeight = height,
            transformX = entry.transformX,
            transformY = entry.transformY,
            hasTransform = entry.hasTransform,
        )
        Canvas(full).drawBitmap(block, left.roundToInt().toFloat(), top.roundToInt().toFloat(), null)
        block.recycle()
        return full
    }
}
