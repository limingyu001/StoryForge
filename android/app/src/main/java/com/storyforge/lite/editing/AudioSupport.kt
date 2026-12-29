package com.storyforge.lite.editing

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.roundToInt

/**
 * P9 audio enhancement support: fade / multi-point volume envelope / audio_gain math, validation
 * and document-side control slicing. Mirrors PC backend/app/rendering/audio_envelope.py and
 * backend/app/editing/audio_controls.py so preview, export and PC validation stay aligned.
 */
object AudioSupport {
    const val MIN_POINTS = 2
    const val MAX_POINTS = 64
    val EASINGS = setOf("linear", "ease_in", "ease_out", "ease_in_out")

    data class EnvelopePoint(
        val atMs: Int,
        val gainDb: Double,
        val easing: String = "linear",
    )

    /** P12 audio_crossfade gain window on the absolute timeline (ms). */
    data class TransitionGain(
        val windowStartMs: Double,
        val windowEndMs: Double,
        val incoming: Boolean,
        val curve: String,
    )

    /** PC audio_mix transition factor on top of static gain / fade / envelope / audio_gain. */
    fun transitionGainFactor(absMs: Double, gains: List<TransitionGain>): Double {
        if (gains.isEmpty()) return 1.0
        var factor = 1.0
        for (gain in gains) {
            if (gain.windowEndMs <= gain.windowStartMs) continue
            if (absMs < gain.windowStartMs || absMs >= gain.windowEndMs) continue
            val progress = (absMs - gain.windowStartMs) / (gain.windowEndMs - gain.windowStartMs)
            factor *= TransitionSupport.audioCrossfadeFactor(gain.curve, progress, gain.incoming)
        }
        return factor.coerceIn(0.0, 1.0)
    }

    fun isValidEasing(easing: String): Boolean = easing in EASINGS

    fun easeProgress(progress: Double, easing: String): Double {
        val t = progress.coerceIn(0.0, 1.0)
        return when (easing) {
            "ease_in" -> t * t * t
            "ease_out" -> 1.0 - (1.0 - t).pow(3)
            "ease_in_out" -> if (t < 0.5) 4.0 * t * t * t else 1.0 - ((-2.0 * t + 2.0).pow(3)) / 2.0
            else -> t
        }
    }

    /** Linear amplitude fade in/out, clamped to 0..1 (PC fade_factor). */
    fun fadeFactor(localMs: Double, durationMs: Int, fadeInMs: Int, fadeOutMs: Int): Double {
        var factor = 1.0
        if (fadeInMs > 0 && localMs < fadeInMs) {
            factor *= (localMs / fadeInMs).coerceIn(0.0, 1.0)
        }
        if (fadeOutMs > 0) {
            val remaining = durationMs - localMs
            if (remaining < fadeOutMs) {
                factor *= (remaining / fadeOutMs).coerceIn(0.0, 1.0)
            }
        }
        return factor.coerceIn(0.0, 1.0)
    }

    fun envelopeDbAt(points: List<EnvelopePoint>, localMs: Double): Double {
        if (points.isEmpty()) return 0.0
        if (localMs <= points.first().atMs) return points.first().gainDb
        if (localMs >= points.last().atMs) return points.last().gainDb
        for (index in 0 until points.size - 1) {
            val left = points[index]
            val right = points[index + 1]
            if (localMs <= right.atMs) {
                val span = right.atMs - left.atMs
                val progress = if (span <= 0) 0.0 else (localMs - left.atMs) / span
                val eased = easeProgress(progress, left.easing)
                return left.gainDb + (right.gainDb - left.gainDb) * eased
            }
        }
        return points.last().gainDb
    }

    /** Interpolate envelope in dB, then convert to linear gain clamped 0..1 (PC envelope_factor). */
    fun envelopeFactor(localMs: Double, points: List<EnvelopePoint>): Double {
        if (points.isEmpty()) return 1.0
        return gainDbToFactor(envelopeDbAt(points, localMs))
    }

    fun gainDbToFactor(gainDb: Double): Double {
        if (!gainDb.isFinite()) return 1.0
        return 10.0.pow(gainDb / 20.0).coerceIn(0.0, 1.0)
    }

    /** Parses an envelope array into points; assumes document validation passed. */
    fun parseEnvelope(element: JsonElement?): List<EnvelopePoint>? {
        val array = element as? JsonArray ?: return null
        val result = ArrayList<EnvelopePoint>(array.size)
        for (pointElement in array) {
            val point = pointElement as? JsonObject ?: continue
            val at = point.intVal("at_ms") ?: continue
            val gain = point.doubleVal("gain_db") ?: continue
            val easing = point.strVal("easing") ?: "linear"
            result.add(EnvelopePoint(at, gain, easing))
        }
        return result.ifEmpty { null }
    }

