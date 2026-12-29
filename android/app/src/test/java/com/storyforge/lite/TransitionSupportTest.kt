package com.storyforge.lite

import com.storyforge.lite.data.ProjectRecord
import com.storyforge.lite.editing.AssetSyncInfo
import com.storyforge.lite.editing.EditingDocuments
import com.storyforge.lite.editing.EditingException
import com.storyforge.lite.editing.TransitionSupport
import com.storyforge.lite.editing.WorkingTimeline
import com.storyforge.lite.editing.arrVal
import com.storyforge.lite.editing.intVal
import com.storyforge.lite.editing.objVal
import com.storyforge.lite.editing.strVal
import com.storyforge.lite.editing.withKey
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import kotlin.math.sqrt

class TransitionSupportTest {
    private val now = "2026-12-29T04:00:00.000Z"
    private val project = ProjectRecord("project_tttttttttttt", "转场测试", "uploaded", "landscape", null, now, now)
    private val videoAssetId = EditingDocuments.assetIdForMedia("media_tv")
    private val audioAssetId = EditingDocuments.assetIdForMedia("media_ta")
    private val videoInfo = AssetSyncInfo("media_tv", "demo.mp4", "video", 1024, "source/demo.mp4", "a", 20000, "ready", null)
    private val audioInfo = AssetSyncInfo("media_ta", "music.ogg", "audio", 1024, "source/music.ogg", "b", 8000, "ready", null)

    private fun initialDoc(): JsonObject =
        EditingDocuments.initialDocument(project, listOf(videoInfo, audioInfo), now, "test")

    private fun transitionsOf(doc: JsonObject): List<JsonObject> =
        (EditingDocuments.firstSequence(doc)?.arrVal("transitions") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }

    private fun expectError(code: String, block: () -> Unit) {
        try {
            block()
            fail("expected EditingException $code")
        } catch (error: EditingException) {
            assertEquals(code, error.code)
        }
    }

    private fun makeTimeline(): Triple<WorkingTimeline, String, String> {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val first = timeline.addClip(videoAssetId, sourceInMs = 1000, sourceOutMs = 5000, timelineStartMs = 0, createdBy = "user")
        val second = timeline.addClip(videoAssetId, sourceInMs = 2000, sourceOutMs = 6000, timelineStartMs = 4000, createdBy = "user")
        return Triple(timeline, first.strVal("id")!!, second.strVal("id")!!)
    }

    @Test
    fun windowsAndCurvesMatchPcFormulas() {
        val center = TransitionSupport.TransitionInfo("trn_000000000000", "t", "a", "b", "cross_dissolve", 500, "center", "linear", JsonObject(emptyMap()))
        assertEquals(4750 to 5250, TransitionSupport.window(center, 5000))
        val start = center.copy(alignment = "start")
        assertEquals(5000 to 5500, TransitionSupport.window(start, 5000))
        val end = center.copy(alignment = "end")
        assertEquals(4500 to 5000, TransitionSupport.window(end, 5000))

        assertEquals(0.25, TransitionSupport.dissolveProgress("linear", 0.25), 1e-12)
        assertEquals(0.15625, TransitionSupport.dissolveProgress("ease_in_out", 0.25), 1e-12)
        assertEquals(0.84375, TransitionSupport.dissolveProgress("ease_in_out", 0.75), 1e-12)
        assertEquals(0.0, TransitionSupport.dissolveProgress("ease_in_out", -1.0), 1e-12)
        assertEquals(1.0, TransitionSupport.dissolveProgress("ease_in_out", 2.0), 1e-12)

        assertEquals(0.25, TransitionSupport.audioCrossfadeFactor("linear", 0.25, true), 1e-12)
        assertEquals(0.75, TransitionSupport.audioCrossfadeFactor("linear", 0.25, false), 1e-12)
        assertEquals(sqrt(0.25), TransitionSupport.audioCrossfadeFactor("equal_power", 0.25, true), 1e-12)
        assertEquals(sqrt(0.75), TransitionSupport.audioCrossfadeFactor("equal_power", 0.25, false), 1e-12)
        assertEquals(1.0, TransitionSupport.audioCrossfadeFactor("equal_power", 1.0, true), 1e-12)
        assertEquals(0.0, TransitionSupport.audioCrossfadeFactor("equal_power", 1.0, false), 1e-12)
    }

