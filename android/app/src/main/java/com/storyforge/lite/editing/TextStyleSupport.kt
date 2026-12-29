package com.storyforge.lite.editing

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.roundToInt

/** One built-in P7 text style template. */
data class TextStylePreset(
    val id: String,
    val name: String,
    val description: String,
    val style: JsonObject,
)

/** Parsed static text style values (PC TextVisualStyle subset), defaults applied. */
data class TextStyleValues(
    val family: String,
    val fontAssetId: String? = null,
    val sizePx: Int,
    val weight: Int,
    val italic: Boolean,
    val fillColor: Int,
    val fillOpacity: Double,
    val strokeColor: Int,
    val strokeOpacity: Double,
    val strokeWidthPx: Int,
    val shadowColor: Int,
    val shadowOpacity: Double,
    val shadowBlurPx: Double,
    val shadowOffsetX: Double,
    val shadowOffsetY: Double,
    val backgroundColor: Int,
    val backgroundOpacity: Double,
    val backgroundPaddingPx: Int,
    val anchor: String,
    val xPct: Double,
    val yPct: Double,
    val alignment: String,
    val lineHeight: Double,
    val maxCharsPerLine: Int,
    val safeWidthPct: Double,
    val safeHeightPct: Double,
)

/** Values scaled from document format pixels to the output frame, mirroring PC layers.py. */
data class ScaledTextMetrics(
    val scaleX: Double,
    val scaleY: Double,
    val fontSizePx: Int,
    val strokeWidthPx: Int,
    val backgroundPaddingPx: Int,
    val shadowBlurPx: Double,
    val shadowOffsetX: Double,
    val shadowOffsetY: Double,
    val lineHeightPx: Int,
    val maxWidthPx: Int,
)

/** Text block bounds in output pixels, including the same symmetric margins as PC text_render.py. */
data class TextBlockLayout(
    val textWidth: Int,
    val textHeight: Int,
    val extra: Int,
    val blockWidth: Int,
    val blockHeight: Int,
    val lineHeightPx: Int,
)

/**
 * Pure (Android-free) text style support shared by editing validation, projection, preview/export
 * rasterization and unit tests. Mirrors PC app/editing/schema.py TextVisualStyle and
 * app/rendering/text_render.py for the P7 static subset.
 */
object TextStyleSupport {
    const val DEFAULT_FAMILY = "Noto Sans SC"
    const val DEFAULT_SIZE_PX = 54
    const val DEFAULT_WEIGHT = 600
    const val DEFAULT_LINE_HEIGHT = 1.25
    const val DEFAULT_MAX_CHARS = 18
    const val DEFAULT_SAFE_WIDTH = 90.0
    const val DEFAULT_SAFE_HEIGHT = 90.0

    val HEX_COLOR = Regex("^#[0-9A-Fa-f]{6}$")
    val STYLE_ID_PATTERN = Regex("^sty_[a-f0-9]{12}$")
    val ALIGNMENTS = setOf("left", "center", "right")
    val ANCHORS = setOf("center", "left", "right")
    val ANIMATION_PRESETS = setOf("none", "fade", "slide_up", "slide_down", "pop")
    val EASINGS = setOf("linear", "ease_in", "ease_out", "ease_in_out")

    private val SECTION_KEYS = setOf(
        "font", "fill", "stroke", "shadow", "background", "position", "safe_area", "animation",
    )

    fun defaultPosition(role: String): JsonObject = buildJsonObject {
        put("anchor", "center")
        put("x_pct", 50)
        put("y_pct", if (role == "title") 15 else if (role == "subtitle") 82 else 50)
    }

