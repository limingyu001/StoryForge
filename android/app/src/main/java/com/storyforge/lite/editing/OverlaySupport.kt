package com.storyforge.lite.editing

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/**
 * P10 static image overlay (sticker) rules shared by validation, projection, editing and rendering.
 * Mirrors PC EditingDocument 1.7 OverlayItem fields: fit (contain/cover/original), blend_mode
 * (PC enum; v1 renders normal/multiply/screen/overlay), and static ItemTransform ranges.
 */
object OverlaySupport {
    val FIT_MODES = listOf("contain", "cover", "original")
    val BLEND_MODES = listOf(
        "normal", "multiply", "screen", "overlay", "darken", "lighten",
        "color-dodge", "color-burn", "hard-light", "soft-light", "difference", "exclusion",
    )
    val RENDERABLE_BLEND_MODES = listOf("normal", "multiply", "screen", "overlay")
    val ANCHORS = listOf("center", "top_left", "top_right", "bottom_left", "bottom_right")
    const val DEFAULT_DURATION_MS = 3000

    const val X_MIN = -100000.0
    const val X_MAX = 100000.0
    const val SCALE_MIN = 0.01
    const val SCALE_MAX = 10.0
    const val ROTATION_MIN = -3600.0
    const val ROTATION_MAX = 3600.0

    data class TransformValues(
        val x: Double = 0.0,
        val y: Double = 0.0,
        val scale: Double = 1.0,
        val rotation: Double = 0.0,
        val opacity: Double = 1.0,
        val anchor: String = "center",
    )

    fun defaultTransform(): JsonObject = buildJsonObject {
        put("x", 0.0)
        put("y", 0.0)
        put("scale", 1.0)
        put("rotation", 0.0)
        put("opacity", 1.0)
        put("anchor", "center")
    }

    fun fitOf(item: JsonObject): String =
        item.strVal("fit")?.takeIf { it in FIT_MODES } ?: "contain"

    fun blendOf(item: JsonObject): String =
        item.strVal("blend_mode")?.takeIf { it in BLEND_MODES } ?: "normal"

    fun isRenderableBlend(mode: String): Boolean = mode in RENDERABLE_BLEND_MODES

    data class FitPlacement(val width: Double, val height: Double)

    /**
     * PC layers.py _fit_overlay_image() display size before centering/clipping:
     * contain = min(frame/image), cover = max(frame/image), original = format->output scale.
     */
    fun fitPlacement(
        fit: String,
        imageWidth: Double,
        imageHeight: Double,
        frameWidth: Double,
        frameHeight: Double,
        formatWidth: Double,
        formatHeight: Double,
    ): FitPlacement {
        val iw = imageWidth.coerceAtLeast(1.0)
        val ih = imageHeight.coerceAtLeast(1.0)
        val fw = frameWidth.coerceAtLeast(1.0)
        val fh = frameHeight.coerceAtLeast(1.0)
        return when (fit) {
            "cover" -> {
                val k = maxOf(fw / iw, fh / ih)
                FitPlacement(iw * k, ih * k)
            }
            "original" -> FitPlacement(
                iw * (fw / formatWidth.coerceAtLeast(1.0)),
                ih * (fh / formatHeight.coerceAtLeast(1.0)),
            )
            else -> {
                val k = minOf(fw / iw, fh / ih)
                FitPlacement(iw * k, ih * k)
            }
        }
    }

    /** Shader uniform encoding for the four v1 blend modes; unsupported modes fall back to normal. */
    fun blendModeIndex(mode: String): Int = when (mode) {
        "multiply" -> 1
        "screen" -> 2
        "overlay" -> 3
        else -> 0
    }

