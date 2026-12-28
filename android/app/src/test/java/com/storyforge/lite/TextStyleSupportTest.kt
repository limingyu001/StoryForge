package com.storyforge.lite

import com.storyforge.lite.data.ProjectRecord
import com.storyforge.lite.editing.AssetSyncInfo
import com.storyforge.lite.editing.EditingDocuments
import com.storyforge.lite.editing.EditingException
import com.storyforge.lite.editing.TextStyleSupport
import com.storyforge.lite.editing.WorkingTimeline
import com.storyforge.lite.editing.arrVal
import com.storyforge.lite.editing.doubleVal
import com.storyforge.lite.editing.intVal
import com.storyforge.lite.editing.objVal
import com.storyforge.lite.editing.strVal
import com.storyforge.lite.editing.withKey
import com.storyforge.lite.editing.withKeys
import com.storyforge.lite.editing.withText
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

class TextStyleSupportTest {
    private val now = "2026-12-28T04:00:00.000Z"
    private val project = ProjectRecord("project_aaaaaaaaaaaa", "文字样式测试", "uploaded", "portrait", null, now, now)
    private val mediaId = "media_bbbbbbbbbbbb"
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

    private fun subtitleItems(doc: JsonObject): List<JsonObject> =
        (EditingDocuments.firstSequence(doc)?.arrVal("tracks") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }
            .firstOrNull { it.strVal("type") == "subtitle" }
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
    fun defaultsAndPresetsMatchPcContract() {
        val subtitleDefault = TextStyleSupport.defaultStyle("subtitle")
        assertTrue(TextStyleSupport.validateStyle(subtitleDefault).isEmpty())
        assertEquals(54, subtitleDefault.objVal("font")?.intVal("size_px"))
        assertEquals(600, subtitleDefault.objVal("font")?.intVal("weight"))
        assertEquals(4, subtitleDefault.objVal("stroke")?.intVal("width_px"))
        assertEquals(82, subtitleDefault.objVal("position")?.intVal("y_pct"))
        assertEquals(90.0, subtitleDefault.objVal("safe_area")?.doubleVal("width_pct") ?: -1.0, 0.0001)
        assertEquals(15, TextStyleSupport.defaultStyle("title").objVal("position")?.intVal("y_pct"))
        assertEquals(50, TextStyleSupport.defaultStyle("note").objVal("position")?.intVal("y_pct"))

        val presets = TextStyleSupport.presets()
        assertEquals(3, presets.size)
        assertEquals(listOf("classic_subtitle", "boxed_caption", "gold_title"), presets.map { it.id })
        for (preset in presets) {
            assertTrue(preset.name.isNotBlank())
            assertTrue(preset.description.isNotBlank())
            assertTrue("${preset.id} should be valid", TextStyleSupport.validateStyle(preset.style).isEmpty())
        }
        assertEquals(3, TextStyleSupport.catalogJson().size)

        val current = TextStyleSupport.mergeStyle(
            TextStyleSupport.defaultStyle("subtitle"),
            buildJsonObject {
                put("custom_style_key", "keep-me")
                put("position", buildJsonObject {
                    put("anchor", "left")
                    put("x_pct", 50)
                    put("y_pct", 82)
                })
            },
        )
        val applied = TextStyleSupport.applyPreset(current, "gold_title")
        assertTrue(TextStyleSupport.validateStyle(applied).isEmpty())
        assertEquals("keep-me", applied.strVal("custom_style_key"))
        assertEquals("left", applied.objVal("position")?.strVal("anchor"))
        assertEquals(82, applied.objVal("position")?.intVal("y_pct"))
        assertEquals("#FFD166", applied.objVal("fill")?.strVal("color"))
        assertEquals(72, applied.objVal("font")?.intVal("size_px"))
        assertEquals(800, applied.objVal("font")?.intVal("weight"))

        val boxed = TextStyleSupport.applyPreset(current, "boxed_caption")
        assertEquals(18, boxed.objVal("background")?.intVal("padding_px"))
        assertEquals(0.65, boxed.objVal("background")?.doubleVal("opacity") ?: -1.0, 0.0001)
        assertEquals(0, boxed.objVal("stroke")?.intVal("width_px"))
        assertTrue(TextStyleSupport.applyPreset(current, "missing_preset").objVal("fill")?.strVal("color") == "#FFFFFF")
    }

