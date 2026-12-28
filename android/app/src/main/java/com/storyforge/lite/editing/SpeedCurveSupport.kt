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
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.max
import kotlin.math.roundToLong

/**
 * PC-compatible speed curve math, validation and JSON helpers (schema 1.7 ClipItem.speed_curve).
 *
 * Curve points are defined over normalized clip timeline progress (0 = clip start, 1 = clip end),
 * matching PC backend/app/editing/speed.py. Point speed is an absolute curve multiplier on top of
 * ClipItem.speed; a clip's timeline duration is sourceDuration / (speed * curveArea). All
 * functions are pure so they can be shared by editing, rendering and unit tests.
 */
object SpeedCurveSupport {
    const val MIN_POINTS = 2
    const val MAX_POINTS = 32
    const val UI_MAX_POINTS = 8
    const val MIN_POINT_SPEED = 0.1
    const val MAX_POINT_SPEED = 10.0
    const val MIN_BASE_SPEED = 0.25
    const val MAX_BASE_SPEED = 4.0
    const val DEFAULT_EASING = "linear"

    private const val EPSILON = 1e-9
    private const val END_TOLERANCE = 1e-6
    private const val SIMPSON_STEPS = 16

    val EASINGS = listOf("linear", "ease_in", "ease_out", "ease_in_out")

    data class CurvePoint(val at: Double, val speed: Double, val easing: String = DEFAULT_EASING)

    data class Curve(val points: List<CurvePoint>)

    /** One piecewise-constant Media3 SpeedProvider segment, keyed by source-time offset from clip in_ms. */
    data class PlaybackSegment(val startUs: Long, val speed: Double)

    private fun numberValue(element: JsonElement?): Double? {
        val primitive = element as? JsonPrimitive ?: return null
        if (primitive.isString) return null
        return primitive.content.toDoubleOrNull()?.takeIf { it.isFinite() }
    }

    private fun easingValue(element: JsonElement?): String? {
        val primitive = element as? JsonPrimitive ?: return null
        if (!primitive.isString) return null
        return primitive.content.takeIf { it in EASINGS }
    }

    /** Cubic easing shared with PC apply_easing (animation.py / schema._ease_speed). */
    fun applyEasing(progress: Double, easing: String): Double {
        val t = progress.coerceIn(0.0, 1.0)
        return when (easing) {
            "ease_in" -> t * t * t
            "ease_out" -> {
                val inv = 1.0 - t
                1.0 - inv * inv * inv
            }
            "ease_in_out" -> {
                if (t < 0.5) {
                    4.0 * t * t * t
                } else {
                    val inv = -2.0 * t + 2.0
                    1.0 - (inv * inv * inv) / 2.0
                }
            }
            else -> t
        }
    }

    private fun orderedPoints(curve: Curve?): List<CurvePoint> {
        if (curve == null || curve.points.size < 2) {
            return listOf(CurvePoint(0.0, 1.0), CurvePoint(1.0, 1.0))
        }
        return curve.points.sortedBy { it.at }
    }

    /** Relative speed at normalized timeline progress, with per-segment easing. */
    fun speedAt(curve: Curve?, progress: Double): Double {
        val p = progress.coerceIn(0.0, 1.0)
        val points = orderedPoints(curve)
        if (p <= points.first().at) return points.first().speed
        if (p >= points.last().at) return points.last().speed
        for (index in 0 until points.size - 1) {
            val left = points[index]
            val right = points[index + 1]
            if (left.at <= p && p <= right.at) {
                val span = right.at - left.at
                if (span <= EPSILON) return right.speed
                val eased = applyEasing((p - left.at) / span, left.easing)
                return left.speed + (right.speed - left.speed) * eased
            }
        }
        return points.last().speed
    }

