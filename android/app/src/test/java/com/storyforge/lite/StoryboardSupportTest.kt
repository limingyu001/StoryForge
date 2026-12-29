package com.storyforge.lite

import com.storyforge.lite.data.ProjectRecord
import com.storyforge.lite.editing.AssetSyncInfo
import com.storyforge.lite.editing.EditingDocuments
import com.storyforge.lite.editing.EditingException
import com.storyforge.lite.editing.StoryboardSupport
import com.storyforge.lite.editing.WorkingTimeline
import com.storyforge.lite.editing.arrVal
import com.storyforge.lite.editing.intVal
import com.storyforge.lite.editing.objVal
import com.storyforge.lite.editing.strVal
import com.storyforge.lite.editing.withKey
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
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

class StoryboardSupportTest {
    private val now = "2026-12-29T07:00:00.000Z"
    private val project = ProjectRecord("project_aaaaaaaaaaaa", "分镜测试", "uploaded", "portrait", null, now, now)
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

    private fun range(low: Int, high: Int): JsonArray = buildJsonArray {
        add(JsonPrimitive(low)); add(JsonPrimitive(high))
    }

    private fun beatPayload(order: Int, purpose: String, low: Int, high: Int, target: Int = (low + high) / 2): JsonObject = buildJsonObject {
        put("order", order)
        put("purpose", purpose)
        put("duration_target_ms", target)
        put("duration_range_ms", range(low, high))
    }