    @Test
    fun validationRejectsInvalidValuesButAcceptsPcExtras() {
        val valid = TextStyleSupport.mergeStyle(
            TextStyleSupport.defaultStyle("subtitle"),
            buildJsonObject {
                put("alignment", "right")
                put("line_height", 1.4)
                put("max_chars_per_line", 24)
                put("safe_area", buildJsonObject {
                    put("width_pct", 80.0)
                    put("height_pct", 70.0)
                })
                put("animation", buildJsonObject {
                    put("preset", "slide_up")
                    put("in_ms", 300)
                    put("out_ms", 300)
                    put("distance_px", 40)
                    put("easing", "ease_out")
                })
                put("font", buildJsonObject { put("family", "Microsoft YaHei") })
                put("future_field", buildJsonObject { put("x", 1) })
            },
        )
        assertTrue(TextStyleSupport.validateStyle(valid).isEmpty())

        val cases: List<Pair<String, (JsonObject) -> JsonObject>> = listOf(
            "bad fill color" to { s -> TextStyleSupport.mergeStyle(s, buildJsonObject { put("fill", buildJsonObject { put("color", "red") }) }) },
            "fill opacity > 1" to { s -> TextStyleSupport.mergeStyle(s, buildJsonObject { put("fill", buildJsonObject { put("opacity", 1.5) }) }) },
            "stroke negative width" to { s -> TextStyleSupport.mergeStyle(s, buildJsonObject { put("stroke", buildJsonObject { put("width_px", -1) }) }) },
            "shadow blur > 64" to { s -> TextStyleSupport.mergeStyle(s, buildJsonObject { put("shadow", buildJsonObject { put("blur_px", 65) }) }) },
            "shadow offset > 64" to { s -> TextStyleSupport.mergeStyle(s, buildJsonObject { put("shadow", buildJsonObject { put("offset_x_px", 100) }) }) },
            "background negative padding" to { s -> TextStyleSupport.mergeStyle(s, buildJsonObject { put("background", buildJsonObject { put("padding_px", -1) }) }) },
            "font size 0" to { s -> TextStyleSupport.mergeStyle(s, buildJsonObject { put("font", buildJsonObject { put("size_px", 0) }) }) },
            "font weight 50" to { s -> TextStyleSupport.mergeStyle(s, buildJsonObject { put("font", buildJsonObject { put("weight", 50) }) }) },
            "position anchor middle" to { s -> TextStyleSupport.mergeStyle(s, buildJsonObject { put("position", buildJsonObject { put("anchor", "middle") }) }) },
            "alignment justify" to { s -> TextStyleSupport.mergeStyle(s, buildJsonObject { put("alignment", "justify") }) },
            "safe area 0" to { s -> TextStyleSupport.mergeStyle(s, buildJsonObject { put("safe_area", buildJsonObject { put("width_pct", 0) }) }) },
            "line height 0" to { s -> TextStyleSupport.mergeStyle(s, buildJsonObject { put("line_height", 0) }) },
            "max chars 0" to { s -> TextStyleSupport.mergeStyle(s, buildJsonObject { put("max_chars_per_line", 0) }) },
            "animation preset bogus" to { s -> TextStyleSupport.mergeStyle(s, buildJsonObject { put("animation", buildJsonObject { put("preset", "spin") }) }) },
            "animation in_ms too large" to { s -> TextStyleSupport.mergeStyle(s, buildJsonObject { put("animation", buildJsonObject { put("in_ms", 20000) }) }) },
            "font section non-object" to { s -> TextStyleSupport.mergeStyle(s, buildJsonObject { put("font", "Noto Sans SC") }) },
        )
        for ((name, mutate) in cases) {
            val issues = TextStyleSupport.validateStyle(mutate(TextStyleSupport.defaultStyle("subtitle")))
            assertTrue("expected issue for $name", issues.isNotEmpty())
        }
        val extraUnknown = TextStyleSupport.mergeStyle(TextStyleSupport.defaultStyle("subtitle"), buildJsonObject { put("some_future_key", "x") })
        assertTrue(TextStyleSupport.validateStyle(extraUnknown).isEmpty())
    }

