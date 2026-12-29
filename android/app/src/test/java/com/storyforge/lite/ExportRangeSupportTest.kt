package com.storyforge.lite

import com.storyforge.lite.editing.EditingDocuments
import com.storyforge.lite.editing.ExportRangeSupport
import com.storyforge.lite.editing.SpeedCurveSupport
import com.storyforge.lite.editing.arrVal
import com.storyforge.lite.editing.doubleVal
import com.storyforge.lite.editing.intVal
import com.storyforge.lite.editing.objVal
import com.storyforge.lite.editing.strVal
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import kotlin.math.abs

class ExportRangeSupportTest {
    private fun json(text: String): JsonObject = Json.parseToJsonElement(text) as JsonObject

    private fun firstSequence(doc: JsonObject): JsonObject =
        (doc.arrVal("sequences") ?: JsonArray(emptyList())).firstOrNull() as? JsonObject
            ?: error("document has no first sequence")

    private fun tracksOf(doc: JsonObject): List<JsonObject> =
        (firstSequence(doc).arrVal("tracks") ?: JsonArray(emptyList())).mapNotNull { it as? JsonObject }

    private fun trackOf(doc: JsonObject, id: String): JsonObject =
        tracksOf(doc).first { it.strVal("id") == id }

    private fun itemsOf(doc: JsonObject, trackId: String): List<JsonObject> =
        (trackOf(doc, trackId).arrVal("items") ?: JsonArray(emptyList())).mapNotNull { it as? JsonObject }

    private fun itemById(doc: JsonObject, trackId: String, id: String): JsonObject =
        itemsOf(doc, trackId).first { it.strVal("id") == id }

    private fun transitionsOf(doc: JsonObject): List<JsonObject> =
        (firstSequence(doc).arrVal("transitions") ?: JsonArray(emptyList())).mapNotNull { it as? JsonObject }

