package com.storyforge.lite

import com.storyforge.lite.data.ProjectRecord
import com.storyforge.lite.editing.AssetSyncInfo
import com.storyforge.lite.editing.EditingDocuments
import com.storyforge.lite.editing.EditingException
import com.storyforge.lite.editing.OverlaySupport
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
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import kotlin.math.abs

class OverlaySupportTest {
    private val now = "2026-12-28T10:00:00.000Z"
    private val project = ProjectRecord("project_cccccccccccc", "贴纸测试", "uploaded", "portrait", null, now, now)
    private val videoAssetId = EditingDocuments.assetIdForMedia("media_v")
    private val imageAssetId = EditingDocuments.assetIdForMedia("media_img")
    private val gifAssetId = EditingDocuments.assetIdForMedia("media_gif")
    private val audioAssetId = EditingDocuments.assetIdForMedia("media_aud")

    private val videoInfo = AssetSyncInfo("media_v", "demo.mp4", "video", 1024, "source/demo.mp4", "a", 20000, "ready", null)
    private val imageInfo = AssetSyncInfo("media_img", "sticker.png", "image", 1024, "source/sticker.png", "b", null, "missing", null)
    private val gifInfo = AssetSyncInfo("media_gif", "anim.gif", "image", 1024, "source/anim.gif", "c", null, "missing", null)
    private val audioInfo = AssetSyncInfo("media_aud", "music.ogg", "audio", 1024, "source/music.ogg", "d", 8000, "missing", null)

    private fun initialDoc(): JsonObject =
        EditingDocuments.initialDocument(project, listOf(videoInfo, imageInfo, gifInfo, audioInfo), now, "test")

    private fun itemsOfTrack(doc: JsonObject, type: String): List<JsonObject> {
        val tracks = EditingDocuments.firstSequence(doc)?.arrVal("tracks") ?: JsonArray(emptyList())
        return tracks.mapNotNull { it as? JsonObject }
            .filter { it.strVal("type") == type }
            .flatMap { it.arrVal("items")?.mapNotNull { el -> el as? JsonObject } ?: emptyList() }
    }

    private fun expectError(code: String, block: () -> Unit) {
        try {
            block()
            fail("expected EditingException $code")
        } catch (error: EditingException) {
            assertEquals(code, error.code)
        }
    }

    @Test
    fun blendAndCompositeMatchPcFormulas() {
        assertEquals(0.25, OverlaySupport.blendChannel("multiply", 0.5, 0.5), 1e-9)
        assertEquals(0.75, OverlaySupport.blendChannel("screen", 0.5, 0.5), 1e-9)
        assertEquals(0.5, OverlaySupport.blendChannel("overlay", 0.5, 0.5), 1e-9)
        assertEquals(0.2, OverlaySupport.blendChannel("overlay", 0.25, 0.4), 1e-9)
        assertEquals(0.7, OverlaySupport.blendChannel("overlay", 0.75, 0.4), 1e-9)
        assertEquals(0.4, OverlaySupport.blendChannel("normal", 0.2, 0.4), 1e-9)
        // Opaque base: out = topAlpha*blend + (1-topAlpha)*base.
        assertEquals(0.375, OverlaySupport.compositeChannel("multiply", 0.5, 1.0, 0.5, 0.5), 1e-9)
        assertEquals(0.5, OverlaySupport.compositeChannel("normal", 0.2, 1.0, 0.8, 0.5), 1e-9)
        // PC alpha-aware formula: ta=0.5, ba=0.5, top=1, base=0 under multiply (blend=0.5).
        val expectedA = 0.5 + 0.5 * 0.5
        val numerator = 0.5 * (1.0 - 0.5) * 1.0 + 0.5 * 0.5 * 0.0 + (1.0 - 0.5) * 0.5 * 0.0
        assertEquals((numerator / expectedA).coerceIn(0.0, 1.0), OverlaySupport.compositeChannel("multiply", 0.0, 0.5, 1.0, 0.5), 1e-9)
        assertEquals(0, OverlaySupport.blendModeIndex("normal"))
        assertEquals(1, OverlaySupport.blendModeIndex("multiply"))
        assertEquals(2, OverlaySupport.blendModeIndex("screen"))
        assertEquals(3, OverlaySupport.blendModeIndex("overlay"))
        assertEquals(0, OverlaySupport.blendModeIndex("darken"))
        assertTrue(OverlaySupport.isRenderableBlend("overlay"))
        assertFalse(OverlaySupport.isRenderableBlend("difference"))
        val contain = OverlaySupport.fitPlacement("contain", 480.0, 320.0, 1280.0, 720.0, 1920.0, 1080.0)
        assertEquals(1080.0, contain.width, 1e-6)
        assertEquals(720.0, contain.height, 1e-6)
        val cover = OverlaySupport.fitPlacement("cover", 480.0, 320.0, 1280.0, 720.0, 1920.0, 1080.0)
        assertEquals(1280.0, cover.width, 1e-6)
        assertEquals(853.333333, cover.height, 1e-5)
        val original = OverlaySupport.fitPlacement("original", 480.0, 320.0, 1280.0, 720.0, 1920.0, 1080.0)
        assertEquals(320.0, original.width, 1e-6)
        assertEquals(213.333333, original.height, 1e-5)
        assertTrue(OverlaySupport.isGifName("clip.GIF"))
        assertTrue(OverlaySupport.isGifName("source/a.gif?v=1"))
        assertFalse(OverlaySupport.isGifName("sticker.png"))
    }