    fun defaultStyle(role: String): JsonObject = buildJsonObject {
        put("alignment", "center")
        put("position", defaultPosition(role))
        put("font", buildJsonObject {
            put("family", DEFAULT_FAMILY)
            put("italic", false)
            put("size_px", DEFAULT_SIZE_PX)
            put("weight", DEFAULT_WEIGHT)
        })
        put("fill", buildJsonObject {
            put("color", "#FFFFFF")
            put("opacity", 1.0)
        })
        put("stroke", buildJsonObject {
            put("color", "#000000")
            put("opacity", 0.9)
            put("width_px", 4)
        })
        put("shadow", buildJsonObject {
            put("color", "#000000")
            put("opacity", 0.35)
            put("blur_px", 6.0)
            put("offset_x_px", 0.0)
            put("offset_y_px", 2.0)
        })
        put("background", buildJsonObject {
            put("color", "#000000")
            put("opacity", 0.0)
            put("padding_px", 0)
        })
        put("line_height", DEFAULT_LINE_HEIGHT)
        put("max_chars_per_line", DEFAULT_MAX_CHARS)
        put("safe_area", buildJsonObject {
            put("width_pct", DEFAULT_SAFE_WIDTH)
            put("height_pct", DEFAULT_SAFE_HEIGHT)
        })
    }

    private fun mergeObject(base: JsonObject, patch: JsonObject): JsonObject {
        val out = LinkedHashMap<String, JsonElement>(base)
        for ((key, value) in patch) {
            val existing = out[key]
            out[key] = if (value is JsonObject && existing is JsonObject) mergeObject(existing, value) else value
        }
        return JsonObject(out)
    }

    /** Deep-merges known style sections and preserves unknown keys/fields. */
    fun mergeStyle(base: JsonObject, patch: JsonObject?): JsonObject {
        if (patch == null) return base
        val out = LinkedHashMap<String, JsonElement>(base)
        for ((key, value) in patch) {
            if (key in SECTION_KEYS && value is JsonObject) {
                val existing = base[key] as? JsonObject
                out[key] = if (existing != null) mergeObject(existing, value) else value
            } else {
                out[key] = value
            }
        }
        return JsonObject(out)
    }

    /** Fills missing fields/sections from PC defaults so UI and renderer always see a full style. */
    fun normalizeStyle(style: JsonObject?, role: String = "subtitle"): JsonObject =
        mergeStyle(defaultStyle(role), style)

    fun styleMap(doc: JsonObject): Map<String, JsonObject> {
        val styles = LinkedHashMap<String, JsonObject>()
        doc.arrVal("text_styles")?.forEach { element ->
            val style = element as? JsonObject ?: return@forEach
            val id = style.strVal("id") ?: return@forEach
            styles[id] = style
        }
        return styles
    }

    /** PC resolution order: item.text.style -> style_id -> default_text_style_id -> first style. */
    fun resolveEffectiveStyle(doc: JsonObject, text: JsonObject?): JsonObject {
        val role = text?.strVal("role") ?: "subtitle"
        text?.objVal("style")?.let { return it }
        val styles = styleMap(doc)
        text?.strVal("style_id")?.let { id -> styles[id]?.let { return it } }
        doc.objVal("settings")?.strVal("default_text_style_id")?.let { id -> styles[id]?.let { return it } }
        return styles.values.firstOrNull() ?: defaultStyle(role)
    }

    // --- validation -----------------------------------------------------------

    private fun intValue(element: JsonElement?): Int? {
        val primitive = element as? JsonPrimitive ?: return null
        if (primitive.isString) return null
        return primitive.content.toIntOrNull() ?: primitive.content.toDoubleOrNull()?.let { value ->
            if (!value.isFinite() || value != Math.floor(value) || abs(value) > 1_000_000_000.0) null else value.toInt()
        }
    }

    private fun doubleValue(element: JsonElement?): Double? {
        val primitive = element as? JsonPrimitive ?: return null
        if (primitive.isString) return null
        return primitive.content.toDoubleOrNull()?.takeIf { it.isFinite() }
    }

    private fun boolValue(element: JsonElement?): Boolean? {
        val primitive = element as? JsonPrimitive ?: return null
        if (primitive.isString) return null
        return primitive.content.toBooleanStrictOrNull()
    }

    private fun isHexColor(element: JsonElement?): Boolean {
        val primitive = element as? JsonPrimitive ?: return false
        return primitive.isString && HEX_COLOR.matches(primitive.content)
    }