    @Test
    fun slicesThreeContinuousClipsAndPreservesDocumentFields() {
        val doc = json(
            """
            {
              "schema_version": "1.7",
              "custom_doc": "keep-doc",
              "assets": [{"id": "ast_aaaaaaaaaaaa", "custom_asset": 1}],
              "sequences": [
                {
                  "id": "seq_main",
                  "revision": 7,
                  "custom_seq": "keep-seq",
                  "tracks": [
                    {
                      "id": "trk_video",
                      "type": "video",
                      "custom_track": "keep-track",
                      "items": [
                        {"id": "itm_c", "kind": "clip", "timeline_start_ms": 4000, "custom_item": "item-c", "speed": 1.0,
                         "source": {"in_ms": 5000, "out_ms": 7000, "custom_source": "src-c"}},
                        {"id": "itm_a", "kind": "clip", "timeline_start_ms": 0, "custom_item": "item-a", "speed": 1.0,
                         "source": {"in_ms": 0, "out_ms": 2000, "custom_source": "src-a"}},
                        {"id": "itm_b", "kind": "clip", "timeline_start_ms": 2000, "custom_item": "item-b", "speed": 1.0,
                         "source": {"in_ms": 1000, "out_ms": 3000, "custom_source": "src-b"}}
                      ]
                    }
                  ],
                  "transitions": []
                },
                {
                  "id": "seq_secondary",
                  "tracks": [
                    {"id": "trk_other", "type": "video", "items": [
                      {"id": "itm_x", "kind": "clip", "timeline_start_ms": 0, "source": {"in_ms": 0, "out_ms": 5000}}
                    ]}
                  ]
                }
              ]
            }
            """.trimIndent(),
        )
        val before = doc.toString()
        val sliced = ExportRangeSupport.sliceDocument(doc, 1500, 4500)

        // Input document is never mutated.
        assertEquals(before, doc.toString())
        assertEquals(0, itemById(doc, "trk_video", "itm_a").objVal("source")?.intVal("in_ms"))
        assertEquals(3, itemsOf(doc, "trk_video").size)

        // Top-level fields and untouched sequences stay intact.
        assertEquals("1.7", sliced.strVal("schema_version"))
        assertEquals("keep-doc", sliced.strVal("custom_doc"))
        assertEquals(doc["assets"], sliced["assets"])
        val sequences = sliced.arrVal("sequences")!!
        assertEquals(2, sequences.size)
        assertEquals(doc.arrVal("sequences")!![1], sequences[1])

        val sequence = firstSequence(sliced)
        assertEquals("seq_main", sequence.strVal("id"))
        assertEquals("keep-seq", sequence.strVal("custom_seq"))
        assertEquals(7, sequence.intVal("revision"))

        val track = trackOf(sliced, "trk_video")
        assertEquals("keep-track", track.strVal("custom_track"))
        val items = itemsOf(sliced, "trk_video")
        assertEquals(listOf("itm_a", "itm_b", "itm_c"), items.map { it.strVal("id") })

        val a = items[0]
        assertEquals(0, a.intVal("timeline_start_ms"))
        assertEquals(500, EditingDocuments.itemDurationMs(a))
        assertEquals(1500, a.objVal("source")?.intVal("in_ms"))
        assertEquals(2000, a.objVal("source")?.intVal("out_ms"))
        assertEquals("src-a", a.objVal("source")?.strVal("custom_source"))
        assertEquals("item-a", a.strVal("custom_item"))
        assertEquals(1.0, a.doubleVal("speed") ?: 0.0, 1e-12)

        val b = items[1]
        assertEquals(500, b.intVal("timeline_start_ms"))
        assertEquals(2000, EditingDocuments.itemDurationMs(b))
        assertEquals(1000, b.objVal("source")?.intVal("in_ms"))
        assertEquals(3000, b.objVal("source")?.intVal("out_ms"))
        assertEquals("src-b", b.objVal("source")?.strVal("custom_source"))
        assertEquals("item-b", b.strVal("custom_item"))

        val c = items[2]
        assertEquals(2500, c.intVal("timeline_start_ms"))
        assertEquals(500, EditingDocuments.itemDurationMs(c))
        assertEquals(5000, c.objVal("source")?.intVal("in_ms"))
        assertEquals(5500, c.objVal("source")?.intVal("out_ms"))
        assertEquals("src-c", c.objVal("source")?.strVal("custom_source"))
        assertEquals("item-c", c.strVal("custom_item"))

        assertEquals(3000, EditingDocuments.sequenceDurationMs(sliced))
        assertEquals(4500 - 1500, EditingDocuments.sequenceDurationMs(sliced))
        assertTrue(sequence.containsKey("transitions"))
        assertTrue(transitionsOf(sliced).isEmpty())
    }

    @Test
    fun dropsItemsOutsideRangeAndBreaksStartTiesById() {
        val doc = json(
            """
            {
              "sequences": [
                {
                  "id": "seq_drop",
                  "tracks": [
                    {
                      "id": "trk_video",
                      "type": "video",
                      "items": [
                        {"id": "itm_after", "kind": "clip", "timeline_start_ms": 5000, "speed": 1.0,
                         "source": {"in_ms": 0, "out_ms": 1000}},
                        {"id": "itm_z", "kind": "clip", "timeline_start_ms": 2000, "speed": 1.0,
                         "source": {"in_ms": 0, "out_ms": 2000}},
                        {"id": "itm_before", "kind": "clip", "timeline_start_ms": 0, "speed": 1.0,
                         "source": {"in_ms": 0, "out_ms": 1000}},
                        {"id": "itm_zero", "kind": "clip", "timeline_start_ms": 2000, "speed": 1.0,
                         "source": {"in_ms": 100, "out_ms": 100}},
                        {"id": "itm_a", "kind": "clip", "timeline_start_ms": 2000, "speed": 1.0,
                         "source": {"in_ms": 0, "out_ms": 2000}}
                      ]
                    }
                  ],
                  "transitions": []
                }
              ]
            }
            """.trimIndent(),
        )
        val sliced = ExportRangeSupport.sliceDocument(doc, 1500, 4500)
        val items = itemsOf(sliced, "trk_video")
        assertEquals(listOf("itm_a", "itm_z"), items.map { it.strVal("id") })
        for (item in items) {
            assertEquals(500, item.intVal("timeline_start_ms"))
            assertEquals(2000, EditingDocuments.itemDurationMs(item))
            assertEquals(0, item.objVal("source")?.intVal("in_ms"))
            assertEquals(2000, item.objVal("source")?.intVal("out_ms"))
        }
    }

