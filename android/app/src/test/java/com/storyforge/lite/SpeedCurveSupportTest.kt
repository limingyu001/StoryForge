package com.storyforge.lite

import com.storyforge.lite.data.ProjectRecord
import com.storyforge.lite.editing.AssetSyncInfo
import com.storyforge.lite.editing.EditingDocuments
import com.storyforge.lite.editing.EditingException
import com.storyforge.lite.editing.SpeedCurveSupport
import com.storyforge.lite.editing.UtteranceSpan
import com.storyforge.lite.editing.WorkingTimeline
import com.storyforge.lite.editing.arrVal
import com.storyforge.lite.editing.doubleVal
import com.storyforge.lite.editing.intVal
import com.storyforge.lite.editing.objVal
import com.storyforge.lite.editing.strVal
import com.storyforge.lite.editing.withKey
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import kotlin.math.abs

class SpeedCurveSupportTest {
    private val now = "2026-12-28T06:00:00.000Z"
    private val project = ProjectRecord("project_aaaaaaaaaaaa", "变速曲线测试", "uploaded", "landscape", null, now, now)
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

    private fun initialDoc(): JsonObject =
        EditingDocuments.initialDocument(project, listOf(videoInfo), now, "test")

    private fun json(text: String): JsonObject = Json.parseToJsonElement(text) as JsonObject

    private fun slowFastSlow(): JsonObject = json(
        """{"points":[{"at":0,"speed":0.6,"easing":"ease_in_out"},{"at":0.35,"speed":1.8,"easing":"linear"},{"at":0.65,"speed":1.8,"easing":"ease_in_out"},{"at":1,"speed":0.6,"easing":"linear"}]}""",
    )

    private fun slowInFastOut(): JsonObject = json(
        """{"points":[{"at":0,"speed":0.5,"easing":"ease_in_out"},{"at":0.5,"speed":1,"easing":"ease_in_out"},{"at":1,"speed":2,"easing":"linear"}]}""",
    )

    private fun tracksOf(doc: JsonObject): List<JsonObject> =
        (EditingDocuments.firstSequence(doc)?.arrVal("tracks") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }

    private fun itemsOfTrack(doc: JsonObject, type: String): List<JsonObject> =
        tracksOf(doc).firstOrNull { it.strVal("type") == type }
            ?.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()

    private fun projectionItems(projection: JsonObject, type: String): List<JsonObject> =
        (projection.objVal("sequence")?.arrVal("tracks") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }
            .firstOrNull { it.strVal("type") == type }
            ?.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()

    private fun expectEditingError(code: String, block: () -> Unit) {
        try {
            block()
            fail("expected EditingException $code")
        } catch (error: EditingException) {
            assertEquals(code, error.code)
        }
    }

    @Test
    fun presetsMatchPcAreasSpeedsAndDurations() {
        val catalog = SpeedCurveSupport.presetCatalogJson().mapNotNull { it as? JsonObject }
        assertEquals(4, catalog.size)
        val curves = catalog.associate { (it.strVal("id") ?: "") to (it.objVal("curve") ?: JsonObject(emptyMap())) }
        val areas = mapOf(
            "uniform" to 1.0,
            "slow_in_fast_out" to 1.125,
            "fast_in_slow_out" to 1.125,
            "slow_fast_slow" to 1.38,
        )
        for ((id, expectedArea) in areas) {
            val curve = curves[id] ?: error("missing preset $id")
            assertTrue(SpeedCurveSupport.validateCurve(curve).isEmpty())
            assertEquals(expectedArea, SpeedCurveSupport.curveArea(curve), 1e-6)
        }
        assertEquals(0.5, SpeedCurveSupport.speedAt(SpeedCurveSupport.parseCurve(curves["slow_in_fast_out"]), 0.0), 1e-9)
        assertEquals(2.0, SpeedCurveSupport.speedAt(SpeedCurveSupport.parseCurve(curves["slow_in_fast_out"]), 1.0), 1e-9)
        assertEquals(0.333333333, SpeedCurveSupport.curveProgress(SpeedCurveSupport.parseCurve(curves["slow_in_fast_out"]), 0.5), 1e-6)
        assertEquals(0.666666667, SpeedCurveSupport.curveProgress(SpeedCurveSupport.parseCurve(curves["fast_in_slow_out"]), 0.5), 1e-6)
        assertEquals(0.5, SpeedCurveSupport.curveProgress(SpeedCurveSupport.parseCurve(curves["slow_fast_slow"]), 0.5), 1e-6)
        assertEquals(6000, SpeedCurveSupport.durationMs(0, 6000, 1.0, curves["uniform"]))
        assertEquals(5333, SpeedCurveSupport.durationMs(0, 6000, 1.0, curves["slow_in_fast_out"]))
        assertEquals(5333, SpeedCurveSupport.durationMs(0, 6000, 1.0, curves["fast_in_slow_out"]))
        assertEquals(4348, SpeedCurveSupport.durationMs(0, 6000, 1.0, curves["slow_fast_slow"]))
        assertEquals(4348, SpeedCurveSupport.durationMs(1000, 7000, 1.0, curves["slow_fast_slow"]))
    }