    private fun validateRange(
        issues: MutableList<String>,
        obj: JsonObject,
        key: String,
        label: String,
        min: Double,
        max: Double,
        integer: Boolean = false,
    ) {
        val element = obj[key] ?: return
        val value = if (integer) intValue(element)?.toDouble() else doubleValue(element)
        if (value == null) {
            issues.add("$label.$key 必须是数字")
            return
        }
        if (value < min || value > max) {
            issues.add("$label.$key 需在 ${fmt(min)}–${fmt(max)} 之间")
        }
    }

    private fun fmt(value: Double): String =
        if (value == Math.floor(value) && abs(value) < 1e12) value.toLong().toString() else value.toString()

    private fun validateColor(issues: MutableList<String>, obj: JsonObject, label: String) {
        val element = obj["color"] ?: return
        if (!isHexColor(element)) issues.add("$label.color 必须是 #RRGGBB 颜色")
    }

    private fun validateSection(
        issues: MutableList<String>,
        style: JsonObject,
        key: String,
        label: String,
        block: (JsonObject) -> Unit,
    ) {
        val element = style[key] ?: return
        if (element is JsonNull) return
        val obj = element as? JsonObject
        if (obj == null) {
            issues.add("$label 必须为对象")
            return
        }
        block(obj)
    }

    /** Validates the TextVisualStyle subset while ignoring unknown keys (PC forward compatibility). */
    fun validateStyle(style: JsonObject, label: String = "text.style"): List<String> {
        val issues = ArrayList<String>()
        validateSection(issues, style, "font", "$label.font") { font ->
            val family = font["family"]
            if (family != null && (family !is JsonPrimitive || !family.isString)) {
                issues.add("$label.font.family 必须是字符串")
            }
            val size = font["size_px"]
            if (size != null) {
                val value = intValue(size)
                if (value == null || value < 1) issues.add("$label.font.size_px 必须 ≥ 1")
            }
            validateRange(issues, font, "weight", "$label.font", 100.0, 900.0, integer = true)
            val italic = font["italic"]
            if (italic != null && boolValue(italic) == null) issues.add("$label.font.italic 必须是布尔值")
            val asset = font["asset_id"]
            if (asset != null && asset !is JsonNull) {
                val text = (asset as? JsonPrimitive)?.takeIf { it.isString }?.content
                if (text == null) {
                    issues.add("$label.font.asset_id 必须是字符串或 null")
                } else if (!FontSupport.FONT_ID_PATTERN.matches(text)) {
                    issues.add("$label.font.asset_id 格式非法：$text")
                }
            }
        }
        validateSection(issues, style, "fill", "$label.fill") { fill ->
            validateColor(issues, fill, "$label.fill")
            validateRange(issues, fill, "opacity", "$label.fill", 0.0, 1.0)
        }
        validateSection(issues, style, "stroke", "$label.stroke") { stroke ->
            validateColor(issues, stroke, "$label.stroke")
            val width = stroke["width_px"]
            if (width != null) {
                val value = intValue(width)
                if (value == null || value < 0) issues.add("$label.stroke.width_px 必须 ≥ 0")
            }
            validateRange(issues, stroke, "opacity", "$label.stroke", 0.0, 1.0)
        }
        validateSection(issues, style, "shadow", "$label.shadow") { shadow ->
            validateColor(issues, shadow, "$label.shadow")
            validateRange(issues, shadow, "opacity", "$label.shadow", 0.0, 1.0)
            validateRange(issues, shadow, "blur_px", "$label.shadow", 0.0, 64.0)
            validateRange(issues, shadow, "offset_x_px", "$label.shadow", -64.0, 64.0)
            validateRange(issues, shadow, "offset_y_px", "$label.shadow", -64.0, 64.0)
        }
        validateSection(issues, style, "background", "$label.background") { bg ->
            validateColor(issues, bg, "$label.background")
            validateRange(issues, bg, "opacity", "$label.background", 0.0, 1.0)
            val padding = bg["padding_px"]
            if (padding != null) {
                val value = intValue(padding)
                if (value == null || value < 0) issues.add("$label.background.padding_px 必须 ≥ 0")
            }
        }
        validateSection(issues, style, "position", "$label.position") { pos ->
            validateRange(issues, pos, "x_pct", "$label.position", 0.0, 100.0)
            validateRange(issues, pos, "y_pct", "$label.position", 0.0, 100.0)
            val anchor = pos["anchor"]
            if (anchor != null) {
                val value = (anchor as? JsonPrimitive)?.takeIf { it.isString }?.content
                if (value == null || value !in ANCHORS) issues.add("$label.position.anchor 必须是 center/left/right")
            }
        }
        val alignment = style["alignment"]
        if (alignment != null) {
            val value = (alignment as? JsonPrimitive)?.takeIf { it.isString }?.content
            if (value == null || value !in ALIGNMENTS) issues.add("$label.alignment 必须是 left/center/right")
        }
        val lineHeight = style["line_height"]
        if (lineHeight != null) {
            val value = doubleValue(lineHeight)
            if (value == null || value <= 0.0) issues.add("$label.line_height 必须 > 0")
        }
        val maxChars = style["max_chars_per_line"]
        if (maxChars != null) {
            val value = intValue(maxChars)
            if (value == null || value < 1) issues.add("$label.max_chars_per_line 必须 ≥ 1")
        }
        validateSection(issues, style, "safe_area", "$label.safe_area") { area ->
            val width = area["width_pct"]?.let { doubleValue(it) }
            if (area["width_pct"] != null && (width == null || width <= 0.0 || width > 100.0)) {
                issues.add("$label.safe_area.width_pct 需在 (0–100] 之间")
            }
            val height = area["height_pct"]?.let { doubleValue(it) }
            if (area["height_pct"] != null && (height == null || height <= 0.0 || height > 100.0)) {
                issues.add("$label.safe_area.height_pct 需在 (0–100] 之间")
            }
        }
        validateSection(issues, style, "animation", "$label.animation") { animation ->
            val preset = animation["preset"]
            if (preset != null) {
                val value = (preset as? JsonPrimitive)?.takeIf { it.isString }?.content
                if (value == null || value !in ANIMATION_PRESETS) issues.add("$label.animation.preset 非法")
            }
            validateRange(issues, animation, "in_ms", "$label.animation", 0.0, 10000.0, integer = true)
            validateRange(issues, animation, "out_ms", "$label.animation", 0.0, 10000.0, integer = true)
            validateRange(issues, animation, "distance_px", "$label.animation", 0.0, 400.0, integer = true)
            val easing = animation["easing"]
            if (easing != null) {
                val value = (easing as? JsonPrimitive)?.takeIf { it.isString }?.content
                if (value == null || value !in EASINGS) issues.add("$label.animation.easing 非法")
            }
        }
        return issues
    }