    @Test
    fun trimsTextAndOverlayAndSlicesTransformKeyframes() {
        val doc = json(
            """
            {
              "sequences": [
                {
                  "id": "seq_text",
                  "tracks": [
                    {
                      "id": "trk_subtitle",
                      "type": "subtitle",
                      "items": [
                        {
                          "id": "itm_text",
                          "kind": "text",
                          "timeline_start_ms": 1000,
                          "duration_ms": 3000,
                          "custom_item": "text-keep",
                          "text": {"content": "hello"},
                          "transform": {
                            "x": 0.0, "y": 0.0, "scale": 1.0, "rotation": 0.0, "opacity": 1.0,
                            "anchor": "center", "custom_tf": "keep-tf",
                            "keyframes": {
                              "x": [
                                {"at_ms": 0, "value": 0.0, "easing": "linear"},
                                {"at_ms": 1000, "value": 100.0, "easing": "linear", "custom_frame": "keep-frame"},
                                {"at_ms": 2500, "value": 250.0, "easing": "linear"}
                              ]
                            }
                          }
                        }
                      ]
                    },
                    {
                      "id": "trk_overlay",
                      "type": "overlay",
                      "items": [
                        {
                          "id": "itm_overlay",
                          "kind": "overlay",
                          "timeline_start_ms": 0,
                          "duration_ms": 5000,
                          "asset_id": "ast_bbbbbbbbbbbb",
                          "fit": "contain",
                          "blend_mode": "normal",
                          "custom_item": "overlay-keep",
                          "transform": {
                            "x": 10.0, "y": 20.0, "scale": 1.5, "rotation": 0.0, "opacity": 0.8,
                            "anchor": "center", "custom_tf": "overlay-tf"
                          }
                        }
                      ]
                    }
                  ],
                  "transitions": []
                }
              ]
            }
            """.trimIndent(),
        )
        val originalOverlayTransform = itemById(doc, "trk_overlay", "itm_overlay").objVal("transform")
        val sliced = ExportRangeSupport.sliceDocument(doc, 1500, 4500)

        val textItems = itemsOf(sliced, "trk_subtitle")
        assertEquals(1, textItems.size)
        val text = textItems.single()
        assertEquals("itm_text", text.strVal("id"))
        assertEquals(0, text.intVal("timeline_start_ms"))
        assertEquals(2500, text.intVal("duration_ms"))
        assertEquals(2500, EditingDocuments.itemDurationMs(text))
        assertEquals("hello", text.objVal("text")?.strVal("content"))
        assertEquals("text-keep", text.strVal("custom_item"))

        val transform = text.objVal("transform")!!
        assertEquals("keep-tf", transform.strVal("custom_tf"))
        assertEquals("center", transform.strVal("anchor"))
        val keyframes = transform.objVal("keyframes")!!
        assertNull(keyframes["y"])
        val xFrames = (keyframes.arrVal("x") ?: JsonArray(emptyList())).mapNotNull { it as? JsonObject }
        assertEquals(3, xFrames.size)
        assertEquals(0, xFrames[0].intVal("at_ms"))
        assertEquals(50.0, xFrames[0].doubleVal("value") ?: -1.0, 1e-9)
        assertEquals("linear", xFrames[0].strVal("easing"))
        assertEquals(500, xFrames[1].intVal("at_ms"))
        assertEquals(100.0, xFrames[1].doubleVal("value") ?: -1.0, 1e-9)
        assertEquals("keep-frame", xFrames[1].strVal("custom_frame"))
        assertEquals(2000, xFrames[2].intVal("at_ms"))
        assertEquals(250.0, xFrames[2].doubleVal("value") ?: -1.0, 1e-9)

        val overlayItems = itemsOf(sliced, "trk_overlay")
        assertEquals(1, overlayItems.size)
        val overlay = overlayItems.single()
        assertEquals(0, overlay.intVal("timeline_start_ms"))
        assertEquals(3000, overlay.intVal("duration_ms"))
        assertEquals(3000, EditingDocuments.itemDurationMs(overlay))
        assertEquals("ast_bbbbbbbbbbbb", overlay.strVal("asset_id"))
        assertEquals("contain", overlay.strVal("fit"))
        assertEquals("normal", overlay.strVal("blend_mode"))
        assertEquals("overlay-keep", overlay.strVal("custom_item"))
        val overlayTransform = overlay.objVal("transform")
        assertEquals(originalOverlayTransform, overlayTransform)
        assertNull(overlayTransform?.get("keyframes"))
    }