    @Test
    fun beatsStoryboardCrudProjectionApproveBind() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val created = timeline.createStoryboard(
            buildJsonObject {
                put("name", "手动分镜")
                put("mode", "beats")
                put("brief", "开场到收尾")
                put("target_duration_ms", 6000)
                put("duration_range_ms", range(4000, 8000))
                put("custom_board", JsonPrimitive("keep-board"))
                put("beats", buildJsonArray {
                    add(buildJsonObject {
                        put("order", 1)
                        put("purpose", "开场")
                        put("narrative_role", "hook")
                        put("duration_target_ms", 3000)
                        put("duration_range_ms", range(2000, 4000))
                        put("preferred_asset_ids", buildJsonArray { add(JsonPrimitive(assetId)) })
                        put("custom_beat", JsonPrimitive("keep-beat"))
                    })
                    add(beatPayload(2, "收尾", 2000, 4000, 3000))
                })
            },
        )
        val storyboardId = created.strVal("id")!!
        assertTrue(Regex("^sbd_[a-f0-9]{12}$").matches(storyboardId))
        assertEquals(1, created.intVal("revision"))
        val beats = created.arrVal("beats")!!.map { it as JsonObject }
        assertEquals(2, beats.size)
        assertTrue(Regex("^bt_[a-f0-9]{12}$").matches(beats[0].strVal("id")!!))
        assertEquals("hook", beats[0].strVal("narrative_role"))
        assertEquals("keep-beat", beats[0].strVal("custom_beat"))
        assertEquals("keep-board", created.strVal("custom_board"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        val projection = EditingDocuments.projection(timeline.doc, null, false)
        val sequence = projection.objVal("sequence")!!
        assertEquals(1, projection.arrVal("storyboards")!!.size)
        val storyboardView = projection.arrVal("storyboards")!![0] as JsonObject
        assertEquals("beats", storyboardView.strVal("mode"))
        assertEquals(0, storyboardView.arrVal("issues")!!.size)
        assertTrue(storyboardView.arrVal("warnings")!!.size >= 0)
        val landingBeats = storyboardView.objVal("landing")!!.arrVal("beats")!!.map { it as JsonObject }
        assertEquals("missing", landingBeats[0].strVal("status"))
        assertNull(sequence.objVal("storyboard"))

        expectEditingError("EDITING_STORYBOARD_NOT_APPROVED") { timeline.bindStoryboard(storyboardId) }

        val existingBeatId = beats[0].strVal("id")!!
        val updated = timeline.updateStoryboard(
            storyboardId,
            buildJsonObject {
                put("name", "改后分镜")
                put("beats", buildJsonArray {
                    add(buildJsonObject {
                        put("id", existingBeatId)
                        put("order", 1)
                        put("purpose", "新开场")
                        put("duration_target_ms", 3000)
                        put("duration_range_ms", range(2000, 4000))
                    })
                    add(buildJsonObject {
                        put("order", 2)
                        put("purpose", "新节点")
                        put("duration_target_ms", 2000)
                        put("duration_range_ms", range(1000, 3000))
                    })
                })
            },
        )
        assertEquals(2, updated.intVal("revision"))
        assertEquals("改后分镜", updated.strVal("name"))
        val updatedBeats = updated.arrVal("beats")!!.map { it as JsonObject }
        assertEquals(existingBeatId, updatedBeats[0].strVal("id"))
        assertEquals("keep-beat", updatedBeats[0].strVal("custom_beat"))
        assertNotEquals(existingBeatId, updatedBeats[1].strVal("id"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        val approved = timeline.approveStoryboard(storyboardId)
        assertEquals("approved", approved.strVal("status"))
        assertEquals("user", approved.strVal("approved_by"))
        assertNotNull(approved.strVal("approved_at"))
        assertEquals(3, approved.intVal("revision"))
        val bound = timeline.bindStoryboard(storyboardId)
        assertEquals(3, bound.intVal("revision"))
        val seq = EditingDocuments.firstSequence(timeline.doc)!!
        assertEquals(storyboardId, seq.objVal("storyboard_ref")?.strVal("id"))
        assertEquals(3, seq.objVal("storyboard_ref")?.intVal("revision"))
        assertEquals(2, seq.intVal("revision"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
    }

    @Test
    fun shotsStoryboardCrudLandingAndWarnings() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val board = timeline.createStoryboard(
            buildJsonObject {
                put("name", "镜头分镜")
                put("mode", "shots")
                put("target_duration_ms", 4000)
                put("duration_range_ms", range(3000, 6000))
            },
        )
        val boardId = board.strVal("id")!!
        val shot1 = timeline.addShot(
            boardId,
            buildJsonObject {
                put("intent", "开场镜头")
                put("duration_target_ms", 3000)
                put("duration_range_ms", range(2000, 4000))
                put("candidate_refs", buildJsonArray {
                    add(buildJsonObject {
                        put("asset_id", assetId)
                        put("in_ms", 0)
                        put("out_ms", 3000)
                    })
                })
                put("custom_shot", JsonPrimitive("keep-shot"))
            },
        )
        val shot1Id = shot1.strVal("id")!!
        assertTrue(Regex("^sht_[a-f0-9]{12}$").matches(shot1Id))
        assertEquals(1, shot1.intVal("order"))
        assertEquals("keep-shot", shot1.strVal("custom_shot"))
        val shot2 = timeline.addShot(
            boardId,
            buildJsonObject {
                put("intent", "收尾镜头")
                put("duration_target_ms", 2000)
                put("duration_range_ms", range(1000, 3000))
            },
        )
        assertEquals(2, shot2.intVal("order"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        val updated = timeline.updateShot(
            boardId,
            shot1Id,
            buildJsonObject {
                put("intent", "改后的开场")
                put("status", "approved")
                put("notes", "保留航拍")
            },
        )
        assertEquals("改后的开场", updated.strVal("intent"))
        assertEquals("approved", updated.strVal("status"))
        assertEquals("保留航拍", updated.strVal("notes"))
        assertEquals("keep-shot", updated.strVal("custom_shot"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        timeline.deleteShot(boardId, shot1Id)
        val afterDelete = timeline.doc.arrVal("storyboards")!![0] as JsonObject
        val remaining = afterDelete.arrVal("shots")!!.map { it as JsonObject }
        assertEquals(1, remaining.size)
        assertEquals(shot2.strVal("id"), remaining[0].strVal("id"))
        assertEquals(1, remaining[0].intVal("order"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        // Warnings align with PC: no candidates, total target outside range.
        val warnings = StoryboardSupport.warningsFor(timeline.doc, afterDelete)
        assertTrue(warnings.any { it.contains("还没有候选区间") })
        assertTrue(warnings.any { it.contains("总目标时长") })

        expectEditingError("EDITING_VALIDATION_FAILED") {
            timeline.addShot(boardId, buildJsonObject { put("intent", "坏镜头"); put("duration_target_ms", 0) })
        }
        expectEditingError("EDITING_SHOT_NOT_FOUND") {
            timeline.updateShot(boardId, "sht_000000000000", buildJsonObject { put("intent", "无") })
        }
    }

    @Test
    fun storyboardValidationRejectsPcContractViolations() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val board = timeline.createStoryboard(
            buildJsonObject {
                put("name", "校验故事板")
                put("mode", "shots")
                put("target_duration_ms", 3000)
                put("duration_range_ms", range(1000, 5000))
            },
        )
        val boardId = board.strVal("id")!!
        timeline.addShot(
            boardId,
            buildJsonObject {
                put("intent", "候选越界")
                put("duration_target_ms", 3000)
                put("candidate_refs", buildJsonArray {
                    add(buildJsonObject { put("asset_id", assetId); put("in_ms", 0); put("out_ms", 25000) })
                })
            },
        )
        assertTrue(EditingDocuments.validate(timeline.doc).any { it.contains("超出素材时长") })

        fun badBoard(transform: (JsonObject) -> JsonObject): List<String> {
            val doc = timeline.doc
            val boards = doc.arrVal("storyboards")!!.map { el ->
                val b = el as JsonObject
                if (b.strVal("id") == boardId) transform(b) else b
            }
            return EditingDocuments.validate(doc.withKey("storyboards", JsonArray(boards)))
        }
        assertTrue(badBoard { it.withKey("status", JsonPrimitive("approved")) }.any { it.contains("批准信息") })
        assertTrue(badBoard { it.withKey("mode", JsonPrimitive("beats")) }.isNotEmpty())
        assertTrue(badBoard { it.withKey("name", JsonPrimitive("")) }.isNotEmpty())
        assertTrue(badBoard { it.withKey("duration_range_ms", buildJsonArray { add(JsonPrimitive(5)); add(JsonPrimitive(1)) }) }.isNotEmpty())

        // Beats mode rules: empty beats, order gaps, range intersection, unknown refs, bad role.
        val beatsBoard = timeline.createStoryboard(
            buildJsonObject {
                put("name", "Beats 校验")
                put("mode", "beats")
                put("duration_range_ms", range(4000, 6000))
                put("beats", buildJsonArray {
                    add(beatPayload(1, "甲", 1000, 2000, 1500))
                    add(beatPayload(2, "乙", 1000, 2000, 1500))
                })
            },
        )
        val beatsId = beatsBoard.strVal("id")!!
        fun badBeats(transform: (JsonObject) -> JsonObject): List<String> {
            val doc = timeline.doc
            val boards = doc.arrVal("storyboards")!!.map { el ->
                val b = el as JsonObject
                if (b.strVal("id") == beatsId) transform(b) else b
            }
            return EditingDocuments.validate(doc.withKey("storyboards", JsonArray(boards)))
        }
        assertTrue(badBeats { it.withKey("beats", JsonArray(emptyList())) }.any { it.contains("缺少 beat") })
        assertTrue(badBeats { it.withKey("duration_range_ms", range(9000, 12000)) }.any { it.contains("不相交") })
        assertTrue(badBeats {
            val beats = it.arrVal("beats")!!.map { el -> (el as JsonObject).withKey("order", JsonPrimitive(3)) }
            it.withKey("beats", JsonArray(beats))
        }.any { it.contains("order") })
        assertTrue(badBeats { it.withKey("mode", JsonPrimitive("unknown")) }.any { it.contains("mode 非法") })
    }

    @Test
    fun storyboardRefValidationAndAttachCompatibility() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val board = timeline.createStoryboard(
            buildJsonObject {
                put("name", "P3 兼容")
                put("mode", "beats")
                put("duration_range_ms", range(1000, 5000))
                put("beats", buildJsonArray { add(beatPayload(1, "开场", 1000, 3000, 2000)) })
            },
        )
        val boardId = board.strVal("id")!!
        val seq = EditingDocuments.firstSequence(timeline.doc)!!
        fun withRef(ref: JsonPrimitive?): List<String> {
            val nextSeq = seq.withKey("storyboard_ref", ref ?: JsonPrimitive("bad"))
            val sequences = timeline.doc.arrVal("sequences")!!
            val doc = timeline.doc.withKey("sequences", JsonArray(sequences.mapIndexed { i, el -> if (i == 0) nextSeq else el }))
            return EditingDocuments.validate(doc)
        }
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        val badRef = buildJsonObject { put("id", "sbd_000000000000"); put("revision", 1) }
        val sequences = timeline.doc.arrVal("sequences")!!
        val badDoc = timeline.doc.withKey(
            "sequences",
            JsonArray(sequences.mapIndexed { i, el -> if (i == 0) (el as JsonObject).withKey("storyboard_ref", badRef) else el }),
        )
        assertTrue(EditingDocuments.validate(badDoc).any { it.contains("故事板不存在") })
        val overRev = buildJsonObject { put("id", boardId); put("revision", 5) }
        val overDoc = timeline.doc.withKey(
            "sequences",
            JsonArray(sequences.mapIndexed { i, el -> if (i == 0) (el as JsonObject).withKey("storyboard_ref", overRev) else el }),
        )
        assertTrue(EditingDocuments.validate(overDoc).any { it.contains("revision 不存在") })
        // P3 attachStoryboard auto-binds a draft storyboard (revision 1).
        val attached = EditingDocuments.attachStoryboard(timeline.doc, board)
        assertTrue(EditingDocuments.validate(attached).isEmpty())
        assertNull((attached.arrVal("storyboards")!![0] as JsonObject).strVal("approved_by")?.takeIf { it.isNotBlank() })
        assertFalse(StoryboardSupport.validateStoryboards(attached).isNotEmpty())
    }
}