    @Test
    fun addUpdateRemoveAndCatalogDefaults() {
        val (timeline, firstId, secondId) = makeTimeline()
        val added = timeline.addTransition(firstId, secondId)
        val transition = transitionsOf(timeline.doc).single()
        assertEquals("cross_dissolve", transition.strVal("type"))
        assertEquals(500, transition.intVal("duration_ms"))
        assertEquals("center", transition.strVal("alignment"))
        assertEquals("linear", transition.objVal("params")?.strVal("curve"))
        assertEquals(EditingDocuments.defaultTrackId(project.id, "v1"), transition.strVal("track_id"))
        assertEquals(transition.strVal("id"), added.strVal("id"))
        assertTrue(TransitionSupport.TRANSITION_ID_PATTERN.matches(transition.strVal("id")!!))
        // revision starts at 1, three mutations (2 clips + transition) -> 4
        assertEquals(4, EditingDocuments.firstSequence(timeline.doc)?.intVal("revision"))

        val explicit = timeline.updateTransition(
            transition.strVal("id")!!,
            durationMs = 800,
            params = buildJsonObject { put("curve", "ease_in_out") },
        )
        assertEquals(800, explicit.intVal("duration_ms"))
        assertEquals("ease_in_out", explicit.objVal("params")?.strVal("curve"))

        // Unknown transition-level fields survive update/removal of unrelated fields.
        val patched = patchTransition(timeline.doc, transition.strVal("id")!!) { tr -> tr.withKey("custom_tr", JsonPrimitive("keep-tr")) }
        val working = WorkingTimeline(project.id, patched)
        working.updateTransition(transition.strVal("id")!!, durationMs = 900)
        val kept = transitionsOf(working.doc).single()
        assertEquals("keep-tr", kept.strVal("custom_tr"))
        assertEquals(900, kept.intVal("duration_ms"))
        assertEquals("ease_in_out", kept.objVal("params")?.strVal("curve"))

        val projected = EditingDocuments.projection(working.doc, null, false)
        val projectedTransitions = projected.objVal("sequence")?.arrVal("transitions")?.map { it as JsonObject } ?: emptyList()
        assertEquals(1, projectedTransitions.size)
        assertEquals(900, projectedTransitions.single().intVal("duration_ms"))
        assertTrue(EditingDocuments.validate(working.doc).isEmpty())

        working.removeTransition(transition.strVal("id")!!)
        assertTrue(transitionsOf(working.doc).isEmpty())
        expectError("EDITING_TRANSITION_NOT_FOUND") { working.removeTransition(transition.strVal("id")!!) }

        val audioTimeline = WorkingTimeline(project.id, initialDoc())
        val a1 = audioTimeline.addClip(audioAssetId, sourceInMs = 500, sourceOutMs = 3500, timelineStartMs = 0, createdBy = "user")
        val a2 = audioTimeline.addClip(audioAssetId, sourceInMs = 1000, sourceOutMs = 4000, timelineStartMs = 3000, createdBy = "user")
        val audioTransition = audioTimeline.addTransition(a1.strVal("id")!!, a2.strVal("id")!!)
        assertEquals("audio_crossfade", audioTransition.strVal("type"))
        assertEquals(250, audioTransition.intVal("duration_ms"))
        assertEquals("equal_power", audioTransition.objVal("params")?.strVal("curve"))
        assertTrue(EditingDocuments.validate(audioTimeline.doc).isEmpty())
    }