    /** Simpson integral of one eased speed ramp over [0, upto] in curve space. */
    private fun segmentArea(
        startSpeed: Double,
        endSpeed: Double,
        easing: String,
        length: Double,
        upto: Double? = null,
    ): Double {
        if (length <= 0.0) return 0.0
        val limit = (upto ?: length).coerceIn(0.0, length)
        if (limit <= 0.0) return 0.0
        val steps = SIMPSON_STEPS
        val step = limit / steps
        var total = 0.0
        for (sample in 0..steps) {
            val u = step * sample
            val eased = applyEasing(u / length, easing)
            val value = startSpeed + (endSpeed - startSpeed) * eased
            val weight = when {
                sample == 0 || sample == steps -> 1.0
                sample % 2 == 1 -> 4.0
                else -> 2.0
            }
            total += weight * value
        }
        return total * step / 3.0
    }

    /** Integrated average speed over normalized clip progress. */
    fun curveArea(curve: Curve?): Double {
        if (curve == null || curve.points.size < 2) return 1.0
        val points = curve.points.sortedBy { it.at }
        var total = 0.0
        for (index in 0 until points.size - 1) {
            val left = points[index]
            val right = points[index + 1]
            total += segmentArea(left.speed, right.speed, left.easing, right.at - left.at)
        }
        return if (total > EPSILON) total else 1.0
    }

    /** Fraction of the source clip consumed at normalized timeline progress. */
    fun curveProgress(curve: Curve?, progress: Double): Double {
        val p = progress.coerceIn(0.0, 1.0)
        val points = orderedPoints(curve)
        var consumed = 0.0
        for (index in 0 until points.size - 1) {
            val left = points[index]
            val right = points[index + 1]
            if (p <= left.at) break
            if (p >= right.at) {
                consumed += segmentArea(left.speed, right.speed, left.easing, right.at - left.at)
                continue
            }
            consumed += segmentArea(left.speed, right.speed, left.easing, right.at - left.at, p - left.at)
            break
        }
        return (consumed / curveArea(curve)).coerceIn(0.0, 1.0)
    }

    /** Inverse of curveProgress: normalized timeline progress for source progress (binary search). */
    fun timelineProgressForSource(curve: Curve?, sourceProgress: Double): Double {
        val target = sourceProgress.coerceIn(0.0, 1.0)
        if (curve == null || curve.points.size < 2) return target
        var low = 0.0
        var high = 1.0
        for (iteration in 0 until 40) {
            val middle = (low + high) / 2.0
            if (curveProgress(curve, middle) < target) low = middle else high = middle
        }
        return (low + high) / 2.0
    }

    /** Maps clip-local timeline milliseconds to asset milliseconds (PC speed.source_position_ms). */
    fun sourcePositionMs(
        inMs: Int,
        outMs: Int,
        speed: Double,
        curve: Curve?,
        durationMs: Double,
        localMs: Double,
    ): Double {
        val baseSpeed = if (speed > 0.0) speed else 1.0
        if (curve == null || curve.points.size < 2) {
            return inMs + localMs * baseSpeed
        }
        val duration = max(1.0, durationMs)
        if (localMs < 0.0) {
            val rate = baseSpeed * speedAt(curve, 0.0)
            return inMs + localMs * rate
        }
        if (localMs > duration) {
            val rate = baseSpeed * speedAt(curve, 1.0)
            return outMs + (localMs - duration) * rate
        }
        val progress = curveProgress(curve, localMs / duration)
        return inMs + (outMs - inMs) * progress
    }

    /** Inverse mapping used by transcript/subtitle alignment (PC speed.timeline_local_ms). */
    fun timelineLocalMs(
        sourceMs: Double,
        inMs: Int,
        outMs: Int,
        speed: Double,
        curve: Curve?,
        durationMs: Int,
    ): Double {
        val baseSpeed = if (speed > 0.0) speed else 1.0
        val duration = max(1, durationMs).toDouble()
        if (curve == null || curve.points.size < 2) {
            return (sourceMs - inMs) / baseSpeed
        }
        if (sourceMs <= inMs) {
            val rate = baseSpeed * speedAt(curve, 0.0)
            return (sourceMs - inMs) / max(rate, 0.01)
        }
        if (sourceMs >= outMs) {
            val rate = baseSpeed * speedAt(curve, 1.0)
            return duration + (sourceMs - outMs) / max(rate, 0.01)
        }
        val span = max(1, outMs - inMs)
        val target = ((sourceMs - inMs) / span).coerceIn(0.0, 1.0)
        var low = 0.0
        var high = 1.0
        for (iteration in 0 until 40) {
            val middle = (low + high) / 2.0
            if (curveProgress(curve, middle) < target) low = middle else high = middle
        }
        return (low + high) / 2.0 * duration
    }