    @Test
    fun slicesUniformSpeedClipAndTreatsNonPositiveSpeedAsOne() {
        val doc = json(
            """
            {
              "sequences": [
                {
                  "id": "seq_speed",
                  "tracks": [
                    {
                      "id": "trk_video",
                      "type": "video",
                      "items": [
                        {"id": "itm_fast", "kind": "clip", "timeline_start_ms": 0, "speed": 2.0,
                         "source": {"in_ms": 0, "out_ms": 6000, "custom_source": "fast-src"}},
                        {"id": "itm_slow", "kind": "clip", "timeline_start_ms": 4000, "speed": 0.0,
                         "source": {"in_ms": 100, "out_ms": 2100}}
                      ]
                    }
                  ],
                  "transitions": []
                }
              ]
            }
            """.trimIndent(),
        )
        assertEquals(3000, EditingDocuments.itemDurationMs(itemById(doc, "trk_video", "itm_fast")))
        val sliced = ExportRangeSupport.sliceDocument(doc, 1500, 5000)
        val fast = itemById(sliced, "trk_video", "itm_fast")
        assertEquals(0, fast.intVal("timeline_start_ms"))
        assertEquals(3000, fast.objVal("source")?.intVal("in_ms"))
        assertEquals(6000, fast.objVal("source")?.intVal("out_ms"))
        assertEquals("fast-src", fast.objVal("source")?.strVal("custom_source"))
        assertEquals(1500, EditingDocuments.itemDurationMs(fast))

        val slow = itemById(sliced, "trk_video", "itm_slow")
        assertEquals(2500, slow.intVal("timeline_start_ms"))
        assertEquals(100, slow.objVal("source")?.intVal("in_ms"))
        assertEquals(1100, slow.objVal("source")?.intVal("out_ms"))
        assertEquals(1000, EditingDocuments.itemDurationMs(slow))
    }

    private fun curveClipDoc(): JsonObject = json(
        """
        {
          "sequences": [
            {
              "id": "seq_curve",
              "tracks": [
                {
                  "id": "trk_video",
                  "type": "video",
                  "items": [
                    {
                      "id": "itm_curve",
                      "kind": "clip",
                      "timeline_start_ms": 0,
                      "custom_item": "curve-keep",
                      "source": {"in_ms": 0, "out_ms": 6000, "custom_source": "curve-src"},
                      "speed": 1.0,
                      "speed_curve": {
                        "custom_curve": "keep-curve",
                        "points": [
                          {"at": 0.0, "speed": 0.5, "easing": "linear"},
                          {"at": 1.0, "speed": 2.0, "easing": "linear"}
                        ]
                      }
                    }
                  ]
                }
              ],
              "transitions": []
            }
          ]
        }
        """.trimIndent(),
    )

