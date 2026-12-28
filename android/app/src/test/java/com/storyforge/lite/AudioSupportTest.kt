package com.storyforge.lite

import com.storyforge.lite.data.ProjectRecord
import com.storyforge.lite.editing.AssetSyncInfo
import com.storyforge.lite.editing.AudioSupport
import com.storyforge.lite.editing.AudioSupport.EnvelopePoint
import com.storyforge.lite.editing.EditingDocuments
import com.storyforge.lite.editing.EditingException
import com.storyforge.lite.editing.WorkingTimeline
import com.storyforge.lite.editing.arrVal
import com.storyforge.lite.editing.doubleVal
import com.storyforge.lite.editing.intVal
import com.storyforge.lite.editing.objVal
import com.storyforge.lite.editing.strVal
import com.storyforge.lite.editing.withKey
import com.storyforge.lite.editing.withKeys
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import kotlin.math.abs

class AudioSupportTest {
    private val now = "2026-12-28T08:00:00.000Z"
    private val project = ProjectRecord("project_bbbbbbbbbbbb", "音频测试", "uploaded", "portrait", null, now, now)
    private val assetId = EditingDocuments.assetIdForMedia("media_vvvvvvvvvvvv")
    private val audioAssetId = EditingDocuments.assetIdForMedia("media_aaaaaaaaaaaa")
    private val videoInfo = AssetSyncInfo(
        mediaId = "media_vvvvvvvvvvvv",
        fileName = "demo.mp4",
        fileType = "video",
        fileSize = 1024,
        relativePath = "source/demo.mp4",
        sha256 = "abc",
        durationMs = 20000,
        analysisStatus = "ready",
        analysisRunId = "run_cccccccccccc",
    )
    private val audioInfo = AssetSyncInfo(
        mediaId = "media_aaaaaaaaaaaa",
        fileName = "music.ogg",
        fileType = "audio",
        fileSize = 2048,
        relativePath = "source/music.ogg",
        sha256 = "def",
        durationMs = 8000,
        analysisStatus = "missing",
        analysisRunId = null,
    )

    private fun initialDoc(): JsonObject =
        EditingDocuments.initialDocument(project, listOf(videoInfo, audioInfo), now, "test")

    private fun itemsOfTrack(doc: JsonObject, type: String): List<JsonObject> {
        val tracks = EditingDocuments.firstSequence(doc)?.arrVal("tracks") ?: JsonArray(emptyList())
        return tracks.mapNotNull { it as? JsonObject }
            .firstOrNull { it.strVal("type") == type }
            ?.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()
    }

    private fun expectError(code: String, block: () -> Unit) {
        try {
            block()
            fail("expected EditingException $code")
        } catch (error: EditingException) {
            assertEquals(code, error.code)
        }
    }

    private fun point(at: Int, gain: Double, easing: String? = null, extra: Pair<String, String>? = null): JsonObject =
        buildJsonObject {
            put("at_ms", at)
            put("gain_db", gain)
            if (easing != null) put("easing", easing)
            if (extra != null) put(extra.first, extra.second)
        }

