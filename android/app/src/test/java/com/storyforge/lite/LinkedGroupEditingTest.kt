package com.storyforge.lite

import com.storyforge.lite.data.ProjectRecord
import com.storyforge.lite.editing.AssetSyncInfo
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
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

class LinkedGroupEditingTest {
    private val now = "2026-12-29T08:00:00.000Z"
    private val project = ProjectRecord("project_aaaaaaaaaaaa", "联动测试", "uploaded", "portrait", null, now, now)
    private val videoMediaId = "media_bbbbbbbbbbbb"
    private val videoAssetId = EditingDocuments.assetIdForMedia(videoMediaId)
    private val videoInfo = AssetSyncInfo(
        mediaId = videoMediaId,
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

    private fun initialDoc(includeAudio: Boolean = true): JsonObject =
        EditingDocuments.initialDocument(project, if (includeAudio) listOf(videoInfo, audioInfo) else listOf(videoInfo), now, "test")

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

    private fun trackByType(doc: JsonObject, type: String): JsonObject =
        tracksOf(doc).first { it.strVal("type") == type }

    private fun itemsOf(doc: JsonObject, type: String): List<JsonObject> =
        trackByType(doc, type).arrVal("items")!!.map { it as JsonObject }

    private fun groupsOf(doc: JsonObject): List<JsonObject> =
        sequenceOf(doc).arrVal("linked_groups")?.map { it as JsonObject } ?: emptyList()

    private fun newLinked(): Triple<WorkingTimeline, String, String> {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val clip = timeline.addClip(videoAssetId, sourceInMs = 0, sourceOutMs = 4000, timelineStartMs = 0, createdBy = "user")
        val videoId = clip.strVal("id")!!
        val twin = timeline.createLinkedAudio(videoId, createdBy = "user")
        return Triple(timeline, videoId, twin.strVal("id")!!)
    }

    @Test
    fun createLinkedAudioAddsAudioTwinGroupAndProjection() {
        val (timeline, videoId, twinId) = newLinked()
        assertTrue(Regex("^lnk_[a-f0-9]{12}$").matches(groupsOf(timeline.doc).single().strVal("id")!!))
        val group = groupsOf(timeline.doc).single()
        assertEquals("av", group.strVal("type"))
        assertEquals(listOf(videoId, twinId), group.arrVal("item_ids")!!.map { (it as JsonPrimitive).content })
        val videoItems = itemsOf(timeline.doc, "video")
        val audioItems = itemsOf(timeline.doc, "audio")
        assertEquals(1, videoItems.size)
        assertEquals(1, audioItems.size)
        assertEquals(group.strVal("id"), videoItems[0].strVal("linked_group_id"))
        assertEquals(group.strVal("id"), audioItems[0].strVal("linked_group_id"))
        val twin = audioItems[0]
        assertEquals(videoAssetId, twin.objVal("source")?.strVal("asset_id"))
        assertEquals(0, twin.objVal("source")?.intVal("in_ms"))
        assertEquals(4000, twin.objVal("source")?.intVal("out_ms"))
        assertEquals(0, twin.intVal("timeline_start_ms"))
        assertEquals(4000, EditingDocuments.itemDurationMs(twin))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        val projection = EditingDocuments.projection(timeline.doc, null, false)
        val seq = projection.objVal("sequence")!!
        assertEquals(1, seq.arrVal("linked_groups")!!.size)
        val allItems = seq.arrVal("tracks")!!.flatMap { (it as JsonObject).arrVal("items")!!.map { e -> e as JsonObject } }
        assertEquals(2, allItems.count { it.strVal("linked_group_id") == group.strVal("id") })
        // Audio-track clip can reference a video asset, projected with its own track/asset types.
        val projectedTwin = allItems.first { it.strVal("id") == twinId }
        assertEquals("audio", projectedTwin.strVal("track_type"))
        assertEquals("video", projectedTwin.strVal("asset_type"))

        expectEditingError("EDITING_LINKED_GROUP_INVALID") { timeline.createLinkedAudio(videoId) }
        expectEditingError("EDITING_LINKED_GROUP_INVALID") { timeline.createLinkedAudio(twinId) }
        expectEditingError("EDITING_ITEM_NOT_FOUND") { timeline.createLinkedAudio("itm_000000000000") }
    }

    @Test
    fun linkedSplitTrimMoveSpeedMirrorAndUnlink() {
        val (timeline, videoId, twinId) = newLinked()
        // Split linked pair at 2000ms -> both halves split, right halves form a new group.
        timeline.splitItem(videoId, 2000, "user")
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        val groups = groupsOf(timeline.doc)
        assertEquals(2, groups.size)
        val oldGroupId = groups[0].strVal("id")!!
        val newGroupId = groups[1].strVal("id")!!
        assertEquals(listOf(videoId, twinId), groups[0].arrVal("item_ids")!!.map { (it as JsonPrimitive).content })
        val videoItems = itemsOf(timeline.doc, "video").sortedBy { it.intVal("timeline_start_ms") }
        val audioItems = itemsOf(timeline.doc, "audio").sortedBy { it.intVal("timeline_start_ms") }
        assertEquals(2, videoItems.size)
        assertEquals(2, audioItems.size)
        val rightVideo = videoItems[1]
        val rightAudio = audioItems[1]
        assertEquals(newGroupId, rightVideo.strVal("linked_group_id"))
        assertEquals(newGroupId, rightAudio.strVal("linked_group_id"))
        assertEquals(2000, rightVideo.objVal("source")?.intVal("in_ms"))
        assertEquals(2000, rightAudio.objVal("source")?.intVal("in_ms"))
        assertEquals(2000, rightAudio.intVal("timeline_start_ms"))
        assertEquals(oldGroupId, videoItems[0].strVal("linked_group_id"))
        assertEquals(oldGroupId, audioItems[0].strVal("linked_group_id"))

        // Trim right edge of the split right video clip -> audio twin mirrors source out + duration.
        val rightVideoId = rightVideo.strVal("id")!!
        val rightAudioId = rightAudio.strVal("id")!!
        timeline.trimClip(rightVideoId, sourceOutMs = 3500, edge = "right")
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        val mirroredAudio = itemsOf(timeline.doc, "audio").first { it.strVal("id") == rightAudioId }
        val trimmedVideo = itemsOf(timeline.doc, "video").first { it.strVal("id") == rightVideoId }
        assertEquals(3500, trimmedVideo.objVal("source")?.intVal("out_ms"))
        assertEquals(3500, mirroredAudio.objVal("source")?.intVal("out_ms"))
        assertEquals(1500, EditingDocuments.itemDurationMs(mirroredAudio))

        // Speed/curve mirror: 2x makes both halves 750ms.
        timeline.setPlayback(rightVideoId, 2.0, null, false)
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        val fastAudio = itemsOf(timeline.doc, "audio").first { it.strVal("id") == rightAudioId }
        assertEquals(2.0, fastAudio.doubleVal("speed") ?: 0.0, 0.0001)
        assertEquals(750, EditingDocuments.itemDurationMs(fastAudio))

        // Move linked audio twin start -> video twin start mirrors by the same delta.
        val audioTrackId = trackByType(timeline.doc, "audio").strVal("id")!!
        val audioBefore = itemsOf(timeline.doc, "audio").first { it.strVal("id") == rightAudioId }
        val delta = 300 - (audioBefore.intVal("timeline_start_ms") ?: 0)
        val videoBefore = itemsOf(timeline.doc, "video").first { it.strVal("id") == rightVideoId }
        timeline.moveItemToTrack(rightAudioId, audioTrackId, (audioBefore.intVal("timeline_start_ms") ?: 0) + 300)
        val videoAfter = itemsOf(timeline.doc, "video").first { it.strVal("id") == rightVideoId }
        assertEquals((videoBefore.intVal("timeline_start_ms") ?: 0) + 300, videoAfter.intVal("timeline_start_ms"))
        assertTrue(delta != 0)

        // Unlink clears linked_group_id and removes the group.
        timeline.unlinkGroup(newGroupId)
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        assertNull(itemsOf(timeline.doc, "video").first { it.strVal("id") == rightVideoId }.strVal("linked_group_id"))
        assertNull(itemsOf(timeline.doc, "audio").first { it.strVal("id") == rightAudioId }.strVal("linked_group_id"))
        assertFalse(groupsOf(timeline.doc).any { it.strVal("id") == newGroupId })
    }

    @Test
    fun linkedDeleteRippleScopesDuplicateAndLinkGroup() {
        val (timeline, videoId, twinId) = newLinked()
        // Add a following video clip and following audio clip to observe ripple.
        val nextVideo = timeline.addClip(videoAssetId, sourceInMs = 0, sourceOutMs = 2000, timelineStartMs = 5000, createdBy = "user")
        val nextAudio = timeline.addClip(audioAssetId, sourceInMs = 0, sourceOutMs = 2000, timelineStartMs = 5000, createdBy = "user")
        val nextVideoId = nextVideo.strVal("id")!!
        val nextAudioId = nextAudio.strVal("id")!!

        // Duplicate strips linked_group_id (copies are independent).
        val copy = timeline.duplicateItem(videoId, "user", "end")
        assertNull(copy.strVal("linked_group_id"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        // Remove the copy to keep ripple assertions clear.
        timeline.deleteItem(copy.strVal("id")!!, "lift")

        // Lift delete of the audio twin removes both members and the group, no ripple shifts.
        val liftTimeline = WorkingTimeline(project.id, timeline.doc)
        liftTimeline.deleteItem(twinId, "lift")
        assertTrue(EditingDocuments.validate(liftTimeline.doc).isEmpty())
        assertTrue(groupsOf(liftTimeline.doc).isEmpty())
        assertTrue(itemsOf(liftTimeline.doc, "video").none { it.strVal("id") == videoId })
        assertEquals(5000, itemsOf(liftTimeline.doc, "video").first { it.strVal("id") == nextVideoId }.intVal("timeline_start_ms"))
        assertEquals(5000, itemsOf(liftTimeline.doc, "audio").first { it.strVal("id") == nextAudioId }.intVal("timeline_start_ms"))

        // Ripple scope=linked shifts following items on both linked tracks by the removed durations.
        timeline.deleteItem(videoId, "ripple", "linked")
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        assertTrue(groupsOf(timeline.doc).isEmpty())
        assertEquals(1000, itemsOf(timeline.doc, "video").first { it.strVal("id") == nextVideoId }.intVal("timeline_start_ms"))
        assertEquals(1000, itemsOf(timeline.doc, "audio").first { it.strVal("id") == nextAudioId }.intVal("timeline_start_ms"))

        // link_group reconnects an existing same-asset/range pair after unlinking.
        val (timeline2, videoId2, twinId2) = newLinked()
        val groupId = groupsOf(timeline2.doc).single().strVal("id")!!
        timeline2.unlinkGroup(groupId)
        assertTrue(groupsOf(timeline2.doc).isEmpty())
        val group = timeline2.linkGroup(listOf(videoId2, twinId2), "user")
        assertEquals("av", group.strVal("type"))
        assertEquals(1, groupsOf(timeline2.doc).size)
        assertTrue(EditingDocuments.validate(timeline2.doc).isEmpty())
        expectEditingError("EDITING_LINKED_GROUP_INVALID") { timeline2.linkGroup(listOf(videoId2, twinId2)) }
        expectEditingError("EDITING_LINKED_GROUP_NOT_FOUND") { timeline2.unlinkGroup("lnk_000000000000") }
    }

    @Test
    fun linkedGroupValidationRejectsMalformedAndAllowsVideoAssetAudioTrack() {
        val (timeline, videoId, twinId) = newLinked()
        val seq = sequenceOf(timeline.doc)
        val group = groupsOf(timeline.doc).single()
        val groupId = group.strVal("id")!!
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        fun withSequence(transform: (JsonObject) -> JsonObject): List<String> =
            EditingDocuments.validate(timeline.doc.withKey("sequences", JsonArray(listOf(transform(seq)))))

        assertTrue(withSequence { it.withKey("linked_groups", JsonArray(listOf(group.withKey("type", JsonPrimitive("audio"))))) }.any { it.contains("av") })
        assertTrue(withSequence { it.withKey("linked_groups", JsonArray(listOf(group.withKey("item_ids", JsonArray(listOf(JsonPrimitive(videoId))))))) }.any { it.contains("两个片段") })
        assertTrue(withSequence { it.withKey("linked_groups", JsonArray(listOf(group.withKey("item_ids", JsonArray(listOf(JsonPrimitive(videoId), JsonPrimitive("itm_000000000000"))))))) }.any { it.contains("片段不存在") })
        assertTrue(withSequence { it.withKey("linked_groups", JsonArray(listOf(group.withKey("id", JsonPrimitive("bad"))))) }.any { it.contains("联动组 id 非法") })
        // Dangling item linked_group_id without a matching group.
        assertTrue(withSequence { it.withKey("linked_groups", JsonArray(emptyList())) }.any { it.contains("联动组不存在") })
        // Mismatched group membership field on one item.
        val badTracks = tracksOf(timeline.doc).map { track ->
            val items = track.arrVal("items")!!.map { el ->
                val item = el as JsonObject
                if (item.strVal("id") == twinId) JsonObject(item.filterKeys { it != "linked_group_id" }) else item
            }
            track.withKey("items", JsonArray(items))
        }
        val doc = timeline.doc.withKey("sequences", JsonArray(listOf(seq.withKey("tracks", JsonArray(badTracks)))))
        assertTrue(EditingDocuments.validate(doc).any { it.contains("linked_group_id 不一致") || it.contains("联动组不存在") })
        // Audio asset on video track is still rejected (only video -> audio track relaxation).
        val audioTrack = trackByType(timeline.doc, "audio")
        val videoTrack = trackByType(timeline.doc, "video")
        val audioClip = buildJsonObject {
            put("id", "itm_000000000001"); put("kind", "clip"); put("timeline_start_ms", 0)
            put("source", buildJsonObject { put("asset_id", audioAssetId); put("in_ms", 0); put("out_ms", 1000) })
            put("speed", 1); put("enabled", true); put("created_at", now); put("updated_at", now)
        }
        val badVideoTrack = videoTrack.withKey("items", JsonArray(videoTrack.arrVal("items")!! + audioClip))
        val badTracks2 = tracksOf(timeline.doc).map { if (it.strVal("type") == "video") badVideoTrack else it }
        val doc2 = timeline.doc.withKey("sequences", JsonArray(listOf(seq.withKey("tracks", JsonArray(badTracks2)))))
        assertTrue(EditingDocuments.validate(doc2).any { it.contains("音频素材不能进视频轨") })
        assertEquals(audioTrack.strVal("type"), "audio")
        assertNotNull(twinId)
    }
}