    @Test
    fun slicesSpeedCurveClipAndRenormalizesSubCurve() {
        val doc = curveClipDoc()
        val original = itemById(doc, "trk_video", "itm_curve")
        assertEquals(4800, EditingDocuments.itemDurationMs(original))
        val sliced = ExportRangeSupport.sliceDocument(doc, 1200, 3600)
        val item = itemById(sliced, "trk_video", "itm_curve")
        assertEquals(0, item.intVal("timeline_start_ms"))
        assertEquals(825, item.objVal("source")?.intVal("in_ms"))
        assertEquals(3825, item.objVal("source")?.intVal("out_ms"))
        assertEquals("curve-src", item.objVal("source")?.strVal("custom_source"))
        assertEquals("curve-keep", item.strVal("custom_item"))

        val newCurve = item.objVal("speed_curve")!!
        assertEquals("keep-curve", newCurve.strVal("custom_curve"))
        assertTrue(SpeedCurveSupport.validateCurve(newCurve).isEmpty())
        val points = (newCurve["points"] as JsonArray).mapNotNull { it as? JsonObject }
        assertEquals(2, points.size)
        assertEquals(0.0, points.first().doubleVal("at") ?: -1.0, 1e-9)
        assertEquals(1.0, points.last().doubleVal("at") ?: -1.0, 1e-9)
        assertEquals(0.875, points.first().doubleVal("speed") ?: -1.0, 1e-9)
        assertEquals(1.625, points.last().doubleVal("speed") ?: -1.0, 1e-9)

        val duration = EditingDocuments.itemDurationMs(item)
        assertEquals(2400.0, duration.toDouble(), 2.0)
        assertEquals(2400, EditingDocuments.sequenceDurationMs(sliced))
    }

    @Test
    fun fullRangeSliceKeepsOriginalSpeedCurveExactly() {
        val doc = curveClipDoc()
        val original = itemById(doc, "trk_video", "itm_curve")
        val duration = EditingDocuments.itemDurationMs(original)
        val sliced = ExportRangeSupport.sliceDocument(doc, 0, duration)
        val item = itemById(sliced, "trk_video", "itm_curve")
        assertEquals(0, item.objVal("source")?.intVal("in_ms"))
        assertEquals(6000, item.objVal("source")?.intVal("out_ms"))
        assertEquals(original.objVal("speed_curve"), item.objVal("speed_curve"))
    }

    @Test
    fun slicesAudioFadesAndEnvelopeWithSharedHelpers() {
        val doc = json(
            """
            {
              "sequences": [
                {
                  "id": "seq_audio",
                  "tracks": [
                    {
                      "id": "trk_audio",
                      "type": "audio",
                      "items": [
                        {
                          "id": "itm_audio",
                          "kind": "clip",
                          "timeline_start_ms": 0,
                          "custom_item": "audio-keep",
                          "source": {"in_ms": 0, "out_ms": 4000, "custom_source": "audio-src"},
                          "speed": 1.0,
                          "fade_in_ms": 1000,
                          "fade_out_ms": 800,
                          "audio_envelope": [
                            {"at_ms": 0, "gain_db": 0.0, "easing": "linear"},
                            {"at_ms": 2000, "gain_db": -6.0, "easing": "linear"},
                            {"at_ms": 4000, "gain_db": -12.0, "easing": "linear"}
                          ]
                        }
                      ]
                    }
                  ],
                  "transitions": []
                }
              ]
            }
            """.trimIndent(),
        )
        val sliced = ExportRangeSupport.sliceDocument(doc, 1000, 3000)
        val item = itemById(sliced, "trk_audio", "itm_audio")
        assertEquals(0, item.intVal("timeline_start_ms"))
        assertEquals(1000, item.objVal("source")?.intVal("in_ms"))
        assertEquals(3000, item.objVal("source")?.intVal("out_ms"))
        assertEquals(2000, EditingDocuments.itemDurationMs(item))
        assertEquals("audio-src", item.objVal("source")?.strVal("custom_source"))
        assertEquals("audio-keep", item.strVal("custom_item"))
        assertEquals(0, item.intVal("fade_in_ms"))
        assertEquals(0, item.intVal("fade_out_ms"))

        val envelope = item.arrVal("audio_envelope")!!
        val points = envelope.mapNotNull { it as? JsonObject }
        assertEquals(3, points.size)
        assertEquals(0, points[0].intVal("at_ms"))
        assertEquals(-3.0, points[0].doubleVal("gain_db") ?: 1.0, 1e-9)
        assertEquals(1000, points[1].intVal("at_ms"))
        assertEquals(-6.0, points[1].doubleVal("gain_db") ?: 1.0, 1e-9)
        assertEquals(2000, points[2].intVal("at_ms"))
        assertEquals(-9.0, points[2].doubleVal("gain_db") ?: 1.0, 1e-9)
    }

