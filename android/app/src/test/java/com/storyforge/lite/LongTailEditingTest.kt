package com.storyforge.lite

import com.storyforge.lite.data.ProjectRecord
import com.storyforge.lite.editing.AssetSyncInfo
import com.storyforge.lite.editing.EditHistory
import com.storyforge.lite.editing.EditingDocuments
import com.storyforge.lite.editing.EditingException
import com.storyforge.lite.editing.WorkingTimeline
import com.storyforge.lite.editing.arrVal
import com.storyforge.lite.editing.boolVal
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
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

class LongTailEditingTest {
    private val now = "2026-12-29T06:00:00.000Z"
    private val project = ProjectRecord("project_aaaaaaaaaaaa", "长尾测试", "uploaded", "portrait", null, now, now)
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
    private val imageMediaId = "media_eeeeeeeeeeee"
    private val imageAssetId = EditingDocuments.assetIdForMedia(imageMediaId)
    private val imageInfo = AssetSyncInfo(
        mediaId = imageMediaId,
        fileName = "sticker.png",
        fileType = "image",
        fileSize = 512,
        relativePath = "source/sticker.png",
        sha256 = "ghi",
        durationMs = null,
        analysisStatus = "missing",
        analysisRunId = null,
    )

    private fun initialDoc(includeAudio: Boolean = false, includeImage: Boolean = false): JsonObject {
        val assets = ArrayList<AssetSyncInfo>()
        assets.add(videoInfo)
        if (includeAudio) assets.add(audioInfo)
        if (includeImage) assets.add(imageInfo)
        return EditingDocuments.initialDocument(project, assets, now, "test")
    }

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

    private fun trackById(doc: JsonObject, trackId: String): JsonObject =
        tracksOf(doc).first { it.strVal("id") == trackId }

    private fun itemsOfTrack(doc: JsonObject, type: String): List<JsonObject> =
        tracksOf(doc).firstOrNull { it.strVal("type") == type }?.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()

    private fun itemsOfTrackById(doc: JsonObject, trackId: String): List<JsonObject> =
        trackById(doc, trackId).arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()

    private fun sequenceOf(doc: JsonObject): JsonObject = doc.arrVal("sequences")!![0] as JsonObject

    private fun replaceSequence(doc: JsonObject, transform: (JsonObject) -> JsonObject): JsonObject {
        val sequences = doc.arrVal("sequences")!!
        val seq = transform(sequences[0] as JsonObject)
        return doc.withKey("sequences", JsonArray(sequences.mapIndexed { index, element -> if (index == 0) seq else element }))
    }

