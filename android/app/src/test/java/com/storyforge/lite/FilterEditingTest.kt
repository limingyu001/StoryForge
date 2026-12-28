package com.storyforge.lite

import com.storyforge.lite.data.ProjectRecord
import com.storyforge.lite.editing.AssetSyncInfo
import com.storyforge.lite.editing.EditingDocuments
import com.storyforge.lite.editing.EditingException
import com.storyforge.lite.editing.FilterCatalog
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
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

class FilterEditingTest {
    private val now = "2026-12-28T05:00:00.000Z"
    private val project = ProjectRecord("project_aaaaaaaaaaaa", "滤镜测试", "uploaded", "portrait", null, now, now)
    private val mediaId = "media_bbbbbbbbbbbb"
    private val assetId = EditingDocuments.assetIdForMedia(mediaId)
    private val videoInfo = AssetSyncInfo(mediaId, "demo.mp4", "video", 1024, "source/demo.mp4", "abc", 20000, "ready", "run_cccccccccccc")
    private val audioMediaId = "media_dddddddddddd"
    private val audioAssetId = EditingDocuments.assetIdForMedia(audioMediaId)
    private val audioInfo = AssetSyncInfo(audioMediaId, "music.ogg", "audio", 2048, "source/music.ogg", "def", 8000, "missing", null)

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

    private fun itemsOfTrack(doc: JsonObject, type: String): List<JsonObject> {
        val seq = EditingDocuments.firstSequence(doc) ?: return emptyList()
        val track = (seq.arrVal("tracks") ?: JsonArray(emptyList())).mapNotNull { it as? JsonObject }
            .firstOrNull { it.strVal("type") == type } ?: return emptyList()
        return (track.arrVal("items") ?: JsonArray(emptyList())).mapNotNull { it as? JsonObject }
    }

    private fun projectionItem(doc: JsonObject, itemId: String): JsonObject {
        val projection = EditingDocuments.projection(doc, null, false)
        val tracks = projection.objVal("sequence")?.arrVal("tracks") ?: JsonArray(emptyList())
        return tracks.mapNotNull { it as? JsonObject }.flatMap { track ->
            (track.arrVal("items") ?: JsonArray(emptyList())).mapNotNull { it as? JsonObject }
        }.first { it.strVal("id") == itemId }
    }

    private fun staticParam(value: JsonElementLike): JsonObject = buildJsonObject {
        put("mode", "static")
        put("value", value.element)
    }

    private class JsonElementLike(val element: kotlinx.serialization.json.JsonElement)

    private fun effect(id: String, type: String, params: Map<String, JsonElementLike> = emptyMap(), enabled: Boolean = true): JsonObject =
        buildJsonObject {
            put("id", id)
            put("type", type)
            put("enabled", enabled)
            put("params", buildJsonObject { params.forEach { (name, value) -> put(name, staticParam(value)) } })
        }

    private fun patchEffects(doc: JsonObject, itemId: String, effectsElement: kotlinx.serialization.json.JsonElement): JsonObject {
        val seq = (doc.arrVal("sequences") ?: JsonArray(emptyList()))[0] as JsonObject
        val tracks = seq.arrVal("tracks") ?: JsonArray(emptyList())
        val newTracks = tracks.map { trackElement ->
            val track = trackElement as JsonObject
            val items = track.arrVal("items") ?: return@map track
            val newItems = items.map { itemElement ->
                val item = itemElement as JsonObject
                if (item.strVal("id") == itemId) item.withKey("effects", effectsElement) else item
            }
            track.withKey("items", JsonArray(newItems))
        }
        return doc.withKey("sequences", JsonArray(listOf(seq.withKey("tracks", JsonArray(newTracks)))))
    }