    @Test
    fun fadeEnvelopeAndGainMatchPcFormulas() {
        val points = listOf(
            EnvelopePoint(0, -12.0, "ease_in_out"),
            EnvelopePoint(1000, 0.0, "linear"),
            EnvelopePoint(3000, -6.0, "ease_in"),
        )
        assertEquals(0.0, AudioSupport.fadeFactor(0.0, 4000, 1000, 500), 1e-9)
        assertEquals(0.5, AudioSupport.fadeFactor(500.0, 4000, 1000, 500), 1e-9)
        assertEquals(1.0, AudioSupport.fadeFactor(1000.0, 4000, 1000, 500), 1e-9)
        assertEquals(0.5, AudioSupport.fadeFactor(3750.0, 4000, 1000, 500), 1e-9)
        assertEquals(0.0, AudioSupport.fadeFactor(4000.0, 4000, 1000, 500), 1e-9)
        // ease_in_out(0.5)=0.5 -> dB midpoint between -12 and 0
        assertEquals(-6.0, AudioSupport.envelopeDbAt(points, 500.0), 1e-6)
        assertEquals(-12.0, AudioSupport.envelopeDbAt(points, -50.0), 1e-6)
        assertEquals(-6.0, AudioSupport.envelopeDbAt(points, 5000.0), 1e-6)
        assertEquals(0.0, AudioSupport.envelopeDbAt(points, 1000.0), 1e-6)
        // segment 1000->3000 uses left point easing "linear": midpoint -3 dB
        assertEquals(-3.0, AudioSupport.envelopeDbAt(points, 2000.0), 1e-6)
        assertEquals(0.2511886, AudioSupport.envelopeFactor(0.0, points), 1e-5)
        assertEquals(0.5011872, AudioSupport.envelopeFactor(500.0, points), 1e-5)
        assertEquals(0.125, AudioSupport.easeProgress(0.5, "ease_in"), 1e-9)
        assertEquals(0.875, AudioSupport.easeProgress(0.5, "ease_out"), 1e-9)
        assertEquals(0.5, AudioSupport.easeProgress(0.5, "ease_in_out"), 1e-9)
        assertEquals(1.0, AudioSupport.audioGainFactorAt(1000.0, 4000, 1000, 500, points), 1e-6)
        // 3750ms: fade 0.5 × envelope -6dB (0.5011872) = 0.2505936
        assertEquals(0.2505936, AudioSupport.audioGainFactorAt(3750.0, 4000, 1000, 500, points), 1e-5)
        assertEquals(1.0, AudioSupport.gainDbToFactor(6.0), 1e-9)
        assertEquals(0.5011872, AudioSupport.gainDbToFactor(-6.0), 1e-5)
        assertEquals(0.0, AudioSupport.gainDbToFactor(-1000.0), 1e-9)
    }

    @Test
    fun audioGainEffectFactorUsesFirstEnabledAndClampsPositive() {
        val item = buildJsonObject {
            put("effects", JsonArray(listOf(
                buildJsonObject {
                    put("id", "fx_000000000001"); put("type", "audio_gain"); put("enabled", false)
                    put("params", buildJsonObject { put("gain_db", buildJsonObject { put("mode", "static"); put("value", -20.0) }) })
                },
                buildJsonObject {
                    put("id", "fx_000000000002"); put("type", "audio_gain"); put("enabled", true)
                    put("params", buildJsonObject { put("gain_db", buildJsonObject { put("mode", "static"); put("value", 8.0) }) })
                },
            )))
        }
        assertEquals(8.0, AudioSupport.audioGainDb(item), 1e-9)
        assertEquals(1.0, AudioSupport.audioGainFactor(item), 1e-9)
        val negative = item.withKey("effects", JsonArray(listOf(
            buildJsonObject {
                put("id", "fx_000000000002"); put("type", "audio_gain"); put("enabled", true)
                put("params", buildJsonObject { put("gain_db", buildJsonObject { put("mode", "static"); put("value", -6.0) }) })
            },
        )))
        assertEquals(0.5011872, AudioSupport.audioGainFactor(negative), 1e-5)
        assertEquals(1.0, AudioSupport.audioGainFactor(JsonObject(emptyMap())), 1e-9)
    }