    @Test
    fun linearRampMatchesPcMathAndSourceMapping() {
        val curveElement = json("""{"points":[{"at":0,"speed":0.5,"easing":"linear"},{"at":1,"speed":2.0,"easing":"linear"}]}""")
        val curve = SpeedCurveSupport.parseCurve(curveElement)
        assertNotNull(curve)
        assertEquals(1.25, SpeedCurveSupport.curveArea(curve), 1e-9)
        assertEquals(0.875, SpeedCurveSupport.speedAt(curve, 0.25), 1e-9)
        assertEquals(0.1375, SpeedCurveSupport.curveProgress(curve, 0.25), 1e-6)
        assertEquals(0.25, SpeedCurveSupport.timelineProgressForSource(curve, 0.1375), 1e-4)
        assertEquals(4800, SpeedCurveSupport.durationMs(0, 6000, 1.0, curveElement))
        val sourceAt = SpeedCurveSupport.sourcePositionMs(1000, 7000, 1.0, curve, 4800.0, 1200.0)
        assertEquals(1000.0 + 6000.0 * 0.1375, sourceAt, 0.1)
        val local = SpeedCurveSupport.timelineLocalMs(sourceAt, 1000, 7000, 1.0, curve, 4800)
        assertEquals(1200.0, local, 0.2)
        assertEquals(2400, SpeedCurveSupport.durationMs(0, 6000, 2.0, curveElement))
        assertEquals(2.5, SpeedCurveSupport.effectiveSpeed(2.0, curveElement), 1e-9)
    }

    @Test
    fun durationUsesCeilForUniformAndPcRoundForCurve() {
        val flat = json("""{"points":[{"at":0,"speed":1,"easing":"linear"},{"at":1,"speed":1,"easing":"linear"}]}""")
        assertEquals(4334, SpeedCurveSupport.durationMs(0, 6500, 1.5, null))
        assertEquals(4334, SpeedCurveSupport.durationMs(0, 6500, 1.5, JsonNull))
        assertEquals(4333, SpeedCurveSupport.durationMs(0, 6500, 1.5, flat))
        assertEquals(667, SpeedCurveSupport.durationMs(0, 1000, 1.5, null))
        assertEquals(667, SpeedCurveSupport.durationMs(0, 1000, 1.5, flat))
        val flat15 = json("""{"points":[{"at":0,"speed":1.5,"easing":"linear"},{"at":1,"speed":1.5,"easing":"linear"}]}""")
        assertEquals(2000, SpeedCurveSupport.durationMs(0, 6000, 2.0, flat15))
    }

