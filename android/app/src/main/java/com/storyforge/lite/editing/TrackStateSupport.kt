package com.storyforge.lite.editing

import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/**
 * Pure (Android-free, unit-testable) helpers for EditingDocument 1.7 per-track state flags
 * (locked/muted/solo/hidden). Missing state, missing keys and non-boolean values default to false;
 * unknown keys inside `state` are preserved by [normalize] and accepted by [validateState].
 */
object TrackStateSupport {
    val STATE_KEYS: List<String> = listOf("locked", "muted", "solo", "hidden")

    private fun JsonPrimitive.booleanFlag(): Boolean = !isString && content == "true"

    private fun stateBool(track: JsonObject, key: String): Boolean {
        val state = track.objVal("state") ?: return false
        val value = state[key] as? JsonPrimitive ?: return false
        if (value is JsonNull) return false
        return value.booleanFlag()
    }

    /** Returns state with all four known flags (missing/invalid -> false) plus every unknown key preserved. */
    fun normalize(state: JsonObject?): JsonObject {
        val base = state ?: JsonObject(emptyMap())
        return buildJsonObject {
            for (key in STATE_KEYS) {
                val value = base[key] as? JsonPrimitive
                put(key, value != null && value !is JsonNull && value.booleanFlag())
            }
            for ((key, value) in base) {
                if (key !in STATE_KEYS) put(key, value)
            }
        }
    }

    /** Accepts null/JsonNull or a JsonObject; known flags must be booleans when present, unknown keys are allowed. */
    fun validateState(element: JsonElement?, path: String): List<String> {
        if (element == null || element is JsonNull) return emptyList()
        if (element !is JsonObject) return listOf("$path 必须为对象")
        val issues = ArrayList<String>()
        for (key in STATE_KEYS) {
            val value = element[key] ?: continue
            val primitive = value as? JsonPrimitive
            val isBoolean = value !is JsonNull && primitive != null && !primitive.isString &&
                (primitive.content == "true" || primitive.content == "false")
            if (!isBoolean) issues.add("$path.$key 必须为布尔值")
        }
        return issues
    }

    fun isLocked(track: JsonObject): Boolean = stateBool(track, "locked")
    fun isMuted(track: JsonObject): Boolean = stateBool(track, "muted")
    fun isSolo(track: JsonObject): Boolean = stateBool(track, "solo")
    fun isHidden(track: JsonObject): Boolean = stateBool(track, "hidden")

    /** All object entries in `sequence.tracks`, in document order. */
    fun tracksOf(sequence: JsonObject?): List<JsonObject> =
        sequence?.arrVal("tracks")?.mapNotNull { it as? JsonObject } ?: emptyList()

    fun hasTracksOfType(sequence: JsonObject?, type: String): Boolean =
        tracksOf(sequence).any { it.strVal("type") == type }

    fun hasVideoTracks(sequence: JsonObject?): Boolean = hasTracksOfType(sequence, "video")

    fun hasAudioTracks(sequence: JsonObject?): Boolean = hasTracksOfType(sequence, "audio")

    /** Tracks of [type] that are not hidden, ordered by track index (stable for equal indexes). */
    fun visibleTracks(sequence: JsonObject?, type: String): List<JsonObject> =
        tracksOf(sequence)
            .filter { it.strVal("type") == type && !isHidden(it) }
            .sortedBy { it.intVal("index") ?: 0 }

    fun firstVisibleVideoTrack(sequence: JsonObject?): JsonObject? = visibleTracks(sequence, "video").firstOrNull()

    /**
     * Audio tracks that should be heard: visible audio tracks, narrowed to solo tracks when any
     * visible audio track is solo, then excluding muted tracks. Ordered by track index.
     */
    fun audibleAudioTracks(sequence: JsonObject?): List<JsonObject> {
        val visibleAudio = tracksOf(sequence).filter { it.strVal("type") == "audio" && !isHidden(it) }
        val hasSolo = visibleAudio.any { isSolo(it) }
        return visibleAudio
            .filter { (!hasSolo || isSolo(it)) && !isMuted(it) }
            .sortedBy { it.intVal("index") ?: 0 }
    }
}