    @Test
    fun timelineUpdateMergesStyleDeeplyAndValidates() {
        val timeline = WorkingTimeline(project.id, initialDoc())
        val item = timeline.addText(
            buildJsonObject {
                put("content", "字幕样式")
                put("timeline_start_ms", 0)
                put("duration_ms", 2000)
                put("role", "subtitle")
                put("text_style", buildJsonObject {
                    put("fill", buildJsonObject { put("color", "#FF0000") })
                    put("animation", buildJsonObject { put("preset", "fade") })
                    put("custom_inside", "kept")
                })
            },
            createdBy = "user",
        )
        val itemId = item.strVal("id")!!
        // Initial partial style must be normalized by addText and valid.
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        val created = subtitleItems(timeline.doc).first { it.strVal("id") == itemId }
        val createdStyle = created.objVal("text")!!.objVal("style")!!
        assertEquals("#FF0000", createdStyle.objVal("fill")?.strVal("color"))
        assertEquals(1.0, createdStyle.objVal("fill")?.doubleVal("opacity") ?: -1.0, 0.0001)
        assertEquals("kept", createdStyle.strVal("custom_inside"))
        assertEquals(82, createdStyle.objVal("position")?.intVal("y_pct"))

        // Partial update must preserve sibling fields, position, animation and unknown keys.
        timeline.updateItem(
            itemId,
            buildJsonObject {
                put("text_style", buildJsonObject {
                    put("font", buildJsonObject { put("size_px", 72) })
                    put("stroke", buildJsonObject { put("width_px", 8) })
                })
            },
            updatedBy = "user",
        )
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        val updatedStyle = subtitleItems(timeline.doc).first { it.strVal("id") == itemId }.objVal("text")!!.objVal("style")!!
        assertEquals(72, updatedStyle.objVal("font")?.intVal("size_px"))
        assertEquals("Noto Sans SC", updatedStyle.objVal("font")?.strVal("family"))
        assertEquals(8, updatedStyle.objVal("stroke")?.intVal("width_px"))
        assertEquals("#000000", updatedStyle.objVal("stroke")?.strVal("color"))
        assertEquals(82, updatedStyle.objVal("position")?.intVal("y_pct"))
        assertEquals("fade", updatedStyle.objVal("animation")?.strVal("preset"))
        assertEquals("kept", updatedStyle.strVal("custom_inside"))

        // Non-object text_style is rejected explicitly.
        expectEditingError("EDITING_OP_INVALID") {
            timeline.updateItem(itemId, buildJsonObject { put("text_style", "bad") }, updatedBy = "user")
        }

        // Invalid values still produce validation issues (service rejects them via validate()).
        timeline.updateItem(
            itemId,
            buildJsonObject { put("text_style", buildJsonObject { put("stroke", buildJsonObject { put("color", "red") }) }) },
            updatedBy = "user",
        )
        val issues = EditingDocuments.validate(timeline.doc)
        assertTrue(issues.any { it.contains("stroke.color") })

        // add_text with non-object style fails the same way.
        expectEditingError("EDITING_OP_INVALID") {
            timeline.addText(
                buildJsonObject {
                    put("content", "bad style")
                    put("timeline_start_ms", 5000)
                    put("duration_ms", 1000)
                    put("text_style", "bad")
                },
                createdBy = "user",
            )
        }
    }