    @Test
    fun validationEnforcesPcEnvelopeAndTrackRules() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val audio = timeline.addClip(audioAssetId, sourceInMs = 0, sourceOutMs = 4000, timelineStartMs = 0, createdBy = "user")
        val video = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 4000, timelineStartMs = 0, createdBy = "user")
        val audioId = audio.strVal("id")!!
        val videoId = video.strVal("id")!!
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        fun patchAudio(item: JsonObject): JsonObject {
            val seq = EditingDocuments.firstSequence(timeline.doc)!!
            val tracks = seq.arrVal("tracks")!!.map { trackEl ->
                val track = trackEl as JsonObject
                if (track.strVal("type") != "audio") track
                else track.withKey("items", JsonArray(track.arrVal("items")!!.map { el ->
                    val obj = el as JsonObject
                    if (obj.strVal("id") == audioId) item else obj
                }))
            }
            return timeline.doc.withKey(
                "sequences",
                JsonArray(timeline.doc.arrVal("sequences")!!.mapIndexed { index, el ->
                    if (index == 0) seq.withKey("tracks", JsonArray(tracks)) else el
                }),
            )
        }

        fun validateWith(item: JsonObject): List<String> = EditingDocuments.validate(patchAudio(item))
        val base = itemsOfTrack(timeline.doc, "audio").first { it.strVal("id") == audioId }

        // valid: missing easing defaults linear, unknown point field preserved
        val valid = base.withKeys(mapOf(
            "fade_in_ms" to JsonPrimitive(500),
            "fade_out_ms" to JsonPrimitive(300),
            "audio_envelope" to JsonArray(listOf(
                point(0, -12.0, null, "tag" to "keep"),
                point(2000, 0.0, "ease_in"),
                point(4000, -6.0, "ease_out"),
            )),
        ))
        assertTrue(validateWith(valid).joinToString("；"), validateWith(valid).isEmpty())
        assertTrue(validateWith(base.withKeys(mapOf("fade_in_ms" to JsonPrimitive(2500), "fade_out_ms" to JsonPrimitive(2000)))).isNotEmpty())

        val badEnvelopes = listOf<JsonArray>(
            JsonArray(listOf(point(0, 0.0))),
            JsonArray((0..64).map { point(it * 50, 0.0) }),
            JsonArray(listOf(point(0, 0.0), point(0, -3.0))),
            JsonArray(listOf(point(100, 0.0), point(50, -3.0))),
            JsonArray(listOf(point(0, 0.0), point(4001, -3.0))),
            JsonArray(listOf(point(0, 1.0), point(100, -3.0))),
            JsonArray(listOf(point(0, -61.0), point(100, -3.0))),
            JsonArray(listOf(point(0, 0.0, "bounce"), point(100, -3.0))),
            JsonArray(listOf(point(0, 0.0), point(100, -3.0)).map { it.withKey("at_ms", JsonPrimitive("100")) }),
            JsonArray(listOf(JsonPrimitive(1), point(100, -3.0))),
        )
        for (env in badEnvelopes) {
            val issues = validateWith(base.withKey("audio_envelope", env))
            assertTrue("expected issue for $env", issues.isNotEmpty())
        }
        assertTrue(validateWith(base.withKey("audio_envelope", JsonPrimitive("bad"))).isNotEmpty())
        // audio-only controls on a video clip are rejected
        val seq = EditingDocuments.firstSequence(timeline.doc)!!
        val videoTracks = seq.arrVal("tracks")!!.map { trackEl ->
            val track = trackEl as JsonObject
            if (track.strVal("type") != "video") track
            else track.withKey("items", JsonArray(track.arrVal("items")!!.map { el ->
                val obj = el as JsonObject
                if (obj.strVal("id") == videoId) obj.withIntField("fade_in_ms", 100) else obj
            }))
        }
        val badVideoDoc = timeline.doc.withKey("sequences", JsonArray(timeline.doc.arrVal("sequences")!!.mapIndexed { i, el ->
            if (i == 0) seq.withKey("tracks", JsonArray(videoTracks)) else el
        }))
        assertTrue(EditingDocuments.validate(badVideoDoc).any { it.contains("只能用于音频轨") })
    }

    private fun JsonObject.withIntField(key: String, value: Int): JsonObject = withKey(key, JsonPrimitive(value))

    @Test
    fun timelineUpdateAudioControlsAtomicAndPreservesUnknownFields() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val clip = timeline.addClip(audioAssetId, sourceInMs = 0, sourceOutMs = 4000, timelineStartMs = 0, createdBy = "user")
        val id = clip.strVal("id")!!
        val envelope = JsonArray(listOf(
            point(0, -12.0, "ease_in", "tag" to "keep"),
            point(2000, 0.0, "linear"),
            point(4000, -10.0, "ease_out"),
        ))
        val updated = timeline.setAudio(
            itemId = id,
            volume = 1.0,
            muted = false,
            fadeInMs = 500,
            fadeOutMs = 600,
            envelope = envelope,
            hasEnvelope = true,
            audioGainDb = -6.0,
            hasAudioGain = true,
        )
        assertEquals(500, updated.intVal("fade_in_ms"))
        assertEquals(600, updated.intVal("fade_out_ms"))
        val storedEnv = updated.arrVal("audio_envelope")!!
        assertEquals(3, storedEnv.size)
        assertEquals("keep", (storedEnv[0] as JsonObject).strVal("tag"))
        assertEquals(-6.0, AudioSupport.audioGainDb(updated), 1e-9)
        val gainEffect = updated.arrVal("effects")!!.mapNotNull { it as? JsonObject }.first { it.strVal("type") == "audio_gain" }
        assertTrue(gainEffect.strVal("id")!!.matches(Regex("^fx_[a-f0-9]{12}$")))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        val projection = EditingDocuments.projection(timeline.doc, null, false)
        val projClip = ((projection.objVal("sequence")?.arrVal("tracks") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }
            .first { it.strVal("type") == "audio" }
            .arrVal("items")!![0] as JsonObject)
        assertEquals(3, projClip.arrVal("audio_envelope")!!.size)
        assertEquals(-6.0, projClip.doubleVal("audio_gain_db")!!, 1e-9)

        val beforeInvalid = timeline.doc
        expectError("EDITING_VALIDATION_FAILED") {
            timeline.setAudio(
                itemId = id,
                envelope = JsonArray(listOf(point(0, 0.0), point(5000, -3.0))),
                hasEnvelope = true,
            )
        }
        assertEquals(beforeInvalid, timeline.doc)

        val clearedGain = timeline.setAudio(itemId = id, audioGainDb = null, hasAudioGain = true)
        assertTrue(clearedGain.arrVal("effects")!!.isEmpty())
        assertEquals(0.0, AudioSupport.audioGainDb(clearedGain), 1e-9)

        // update_item path (Agent) forwards fade/envelope and rejects non-audio
        val patched = timeline.updateItem(id, buildJsonObject {
            put("fade_in_ms", 200)
            put("audio_envelope", JsonArray(listOf(point(0, -3.0), point(4000, -3.0))))
        })
        assertEquals(200, patched.intVal("fade_in_ms"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        val video = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 2000, createdBy = "user")
        expectError("EDITING_VALIDATION_FAILED") {
            timeline.updateItem(video.strVal("id")!!, buildJsonObject { put("fade_in_ms", 100) })
        }
        expectError("EDITING_VALIDATION_FAILED") {
            timeline.setAudio(video.strVal("id")!!, envelope = JsonArray(listOf(point(0, 0.0), point(2000, 0.0))), hasEnvelope = true)
        }
    }

    @Test
    fun splitAndTrimSliceAudioControlsLikePc() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val clip = timeline.addClip(audioAssetId, sourceInMs = 0, sourceOutMs = 4000, timelineStartMs = 0, createdBy = "user")
        val id = clip.strVal("id")!!
        val env = JsonArray(listOf(
            point(0, -12.0, "ease_in_out"),
            point(1000, 0.0, "linear"),
            point(3000, -6.0, "ease_out"),
            point(4000, 0.0, "linear"),
        ))
        timeline.setAudio(
            itemId = id,
            volume = 1.0,
            muted = false,
            fadeInMs = 800,
            fadeOutMs = 600,
            envelope = env,
            hasEnvelope = true,
            audioGainDb = -6.0,
            hasAudioGain = true,
        )
        timeline.splitItem(id, 2000)
        val items = itemsOfTrack(timeline.doc, "audio").sortedBy { it.intVal("timeline_start_ms") }
        assertEquals(2, items.size)
        val left = items[0]
        val right = items[1]
        assertEquals(800, left.intVal("fade_in_ms"))
        assertEquals(0, left.intVal("fade_out_ms"))
        assertEquals(0, right.intVal("fade_in_ms"))
        assertEquals(600, right.intVal("fade_out_ms"))
        val leftEnv = left.arrVal("audio_envelope")!!.map { it as JsonObject }
        val rightEnv = right.arrVal("audio_envelope")!!.map { it as JsonObject }
        assertEquals(3, leftEnv.size)
        assertEquals(0, leftEnv[0].intVal("at_ms"))
        assertEquals(1000, leftEnv[1].intVal("at_ms"))
        assertEquals(2000, leftEnv[2].intVal("at_ms"))
        // segment 1000->3000 uses left point easing "linear" at local 2000 -> -3 dB
        assertEquals(-3.0, leftEnv[2].doubleVal("gain_db")!!, 1e-6)
        assertEquals(3, rightEnv.size)
        assertEquals(0, rightEnv[0].intVal("at_ms"))
        assertEquals(-3.0, rightEnv[0].doubleVal("gain_db")!!, 1e-6)
        assertEquals(1000, rightEnv[1].intVal("at_ms"))
        assertEquals(-6.0, rightEnv[1].doubleVal("gain_db")!!, 1e-6)
        assertEquals(2000, rightEnv[2].intVal("at_ms"))
        assertEquals(0.0, rightEnv[2].doubleVal("gain_db")!!, 1e-6)
        val leftFx = left.arrVal("effects")!!.mapNotNull { it as? JsonObject }.first { it.strVal("type") == "audio_gain" }
        val rightFx = right.arrVal("effects")!!.mapNotNull { it as? JsonObject }.first { it.strVal("type") == "audio_gain" }
        assertTrue(leftFx.strVal("id") != rightFx.strVal("id"))
        assertEquals(-6.0, AudioSupport.audioGainDb(right), 1e-9)
        assertTrue(EditingDocuments.validate(timeline.doc).joinToString("；"), EditingDocuments.validate(timeline.doc).isEmpty())

        val trimTimeline = WorkingTimeline(project.id, initialDoc())
        val trimClip = trimTimeline.addClip(audioAssetId, sourceInMs = 0, sourceOutMs = 4000, timelineStartMs = 0, createdBy = "user")
        val trimId = trimClip.strVal("id")!!
        trimTimeline.setAudio(itemId = trimId, volume = 1.0, muted = false, fadeInMs = 800, fadeOutMs = 600, envelope = env, hasEnvelope = true)
        trimTimeline.trimClip(trimId, sourceOutMs = 2000)
        var trimmed = itemsOfTrack(trimTimeline.doc, "audio").first()
        assertEquals(800, trimmed.intVal("fade_in_ms"))
        assertEquals(600, trimmed.intVal("fade_out_ms"))
        val trimmedEnv = trimmed.arrVal("audio_envelope")!!.map { it as JsonObject }
        assertEquals(3, trimmedEnv.size)
        assertEquals(2000, trimmedEnv.last().intVal("at_ms"))
        assertEquals(-3.0, trimmedEnv.last().doubleVal("gain_db")!!, 1e-6)
        assertTrue(EditingDocuments.validate(trimTimeline.doc).joinToString("；"), EditingDocuments.validate(trimTimeline.doc).isEmpty())
        trimTimeline.trimClip(trimId, sourceOutMs = 300)
        trimmed = itemsOfTrack(trimTimeline.doc, "audio").first()
        assertEquals(300, trimmed.intVal("fade_in_ms"))
        assertEquals(0, trimmed.intVal("fade_out_ms"))
        val shortEnv = trimmed.arrVal("audio_envelope")!!.map { it as JsonObject }
        assertEquals(2, shortEnv.size)
        assertEquals(300, shortEnv.last().intVal("at_ms"))
        // 0->1000 segment uses left ease_in_out: t=0.3 -> 4*0.3^3=0.108; -12 + 12*0.108 = -10.704
        assertEquals(-10.704, shortEnv.last().doubleVal("gain_db")!!, 1e-5)
        assertTrue(EditingDocuments.validate(trimTimeline.doc).joinToString("；"), EditingDocuments.validate(trimTimeline.doc).isEmpty())
    }

    @Test
    fun setAudioLegacyMirrorAndCustomEnvelopeOffset() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val clip = timeline.addClip(audioAssetId, sourceInMs = 0, sourceOutMs = 4000, timelineStartMs = 0, createdBy = "user")
        val id = clip.strVal("id")!!
        timeline.setAudio(id, volume = 0.5)
        var item = itemsOfTrack(timeline.doc, "audio").first()
        var env = item.arrVal("audio_envelope")!!.map { it as JsonObject }
        assertEquals(2, env.size)
        assertTrue(abs(env[0].doubleVal("gain_db")!! - (-6.0206)) < 0.05)
        timeline.setAudio(id, muted = true)
        item = itemsOfTrack(timeline.doc, "audio").first()
        assertEquals(-60.0, (item.arrVal("audio_envelope")!![0] as JsonObject).doubleVal("gain_db")!!, 1e-6)
        timeline.setAudio(id, muted = false)
        item = itemsOfTrack(timeline.doc, "audio").first()
        assertTrue(abs((item.arrVal("audio_envelope")!![0] as JsonObject).doubleVal("gain_db")!! - (-6.0206)) < 0.05)

        timeline.setAudio(
            itemId = id,
            volume = 1.0,
            muted = false,
            envelope = JsonArray(listOf(point(0, -12.0, "linear"), point(2000, 0.0, "linear"), point(4000, -6.0, "linear"))),
            hasEnvelope = true,
        )
        timeline.setAudio(id, volume = 0.5)
        item = itemsOfTrack(timeline.doc, "audio").first()
        env = item.arrVal("audio_envelope")!!.map { it as JsonObject }
        assertEquals(3, env.size)
        assertTrue(abs(env[0].doubleVal("gain_db")!! - (-18.0206)) < 0.05)
        assertTrue(abs(env[2].doubleVal("gain_db")!! - (-12.0206)) < 0.05)
        timeline.setAudio(id, muted = true)
        item = itemsOfTrack(timeline.doc, "audio").first()
        env = item.arrVal("audio_envelope")!!.map { it as JsonObject }
        assertEquals(3, env.size)
        assertTrue(abs(env[0].doubleVal("gain_db")!! - (-18.0206)) < 0.05)
        timeline.setAudio(id, muted = false)
        item = itemsOfTrack(timeline.doc, "audio").first()
        assertTrue(abs(((item.arrVal("audio_envelope")!![0]) as JsonObject).doubleVal("gain_db")!! - (-18.0206)) < 0.05)
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        // P9 clear envelope resets to constant based on audio volume (for PC parity)
        val cleared = timeline.setAudio(itemId = id, envelope = JsonNull, hasEnvelope = true)
        val clearedEnv = cleared.arrVal("audio_envelope")!!.map { it as JsonObject }
        assertEquals(2, clearedEnv.size)
        assertTrue(abs(clearedEnv[0].doubleVal("gain_db")!! - (-6.0206)) < 0.05)
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
    }

    @Test
    fun constantCustomEnvelopePreservesExtras() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val clip = timeline.addClip(audioAssetId, sourceInMs = 0, sourceOutMs = 4000, timelineStartMs = 0, createdBy = "user")
        val id = clip.strVal("id")!!
        val updated = timeline.setAudio(
            itemId = id,
            volume = 1.0,
            muted = false,
            envelope = JsonArray(listOf(
                point(0, 0.0, "linear", extra = "custom_point" to "keep"),
                point(4000, 0.0, "linear"),
            )),
            hasEnvelope = true,
        )
        val stored = updated.arrVal("audio_envelope")!!.map { it as JsonObject }
        assertEquals("keep", stored[0].strVal("custom_point"))
        val projection = EditingDocuments.projection(timeline.doc, null, false)
        val projClip = ((projection.objVal("sequence")?.arrVal("tracks") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }
            .first { it.strVal("type") == "audio" }
            .arrVal("items")!![0] as JsonObject)
        val projPoints = projClip.arrVal("audio_envelope")!!.map { it as JsonObject }
        assertEquals("keep", projPoints[0].strVal("custom_point"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
    }
}
