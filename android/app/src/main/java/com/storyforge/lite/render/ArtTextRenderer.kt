package com.storyforge.lite.render

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Typeface
import com.storyforge.lite.editing.ArtTextOp
import com.storyforge.lite.editing.ArtTextScene
import com.storyforge.lite.editing.ArtTextSupport
import kotlinx.serialization.json.JsonObject
import java.io.File
import kotlin.math.max
import kotlin.math.roundToInt

/** Project font available to the art-text renderer. */
data class ProjectFontRef(val family: String, val name: String, val file: File)

/** Renders a P18 art-text template SVG subset to an ARGB bitmap with Android Canvas. */
object ArtTextRenderer {
    fun render(
        templateBytes: ByteArray,
        slots: JsonObject?,
        metaFonts: JsonObject?,
        projectFonts: List<ProjectFontRef>,
        targetWidth: Int,
    ): Bitmap? {
        val width = max(16, targetWidth)
        val overrides = buildOverrides(metaFonts, projectFonts)
        val scene = ArtTextSupport.buildScene(templateBytes, slots, overrides)
        return rasterize(scene, templateBytes, projectFonts, width)
    }

    private fun buildOverrides(metaFonts: JsonObject?, projectFonts: List<ProjectFontRef>): Map<String, String> {
        val result = LinkedHashMap<String, String>()
        val metaFontList = metaFonts?.get("fonts") as? kotlinx.serialization.json.JsonArray
        metaFontList?.forEach { element ->
            val obj = element as? JsonObject ?: return@forEach
            val family = (obj["family"] as? kotlinx.serialization.json.JsonPrimitive)?.content ?: return@forEach
            val mapped = (obj["project_font_family"] as? kotlinx.serialization.json.JsonPrimitive)?.content
            if (!mapped.isNullOrBlank()) result[family] = mapped
        }
        for (font in projectFonts) {
            if (font.family.isNotBlank() && font.family !in result) result[font.family] = font.family
        }
        return result
    }

    private fun rasterize(
        scene: ArtTextScene,
        templateBytes: ByteArray,
        projectFonts: List<ProjectFontRef>,
        targetWidth: Int,
    ): Bitmap {
        val scale = targetWidth.toFloat() / max(1, scene.canvas.width).toFloat()
        val targetHeight = max(1, (scene.canvas.height * scale).roundToInt())
        val bitmap = Bitmap.createBitmap(targetWidth, targetHeight, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bitmap)
        canvas.scale(scale, scale)
        val typefaceCache = HashMap<String, Typeface>()
        for (op in scene.ops) {
            when (op) {
                is ArtTextOp.Rect -> {
                    val color = op.fill ?: continue
                    val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                        this.color = color
                        alpha = (op.opacity.coerceIn(0f, 1f) * 255f).roundToInt().coerceIn(0, 255)
                        style = Paint.Style.FILL
                    }
                    val left = minOf(op.x, op.x + op.width)
                    val top = minOf(op.y, op.y + op.height)
                    val right = maxOf(op.x, op.x + op.width)
                    val bottom = maxOf(op.y, op.y + op.height)
                    if (op.rx > 0.1f) {
                        val r = op.rx
                        canvas.drawRoundRect(RectF(left, top, right, bottom), r, r, paint)
                    } else {
                        canvas.drawRect(left, top, right, bottom, paint)
                    }
                }
                is ArtTextOp.Circle -> {
                    val color = op.fill ?: continue
                    val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                        this.color = color
                        alpha = (op.opacity.coerceIn(0f, 1f) * 255f).roundToInt().coerceIn(0, 255)
                        style = Paint.Style.FILL
                    }
                    canvas.drawCircle(op.cx, op.cy, op.r, paint)
                }
                is ArtTextOp.Ellipse -> {
                    val color = op.fill ?: continue
                    val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                        this.color = color
                        alpha = (op.opacity.coerceIn(0f, 1f) * 255f).roundToInt().coerceIn(0, 255)
                        style = Paint.Style.FILL
                    }
                    canvas.drawOval(RectF(op.cx - op.rx, op.cy - op.ry, op.cx + op.rx, op.cy + op.ry), paint)
                }
                is ArtTextOp.Line -> {
                    val color = op.stroke ?: continue
                    val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                        this.color = color
                        alpha = (op.opacity.coerceIn(0f, 1f) * 255f).roundToInt().coerceIn(0, 255)
                        style = Paint.Style.STROKE
                        strokeWidth = op.strokeWidth
                        strokeCap = Paint.Cap.ROUND
                    }
                    canvas.drawLine(op.x1, op.y1, op.x2, op.y2, paint)
                }
                is ArtTextOp.Text -> {
                    val face = resolveTypeface(op.fontFamily, op.fontWeight, projectFonts, typefaceCache)
                    val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                        typeface = face
                        textSize = op.fontSize.coerceAtLeast(1f)
                        color = op.fill
                        alpha = (op.opacity.coerceIn(0f, 1f) * 255f).roundToInt().coerceIn(0, 255)
                        textAlign = when (op.textAnchor.lowercase()) {
                            "middle" -> Paint.Align.CENTER
                            "end" -> Paint.Align.RIGHT
                            else -> Paint.Align.LEFT
                        }
                        letterSpacing = (op.letterSpacing / op.fontSize.coerceAtLeast(1f)).coerceIn(-1f, 10f)
                    }
                    val lines = op.text.split('\n')
                    val lineHeight = op.fontSize * 1.2f
                    lines.forEachIndexed { index, line ->
                        if (line.isNotEmpty()) {
                            canvas.drawText(line, op.x, op.y + index * lineHeight, paint)
                        }
                    }
                }
            }
        }
        return bitmap
    }

    private fun resolveTypeface(
        familyList: String,
        weight: Int,
        projectFonts: List<ProjectFontRef>,
        cache: HashMap<String, Typeface>,
    ): Typeface {
        val requested = familyList.split(',').map { it.trim().trim('"', '\'').trim() }.filter { it.isNotEmpty() }
        for (family in requested) {
            val key = family.lowercase()
            val projectFont = projectFonts.firstOrNull {
                it.family.trim().lowercase() == key || it.name.trim().lowercase() == key
            }
            if (projectFont != null) {
                val cached = cache[key]
                if (cached != null) return cached
                val loaded = runCatching { Typeface.createFromFile(projectFont.file) }.getOrNull()
                if (loaded != null) {
                    cache[key] = loaded
                    return loaded
                }
            }
        }
        val primary = requested.firstOrNull() ?: return Typeface.SANS_SERIF
        val base = runCatching { Typeface.create(primary, Typeface.NORMAL) }.getOrNull() ?: run {
            val lower = primary.lowercase()
            when {
                lower.contains("serif") || lower.contains("宋") || lower.contains("楷") -> Typeface.SERIF
                lower.contains("mono") -> Typeface.MONOSPACE
                else -> Typeface.SANS_SERIF
            }
        }
        return runCatching { Typeface.create(base, weight.coerceIn(100, 900), false) }.getOrDefault(base)
    }
}
