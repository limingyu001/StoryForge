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
import kotlin.math.min
import kotlin.math.pow

/**
 * P11 transform + keyframe rules shared by validation, projection, editing and rendering.
 * Mirrors PC editing/schema.py ItemTransform / animation.py:
 *  - properties x/y/scale/rotation/opacity with PC ranges and 4 cubic easings
 *  - evaluate_number() edge clamping and left-frame easing
 *  - normalize_transform() (drop frames beyond item duration) and slice_transform() (split)
 */
object TransformSupport {
    val PROPERTIES = listOf("x", "y", "scale", "rotation", "opacity")
    val EASINGS = listOf("linear", "ease_in", "ease_out", "ease_in_out")
    val EASING_LABELS: Map<String, String> = linkedMapOf(
        "linear" to "线性",
        "ease_in" to "缓入",
        "ease_out" to "缓出",
        "ease_in_out" to "缓入缓出",
    )
    val ANCHORS = listOf("center", "top_left", "top_right", "bottom_left", "bottom_right")
    const val MAX_KEYFRAMES = 200

    data class ValueRange(val min: Double, val max: Double)

    val RANGES: Map<String, ValueRange> = linkedMapOf(
        "x" to ValueRange(-100_000.0, 100_000.0),
        "y" to ValueRange(-100_000.0, 100_000.0),
        "scale" to ValueRange(0.01, 10.0),
        "rotation" to ValueRange(-3600.0, 3600.0),
        "opacity" to ValueRange(0.0, 1.0),
    )

    fun rangeOf(property: String): ValueRange = RANGES[property] ?: error("unknown transform property: $property")

    data class Keyframe(val atMs: Int, val value: Double, val easing: String = "linear")

    data class Evaluated(
        val x: Double = 0.0,
        val y: Double = 0.0,
        val scale: Double = 1.0,
        val rotation: Double = 0.0,
        val opacity: Double = 1.0,
    ) {
        fun valueOf(property: String): Double = when (property) {
            "x" -> x
            "y" -> y
            "scale" -> scale
            "rotation" -> rotation
            "opacity" -> opacity
            else -> error("unknown transform property: $property")
        }
    }

    data class TransformSpec(
        val x: Double = 0.0,
        val y: Double = 0.0,
        val scale: Double = 1.0,
        val rotation: Double = 0.0,
        val opacity: Double = 1.0,
        val anchor: String = "center",
        val keyframes: Map<String, List<Keyframe>> = emptyMap(),
    ) {
        fun hasKeyframes(): Boolean = keyframes.values.any { it.isNotEmpty() }

        fun hasKeyframes(property: String): Boolean = keyframes[property].orEmpty().isNotEmpty()

        fun isNeutral(): Boolean =
            !hasKeyframes() &&
                abs(x) < 1e-9 && abs(y) < 1e-9 &&
                abs(scale - 1.0) < 1e-9 && abs(rotation) < 1e-9 &&
                abs(opacity - 1.0) < 1e-9

        fun baseValue(property: String): Double = when (property) {
            "x" -> x
            "y" -> y
            "scale" -> scale
            "rotation" -> rotation
            "opacity" -> opacity
            else -> error("unknown transform property: $property")
        }

        fun keyframeTimes(): List<Int> {
            val times = LinkedHashSet<Int>()
            for (property in PROPERTIES) {
                keyframes[property]?.forEach { times.add(it.atMs) }
            }
            return times.sorted()
        }

        fun evaluate(localMs: Double): Evaluated = Evaluated(
            x = evaluateNumber(x, keyframes["x"].orEmpty(), localMs),
            y = evaluateNumber(y, keyframes["y"].orEmpty(), localMs),
            scale = evaluateNumber(scale, keyframes["scale"].orEmpty(), localMs),
            rotation = evaluateNumber(rotation, keyframes["rotation"].orEmpty(), localMs),
            opacity = evaluateNumber(opacity, keyframes["opacity"].orEmpty(), localMs),
        )
    }

