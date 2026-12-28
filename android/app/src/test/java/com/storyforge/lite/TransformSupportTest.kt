package com.storyforge.lite

import com.storyforge.lite.data.ProjectRecord
import com.storyforge.lite.editing.AssetSyncInfo
import com.storyforge.lite.editing.EditingDocuments
import com.storyforge.lite.editing.EditingException
import com.storyforge.lite.editing.TransformSupport
import com.storyforge.lite.editing.WorkingTimeline
import com.storyforge.lite.editing.arrVal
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

class TransformSupportTest {
    private val now = "2026-12-28T12:00:00.000Z"
    private val project = ProjectRecord("project_eeeeeeeeeeee", "变换测试", "uploaded", "landscape", null, now, now)
    private val videoAssetId = EditingDocuments.assetIdForMedia("media_v")
    private val imageAssetId = EditingDocuments.assetIdForMedia("media_img")
    private val audioAssetId = EditingDocuments.assetIdForMedia("media_aud")
    private val videoInfo = AssetSyncInfo("media_v", "demo.mp4", "video", 1024, "source/demo.mp4", "a", 20000, "ready", null)
    private val imageInfo = AssetSyncInfo("media_img", "sticker.png", "image", 1024, "source/sticker.png", "b", null, "missing", null)
    private val audioInfo = AssetSyncInfo("media_aud", "music.ogg", "audio", 1024, "source/music.ogg", "d", 8000, "missing", null)

    private fun initialDoc(): JsonObject =
        EditingDocuments.initialDocument(project, listOf(videoInfo, imageInfo, audioInfo), now, "test")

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

    private fun framesJson(vararg frames: JsonObject): JsonArray = JsonArray(frames.toList())

    private fun frame(at: Int, value: Double, easing: String = "linear"): JsonObject = buildJsonObject {
        put("at_ms", at)
        put("value", value)
        put("easing", easing)
    }

    @Test
    fun easingAndEvaluationMatchPcAnimation() {
        assertEquals(0.5, TransformSupport.applyEasing(0.5, "linear"), 1e-12)
        assertEquals(0.125, TransformSupport.applyEasing(0.5, "ease_in"), 1e-12)
        assertEquals(0.875, TransformSupport.applyEasing(0.5, "ease_out"), 1e-12)
        assertEquals(0.5, TransformSupport.applyEasing(0.5, "ease_in_out"), 1e-12)
        assertEquals(0.0625, TransformSupport.applyEasing(0.25, "ease_in_out"), 1e-12)
        assertEquals(0.9375, TransformSupport.applyEasing(0.75, "ease_in_out"), 1e-12)
        assertEquals(0.0, TransformSupport.applyEasing(-1.0, "ease_in"), 1e-12)
        assertEquals(1.0, TransformSupport.applyEasing(2.0, "ease_out"), 1e-12)

        val linear = listOf(TransformSupport.Keyframe(0, 0.0), TransformSupport.Keyframe(1000, 100.0))
        assertEquals(0.0, TransformSupport.evaluateNumber(42.0, linear, -50.0), 1e-12)
        assertEquals(50.0, TransformSupport.evaluateNumber(42.0, linear, 500.0), 1e-12)
        assertEquals(100.0, TransformSupport.evaluateNumber(42.0, linear, 1500.0), 1e-12)
        assertEquals(7.0, TransformSupport.evaluateNumber(7.0, emptyList(), 500.0), 1e-12)
        assertEquals(33.0, TransformSupport.evaluateNumber(7.0, listOf(TransformSupport.Keyframe(200, 33.0)), 0.0), 1e-12)

        val easeIn = listOf(TransformSupport.Keyframe(0, 0.0, "ease_in"), TransformSupport.Keyframe(1000, 100.0))
        assertEquals(12.5, TransformSupport.evaluateNumber(0.0, easeIn, 500.0), 1e-9)
        val easeOut = listOf(TransformSupport.Keyframe(0, 0.0, "ease_out"), TransformSupport.Keyframe(1000, 100.0))
        assertEquals(87.5, TransformSupport.evaluateNumber(0.0, easeOut, 500.0), 1e-9)
        val easeInOut = listOf(TransformSupport.Keyframe(0, 0.0, "ease_in_out"), TransformSupport.Keyframe(1000, 100.0))
        assertEquals(6.25, TransformSupport.evaluateNumber(0.0, easeInOut, 250.0), 1e-9)
        assertEquals(93.75, TransformSupport.evaluateNumber(0.0, easeInOut, 750.0), 1e-9)

        // Left frame easing controls the segment; later segments use their own left frame.
        val steps = listOf(
            TransformSupport.Keyframe(0, 0.0, "ease_in"),
            TransformSupport.Keyframe(1000, 10.0, "linear"),
            TransformSupport.Keyframe(2000, 30.0, "ease_out"),
        )
        assertEquals(1.25, TransformSupport.evaluateNumber(0.0, steps, 500.0), 1e-9)
        assertEquals(20.0, TransformSupport.evaluateNumber(0.0, steps, 1500.0), 1e-9)
        assertEquals(30.0, TransformSupport.evaluateNumber(0.0, steps, 2000.0), 1e-9)

        // Duplicate timestamps are rejected by validation; evaluation clamps at the first frame.
        val duplicate = listOf(TransformSupport.Keyframe(500, 1.0), TransformSupport.Keyframe(500, 2.0))
        assertEquals(1.0, TransformSupport.evaluateNumber(0.0, duplicate, 500.0), 1e-12)

        val transform = buildJsonObject {
            put("x", 10.0)
            put("y", -5.0)
            put("scale", 1.0)
            put("rotation", 0.0)
            put("opacity", 1.0)
            put("keyframes", buildJsonObject {
                put("x", framesJson(frame(0, 0.0, "ease_in"), frame(1000, 100.0)))
                put("opacity", framesJson(frame(0, 0.0), frame(2000, 1.0)))
            })
        }
        val values = TransformSupport.evaluate(transform, 500.0)
        assertEquals(12.5, values.x, 1e-9)
        assertEquals(-5.0, values.y, 1e-9)
        assertEquals(1.0, values.scale, 1e-9)
        assertEquals(0.0, values.rotation, 1e-9)
        assertEquals(0.25, values.opacity, 1e-9)
        val neutral = TransformSupport.parse(null)
        assertTrue(neutral.isNeutral())
        assertFalse(TransformSupport.parse(transform).isNeutral())
        assertEquals(listOf(0, 1000, 2000), TransformSupport.parse(transform).keyframeTimes())
    }