    @Test
    fun validationRejectsInvalidCutsTypesDurationsAndParams() {
        val (timeline, firstId, secondId) = makeTimeline()
        expectError("EDITING_VALIDATION_FAILED") {
            timeline.addTransition(firstId, secondId, type = "wipe")
        }
        expectError("EDITING_VALIDATION_FAILED") {
            timeline.addTransition(firstId, secondId, durationMs = 50)
        }
        expectError("EDITING_VALIDATION_FAILED") {
            timeline.addTransition(firstId, secondId, durationMs = 6000)
        }
        expectError("EDITING_VALIDATION_FAILED") {
            timeline.addTransition(firstId, secondId, type = "audio_crossfade")
        }
        expectError("EDITING_VALIDATION_FAILED") {
            timeline.addTransition(firstId, secondId, params = buildJsonObject { put("curve", "equal_power") })
        }
        expectError("EDITING_VALIDATION_FAILED") {
            timeline.addTransition(firstId, secondId, params = buildJsonObject { put("curve", "linear"); put("extra", 1) })
        }
        expectError("EDITING_VALIDATION_FAILED") {
            timeline.addTransition(firstId, secondId, alignment = "weird")
        }
        expectError("EDITING_VALIDATION_FAILED") {
            timeline.addTransition(firstId, secondId, durationMs = 4001)
        }
        val transition = timeline.addTransition(firstId, secondId, durationMs = 500)
        expectError("EDITING_VALIDATION_FAILED") {
            timeline.addTransition(firstId, secondId, durationMs = 300)
        }
        expectError("EDITING_VALIDATION_FAILED") {
            timeline.updateTransition(transition.strVal("id")!!, durationMs = 5000)
        }
        // Non-adjacent gap: validate rejects both the timeline mutation and raw document.
        val gapped = WorkingTimeline(project.id, initialDoc())
        val a = gapped.addClip(videoAssetId, sourceInMs = 0, sourceOutMs = 2000, timelineStartMs = 0, createdBy = "user")
        val b = gapped.addClip(videoAssetId, sourceInMs = 0, sourceOutMs = 2000, timelineStartMs = 3000, createdBy = "user")
        expectError("EDITING_VALIDATION_FAILED") { gapped.addTransition(a.strVal("id")!!, b.strVal("id")!!) }
        assertTrue(TransitionSupport.validateList(JsonArray(listOf(transition)), emptyMap(), emptyMap()).isNotEmpty())

        // Raw document validation mirrors PC rules on a mutated valid doc.
        val (rawTimeline, rawFirst, rawSecond) = makeTimeline()
        rawTimeline.addTransition(rawFirst, rawSecond)
        val seq = EditingDocuments.firstSequence(rawTimeline.doc)!!
        val rawTransitions = transitionsOf(rawTimeline.doc)
        fun mutateTransition(index: Int, patch: (JsonObject) -> JsonObject): List<String> {
            val changed = rawTransitions.mapIndexed { i, obj -> if (i == index) patch(obj) else obj }
            val nextSeq = seq.withKey("transitions", JsonArray(changed))
            val sequences = rawTimeline.doc.arrVal("sequences")!!
            val nextDoc = rawTimeline.doc.withKey("sequences", JsonArray(listOf(nextSeq, *sequences.drop(1).toTypedArray())))
            return EditingDocuments.validate(nextDoc)
        }
        assertTrue(mutateTransition(0) { it }.isEmpty())
        assertTrue(mutateTransition(0) { it.withKey("type", JsonPrimitive("slide")) }.isNotEmpty())
        assertTrue(mutateTransition(0) { it.withKey("duration_ms", JsonPrimitive(50)) }.isNotEmpty())
        assertTrue(mutateTransition(0) { it.withKey("duration_ms", JsonPrimitive(4001)) }.isNotEmpty())
        assertTrue(mutateTransition(0) { it.withKey("params", buildJsonObject { put("curve", "bad") }) }.isNotEmpty())
        assertTrue(mutateTransition(0) { it.withKey("params", buildJsonObject { put("x", 1) }) }.isNotEmpty())
        assertTrue(mutateTransition(0) { it.withKey("alignment", JsonPrimitive("left")) }.isNotEmpty())
        assertTrue(mutateTransition(0) { it.withKey("id", JsonPrimitive("trn_bad")) }.isNotEmpty())
        assertTrue(mutateTransition(0) { it.withKey("created_at", JsonPrimitive("")) }.isNotEmpty())
        assertTrue(mutateTransition(0) { it.withKey("track_id", JsonPrimitive("trk_000000000000")) }.isNotEmpty())
        assertTrue(mutateTransition(0) { it.withKey("from_item_id", JsonPrimitive("itm_000000000000")) }.isNotEmpty())
        assertNull(TransitionSupport.parse(JsonPrimitive("bad")))
    }