    @Test
    fun validationEnforcesOverlayContract() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val overlay = timeline.addOverlay(
            assetId = imageAssetId,
            timelineStartMs = 500,
            durationMs = 2500,
            fit = "cover",
            blendMode = "screen",
            transform = buildJsonObject {
                put("x", 12.5)
                put("y", -3.0)
                put("scale", 1.5)
                put("rotation", 45.0)
                put("opacity", 0.8)
                put("anchor", "top_left")
            },
            createdBy = "user",
        )
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        val itemId = overlay.strVal("id")!!

        fun withOverlay(patch: (JsonObject) -> JsonObject): JsonObject {
            val sequences = timeline.doc.arrVal("sequences")!!
            val seq0 = sequences[0] as JsonObject
            val newTracks = seq0.arrVal("tracks")!!.map { trackEl ->
                val track = trackEl as JsonObject
                val items = track.arrVal("items") ?: return@map track
                track.withKey(
                    "items",
                    JsonArray(items.map { el ->
                        val item = el as JsonObject
                        if (item.strVal("id") == itemId) patch(item) else item
                    }),
                )
            }
            val newSeq = seq0.withKey("tracks", JsonArray(newTracks))
            return timeline.doc.withKey(
                "sequences",
                JsonArray(sequences.mapIndexed { i, el -> if (i == 0) newSeq else el }),
            )
        }

        fun issuesOf(doc: JsonObject): List<String> = EditingDocuments.validate(doc)

        assertTrue(issuesOf(withOverlay { it.withText2("fit", "stretch") }).any { it.contains("fit") })
        assertTrue(issuesOf(withOverlay { it.withText2("blend_mode", "bogus") }).any { it.contains("blend_mode") })
        assertTrue(issuesOf(withOverlay { it.withKey("duration_ms", JsonPrimitive(0)) }).any { it.contains("时长") })
        assertTrue(issuesOf(withOverlay { it.withKey("asset_id", JsonPrimitive("ast_000000000000")) }).any { it.contains("不存在") })
        assertTrue(issuesOf(withOverlay { it.withText2("asset_id", audioAssetId) }).any { it.contains("类型") })
        assertTrue(issuesOf(withOverlay { it.withKey("asset_id", JsonNull) }).any { it.contains("缺少素材") })
        assertTrue(issuesOf(withOverlay {
            it.withKey("transform", buildJsonObject { put("x", "bad") })
        }).any { it.contains("必须为数字") })
        assertTrue(issuesOf(withOverlay {
            it.withKey("transform", buildJsonObject { put("scale", 0.0) })
        }).any { it.contains("scale") })
        assertTrue(issuesOf(withOverlay {
            it.withKey("transform", buildJsonObject { put("rotation", 3601.0) })
        }).any { it.contains("rotation") })
        assertTrue(issuesOf(withOverlay {
            it.withKey("transform", buildJsonObject { put("opacity", 1.2) })
        }).any { it.contains("opacity") })
        assertTrue(issuesOf(withOverlay {
            it.withKey("transform", buildJsonObject { put("anchor", "middle") })
        }).any { it.contains("anchor") })
        assertTrue(issuesOf(withOverlay {
            it.withKey("transform", buildJsonObject { put("keyframes", JsonPrimitive("bad")) })
        }).any { it.contains("keyframes") })
        assertTrue(issuesOf(withOverlay {
            it.withKey("art_text", buildJsonObject { put("template_asset_id", "ast_000000000000") })
        }).any { it.contains("艺术字模板不存在") })