    // --- built-in templates ---------------------------------------------------

    private fun presetStyle(
        sizePx: Int,
        weight: Int,
        fillColor: String,
        fillOpacity: Double,
        strokeColor: String,
        strokeWidthPx: Int,
        strokeOpacity: Double,
        shadowColor: String,
        shadowOpacity: Double,
        shadowBlurPx: Double,
        shadowOffsetX: Double,
        shadowOffsetY: Double,
        backgroundColor: String,
        backgroundOpacity: Double,
        backgroundPaddingPx: Int,
        alignment: String,
        lineHeight: Double,
        maxCharsPerLine: Int,
        safeWidth: Double,
        safeHeight: Double,
    ): JsonObject = buildJsonObject {
        put("font", buildJsonObject {
            put("family", DEFAULT_FAMILY)
            put("italic", false)
            put("size_px", sizePx)
            put("weight", weight)
        })
        put("fill", buildJsonObject {
            put("color", fillColor)
            put("opacity", fillOpacity)
        })
        put("stroke", buildJsonObject {
            put("color", strokeColor)
            put("opacity", strokeOpacity)
            put("width_px", strokeWidthPx)
        })
        put("shadow", buildJsonObject {
            put("color", shadowColor)
            put("opacity", shadowOpacity)
            put("blur_px", shadowBlurPx)
            put("offset_x_px", shadowOffsetX)
            put("offset_y_px", shadowOffsetY)
        })
        put("background", buildJsonObject {
            put("color", backgroundColor)
            put("opacity", backgroundOpacity)
            put("padding_px", backgroundPaddingPx)
        })
        put("alignment", alignment)
        put("line_height", lineHeight)
        put("max_chars_per_line", maxCharsPerLine)
        put("safe_area", buildJsonObject {
            put("width_pct", safeWidth)
            put("height_pct", safeHeight)
        })
    }