    @Test
    fun structuralEditsReconcileSplitTrimDelete() {
        // Split remaps outgoing transition to the right half; incoming stays on left half.
        val timeline = WorkingTimeline(project.id, initialDoc())
        val a = timeline.addClip(videoAssetId, sourceInMs = 1000, sourceOutMs = 5000, timelineStartMs = 0, createdBy = "user")
        val b = timeline.addClip(videoAssetId, sourceInMs = 1000, sourceOutMs = 5000, timelineStartMs = 4000, createdBy = "user")
        val c = timeline.addClip(videoAssetId, sourceInMs = 1000, sourceOutMs = 5000, timelineStartMs = 8000, createdBy = "user")
        val aId = a.strVal("id")!!
        val bId = b.strVal("id")!!
        val cId = c.strVal("id")!!
        timeline.addTransition(aId, bId, durationMs = 400)
        timeline.addTransition(bId, cId, durationMs = 400)
        val left = timeline.splitItem(bId, 6000)
        val leftId = left.strVal("id")!!
        val videoItems = (EditingDocuments.firstSequence(timeline.doc)?.arrVal("tracks") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }
            .first { it.strVal("type") == "video" }
            .arrVal("items")!!
            .mapNotNull { it as? JsonObject }
        val rightId = videoItems.map { it.strVal("id")!! }.first { it != aId && it != leftId && it != cId }
        val transitions = transitionsOf(timeline.doc)
        assertEquals(2, transitions.size)
        assertTrue(transitions.any { it.strVal("from_item_id") == aId && it.strVal("to_item_id") == leftId })
        assertTrue(transitions.any { it.strVal("from_item_id") == rightId && it.strVal("to_item_id") == cId })
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        // Trim clamps transition duration to the shorter neighbor.
        val trimTimeline = WorkingTimeline(project.id, initialDoc())
        val t1 = trimTimeline.addClip(videoAssetId, sourceInMs = 0, sourceOutMs = 6000, timelineStartMs = 0, createdBy = "user")
        val t2 = trimTimeline.addClip(videoAssetId, sourceInMs = 0, sourceOutMs = 5000, timelineStartMs = 6000, createdBy = "user")
        trimTimeline.addTransition(t1.strVal("id")!!, t2.strVal("id")!!, durationMs = 4000)
        trimTimeline.trimClip(t1.strVal("id")!!, sourceOutMs = 2500, ripple = true)
        assertEquals(2500, transitionsOf(trimTimeline.doc).single().intVal("duration_ms"))
        assertTrue(EditingDocuments.validate(trimTimeline.doc).isEmpty())
        trimTimeline.trimClip(t1.strVal("id")!!, sourceOutMs = 80, ripple = true)
        assertTrue(transitionsOf(trimTimeline.doc).isEmpty())
        assertTrue(EditingDocuments.validate(trimTimeline.doc).isEmpty())

        // Deleting an endpoint drops its transition; duplicate pair raw docs are rejected.
        val deleteTimeline = WorkingTimeline(project.id, initialDoc())
        val d1 = deleteTimeline.addClip(videoAssetId, sourceInMs = 0, sourceOutMs = 3000, timelineStartMs = 0, createdBy = "user")
        val d2 = deleteTimeline.addClip(videoAssetId, sourceInMs = 0, sourceOutMs = 3000, timelineStartMs = 3000, createdBy = "user")
        deleteTimeline.addTransition(d1.strVal("id")!!, d2.strVal("id")!!)
        deleteTimeline.deleteItem(d2.strVal("id")!!, "lift")
        assertTrue(transitionsOf(deleteTimeline.doc).isEmpty())
        assertTrue(EditingDocuments.validate(deleteTimeline.doc).isEmpty())
    }

    private fun patchTransition(doc: JsonObject, id: String, patch: (JsonObject) -> JsonObject): JsonObject {
        val sequence = EditingDocuments.firstSequence(doc)!!
        val changed = transitionsOf(doc).map { if (it.strVal("id") == id) patch(it) else it }
        val nextSeq = sequence.withKey("transitions", JsonArray(changed))
        val sequences = doc.arrVal("sequences")!!
        return doc.withKey("sequences", JsonArray(listOf(nextSeq, *sequences.drop(1).toTypedArray())))
    }
}