    fun defaultTransform(): JsonObject = buildJsonObject {
        put("x", 0.0)
        put("y", 0.0)
        put("scale", 1.0)
        put("rotation", 0.0)
        put("opacity", 1.0)
        put("anchor", "center")
    }

    /** PC editing/animation.py apply_easing(). */
    fun applyEasing(progress: Double, easing: String): Double {
        val t = min(1.0, max(0.0, progress))
        return when (easing) {
            "ease_in" -> t * t * t
            "ease_out" -> 1.0 - (1.0 - t).pow(3)
            "ease_in_out" -> if (t < 0.5) 4.0 * t * t * t else 1.0 - (-2.0 * t + 2.0).pow(3) / 2.0
            else -> t
        }
    }

    /** PC editing/animation.py evaluate_number(). */
    fun evaluateNumber(base: Double, frames: List<Keyframe>, localMs: Double): Double {
        if (frames.isEmpty()) return base
        val ordered = frames.sortedBy { it.atMs }
        if (localMs <= ordered.first().atMs) return ordered.first().value
        if (localMs >= ordered.last().atMs) return ordered.last().value
        for (index in 0 until ordered.size - 1) {
            val left = ordered[index]
            val right = ordered[index + 1]
            if (left.atMs <= localMs && localMs <= right.atMs) {
                val span = right.atMs - left.atMs
                if (span <= 0) return right.value
                val progress = applyEasing((localMs - left.atMs) / span, left.easing)
                return left.value + (right.value - left.value) * progress
            }
        }
        return ordered.last().value
    }

    fun numberField(element: JsonElement?): Double? {
        val primitive = element as? JsonPrimitive ?: return null
        if (primitive.isString) return null
        return primitive.content.toDoubleOrNull()?.takeIf { it.isFinite() }
    }

    /** Tolerant parse for rendering/evaluation; writes are strictly validated by validateTransform(). */
    fun parse(input: JsonObject?): TransformSpec {
        val t = input ?: return TransformSpec()
        val keyframesObject = t["keyframes"] as? JsonObject
        val parsed = LinkedHashMap<String, List<Keyframe>>()
        if (keyframesObject != null) {
            for (property in PROPERTIES) {
                val array = keyframesObject[property] as? JsonArray ?: continue
                val frames = ArrayList<Keyframe>()
                for (element in array) {
                    val frame = element as? JsonObject ?: continue
                    val atMs = frame.intVal("at_ms") ?: continue
                    val value = numberField(frame["value"]) ?: continue
                    if (atMs < 0) continue
                    val easing = frame.strVal("easing")?.takeIf { it in EASINGS } ?: "linear"
                    frames.add(Keyframe(atMs, value, easing))
                }
                if (frames.isNotEmpty()) {
                    parsed[property] = frames.sortedBy { it.atMs }
                }
            }
        }
        val rawScale = numberField(t["scale"]) ?: 1.0
        return TransformSpec(
            x = numberField(t["x"]) ?: 0.0,
            y = numberField(t["y"]) ?: 0.0,
            scale = if (rawScale > 0.0 && rawScale.isFinite()) rawScale else 1.0,
            rotation = numberField(t["rotation"]) ?: 0.0,
            opacity = (numberField(t["opacity"]) ?: 1.0).coerceIn(0.0, 1.0),
            anchor = t.strVal("anchor")?.takeIf { it in ANCHORS } ?: "center",
            keyframes = parsed,
        )
    }

    fun evaluate(input: JsonObject?, localMs: Double): Evaluated = parse(input).evaluate(localMs)