    fun envelopePointsFromItem(item: JsonObject): List<EnvelopePoint>? = parseEnvelope(item["audio_envelope"])

    /** First enabled audio_gain effect gain_db (PC effect_number order); fallback 0 dB. */
    fun audioGainDb(item: JsonObject): Double {
        val effects = item.arrVal("effects") ?: return 0.0
        for (effectElement in effects) {
            val effect = effectElement as? JsonObject ?: continue
            if (effect.boolVal("enabled") == false) continue
            if (effect.strVal("type") != "audio_gain") continue
            val params = effect.objVal("params") ?: continue
            val param = params["gain_db"] ?: continue
            val number = when (param) {
                is JsonObject -> (param["value"] as? JsonPrimitive)?.takeIf { !it.isString }?.content?.toDoubleOrNull()
                is JsonPrimitive -> param.takeIf { !it.isString }?.content?.toDoubleOrNull()
                else -> null
            }
            if (number != null && number.isFinite()) return number
        }
        return 0.0
    }

    fun audioGainFactor(item: JsonObject): Double = gainDbToFactor(audioGainDb(item))

    fun audioExtensionState(item: JsonObject): Pair<Double, Boolean>? {
        val audio = item.objVal("audio") ?: return null
        val volume = (audio.doubleVal("volume") ?: 1.0).coerceIn(0.0, 1.0)
        val muted = audio.boolVal("muted") ?: false
        return volume to muted
    }

    fun isConstantLegacyEnvelope(
        element: JsonElement?,
        volume: Double,
        muted: Boolean,
        durationMs: Int? = null,
    ): Boolean {
        val array = element as? JsonArray ?: return false
        if (array.size != 2) return false
        val first = array[0] as? JsonObject ?: return false
        val second = array[1] as? JsonObject ?: return false
        val at0 = first.intVal("at_ms") ?: return false
        val at1 = second.intVal("at_ms") ?: return false
        if (at0 != 0) return false
        if (durationMs != null && at1 != durationMs) return false
        if (at1 <= at0) return false
        val gain0 = first.doubleVal("gain_db") ?: return false
        val gain1 = second.doubleVal("gain_db") ?: return false
        if (kotlin.math.abs(gain0 - gain1) > 0.15) return false
        val expected = if (muted || volume <= 0.0001) -60.0 else 20.0 * kotlin.math.log10(volume)
        return kotlin.math.abs(gain0 - expected) <= 0.15
    }

    /** PC fade + envelope gain (excludes audio_gain and transition curves). */
    fun audioGainFactorAt(
        localMs: Double,
        durationMs: Int,
        fadeInMs: Int,
        fadeOutMs: Int,
        points: List<EnvelopePoint>?,
    ): Double {
        val fade = fadeFactor(localMs, durationMs, fadeInMs, fadeOutMs)
        val env = if (points.isNullOrEmpty()) 1.0 else envelopeFactor(localMs, points)
        return (fade * env).coerceIn(0.0, 1.0)
    }

    fun validateEnvelope(element: JsonElement?, durationMs: Int, label: String): List<String> {
        if (element == null || element is JsonNull) return emptyList()
        val issues = ArrayList<String>()
        val array = element as? JsonArray
        if (array == null) {
            issues.add("$label 必须为数组或 null")
            return issues
        }
        if (array.size !in MIN_POINTS..MAX_POINTS) {
            issues.add("$label 点数需为 2–64")
        }
        var previous: Int? = null
        for ((index, pointElement) in array.withIndex()) {
            val point = pointElement as? JsonObject
            if (point == null) {
                issues.add("$label[$index] 必须为对象")
                continue
            }
            val at = point.intVal("at_ms")
            val gain = point.doubleVal("gain_db")
            if (at == null) {
                issues.add("$label[$index].at_ms 必须为整数")
            } else {
                if (at < 0 || at > durationMs) issues.add("$label[$index].at_ms 超出片段时长")
                if (previous != null && at <= previous) issues.add("$label[$index].at_ms 必须严格递增")
                previous = at
            }
            if (gain == null || !gain.isFinite() || gain < -60.0 || gain > 0.0) {
                issues.add("$label[$index].gain_db 需在 -60..0")
            }
            val easingElement = point["easing"]
            if (easingElement != null && easingElement !is JsonNull) {
                val easing = (easingElement as? JsonPrimitive)?.takeIf { it.isString }?.content
                if (easing == null || easing !in EASINGS) {
                    issues.add("$label[$index].easing 非法")
                }
            }
        }
        return issues
    }