    @Test
    fun validationNormalizesAndRejectsInvalidCurves() {
        val valid = json(
            """{"extra":"keep","points":[{"at":1,"speed":2,"custom_p":"p2"},{"at":0,"speed":0.5,"easing":"ease_in","custom_p1":"p1"}]}""",
        )
        assertTrue(SpeedCurveSupport.validateCurve(valid).isEmpty())
        val normalized = SpeedCurveSupport.normalizeCurve(valid)
        assertEquals("keep", normalized.strVal("extra"))
        val points = normalized.arrVal("points")!!
        assertEquals(0.0, (points[0] as JsonObject).doubleVal("at")!!, 1e-9)
        assertEquals("ease_in", (points[0] as JsonObject).strVal("easing"))
        assertEquals("p1", (points[0] as JsonObject).strVal("custom_p1"))
        assertEquals("linear", (points[1] as JsonObject).strVal("easing"))
        assertEquals("p2", (points[1] as JsonObject).strVal("custom_p"))
        assertEquals(2.0, (points[1] as JsonObject).doubleVal("speed")!!, 1e-9)
        assertTrue(SpeedCurveSupport.validateCurve(JsonNull).isEmpty())
        assertTrue(SpeedCurveSupport.validateCurve(JsonPrimitive("bad")).isNotEmpty())
        val tooManyPoints = buildJsonObject {
            put("points", buildJsonArray {
                for (index in 0 until 33) {
                    add(buildJsonObject {
                        put("at", index / 32.0)
                        put("speed", 1)
                    })
                }
            })
        }
        val invalid: List<JsonElement> = listOf(
            json("{}"),
            json("""{"points":[]}"""),
            json("""{"points":[{"at":0,"speed":1}]}"""),
            tooManyPoints,
            json("""{"points":["x",{"at":1,"speed":1}]}"""),
            json("""{"points":[{"speed":1},{"at":1,"speed":1}]}"""),
            json("""{"points":[{"at":-0.1,"speed":1},{"at":1,"speed":1}]}"""),
            json("""{"points":[{"at":0,"speed":0.05},{"at":1,"speed":1}]}"""),
            json("""{"points":[{"at":0,"speed":1},{"at":1,"speed":10.5}]}"""),
            json("""{"points":[{"at":0,"speed":1,"easing":"bad"},{"at":1,"speed":1}]}"""),
            json("""{"points":[{"at":0,"speed":1,"easing":null},{"at":1,"speed":1}]}"""),
            json("""{"points":[{"at":0.1,"speed":1},{"at":1,"speed":1}]}"""),
            json("""{"points":[{"at":0,"speed":1},{"at":0.9,"speed":1}]}"""),
            json("""{"points":[{"at":0,"speed":1},{"at":0,"speed":1}]}"""),
            json("""{"points":[{"at":0,"speed":1},{"at":"0.5","speed":1},{"at":1,"speed":1}]}"""),
        )
        for (case in invalid) {
            assertTrue("expected invalid: $case", SpeedCurveSupport.validateCurve(case).isNotEmpty())
        }
    }

    @Test
    fun sliceCurveMatchesPcAndPreservesExtras() {
        val curve = slowFastSlow().withKey("custom_curve", JsonPrimitive("keep"))
        val (left, right) = SpeedCurveSupport.sliceCurve(curve, 0.4)
        assertNotNull(left)
        assertNotNull(right)
        assertTrue(SpeedCurveSupport.validateCurve(left!!).isEmpty())
        assertTrue(SpeedCurveSupport.validateCurve(right!!).isEmpty())
        assertEquals(1.275, SpeedCurveSupport.curveArea(left), 1e-5)
        assertEquals(1.45, SpeedCurveSupport.curveArea(right), 1e-5)
        val leftPoints = left.arrVal("points")!!.map { it as JsonObject }
        val rightPoints = right.arrVal("points")!!.map { it as JsonObject }
        assertEquals(3, leftPoints.size)
        assertEquals(0.875, leftPoints[1].doubleVal("at")!!, 1e-4)
        assertEquals(1.8, leftPoints[1].doubleVal("speed")!!, 1e-6)
        assertEquals("linear", leftPoints[1].strVal("easing"))
        assertEquals(3, rightPoints.size)
        assertEquals(0.4166666667, rightPoints[1].doubleVal("at")!!, 1e-4)
        assertEquals("ease_in_out", rightPoints[1].strVal("easing"))
        assertEquals(1.0, rightPoints.last().doubleVal("at")!!, 1e-9)
        assertEquals("keep", left.strVal("custom_curve"))
        assertEquals("keep", right.strVal("custom_curve"))
        val (edgeLeft, edgeRight) = SpeedCurveSupport.sliceCurve(slowFastSlow(), 0.5)
        assertEquals(3, edgeLeft!!.arrVal("points")!!.size)
        assertEquals(0.7, (edgeLeft.arrVal("points")!![1] as JsonObject).doubleVal("at")!!, 1e-4)
        assertEquals(0.3, (edgeRight!!.arrVal("points")!![1] as JsonObject).doubleVal("at")!!, 1e-4)
        assertEquals(1.38, SpeedCurveSupport.curveArea(edgeLeft), 1e-5)
        assertEquals(1.38, SpeedCurveSupport.curveArea(edgeRight), 1e-5)
        val (noneLeft, noneRight) = SpeedCurveSupport.sliceCurve(null, 0.5)
        assertNull(noneLeft)
        assertNull(noneRight)
    }

