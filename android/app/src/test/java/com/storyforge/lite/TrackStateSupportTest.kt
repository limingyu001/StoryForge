package com.storyforge.lite

import com.storyforge.lite.editing.TrackStateSupport
import com.storyforge.lite.editing.boolVal
import com.storyforge.lite.editing.strVal
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class TrackStateSupportTest {
    private fun track(
        id: String,
        type: String,
        index: Int,
        state: JsonObject? = null,
        withState: Boolean = true,
    ): JsonObject = buildJsonObject {
        put("id", id)
        put("type", type)
        put("index", index)
        if (withState) {
            put("state", state ?: buildJsonObject { })
        }
        put("items", JsonArray(emptyList()))
    }

    @Test
    fun normalizeDefaultsMissingFlagsToFalse() {
        val normalized = TrackStateSupport.normalize(null)
        assertEquals(
            JsonObject(
                mapOf(
                    "locked" to JsonPrimitive(false),
                    "muted" to JsonPrimitive(false),
                    "solo" to JsonPrimitive(false),
                    "hidden" to JsonPrimitive(false),
                ),
            ),
            normalized,
        )
        assertEquals(4, normalized.size)
    }

    @Test
    fun normalizePreservesUnknownFieldsAndKeepsValidFlags() {
        val nested = buildJsonObject { put("nested", 1) }
        val state = buildJsonObject {
            put("locked", true)
            put("custom_flag", "keep")
            put("extension", nested)
        }
        val normalized = TrackStateSupport.normalize(state)
        assertEquals(true, normalized.boolVal("locked"))
        assertEquals(false, normalized.boolVal("muted"))
        assertEquals(false, normalized.boolVal("solo"))
        assertEquals(false, normalized.boolVal("hidden"))
        assertEquals(JsonPrimitive("keep"), normalized["custom_flag"])
        assertEquals(nested, normalized["extension"])
        assertEquals(6, normalized.size)
        // Input is untouched.
        assertEquals(3, state.size)
        assertFalse(state.containsKey("muted"))
    }

    @Test
    fun normalizeTreatsInvalidKnownValuesAsFalse() {
        val state = buildJsonObject {
            put("locked", "true")
            put("muted", 1)
            put("solo", JsonNull)
            put("hidden", JsonArray(emptyList()))
            put("extra", true)
        }
        val normalized = TrackStateSupport.normalize(state)
        assertEquals(JsonPrimitive(false), normalized["locked"])
        assertEquals(JsonPrimitive(false), normalized["muted"])
        assertEquals(JsonPrimitive(false), normalized["solo"])
        assertEquals(JsonPrimitive(false), normalized["hidden"])
        assertEquals(JsonPrimitive(true), normalized["extra"])
    }

    @Test
    fun validateStateAcceptsMissingNullAndValidObjects() {
        assertTrue(TrackStateSupport.validateState(null, "tracks[0].state").isEmpty())
        assertTrue(TrackStateSupport.validateState(JsonNull, "tracks[0].state").isEmpty())
        val valid = buildJsonObject {
            put("locked", true)
            put("muted", false)
            put("vendor_extension", buildJsonObject { put("x", 1) })
        }
        assertTrue(TrackStateSupport.validateState(valid, "tracks[0].state").isEmpty())
    }

    @Test
    fun validateStateRejectsNonObjectValues() {
        assertEquals(
            listOf("tracks[0].state 必须为对象"),
            TrackStateSupport.validateState(JsonPrimitive("oops"), "tracks[0].state"),
        )
        assertEquals(
            listOf("tracks[0].state 必须为对象"),
            TrackStateSupport.validateState(JsonArray(emptyList()), "tracks[0].state"),
        )
    }

    @Test
    fun validateStateRejectsNonBooleanKnownFlagsButAllowsUnknownKeys() {
        val bad = buildJsonObject {
            put("locked", "true")
            put("muted", 1)
            put("solo", JsonNull)
            put("hidden", buildJsonObject { })
            put("unknown_key", "anything")
        }
        assertEquals(
            listOf(
                "tracks[0].state.locked 必须为布尔值",
                "tracks[0].state.muted 必须为布尔值",
                "tracks[0].state.solo 必须为布尔值",
                "tracks[0].state.hidden 必须为布尔值",
            ),
            TrackStateSupport.validateState(bad, "tracks[0].state"),
        )
    }

    @Test
    fun flagReadersReadBooleanStateAndDefaultToFalse() {
        val full = buildJsonObject {
            put(
                "state",
                buildJsonObject {
                    put("locked", true)
                    put("muted", true)
                    put("solo", true)
                    put("hidden", true)
                },
            )
        }
        assertTrue(TrackStateSupport.isLocked(full))
        assertTrue(TrackStateSupport.isMuted(full))
        assertTrue(TrackStateSupport.isSolo(full))
        assertTrue(TrackStateSupport.isHidden(full))

        val bare = buildJsonObject { put("id", "v1") }
        assertFalse(TrackStateSupport.isLocked(bare))
        assertFalse(TrackStateSupport.isMuted(bare))
        assertFalse(TrackStateSupport.isSolo(bare))
        assertFalse(TrackStateSupport.isHidden(bare))

        val wrongTypes = buildJsonObject {
            put(
                "state",
                buildJsonObject {
                    put("locked", "true")
                    put("muted", 1)
                    put("solo", JsonNull)
                    put("hidden", JsonArray(emptyList()))
                },
            )
        }
        assertFalse(TrackStateSupport.isLocked(wrongTypes))
        assertFalse(TrackStateSupport.isMuted(wrongTypes))
        assertFalse(TrackStateSupport.isSolo(wrongTypes))
        assertFalse(TrackStateSupport.isHidden(wrongTypes))

        val nonObjectState = buildJsonObject { put("state", "hidden") }
        assertFalse(TrackStateSupport.isHidden(nonObjectState))
    }

    @Test
    fun visibleTracksFiltersHiddenAndSortsByIndexStably() {
        val hiddenState = buildJsonObject { put("hidden", true) }
        val sequence = buildJsonObject {
            put(
                "tracks",
                JsonArray(
                    listOf(
                        track("v2", "video", 2),
                        track("v1", "video", 1),
                        track("v0_hidden", "video", 0, hiddenState),
                        track("a0", "audio", 0),
                        track("v1b", "video", 1),
                        track("v3_no_state", "video", 3, withState = false),
                    ),
                ),
            )
        }
        val visible = TrackStateSupport.visibleTracks(sequence, "video")
        assertEquals(listOf("v1", "v1b", "v2", "v3_no_state"), visible.map { it.strVal("id") })
        assertTrue(TrackStateSupport.visibleTracks(sequence, "subtitle").isEmpty())
        assertTrue(TrackStateSupport.visibleTracks(null, "video").isEmpty())
    }

    @Test
    fun audibleAudioTracksDropsMutedAndHiddenWhenNoSolo() {
        val sequence = buildJsonObject {
            put(
                "tracks",
                JsonArray(
                    listOf(
                        track("a2", "audio", 2),
                        track("a0", "audio", 0),
                        track("a1_muted", "audio", 1, buildJsonObject { put("muted", true) }),
                        track("a3_hidden", "audio", 3, buildJsonObject { put("hidden", true) }),
                        track("v0_muted", "video", 0, buildJsonObject { put("muted", true) }),
                        track("a4", "audio", 4),
                    ),
                ),
            )
        }
        val audible = TrackStateSupport.audibleAudioTracks(sequence)
        assertEquals(listOf("a0", "a2", "a4"), audible.map { it.strVal("id") })
    }

    @Test
    fun audibleAudioTracksKeepsOnlySoloTracksWhenAnySoloIsActive() {
        val sequence = buildJsonObject {
            put(
                "tracks",
                JsonArray(
                    listOf(
                        track("n0", "audio", 0),
                        track("s1", "audio", 1, buildJsonObject { put("solo", true) }),
                        track("s2_muted", "audio", 2, buildJsonObject { put("solo", true); put("muted", true) }),
                        track("s3", "audio", 3, buildJsonObject { put("solo", true) }),
                        track("s4_hidden", "audio", 4, buildJsonObject { put("solo", true); put("hidden", true) }),
                        track("v_solo", "video", 0, buildJsonObject { put("solo", true) }),
                    ),
                ),
            )
        }
        val audible = TrackStateSupport.audibleAudioTracks(sequence)
        assertEquals(listOf("s1", "s3"), audible.map { it.strVal("id") })
    }

    @Test
    fun audibleAudioTracksIgnoresHiddenSoloAndMutedSolo() {
        val hiddenSolo = buildJsonObject { put("solo", true); put("hidden", true) }
        val sequence = buildJsonObject {
            put(
                "tracks",
                JsonArray(
                    listOf(
                        track("n0", "audio", 0),
                        track("hs1", "audio", 1, hiddenSolo),
                    ),
                ),
            )
        }
        assertEquals(listOf("n0"), TrackStateSupport.audibleAudioTracks(sequence).map { it.strVal("id") })

        val mutedSoloOnly = buildJsonObject {
            put(
                "tracks",
                JsonArray(
                    listOf(
                        track("n0", "audio", 0),
                        track("sm1", "audio", 1, buildJsonObject { put("solo", true); put("muted", true) }),
                    ),
                ),
            )
        }
        assertTrue(TrackStateSupport.audibleAudioTracks(mutedSoloOnly).isEmpty())
    }

    @Test
    fun audibleAudioTracksHandlesEmptySequenceAndTrackHelpers() {
        assertTrue(TrackStateSupport.audibleAudioTracks(null).isEmpty())
        val noTracks = buildJsonObject { put("tracks", JsonArray(emptyList())) }
        assertTrue(TrackStateSupport.audibleAudioTracks(noTracks).isEmpty())
        assertFalse(TrackStateSupport.hasAudioTracks(noTracks))
        assertFalse(TrackStateSupport.hasVideoTracks(noTracks))

        val sequence = buildJsonObject {
            put(
                "tracks",
                JsonArray(
                    listOf(
                        track("v0_hidden", "video", 0, buildJsonObject { put("hidden", true) }),
                        track("v1", "video", 1),
                        track("a0", "audio", 2),
                    ),
                ),
            )
        }
        assertTrue(TrackStateSupport.hasVideoTracks(sequence))
        assertTrue(TrackStateSupport.hasAudioTracks(sequence))
        assertEquals("v1", TrackStateSupport.firstVisibleVideoTrack(sequence)?.strVal("id"))

        val onlyHiddenVideo = buildJsonObject {
            put(
                "tracks",
                JsonArray(listOf(track("v0_hidden", "video", 0, buildJsonObject { put("hidden", true) }))),
            )
        }
        assertNull(TrackStateSupport.firstVisibleVideoTrack(onlyHiddenVideo))
    }
}
