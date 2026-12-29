package com.storyforge.lite.editing

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * Pure-Kotlin timeline slicing for range exports: cuts the first sequence to [startMs, endMs)
 * and shifts retained items/transitions to a zero-based local timeline. Clips keep source-accurate
 * boundaries (speed / speed_curve aware) and reuse the shared transform/audio/transition helpers.
 */
object ExportRangeSupport {
    /**
     * Returns a copy of [doc] whose first sequence is sliced to [startMs, endMs) and shifted to
     * start at 0. Unknown fields are preserved everywhere and [doc] itself is never modified.
     */
    fun sliceDocument(doc: JsonObject, startMs: Int, endMs: Int): JsonObject {
        require(startMs >= 0 && endMs > startMs) { "导出区间无效：[$startMs, $endMs)" }
        val sequences = doc.arrVal("sequences") ?: return doc
        if (sequences.isEmpty()) return doc
        val first = sequences.firstOrNull() as? JsonObject ?: return doc
        val sliced = sliceSequence(first, startMs, endMs)
        val updatedSequences = JsonArray(
            sequences.mapIndexed { index, element -> if (index == 0) sliced else element },
        )
        return doc.withKey("sequences", updatedSequences)
    }

    private data class SurvivingItem(
        val trackId: String,
        val original: JsonObject,
        val sliced: JsonObject,
    )

    private fun sliceSequence(sequence: JsonObject, startMs: Int, endMs: Int): JsonObject {
        val rawTracks = sequence.arrVal("tracks")
        val surviving = LinkedHashMap<String, SurvivingItem>()
        val trackTypes = HashMap<String, String>()
        var result = sequence
        if (rawTracks != null) {
            val newTracks = ArrayList<JsonElement>(rawTracks.size)
            for (trackElement in rawTracks) {
                val track = trackElement as? JsonObject
                if (track == null) {
                    newTracks.add(trackElement)
                    continue
                }
                val trackId = track.strVal("id")
                if (trackId != null) trackTypes[trackId] = track.strVal("type") ?: ""
                newTracks.add(sliceTrack(track, startMs, endMs, surviving))
            }
            result = result.withKey("tracks", JsonArray(newTracks))
        }
        val rawTransitions = sequence["transitions"]
        if (rawTransitions is JsonArray) {
            val kept = sliceTransitions(rawTransitions, surviving, trackTypes, startMs, endMs)
            result = result.withKey("transitions", JsonArray(kept))
        }
        return result
    }

    private fun sliceTrack(
        track: JsonObject,
        startMs: Int,
        endMs: Int,
        surviving: MutableMap<String, SurvivingItem>,
    ): JsonObject {
        val rawItems = track.arrVal("items") ?: return track
        val trackId = track.strVal("id") ?: ""
        val trackType = track.strVal("type") ?: ""
        val items = ArrayList<JsonObject>(rawItems.size)
        for (itemElement in rawItems) {
            val item = itemElement as? JsonObject ?: continue
            val sliced = sliceItem(item, trackType, startMs, endMs) ?: continue
            val id = item.strVal("id")
            if (id != null) surviving[id] = SurvivingItem(trackId, item, sliced)
            items.add(sliced)
        }
        val sorted = items.sortedWith(
            compareBy<JsonObject>({ it.intVal("timeline_start_ms") ?: 0 }, { it.strVal("id") ?: "" }),
        )
        return track.withKey("items", JsonArray(sorted))
    }

    private fun sliceItem(
        item: JsonObject,
        trackType: String,
        startMs: Int,
        endMs: Int,
    ): JsonObject? {
        val itemStart = max(0, item.intVal("timeline_start_ms") ?: 0)
        val dur = EditingDocuments.itemDurationMs(item)
        if (dur <= 0) return null
        val itemEnd = itemStart + dur
        if (itemEnd <= startMs || itemStart >= endMs) return null
        val newStart = max(itemStart, startMs) - startMs
        val localLeft = max(0, startMs - itemStart)
        val localRight = max(0, itemEnd - endMs)
        val keptDur = dur - localLeft - localRight
        if (keptDur <= 0) return null
        val kind = item.strVal("kind") ?: "clip"
        return if (kind == "clip") {
            sliceClip(item, trackType, newStart, localLeft, localRight, keptDur, dur)
        } else {
            sliceNonClip(item, newStart, localLeft, keptDur)
        }
    }