    private val PRESETS: List<TextStylePreset> = listOf(
        TextStylePreset(
            id = "classic_subtitle",
            name = "经典字幕",
            description = "白字黑描边加柔和阴影，适合日常口播",
            style = presetStyle(
                sizePx = 54, weight = 600,
                fillColor = "#FFFFFF", fillOpacity = 1.0,
                strokeColor = "#000000", strokeWidthPx = 4, strokeOpacity = 0.9,
                shadowColor = "#000000", shadowOpacity = 0.35, shadowBlurPx = 6.0,
                shadowOffsetX = 0.0, shadowOffsetY = 2.0,
                backgroundColor = "#000000", backgroundOpacity = 0.0, backgroundPaddingPx = 0,
                alignment = "center", lineHeight = 1.25, maxCharsPerLine = 18,
                safeWidth = 90.0, safeHeight = 90.0,
            ),
        ),
        TextStylePreset(
            id = "boxed_caption",
            name = "黑底字幕",
            description = "半透明黑底圆角条，适合花哨或高亮背景",
            style = presetStyle(
                sizePx = 48, weight = 600,
                fillColor = "#FFFFFF", fillOpacity = 1.0,
                strokeColor = "#000000", strokeWidthPx = 0, strokeOpacity = 0.0,
                shadowColor = "#000000", shadowOpacity = 0.0, shadowBlurPx = 0.0,
                shadowOffsetX = 0.0, shadowOffsetY = 0.0,
                backgroundColor = "#000000", backgroundOpacity = 0.65, backgroundPaddingPx = 18,
                alignment = "center", lineHeight = 1.3, maxCharsPerLine = 18,
                safeWidth = 88.0, safeHeight = 90.0,
            ),
        ),
        TextStylePreset(
            id = "gold_title",
            name = "金色标题",
            description = "暖金填充配深色描边与加重阴影，适合标题强调",
            style = presetStyle(
                sizePx = 72, weight = 800,
                fillColor = "#FFD166", fillOpacity = 1.0,
                strokeColor = "#2B1B00", strokeWidthPx = 5, strokeOpacity = 1.0,
                shadowColor = "#000000", shadowOpacity = 0.45, shadowBlurPx = 10.0,
                shadowOffsetX = 0.0, shadowOffsetY = 4.0,
                backgroundColor = "#000000", backgroundOpacity = 0.0, backgroundPaddingPx = 0,
                alignment = "center", lineHeight = 1.15, maxCharsPerLine = 14,
                safeWidth = 86.0, safeHeight = 90.0,
            ),
        ),
    )

    fun presets(): List<TextStylePreset> = PRESETS

    fun preset(id: String): TextStylePreset? = PRESETS.firstOrNull { it.id == id }

    fun catalogJson(): JsonArray = buildJsonArray {
        for (preset in PRESETS) {
            add(buildJsonObject {
                put("id", preset.id)
                put("name", preset.name)
                put("description", preset.description)
                put("style", preset.style)
            })
        }
    }

    /** Applies a preset patch over the current style, keeping position/anchor and unknown fields. */
    fun applyPreset(current: JsonObject, presetId: String): JsonObject {
        val preset = preset(presetId) ?: return normalizeStyle(current)
        return mergeStyle(normalizeStyle(current), preset.style)
    }

    // --- rasterization math (pure, unit-testable) -----------------------------

    fun parseHexColor(hex: String?): Int? {
        val value = hex?.trim() ?: return null
        if (!HEX_COLOR.matches(value)) return null
        return value.substring(1).toIntOrNull(16)
    }