    /**
     * Timeline duration in milliseconds. Uniform clips keep the existing P5 ceil() behaviour;
     * curved clips use PC item_timeline_duration_ms: floor(source / (speed * area) + 0.5).
     */
    fun durationMs(inMs: Int, outMs: Int, speed: Double, curveElement: JsonElement?): Int {
        val source = max(0, outMs - inMs)
        val base = if (speed > 0.0) speed else 1.0
        val curve = parseCurve(curveElement)
        if (curve == null) {
            return max(0, ceil(source / base).toInt())
        }
        val area = curveArea(curve)
        return max(0, floor(source / (base * area) + 0.5).toInt())
    }

    /** Effective average playback rate (base speed × integrated curve area). */
    fun effectiveSpeed(speed: Double, curveElement: JsonElement?): Double {
        val base = if (speed > 0.0) speed else 1.0
        val curve = parseCurve(curveElement)
        return base * if (curve == null) 1.0 else curveArea(curve)
    }

    fun curveArea(curveElement: JsonElement?): Double = curveArea(parseCurve(curveElement))

    /**
     * Validates a ClipItem.speed_curve JSON element. Null is valid (no curve). Unknown keys are
     * accepted and preserved; point ordering is normalized by the PC schema, so unsorted points are
     * accepted as long as sorted control points are strictly increasing from 0 to 1.
     */
    fun validateCurve(element: JsonElement, path: String = "speed_curve"): List<String> {
        val issues = ArrayList<String>()
        if (element is JsonNull) return issues
        val obj = element as? JsonObject ?: return listOf("$path 必须为对象或 null")
        val pointsElement = obj["points"]
        if (pointsElement !is JsonArray) {
            issues.add("$path.points 必须是数组")
            return issues
        }
        if (pointsElement.size !in MIN_POINTS..MAX_POINTS) {
            issues.add("$path.points 数量需为 $MIN_POINTS–$MAX_POINTS")
        }
        data class Parsed(val at: Double?, val speed: Double?)
        val parsed = ArrayList<Parsed>()
        for ((index, pointElement) in pointsElement.withIndex()) {
            val point = pointElement as? JsonObject
            if (point == null) {
                issues.add("$path.points[$index] 必须为对象")
                continue
            }
            val at = numberValue(point["at"])
            val speed = numberValue(point["speed"])
            if (at == null) {
                issues.add("$path.points[$index].at 必须为数字")
            } else if (at < 0.0 || at > 1.0) {
                issues.add("$path.points[$index].at 需在 0–1 之间")
            }
            if (speed == null) {
                issues.add("$path.points[$index].speed 必须为数字")
            } else if (speed < MIN_POINT_SPEED || speed > MAX_POINT_SPEED) {
                issues.add("$path.points[$index].speed 需在 $MIN_POINT_SPEED–$MAX_POINT_SPEED 之间")
            }
            val easingElement = point["easing"]
            if (easingElement != null) {
                val easing = easingValue(easingElement)
                if (easing == null) {
                    issues.add("$path.points[$index].easing 非法，需为 linear/ease_in/ease_out/ease_in_out")
                }
            }
            parsed.add(Parsed(at, speed))
        }
        val numeric = parsed.filter { it.at != null }
        if (numeric.size >= 2) {
            val ordered = numeric.sortedBy { it.at!! }
            if (abs(ordered.first().at!!) > END_TOLERANCE || abs(ordered.last().at!! - 1.0) > END_TOLERANCE) {
                issues.add("$path 速度曲线必须从 0 开始、到 1 结束")
            }
            var previous: Double? = null
            var duplicate = false
            for (item in ordered) {
                val at = item.at!!
                if (previous != null && at <= previous + EPSILON) {
                    duplicate = true
                    break
                }
                previous = at
            }
            if (duplicate) issues.add("$path 速度曲线控制点必须严格递增")
        }
        return issues
    }