    @Test
    fun playbackSegmentsReproducePcDurationAndShape() {
        val curveElement = slowInFastOut()
        val segments = SpeedCurveSupport.playbackSegments(curveElement, 1.0, 6000)
        assertTrue(segments.size in 16..64)
        assertEquals(0L, segments.first().startUs)
        for (index in 1 until segments.size) {
            assertTrue(segments[index].startUs > segments[index - 1].startUs)
            assertTrue(segments[index].speed > 0.0)
        }
        assertEquals(0.5, segments.first().speed, 0.1)
        assertEquals(2.0, segments.last().speed, 0.1)
        var outputUs = 0.0
        for (index in segments.indices) {
            val start = segments[index].startUs
            val end = if (index + 1 < segments.size) segments[index + 1].startUs else 6_000_000L
            outputUs += (end - start) / segments[index].speed
        }
        assertEquals(6_000_000.0 / 1.125, outputUs, 3000.0)
        val ramp = json("""{"points":[{"at":0,"speed":0.5,"easing":"linear"},{"at":1,"speed":2.0,"easing":"linear"}]}""")
        val rampSegments = SpeedCurveSupport.playbackSegments(ramp, 1.0, 6000)
        var rampOutputUs = 0.0
        for (index in rampSegments.indices) {
            val start = rampSegments[index].startUs
            val end = if (index + 1 < rampSegments.size) rampSegments[index + 1].startUs else 6_000_000L
            rampOutputUs += (end - start) / rampSegments[index].speed
        }
        assertEquals(4_800_000.0, rampOutputUs, 3000.0)
        assertTrue(rampSegments.first().speed < rampSegments.last().speed)
        assertTrue(SpeedCurveSupport.playbackSegments(null, 1.0, 6000).isEmpty())
    }