    /** Reports fade/envelope type and ownership issues for one clip item. */
    fun validateAudioControls(item: JsonObject, trackType: String, durationMs: Int, label: String): List<String> {
        val issues = ArrayList<String>()
        val fadeInElement = item["fade_in_ms"]
        val fadeOutElement = item["fade_out_ms"]
        val fadeIn = when {
            fadeInElement == null || fadeInElement is JsonNull -> 0
            else -> item.intVal("fade_in_ms") ?: run {
                issues.add("$label.fade_in_ms 必须为整数")
                null
            }
        }
        val fadeOut = when {
            fadeOutElement == null || fadeOutElement is JsonNull -> 0
            else -> item.intVal("fade_out_ms") ?: run {
                issues.add("$label.fade_out_ms 必须为整数")
                null
            }
        }
        val envelopeElement = item["audio_envelope"]
        val hasEnvelope = envelopeElement != null && envelopeElement !is JsonNull
        val hasControls = (fadeIn ?: 0) != 0 || (fadeOut ?: 0) != 0 || hasEnvelope
        if (hasControls && trackType != "audio") {
            issues.add("$label 的 fade_in_ms / fade_out_ms / audio_envelope 只能用于音频轨")
            return issues
        }
        if (fadeIn != null && fadeIn < 0) issues.add("$label.fade_in_ms 不能为负")
        if (fadeOut != null && fadeOut < 0) issues.add("$label.fade_out_ms 不能为负")
        if (fadeIn != null && fadeOut != null && fadeIn + fadeOut > durationMs) {
            issues.add("$label.fade_in_ms + fade_out_ms 超出片段时长")
        }
        issues.addAll(validateEnvelope(envelopeElement, durationMs, "$label.audio_envelope"))
        return issues
    }

    private fun envelopeObjects(array: JsonArray?): List<JsonObject>? {
        if (array == null) return null
        val result = ArrayList<JsonObject>(array.size)
        for (element in array) {
            val obj = element as? JsonObject ?: return null
            result.add(obj)
        }
        return result
    }

    private fun dbAtObjects(points: List<JsonObject>, localMs: Double): Double {
        if (points.isEmpty()) return 0.0
        val parsed = points.mapNotNull { p ->
            val at = p.intVal("at_ms") ?: return@mapNotNull null
            val gain = p.doubleVal("gain_db") ?: return@mapNotNull null
            EnvelopePoint(at, gain, p.strVal("easing") ?: "linear")
        }
        return envelopeDbAt(parsed, localMs)
    }

    private fun boundaryPoint(atMs: Int, gainDb: Double): JsonObject = buildJsonObject {
        put("at_ms", max(0, atMs))
        put("gain_db", gainDb.coerceIn(-60.0, 0.0))
        put("easing", "linear")
    }

    private fun normalizePointObjects(
        points: List<JsonObject>,
        deltaMs: Int = 0,
    ): List<JsonObject>? {
        val ordered = points.map { p ->
            val at = (p.intVal("at_ms") ?: 0) + deltaMs
            val extra = if (deltaMs == 0) p else p.withKeys(
                mapOf(
                    "at_ms" to JsonPrimitive(at),
                ),
            )
            at.coerceAtLeast(0) to extra
        }.sortedBy { it.first }
        val deduped = ArrayList<JsonObject>()
        for ((_, point) in ordered) {
            if (deduped.isNotEmpty()) {
                val previousAt = deduped.last().intVal("at_ms") ?: 0
                val currentAt = point.intVal("at_ms") ?: 0
                if (currentAt <= previousAt) {
                    deduped[deduped.size - 1] = point
                    continue
                }
            }
            deduped.add(point)
        }
        if (deduped.size !in MIN_POINTS..MAX_POINTS) return null
        return deduped
    }

    fun sliceEnvelope(
        points: JsonElement?,
        splitMs: Int,
        leftDurationMs: Int,
        rightDurationMs: Int,
        originalDurationMs: Int,
    ): Pair<JsonArray?, JsonArray?> {
        val objects = envelopeObjects(points as? JsonArray) ?: return null to null
        if (objects.isEmpty()) return null to null
        val boundaryDb = dbAtObjects(objects, splitMs.toDouble())
        val left = ArrayList<JsonObject>()
        for (point in objects) {
            val at = point.intVal("at_ms") ?: 0
            if (at < splitMs) left.add(point)
        }
        left.add(boundaryPoint(splitMs, boundaryDb))
        if (left.size == 1) {
            left.add(0, boundaryPoint(0, dbAtObjects(objects, 0.0)))
        }
        val right = ArrayList<JsonObject>()
        for (point in objects) {
            val at = point.intVal("at_ms") ?: 0
            if (at > splitMs) {
                right.add(point.withKeys(mapOf("at_ms" to JsonPrimitive(at - splitMs))))
            }
        }
        right.add(boundaryPoint(0, boundaryDb))
        if (right.size == 1) {
            right.add(boundaryPoint(rightDurationMs, dbAtObjects(objects, originalDurationMs.toDouble())))
        }
        val leftNorm = normalizePointObjects(left)
        val rightNorm = normalizePointObjects(right)
        return leftNorm?.let { JsonArray(it) } to rightNorm?.let { JsonArray(it) }
    }