        // Overlay item on a non-overlay track must be rejected.
        val seq0 = timeline.doc.arrVal("sequences")!![0] as JsonObject
        val videoTrack = seq0.arrVal("tracks")!!.map { it as JsonObject }.first { it.strVal("type") == "video" }
        val overlayItem = itemsOfTrack(timeline.doc, "overlay").first()
        val badTracks = seq0.arrVal("tracks")!!.map { trackEl ->
            val track = trackEl as JsonObject
            if (track.strVal("type") == "video") {
                track.withKey("items", JsonArray(listOf(overlayItem)))
            } else if (track.strVal("type") == "overlay") {
                track.withKey("items", JsonArray(emptyList()))
            } else track
        }
        val badDoc = timeline.doc.withKey(
            "sequences",
            JsonArray(listOf(seq0.withKey("tracks", JsonArray(badTracks)))),
        )
        assertTrue(issuesOf(badDoc).any { it.contains("叠加轨") })
        assertNotNull(videoTrack)
    }

    private fun JsonObject.withText2(key: String, value: String): JsonObject = withKey(key, JsonPrimitive(value))

    @Test
    fun timelineAddOverlayCreatesO1AndRoundTripsProjection() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val overlay = timeline.addOverlay(
            assetId = imageAssetId,
            timelineStartMs = 1200,
            durationMs = 2800,
            fit = "cover",
            blendMode = "multiply",
            transform = buildJsonObject {
                put("x", 24.0)
                put("scale", 1.25)
                put("custom_transform", "keep")
            },
            createdBy = "user",
        )
        assertEquals("overlay", overlay.strVal("kind"))
        assertEquals(imageAssetId, overlay.strVal("asset_id"))
        assertEquals(1200, overlay.intVal("timeline_start_ms"))
        assertEquals(2800, overlay.intVal("duration_ms"))
        assertEquals("cover", overlay.strVal("fit"))
        assertEquals("multiply", overlay.strVal("blend_mode"))
        assertEquals("keep", overlay.objVal("transform")?.strVal("custom_transform"))
        assertEquals(1.0, overlay.objVal("transform")?.doubleVal("opacity") ?: 0.0, 1e-9)
        assertEquals("center", overlay.objVal("transform")?.strVal("anchor"))

        val sequence = EditingDocuments.firstSequence(timeline.doc)!!
        val overlayTrack = sequence.arrVal("tracks")!!.map { it as JsonObject }.first { it.strVal("type") == "overlay" }
        assertEquals("O1", overlayTrack.strVal("name"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        val projection = EditingDocuments.projection(timeline.doc, null, false)
        val view = (projection.objVal("sequence")?.arrVal("tracks") ?: JsonArray(emptyList()))
            .map { it as JsonObject }
            .first { it.strVal("type") == "overlay" }
            .arrVal("items")!![0] as JsonObject
        assertEquals("sticker.png", view.strVal("asset_name"))
        assertEquals("image", view.strVal("asset_type"))
        assertEquals("cover", view.strVal("fit"))
        assertEquals("multiply", view.strVal("blend_mode"))
        assertEquals(24.0, view.objVal("transform")?.doubleVal("x") ?: 0.0, 1e-9)
        assertEquals(0.0, view.objVal("transform")?.doubleVal("y") ?: 0.0, 1e-9)
        assertEquals(1.0, view.objVal("transform")?.doubleVal("opacity") ?: 0.0, 1e-9)
        assertEquals("keep", view.objVal("transform")?.strVal("custom_transform"))
        assertEquals(1, projection.objVal("counts")?.intVal("overlay_items"))
    }

    @Test
    fun updateTrimDuplicateAndMoveOverlay() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val first = timeline.addOverlay(
            assetId = imageAssetId,
            timelineStartMs = 0,
            durationMs = 2000,
            createdBy = "user",
        )
        val firstId = first.strVal("id")!!
        // Preserve unknown item + transform fields through partial update.
        var marked = first.withKey("custom_item", JsonPrimitive("keep-item"))
        marked = marked.withKey(
            "transform",
            marked.objVal("transform")!!.withKey("custom_transform", JsonPrimitive("keep-t")),
        )
        val doc = timeline.doc
        val seq0 = doc.arrVal("sequences")!![0] as JsonObject
        val newTracks = seq0.arrVal("tracks")!!.map { trackEl ->
            val track = trackEl as JsonObject
            if (track.strVal("type") == "overlay") {
                track.withKey("items", JsonArray(listOf(marked)))
            } else track
        }
        val seeded = WorkingTimeline(project.id, doc.withKey("sequences", JsonArray(listOf(seq0.withKey("tracks", JsonArray(newTracks))))))

        val updated = seeded.updateItem(
            firstId,
            buildJsonObject {
                put("fit", "original")
                put("blend_mode", "overlay")
                put("duration_ms", 3200)
                put("timeline_start_ms", 600)
                put("transform", buildJsonObject { put("scale", 1.75); put("rotation", -30.0); put("custom_patch", 1) })
            },
            updatedBy = "user",
        )
        assertEquals("original", updated.strVal("fit"))
        assertEquals("overlay", updated.strVal("blend_mode"))
        assertEquals(3200, updated.intVal("duration_ms"))
        assertEquals(600, updated.intVal("timeline_start_ms"))
        assertEquals("keep-item", updated.strVal("custom_item"))
        val transform = updated.objVal("transform")!!
        assertEquals(1.75, transform.doubleVal("scale") ?: 0.0, 1e-9)
        assertEquals(-30.0, transform.doubleVal("rotation") ?: 0.0, 1e-9)
        assertEquals("keep-t", transform.strVal("custom_transform"))
        assertEquals(1, transform.intVal("custom_patch"))
        assertEquals("user", updated.objVal("provenance")?.strVal("updated_by"))
        assertTrue(EditingDocuments.validate(seeded.doc).isEmpty())

        // Invalid partial updates are rejected and leave the document untouched.
        expectError("EDITING_VALIDATION_FAILED") {
            seeded.updateItem(firstId, buildJsonObject { put("fit", "stretch") })
        }
        expectError("EDITING_VALIDATION_FAILED") {
            seeded.updateItem(firstId, buildJsonObject { put("blend_mode", "nope") })
        }
        expectError("EDITING_VALIDATION_FAILED") {
            seeded.updateItem(firstId, buildJsonObject { put("duration_ms", "bad") })
        }
        expectError("EDITING_VALIDATION_FAILED") {
            seeded.updateItem(firstId, buildJsonObject { put("transform", buildJsonObject { put("opacity", 2.0) }) })
        }

        // Trim right edge and left edge in timeline-only coordinates.
        val trimmedRight = seeded.trimClip(firstId, timelineDurationMs = 2400, edge = "right")
        assertEquals(2400, trimmedRight.intVal("duration_ms"))
        assertEquals(600, trimmedRight.intVal("timeline_start_ms"))
        val trimmedLeft = seeded.trimClip(firstId, timelineDurationMs = 1500, edge = "left")
        assertEquals(1500, trimmedLeft.intVal("duration_ms"))
        assertEquals(1500, trimmedLeft.intVal("timeline_start_ms"))
        expectError("EDITING_SOURCE_RANGE") {
            seeded.trimClip(firstId, timelineDurationMs = 0, edge = "right")
        }

        // Duplicate gets a new id and is placed right after the original.
        val dup = seeded.duplicateItem(firstId, "user")
        assertNotEquals(firstId, dup.strVal("id"))
        assertEquals(3000, dup.intVal("timeline_start_ms"))
        assertEquals("original", dup.strVal("fit"))
        assertEquals("keep-item", dup.strVal("custom_item"))
        assertEquals(2, itemsOfTrack(seeded.doc, "overlay").size)
        assertTrue(EditingDocuments.validate(seeded.doc).isEmpty())

        // Overlap on the same overlay track is rejected.
        expectError("EDITING_ITEM_OVERLAP") {
            seeded.addOverlay(assetId = imageAssetId, timelineStartMs = 1000, durationMs = 1000, createdBy = "user")
        }
        // Overlay cannot move to video/audio tracks or be added from non-image/gif assets.
        val videoTrackId = EditingDocuments.firstSequence(seeded.doc)!!.arrVal("tracks")!!
            .map { it as JsonObject }.first { it.strVal("type") == "video" }.strVal("id")!!
        expectError("EDITING_TRACK_TYPE_MISMATCH") { seeded.moveItemToTrack(firstId, videoTrackId, 0) }
        expectError("EDITING_VALIDATION_FAILED") { seeded.addOverlay(assetId = videoAssetId, createdBy = "user") }
        expectError("EDITING_VALIDATION_FAILED") { seeded.addOverlay(assetId = gifAssetId, createdBy = "user") }
        expectError("EDITING_VALIDATION_FAILED") { seeded.addOverlay(assetId = imageAssetId, fit = "stretch") }
        expectError("EDITING_VALIDATION_FAILED") { seeded.addOverlay(assetId = imageAssetId, blendMode = "bogus") }
        expectError("EDITING_VALIDATION_FAILED") {
            seeded.addOverlay(assetId = imageAssetId, transform = buildJsonObject { put("scale", 99.0) })
        }
        // Delete still works for overlay items.
        seeded.deleteItem(firstId, "lift")
        assertEquals(1, itemsOfTrack(seeded.doc, "overlay").size)
        assertTrue(EditingDocuments.validate(seeded.doc).isEmpty())
    }
}