    /** PC rendering/engine.py _blend_mode_expr semantics (sRGB channel values 0..1). */
    fun blendChannel(mode: String, base: Double, top: Double): Double {
        val b = base.coerceIn(0.0, 1.0)
        val t = top.coerceIn(0.0, 1.0)
        return when (mode) {
            "multiply" -> b * t
            "screen" -> b + t - b * t
            "overlay" -> if (b <= 0.5) 2.0 * b * t else 1.0 - 2.0 * (1.0 - b) * (1.0 - t)
            "darken" -> minOf(b, t)
            "lighten" -> maxOf(b, t)
            "color-dodge" -> if (b <= 0.0) 0.0 else if (t >= 1.0) 1.0 else minOf(1.0, b / maxOf(1.0 - t, 0.000001))
            "color-burn" -> if (b >= 1.0) 1.0 else if (t <= 0.0) 0.0 else 1.0 - minOf(1.0, (1.0 - b) / maxOf(t, 0.000001))
            "hard-light" -> if (t <= 0.5) 2.0 * b * t else 1.0 - 2.0 * (1.0 - b) * (1.0 - t)
            "soft-light" -> {
                val softened = if (b <= 0.25) ((16.0 * b - 12.0) * b + 4.0) * b else kotlin.math.sqrt(b.coerceAtLeast(0.0))
                if (t <= 0.5) b - (1.0 - 2.0 * t) * b * (1.0 - b) else b + (2.0 * t - 1.0) * (softened - b)
            }
            "difference" -> kotlin.math.abs(b - t)
            "exclusion" -> b + t - 2.0 * b * t
            else -> t
        }.coerceIn(0.0, 1.0)
    }

    /**
     * PC layers.py _blend_geq_stream alpha-aware compositing:
     * out_a = ta + ba * (1 - ta), out_rgb = (ta*(1-ba)*top + ta*ba*blend + (1-ta)*ba*base) / out_a.
     */
    fun compositeChannel(mode: String, base: Double, baseAlpha: Double, top: Double, topAlpha: Double): Double {
        val ta = topAlpha.coerceIn(0.0, 1.0)
        val ba = baseAlpha.coerceIn(0.0, 1.0)
        val outA = ta + ba * (1.0 - ta)
        if (outA <= 0.000001) return 0.0
        val blend = blendChannel(mode, base, top)
        val numerator = ta * (1.0 - ba) * top + ta * ba * blend + (1.0 - ta) * ba * base
        return (numerator / outA).coerceIn(0.0, 1.0)
    }

    private fun numberField(element: JsonElement?): Double? {
        val primitive = element as? JsonPrimitive ?: return null
        if (primitive.isString) return null
        return primitive.content.toDoubleOrNull()?.takeIf { it.isFinite() }
    }

    fun resolveTransform(input: JsonObject?): TransformValues {
        val t = input ?: return TransformValues()
        return TransformValues(
            x = numberField(t["x"]) ?: 0.0,
            y = numberField(t["y"]) ?: 0.0,
            scale = (numberField(t["scale"]) ?: 1.0).takeIf { it > 0.0 } ?: 1.0,
            rotation = numberField(t["rotation"]) ?: 0.0,
            opacity = (numberField(t["opacity"]) ?: 1.0).coerceIn(0.0, 1.0),
            anchor = t.strVal("anchor")?.takeIf { it in ANCHORS } ?: "center",
        )
    }

    /** Projected transform keeps unknown/keyframe fields and fills PC defaults for known keys. */
    fun projectedTransform(input: JsonObject?): JsonObject {
        val t = input ?: JsonObject(emptyMap())
        val values = resolveTransform(t)
        var result = t
        result = result.withKey("x", JsonPrimitive(numberField(t["x"]) ?: values.x))
        result = result.withKey("y", JsonPrimitive(numberField(t["y"]) ?: values.y))
        result = result.withKey("scale", JsonPrimitive(numberField(t["scale"]) ?: values.scale))
        result = result.withKey("rotation", JsonPrimitive(numberField(t["rotation"]) ?: values.rotation))
        result = result.withKey("opacity", JsonPrimitive(numberField(t["opacity"]) ?: values.opacity))
        if (t.strVal("anchor") == null) result = result.withText("anchor", values.anchor)
        return result
    }

    /** Shallow merge for update payloads: supplied transform keys replace, other keys preserve. */
    fun mergeTransform(existing: JsonObject?, patch: JsonObject): JsonObject {
        val base = projectedTransform(existing)
        return JsonObject(base + patch)
    }

    fun isGifName(value: String?): Boolean {
        val name = value?.trim()?.lowercase() ?: return false
        return name.substringBefore('?').endsWith(".gif")
    }