    private fun sliceNonClip(item: JsonObject, newStart: Int, localLeft: Int, keptDur: Int): JsonObject {
        var updated = item
            .withInt("timeline_start_ms", newStart)
            .withInt("duration_ms", keptDur)
        updated = sliceTransformIfNeeded(updated, localLeft, keptDur)
        return updated
    }

    private fun hasKeyframes(transform: JsonObject): Boolean {
        val keyframes = transform["keyframes"] as? JsonObject ?: return false
        return keyframes.values.any { element -> (element as? JsonArray)?.isNotEmpty() == true }
    }

    private fun sliceTransformIfNeeded(item: JsonObject, offsetMs: Int, durationMs: Int): JsonObject {
        val transform = item.objVal("transform") ?: return item
        if (!hasKeyframes(transform)) return item
        val sliced = TransformSupport.sliceTransform(transform, offsetMs, durationMs) ?: return item
        val normalized = TransformSupport.normalizeTransform(sliced, durationMs) ?: sliced
        return item.withKey("transform", normalized)
    }

    private fun sliceClip(
        item: JsonObject,
        trackType: String,
        newStart: Int,
        localLeft: Int,
        localRight: Int,
        keptDur: Int,
        dur: Int,
    ): JsonObject {
        val source = item.objVal("source") ?: return item.withInt("timeline_start_ms", newStart)
        val inMs = source.intVal("in_ms") ?: 0
        val outMs = source.intVal("out_ms") ?: 0
        val rawSpeed = item.doubleVal("speed") ?: 1.0
        val speed = if (rawSpeed > 0.0) rawSpeed else 1.0
        val rawCurve = item["speed_curve"]
        val curve = SpeedCurveSupport.parseCurve(rawCurve)

        fun sourceAt(localMs: Int): Int {
            val mapped = if (curve == null) {
                inMs + (localMs.toDouble() * speed).roundToInt()
            } else {
                SpeedCurveSupport.sourcePositionMs(
                    inMs = inMs,
                    outMs = outMs,
                    speed = speed,
                    curve = curve,
                    durationMs = dur.toDouble(),
                    localMs = localMs.toDouble(),
                ).roundToInt()
            }
            return mapped.coerceIn(inMs, outMs)
        }

        val low = inMs
        val high = outMs
        var newIn = sourceAt(localLeft).coerceIn(low, high)
        var newOut = sourceAt(localLeft + keptDur).coerceIn(low, high)
        if (newOut <= newIn) {
            newIn = low
            newOut = high
        }
        if (newOut <= newIn) {
            newOut = min(high, low + 1)
            newIn = max(low, newOut - 1)
        }

        var newCurveElement: JsonElement? = null
        if (curve != null) {
            if (localLeft == 0 && newOut == outMs) {
                newCurveElement = rawCurve
            } else {
                val pLeft = localLeft.toDouble() / dur.toDouble()
                val right = SpeedCurveSupport.sliceCurve(rawCurve, pLeft).second
                if (right == null) {
                    newCurveElement = null
                } else {
                    val remainingSpan = dur - localLeft
                    val ratio = if (remainingSpan > 0) keptDur.toDouble() / remainingSpan.toDouble() else 1.0
                    newCurveElement = when {
                        ratio >= 1.0 -> right
                        ratio <= 0.0 -> null
                        else -> SpeedCurveSupport.sliceCurve(right, ratio).first
                    }
                }
            }
        }

        var newDur = SpeedCurveSupport.durationMs(newIn, newOut, speed, newCurveElement)
        if (newDur <= 0) newDur = keptDur

        val newSource = source
            .withInt("in_ms", newIn)
            .withInt("out_ms", newOut)
        var updated = item
            .withKey("source", newSource)
            .withInt("timeline_start_ms", newStart)
        updated = sliceTransformIfNeeded(updated, localLeft, newDur)
        if (newCurveElement != null) {
            updated = updated.withKey("speed_curve", newCurveElement)
        }
        updated = sliceAudioControls(updated, item, trackType, dur, localLeft, localRight, keptDur)
        return updated
    }