    @Test
    fun validationEnforcesKeyframeContract() {
        val valid = buildJsonObject {
            put("x", 12.0)
            put("y", -3.0)
            put("scale", 1.5)
            put("rotation", 45.0)
            put("opacity", 0.8)
            put("anchor", "center")
            put("keyframes", buildJsonObject {
                put("x", framesJson(
                    buildJsonObject { put("at_ms", 0); put("value", 0.0); put("easing", "linear"); put("custom", "keep") },
                    buildJsonObject { put("at_ms", 500); put("value", 100.0); put("easing", "ease_in_out") },
                ))
                put("opacity", framesJson(
                    buildJsonObject { put("at_ms", 0); put("value", 0.2) },
                    buildJsonObject { put("at_ms", 1000); put("value", 0.9); put("easing", "ease_out") },
                ))
            })
        }
        assertTrue(TransformSupport.validateTransform(valid, 1000, "t").isEmpty())

        fun issuesOf(transform: JsonObject, duration: Int = 1000): List<String> =
            TransformSupport.validateTransform(transform, duration, "t")

        assertTrue(issuesOf(buildJsonObject { put("x", "bad") }).any { it.contains("必须为数字") })
        assertTrue(issuesOf(buildJsonObject { put("scale", 0.0) }).any { it.contains("scale") })
        assertTrue(issuesOf(buildJsonObject { put("rotation", 3601.0) }).any { it.contains("rotation") })
        assertTrue(issuesOf(buildJsonObject { put("opacity", 1.2) }).any { it.contains("opacity") })
        assertTrue(issuesOf(buildJsonObject { put("anchor", "middle") }).any { it.contains("anchor") })
        assertTrue(issuesOf(buildJsonObject { put("keyframes", JsonPrimitive("bad")) }).any { it.contains("keyframes") })
        assertTrue(issuesOf(buildJsonObject {
            put("keyframes", buildJsonObject { put("z", JsonArray(emptyList())) })
        }).any { it.contains("未知") })
        assertTrue(issuesOf(buildJsonObject {
            put("keyframes", buildJsonObject { put("x", JsonPrimitive("bad")) })
        }).any { it.contains("数组") })
        assertTrue(issuesOf(buildJsonObject {
            put("keyframes", buildJsonObject { put("x", JsonArray(listOf(JsonPrimitive("bad")))) })
        }).any { it.contains("对象") })
        assertTrue(issuesOf(buildJsonObject {
            put("keyframes", buildJsonObject { put("x", framesJson(frame(0, 0.0), frame(0, 1.0))) })
        }).any { it.contains("严格递增") })
        assertTrue(issuesOf(buildJsonObject {
            put("keyframes", buildJsonObject { put("x", framesJson(frame(100, 0.0), frame(50, 1.0))) })
        }).any { it.contains("严格递增") })
        assertTrue(issuesOf(buildJsonObject {
            put("keyframes", buildJsonObject { put("x", framesJson(frame(-1, 0.0))) })
        }).any { it.contains("不能为负") })
        assertTrue(issuesOf(buildJsonObject {
            put("keyframes", buildJsonObject { put("x", framesJson(frame(1001, 0.0))) })
        }).any { it.contains("超出片段时长") })
        assertTrue(issuesOf(buildJsonObject {
            put("keyframes", buildJsonObject { put("scale", framesJson(frame(0, 0.001))) })
        }).any { it.contains("超出范围") })
        assertTrue(issuesOf(buildJsonObject {
            put("keyframes", buildJsonObject { put("opacity", framesJson(frame(0, 1.5))) })
        }).any { it.contains("超出范围") })
        assertTrue(issuesOf(buildJsonObject {
            put("keyframes", buildJsonObject { put("x", framesJson(frame(0, 0.0, "bogus"))) })
        }).any { it.contains("easing") })
        assertTrue(issuesOf(buildJsonObject {
            put("keyframes", buildJsonObject {
                put("x", framesJson(buildJsonObject { put("at_ms", 1.5); put("value", 0.0) }))
            })
        }).any { it.contains("整数") })
        assertTrue(issuesOf(buildJsonObject {
            put("keyframes", buildJsonObject { put("x", framesJson(buildJsonObject { put("at_ms", 0); put("value", "1") })) })
        }).any { it.contains("value") })
        val tooMany = JsonArray((0..200).map { frame(it * 2, it.toDouble()) })
        assertTrue(issuesOf(buildJsonObject {
            put("keyframes", buildJsonObject { put("x", tooMany) })
        }, 1000).any { it.contains("200") })
        // 200 frames at ms 0..398 is fine when duration allows; validation still requires <= duration.
        val exactly200 = JsonArray((0 until 200).map { frame(it, it.toDouble()) })
        assertTrue(TransformSupport.validateTransform(buildJsonObject {
            put("keyframes", buildJsonObject { put("x", exactly200) })
        }, 1000, "t").isEmpty())
    }