    fun trimEnvelope(points: JsonElement?, durationMs: Int): JsonArray? {
        val objects = envelopeObjects(points as? JsonArray) ?: return null
        if (durationMs <= 0) return null
        if (objects.all { (it.intVal("at_ms") ?: 0) <= durationMs }) {
            return if (objects.size in MIN_POINTS..MAX_POINTS) JsonArray(objects) else null
        }
        return sliceEnvelope(JsonArray(objects), durationMs, durationMs, 0, durationMs).first
    }

    fun splitFades(
        fadeInMs: Int,
        fadeOutMs: Int,
        leftDurationMs: Int,
        rightDurationMs: Int,
    ): Pair<Pair<Int, Int>, Pair<Int, Int>> {
        val left = min(fadeInMs, leftDurationMs) to 0
        val right = 0 to min(fadeOutMs, rightDurationMs)
        return left to right
    }

    /** Clamps fades/envelopes after an implicit duration change (PC fit_audio_controls). */
    fun fitAudioControls(item: JsonObject, trackType: String, durationMs: Int): JsonObject {
        if (trackType != "audio") return item
        val upper = max(0, durationMs)
        val rawIn = item.intVal("fade_in_ms") ?: 0
        val rawOut = item.intVal("fade_out_ms") ?: 0
        val fadeIn = rawIn.coerceIn(0, upper)
        val fadeOut = rawOut.coerceIn(0, max(0, upper - fadeIn))
        var next = item
        if (item.containsKey("fade_in_ms") || fadeIn != 0) next = next.withInt("fade_in_ms", fadeIn)
        if (item.containsKey("fade_out_ms") || fadeOut != 0) next = next.withInt("fade_out_ms", fadeOut)
        val env = item["audio_envelope"]
        if (env != null && env !is JsonNull) {
            val trimmed = trimEnvelope(env, upper)
            next = if (trimmed == null) next.withKey("audio_envelope", JsonNull) else next.withKey("audio_envelope", trimmed)
        }
        return next
    }

    fun projectEnvelope(item: JsonObject): JsonElement {
        val array = item["audio_envelope"] as? JsonArray ?: return JsonNull
        return JsonArray(array.mapNotNull { it as? JsonObject })
    }

    /** Adds/updates/removes the single audio_gain effect on a clip (gainDb null removes all). */
    fun applyAudioGain(item: JsonObject, gainDb: Double?): JsonObject {
        if (gainDb != null && (!gainDb.isFinite() || gainDb < -60.0 || gainDb > 12.0)) {
            throw EditingException("EDITING_VALIDATION_FAILED", "音频增益需在 -60..12 dB")
        }
        val effects = (item.arrVal("effects")?.mapNotNull { it as? JsonObject } ?: emptyList()).toMutableList()
        if (gainDb == null) {
            effects.removeAll { it.strVal("type") == "audio_gain" }
            return item.withKey("effects", JsonArray(effects))
        }
        val existingIndex = effects.indexOfFirst { it.strVal("type") == "audio_gain" }
        val params = buildJsonObject {
            put("gain_db", buildJsonObject {
                put("mode", "static")
                put("value", JsonPrimitive(gainDb))
            })
        }
        if (existingIndex >= 0) {
            effects[existingIndex] = effects[existingIndex].withKeys(
                mapOf(
                    "enabled" to JsonPrimitive(true),
                    "params" to params,
                ),
            )
        } else {
            effects.add(
                buildJsonObject {
                    put("id", EditingIds.effect())
                    put("type", "audio_gain")
                    put("enabled", true)
                    put("params", params)
                },
            )
        }
        return item.withKey("effects", JsonArray(effects))
    }

    /** Effective static fallback gain for audio clips without an envelope. */
    fun legacyEffectiveVolume(item: JsonObject): Pair<Double, Boolean> {
        val extension = audioExtensionState(item)
        if (extension != null) return extension
        val env = item.arrVal("audio_envelope")
        if (env != null && env.isNotEmpty()) {
            val last = env.lastOrNull() as? JsonObject
            val db = last?.doubleVal("gain_db") ?: 0.0
            if (db <= -60.0) return 0.0 to false
            return gainDbToFactor(db) to false
        }
        return 1.0 to false
    }
}