    @Test
    fun effectiveStyleResolutionAndProjectionFollowPcOrder() {
        val shared = TextStyleSupport.mergeStyle(
            TextStyleSupport.defaultStyle("title"),
            buildJsonObject {
                put("fill", buildJsonObject { put("color", "#00FF00") })
                put("font", buildJsonObject { put("size_px", 88) })
            },
        )
        val styledDoc = TextStyleSupport.mergeStyle(TextStyleSupport.defaultStyle("subtitle"), buildJsonObject {
            put("fill", buildJsonObject { put("color", "#0000FF") })
        })
        val doc = initialDoc()
            .let { base ->
                val styles = JsonArray(listOf(
                    shared.withKeys(
                        mapOf(
                            "id" to kotlinx.serialization.json.JsonPrimitive("sty_000000000001"),
                            "name" to kotlinx.serialization.json.JsonPrimitive("标题样式"),
                        ),
                    ),
                    styledDoc.withKeys(
                        mapOf(
                            "id" to kotlinx.serialization.json.JsonPrimitive("sty_000000000002"),
                            "name" to kotlinx.serialization.json.JsonPrimitive("副标题样式"),
                        ),
                    ),
                ))
                val settings = (base.objVal("settings") ?: JsonObject(emptyMap())).withText("default_text_style_id", "sty_000000000002")
                base.withKey("settings", settings).withKey("text_styles", JsonArray(styles))
            }
        // Direct text.style wins, then style_id, then default_text_style_id/style order.
        val inline = TextStyleSupport.mergeStyle(TextStyleSupport.defaultStyle("subtitle"), buildJsonObject {
            put("fill", buildJsonObject { put("color", "#112233") })
        })
        assertEquals("#112233", TextStyleSupport.resolveEffectiveStyle(doc, buildJsonObject {
            put("role", "subtitle")
            put("style", inline)
        }).objVal("fill")?.strVal("color"))
        assertEquals("#00FF00", TextStyleSupport.resolveEffectiveStyle(doc, buildJsonObject {
            put("role", "subtitle")
            put("style_id", "sty_000000000001")
        }).objVal("fill")?.strVal("color"))
        assertEquals("#0000FF", TextStyleSupport.resolveEffectiveStyle(doc, buildJsonObject {
            put("role", "subtitle")
        }).objVal("fill")?.strVal("color"))
        val firstStyleDoc = doc.withKey("settings", (doc.objVal("settings") ?: JsonObject(emptyMap())).withKey("default_text_style_id", kotlinx.serialization.json.JsonNull))
        assertEquals("#00FF00", TextStyleSupport.resolveEffectiveStyle(firstStyleDoc, buildJsonObject { put("role", "subtitle") }).objVal("fill")?.strVal("color"))
        assertEquals("#FFFFFF", TextStyleSupport.resolveEffectiveStyle(initialDoc(), buildJsonObject { put("role", "subtitle") }).objVal("fill")?.strVal("color"))

        val timeline = WorkingTimeline(project.id, doc)
        val text = timeline.addText(
            buildJsonObject {
                put("content", "使用共享样式")
                put("timeline_start_ms", 0)
                put("duration_ms", 2000)
                put("role", "subtitle")
                put("style_id", "sty_000000000001")
            },
            createdBy = "user",
        )
        val rawText = subtitleItems(timeline.doc).first { it.strVal("id") == text.strVal("id") }.objVal("text")!!
        assertNull(rawText.objVal("style"))
        val projection = EditingDocuments.projection(timeline.doc, null, false)
        val projected = (projection.objVal("sequence")?.arrVal("tracks") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }
            .firstOrNull { it.strVal("type") == "subtitle" }
            ?.arrVal("items")?.mapNotNull { it as? JsonObject }
            ?.firstOrNull { it.strVal("id") == text.strVal("id") }
        assertNotNull(projected)
        assertEquals("#00FF00", projected!!.objVal("style")?.objVal("fill")?.strVal("color"))
        assertEquals(88, projected.objVal("style")?.objVal("font")?.intVal("size_px"))
        assertEquals("sty_000000000001", projected.strVal("style_id"))
    }

    @Test
    fun wrapTextMirrorsPcWidthWrapping() {
        val measure: (String) -> Float = { it.length * 10f }
        assertEquals(listOf("abc", "def"), TextStyleSupport.wrapText("abcdef", 30) { s -> (s as String).length * 10f })
        assertEquals(listOf("ab", "", "cd"), TextStyleSupport.wrapText("ab\n\ncd", 100, measure))
        assertEquals(listOf(""), TextStyleSupport.wrapText("", 100, measure))
        val wrapped = TextStyleSupport.wrapText("一二三四五六", 40, measure)
        assertEquals(listOf("一二三四", "五六"), wrapped)
        // A single character wider than the limit still renders on its own line (PC behavior).
        assertEquals(listOf("a", "b"), TextStyleSupport.wrapText("ab", 5, measure))
    }