    /** Parses a style with PC defaults applied; defensively clamps values for rendering. */
    fun parseStyle(style: JsonObject?, role: String = "subtitle"): TextStyleValues {
        val merged = normalizeStyle(style, role)
        val font = merged.objVal("font") ?: JsonObject(emptyMap())
        val fill = merged.objVal("fill") ?: JsonObject(emptyMap())
        val stroke = merged.objVal("stroke") ?: JsonObject(emptyMap())
        val shadow = merged.objVal("shadow") ?: JsonObject(emptyMap())
        val background = merged.objVal("background") ?: JsonObject(emptyMap())
        val position = merged.objVal("position") ?: defaultPosition(role)
        val safeArea = merged.objVal("safe_area") ?: JsonObject(emptyMap())
        val alignment = merged.strVal("alignment")?.takeIf { it in ALIGNMENTS } ?: "center"
        val anchor = position.strVal("anchor")?.takeIf { it in ANCHORS } ?: "center"
        return TextStyleValues(
            family = font.strVal("family")?.takeIf { it.isNotBlank() } ?: DEFAULT_FAMILY,
            fontAssetId = font.strVal("asset_id")?.takeIf { FontSupport.FONT_ID_PATTERN.matches(it) },
            sizePx = (font.intVal("size_px") ?: DEFAULT_SIZE_PX).coerceIn(1, 2000),
            weight = (font.intVal("weight") ?: DEFAULT_WEIGHT).coerceIn(100, 900),
            italic = font.boolVal("italic") ?: false,
            fillColor = parseHexColor(fill.strVal("color")) ?: 0xFFFFFF,
            fillOpacity = (fill.doubleVal("opacity") ?: 1.0).coerceIn(0.0, 1.0),
            strokeColor = parseHexColor(stroke.strVal("color")) ?: 0x000000,
            strokeOpacity = (stroke.doubleVal("opacity") ?: 0.9).coerceIn(0.0, 1.0),
            strokeWidthPx = (stroke.intVal("width_px") ?: 4).coerceIn(0, 400),
            shadowColor = parseHexColor(shadow.strVal("color")) ?: 0x000000,
            shadowOpacity = (shadow.doubleVal("opacity") ?: 0.0).coerceIn(0.0, 1.0),
            shadowBlurPx = (shadow.doubleVal("blur_px") ?: 6.0).coerceIn(0.0, 64.0),
            shadowOffsetX = (shadow.doubleVal("offset_x_px") ?: 0.0).coerceIn(-64.0, 64.0),
            shadowOffsetY = (shadow.doubleVal("offset_y_px") ?: 2.0).coerceIn(-64.0, 64.0),
            backgroundColor = parseHexColor(background.strVal("color")) ?: 0x000000,
            backgroundOpacity = (background.doubleVal("opacity") ?: 0.0).coerceIn(0.0, 1.0),
            backgroundPaddingPx = (background.intVal("padding_px") ?: 0).coerceIn(0, 500),
            anchor = anchor,
            xPct = (position.doubleVal("x_pct") ?: 50.0).coerceIn(0.0, 100.0),
            yPct = (position.doubleVal("y_pct") ?: if (role == "title") 15.0 else if (role == "subtitle") 82.0 else 50.0).coerceIn(0.0, 100.0),
            alignment = alignment,
            lineHeight = (merged.doubleVal("line_height") ?: DEFAULT_LINE_HEIGHT).takeIf { it > 0.0 }?.coerceIn(0.1, 20.0) ?: DEFAULT_LINE_HEIGHT,
            maxCharsPerLine = (merged.intVal("max_chars_per_line") ?: DEFAULT_MAX_CHARS).coerceIn(1, 1000),
            safeWidthPct = (safeArea.doubleVal("width_pct") ?: DEFAULT_SAFE_WIDTH).takeIf { it > 0.0 }?.coerceAtMost(100.0) ?: DEFAULT_SAFE_WIDTH,
            safeHeightPct = (safeArea.doubleVal("height_pct") ?: DEFAULT_SAFE_HEIGHT).takeIf { it > 0.0 }?.coerceAtMost(100.0) ?: DEFAULT_SAFE_HEIGHT,
        )
    }