    fun assetIsGif(asset: JsonObject): Boolean =
        isGifName(asset.strVal("name")) || isGifName(asset.objVal("source")?.strVal("relative_path"))

    fun validateTransform(element: JsonElement?, label: String): List<String> {
        if (element == null || element is JsonNull) return emptyList()
        if (element !is JsonObject) return listOf("$label 必须为对象")
        val issues = ArrayList<String>()
        fun checkNumber(key: String, min: Double, max: Double) {
            val value = element[key] ?: return
            if (value is JsonNull) return
            val primitive = value as? JsonPrimitive
            if (primitive == null || primitive.isString) {
                issues.add("$label.$key 必须为数字")
                return
            }
            val number = primitive.content.toDoubleOrNull()
            if (number == null || !number.isFinite()) {
                issues.add("$label.$key 必须为数字")
            } else if (number < min || number > max) {
                issues.add("$label.$key 超出范围 [$min, $max]：$number")
            }
        }
        checkNumber("x", X_MIN, X_MAX)
        checkNumber("y", X_MIN, X_MAX)
        checkNumber("scale", SCALE_MIN, SCALE_MAX)
        checkNumber("rotation", ROTATION_MIN, ROTATION_MAX)
        checkNumber("opacity", 0.0, 1.0)
        element["anchor"]?.let { anchor ->
            if (anchor !is JsonNull) {
                val text = (anchor as? JsonPrimitive)?.takeIf { it.isString }?.content
                if (text == null || text !in ANCHORS) issues.add("$label.anchor 非法：${anchor.toString().take(40)}")
            }
        }
        element["keyframes"]?.let { keyframes ->
            if (keyframes !is JsonNull && keyframes !is JsonObject) {
                issues.add("$label.keyframes 必须为对象")
            }
        }
        return issues
    }

    fun validateOverlayItem(
        item: JsonObject,
        trackType: String,
        assetMap: Map<String, JsonObject>,
    ): List<String> {
        val itemId = item.strVal("id") ?: ""
        val label = "overlay[$itemId]"
        val issues = ArrayList<String>()
        if (trackType != "overlay") issues.add("叠加片段只能放在叠加轨：$itemId")
        val duration = item.intVal("duration_ms")
        if (duration == null || duration <= 0) issues.add("叠加片段时长必须大于 0：$itemId")
        item["fit"]?.let { fit ->
            if (fit !is JsonNull) {
                val text = (fit as? JsonPrimitive)?.takeIf { it.isString }?.content
                if (text == null || text !in FIT_MODES) issues.add("叠加 fit 非法：$itemId")
            }
        }
        item["blend_mode"]?.let { mode ->
            if (mode !is JsonNull) {
                val text = (mode as? JsonPrimitive)?.takeIf { it.isString }?.content
                if (text == null || text !in BLEND_MODES) issues.add("叠加 blend_mode 非法：$itemId")
            }
        }
        issues.addAll(validateTransform(item["transform"], "$label.transform"))

        val artTextElement = item["art_text"]
        if (artTextElement != null && artTextElement !is JsonNull) {
            if (artTextElement !is JsonObject) {
                issues.add("叠加 art_text 必须为对象：$itemId")
            } else {
                val templateId = artTextElement.strVal("template_asset_id") ?: ""
                val template = assetMap[templateId]
                if (template == null) {
                    issues.add("艺术字模板不存在：$itemId")
                } else if (template.strVal("type") != "art_text") {
                    issues.add("艺术字模板类型不正确：$itemId")
                }
            }
        } else {
            val assetElement = item["asset_id"]
            if (assetElement != null && assetElement !is JsonNull && assetElement !is JsonPrimitive) {
                issues.add("叠加 asset_id 必须为字符串：$itemId")
            } else {
                val assetId = item.strVal("asset_id")
                if (assetId.isNullOrBlank()) {
                    issues.add("叠加片段缺少素材：$itemId")
                } else {
                    val asset = assetMap[assetId]
                    if (asset == null) {
                        issues.add("叠加素材不存在：$itemId")
                    } else if (asset.strVal("type") !in setOf("image", "video")) {
                        issues.add("叠加素材类型不正确：$itemId")
                    }
                }
            }
        }
        return issues
    }
}