    @Test
    fun projectionMergeNormalizeAndSliceMatchPc() {
        val original = buildJsonObject {
            put("x", 24.0)
            put("custom_transform", "keep")
            put("keyframes", buildJsonObject {
                put("x", framesJson(
                    frame(0, 0.0, "ease_in"),
                    frame(500, 50.0, "linear"),
                    frame(1500, 150.0, "ease_out"),
                    frame(2500, 250.0),
                ))
                put("opacity", framesJson(frame(0, 1.0), frame(800, 0.5)))
            })
        }
        val projected = TransformSupport.projectedTransform(buildJsonObject { put("custom", 1) })
        assertEquals(0.0, projected.doubleVal("x"))
        assertEquals(1.0, projected.doubleVal("scale"))
        assertEquals("center", projected.strVal("anchor"))
        assertEquals(1, projected.intVal("custom"))

        val merged = TransformSupport.mergeTransform(original, buildJsonObject { put("scale", 2.0) })
        assertEquals(24.0, merged.doubleVal("x"))
        assertEquals(2.0, merged.doubleVal("scale"))
        assertEquals("keep", merged.strVal("custom_transform"))
        assertNotNull(merged.objVal("keyframes")?.arrVal("x"))
        assertEquals(4, merged.objVal("keyframes")?.arrVal("x")?.size)

        val normalized = TransformSupport.normalizeTransform(original, 1200)!!
        assertEquals(2, normalized.objVal("keyframes")?.arrVal("x")?.size)
        assertEquals(2, normalized.objVal("keyframes")?.arrVal("opacity")?.size)
        assertEquals("keep", normalized.strVal("custom_transform"))
        val normalizedShort = TransformSupport.normalizeTransform(original, 400)!!
        assertEquals(1, normalizedShort.objVal("keyframes")?.arrVal("x")?.size)
        assertEquals(1, normalizedShort.objVal("keyframes")?.arrVal("opacity")?.size)
        assertEquals(0, (normalizedShort.objVal("keyframes")?.arrVal("opacity")?.get(0) as JsonObject).intVal("at_ms"))
        val noKeyframes = TransformSupport.normalizeTransform(buildJsonObject {
            put("x", 5.0)
            put("keyframes", buildJsonObject { put("x", framesJson(frame(100, 1.0))) })
        }, 50)!!
        assertEquals(JsonObject(emptyMap()), noKeyframes.objVal("keyframes"))

        // slice_transform at 1000ms for the right half of a 2000ms clip.
        val right = TransformSupport.sliceTransform(original, 1000, 2000)!!
        assertEquals("keep", right.strVal("custom_transform"))
        val rightX = right.objVal("keyframes")?.arrVal("x")!!
        assertEquals(3, rightX.size)
        val boundary = rightX[0] as JsonObject
        assertEquals(0, boundary.intVal("at_ms"))
        assertEquals(TransformSupport.evaluate(original, 1000.0).x, boundary.doubleVal("value")!!, 1e-9)
        assertEquals("linear", boundary.strVal("easing"))
        assertEquals(500, (rightX[1] as JsonObject).intVal("at_ms"))
        assertEquals(150.0, (rightX[1] as JsonObject).doubleVal("value")!!, 1e-9)
        assertEquals(1500, (rightX[2] as JsonObject).intVal("at_ms"))
        // Continuity at the cut: right(0) == original(offset).
        assertEquals(TransformSupport.evaluate(original, 1000.0).x, TransformSupport.evaluate(right, 0.0).x, 1e-9)
        assertEquals(TransformSupport.evaluate(original, 1000.0).opacity, TransformSupport.evaluate(right, 0.0).opacity, 1e-9)
        // 2500ms frame (-1000 = 1500) is kept; a frame beyond right duration would be dropped.
        val rightShort = TransformSupport.sliceTransform(original, 1000, 700)!!
        assertEquals(2, rightShort.objVal("keyframes")?.arrVal("x")?.size)
        // upsert/remove helpers keep other properties and replace same timestamp.
        val upserted = TransformSupport.upsertKeyframe(original, "x", 500, 77.0, "ease_out")
        assertEquals(4, upserted.objVal("keyframes")?.arrVal("x")?.size)
        assertEquals(77.0, (upserted.objVal("keyframes")?.arrVal("x")?.get(1) as JsonObject).doubleVal("value")!!, 1e-9)
        assertEquals("ease_out", (upserted.objVal("keyframes")?.arrVal("x")?.get(1) as JsonObject).strVal("easing"))
        val removed = TransformSupport.removeKeyframe(original, "x", 500)
        assertEquals(3, removed.objVal("keyframes")?.arrVal("x")?.size)
        assertTrue(TransformSupport.removeKeyframe(buildJsonObject {
            put("keyframes", buildJsonObject { put("x", framesJson(frame(0, 1.0))) })
        }, "x", 0).objVal("keyframes")?.isEmpty() == true)
    }