    @Test
    fun scaleLayoutAndAnchorPlacementMatchPcFormula() {
        val subtitle = TextStyleSupport.parseStyle(TextStyleSupport.defaultStyle("subtitle"), "subtitle")
        val metrics = TextStyleSupport.scaleMetrics(subtitle, outputWidth = 1280, outputHeight = 720, formatWidth = 1920, formatHeight = 1080)
        assertEquals(1280.0 / 1920.0, metrics.scaleX, 1e-9)
        assertEquals(720.0 / 1080.0, metrics.scaleY, 1e-9)
        assertEquals(36, metrics.fontSizePx)
        assertEquals(3, metrics.strokeWidthPx)
        assertEquals(0, metrics.backgroundPaddingPx)
        assertEquals(4.0, metrics.shadowBlurPx, 1e-6)
        assertEquals(0.0, metrics.shadowOffsetX, 1e-6)
        assertEquals(2.0 * 720.0 / 1080.0, metrics.shadowOffsetY, 1e-6)
        assertEquals(45, metrics.lineHeightPx)
        assertEquals(1152, metrics.maxWidthPx)

        val layout = TextStyleSupport.layoutBlock(subtitle, metrics, listOf("aa", "bb"), listOf(100, 80))
        assertEquals(100, layout.textWidth)
        assertEquals(90, layout.textHeight)
        assertEquals(45, layout.lineHeightPx)
        // padding 0 + stroke 3 + margin (0 + int(1.333)=1) + blurMargin int(4*2)=8 + 2
        assertEquals(14, layout.extra)
        assertEquals(128, layout.blockWidth)
        assertEquals(118, layout.blockHeight)

        val center = TextStyleSupport.blockOrigin(subtitle, metrics, layout, 1280, 720, null, null, false)
        assertEquals(640f - 64f, center.first, 0.01f)
        assertEquals(720f * 0.82f - 59f, center.second, 0.01f)

        val leftStyle = TextStyleSupport.parseStyle(TextStyleSupport.defaultStyle("subtitle"), "subtitle").copy(anchor = "left")
        val left = TextStyleSupport.blockOrigin(leftStyle, metrics, layout, 1280, 720, null, null, false)
        assertEquals(640f, left.first, 0.01f)
        val rightStyle = leftStyle.copy(anchor = "right")
        val right = TextStyleSupport.blockOrigin(rightStyle, metrics, layout, 1280, 720, null, null, false)
        assertEquals(640f - 128f, right.first, 0.01f)

        // PC document transform: origin center + transform.x/y scaled by format→output, anchor center.
        val pcCenter = TextStyleSupport.blockOrigin(subtitle, metrics, layout, 1280, 720, 0.0, 0.0, true)
        assertEquals(640f - 64f, pcCenter.first, 0.01f)
        assertEquals(360f - 59f, pcCenter.second, 0.01f)
        val pcOffset = TextStyleSupport.blockOrigin(subtitle, metrics, layout, 1280, 720, 192.0, 108.0, true)
        assertEquals(1280f / 2f - 64f + 128f, pcOffset.first, 0.01f)
        assertEquals(720f / 2f - 59f + 72f, pcOffset.second, 0.01f)

        val boxed = TextStyleSupport.parseStyle(TextStyleSupport.applyPreset(TextStyleSupport.defaultStyle("subtitle"), "boxed_caption"), "subtitle")
        val boxedMetrics = TextStyleSupport.scaleMetrics(boxed, 1280, 720, 1920, 1080)
        assertEquals(32, boxedMetrics.fontSizePx)
        assertEquals(12, boxedMetrics.backgroundPaddingPx)
        assertEquals(0, boxedMetrics.strokeWidthPx)
        assertEquals(0.0, boxedMetrics.shadowBlurPx, 1e-6)
        val gold = TextStyleSupport.parseStyle(TextStyleSupport.applyPreset(TextStyleSupport.defaultStyle("subtitle"), "gold_title"), "subtitle")
        val goldMetrics = TextStyleSupport.scaleMetrics(gold, 1280, 720, 1920, 1080)
        assertEquals(48, goldMetrics.fontSizePx)
        assertEquals(3, goldMetrics.strokeWidthPx)
        assertEquals(10.0 * 1280.0 / 1920.0, goldMetrics.shadowBlurPx, 1e-6)
    }

    @Test
    fun colorsAndParsingFallBackSafely() {
        assertEquals(0xFFFFFF, TextStyleSupport.parseHexColor("#FFFFFF"))
        assertEquals(0x000000, TextStyleSupport.parseHexColor("#000000"))
        assertNull(TextStyleSupport.parseHexColor("white"))
        assertNull(TextStyleSupport.parseHexColor("#FFF"))
        val parsed = TextStyleSupport.parseStyle(buildJsonObject {
            put("font", buildJsonObject { put("size_px", 99999) })
            put("fill", buildJsonObject { put("color", "bad"); put("opacity", 5) })
            put("stroke", buildJsonObject { put("width_px", -5) })
            put("position", buildJsonObject { put("anchor", "bogus"); put("y_pct", 200) })
            put("alignment", "bogus")
        }, "subtitle")
        assertEquals(2000, parsed.sizePx)
        assertEquals(0xFFFFFF, parsed.fillColor)
        assertEquals(1.0, parsed.fillOpacity, 1e-9)
        assertEquals(0, parsed.strokeWidthPx)
        assertEquals("center", parsed.anchor)
        assertEquals(100.0, parsed.yPct, 1e-9)
        assertEquals("center", parsed.alignment)
        assertFalse(TextStyleSupport.validateStyle(buildJsonObject { put("fill", buildJsonObject { put("opacity", 5) }) }).isEmpty())
    }
}