    /** Mirrors PC layers.scaled_text_resources + render_text_block scaling rules. */
    fun scaleMetrics(
        values: TextStyleValues,
        outputWidth: Int,
        outputHeight: Int,
        formatWidth: Int,
        formatHeight: Int,
    ): ScaledTextMetrics {
        val sx = if (formatWidth > 0 && outputWidth > 0) outputWidth.toDouble() / formatWidth else 1.0
        val sy = if (formatHeight > 0 && outputHeight > 0) outputHeight.toDouble() / formatHeight else 1.0
        val fontPx = max(1, (values.sizePx * sx).roundToInt())
        return ScaledTextMetrics(
            scaleX = sx,
            scaleY = sy,
            fontSizePx = fontPx,
            strokeWidthPx = max(0, (values.strokeWidthPx * sx).roundToInt()),
            backgroundPaddingPx = max(0, (values.backgroundPaddingPx * sx).roundToInt()),
            shadowBlurPx = values.shadowBlurPx * sx,
            shadowOffsetX = values.shadowOffsetX * sx,
            shadowOffsetY = values.shadowOffsetY * sy,
            lineHeightPx = max(1, (fontPx * values.lineHeight).roundToInt()),
            maxWidthPx = max(32, (outputWidth * values.safeWidthPct / 100.0).toInt()),
        )
    }

    /** PC _wrap_text: wrap each paragraph by measured width, keeping explicit newlines. */
    fun wrapText(text: String, maxWidth: Int, measure: (String) -> Float): List<String> {
        val lines = ArrayList<String>()
        for (paragraph in text.split("\n")) {
            if (paragraph.isEmpty()) {
                lines.add("")
                continue
            }
            val current = StringBuilder()
            for (ch in paragraph) {
                val candidate = current.toString() + ch
                if (current.isNotEmpty() && measure(candidate) > maxWidth) {
                    lines.add(current.toString())
                    current.setLength(0)
                    current.append(ch)
                } else {
                    current.append(ch)
                }
            }
            if (current.isNotEmpty()) lines.add(current.toString())
        }
        return if (lines.isEmpty()) listOf("") else lines
    }

    /** PC render_text_block block bounds. */
    fun layoutBlock(
        values: TextStyleValues,
        metrics: ScaledTextMetrics,
        lines: List<String>,
        lineWidths: List<Int>,
    ): TextBlockLayout {
        val textWidth = max(1, lineWidths.maxOrNull() ?: 0)
        val lineCount = max(1, lines.size)
        val textHeight = max(1, metrics.lineHeightPx * lineCount)
        val padding = metrics.backgroundPaddingPx
        val stroke = metrics.strokeWidthPx
        val margin = abs(metrics.shadowOffsetX).toInt() + abs(metrics.shadowOffsetY).toInt()
        val blurMargin = (metrics.shadowBlurPx * 2.0).toInt()
        val extra = padding + stroke + margin + blurMargin + 2
        return TextBlockLayout(
            textWidth = textWidth,
            textHeight = textHeight,
            extra = extra,
            blockWidth = textWidth + extra * 2,
            blockHeight = textHeight + extra * 2,
            lineHeightPx = metrics.lineHeightPx,
        )
    }

    /**
     * Top-left of the full text block in output pixels.
     * PC documents carry item.transform.x/y (document pixels, scaled by output/format);
     * legacy Android documents without transform fall back to style.position x_pct/y_pct.
     * position.anchor picks whether the block left/center/right sits on the anchor point.
     */
    fun blockOrigin(
        values: TextStyleValues,
        metrics: ScaledTextMetrics,
        layout: TextBlockLayout,
        outputWidth: Int,
        outputHeight: Int,
        transformX: Double?,
        transformY: Double?,
        hasTransform: Boolean,
    ): Pair<Float, Float> {
        val anchorX: Double
        val anchorY: Double
        if (hasTransform) {
            anchorX = outputWidth / 2.0 + (transformX ?: 0.0) * metrics.scaleX
            anchorY = outputHeight / 2.0 + (transformY ?: 0.0) * metrics.scaleY
        } else {
            anchorX = outputWidth * values.xPct / 100.0
            anchorY = outputHeight * values.yPct / 100.0
        }
        val left = when (values.anchor) {
            "left" -> anchorX
            "right" -> anchorX - layout.blockWidth
            else -> anchorX - layout.blockWidth / 2.0
        }
        val top = anchorY - layout.blockHeight / 2.0
        return left.toFloat() to top.toFloat()
    }
}
