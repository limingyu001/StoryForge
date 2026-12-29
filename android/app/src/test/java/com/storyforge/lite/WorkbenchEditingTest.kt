package com.storyforge.lite

import com.storyforge.lite.data.ProjectRecord
import com.storyforge.lite.editing.AssetSyncInfo
import com.storyforge.lite.editing.EditHistory
import com.storyforge.lite.editing.EditingDocuments
import com.storyforge.lite.editing.EditingException
import com.storyforge.lite.editing.WorkingTimeline
import com.storyforge.lite.editing.arrVal
import com.storyforge.lite.editing.boolVal
import com.storyforge.lite.editing.doubleVal
import com.storyforge.lite.editing.intVal
import com.storyforge.lite.editing.objVal
import com.storyforge.lite.editing.strVal
import com.storyforge.lite.editing.withKey
import com.storyforge.lite.editing.withKeys
import kotlinx.serialization.json.JsonArray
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

class WorkbenchEditingTest {
    private val now = "2026-12-28T04:00:00.000Z"
    private val project = ProjectRecord("project_aaaaaaaaaaaa", "工作台测试", "uploaded", "portrait", null, now, now)
    private val mediaId = "media_bbbbbbbbbbbb"
    private val assetId = EditingDocuments.assetIdForMedia(mediaId)
    private val videoInfo = AssetSyncInfo(
        mediaId = mediaId,
        fileName = "demo.mp4",
        fileType = "video",
        fileSize = 1024,
        relativePath = "source/demo.mp4",
        sha256 = "abc",
        durationMs = 20000,
        analysisStatus = "ready",
        analysisRunId = "run_cccccccccccc",
    )
    private val audioMediaId = "media_dddddddddddd"
    private val audioAssetId = EditingDocuments.assetIdForMedia(audioMediaId)
    private val audioInfo = AssetSyncInfo(
        mediaId = audioMediaId,
        fileName = "music.ogg",
        fileType = "audio",
        fileSize = 2048,
        relativePath = "source/music.ogg",
        sha256 = "def",
        durationMs = 8000,
        analysisStatus = "missing",
        analysisRunId = null,
    )

    private fun initialDoc(includeAudio: Boolean = false): JsonObject =
        EditingDocuments.initialDocument(project, if (includeAudio) listOf(videoInfo, audioInfo) else listOf(videoInfo), now, "test")

    private fun expectEditingError(code: String, block: () -> Unit) {
        try {
            block()
            fail("expected EditingException $code")
        } catch (error: EditingException) {
            assertEquals(code, error.code)
        }
    }

    private fun tracksOf(doc: JsonObject): List<JsonObject> =
        (EditingDocuments.firstSequence(doc)?.arrVal("tracks") ?: JsonArray(emptyList())).mapNotNull { it as? JsonObject }

    private fun itemsOfTrack(doc: JsonObject, type: String): List<JsonObject> =
        tracksOf(doc).firstOrNull { it.strVal("type") == type }?.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()

    private fun projectionItems(projection: JsonObject, type: String): List<JsonObject> =
        (projection.objVal("sequence")?.arrVal("tracks") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }
            .firstOrNull { it.strVal("type") == type }
            ?.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()

    private fun patchClip(doc: JsonObject, itemId: String, itemPatch: (JsonObject) -> JsonObject, sourcePatch: (JsonObject) -> JsonObject): JsonObject {
        val sequences = doc.arrVal("sequences")!!
        val seq0 = sequences[0] as JsonObject
        val tracks = seq0.arrVal("tracks")!!
        val newTracks = tracks.map { trackEl ->
            val track = trackEl as JsonObject
            val items = track.arrVal("items") ?: return@map track
            val newItems = items.map { itemEl ->
                val item = itemEl as JsonObject
                if (item.strVal("id") != itemId) item
                else {
                    val source = item.objVal("source") ?: JsonObject(emptyMap())
                    itemPatch(item.withKey("source", sourcePatch(source)))
                }
            }
            track.withKey("items", JsonArray(newItems))
        }
        val newSeq = seq0.withKey("tracks", JsonArray(newTracks))
        val newSeqs = JsonArray(sequences.mapIndexed { index, el -> if (index == 0) newSeq else el })
        return doc.withKey("sequences", newSeqs)
    }