    /** Sorts control points and fills the default easing; preserves unknown keys at all levels. */
    fun normalizeCurve(element: JsonObject): JsonObject {
        val points = (element["points"] as? JsonArray)?.mapNotNull { it as? JsonObject } ?: return element
        val sorted = points.sortedBy { numberValue(it["at"]) ?: 0.0 }
        val normalized = sorted.map { point ->
            val map = LinkedHashMap<String, JsonElement>(point)
            if (map["easing"] == null) map["easing"] = JsonPrimitive(DEFAULT_EASING)
            JsonObject(map)
        }
        return JsonObject(element + ("points" to JsonArray(normalized)))
    }

    /** Parses a curve for math/rendering; returns null when absent or structurally unusable. */
    fun parseCurve(element: JsonElement?): Curve? {
        if (element == null || element is JsonNull) return null
        val obj = element as? JsonObject ?: return null
        val pointsArray = obj["points"] as? JsonArray ?: return null
        val points = pointsArray.mapNotNull { pointElement ->
            val point = pointElement as? JsonObject ?: return@mapNotNull null
            val at = numberValue(point["at"]) ?: return@mapNotNull null
            val speed = numberValue(point["speed"]) ?: return@mapNotNull null
            if (speed <= 0.0) return@mapNotNull null
            val easing = (point["easing"] as? JsonPrimitive)?.takeIf { it.isString }?.content ?: DEFAULT_EASING
            CurvePoint(at, speed, easing)
        }.sortedBy { it.at }
        if (points.size < 2) return null
        return Curve(points)
    }

    private fun interpolatePoint(curve: Curve, at: Double): Pair<Double, String> {
        val points = orderedPoints(curve)
        if (at <= points.first().at) return points.first().speed to points.first().easing
        if (at >= points.last().at) return points.last().speed to points.last().easing
        for (index in 0 until points.size - 1) {
            val left = points[index]
            val right = points[index + 1]
            if (left.at <= at && at <= right.at) {
                val span = right.at - left.at
                if (span <= EPSILON) return right.speed to left.easing
                val eased = applyEasing((at - left.at) / span, left.easing)
                return (left.speed + (right.speed - left.speed) * eased) to left.easing
            }
        }
        return points.last().speed to points.last().easing
    }

    /**
     * Splits a curve at normalized timeline progress and renormalizes both halves; mirrors PC
     * speed.slice_speed_curve. Unknown point/curve fields are preserved.
     */
    fun sliceCurve(element: JsonElement?, progress: Double): Pair<JsonObject?, JsonObject?> {
        if (element == null || element is JsonNull) return null to null
        val obj = element as? JsonObject ?: return null to null
        val curve = parseCurve(obj) ?: return null to null
        val rawPoints = (obj["points"] as? JsonArray)
            ?.mapNotNull { it as? JsonObject }
            ?.sortedBy { numberValue(it["at"]) ?: 0.0 }
            ?: return null to null
        val p = progress.coerceIn(EPSILON, 1.0 - EPSILON)
        val (boundarySpeed, boundaryEasing) = interpolatePoint(curve, p)
        val boundary = buildJsonObject {
            put("at", p)
            put("speed", boundarySpeed)
            put("easing", boundaryEasing)
        }
        val leftRaw = rawPoints.filter { (numberValue(it["at"]) ?: 0.0) < p - EPSILON } + boundary
        val rightRaw = listOf(boundary) + rawPoints.filter { (numberValue(it["at"]) ?: 0.0) > p + EPSILON }

        fun renormalize(raw: List<JsonObject>, span: Double): JsonObject {
            val baseAt = numberValue(raw.firstOrNull()?.get("at")) ?: 0.0
            val points = raw.map { point ->
                val at = numberValue(point["at"]) ?: baseAt
                val map = LinkedHashMap<String, JsonElement>(point)
                map["at"] = JsonPrimitive(((at - baseAt) / span).coerceIn(0.0, 1.0))
                val easing = (point["easing"] as? JsonPrimitive)?.takeIf { it.isString }?.content ?: DEFAULT_EASING
                map["easing"] = JsonPrimitive(easing)
                JsonObject(map)
            }
            return JsonObject(obj + ("points" to JsonArray(points)))
        }

        val left = renormalize(leftRaw, p)
        val right = renormalize(rightRaw, 1.0 - p)
        return left to right
    }

