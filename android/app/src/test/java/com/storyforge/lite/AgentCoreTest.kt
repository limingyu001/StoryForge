package com.storyforge.lite

import com.storyforge.lite.agent.AgentProtocol
import com.storyforge.lite.agent.AgentProtocolException
import com.storyforge.lite.data.ProjectRecord
import com.storyforge.lite.editing.AssetSyncInfo
import com.storyforge.lite.editing.EditingDocuments
import com.storyforge.lite.editing.EditingException
import com.storyforge.lite.editing.UtteranceSpan
import com.storyforge.lite.editing.WorkingTimeline
import com.storyforge.lite.editing.arrVal
import com.storyforge.lite.editing.intVal
import com.storyforge.lite.editing.objVal
import com.storyforge.lite.editing.strVal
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

class AgentCoreTest {
    private val now = "2026-12-27T04:00:00.000Z"
    private val project = ProjectRecord("project_aaaaaaaaaaaa", "测试项目", "uploaded", "portrait", null, now, now)
    private val mediaId = "media_bbbbbbbbbbbb"
    private val assetId = EditingDocuments.assetIdForMedia(mediaId)
    private val info = AssetSyncInfo(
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

    private fun initialDoc(): JsonObject =
        EditingDocuments.initialDocument(project, listOf(info), now, "test")

    private fun expectEditingError(code: String, block: () -> Unit) {
        try {
            block()
            fail("expected EditingException $code")
        } catch (error: EditingException) {
            assertEquals(code, error.code)
        }
    }

    @Test
    fun decisionProtocolParsesEnvelopes() {
        val tool = AgentProtocol.parse("{\"action\":\"tool\",\"tool\":\"list_assets\",\"arguments\":{\"limit\":20}}")
        assertEquals("tool", tool.action)
        assertEquals("list_assets", tool.tool)
        assertEquals(20, tool.arguments.intVal("limit"))

        val bare = AgentProtocol.parse("```json\n{\"tool\":\"emit_storyboard\",\"arguments\":{\"beats\":[]}}\n```")
        assertEquals("tool", bare.action)
        assertEquals("emit_storyboard", bare.tool)

        val fenced = AgentProtocol.parse("好的，决策如下：{\"action\":\"done\",\"message\":\"已了解\"} 谢谢")
        assertEquals("done", fenced.action)
        assertEquals("已了解", fenced.message)

        val ask = AgentProtocol.parse("{\"action\":\"ask\",\"question\":{\"text\":\"要多久？\",\"options\":[\"15 秒\"]}}")
        assertEquals("ask", ask.action)
        assertEquals("要多久？", ask.question?.strVal("text"))
        assertNotNull(ask.question?.arrVal("options"))

        val report = AgentProtocol.parse("{\"action\":\"report\",\"report\":{\"summary\":\"粗剪完成\"}}")
        assertEquals("report", report.action)
        assertEquals("粗剪完成", report.report?.strVal("summary"))

        val emitArgs = AgentProtocol.parse("{\"action\":\"emit\",\"tool\":\"emit_shots_list\",\"args\":\"{\\\"items\\\":[]}\"}")
        assertEquals("emit", emitArgs.action)
        assertNotNull(emitArgs.arguments.arrVal("items"))

        try {
            AgentProtocol.parse("不是 JSON")
            fail("expected protocol error")
        } catch (_: AgentProtocolException) {
        }
        try {
            AgentProtocol.parse("{\"action\":\"explode\"}")
            fail("expected protocol error")
        } catch (_: AgentProtocolException) {
        }
    }

    @Test
    fun editingDocumentInitialAndSyncFollowPcSchemaSubset() {
        val doc = initialDoc()
        assertTrue(EditingDocuments.validate(doc).isEmpty())
        assertEquals("1.7", doc.strVal("schema_version"))
        assertEquals("storyforge.editing_project", doc.strVal("document_type"))
        assertEquals("测试项目", doc.objVal("meta")?.strVal("name"))
        val sequence = EditingDocuments.firstSequence(doc)!!
        assertEquals(1080, sequence.objVal("format")?.intVal("width"))
        assertEquals(1920, sequence.objVal("format")?.intVal("height"))
        val tracks = sequence.arrVal("tracks")!!
        assertEquals(2, tracks.size)
        assertEquals("video", (tracks[0] as JsonObject).strVal("type"))
        assertEquals("audio", (tracks[1] as JsonObject).strVal("type"))
        val asset = (doc.objVal("assets")?.arrVal("items") ?: JsonArray(emptyList())).first() as JsonObject
        assertEquals(assetId, asset.strVal("id"))
        assertTrue(Regex("^ast_[a-f0-9]{12}$").matches(asset.strVal("id")!!))
        assertEquals("ready", asset.objVal("analysis")?.strVal("status"))
        assertEquals("uploaded", asset.objVal("source")?.strVal("kind"))
        assertEquals("source/demo.mp4", asset.objVal("source")?.strVal("relative_path"))

        // unchanged inputs keep the same instance (store skips rewriting project.json)
        assertTrue(EditingDocuments.syncDocument(doc, project, listOf(info), "2026-12-27T04:01:00.000Z", "test") === doc)

        // analysis state change bumps assets revision and updates analysis block
        val failed = info.copy(analysisStatus = "failed", analysisRunId = "run_dddddddddddd")
        val synced = EditingDocuments.syncDocument(doc, project, listOf(failed), "2026-12-27T04:02:00.000Z", "test")
        assertEquals(2, synced.objVal("assets")?.intVal("revision"))
        val syncedAsset = (synced.objVal("assets")?.arrVal("items") ?: JsonArray(emptyList())).first() as JsonObject
        assertEquals("failed", syncedAsset.objVal("analysis")?.strVal("status"))
        assertEquals(assetId, syncedAsset.strVal("id"))
        assertTrue(EditingDocuments.validate(synced).isEmpty())

        // renamed project updates meta.name
        val renamed = EditingDocuments.syncDocument(synced, project.copy(name = "新名字"), listOf(failed), "2026-12-27T04:03:00.000Z", "test")
        assertEquals("新名字", renamed.objVal("meta")?.strVal("name"))
    }

    @Test
    fun timelineClipOperationsValidateAndRipple() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val first = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 5000)
        assertEquals(0, first.intVal("timeline_start_ms"))
        assertEquals(5000, EditingDocuments.itemDurationMs(first))
        val second = timeline.addClip(assetId, sourceInMs = 6000, sourceOutMs = 10000)
        assertEquals(5000, second.intVal("timeline_start_ms"))
        assertEquals(4000, EditingDocuments.itemDurationMs(second))
        assertEquals(9000, EditingDocuments.sequenceDurationMs(timeline.doc))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        expectEditingError("EDITING_ITEM_OVERLAP") {
            timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 1000, timelineStartMs = 3000)
        }
        expectEditingError("EDITING_SOURCE_RANGE") {
            timeline.addClip(assetId, sourceInMs = 15000, sourceOutMs = 25000)
        }
        expectEditingError("EDITING_ASSET_NOT_FOUND") {
            timeline.addClip("ast_000000000000", sourceInMs = 0, sourceOutMs = 1000)
        }
        // failed operations never mutate the document
        assertEquals(9000, EditingDocuments.sequenceDurationMs(timeline.doc))

        // trimming the first clip with ripple shifts the second one left
        val firstId = first.strVal("id")!!
        val secondId = second.strVal("id")!!
        timeline.updateItem(
            firstId,
            buildJsonObject {
                put("source_out_ms", 3000)
                put("ripple", true)
            },
        )
        val shifted = timeline.findItem(secondId)!!
        assertEquals(3000, shifted.intVal("timeline_start_ms"))
        assertEquals(7000, EditingDocuments.sequenceDurationMs(timeline.doc))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        val subtitle = timeline.addText(
            buildJsonObject {
                put("content", "第一句字幕")
                put("timeline_start_ms", 1000)
                put("duration_ms", 1500)
            },
        )
        assertEquals("text", subtitle.strVal("kind"))
        assertEquals("subtitle", subtitle.objVal("text")?.strVal("role"))
        assertEquals(82, subtitle.objVal("text")?.objVal("style")?.objVal("position")?.intVal("y_pct"))
        val subtitleTrack = (EditingDocuments.firstSequence(timeline.doc)?.arrVal("tracks") ?: JsonArray(emptyList()))
            .mapNotNull { it as JsonObject }
            .firstOrNull { it.strVal("type") == "subtitle" }
        assertNotNull(subtitleTrack)
        expectEditingError("EDITING_ITEM_OVERLAP") {
            timeline.addText(buildJsonObject { put("content", "重叠"); put("timeline_start_ms", 2000); put("duration_ms", 500) })
        }
        expectEditingError("EDITING_TEXT_EMPTY") {
            timeline.addText(buildJsonObject { put("content", "  "); put("timeline_start_ms", 4000); put("duration_ms", 500) })
        }

        // subtitle update + delete with ripple on the video track
        timeline.updateItem(subtitle.strVal("id")!!, buildJsonObject { put("content", "改后的字幕") })
        assertEquals("改后的字幕", timeline.findItem(subtitle.strVal("id")!!)?.objVal("text")?.strVal("content"))
        timeline.deleteItem(firstId, "ripple")
        assertNull(timeline.findItem(firstId))
        assertEquals(0, timeline.findItem(secondId)?.intVal("timeline_start_ms"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
    }

    @Test
    fun shotsListLayoutSubtitlesAndProjection() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val applied = timeline.applyShotsList(
            JsonArray(
                listOf(
                    buildJsonObject {
                        put("asset_id", assetId)
                        put("source_in_ms", 0)
                        put("source_out_ms", 4000)
                        put("beat_id", "bt_111111111111")
                    },
                    buildJsonObject {
                        put("asset_id", assetId)
                        put("source_in_ms", 5000)
                        put("source_out_ms", 9000)
                        put("beat_id", "bt_222222222222")
                    },
                ),
            ),
        )
        assertEquals(2, applied.intVal("count"))
        assertEquals(8000, applied.intVal("total_duration_ms"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        // invalid ranges reject the whole batch without mutating the timeline
        val before = timeline.doc
        try {
            timeline.applyShotsList(
                JsonArray(listOf(buildJsonObject { put("asset_id", assetId); put("source_in_ms", 0); put("source_out_ms", 99999) })),
            )
            fail("expected shots list error")
        } catch (error: EditingException) {
            assertEquals("EDITING_SHOTS_LIST_INVALID", error.code)
        }
        assertTrue(timeline.doc === before)

        val subtitles = timeline.generateSubtitles(
            mapOf(
                assetId to listOf(
                    UtteranceSpan(1000, 3000, "大家好"),
                    UtteranceSpan(6000, 7500, "厨房做晚饭"),
                    UtteranceSpan(4100, 4900, "切点外的短句"),
                ),
            ),
        )
        assertEquals(2, subtitles.intVal("created"))
        // 「切点外的短句」(4100–4900ms) falls between the two source windows and is ignored silently
        assertEquals(0, subtitles.intVal("skipped"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        // second run is idempotent (overlaps with existing subtitles)
        val again = timeline.generateSubtitles(mapOf(assetId to listOf(UtteranceSpan(1000, 3000, "大家好"))))
        assertEquals(0, again.intVal("created"))

        val summary = EditingDocuments.timelineSummary(timeline.doc)
        assertEquals(2, summary.intVal("video_clip_count"))
        assertEquals(2, summary.intVal("subtitle_count"))
        assertEquals(8000, summary.intVal("duration_ms"))
        assertFalse(summary["is_empty"]?.let { (it as JsonPrimitive).content.toBoolean() } ?: true)
        val subtitleItems = summary.arrVal("items")!!.mapNotNull { it as JsonObject }.filter { it.strVal("kind") == "text" }
        val mapped = subtitleItems.first { it.strVal("content") == "厨房做晚饭" }
        assertEquals(5000, mapped.intVal("timeline_start_ms"))
        assertEquals(1500, mapped.intVal("duration_ms"))

        val projection = EditingDocuments.projection(timeline.doc, null, false)
        assertEquals(2, projection.objVal("counts")?.intVal("video_clips"))
        assertEquals(2, projection.objVal("counts")?.intVal("text_items"))
        assertFalse(projection["is_draft"]!!.let { (it as JsonPrimitive).content.toBoolean() })
        val tracks = projection.objVal("sequence")?.arrVal("tracks")!!.mapNotNull { it as JsonObject }
        assertTrue(tracks.any { it.strVal("type") == "subtitle" && it.arrVal("items")!!.size == 2 })
    }

    @Test
    fun deletingFirstClipRippleKeepsSystemSubtitlesInSync() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val first = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 6000)
        val second = timeline.addClip(assetId, sourceInMs = 1000, sourceOutMs = 7500)
        timeline.generateSubtitles(
            mapOf(
                assetId to listOf(
                    UtteranceSpan(1152, 3904, "大家好"),
                    UtteranceSpan(4736, 7500, "厨房做晚饭"),
                ),
            ),
        )
        assertEquals(4, EditingDocuments.timelineSummary(timeline.doc).intVal("subtitle_count"))
        timeline.deleteItem(first.strVal("id")!!, "ripple")
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        val after = EditingDocuments.timelineSummary(timeline.doc)
        assertEquals(1, after.intVal("video_clip_count"))
        assertEquals(0, timeline.findItem(second.strVal("id")!!)?.intVal("timeline_start_ms"))
        assertEquals(6500, after.intVal("duration_ms"))
        val texts = after.arrVal("items")!!.mapNotNull { it as JsonObject }.filter { it.strVal("kind") == "text" }
        assertEquals(2, texts.size)
        val firstSubtitle = texts.minByOrNull { it.intVal("timeline_start_ms") ?: 0 }!!
        assertEquals(152, firstSubtitle.intVal("timeline_start_ms"))
    }

    @Test
    fun storyboardAttachBindsSequenceAndTracksBeatLanding() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        timeline.applyShotsList(
            JsonArray(
                listOf(
                    buildJsonObject {
                        put("asset_id", assetId)
                        put("source_in_ms", 0)
                        put("source_out_ms", 5000)
                        put("beat_id", "bt_111111111111")
                    },
                ),
            ),
        )
        val storyboard = buildJsonObject {
            put("id", "sbd_111111111111")
            put("name", "测试故事板")
            put("revision", 1)
            put("mode", "beats")
            put("status", "draft")
            put("target_duration_ms", 5000)
            put("duration_range_ms", JsonArray(listOf(JsonPrimitive(4500), JsonPrimitive(5500))))
            put("beats", JsonArray(listOf(buildJsonObject {
                put("id", "bt_111111111111")
                put("order", 1)
                put("purpose", "开场")
                put("duration_range_ms", JsonArray(listOf(JsonPrimitive(4000), JsonPrimitive(6000))))
            })))
        }
        val attached = EditingDocuments.attachStoryboard(timeline.doc, storyboard)
        val bound = WorkingTimeline(project.id, attached)
        assertTrue(EditingDocuments.validate(bound.doc).isEmpty())
        assertEquals("sbd_111111111111", EditingDocuments.storyboardFor(bound.doc)?.strVal("id"))
        val summary = EditingDocuments.timelineSummary(bound.doc)
        val beat = summary.objVal("storyboard")?.arrVal("beats")!!.first() as JsonObject
        assertEquals(1, beat.intVal("landed_clips"))
        val projection = EditingDocuments.projection(bound.doc, "drf_111111111111", true)
        assertEquals("sbd_111111111111", projection.objVal("sequence")?.objVal("storyboard")?.strVal("id"))
        assertTrue(projection["is_draft"]!!.let { (it as JsonPrimitive).content.toBoolean() })
    }
}