    @Test
    fun markersCrudProjectionAndValidation() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val clip = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 4000, timelineStartMs = 0, createdBy = "user")
        val clipId = clip.strVal("id")!!
        val first = timeline.addMarker(1500, "开场", "red", "注意节奏", clipId)
        val markerId = first.strVal("id")!!
        assertTrue(Regex("^mkr_[a-f0-9]{12}$").matches(markerId))
        assertEquals(1500, first.intVal("time_ms"))
        assertEquals("red", first.strVal("color"))
        assertEquals("注意节奏", first.strVal("note"))
        assertEquals(clipId, first.strVal("item_id"))
        assertNotNull(first.strVal("created_at"))
        val second = timeline.addMarker(500)
        assertEquals("标记", second.strVal("name"))
        assertEquals("yellow", second.strVal("color"))
        assertNull(second.strVal("item_id"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        val projection = EditingDocuments.projection(timeline.doc, null, false)
        val markers = projection.objVal("sequence")?.arrVal("markers")!!
        assertEquals(2, markers.size)
        assertEquals(500, (markers[0] as JsonObject).intVal("time_ms"))
        assertEquals(markerId, (markers[1] as JsonObject).strVal("id"))
        assertEquals("注意节奏", (markers[1] as JsonObject).strVal("note"))

        // Unknown marker fields survive updates and validation.
        val patched = replaceSequence(timeline.doc) { seq ->
            val markers = seq.arrVal("markers")!!.map { element ->
                val marker = element as JsonObject
                if (marker.strVal("id") == markerId) marker.withKey("custom_marker", JsonPrimitive("keep")) else marker
            }
            seq.withKey("markers", JsonArray(markers))
        }
        assertTrue(EditingDocuments.validate(patched).isEmpty())
        val working = WorkingTimeline(project.id, patched)
        val updated = working.updateMarker(
            markerId,
            buildJsonObject {
                put("name", "改名")
                put("color", "green")
                put("time_ms", 2000)
                put("note", JsonNull)
                put("item_id", JsonNull)
            },
        )
        assertEquals("改名", updated.strVal("name"))
        assertEquals("green", updated.strVal("color"))
        assertEquals(2000, updated.intVal("time_ms"))
        assertEquals("keep", updated.strVal("custom_marker"))
        assertEquals(JsonNull, updated["note"])
        assertEquals(JsonNull, updated["item_id"])
        assertTrue(EditingDocuments.validate(working.doc).isEmpty())

        expectEditingError("EDITING_MARKER_NOT_FOUND") { working.updateMarker("mkr_000000000000", buildJsonObject { put("name", "x") }) }
        expectEditingError("EDITING_VALIDATION_FAILED") { working.addMarker(-1, "负时间") }
        expectEditingError("EDITING_VALIDATION_FAILED") { working.addMarker(100, "x".repeat(81)) }
        expectEditingError("EDITING_VALIDATION_FAILED") { working.addMarker(100, "名称", "pink") }
        expectEditingError("EDITING_ITEM_NOT_FOUND") { working.addMarker(100, "名称", itemId = "itm_000000000000") }
        working.removeMarker(markerId)
        assertTrue(EditingDocuments.validate(working.doc).isEmpty())
        assertEquals(1, sequenceOf(working.doc).arrVal("markers")!!.size)
        expectEditingError("EDITING_MARKER_NOT_FOUND") { working.removeMarker(markerId) }

        // Undo/redo snapshots restore markers.
        val before = timeline.doc
        val after = working.doc
        val step = EditHistory.undo(listOf(before), emptyList(), after)!!
        assertEquals(2, sequenceOf(step.restored).arrVal("markers")!!.size)
        val redone = EditHistory.redo(step.undo, step.redo, step.restored)!!
        assertEquals(1, sequenceOf(redone.restored).arrVal("markers")!!.size)

        // Validation rejects malformed markers.
        fun invalid(transform: (JsonArray) -> JsonArray): List<String> {
            val base = timeline.doc
            val bad = replaceSequence(base) { seq -> seq.withKey("markers", transform(seq.arrVal("markers")!!)) }
            return EditingDocuments.validate(bad)
        }
        assertTrue(invalid { JsonArray(listOf(buildJsonObject { put("id", "mkr_000000000001"); put("time_ms", -1); put("name", "x"); put("created_at", now) })) }.isNotEmpty())
        assertTrue(invalid { JsonArray(listOf(buildJsonObject { put("id", "mkr_000000000002"); put("time_ms", 0); put("name", " "); put("created_at", now) })) }.isNotEmpty())
        assertTrue(invalid { JsonArray(listOf(buildJsonObject { put("id", "mkr_000000000003"); put("time_ms", 0); put("name", "x"); put("color", "pink"); put("created_at", now) })) }.isNotEmpty())
        assertTrue(invalid { JsonArray(listOf(buildJsonObject { put("id", "bad"); put("time_ms", 0); put("name", "x"); put("created_at", now) })) }.isNotEmpty())
        assertTrue(invalid { JsonArray(listOf(buildJsonObject { put("id", "mkr_000000000004"); put("time_ms", 0); put("name", "x"); put("note", 5); put("created_at", now) })) }.isNotEmpty())
        assertTrue(invalid { JsonArray(listOf(buildJsonObject { put("id", "mkr_000000000005"); put("time_ms", 0); put("name", "x") })) }.isNotEmpty())
        assertTrue(invalid { JsonArray(listOf(JsonPrimitive("bad"))) }.isNotEmpty())
    }

    @Test
    fun trackStatePatchesPreserveUnknownAndLockBlocksEdits() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val videoTrack = EditingDocuments.videoTrack(timeline.doc)!!
        val videoTrackId = videoTrack.strVal("id")!!
        val seeded = replaceSequence(timeline.doc) { seq ->
            val tracks = seq.arrVal("tracks")!!.map { element ->
                val track = element as JsonObject
                if (track.strVal("id") == videoTrackId) {
                    track.withKey(
                        "state",
                        buildJsonObject {
                            put("locked", false)
                            put("muted", false)
                            put("solo", false)
                            put("hidden", false)
                            put("custom_state", JsonPrimitive("keep-state"))
                        },
                    )
                } else track
            }
            seq.withKey("tracks", JsonArray(tracks))
        }
        val working = WorkingTimeline(project.id, seeded)
        assertTrue(EditingDocuments.validate(working.doc).isEmpty())
        val state = working.setTrackState(
            videoTrackId,
            buildJsonObject {
                put("muted", true)
                put("solo", true)
                put("hidden", true)
                put("locked", true)
            },
        )
        assertEquals(true, state.boolVal("muted"))
        assertEquals(true, state.boolVal("solo"))
        assertEquals(true, state.boolVal("hidden"))
        assertEquals(true, state.boolVal("locked"))
        assertEquals("keep-state", state.strVal("custom_state"))
        val projected = EditingDocuments.projection(working.doc, null, false)
        val projectedTrack = projected.objVal("sequence")!!.arrVal("tracks")!!
            .map { it as JsonObject }
            .first { it.strVal("id") == videoTrackId }
        assertEquals(true, projectedTrack.objVal("state")?.boolVal("hidden"))
        assertEquals("keep-state", projectedTrack.objVal("state")?.strVal("custom_state"))
        assertTrue(EditingDocuments.validate(working.doc).isEmpty())

        // Locked track blocks clip edits but can still be unlocked.
        expectEditingError("EDITING_TRACK_LOCKED") {
            working.addClip(assetId, sourceInMs = 0, sourceOutMs = 1000, timelineStartMs = 0, createdBy = "user")
        }
        working.setTrackState(videoTrackId, buildJsonObject { put("locked", false) })
        val clip = working.addClip(assetId, sourceInMs = 0, sourceOutMs = 1000, timelineStartMs = 0, createdBy = "user")
        assertNotNull(clip)

        expectEditingError("EDITING_OP_INVALID") { working.setTrackState(videoTrackId, buildJsonObject { put("muted", "yes") }) }
        expectEditingError("EDITING_OP_INVALID") { working.setTrackState(videoTrackId, buildJsonObject { }) }
        expectEditingError("EDITING_TRACK_NOT_FOUND") { working.setTrackState("trk_000000000000", buildJsonObject { put("muted", true) }) }

        val badStateDoc = replaceSequence(working.doc) { seq ->
            val tracks = seq.arrVal("tracks")!!.map { element ->
                val track = element as JsonObject
                if (track.strVal("id") == videoTrackId) {
                    track.withKey("state", buildJsonObject { put("muted", JsonPrimitive("true")) })
                } else track
            }
            seq.withKey("tracks", JsonArray(tracks))
        }
        assertTrue(EditingDocuments.validate(badStateDoc).isNotEmpty())
    }

    @Test
    fun duplicateAndPasteSupportAfterEndAtPlacements() {
        val timeline = WorkingTimeline(project.id, initialDoc(includeAudio = true))
        val a = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 2000, timelineStartMs = 0, createdBy = "user")
        val b = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 2000, timelineStartMs = 2000, createdBy = "user")
        val aId = a.strVal("id")!!
        timeline.addText(
            buildJsonObject { put("content", "系统字幕"); put("timeline_start_ms", 2500); put("duration_ms", 1000) },
            createdBy = "system",
        )
        // Add unknown item/source/effect fields.
        val patched = replaceSequence(timeline.doc) { seq ->
            val tracks = seq.arrVal("tracks")!!.map { trackEl ->
                val track = trackEl as JsonObject
                val items = track.arrVal("items") ?: return@map track
                val nextItems = items.map { itemEl ->
                    val item = itemEl as JsonObject
                    if (item.strVal("id") != aId) item
                    else item.withKeys(
                        mapOf(
                            "custom_item" to JsonPrimitive("keep-item"),
                            "effects" to JsonArray(
                                listOf(
                                    buildJsonObject {
                                        put("id", "fx_000000000001")
                                        put("type", "mono")
                                        put("enabled", true)
                                        put("params", buildJsonObject { put("strength", buildJsonObject { put("mode", "static"); put("value", 1.0) }) })
                                    },
                                ),
                            ),
                        ),
                    )
                }
                track.withKey("items", JsonArray(nextItems))
            }
            seq.withKey("tracks", JsonArray(tracks))
        }
        val working = WorkingTimeline(project.id, patched)
        val after = working.duplicateItem(aId)
        assertEquals(2000, after.intVal("timeline_start_ms"))
        assertEquals("keep-item", after.strVal("custom_item"))
        val dupEffectId = (after.arrVal("effects")!![0] as JsonObject).strVal("id")!!
        assertNotEquals("fx_000000000001", dupEffectId)
        assertTrue(Regex("^fx_[a-f0-9]{12}$").matches(dupEffectId))
        assertEquals("keep-item", (itemsOfTrackById(working.doc, trackById(working.doc, workVideoTrackId(working.doc)).strVal("id")!!).first { it.strVal("id") == aId }).strVal("custom_item"))
        // Following clip shifted and system subtitle stays valid.
        assertEquals(4000, itemsOfTrack(working.doc, "video").first { it.strVal("id") == b.strVal("id") }.intVal("timeline_start_ms"))
        assertTrue(EditingDocuments.validate(working.doc).isEmpty())

        // placement=end appends after last item without shifting existing clips.
        val fresh = WorkingTimeline(project.id, initialDoc())
        val x = fresh.addClip(assetId, sourceInMs = 0, sourceOutMs = 2000, timelineStartMs = 0, createdBy = "user")
        val y = fresh.addClip(assetId, sourceInMs = 0, sourceOutMs = 2000, timelineStartMs = 2000, createdBy = "user")
        val endCopy = fresh.duplicateItem(x.strVal("id")!!, placement = "end")
        assertEquals(4000, endCopy.intVal("timeline_start_ms"))
        assertEquals(2000, itemsOfTrack(fresh.doc, "video").first { it.strVal("id") == y.strVal("id") }.intVal("timeline_start_ms"))
        assertTrue(EditingDocuments.validate(fresh.doc).isEmpty())

        // Multi-video-track compositing is P19: video clips cannot move to a non-first visible video track.
        val v2 = fresh.addTrack("video")
        val v2Id = v2.strVal("id")!!
        val originalVideoId = workVideoTrackId(fresh.doc)
        expectEditingError("EDITING_OPERATION_UNSUPPORTED") {
            fresh.duplicateItem(x.strVal("id")!!, placement = "at", targetTrackId = v2Id, timelineStartMs = 500)
        }
        // Hiding the first video track makes V2 the first visible video track, so the target is renderable.
        fresh.setTrackState(originalVideoId, buildJsonObject { put("hidden", true) })
        val atCopy = fresh.duplicateItem(x.strVal("id")!!, placement = "at", targetTrackId = v2Id, timelineStartMs = 500)
        assertEquals(500, atCopy.intVal("timeline_start_ms"))
        assertEquals(1, itemsOfTrackById(fresh.doc, v2Id).size)
        assertEquals(3, itemsOfTrackById(fresh.doc, workVideoTrackId(fresh.doc)).size)
        val pasted = fresh.pasteItem(x.strVal("id")!!, placement = "at", timelineStartMs = 6000)
        assertEquals(6000, pasted.intVal("timeline_start_ms"))
        assertTrue(EditingDocuments.validate(fresh.doc).isEmpty())

        expectEditingError("EDITING_OP_INVALID") { fresh.duplicateItem(x.strVal("id")!!, placement = "at") }
        expectEditingError("EDITING_OP_INVALID") { fresh.duplicateItem(x.strVal("id")!!, placement = "bogus") }
        expectEditingError("EDITING_ITEM_OVERLAP") { fresh.duplicateItem(x.strVal("id")!!, placement = "at", timelineStartMs = 1000) }
        val audioTrackId = tracksOf(fresh.doc).first { it.strVal("type") == "audio" }.strVal("id")!!
        expectEditingError("EDITING_TRACK_TYPE_MISMATCH") {
            fresh.duplicateItem(x.strVal("id")!!, placement = "at", targetTrackId = audioTrackId, timelineStartMs = 0)
        }
        fresh.setTrackState(v2Id, buildJsonObject { put("locked", true) })
        expectEditingError("EDITING_TRACK_LOCKED") {
            fresh.duplicateItem(x.strVal("id")!!, placement = "at", targetTrackId = v2Id, timelineStartMs = 0)
        }
        expectEditingError("EDITING_ITEM_NOT_FOUND") { fresh.pasteItem("itm_000000000000", timelineStartMs = 0) }
    }

    private fun workVideoTrackId(doc: JsonObject): String =
        tracksOf(doc).first { it.strVal("type") == "video" }.strVal("id")!!

    @Test
    fun moveSupportsPreciseStartAndCrossTrack() {
        val timeline = WorkingTimeline(project.id, initialDoc(includeAudio = true))
        val a = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 2000, timelineStartMs = 0, createdBy = "user")
        val b = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 2000, timelineStartMs = 4000, createdBy = "user")
        val v1 = workVideoTrackId(timeline.doc)
        val aId = a.strVal("id")!!
        // Same-track precise move into the gap used to self-overlap; now it succeeds.
        val moved = timeline.moveItemToTrack(aId, v1, 2000, "user")
        assertEquals(2000, moved.intVal("timeline_start_ms"))
        assertEquals("user", moved.objVal("provenance")?.strVal("updated_by"))
        assertEquals(4000, itemsOfTrack(timeline.doc, "video").first { it.strVal("id") == b.strVal("id") }.intVal("timeline_start_ms"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        expectEditingError("EDITING_ITEM_OVERLAP") { timeline.moveItemToTrack(aId, v1, 3000) }
        expectEditingError("EDITING_VALIDATION_FAILED") { timeline.moveItemToTrack(aId, v1, -1) }
        timeline.moveItemToTrack(aId, v1, 6000)
        assertEquals(6000, itemsOfTrack(timeline.doc, "video").first { it.strVal("id") == aId }.intVal("timeline_start_ms"))

        // Video clips cannot move to another visible video track (multi-video compositing is P19).
        val extraVideo = timeline.addTrack("video")
        expectEditingError("EDITING_OPERATION_UNSUPPORTED") {
            timeline.moveItemToTrack(aId, extraVideo.strVal("id")!!, 0)
        }

        // Cross-track audio move and type checks.
        val bgm = timeline.addClip(audioAssetId, sourceInMs = 0, sourceOutMs = 3000, timelineStartMs = 0, createdBy = "user")
        val a2 = timeline.addTrack("audio")
        val a2Id = a2.strVal("id")!!
        timeline.moveItemToTrack(bgm.strVal("id")!!, a2Id, 1000)
        assertEquals(0, itemsOfTrack(timeline.doc, "audio").count { it.strVal("id") == bgm.strVal("id") })
        assertEquals(1, itemsOfTrackById(timeline.doc, a2Id).size)
        assertEquals(1000, itemsOfTrackById(timeline.doc, a2Id).first().intVal("timeline_start_ms"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        expectEditingError("EDITING_TRACK_TYPE_MISMATCH") { timeline.moveItemToTrack(aId, a2Id, 0) }
        expectEditingError("EDITING_TRACK_TYPE_MISMATCH") { timeline.moveItemToTrack(bgm.strVal("id")!!, v1, 0) }
        timeline.setTrackState(a2Id, buildJsonObject { put("locked", true) })
        expectEditingError("EDITING_TRACK_LOCKED") { timeline.moveItemToTrack(bgm.strVal("id")!!, a2Id, 2000) }
        expectEditingError("EDITING_TRACK_LOCKED") { timeline.moveItemToTrack(bgm.strVal("id")!!, v1, 0) }
    }

    @Test
    fun deleteRippleScopesShiftRequestedTracks() {
        // Track-scoped ripple keeps other tracks fixed (system subtitle shifts); lift shifts nothing.
        val liftTimeline = WorkingTimeline(project.id, initialDoc())
        val la = liftTimeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 2000, timelineStartMs = 0, createdBy = "user")
        val lb = liftTimeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 2000, timelineStartMs = 2000, createdBy = "user")
        liftTimeline.deleteItem(la.strVal("id")!!, "lift")
        assertEquals(2000, itemsOfTrack(liftTimeline.doc, "video").first { it.strVal("id") == lb.strVal("id") }.intVal("timeline_start_ms"))
        assertTrue(EditingDocuments.validate(liftTimeline.doc).isEmpty())

        val trackTimeline = WorkingTimeline(project.id, initialDoc(includeAudio = true, includeImage = true))
        val ta = trackTimeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 2000, timelineStartMs = 0, createdBy = "user")
        val tb = trackTimeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 2000, timelineStartMs = 2000, createdBy = "user")
        val tAudio = trackTimeline.addClip(audioAssetId, sourceInMs = 0, sourceOutMs = 2000, timelineStartMs = 3000, createdBy = "user")
        val tSticker = trackTimeline.addOverlay(imageAssetId, timelineStartMs = 3000, durationMs = 1000, createdBy = "user")
        val tUser = trackTimeline.addText(
            buildJsonObject { put("content", "用户字幕"); put("timeline_start_ms", 2500); put("duration_ms", 400) },
            createdBy = "user",
        )
        val tSys = trackTimeline.addText(
            buildJsonObject { put("content", "系统字幕"); put("timeline_start_ms", 3000); put("duration_ms", 400) },
            createdBy = "system",
        )
        val info = trackTimeline.deleteItem(ta.strVal("id")!!, "ripple", "track")
        assertEquals("track", info.strVal("ripple_scope"))
        assertEquals(0, itemsOfTrack(trackTimeline.doc, "video").first { it.strVal("id") == tb.strVal("id") }.intVal("timeline_start_ms"))
        assertEquals(3000, itemsOfTrack(trackTimeline.doc, "audio").first { it.strVal("id") == tAudio.strVal("id") }.intVal("timeline_start_ms"))
        assertEquals(3000, itemsOfTrack(trackTimeline.doc, "overlay").first { it.strVal("id") == tSticker.strVal("id") }.intVal("timeline_start_ms"))
        assertEquals(2500, itemsOfTrack(trackTimeline.doc, "subtitle").first { it.strVal("id") == tUser.strVal("id") }.intVal("timeline_start_ms"))
        assertEquals(1000, itemsOfTrack(trackTimeline.doc, "subtitle").first { it.strVal("id") == tSys.strVal("id") }.intVal("timeline_start_ms"))
        assertTrue(EditingDocuments.validate(trackTimeline.doc).isEmpty())

        // All-track ripple shifts non-system items on every other track starting at/after removedEnd.
        val allTimeline = WorkingTimeline(project.id, initialDoc(includeAudio = true, includeImage = true))
        val aa = allTimeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 2000, timelineStartMs = 0, createdBy = "user")
        val ab = allTimeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 2000, timelineStartMs = 2000, createdBy = "user")
        val aAudio = allTimeline.addClip(audioAssetId, sourceInMs = 0, sourceOutMs = 2000, timelineStartMs = 3000, createdBy = "user")
        val aSticker = allTimeline.addOverlay(imageAssetId, timelineStartMs = 3000, durationMs = 1000, createdBy = "user")
        val aUser = allTimeline.addText(
            buildJsonObject { put("content", "用户字幕"); put("timeline_start_ms", 2500); put("duration_ms", 400) },
            createdBy = "user",
        )
        val aSys = allTimeline.addText(
            buildJsonObject { put("content", "系统字幕"); put("timeline_start_ms", 3000); put("duration_ms", 400) },
            createdBy = "system",
        )
        val allInfo = allTimeline.deleteItem(aa.strVal("id")!!, "ripple", "all")
        assertEquals("all", allInfo.strVal("ripple_scope"))
        assertEquals(0, itemsOfTrack(allTimeline.doc, "video").first { it.strVal("id") == ab.strVal("id") }.intVal("timeline_start_ms"))
        assertEquals(1000, itemsOfTrack(allTimeline.doc, "audio").first { it.strVal("id") == aAudio.strVal("id") }.intVal("timeline_start_ms"))
        assertEquals(1000, itemsOfTrack(allTimeline.doc, "overlay").first { it.strVal("id") == aSticker.strVal("id") }.intVal("timeline_start_ms"))
        assertEquals(500, itemsOfTrack(allTimeline.doc, "subtitle").first { it.strVal("id") == aUser.strVal("id") }.intVal("timeline_start_ms"))
        assertEquals(1000, itemsOfTrack(allTimeline.doc, "subtitle").first { it.strVal("id") == aSys.strVal("id") }.intVal("timeline_start_ms"))
        assertTrue(EditingDocuments.validate(allTimeline.doc).isEmpty())

        // System subtitle overlapping the removed range is dropped.
        val dropTimeline = WorkingTimeline(project.id, initialDoc())
        val da = dropTimeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 2000, timelineStartMs = 0, createdBy = "user")
        dropTimeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 2000, timelineStartMs = 2000, createdBy = "user")
        val dropped = dropTimeline.addText(
            buildJsonObject { put("content", "区间内"); put("timeline_start_ms", 500); put("duration_ms", 400) },
            createdBy = "system",
        )
        dropTimeline.deleteItem(da.strVal("id")!!, "ripple")
        assertTrue(itemsOfTrack(dropTimeline.doc, "subtitle").none { it.strVal("id") == dropped.strVal("id") })
        assertTrue(EditingDocuments.validate(dropTimeline.doc).isEmpty())
    }

    @Test
    fun preciseSourceTrimSequenceAndProjectionDefaults() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val clip = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 6000, timelineStartMs = 0, createdBy = "user")
        val clipId = clip.strVal("id")!!
        timeline.trimClip(clipId, sourceInMs = 1000, edge = "left")
        val right = timeline.trimClip(clipId, sourceOutMs = 4000, edge = "right")
        assertEquals(1000, right.objVal("source")?.intVal("in_ms"))
        assertEquals(4000, right.objVal("source")?.intVal("out_ms"))
        assertEquals(3000, EditingDocuments.itemDurationMs(right))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        val projection = EditingDocuments.projection(timeline.doc, null, false)
        val track = projection.objVal("sequence")!!.arrVal("tracks")!!.map { it as JsonObject }.first { it.strVal("type") == "video" }
        val state = track.objVal("state")!!
        assertFalse(state.boolVal("locked") ?: true)
        assertFalse(state.boolVal("muted") ?: true)
        assertFalse(state.boolVal("solo") ?: true)
        assertFalse(state.boolVal("hidden") ?: true)
    }

    @Test
    fun preciseTrimWorksWhenAssetDurationUnknown() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val clip = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 3000, timelineStartMs = 0, createdBy = "user")
        val clipId = clip.strVal("id")!!
        val assets = timeline.doc.objVal("assets")!!
        val items = assets.arrVal("items")!!.map { element ->
            val asset = element as JsonObject
            val source = asset.objVal("source")!!
            val probe = source.objVal("probe")!!.withKey("duration_ms", JsonNull)
            val analysis = asset.objVal("analysis")!!.withKey("duration_ms", JsonNull)
            asset.withKeys(
                mapOf(
                    "source" to source.withKey("probe", probe),
                    "analysis" to analysis,
                ),
            )
        }
        val patched = timeline.doc.withKey("assets", assets.withKey("items", JsonArray(items)))
        val working = WorkingTimeline(project.id, patched)
        working.trimClip(clipId, sourceInMs = 500, edge = "left")
        val right = working.trimClip(clipId, sourceOutMs = 2500, edge = "right")
        assertEquals(500, right.objVal("source")?.intVal("in_ms"))
        assertEquals(2500, right.objVal("source")?.intVal("out_ms"))
        assertEquals(2000, EditingDocuments.itemDurationMs(right))
        assertTrue(EditingDocuments.validate(working.doc).isEmpty())
    }
}