    @Test
    fun timelineReadsWritesAndNormalizesTransformAcrossItemKinds() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val clip = timeline.addClip(videoAssetId, sourceInMs = 0, sourceOutMs = 4000, timelineStartMs = 0, createdBy = "user")
        val clipId = clip.strVal("id")!!
        val text = timeline.addText(buildJsonObject {
            put("content", "标题")
            put("timeline_start_ms", 0)
            put("duration_ms", 3000)
            put("role", "title")
        }, createdBy = "user")
        val textId = text.strVal("id")!!
        val overlay = timeline.addOverlay(imageAssetId, timelineStartMs = 0, durationMs = 2000, createdBy = "user")
        val overlayId = overlay.strVal("id")!!

        val clipTransform = buildJsonObject {
            put("x", 10.0)
            put("scale", 1.25)
            put("custom_transform", "keep")
            put("keyframes", buildJsonObject {
                put("x", framesJson(frame(0, 0.0), frame(2000, 200.0, "ease_out")))
                put("opacity", framesJson(frame(500, 1.0), frame(1500, 0.2)))
            })
        }
        val updatedClip = timeline.updateItem(clipId, buildJsonObject { put("transform", clipTransform) }, "user")
        assertEquals("keep", updatedClip.objVal("transform")?.strVal("custom_transform"))
        assertEquals(2, updatedClip.objVal("transform")?.objVal("keyframes")?.arrVal("x")?.size)
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        // Text and overlay share the same reader/writer.
        timeline.updateItem(textId, buildJsonObject {
            put("transform", buildJsonObject {
                put("y", -40.0)
                put("keyframes", buildJsonObject { put("scale", framesJson(frame(0, 1.0), frame(1000, 1.5, "ease_in"))) })
            })
        }, "user")
        timeline.updateItem(overlayId, buildJsonObject {
            put("transform", buildJsonObject {
                put("rotation", 30.0)
                put("keyframes", buildJsonObject { put("rotation", framesJson(frame(0, 0.0), frame(1500, 90.0))) })
            })
        }, "user")
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        val projection = EditingDocuments.projection(timeline.doc, null, false)
        val projectedClip = projection.objVal("sequence")?.arrVal("tracks")?.mapNotNull { it as? JsonObject }
            ?.firstOrNull { it.strVal("type") == "video" }?.arrVal("items")
            ?.mapNotNull { it as? JsonObject }?.first { it.strVal("id") == clipId }
        assertEquals(1.25, projectedClip?.objVal("transform")?.doubleVal("scale"))
        assertEquals("keep", projectedClip?.objVal("transform")?.strVal("custom_transform"))
        val projectedText = projection.objVal("sequence")?.arrVal("tracks")?.mapNotNull { it as? JsonObject }
            ?.firstOrNull { it.strVal("type") == "subtitle" }?.arrVal("items")
            ?.mapNotNull { it as? JsonObject }?.first { it.strVal("id") == textId }
        assertEquals(-40.0, projectedText?.objVal("transform")?.doubleVal("y"))
        assertNotNull(projectedText?.objVal("transform")?.objVal("keyframes")?.arrVal("scale"))
        val projectedOverlay = projection.objVal("sequence")?.arrVal("tracks")?.mapNotNull { it as? JsonObject }
            ?.firstOrNull { it.strVal("type") == "overlay" }?.arrVal("items")
            ?.mapNotNull { it as? JsonObject }?.first { it.strVal("id") == overlayId }
        assertEquals(30.0, projectedOverlay?.objVal("transform")?.doubleVal("rotation"))
        assertEquals(0.0, projectedOverlay?.objVal("transform")?.doubleVal("x"))