    private fun sliceAudioControls(
        updatedItem: JsonObject,
        originalItem: JsonObject,
        trackType: String,
        dur: Int,
        localLeft: Int,
        localRight: Int,
        keptDur: Int,
    ): JsonObject {
        val hasAudioControl = trackType == "audio" ||
            originalItem.containsKey("fade_in_ms") ||
            originalItem.containsKey("fade_out_ms") ||
            originalItem.containsKey("audio_envelope")
        if (!hasAudioControl) return updatedItem

        var result = updatedItem
        if (originalItem.containsKey("fade_in_ms")) {
            val fadeIn = max(0, (originalItem.intVal("fade_in_ms") ?: 0) - localLeft)
            result = result.withInt("fade_in_ms", fadeIn)
        }
        if (originalItem.containsKey("fade_out_ms")) {
            val fadeOut = max(0, (originalItem.intVal("fade_out_ms") ?: 0) - localRight)
            result = result.withInt("fade_out_ms", fadeOut)
        }
        val envelope = originalItem["audio_envelope"]
        if (envelope != null && envelope !is JsonNull && !(localLeft == 0 && localRight == 0)) {
            val firstRight = AudioSupport.sliceEnvelope(
                envelope,
                splitMs = localLeft,
                leftDurationMs = localLeft,
                rightDurationMs = dur - localLeft,
                originalDurationMs = dur,
            ).second
            val sliced: JsonArray? = when {
                firstRight == null -> null
                localRight > 0 -> AudioSupport.sliceEnvelope(
                    firstRight,
                    splitMs = keptDur,
                    leftDurationMs = keptDur,
                    rightDurationMs = max(0, dur - localLeft - keptDur),
                    originalDurationMs = dur - localLeft,
                ).first
                else -> firstRight
            }
            result = result.withKey("audio_envelope", sliced ?: JsonNull)
        }
        return result
    }

    private fun sliceTransitions(
        raw: JsonArray,
        surviving: Map<String, SurvivingItem>,
        trackTypes: Map<String, String>,
        startMs: Int,
        endMs: Int,
    ): List<JsonObject> {
        val kept = ArrayList<JsonObject>()
        for (entry in raw) {
            val transitionObject = entry as? JsonObject ?: continue
            val transition = TransitionSupport.parse(transitionObject) ?: continue
            val trackId = transition.trackId
            val trackType = trackTypes[trackId] ?: continue
            val spec = TransitionSupport.specFor(transition.type) ?: continue
            if (trackType !in spec.trackTypes) continue
            val fromEntry = surviving[transition.fromItemId] ?: continue
            val toEntry = surviving[transition.toItemId] ?: continue
            if (fromEntry.trackId != trackId || toEntry.trackId != trackId) continue
            if ((fromEntry.original.strVal("kind") ?: "clip") != "clip") continue
            if ((toEntry.original.strVal("kind") ?: "clip") != "clip") continue
            val fromStart = max(0, fromEntry.original.intVal("timeline_start_ms") ?: 0)
            val fromEnd = fromStart + EditingDocuments.itemDurationMs(fromEntry.original)
            val toStart = max(0, toEntry.original.intVal("timeline_start_ms") ?: 0)
            if (fromEnd != toStart) continue
            val (winStart, winEnd) = TransitionSupport.window(transition, toStart)
            if (winStart < startMs || winEnd > endMs) continue
            val newFromStart = max(0, fromEntry.sliced.intVal("timeline_start_ms") ?: 0)
            val newFromEnd = newFromStart + EditingDocuments.itemDurationMs(fromEntry.sliced)
            val newToStart = max(0, toEntry.sliced.intVal("timeline_start_ms") ?: 0)
            if (newFromEnd != newToStart) continue
            kept.add(transitionObject)
        }
        return kept
    }
}