    @Test
    fun audioFadeFieldsAreOnlyAdjustedWhenPresent() {
        val doc = json(
            """
            {
              "sequences": [
                {
                  "id": "seq_fade",
                  "tracks": [
                    {
                      "id": "trk_audio",
                      "type": "audio",
                      "items": [
                        {"id": "itm_a1", "kind": "clip", "timeline_start_ms": 0, "speed": 1.0,
                         "source": {"in_ms": 0, "out_ms": 4000}, "fade_in_ms": 400},
                        {"id": "itm_a2", "kind": "clip", "timeline_start_ms": 4000, "speed": 1.0,
                         "source": {"in_ms": 0, "out_ms": 4000}, "fade_out_ms": 300}
                      ]
                    }
                  ],
                  "transitions": []
                }
              ]
            }
            """.trimIndent(),
        )
        val sliced = ExportRangeSupport.sliceDocument(doc, 200, 6000)
        val a1 = itemById(sliced, "trk_audio", "itm_a1")
        assertEquals(0, a1.intVal("timeline_start_ms"))
        assertEquals(200, a1.objVal("source")?.intVal("in_ms"))
        assertEquals(4000, a1.objVal("source")?.intVal("out_ms"))
        assertEquals(3800, EditingDocuments.itemDurationMs(a1))
        assertEquals(200, a1.intVal("fade_in_ms"))
        assertFalse(a1.containsKey("fade_out_ms"))
        assertFalse(a1.containsKey("audio_envelope"))

        val a2 = itemById(sliced, "trk_audio", "itm_a2")
        assertEquals(3800, a2.intVal("timeline_start_ms"))
        assertEquals(0, a2.objVal("source")?.intVal("in_ms"))
        assertEquals(2000, a2.objVal("source")?.intVal("out_ms"))
        assertEquals(2000, EditingDocuments.itemDurationMs(a2))
        assertEquals(0, a2.intVal("fade_out_ms"))
        assertFalse(a2.containsKey("fade_in_ms"))
        assertFalse(a2.containsKey("audio_envelope"))
    }

    private fun transitionDoc(): JsonObject = json(
        """
        {
          "sequences": [
            {
              "id": "seq_tr",
              "tracks": [
                {
                  "id": "trk_video",
                  "type": "video",
                  "items": [
                    {"id": "itm_a", "kind": "clip", "timeline_start_ms": 0, "speed": 1.0,
                     "source": {"in_ms": 0, "out_ms": 3000}},
                    {"id": "itm_b", "kind": "clip", "timeline_start_ms": 3000, "speed": 1.0,
                     "source": {"in_ms": 0, "out_ms": 3000}},
                    {"id": "itm_c", "kind": "clip", "timeline_start_ms": 6000, "speed": 1.0,
                     "source": {"in_ms": 0, "out_ms": 3000}}
                  ]
                }
              ],
              "transitions": [
                {"id": "trn_000000000001", "track_id": "trk_video", "from_item_id": "itm_a",
                 "to_item_id": "itm_b", "type": "cross_dissolve", "duration_ms": 500,
                 "alignment": "center", "params": {"curve": "linear"}, "custom_tr": "keep-tr"},
                {"id": "trn_000000000002", "track_id": "trk_video", "from_item_id": "itm_b",
                 "to_item_id": "itm_c", "type": "cross_dissolve", "duration_ms": 500,
                 "alignment": "center", "params": {"curve": "ease_in_out"}},
                {"id": "trn_000000000003", "track_id": "trk_video", "from_item_id": "itm_a",
                 "to_item_id": "itm_c", "type": "cross_dissolve", "duration_ms": 500,
                 "alignment": "center", "params": {"curve": "linear"}},
                {"id": "trn_000000000004", "track_id": "trk_missing", "from_item_id": "itm_a",
                 "to_item_id": "itm_b", "type": "cross_dissolve", "duration_ms": 500,
                 "alignment": "center", "params": {"curve": "linear"}}
              ]
            }
          ]
        }
        """.trimIndent(),
    )