    /** Projected transform keeps unknown/keyframe fields and fills PC defaults for known keys. */
    fun projectedTransform(input: JsonObject?): JsonObject {
        val t = input ?: JsonObject(emptyMap())
        var result = t
        result = result.withKey("x", JsonPrimitive(numberField(t["x"]) ?: 0.0))
        result = result.withKey("y", JsonPrimitive(numberField(t["y"]) ?: 0.0))
        val rawScale = numberField(t["scale"])
        val projectedScale = if (rawScale == null) 1.0 else if (rawScale > 0.0 && rawScale.isFinite()) rawScale else 1.0
        result = result.withKey("scale", JsonPrimitive(projectedScale))
        result = result.withKey("rotation", JsonPrimitive(numberField(t["rotation"]) ?: 0.0))
        result = result.withKey(
            "opacity",
            JsonPrimitive((numberField(t["opacity"]) ?: 1.0).coerceIn(0.0, 1.0)),
        )
        if (t.strVal("anchor") == null || t.strVal("anchor") !in ANCHORS) {
            result = result.withText("anchor", "center")
        }
        return result
    }

    /** Shallow merge for update payloads: supplied transform keys replace, other keys preserve. */
    fun mergeTransform(existing: JsonObject?, patch: JsonObject): JsonObject {
        val base = projectedTransform(existing)
        return JsonObject(base + patch)
    }