    @Test
    fun filterCatalogMirrorsPcColorFilters() {
        val filters = FilterCatalog.colorFilters
        assertEquals(listOf("color_correct", "mono", "cool_tone", "warm_film", "vivid", "warm_lut"), filters.map { it.type })
        assertEquals(listOf("基础调色", "黑白", "冷色调", "暖调胶片", "鲜明", "暖调 LUT"), filters.map { it.label })
        val colorCorrect = filters.first { it.type == "color_correct" }
        assertEquals(listOf("exposure", "contrast", "saturation", "temperature"), colorCorrect.params.map { it.name })
        assertEquals(-2.0, colorCorrect.param("exposure")!!.min, 0.0)
        assertEquals(2.0, colorCorrect.param("exposure")!!.max, 0.0)
        assertEquals(0.0, colorCorrect.param("exposure")!!.default, 0.0)
        assertEquals(0.0, colorCorrect.param("contrast")!!.min, 0.0)
        assertEquals(2.0, colorCorrect.param("contrast")!!.max, 0.0)
        assertEquals(1.0, colorCorrect.param("contrast")!!.default, 0.0)
        assertEquals(-100.0, colorCorrect.param("temperature")!!.min, 0.0)
        assertEquals(100.0, colorCorrect.param("temperature")!!.max, 0.0)
        for (type in listOf("mono", "cool_tone", "warm_film", "vivid", "warm_lut")) {
            val param = filters.first { it.type == type }.param("strength")!!
            assertEquals(0.0, param.min, 0.0)
            assertEquals(1.0, param.max, 0.0)
            assertEquals(1.0, param.default, 0.0)
        }
        val catalog = FilterCatalog.catalogJson()
        assertEquals(6, catalog.size)
        assertEquals(4, (catalog[0] as JsonObject).arrVal("params")?.size)
        assertEquals("color_correct", (catalog[0] as JsonObject).strVal("type"))
    }