    /**
     * Converts a PC timeline-progress curve into Media3 SpeedProvider segments over source-time.
     * Each segment uses the exact average curve speed over a timeline-progress slice, so the sum of
     * source-time / speed reproduces sourceDuration / (baseSpeed * curveArea) regardless of step
     * count. More steps give a smoother approximation of the continuous PC mapping.
     */
    fun playbackSegments(
        curveElement: JsonElement?,
        baseSpeed: Double,
        sourceDurationMs: Int,
    ): List<PlaybackSegment> {
        val curve = parseCurve(curveElement) ?: return emptyList()
        if (sourceDurationMs <= 0) return emptyList()
        val base = if (baseSpeed > 0.0) baseSpeed else 1.0
        val area = curveArea(curve)
        val count = (sourceDurationMs / 100).coerceIn(16, 64)
        val result = ArrayList<PlaybackSegment>(count)
        var lastStart = -1L
        for (index in 0 until count) {
            val p0 = index.toDouble() / count
            val p1 = (index + 1).toDouble() / count
            val s0 = curveProgress(curve, p0)
            val s1 = curveProgress(curve, p1)
            val averageCurveSpeed = ((s1 - s0) * area / (p1 - p0)).coerceAtLeast(1e-6)
            val startUs = (s0 * sourceDurationMs * 1000.0).roundToLong().coerceAtLeast(0L)
            if (index == 0) {
                result.add(PlaybackSegment(0L, base * averageCurveSpeed))
                lastStart = 0L
            } else if (startUs > lastStart) {
                result.add(PlaybackSegment(startUs, base * averageCurveSpeed))
                lastStart = startUs
            }
        }
        if (result.isEmpty()) {
            result.add(PlaybackSegment(0L, base * area))
        }
        return result
    }

    /** Catalog used by the workbench API and mobile speed panel. */
    fun presetCatalogJson(): JsonArray = buildJsonArray {
        add(preset("uniform", "匀速", "保持 1× 匀速", listOf(
            CurvePoint(0.0, 1.0, "linear"),
            CurvePoint(1.0, 1.0, "linear"),
        )))
        add(preset("slow_in_fast_out", "慢入快出", "开头慢、结尾快", listOf(
            CurvePoint(0.0, 0.5, "ease_in_out"),
            CurvePoint(0.5, 1.0, "ease_in_out"),
            CurvePoint(1.0, 2.0, "linear"),
        )))
        add(preset("fast_in_slow_out", "快入慢出", "开头快、结尾慢", listOf(
            CurvePoint(0.0, 2.0, "ease_in_out"),
            CurvePoint(0.5, 1.0, "ease_in_out"),
            CurvePoint(1.0, 0.5, "linear"),
        )))
        add(preset("slow_fast_slow", "慢-快-慢", "两头慢、中段快", listOf(
            CurvePoint(0.0, 0.6, "ease_in_out"),
            CurvePoint(0.35, 1.8, "linear"),
            CurvePoint(0.65, 1.8, "ease_in_out"),
            CurvePoint(1.0, 0.6, "linear"),
        )))
    }

    private fun preset(id: String, label: String, description: String, points: List<CurvePoint>): JsonObject =
        buildJsonObject {
            put("id", id)
            put("label", label)
            put("description", description)
            put("curve", buildJsonObject {
                put("points", buildJsonArray {
                    for (point in points) {
                        add(buildJsonObject {
                            put("at", point.at)
                            put("speed", point.speed)
                            put("easing", point.easing)
                        })
                    }
                })
            })
        }
}