        // Invalid payloads are rejected with the documented codes and leave the document untouched.
        expectError("EDITING_VALIDATION_FAILED") {
            timeline.updateItem(clipId, buildJsonObject {
                put("transform", buildJsonObject {
                    put("keyframes", buildJsonObject { put("x", framesJson(frame(5000, 1.0))) })
                })
            }, "user")
        }
        expectError("EDITING_VALIDATION_FAILED") {
            timeline.updateItem(clipId, buildJsonObject {
                put("transform", buildJsonObject {
                    put("keyframes", buildJsonObject { put("x", framesJson(frame(0, 0.0), frame(0, 1.0))) })
                })
            }, "user")
        }
        expectError("EDITING_VALIDATION_FAILED") {
            timeline.updateItem(textId, buildJsonObject {
                put("transform", buildJsonObject { put("opacity", 2.0) })
            }, "user")
        }
        expectError("EDITING_VALIDATION_FAILED") {
            timeline.updateItem(overlayId, buildJsonObject {
                put("transform", buildJsonObject {
                    put("keyframes", buildJsonObject { put("scale", framesJson(frame(0, 20.0))) })
                })
            }, "user")
        }
        expectError("EDITING_VALIDATION_FAILED") {
            timeline.updateItem(clipId, buildJsonObject {
                put("transform", buildJsonObject {
                    put("keyframes", buildJsonObject { put("x", framesJson(frame(0, 0.0, "bogus"))) })
                })
            }, "user")
        }
        expectError("EDITING_OP_INVALID") {
            timeline.updateItem(clipId, buildJsonObject { put("transform", JsonPrimitive("bad")) }, "user")
        }
        assertEquals(2, itemsOfTrack(timeline.doc, "video").first().objVal("transform")?.objVal("keyframes")?.arrVal("x")?.size)

        // Null resets to the default transform (clears keyframes) for any kind.
        val resetText = timeline.updateItem(textId, buildJsonObject { put("transform", JsonNull) }, "user")
        assertEquals(0.0, resetText.objVal("transform")?.doubleVal("y"))
        assertNull(resetText.objVal("transform")?.objVal("keyframes"))

        // Duplicate keeps keyframes intact.
        val duplicate = timeline.duplicateItem(clipId)
        val dupId = duplicate.strVal("id")!!
        val dupItem = itemsOfTrack(timeline.doc, "video").first { it.strVal("id") == dupId }
        assertEquals(2, dupItem.objVal("transform")?.objVal("keyframes")?.arrVal("x")?.size)
        timeline.deleteItem(dupId, mode = "lift")

