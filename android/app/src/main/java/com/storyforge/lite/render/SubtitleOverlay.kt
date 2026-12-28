package com.storyforge.lite.render

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Typeface
import androidx.media3.common.OverlaySettings
import androidx.media3.effect.BitmapOverlay
import androidx.media3.effect.StaticOverlaySettings
import com.storyforge.lite.editing.doubleVal
import com.storyforge.lite.editing.intVal
import com.storyforge.lite.editing.objVal
import com.storyforge.lite.editing.strVal
import kotlinx.serialization.json.JsonObject
import kotlin.math.max
import kotlin.math.min

/** One text overlay (subtitle/title) mapped onto the output timeline in milliseconds. */
data class OverlayTextEntry(
    val startMs: Int,
    val endMs: Int,
    val content: String,
    val role: String,
    val style: JsonObject?,
    val xPct: Double,
    val yPct: Double,
)

/**
 * Rasterizes timeline text items into full-frame ARGB bitmaps and lets Media3's OverlayEffect draw the
 * entry active at each presentation timestamp. A transparent full-frame bitmap is returned outside text
 * ranges so the overlay texture size never changes during playback/export.
 */
class SubtitleBitmapOverlay(
    private val entries: List<OverlayTextEntry>,
    private val width: Int,
    private val height: Int,
) : BitmapOverlay() {
    private val cache = HashMap<Int, Bitmap>()
    private val blank: Bitmap = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
    private val settings: OverlaySettings = StaticOverlaySettings.Builder()
        .setScale(1f, 1f)
        .setBackgroundFrameAnchor(0.5f, 0.5f)
        .setOverlayFrameAnchor(0.5f, 0.5f)
        .build()

    override fun getBitmap(presentationTimeUs: Long): Bitmap {
        val ms = (presentationTimeUs / 1000L).toInt()
        val index = entries.indexOfFirst { ms >= it.startMs && ms < it.endMs }
        if (index < 0) return blank
        return cache.getOrPut(index) { renderEntry(entries[index]) }
    }

    override fun getOverlaySettings(presentationTimeUs: Long): OverlaySettings = settings

    override fun release() {
        super.release()
        cache.values.forEach { runCatching { it.recycle() } }
        cache.clear()
        runCatching { blank.recycle() }
    }

    private fun parseColor(raw: String?, fallback: Int): Int = try {
        if (raw.isNullOrBlank()) fallback else Color.parseColor(raw)
    } catch (_: Exception) {
        fallback
    }

    private fun wrapLines(text: String, paint: Paint, maxChars: Int, maxWidth: Float): List<String> {
        val result = ArrayList<String>()
        for (paragraph in text.split('\n')) {
            val trimmed = paragraph.trim()
            if (trimmed.isEmpty()) continue
            var line = StringBuilder()
            for (ch in trimmed) {
                val candidate = line.toString() + ch
                if (line.isNotEmpty() && (line.length >= maxChars || paint.measureText(candidate) > maxWidth)) {
                    result.add(line.toString())
                    line = StringBuilder().append(ch)
                } else {
                    line.append(ch)
                }
            }
            if (line.isNotEmpty()) result.add(line.toString())
        }
        return result
    }

    private fun renderEntry(entry: OverlayTextEntry): Bitmap {
        val bitmap = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bitmap)
        val style = entry.style
        val scale = min(width, height) / 1080f
        val fontSize = ((style?.objVal("font")?.intVal("size_px") ?: 54).coerceIn(12, 200)) * scale
        val fillColor = parseColor(style?.objVal("fill")?.strVal("color") ?: "#FFFFFF", Color.WHITE)
        val fillOpacity = (style?.objVal("fill")?.doubleVal("opacity") ?: 1.0).coerceIn(0.0, 1.0)
        val strokeColor = parseColor(style?.objVal("stroke")?.strVal("color") ?: "#000000", Color.BLACK)
        val strokeOpacity = (style?.objVal("stroke")?.doubleVal("opacity") ?: 0.9).coerceIn(0.0, 1.0)
        val strokeWidth = ((style?.objVal("stroke")?.intVal("width_px") ?: 4).coerceAtLeast(0)) * scale
        val lineHeightRatio = (style?.doubleVal("line_height") ?: 1.25).coerceIn(1.0, 2.0).toFloat()
        val maxChars = (style?.intVal("max_chars_per_line") ?: 18).coerceIn(6, 40)
        val boldTypeface = Typeface.create("sans-serif", Typeface.BOLD)
        val measure = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            textSize = fontSize
            typeface = boldTypeface
            textAlign = Paint.Align.CENTER
        }
        val lines = wrapLines(entry.content, measure, maxChars, width * 0.9f)
        if (lines.isEmpty()) return bitmap
        val lineHeight = fontSize * lineHeightRatio
        val totalHeight = lineHeight * lines.size
        val cx = width * (entry.xPct.coerceIn(0.0, 100.0) / 100.0).toFloat()
        val cy = height * (entry.yPct.coerceIn(0.0, 100.0) / 100.0).toFloat()
        val top = cy - totalHeight / 2f
        val fill = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = fillColor
            alpha = (fillOpacity * 255).toInt().coerceIn(0, 255)
            textSize = fontSize
            typeface = measure.typeface
            textAlign = Paint.Align.CENTER
        }
        val stroke = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = strokeColor
            alpha = (strokeOpacity * 255).toInt().coerceIn(0, 255)
            textSize = fontSize
            typeface = measure.typeface
            textAlign = Paint.Align.CENTER
            this.style = Paint.Style.STROKE
            this.strokeWidth = max(1f, strokeWidth)
            strokeJoin = Paint.Join.ROUND
        }
        val metrics = fill.fontMetrics
        for ((index, line) in lines.withIndex()) {
            val baseline = top + lineHeight * index + (lineHeight + metrics.descent - metrics.ascent) / 2f - metrics.descent
            if (strokeWidth > 0f) canvas.drawText(line, cx, baseline, stroke)
            canvas.drawText(line, cx, baseline, fill)
        }
        return bitmap
    }
}