    @Test
    fun splitClipKeepsInvariantsAndUnknownFields() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val first = timeline.addClip(assetId, sourceInMs = 1000, sourceOutMs = 7000, timelineStartMs = 0, beatId = "bt_000000000001", createdBy = "user")
        val second = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 3000, timelineStartMs = 6000, createdBy = "user")
        val patched = patchClip(
            timeline.doc,
            first.strVal("id")!!,
            itemPatch = { item -> item.withKey("custom_item", JsonPrimitive("keep-item")) },
            sourcePatch = { source -> source.withTextKey("custom_source", "keep-source") },
        )
        val working = WorkingTimeline(project.id, patched)
        val left = working.splitItem(first.strVal("id")!!, 2500)
        val videoItems = itemsOfTrack(working.doc, "video")
        assertEquals(3, videoItems.size)
        val leftItem = videoItems.first { it.strVal("id") == left.strVal("id") }
        val rightId = videoItems.mapNotNull { it.strVal("id") }.first { it != left.strVal("id") && it != second.strVal("id") }
        val rightItem = videoItems.first { it.strVal("id") == rightId }
        assertEquals(3500, leftItem.objVal("source")?.intVal("out_ms"))
        assertEquals(2500, EditingDocuments.itemDurationMs(leftItem))
        assertEquals(leftItem.objVal("source")?.intVal("out_ms"), rightItem.objVal("source")?.intVal("in_ms"))
        assertEquals(EditingDocuments.itemDurationMs(leftItem), rightItem.intVal("timeline_start_ms"))
        assertEquals(7000, rightItem.objVal("source")?.intVal("out_ms"))
        assertEquals("keep-item", leftItem.strVal("custom_item"))
        assertEquals("keep-item", rightItem.strVal("custom_item"))
        assertEquals("keep-source", rightItem.objVal("source")?.strVal("custom_source"))
        assertEquals(assetId, rightItem.objVal("source")?.strVal("asset_id"))
        assertEquals("bt_000000000001", rightItem.strVal("beat_id"))
        assertEquals(9000, EditingDocuments.sequenceDurationMs(working.doc))
        assertTrue(EditingDocuments.validate(working.doc).isEmpty())
        expectEditingError("EDITING_SPLIT_POSITION") { working.splitItem(left.strVal("id")!!, 0) }
        expectEditingError("EDITING_SPLIT_POSITION") { working.splitItem(second.strVal("id")!!, 9000) }
        expectEditingError("EDITING_OPERATION_UNSUPPORTED") {
            working.addText(buildJsonObject { put("content", "字幕"); put("timeline_start_ms", 0); put("duration_ms", 1000) }, createdBy = "user")
            val textId = itemsOfTrack(working.doc, "subtitle").first().strVal("id")!!
            working.splitItem(textId, 500)
        }
    }

    @Test
    fun trimClipRipplesAndSyncsSystemSubtitles() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val first = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 5000, timelineStartMs = 0, createdBy = "user")
        val second = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 4000, timelineStartMs = 5000, createdBy = "user")
        timeline.addText(
            buildJsonObject {
                put("content", "系统字幕")
                put("timeline_start_ms", 6000)
                put("duration_ms", 1000)
            },
            createdBy = "system",
        )
        timeline.trimClip(first.strVal("id")!!, sourceOutMs = 3000)
        val clips = itemsOfTrack(timeline.doc, "video")
        val newSecond = clips.first { it.strVal("id") == second.strVal("id") }
        assertEquals(3000, EditingDocuments.itemDurationMs(clips.first { it.strVal("id") == first.strVal("id") }))
        assertEquals(3000, newSecond.intVal("timeline_start_ms"))
        val sub = itemsOfTrack(timeline.doc, "subtitle").first()
        assertEquals(4000, sub.intVal("timeline_start_ms"))
        assertEquals(7000, EditingDocuments.sequenceDurationMs(timeline.doc))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        expectEditingError("EDITING_SOURCE_RANGE") { timeline.trimClip(first.strVal("id")!!, sourceInMs = -1) }
        expectEditingError("EDITING_SOURCE_RANGE") { timeline.trimClip(first.strVal("id")!!, sourceOutMs = 0) }
        expectEditingError("EDITING_SOURCE_RANGE") { timeline.trimClip(first.strVal("id")!!, sourceOutMs = 999999) }
    }

    @Test
    fun leftTrimOnMainTrackCompactsAndSyncsSubtitles() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val first = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 5000, timelineStartMs = 0, createdBy = "user")
        val second = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 4000, timelineStartMs = 5000, createdBy = "user")
        timeline.addText(buildJsonObject { put("content", "片头"); put("timeline_start_ms", 200); put("duration_ms", 600) }, createdBy = "system")
        timeline.addText(buildJsonObject { put("content", "片中"); put("timeline_start_ms", 4600); put("duration_ms", 800) }, createdBy = "system")
        timeline.addText(buildJsonObject { put("content", "第二段"); put("timeline_start_ms", 6000); put("duration_ms", 1000) }, createdBy = "system")
        timeline.trimClip(first.strVal("id")!!, sourceInMs = 1000, edge = "left")
        val clips = itemsOfTrack(timeline.doc, "video")
        val a = clips.first { it.strVal("id") == first.strVal("id") }
        val b = clips.first { it.strVal("id") == second.strVal("id") }
        assertEquals(0, a.intVal("timeline_start_ms"))
        assertEquals(1000, a.objVal("source")?.intVal("in_ms"))
        assertEquals(4000, EditingDocuments.itemDurationMs(a))
        assertEquals(4000, b.intVal("timeline_start_ms"))
        assertEquals(8000, EditingDocuments.sequenceDurationMs(timeline.doc))
        val subs = itemsOfTrack(timeline.doc, "subtitle")
        assertTrue(subs.none { it.objVal("text")?.strVal("content") == "片头" })
        val mid = subs.first { it.objVal("text")?.strVal("content") == "片中" }
        assertEquals(3600, mid.intVal("timeline_start_ms"))
        assertEquals(800, EditingDocuments.itemDurationMs(mid))
        val tail = subs.first { it.objVal("text")?.strVal("content") == "第二段" }
        assertEquals(5000, tail.intVal("timeline_start_ms"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
    }

    @Test
    fun leftTrimExtendsOnlyIntoGapAndClampsAtPreviousClip() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 2000, timelineStartMs = 0, createdBy = "user")
        val b = timeline.addClip(assetId, sourceInMs = 1000, sourceOutMs = 4000, timelineStartMs = 3000, createdBy = "user")
        timeline.trimClip(b.strVal("id")!!, sourceInMs = 0, edge = "left")
        val clips = itemsOfTrack(timeline.doc, "video")
        val extended = clips.first { it.strVal("id") == b.strVal("id") }
        assertEquals(2000, extended.intVal("timeline_start_ms"))
        assertEquals(4000, EditingDocuments.itemDurationMs(extended))
        assertEquals(6000, extended.intVal("timeline_start_ms")!! + EditingDocuments.itemDurationMs(extended))
        assertEquals(6000, EditingDocuments.sequenceDurationMs(timeline.doc))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        val adjacent = WorkingTimeline(project.id, initialDoc())
        adjacent.addClip(assetId, sourceInMs = 0, sourceOutMs = 2000, timelineStartMs = 0, createdBy = "user")
        val c = adjacent.addClip(assetId, sourceInMs = 1000, sourceOutMs = 4000, timelineStartMs = 2000, createdBy = "user")
        expectEditingError("EDITING_ITEM_OVERLAP") { adjacent.trimClip(c.strVal("id")!!, sourceInMs = 500, edge = "left") }
    }

    @Test
    fun leftTrimAudioMovesStartAndKeepsRightEdge() {
        val timeline = WorkingTimeline(project.id, initialDoc(includeAudio = true))
        val bgm = timeline.addClip(audioAssetId, sourceInMs = 0, sourceOutMs = 8000, timelineStartMs = 0, createdBy = "user")
        val id = bgm.strVal("id")!!
        timeline.setAudio(id, volume = 0.5)
        timeline.trimClip(id, sourceInMs = 2000, edge = "left")
        val item = itemsOfTrack(timeline.doc, "audio").first { it.strVal("id") == id }
        assertEquals(2000, item.intVal("timeline_start_ms"))
        assertEquals(6000, EditingDocuments.itemDurationMs(item))
        assertEquals(8000, item.intVal("timeline_start_ms")!! + EditingDocuments.itemDurationMs(item))
        val env = item.arrVal("audio_envelope")!!
        assertEquals(0, (env[0] as JsonObject).intVal("at_ms"))
        assertEquals(6000, (env[1] as JsonObject).intVal("at_ms"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        expectEditingError("EDITING_SOURCE_RANGE") { timeline.trimClip(id, sourceInMs = -1, edge = "left") }
    }

    @Test
    fun leftTrimClipBCompactsMainTrackWithoutSubtitleOverlapAcrossBoundary() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val a = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 6000, timelineStartMs = 0, createdBy = "user")
        val b = timeline.addClip(assetId, sourceInMs = 1000, sourceOutMs = 7500, timelineStartMs = 6000, createdBy = "user")
        timeline.addText(buildJsonObject { put("content", "跨段"); put("timeline_start_ms", 5500); put("duration_ms", 1000) }, createdBy = "system")
        timeline.addText(buildJsonObject { put("content", "B1"); put("timeline_start_ms", 7000); put("duration_ms", 2000) }, createdBy = "system")
        timeline.addText(buildJsonObject { put("content", "B2"); put("timeline_start_ms", 10000); put("duration_ms", 2000) }, createdBy = "system")
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        timeline.trimClip(b.strVal("id")!!, sourceInMs = 2000, edge = "left")
        val clips = itemsOfTrack(timeline.doc, "video")
        val newA = clips.first { it.strVal("id") == a.strVal("id") }
        val newB = clips.first { it.strVal("id") == b.strVal("id") }
        assertEquals(0, newA.intVal("timeline_start_ms"))
        assertEquals(6000, EditingDocuments.itemDurationMs(newA))
        assertEquals(6000, newB.intVal("timeline_start_ms"))
        assertEquals(5500, EditingDocuments.itemDurationMs(newB))
        assertEquals(11500, EditingDocuments.sequenceDurationMs(timeline.doc))
        val subs = itemsOfTrack(timeline.doc, "subtitle")
        val span = subs.first { it.objVal("text")?.strVal("content") == "跨段" }
        assertEquals(5500, span.intVal("timeline_start_ms"))
        assertEquals(500, EditingDocuments.itemDurationMs(span))
        val b1 = subs.first { it.objVal("text")?.strVal("content") == "B1" }
        assertEquals(6000, b1.intVal("timeline_start_ms"))
        assertEquals(2000, EditingDocuments.itemDurationMs(b1))
        val b2 = subs.first { it.objVal("text")?.strVal("content") == "B2" }
        assertEquals(9000, b2.intVal("timeline_start_ms"))
        val issues = EditingDocuments.validate(timeline.doc)
        assertTrue(issues.joinToString("；"), issues.isEmpty())
    }

    @Test
    fun leftTrimClipBAvoidsOverlapWithUserSubtitle() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 6000, timelineStartMs = 0, createdBy = "user")
        val b = timeline.addClip(assetId, sourceInMs = 1000, sourceOutMs = 7500, timelineStartMs = 6000, createdBy = "user")
        timeline.addText(buildJsonObject { put("content", "S1"); put("timeline_start_ms", 1152); put("duration_ms", 2752) }, createdBy = "system")
        timeline.addText(buildJsonObject { put("content", "S2"); put("timeline_start_ms", 4736); put("duration_ms", 1264) }, createdBy = "system")
        timeline.addText(buildJsonObject { put("content", "S3"); put("timeline_start_ms", 6152); put("duration_ms", 648) }, createdBy = "system")
        timeline.addText(buildJsonObject { put("content", "用户字幕"); put("timeline_start_ms", 7000); put("duration_ms", 1000) }, createdBy = "user")
        timeline.addText(buildJsonObject { put("content", "S4"); put("timeline_start_ms", 8200); put("duration_ms", 1800) }, createdBy = "system")
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        timeline.trimClip(b.strVal("id")!!, sourceInMs = 2000, edge = "left")
        val clips = itemsOfTrack(timeline.doc, "video")
        val newB = clips.first { it.strVal("id") == b.strVal("id") }
        assertEquals(6000, newB.intVal("timeline_start_ms"))
        assertEquals(5500, EditingDocuments.itemDurationMs(newB))
        assertEquals(11500, EditingDocuments.sequenceDurationMs(timeline.doc))
        val subs = itemsOfTrack(timeline.doc, "subtitle")
        val user = subs.first { it.objVal("text")?.strVal("content") == "用户字幕" }
        assertEquals(7000, user.intVal("timeline_start_ms"))
        assertEquals(1000, EditingDocuments.itemDurationMs(user))
        val s4 = subs.first { it.objVal("text")?.strVal("content") == "S4" }
        assertEquals(8000, s4.intVal("timeline_start_ms"))
        assertEquals(1000, EditingDocuments.itemDurationMs(s4))
        val issues = EditingDocuments.validate(timeline.doc)
        assertTrue(issues.joinToString("；"), issues.isEmpty())
    }

    @Test
    fun leftTrimExtendsIntoGapWithoutOverlapAndKeepsSubtitles() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val a = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 2000, timelineStartMs = 0, createdBy = "user")
        val b = timeline.addClip(assetId, sourceInMs = 1000, sourceOutMs = 4000, timelineStartMs = 3000, createdBy = "user")
        timeline.addText(buildJsonObject { put("content", "字幕"); put("timeline_start_ms", 3500); put("duration_ms", 1000) }, createdBy = "system")
        timeline.trimClip(b.strVal("id")!!, sourceInMs = 0, edge = "left")
        val clips = itemsOfTrack(timeline.doc, "video")
        val newA = clips.first { it.strVal("id") == a.strVal("id") }
        val newB = clips.first { it.strVal("id") == b.strVal("id") }
        assertEquals(0, newA.intVal("timeline_start_ms"))
        assertEquals(2000, EditingDocuments.itemDurationMs(newA))
        assertEquals(2000, newB.intVal("timeline_start_ms"))
        assertEquals(4000, EditingDocuments.itemDurationMs(newB))
        assertEquals(6000, EditingDocuments.sequenceDurationMs(timeline.doc))
        val sub = itemsOfTrack(timeline.doc, "subtitle").first()
        assertEquals(3500, sub.intVal("timeline_start_ms"))
        assertEquals(1000, EditingDocuments.itemDurationMs(sub))
        val issues = EditingDocuments.validate(timeline.doc)
        assertTrue(issues.joinToString("；"), issues.isEmpty())
    }

    @Test
    fun leftTrimWithSpeedRoundingKeepsMainTrackContiguous() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val a = timeline.addClip(assetId, sourceInMs = 1000, sourceOutMs = 7500, timelineStartMs = 0, speed = 1.5, createdBy = "user")
        val b = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 2000, timelineStartMs = 4334, createdBy = "user")
        timeline.trimClip(a.strVal("id")!!, sourceInMs = 2000, edge = "left")
        val clips = itemsOfTrack(timeline.doc, "video")
        val newA = clips.first { it.strVal("id") == a.strVal("id") }
        val newB = clips.first { it.strVal("id") == b.strVal("id") }
        assertEquals(0, newA.intVal("timeline_start_ms"))
        assertEquals(3667, EditingDocuments.itemDurationMs(newA))
        assertEquals(3667, newB.intVal("timeline_start_ms"))
        assertEquals(5667, EditingDocuments.sequenceDurationMs(timeline.doc))
        val issues = EditingDocuments.validate(timeline.doc)
        assertTrue(issues.joinToString("；"), issues.isEmpty())
    }

    @Test
    fun rightTrimSystemSubtitlesAvoidOverlapWithUserSubtitle() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val a = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 6000, timelineStartMs = 0, createdBy = "user")
        val b = timeline.addClip(assetId, sourceInMs = 1000, sourceOutMs = 7500, timelineStartMs = 6000, createdBy = "user")
        timeline.addText(buildJsonObject { put("content", "用户字幕"); put("timeline_start_ms", 6200); put("duration_ms", 600) }, createdBy = "user")
        timeline.addText(buildJsonObject { put("content", "系统字幕"); put("timeline_start_ms", 7000); put("duration_ms", 1000) }, createdBy = "system")
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        timeline.trimClip(a.strVal("id")!!, sourceOutMs = 5000, edge = "right")
        val clips = itemsOfTrack(timeline.doc, "video")
        assertEquals(5000, EditingDocuments.itemDurationMs(clips.first { it.strVal("id") == a.strVal("id") }))
        assertEquals(5000, clips.first { it.strVal("id") == b.strVal("id") }.intVal("timeline_start_ms"))
        val subs = itemsOfTrack(timeline.doc, "subtitle")
        val user = subs.first { it.objVal("text")?.strVal("content") == "用户字幕" }
        assertEquals(6200, user.intVal("timeline_start_ms"))
        assertEquals(600, EditingDocuments.itemDurationMs(user))
        val sys = subs.first { it.objVal("text")?.strVal("content") == "系统字幕" }
        assertEquals(6000, sys.intVal("timeline_start_ms"))
        assertEquals(200, EditingDocuments.itemDurationMs(sys))
        val issues = EditingDocuments.validate(timeline.doc)
        assertTrue(issues.joinToString("；"), issues.isEmpty())
    }

    @Test
    fun deleteAndDuplicatePreserveInvariants() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val a = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 2000, timelineStartMs = 0, createdBy = "user")
        val b = timeline.addClip(assetId, sourceInMs = 5000, sourceOutMs = 8000, timelineStartMs = 2000, createdBy = "user")
        timeline.addText(buildJsonObject { put("content", "字幕A"); put("timeline_start_ms", 2500); put("duration_ms", 1000) }, createdBy = "system")
        val copy = timeline.duplicateItem(a.strVal("id")!!)
        assertEquals(2000, copy.intVal("timeline_start_ms"))
        val clipsAfterDup = itemsOfTrack(timeline.doc, "video")
        assertEquals(3, clipsAfterDup.size)
        assertEquals(4000, clipsAfterDup.first { it.strVal("id") == b.strVal("id") }.intVal("timeline_start_ms"))
        assertEquals(7000, EditingDocuments.sequenceDurationMs(timeline.doc))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        timeline.deleteItem(copy.strVal("id")!!, "ripple")
        val clipsAfterDelete = itemsOfTrack(timeline.doc, "video")
        assertEquals(2, clipsAfterDelete.size)
        assertEquals(2000, clipsAfterDelete.first { it.strVal("id") == b.strVal("id") }.intVal("timeline_start_ms"))
        assertEquals(5000, EditingDocuments.sequenceDurationMs(timeline.doc))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        timeline.deleteItem(a.strVal("id")!!, "ripple")
        assertEquals(3000, EditingDocuments.sequenceDurationMs(timeline.doc))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
    }

    @Test
    fun reorderMainTrackReflowsAndResolvesSubtitles() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val a = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 2000, timelineStartMs = 0, createdBy = "user")
        val b = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 3000, timelineStartMs = 2000, createdBy = "user")
        val c = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 1000, timelineStartMs = 5000, createdBy = "user")
        timeline.addText(buildJsonObject { put("content", "第三段字幕"); put("timeline_start_ms", 5200); put("duration_ms", 500) }, createdBy = "system")
        timeline.addText(buildJsonObject { put("content", "用户文字"); put("timeline_start_ms", 100); put("duration_ms", 400) }, createdBy = "user")
        val ids = listOf(c.strVal("id")!!, a.strVal("id")!!, b.strVal("id")!!)
        timeline.reorderMainTrack(ids)
        val clips = itemsOfTrack(timeline.doc, "video")
        assertEquals(listOf(c.strVal("id"), a.strVal("id"), b.strVal("id")), clips.map { it.strVal("id") })
        assertEquals(0, clips[0].intVal("timeline_start_ms"))
        assertEquals(1000, clips[1].intVal("timeline_start_ms"))
        assertEquals(3000, clips[2].intVal("timeline_start_ms"))
        assertEquals(6000, EditingDocuments.sequenceDurationMs(timeline.doc))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        expectEditingError("EDITING_REORDER_INVALID") { timeline.reorderMainTrack(listOf(c.strVal("id")!!)) }
    }

    @Test
    fun speedAdjustsDurationAndRipples() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val first = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 6000, timelineStartMs = 0, createdBy = "user")
        val second = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 4000, timelineStartMs = 6000, createdBy = "user")
        timeline.setSpeed(first.strVal("id")!!, 2.0)
        val clips = itemsOfTrack(timeline.doc, "video")
        val newFirst = clips.first { it.strVal("id") == first.strVal("id") }
        val newSecond = clips.first { it.strVal("id") == second.strVal("id") }
        assertEquals(3000, EditingDocuments.itemDurationMs(newFirst))
        assertEquals(3000, newSecond.intVal("timeline_start_ms"))
        assertEquals(7000, EditingDocuments.sequenceDurationMs(timeline.doc))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        timeline.setSpeed(first.strVal("id")!!, 0.5)
        val clipsSlow = itemsOfTrack(timeline.doc, "video")
        assertEquals(12000, EditingDocuments.itemDurationMs(clipsSlow.first { it.strVal("id") == first.strVal("id") }))
        assertEquals(12000, clipsSlow.first { it.strVal("id") == second.strVal("id") }.intVal("timeline_start_ms"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        expectEditingError("EDITING_VALIDATION_FAILED") { timeline.setSpeed(first.strVal("id")!!, 8.0) }
        expectEditingError("EDITING_VALIDATION_FAILED") { timeline.setSpeed(first.strVal("id")!!, 0.1) }
    }

    @Test
    fun audioVolumeMuteUsesNativeEnvelopeForAudioTrack() {
        val timeline = WorkingTimeline(project.id, initialDoc(includeAudio = true))
        val bgm = timeline.addClip(audioAssetId, sourceInMs = 0, sourceOutMs = 8000, timelineStartMs = 0, createdBy = "user")
        val bgmId = bgm.strVal("id")!!
        timeline.setAudio(bgmId, volume = 0.5)
        var item = itemsOfTrack(timeline.doc, "audio").first { it.strVal("id") == bgmId }
        val env = item.arrVal("audio_envelope")!!
        assertEquals(2, env.size)
        val gain = (env[0] as JsonObject).doubleVal("gain_db")!!
        assertTrue(abs(gain - (-6.0206)) < 0.05)
        assertEquals(8000, (env[1] as JsonObject).intVal("at_ms"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        var projection = EditingDocuments.projection(timeline.doc, null, false)
        var projClip = projectionItems(projection, "audio").first { it.strVal("id") == bgmId }
        assertEquals(0.5, projClip.doubleVal("volume")!!, 0.001)
        assertFalse(projClip.boolVal("muted")!!)
        timeline.setAudio(bgmId, muted = true)
        item = itemsOfTrack(timeline.doc, "audio").first { it.strVal("id") == bgmId }
        assertEquals(-60.0, ((item.arrVal("audio_envelope")!![0]) as JsonObject).doubleVal("gain_db")!!, 0.001)
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        timeline.trimClip(bgmId, sourceOutMs = 4000)
        item = itemsOfTrack(timeline.doc, "audio").first { it.strVal("id") == bgmId }
        assertEquals(4000, ((item.arrVal("audio_envelope")!![1]) as JsonObject).intVal("at_ms"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        // Video clip volume is stored in the item-level audio extension.
        val video = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 3000, createdBy = "user")
        timeline.setAudio(video.strVal("id")!!, volume = 0.25, muted = false)
        val videoItem = itemsOfTrack(timeline.doc, "video").first { it.strVal("id") == video.strVal("id") }
        assertEquals(0.25, videoItem.objVal("audio")?.doubleVal("volume")!!, 0.001)
        assertNull(videoItem.arrVal("audio_envelope"))
        projClip = projectionItems(EditingDocuments.projection(timeline.doc, null, false), "video").first { it.strVal("id") == video.strVal("id") }
        assertEquals(0.25, projClip.doubleVal("volume")!!, 0.001)
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
    }

    @Test
    fun updateTextByUserDetachesFromSystem() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 5000, timelineStartMs = 0, createdBy = "user")
        val text = timeline.addText(
            buildJsonObject { put("content", "原字幕"); put("timeline_start_ms", 1000); put("duration_ms", 1500) },
            createdBy = "system",
        )
        val textId = text.strVal("id")!!
        timeline.updateItem(
            textId,
            buildJsonObject {
                put("content", "修改后的字幕")
                put("timeline_start_ms", 2000)
                put("duration_ms", 900)
            },
            updatedBy = "user",
        )
        val updated = itemsOfTrack(timeline.doc, "subtitle").first { it.strVal("id") == textId }
        assertEquals("修改后的字幕", updated.objVal("text")?.strVal("content"))
        assertEquals(2000, updated.intVal("timeline_start_ms"))
        assertEquals(900, EditingDocuments.itemDurationMs(updated))
        assertEquals("user", updated.objVal("provenance")?.strVal("created_by"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
    }

    @Test
    fun syncDocumentPreservesNonUploadedAssetsAndUnknownAssetFields() {
        val base = initialDoc()
        val items = base.objVal("assets")!!.arrVal("items")!!.mapNotNull { it as? JsonObject }.toMutableList()
        val uploaded = items[0]
        items[0] = uploaded.withKeys(
            mapOf(
                "tags" to JsonArray(listOf(JsonPrimitive("tag-keep"))),
                "notes" to JsonArray(listOf(JsonPrimitive("note-keep"))),
                "custom_asset" to JsonPrimitive("keep-asset"),
            ),
        )
        items.add(buildJsonObject {
            put("id", EditingDocuments.builtinBgmAssetId())
            put("name", EditingDocuments.BUILTIN_BGM_NAME)
            put("type", "audio")
            put("source", buildJsonObject { put("kind", "generated"); put("relative_path", EditingDocuments.BUILTIN_BGM_RELATIVE_PATH) })
        })
        val doc = base.withKey("assets", base.objVal("assets")!!.withKey("items", JsonArray(items)))
        val synced = EditingDocuments.syncDocument(doc, project.copy(name = "重命名"), listOf(videoInfo), "2026-12-28T04:05:00.000Z", "test")
        val syncedItems = synced.objVal("assets")!!.arrVal("items")!!.mapNotNull { it as? JsonObject }
        assertEquals(2, syncedItems.size)
        val keptUpload = syncedItems.first { it.strVal("id") == assetId }
        assertEquals("keep-asset", keptUpload.strVal("custom_asset"))
        assertEquals("tag-keep", (keptUpload.arrVal("tags")!![0] as JsonPrimitive).content)
        val bgm = syncedItems.first { it.strVal("id") == EditingDocuments.builtinBgmAssetId() }
        assertEquals("audio", bgm.strVal("type"))
        assertTrue(EditingDocuments.validate(synced).isEmpty())
    }

    @Test
    fun undoRedoHistoryCoversSnapshotsAndLimits() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val a = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 4000, timelineStartMs = 0, createdBy = "user")
        val d0 = timeline.doc
        timeline.trimClip(a.strVal("id")!!, sourceOutMs = 3000)
        val d1 = timeline.doc
        timeline.duplicateItem(a.strVal("id")!!)
        val d2 = timeline.doc

        var undo = EditHistory.push(emptyList(), d0)
        var redo = emptyList<JsonObject>()
        // op1 already applied -> push d1 before op2
        undo = EditHistory.push(undo, d1)
        val back1 = EditHistory.undo(undo, redo, d2)!!
        assertEquals(3000, EditingDocuments.sequenceDurationMs(back1.restored))
        assertEquals(1, back1.undo.size)
        assertEquals(1, back1.redo.size)
        val back0 = EditHistory.undo(back1.undo, back1.redo, back1.restored)!!
        assertEquals(4000, EditingDocuments.sequenceDurationMs(back0.restored))
        assertEquals(2, back0.redo.size)
        assertNull(EditHistory.undo(back0.undo, back0.redo, back0.restored))
        val fwd1 = EditHistory.redo(back0.undo, back0.redo, back0.restored)!!
        assertEquals(3000, EditingDocuments.sequenceDurationMs(fwd1.restored))
        val fwd2 = EditHistory.redo(fwd1.undo, fwd1.redo, fwd1.restored)!!
        assertEquals(6000, EditingDocuments.sequenceDurationMs(fwd2.restored))
        assertNull(EditHistory.redo(fwd2.undo, fwd2.redo, fwd2.restored))
        // New op clears redo and keeps undo bounded.
        var limited = emptyList<JsonObject>()
        for (i in 1..60) limited = EditHistory.push(limited, d0, limit = 40)
        assertEquals(40, limited.size)
        assertEquals(listOf(d0), EditHistory.push(emptyList(), d0))
    }

    // --- P16: add_audio / generated audio assets -------------------------------------------

    private fun trackContaining(doc: JsonObject, itemId: String): JsonObject? =
        tracksOf(doc).firstOrNull { track ->
            (track.arrVal("items") ?: JsonArray(emptyList())).any { (it as? JsonObject)?.strVal("id") == itemId }
        }

    @Test
    fun addAudioPlacesOnFreeTrackAndOverflowsToNewAudioTrack() {
        val timeline = WorkingTimeline(project.id, initialDoc(includeAudio = true))
        val a1Id = tracksOf(timeline.doc).first { it.strVal("type") == "audio" }.strVal("id")!!

        val first = timeline.addAudioToFreeTrack(audioAssetId, timelineStartMs = 0, createdBy = "user")
        assertEquals(8000, EditingDocuments.itemDurationMs(first))
        assertEquals(8000, first.objVal("source")?.intVal("out_ms"))
        assertEquals(0, first.objVal("source")?.intVal("in_ms"))
        assertEquals("user", first.objVal("provenance")?.strVal("created_by"))
        assertEquals(a1Id, trackContaining(timeline.doc, first.strVal("id")!!)?.strVal("id"))

        // Overlapping range cannot fit on A1 -> a second audio track (A2) is created.
        val second = timeline.addAudioToFreeTrack(audioAssetId, timelineStartMs = 4000, createdBy = "user")
        val audioTracks = tracksOf(timeline.doc).filter { it.strVal("type") == "audio" }
        assertEquals(2, audioTracks.size)
        val a2 = audioTracks.first { it.strVal("id") != a1Id }
        assertEquals("A2", a2.strVal("name"))
        assertEquals(a2.strVal("id"), trackContaining(timeline.doc, second.strVal("id")!!)?.strVal("id"))
        assertEquals(12000, second.intVal("timeline_start_ms")!! + EditingDocuments.itemDurationMs(second))

        // Adjacent placement (A1 ends at 8000) fits A1 again without creating A3.
        val third = timeline.addAudioToFreeTrack(audioAssetId, timelineStartMs = 8000, createdBy = "user")
        assertEquals(2, tracksOf(timeline.doc).count { it.strVal("type") == "audio" })
        assertEquals(a1Id, trackContaining(timeline.doc, third.strVal("id")!!)?.strVal("id"))
        assertEquals(2, itemsOfTrack(timeline.doc, "audio").count { trackContaining(timeline.doc, it.strVal("id")!!)?.strVal("id") == a1Id })
        assertEquals(16000, EditingDocuments.sequenceDurationMs(timeline.doc))
        val issues = EditingDocuments.validate(timeline.doc)
        assertTrue(issues.joinToString("；"), issues.isEmpty())
    }

    @Test
    fun addAudioSkipsLockedTrackClampsDurationAndRejectsInvalidInput() {
        val timeline = WorkingTimeline(project.id, initialDoc(includeAudio = true))
        val a1Id = tracksOf(timeline.doc).first { it.strVal("type") == "audio" }.strVal("id")!!
        timeline.setTrackState(a1Id, buildJsonObject { put("locked", true) })

        val clip = timeline.addAudioToFreeTrack(audioAssetId, timelineStartMs = 1000, durationMs = 999_999, createdBy = "user")
        assertEquals(8000, EditingDocuments.itemDurationMs(clip)) // clamped to asset duration
        val audioTracks = tracksOf(timeline.doc).filter { it.strVal("type") == "audio" }
        assertEquals(2, audioTracks.size)
        val createdTrackId = trackContaining(timeline.doc, clip.strVal("id")!!)?.strVal("id")
        assertTrue(createdTrackId != a1Id)
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        // Explicit shorter duration is honoured.
        val shortClip = timeline.addAudioToFreeTrack(audioAssetId, timelineStartMs = 20000, durationMs = 3000, createdBy = "user")
        assertEquals(3000, EditingDocuments.itemDurationMs(shortClip))
        assertEquals(3000, shortClip.objVal("source")?.intVal("out_ms"))

        // Muted/hidden tracks are still valid targets; only locked tracks are skipped.
        timeline.setTrackState(createdTrackId!!, buildJsonObject { put("muted", true); put("hidden", true) })
        val placed = timeline.addAudioToFreeTrack(audioAssetId, timelineStartMs = 30000, durationMs = 1000, createdBy = "user")
        assertEquals(createdTrackId, trackContaining(timeline.doc, placed.strVal("id")!!)?.strVal("id"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        expectEditingError("EDITING_VALIDATION_FAILED") {
            timeline.addAudioToFreeTrack(audioAssetId, timelineStartMs = -1)
        }
        expectEditingError("EDITING_VALIDATION_FAILED") {
            timeline.addAudioToFreeTrack(audioAssetId, timelineStartMs = 0, durationMs = 0)
        }
        expectEditingError("EDITING_OP_INVALID") { timeline.addAudioToFreeTrack(assetId, timelineStartMs = 0) }
        expectEditingError("EDITING_ASSET_NOT_FOUND") { timeline.addAudioToFreeTrack("ast_000000000000", timelineStartMs = 0) }
    }

    @Test
    fun addAudioRejectsUnknownAssetDuration() {
        val base = EditingDocuments.initialDocument(project, listOf(videoInfo, audioInfo.copy(durationMs = null)), now, "test")
        val timeline = WorkingTimeline(project.id, base)
        expectEditingError("EDITING_ASSET_DURATION_UNKNOWN") {
            timeline.addAudioToFreeTrack(audioAssetId, timelineStartMs = 0)
        }
    }

    @Test
    fun addAudioUndoRedoRestoresAudioTracksAndClips() {
        val timeline = WorkingTimeline(project.id, initialDoc(includeAudio = true))
        val before = timeline.doc
        timeline.addAudioToFreeTrack(audioAssetId, timelineStartMs = 0, createdBy = "user")
        timeline.addAudioToFreeTrack(audioAssetId, timelineStartMs = 4000, createdBy = "user")
        val after = timeline.doc
        assertEquals(2, tracksOf(after).count { it.strVal("type") == "audio" })
        assertEquals(
            2,
            tracksOf(after).filter { it.strVal("type") == "audio" }
                .sumOf { track -> (track.arrVal("items") ?: JsonArray(emptyList())).size },
        )

        val undo = EditHistory.push(emptyList(), before)
        val back = EditHistory.undo(undo, emptyList(), after)!!
        assertEquals(1, tracksOf(back.restored).count { it.strVal("type") == "audio" })
        assertTrue(itemsOfTrack(back.restored, "audio").isEmpty())

        val fwd = EditHistory.redo(back.undo, back.redo, back.restored)!!
        assertEquals(2, tracksOf(fwd.restored).count { it.strVal("type") == "audio" })
        assertEquals(
            2,
            tracksOf(fwd.restored).filter { it.strVal("type") == "audio" }
                .sumOf { track -> (track.arrVal("items") ?: JsonArray(emptyList())).size },
        )
        assertTrue(EditingDocuments.validate(fwd.restored).isEmpty())
    }

    @Test
    fun syncDocumentPreservesAudioDurationWhenIncomingAnalysisIsMissing() {
        val base = initialDoc(includeAudio = true)
        val audioAssetBefore = base.objVal("assets")!!.arrVal("items")!!
            .mapNotNull { it as? JsonObject }.first { it.strVal("id") == audioAssetId }
        assertEquals(8000, audioAssetBefore.objVal("source")?.objVal("probe")?.intVal("duration_ms"))
        assertEquals(8000, audioAssetBefore.objVal("analysis")?.intVal("duration_ms"))

        val incoming = listOf(videoInfo, audioInfo.copy(durationMs = null))
        val renamed = project.copy(name = "重命名")
        val synced = EditingDocuments.syncDocument(base, renamed, incoming, "2026-12-28T04:05:00.000Z", "test")
        val audioAsset = synced.objVal("assets")!!.arrVal("items")!!
            .mapNotNull { it as? JsonObject }.first { it.strVal("id") == audioAssetId }
        assertEquals(8000, audioAsset.objVal("source")?.objVal("probe")?.intVal("duration_ms"))
        assertEquals(8000, audioAsset.objVal("analysis")?.intVal("duration_ms"))
        assertEquals("missing", audioAsset.objVal("analysis")?.strVal("status"))

        // Unknown asset fields survive the merge and the duration is kept.
        val baseAssets = base.objVal("assets")!!
        val markedItems = baseAssets.arrVal("items")!!.map { element ->
            val obj = element as JsonObject
            if (obj.strVal("id") == audioAssetId) obj.withKey("custom_audio", JsonPrimitive("keep-audio")) else obj
        }
        val customDoc = base.withKey("assets", baseAssets.withKey("items", JsonArray(markedItems)))
        val merged = EditingDocuments.syncDocument(customDoc, project, incoming, "2026-12-28T04:05:00.000Z", "test")
        val mergedAudio = merged.objVal("assets")!!.arrVal("items")!!
            .mapNotNull { it as? JsonObject }.first { it.strVal("id") == audioAssetId }
        assertEquals("keep-audio", mergedAudio.strVal("custom_audio"))
        assertEquals(8000, mergedAudio.objVal("source")?.objVal("probe")?.intVal("duration_ms"))

        // A second sync with the same null incoming duration is a no-op (no assets revision bump).
        val again = EditingDocuments.syncDocument(synced, renamed, incoming, "2026-12-28T04:06:00.000Z", "test")
        assertTrue(again === synced)
    }

    @Test
    fun generatedAudioAssetWithDurationSupportsAddAudio() {
        val generatedMediaId = "media_eeeeeeeeeeee"
        val generatedAssetId = EditingDocuments.assetIdForMedia(generatedMediaId)
        val generatedInfo = AssetSyncInfo(
            mediaId = generatedMediaId,
            fileName = "配音-你好.wav",
            fileType = "audio",
            fileSize = 4096,
            relativePath = "assets/audio/配音-你好.wav",
            sha256 = "ghi",
            durationMs = 1500,
            analysisStatus = "missing",
            analysisRunId = null,
        )
        // Mirrors registerGeneratedAudioAsset: duration override synced while analysisStatus stays missing.
        val doc = EditingDocuments.syncDocument(
            initialDoc(includeAudio = true),
            project,
            listOf(videoInfo, audioInfo, generatedInfo),
            "2026-12-28T04:06:00.000Z",
            "test",
        )
        val asset = doc.objVal("assets")!!.arrVal("items")!!
            .mapNotNull { it as? JsonObject }.first { it.strVal("id") == generatedAssetId }
        assertEquals("audio", asset.strVal("type"))
        assertEquals(1500, asset.objVal("source")?.objVal("probe")?.intVal("duration_ms"))
        assertEquals(1500, asset.objVal("analysis")?.intVal("duration_ms"))
        assertEquals("missing", asset.objVal("analysis")?.strVal("status"))
        assertEquals(2, doc.objVal("assets")!!.intVal("revision"))

        val projection = EditingDocuments.projection(doc, null, false)
        val projectedAsset = (projection.arrVal("assets") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }.first { it.strVal("asset_id") == generatedAssetId }
        assertEquals(1500, projectedAsset.intVal("duration_ms"))

        val timeline = WorkingTimeline(project.id, doc)
        val clip = timeline.addAudioToFreeTrack(generatedAssetId, timelineStartMs = 0, createdBy = "user")
        assertEquals(1500, EditingDocuments.itemDurationMs(clip))
        assertEquals("配音-你好.wav", clip.strVal("name"))
        val issues = EditingDocuments.validate(timeline.doc)
        assertTrue(issues.joinToString("；"), issues.isEmpty())
    }
}

private fun JsonObject.withTextKey(key: String, value: String): JsonObject =
    JsonObject(this + (key to JsonPrimitive(value)))