    @Test
    fun timelineUpdateRipplesProjectsAndClearsCurve() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val first = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 6000, timelineStartMs = 0, createdBy = "user")
        val second = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 4000, timelineStartMs = 6000, createdBy = "user")
        val firstId = first.strVal("id")!!
        val secondId = second.strVal("id")!!
        val curveWithExtra = json(
            """{"extra_curve":1,"points":[{"at":0,"speed":0.6,"easing":"ease_in_out","extra_point":"a"},{"at":0.35,"speed":1.8,"easing":"linear"},{"at":0.65,"speed":1.8,"easing":"ease_in_out"},{"at":1,"speed":0.6,"easing":"linear"}]}""",
        )
        timeline.setPlayback(firstId, 1.0, curveWithExtra, hasSpeedCurve = true)
        var clips = itemsOfTrack(timeline.doc, "video")
        val updatedFirst = clips.first { it.strVal("id") == firstId }
        val updatedSecond = clips.first { it.strVal("id") == secondId }
        assertEquals(4348, EditingDocuments.itemDurationMs(updatedFirst))
        assertEquals(4348, updatedSecond.intVal("timeline_start_ms"))
        assertEquals(4348 + 4000, EditingDocuments.sequenceDurationMs(timeline.doc))
        val extraPoint = updatedFirst.objVal("speed_curve")?.arrVal("points")?.firstOrNull() as? JsonObject
        assertEquals("a", extraPoint?.strVal("extra_point"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        val projection = EditingDocuments.projection(timeline.doc, null, false)
        val projectedFirst = projectionItems(projection, "video").first { it.strVal("id") == firstId }
        assertEquals(4348, projectedFirst.intVal("duration_ms"))
        assertNotNull(projectedFirst.objVal("speed_curve"))
        assertEquals(4348 + 4000, projection.intVal("duration_ms"))

        timeline.setSpeed(firstId, 2.0)
        clips = itemsOfTrack(timeline.doc, "video")
        assertEquals(2174, EditingDocuments.itemDurationMs(clips.first { it.strVal("id") == firstId }))
        assertEquals(2174, clips.first { it.strVal("id") == secondId }.intVal("timeline_start_ms"))
        assertNotNull(clips.first { it.strVal("id") == firstId }.objVal("speed_curve"))

        timeline.setPlayback(firstId, null, null, hasSpeedCurve = true)
        clips = itemsOfTrack(timeline.doc, "video")
        val cleared = clips.first { it.strVal("id") == firstId }
        assertEquals(3000, EditingDocuments.itemDurationMs(cleared))
        assertEquals(3000, clips.first { it.strVal("id") == secondId }.intVal("timeline_start_ms"))
        assertNull(cleared["speed_curve"])
        val projectedCleared = projectionItems(EditingDocuments.projection(timeline.doc, null, false), "video")
            .first { it.strVal("id") == firstId }
        assertTrue(projectedCleared["speed_curve"] is JsonNull)

        val before = timeline.doc
        expectEditingError("EDITING_VALIDATION_FAILED") {
            timeline.setPlayback(firstId, 1.0, json("""{"points":[{"at":0.1,"speed":1},{"at":1,"speed":1}]}"""), hasSpeedCurve = true)
        }
        assertEquals(before, timeline.doc)
        expectEditingError("EDITING_OP_INVALID") {
            timeline.setPlayback(firstId, 1.0, JsonPrimitive("bad"), hasSpeedCurve = true)
        }
        assertEquals(before, timeline.doc)
        expectEditingError("EDITING_VALIDATION_FAILED") {
            timeline.setPlayback(firstId, 8.0, null, hasSpeedCurve = false)
        }

        val badCurve = json("""{"points":[{"at":0,"speed":1,"easing":"nope"},{"at":1,"speed":1}]}""")
        val sequences = timeline.doc.arrVal("sequences")!!
        val badSequences = JsonArray(sequences.mapIndexed { index, sequenceEl ->
            if (index != 0) return@mapIndexed sequenceEl
            val seq = sequenceEl as JsonObject
            val tracks = seq.arrVal("tracks")!!.map { trackEl ->
                val track = trackEl as JsonObject
                if (track.strVal("type") != "video") return@map track
                val items = track.arrVal("items")!!.map { itemEl ->
                    val item = itemEl as JsonObject
                    if (item.strVal("id") != firstId) item else item.withKey("speed_curve", badCurve)
                }
                track.withKey("items", JsonArray(items))
            }
            seq.withKey("tracks", JsonArray(tracks))
        })
        val badDoc = timeline.doc.withKey("sequences", badSequences)
        assertTrue(EditingDocuments.validate(badDoc).any { it.contains("speed_curve") || it.contains("easing") })
    }

    @Test
    fun splitClipSlicesCurveAndRipplesFollowingItems() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val first = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 6000, timelineStartMs = 0, createdBy = "user")
        val second = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 3000, timelineStartMs = 6000, createdBy = "user")
        val firstId = first.strVal("id")!!
        val secondId = second.strVal("id")!!
        timeline.setPlayback(firstId, 1.0, slowFastSlow(), hasSpeedCurve = true)
        val left = timeline.splitItem(firstId, 2174)
        val clips = itemsOfTrack(timeline.doc, "video")
        assertEquals(3, clips.size)
        val leftItem = clips.first { it.strVal("id") == firstId }
        val rightItem = clips.first { it.strVal("id") != firstId && it.strVal("id") != secondId }
        val movedSecond = clips.first { it.strVal("id") == secondId }
        assertEquals(firstId, left.strVal("id"))
        assertEquals(3000, rightItem.objVal("source")?.intVal("in_ms"))
        assertEquals(6000, rightItem.objVal("source")?.intVal("out_ms"))
        assertEquals(0, leftItem.objVal("source")?.intVal("in_ms"))
        assertEquals(3000, leftItem.objVal("source")?.intVal("out_ms"))
        assertNotNull(leftItem.objVal("speed_curve"))
        assertNotNull(rightItem.objVal("speed_curve"))
        assertTrue(SpeedCurveSupport.validateCurve(leftItem.objVal("speed_curve")!!).isEmpty())
        assertTrue(SpeedCurveSupport.validateCurve(rightItem.objVal("speed_curve")!!).isEmpty())
        val leftDur = EditingDocuments.itemDurationMs(leftItem)
        val rightDur = EditingDocuments.itemDurationMs(rightItem)
        assertTrue(abs(leftDur + rightDur - 4348) <= 2)
        assertEquals(leftDur, rightItem.intVal("timeline_start_ms"))
        assertEquals(leftItem.objVal("source")?.intVal("out_ms"), rightItem.objVal("source")?.intVal("in_ms"))
        val movedStart = leftDur + rightDur
        assertEquals(movedStart, movedSecond.intVal("timeline_start_ms"))
        assertEquals(movedStart + 3000, EditingDocuments.sequenceDurationMs(timeline.doc))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
    }

    @Test
    fun trimAndSubtitleMappingUseCurveDuration() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val first = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 6000, timelineStartMs = 0, createdBy = "user")
        val second = timeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 3000, timelineStartMs = 6000, createdBy = "user")
        val firstId = first.strVal("id")!!
        val secondId = second.strVal("id")!!
        timeline.setPlayback(firstId, 1.0, slowFastSlow(), hasSpeedCurve = true)
        timeline.trimClip(firstId, sourceOutMs = 3000, edge = "right")
        val clips = itemsOfTrack(timeline.doc, "video")
        val trimmed = clips.first { it.strVal("id") == firstId }
        assertEquals(2174, EditingDocuments.itemDurationMs(trimmed))
        assertEquals(3000, trimmed.objVal("source")?.intVal("out_ms"))
        assertEquals(1.38, SpeedCurveSupport.curveArea(trimmed["speed_curve"]), 1e-5)
        assertEquals(2174, clips.first { it.strVal("id") == secondId }.intVal("timeline_start_ms"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        val subtitleTimeline = WorkingTimeline(project.id, initialDoc())
        val clip = subtitleTimeline.addClip(assetId, sourceInMs = 0, sourceOutMs = 6000, timelineStartMs = 0, createdBy = "user")
        val clipId = clip.strVal("id")!!
        subtitleTimeline.setPlayback(clipId, 1.0, slowInFastOut(), hasSpeedCurve = true)
        val result = subtitleTimeline.generateSubtitles(
            mapOf(assetId to listOf(UtteranceSpan(1000, 2000, "曲线字幕"))),
        )
        assertEquals(1, result.intVal("created"))
        val subtitle = itemsOfTrack(subtitleTimeline.doc, "subtitle").firstOrNull()
        assertNotNull(subtitle)
        val curve = SpeedCurveSupport.parseCurve(slowInFastOut())
        val clipDuration = EditingDocuments.itemDurationMs(
            itemsOfTrack(subtitleTimeline.doc, "video").first { it.strVal("id") == clipId },
        )
        val expectedStart = kotlin.math.floor(
            SpeedCurveSupport.timelineLocalMs(1000.0, 0, 6000, 1.0, curve, clipDuration),
        ).toInt()
        val expectedEnd = kotlin.math.ceil(
            SpeedCurveSupport.timelineLocalMs(2000.0, 0, 6000, 1.0, curve, clipDuration),
        ).toInt()
        assertEquals(expectedStart, subtitle!!.intVal("timeline_start_ms"))
        assertEquals(expectedEnd - expectedStart, subtitle.intVal("duration_ms"))
        assertTrue(abs(subtitle.intVal("timeline_start_ms")!! - 1000) > 150)
    }
}