    private fun checkNumber(
        element: JsonObject,
        key: String,
        minValue: Double,
        maxValue: Double,
        label: String,
        issues: MutableList<String>,
    ) {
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
        } else if (number < minValue || number > maxValue) {
            issues.add("$label.$key 超出范围 [$minValue, $maxValue]：$number")
        }
    }

    fun validateTransform(element: JsonElement?, durationMs: Int, label: String): List<String> {
        if (element == null || element is JsonNull) return emptyList()
        if (element !is JsonObject) return listOf("$label 必须为对象")
        val issues = ArrayList<String>()
        checkNumber(element, "x", RANGES.getValue("x").min, RANGES.getValue("x").max, label, issues)
        checkNumber(element, "y", RANGES.getValue("y").min, RANGES.getValue("y").max, label, issues)
        checkNumber(element, "scale", RANGES.getValue("scale").min, RANGES.getValue("scale").max, label, issues)
        checkNumber(element, "rotation", RANGES.getValue("rotation").min, RANGES.getValue("rotation").max, label, issues)
        checkNumber(element, "opacity", RANGES.getValue("opacity").min, RANGES.getValue("opacity").max, label, issues)
        element["anchor"]?.let { anchor ->
            if (anchor !is JsonNull) {
                val text = (anchor as? JsonPrimitive)?.takeIf { it.isString }?.content
                if (text == null || text !in ANCHORS) issues.add("$label.anchor 非法：${anchor.toString().take(40)}")
            }
        }
        val keyframesElement = element["keyframes"]
        if (keyframesElement != null && keyframesElement !is JsonNull) {
            if (keyframesElement !is JsonObject) {
                issues.add("$label.keyframes 必须为对象")
            } else {
                validateKeyframesObject(keyframesElement, durationMs, "$label.keyframes", issues)
            }
        }
        return issues
    }

    private fun validateKeyframesObject(
        keyframes: JsonObject,
        durationMs: Int,
        label: String,
        issues: MutableList<String>,
    ) {
        for ((property, framesElement) in keyframes) {
            val propertyLabel = "$label.$property"
            if (property !in PROPERTIES) {
                issues.add("$label 未知的变换关键帧属性：$property")
                continue
            }
            if (framesElement is JsonNull) continue
            val frames = framesElement as? JsonArray
            if (frames == null) {
                issues.add("$propertyLabel 必须为数组")
                continue
            }
            if (frames.size > MAX_KEYFRAMES) {
                issues.add("$propertyLabel 关键帧不能超过 $MAX_KEYFRAMES 个")
            }
            val range = RANGES.getValue(property)
            var previous: Int? = null
            for ((index, frameElement) in frames.withIndex()) {
                val frameLabel = "$propertyLabel[$index]"
                val frame = frameElement as? JsonObject
                if (frame == null) {
                    issues.add("$frameLabel 必须为对象")
                    continue
                }
                val atElement = frame["at_ms"]
                val atPrimitive = atElement as? JsonPrimitive
                val atMs = if (atPrimitive != null && !atPrimitive.isString) atPrimitive.content.toIntOrNull() else null
                if (atMs == null) {
                    issues.add("$frameLabel.at_ms 必须为整数")
                } else {
                    if (atMs < 0) issues.add("$frameLabel.at_ms 不能为负：$atMs")
                    if (atMs > durationMs) issues.add("$frameLabel.at_ms 超出片段时长 $durationMs：$atMs")
                    previous?.let { prev ->
                        if (atMs <= prev) issues.add("$propertyLabel 关键帧必须按 at_ms 严格递增")
                    }
                    previous = atMs
                }
                val valuePrimitive = frame["value"] as? JsonPrimitive
                val value = if (valuePrimitive != null && !valuePrimitive.isString) {
                    valuePrimitive.content.toDoubleOrNull()?.takeIf { it.isFinite() }
                } else {
                    null
                }
                if (value == null) {
                    issues.add("$frameLabel.value 必须为数字")
                } else if (value < range.min || value > range.max) {
                    issues.add("$frameLabel.value 超出范围 [${range.min}, ${range.max}]：$value")
                }
                val easingElement = frame["easing"]
                if (easingElement != null && easingElement !is JsonNull) {
                    val easing = (easingElement as? JsonPrimitive)?.takeIf { it.isString }?.content
                    if (easing == null || easing !in EASINGS) {
                        issues.add("$frameLabel.easing 非法：${easingElement.toString().take(40)}")
                    }
                }
            }
        }
    }

    /** Normalizes a keyframe property array into PC defaults (easing=linear) while preserving unknown frame keys. */
    fun normalizeKeyframeArray(array: JsonArray): JsonArray {
        val frames = ArrayList<JsonElement>()
        for (element in array) {
            val frame = element as? JsonObject ?: continue
            val atMs = frame.intVal("at_ms") ?: continue
            val value = numberField(frame["value"]) ?: continue
            var normalized = frame
            if (normalized["easing"] == null || normalized["easing"] is JsonNull) {
                normalized = normalized.withText("easing", "linear")
            }
            if (normalized["at_ms"] == null) normalized = normalized.withInt("at_ms", atMs)
            frames.add(normalized)
        }
        return JsonArray(frames)
    }

    /**
     * PC normalize_transform(): drop keyframes outside [0, duration] and empty properties.
     * Unknown transform keys and unknown metadata inside frames are preserved.
     */
    fun normalizeTransform(input: JsonObject?, durationMs: Int): JsonObject? {
        val transform = input ?: return null
        val keyframesObject = transform["keyframes"] as? JsonObject ?: return transform
        val upper = max(0, durationMs)
        val cleaned = LinkedHashMap<String, JsonElement>()
        for (property in PROPERTIES) {
            val array = keyframesObject[property] as? JsonArray ?: continue
            val kept = ArrayList<JsonElement>()
            for (element in array) {
                val frame = element as? JsonObject ?: continue
                val atMs = frame.intVal("at_ms") ?: continue
                if (atMs in 0..upper) kept.add(frame)
            }
            if (kept.isNotEmpty()) cleaned[property] = JsonArray(kept)
        }
        return transform.withKey("keyframes", JsonObject(cleaned))
    }

    /**
     * PC slice_transform(): build the right half of a split from the original transform.
     * Keyframes shift to the new local timebase and a synthetic 0ms frame keeps continuity.
     */
    fun sliceTransform(input: JsonObject?, offsetMs: Int, durationMs: Int): JsonObject? {
        val transform = input ?: return null
        val spec = parse(transform)
        val keyframesObject = transform["keyframes"] as? JsonObject
        val upper = max(0, durationMs)
        val sliced = LinkedHashMap<String, JsonElement>()
        for (property in PROPERTIES) {
            val rawFrames = keyframesObject?.get(property) as? JsonArray ?: continue
            val parsedFrames = spec.keyframes[property].orEmpty()
            if (parsedFrames.isEmpty()) continue
            val base = spec.baseValue(property)
            val boundary = evaluateNumber(base, parsedFrames, offsetMs.toDouble())
            val rebuilt = ArrayList<JsonElement>()
            rebuilt.add(
                buildJsonObject {
                    put("at_ms", 0)
                    put("value", boundary)
                    put("easing", "linear")
                },
            )
            for (element in rawFrames) {
                val frame = element as? JsonObject ?: continue
                val atMs = frame.intVal("at_ms") ?: continue
                if (atMs <= offsetMs) continue
                val shifted = atMs - offsetMs
                if (shifted <= 0 || shifted > upper) continue
                rebuilt.add(frame.withInt("at_ms", shifted))
            }
            sliced[property] = JsonArray(rebuilt)
        }
        return transform.withKey("keyframes", JsonObject(sliced))
    }

    /** Returns a copy of [transform] with a frame at [atMs] for [property] inserted/replaced. */
    fun upsertKeyframe(
        input: JsonObject?,
        property: String,
        atMs: Int,
        value: Double,
        easing: String = "linear",
    ): JsonObject {
        require(property in PROPERTIES) { "unknown transform property: $property" }
        require(atMs >= 0) { "at_ms must be >= 0" }
        val transform = projectedTransform(input)
        val keyframesObject = transform["keyframes"] as? JsonObject ?: JsonObject(emptyMap())
        val existing = (keyframesObject[property] as? JsonArray)?.mapNotNull { it as? JsonObject } ?: emptyList()
        val rounded = atMs
        val frames = existing.filter { (it.intVal("at_ms") ?: -1) != rounded }.toMutableList()
        frames.add(buildJsonObject {
            put("at_ms", rounded)
            put("value", value)
            put("easing", easing)
        })
        frames.sortBy { it.intVal("at_ms") ?: 0 }
        val updatedKeyframes = keyframesObject.withKey(property, JsonArray(frames))
        return transform.withKey("keyframes", updatedKeyframes)
    }

    /** Returns a copy of [transform] without a frame at [atMs] for [property]. */
    fun removeKeyframe(input: JsonObject?, property: String, atMs: Int): JsonObject {
        val transform = projectedTransform(input)
        val keyframesObject = transform["keyframes"] as? JsonObject ?: return transform
        val existing = (keyframesObject[property] as? JsonArray)?.mapNotNull { it as? JsonObject } ?: emptyList()
        val remaining = existing.filter { (it.intVal("at_ms") ?: -1) != atMs }
        val updatedKeyframes = if (remaining.isEmpty()) {
            JsonObject(keyframesObject.filterKeys { it != property })
        } else {
            keyframesObject.withKey(property, JsonArray(remaining))
        }
        return transform.withKey("keyframes", updatedKeyframes)
    }

    fun catalogJson(): JsonObject = buildJsonObject {
        put(
            "properties",
            buildJsonArray {
                val labels = mapOf(
                    "x" to "X 位置",
                    "y" to "Y 位置",
                    "scale" to "缩放",
                    "rotation" to "旋转",
                    "opacity" to "透明度",
                )
                val steps = mapOf("x" to 1.0, "y" to 1.0, "scale" to 0.01, "rotation" to 1.0, "opacity" to 0.01)
                for (property in PROPERTIES) {
                    val range = RANGES.getValue(property)
                    add(
                        buildJsonObject {
                            put("value", property)
                            put("label", labels.getValue(property))
                            put("min", range.min)
                            put("max", range.max)
                            put("step", steps.getValue(property))
                        },
                    )
                }
            },
        )
        put(
            "easings",
            buildJsonArray {
                for (easing in EASINGS) {
                    add(
                        buildJsonObject {
                            put("value", easing)
                            put("label", EASING_LABELS.getValue(easing))
                        },
                    )
                }
            },
        )
        put("max_keyframes", MAX_KEYFRAMES)
    }
}