        // Trim/split normalize/slice keyframes.
        val split = timeline.splitItem(clipId, 1000)
        val leftId = split.strVal("id")!!
        val videoItems = itemsOfTrack(timeline.doc, "video")
        val left = videoItems.first { it.strVal("id") == leftId }
        val right = videoItems.first { it.strVal("id") != leftId }
        assertEquals(1, left.objVal("transform")?.objVal("keyframes")?.arrVal("x")?.size)
        assertEquals(1, left.objVal("transform")?.objVal("keyframes")?.arrVal("opacity")?.size)
        val rightX = right.objVal("transform")?.objVal("keyframes")?.arrVal("x")!!
        assertEquals(0, (rightX[0] as JsonObject).intVal("at_ms"))
        val originalX = TransformSupport.evaluate(clipTransform, 1000.0).x
        assertEquals(originalX, (rightX[0] as JsonObject).doubleVal("value")!!, 1e-9)
        assertEquals(2, rightX.size) // synthetic 0ms frame + shifted 2000ms frame at 1000ms
        assertEquals(1000, (rightX[1] as JsonObject).intVal("at_ms"))
        val rightOpacity = right.objVal("transform")?.objVal("keyframes")?.arrVal("opacity")!!
        assertEquals(2, rightOpacity.size) // synthetic 0ms + shifted 1500ms frame at 500ms
        assertEquals(500, (rightOpacity[1] as JsonObject).intVal("at_ms"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
    }

    @Test
    fun trimAndSpeedChangesNormalizeOutOfRangeKeyframes() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val clip = timeline.addClip(videoAssetId, sourceInMs = 0, sourceOutMs = 4000, timelineStartMs = 0, createdBy = "user")
        val clipId = clip.strVal("id")!!
        val overlay = timeline.addOverlay(imageAssetId, timelineStartMs = 0, durationMs = 2000, createdBy = "user")
        val overlayId = overlay.strVal("id")!!
        timeline.updateItem(clipId, buildJsonObject {
            put("transform", buildJsonObject {
                put("keyframes", buildJsonObject {
                    put("x", framesJson(frame(0, 0.0), frame(1500, 30.0), frame(3000, 60.0)))
                })
            })
        }, "user")
        timeline.updateItem(overlayId, buildJsonObject {
            put("transform", buildJsonObject {
                put("keyframes", buildJsonObject {
                    put("scale", framesJson(frame(0, 1.0), frame(500, 1.2), frame(1500, 1.5)))
                })
            })
        }, "user")
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        // Right trim to 2000ms drops the 3000ms frame.
        val trimmed = timeline.trimClip(clipId, sourceOutMs = 2000, updatedBy = "user")
        val trimmedX = trimmed.objVal("transform")?.objVal("keyframes")?.arrVal("x")!!
        assertEquals(listOf(0, 1500), trimmedX.mapNotNull { (it as JsonObject).intVal("at_ms") })
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        // Halving duration via speed 2x (4000 -> 2000ms source range) drops frames past 2000ms.
        val sped = timeline.setPlayback(clipId, speed = 2.0, speedCurve = null, hasSpeedCurve = false)
        assertEquals(1000, EditingDocuments.itemDurationMs(sped))
        val spedX = sped.objVal("transform")?.objVal("keyframes")?.arrVal("x")!!
        assertEquals(listOf(0), spedX.mapNotNull { (it as JsonObject).intVal("at_ms") })
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        // Overlay right trim to 800ms drops the 1500ms frame and keeps 0/500.
        val trimmedOverlay = timeline.trimClip(overlayId, timelineDurationMs = 800, updatedBy = "user")
        val overlayScale = trimmedOverlay.objVal("transform")?.objVal("keyframes")?.arrVal("scale")!!
        assertEquals(listOf(0, 500), overlayScale.mapNotNull { (it as JsonObject).intVal("at_ms") })
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        // Explicit transform patch whose keyframes exceed the new duration is rejected (422 path).
        expectError("EDITING_VALIDATION_FAILED") {
            timeline.updateItem(clipId, buildJsonObject {
                put("duration_ms", 500)
                put("transform", buildJsonObject {
                    put("keyframes", buildJsonObject { put("x", framesJson(frame(0, 0.0), frame(800, 10.0))) })
                })
            }, "user")
        }
    }
}