    @Test
    fun dropsTransitionsCrossingBoundaryOrWithMissingEndpoints() {
        val doc = transitionDoc()
        val sliced = ExportRangeSupport.sliceDocument(doc, 2800, 5500)
        assertEquals(listOf("itm_a", "itm_b"), itemsOf(sliced, "trk_video").map { it.strVal("id") })
        val a = itemById(sliced, "trk_video", "itm_a")
        val b = itemById(sliced, "trk_video", "itm_b")
        assertEquals(0, a.intVal("timeline_start_ms"))
        assertEquals(200, EditingDocuments.itemDurationMs(a))
        assertEquals(200, b.intVal("timeline_start_ms"))
        assertEquals(2500, EditingDocuments.itemDurationMs(b))
        // T1 window [2750, 3250] starts before 2800; T2's endpoint C was dropped;
        // T3 is not adjacent; T4 references a missing track.
        assertTrue(firstSequence(sliced).containsKey("transitions"))
        assertTrue(transitionsOf(sliced).isEmpty())
    }

    @Test
    fun keepsTransitionsFullyInsideRangeWhenNewBoundaryStillMatches() {
        val doc = transitionDoc()
        val originalFirst = transitionsOf(doc).first()
        val sliced = ExportRangeSupport.sliceDocument(doc, 2500, 5500)
        val a = itemById(sliced, "trk_video", "itm_a")
        val b = itemById(sliced, "trk_video", "itm_b")
        assertEquals(0, a.intVal("timeline_start_ms"))
        assertEquals(500, EditingDocuments.itemDurationMs(a))
        assertEquals(500, b.intVal("timeline_start_ms"))
        assertEquals(2500, EditingDocuments.itemDurationMs(b))
        val kept = transitionsOf(sliced)
        assertEquals(1, kept.size)
        assertEquals("trn_000000000001", kept.single().strVal("id"))
        assertEquals(originalFirst, kept.single())
        assertEquals("keep-tr", kept.single().strVal("custom_tr"))
        assertEquals("linear", kept.single().objVal("params")?.strVal("curve"))

        // Window boundary touching [startMs, endMs] exactly is considered inside.
        val exact = ExportRangeSupport.sliceDocument(doc, 2750, 3250)
        val exactA = itemById(exact, "trk_video", "itm_a")
        val exactB = itemById(exact, "trk_video", "itm_b")
        assertEquals(250, EditingDocuments.itemDurationMs(exactA))
        assertEquals(250, exactB.intVal("timeline_start_ms"))
        assertEquals(250, EditingDocuments.itemDurationMs(exactB))
        assertEquals(listOf("trn_000000000001"), transitionsOf(exact).map { it.strVal("id") })
    }

    @Test
    fun rejectsInvalidRanges() {
        val doc = json("""{"sequences":[{"id":"seq_empty","tracks":[],"transitions":[]}]}""")
        for ((start, end) in listOf(-1 to 100, 100 to 100, 500 to 100, 0 to 0, -10 to -5)) {
            try {
                ExportRangeSupport.sliceDocument(doc, start, end)
                fail("expected IllegalArgumentException for [$start, $end)")
            } catch (expected: IllegalArgumentException) {
                assertNotNull(expected.message)
                assertTrue(abs(expected.message!!.length) > 0)
            }
        }
    }
}
