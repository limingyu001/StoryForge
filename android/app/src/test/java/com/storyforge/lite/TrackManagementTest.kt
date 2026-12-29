package com.storyforge.lite

import com.storyforge.lite.data.ProjectRecord
import com.storyforge.lite.editing.AssetSyncInfo
import com.storyforge.lite.editing.EditingDocuments
import com.storyforge.lite.editing.EditingException
import com.storyforge.lite.editing.WorkingTimeline
import com.storyforge.lite.editing.arrVal
import com.storyforge.lite.editing.intVal
import com.storyforge.lite.editing.strVal
import com.storyforge.lite.editing.withKey
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

class TrackManagementTest {
    private val now = "2026-12-29T09:00:00.000Z"
    private val project = ProjectRecord("project_aaaaaaaaaaaa", "轨道测试", "uploaded", "portrait", null, now, now)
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

    private fun initialDoc(): JsonObject = EditingDocuments.initialDocument(project, listOf(videoInfo), now, "test")

    private fun expectEditingError(code: String, block: () -> Unit) {
        try {
            block()
            fail("expected EditingException $code")
        } catch (error: EditingException) {
            assertEquals(code, error.code)
        }
    }

    private fun sequenceOf(doc: JsonObject): JsonObject = doc.arrVal("sequences")!![0] as JsonObject

    private fun tracksOf(doc: JsonObject): List<JsonObject> =
        sequenceOf(doc).arrVal("tracks")!!.map { it as JsonObject }

    @Test
    fun deleteEmptyTrackRulesReindexAndLockedRejection() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        // Default V1/A1 cannot be deleted as last tracks of their type.
        val videoTrackId = tracksOf(timeline.doc).first { it.strVal("type") == "video" }.strVal("id")!!
        val audioTrackId = tracksOf(timeline.doc).first { it.strVal("type") == "audio" }.strVal("id")!!
        expectEditingError("EDITING_VALIDATION_FAILED") { timeline.deleteTrack(videoTrackId) }
        expectEditingError("EDITING_VALIDATION_FAILED") { timeline.deleteTrack(audioTrackId) }
        expectEditingError("EDITING_TRACK_NOT_FOUND") { timeline.deleteTrack("trk_000000000000") }

        // Overlay tracks are optional: adding one then deleting it works.
        val overlay = timeline.addTrack("overlay")
        val overlayId = overlay.strVal("id")!!
        timeline.deleteTrack(overlayId)
        assertTrue(tracksOf(timeline.doc).none { it.strVal("id") == overlayId })
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        // Encrypted/tracked non-empty track cannot be deleted.
        val clip = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 2000, timelineStartMs = 0, createdBy = "user")
        expectEditingError("EDITING_VALIDATION_FAILED") { timeline.deleteTrack(videoTrackId) }

        // Additional audio track: delete when empty, remaining peer reindexed per type.
        val audio2 = timeline.addTrack("audio")
        val audio2Id = audio2.strVal("id")!!
        timeline.setTrackState(audio2Id, buildJsonObject { put("locked", true) })
        expectEditingError("EDITING_TRACK_LOCKED") { timeline.deleteTrack(audio2Id) }
        timeline.setTrackState(audio2Id, buildJsonObject { put("locked", false) })
        timeline.deleteTrack(audio2Id)
        val audioPeers = tracksOf(timeline.doc).filter { it.strVal("type") == "audio" }
        assertEquals(1, audioPeers.size)
        assertEquals(0, audioPeers[0].intVal("index"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        assertEquals(clip.strVal("id"), timeline.findItem(clip.strVal("id")!!)?.strVal("id"))
    }

    @Test
    fun videoCrossTrackMoveRemainsBlockedUntilMultiVideoCompositionExists() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val clip = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 3000, timelineStartMs = 0, createdBy = "user")
        val clipId = clip.strVal("id")!!
        val video2 = timeline.addTrack("video")
        val video2Id = video2.strVal("id")!!
        val before = timeline.doc
        expectEditingError("EDITING_OPERATION_UNSUPPORTED") {
            timeline.moveItemToTrack(clipId, video2Id, 0)
        }
        // Mutation is atomic: document stays unchanged after rejection.
        assertEquals(before.toString(), timeline.doc.toString())
        val subtitle = timeline.addTrack("subtitle")
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        assertTrue(subtitle.strVal("type") == "subtitle")
    }
}