    @Test
    fun addUpdateRemoveFilterWorksOnClipAndProjectsEffects() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val clip = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 4000, timelineStartMs = 0, createdBy = "user")
        val clipId = clip.strVal("id")!!

        val added = timeline.addFilter(clipId, "color_correct")
        val effects = added.arrVal("effects")!!
        assertEquals(1, effects.size)
        val effect = effects[0] as JsonObject
        val effectId = effect.strVal("id")!!
        assertTrue(Regex("^fx_[a-f0-9]{12}$").matches(effectId))
        assertEquals("color_correct", effect.strVal("type"))
        assertTrue(effect.boolVal("enabled")!!)
        val params = effect.objVal("params")!!
        for (name in listOf("exposure", "contrast", "saturation", "temperature")) {
            assertEquals("static", params.objVal(name)?.strVal("mode"))
            assertNotNull(params.objVal(name)?.get("value"))
        }
        assertEquals(0.0, params.objVal("exposure")?.doubleVal("value")!!, 0.0)
        assertEquals(1.0, params.objVal("contrast")?.doubleVal("value")!!, 0.0)
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        val projected = projectionItem(timeline.doc, clipId)
        val projectedEffect = (projected.arrVal("effects")!![0] as JsonObject)
        assertEquals(effectId, projectedEffect.strVal("id"))
        assertEquals("color_correct", projectedEffect.strVal("type"))
        assertTrue(projectedEffect.boolVal("enabled")!!)
        assertEquals(1.0, projectedEffect.objVal("params")?.doubleVal("contrast")!!, 0.0)

        timeline.updateFilter(clipId, effectId, params = mapOf("exposure" to 0.5, "contrast" to 1.2, "saturation" to 1.3, "temperature" to 20.0))
        var stored = itemsOfTrack(timeline.doc, "video").first { it.strVal("id") == clipId }
        var storedEffect = (stored.arrVal("effects")!![0] as JsonObject)
        assertEquals(0.5, storedEffect.objVal("params")?.objVal("exposure")?.doubleVal("value")!!, 0.0)
        assertEquals(20.0, storedEffect.objVal("params")?.objVal("temperature")?.doubleVal("value")!!, 0.0)
        assertEquals("static", storedEffect.objVal("params")?.objVal("exposure")?.strVal("mode"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        timeline.updateFilter(clipId, effectId, enabled = false)
        stored = itemsOfTrack(timeline.doc, "video").first { it.strVal("id") == clipId }
        storedEffect = (stored.arrVal("effects")!![0] as JsonObject)
        assertFalse(storedEffect.boolVal("enabled")!!)
        assertEquals(0.5, storedEffect.objVal("params")?.objVal("exposure")?.doubleVal("value")!!, 0.0)

        timeline.updateFilter(clipId, effectId, enabled = true)
        timeline.addFilter(clipId, "vivid")
        assertEquals(2, itemsOfTrack(timeline.doc, "video").first { it.strVal("id") == clipId }.arrVal("effects")!!.size)
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        timeline.removeFilter(clipId, effectId)
        assertEquals(1, itemsOfTrack(timeline.doc, "video").first { it.strVal("id") == clipId }.arrVal("effects")!!.size)
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        expectEditingError("EDITING_FILTER_EXISTS") { timeline.addFilter(clipId, "vivid") }
        expectEditingError("EDITING_FILTER_NOT_FOUND") { timeline.removeFilter(clipId, effectId) }
        expectEditingError("EDITING_FILTER_NOT_FOUND") { timeline.updateFilter(clipId, effectId, enabled = true) }
        expectEditingError("EDITING_FILTER_UNSUPPORTED") { timeline.addFilter(clipId, "soft_blur") }
        expectEditingError("EDITING_FILTER_UNSUPPORTED") { timeline.addFilter(clipId, "no_such_filter") }
        expectEditingError("EDITING_VALIDATION_FAILED") {
            timeline.updateFilter(clipId, (itemsOfTrack(timeline.doc, "video").first().arrVal("effects")!![0] as JsonObject).strVal("id")!!, params = mapOf("strength" to 2.0))
        }
        val vividId = (itemsOfTrack(timeline.doc, "video").first().arrVal("effects")!![0] as JsonObject).strVal("id")!!
        expectEditingError("EDITING_OP_INVALID") { timeline.updateFilter(clipId, vividId, params = mapOf("bogus" to 1.0)) }
        expectEditingError("EDITING_OP_INVALID") { timeline.updateFilter(clipId, vividId) }
    }

    @Test
    fun filtersRejectWrongTrackTypes() {
        val timeline = WorkingTimeline(project.id, initialDoc(includeAudio = true))
        val audio = timeline.addClip(audioAssetId, sourceInMs = 0, sourceOutMs = 4000, timelineStartMs = 0, createdBy = "user")
        expectEditingError("EDITING_FILTER_TARGET_INVALID") { timeline.addFilter(audio.strVal("id")!!, "mono") }
        val text = timeline.addText(buildJsonObject { put("content", "字幕"); put("timeline_start_ms", 0); put("duration_ms", 1000) }, createdBy = "user")
        expectEditingError("EDITING_FILTER_TARGET_INVALID") { timeline.addFilter(text.strVal("id")!!, "mono") }
        val video = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 3000, timelineStartMs = 0, createdBy = "user")
        val item = timeline.addFilter(video.strVal("id")!!, "mono")
        val effectId = (item.arrVal("effects")!![0] as JsonObject).strVal("id")!!
        timeline.updateFilter(video.strVal("id")!!, effectId, params = mapOf("strength" to 0.5))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
    }

    @Test
    fun filterEditsPreserveUnknownItemAndUnknownEffects() {
        val base = initialDoc()
        val timeline0 = WorkingTimeline(project.id, base)
        val clip = timeline0.addClip(assetId, sourceInMs = 0, sourceOutMs = 4000, timelineStartMs = 0, createdBy = "user")
        val clipId = clip.strVal("id")!!
        val unknownEffect = effect("fx_0000000000aa", "pc_library_glow", mapOf("amount" to JsonElementLike(JsonPrimitive(1.0))))
        var doc = patchEffects(timeline0.doc, clipId, JsonArray(listOf(unknownEffect)))
        // add an unknown item field too
        val seq = (doc.arrVal("sequences") ?: JsonArray(emptyList()))[0] as JsonObject
        val tracks = seq.arrVal("tracks")!!
        val updatedTracks = tracks.map { trackElement ->
            val track = trackElement as JsonObject
            if (track.strVal("type") != "video") return@map track
            val items = track.arrVal("items")!!.map { itemElement ->
                val item = itemElement as JsonObject
                if (item.strVal("id") == clipId) item.withKey("custom_item", JsonPrimitive("keep-me")) else item
            }
            track.withKey("items", JsonArray(items))
        }
        doc = doc.withKey("sequences", JsonArray(listOf(seq.withKey("tracks", JsonArray(updatedTracks)))))
        val timeline = WorkingTimeline(project.id, doc)
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        val added = timeline.addFilter(clipId, "warm_film")
        assertEquals(2, added.arrVal("effects")!!.size)
        val colorId = (added.arrVal("effects")!![1] as JsonObject).strVal("id")!!
        assertEquals("pc_library_glow", (added.arrVal("effects")!![0] as JsonObject).strVal("type"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        timeline.updateFilter(clipId, colorId, params = mapOf("strength" to 0.4))
        timeline.removeFilter(clipId, colorId)
        val after = itemsOfTrack(timeline.doc, "video").first { it.strVal("id") == clipId }
        val remaining = after.arrVal("effects")!!
        assertEquals(1, remaining.size)
        assertEquals("pc_library_glow", (remaining[0] as JsonObject).strVal("type"))
        assertEquals("keep-me", after.strVal("custom_item"))
        assertEquals("user", after.objVal("provenance")?.strVal("updated_by"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
    }

    @Test
    fun validationRejectsMalformedEffectsWithoutRejectingUnknownLibraryTypes() {
        val timeline = WorkingTimeline(project.id, initialDoc(includeAudio = true))
        val clip = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 4000, timelineStartMs = 0, createdBy = "user")
        val clipId = clip.strVal("id")!!
        val audio = timeline.addClip(audioAssetId, sourceInMs = 0, sourceOutMs = 3000, timelineStartMs = 5000, createdBy = "user")
        val base = initialDoc(includeAudio = true)
        val baseTimeline = WorkingTimeline(project.id, base)
        val baseClip = baseTimeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 4000, timelineStartMs = 0, createdBy = "user")
        val baseAudio = baseTimeline.addClip(audioAssetId, sourceInMs = 0, sourceOutMs = 3000, timelineStartMs = 5000, createdBy = "user")

        fun issuesFor(effects: JsonArray, onAudio: Boolean = false): List<String> {
            val itemId = if (onAudio) baseAudio.strVal("id")!! else baseClip.strVal("id")!!
            val doc = patchEffects(baseTimeline.doc, itemId, effects)
            return EditingDocuments.validate(doc)
        }

        assertTrue(issuesFor(JsonArray(listOf(effect("fx_bad", "mono")))).any { it.contains("效果 id 非法") })
        assertTrue(issuesFor(JsonArray(listOf(effect("fx_000000000001", "mono"), effect("fx_000000000001", "vivid")))).any { it.contains("效果 id 重复") })
        assertTrue(issuesFor(JsonArray(listOf(effect("fx_000000000001", "mono", mapOf("strength" to JsonElementLike(JsonPrimitive(1.5))))))).any { it.contains("大于最大值") })
        assertTrue(issuesFor(JsonArray(listOf(effect("fx_000000000001", "mono", mapOf("foo" to JsonElementLike(JsonPrimitive(1.0))))))).any { it.contains("不支持参数 foo") })
        assertTrue(issuesFor(JsonArray(listOf(effect("fx_000000000001", "mono", mapOf("strength" to JsonElementLike(JsonPrimitive(0.5)))))), onAudio = true).any { it.contains("不能用在 audio 上") })
        val keyframed = buildJsonObject {
            put("id", "fx_000000000001")
            put("type", "mono")
            put("enabled", true)
            put("params", buildJsonObject { put("strength", buildJsonObject { put("mode", "keyframes"); put("value", 1.0) }) })
        }
        assertTrue(issuesFor(JsonArray(listOf(keyframed))).any { it.contains("目前只支持静态效果参数") })
        val docNotArray = patchEffects(baseTimeline.doc, baseClip.strVal("id")!!, JsonPrimitive("oops"))
        assertTrue(EditingDocuments.validate(docNotArray).any { it.contains("effects 必须是数组") })
        // Unknown PC library effect with valid basic shape is preserved and accepted.
        val unknown = effect("fx_000000000001", "pc_library_glow", mapOf("amount" to JsonElementLike(JsonPrimitive(0.7))))
        assertTrue(issuesFor(JsonArray(listOf(unknown))).isEmpty())
        // Sanity: the mutated timeline used above is untouched/valid.
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        assertNotNull(itemsOfTrack(timeline.doc, "video"))
        assertNotNull(audio)
    }
}
