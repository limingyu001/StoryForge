package com.storyforge.lite

import com.storyforge.lite.data.ProjectRecord
import com.storyforge.lite.editing.AssetSyncInfo
import com.storyforge.lite.editing.EditingDocuments
import com.storyforge.lite.editing.EditingException
import com.storyforge.lite.editing.OverlaySupport
import com.storyforge.lite.editing.TextStyleSupport
import com.storyforge.lite.editing.WorkingTimeline
import com.storyforge.lite.editing.arrVal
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
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

class LibraryEditingTest {
    private val now = "2026-12-29T02:00:00.000Z"
    private val project = ProjectRecord("project_dddddddddddd", "字体艺术字测试", "uploaded", "landscape", null, now, now)
    private val templateMedia = "media_art_00000001"
    private val templateAssetId = EditingDocuments.assetIdForMedia(templateMedia)
    private val fontId = "fnt_0123456789ab"
    private val templateInfo = AssetSyncInfo(templateMedia, "news_lower.svg", "art_text", 900, "assets/library/art_text/news.svg", "sha", null, "missing", null)

    private val svg = "<svg xmlns='http://www.w3.org/2000/svg' width='800' height='200'><rect x='0' y='0' width='800' height='200' fill='#111111'/><text x='40' y='120' font-family='Noto Sans SC, sans-serif' font-size='48' fill='#FFFFFF'>主标题</text><text x='40' y='170' font-family='Noto Sans SC, sans-serif' font-size='20' fill='#E23A3A'>BREAKING</text></svg>".toByteArray()

    private fun baseDoc(withFont: Boolean = false): JsonObject {
        var doc = EditingDocuments.initialDocument(project, listOf(templateInfo), now, "test")
        val assetLib = doc.objVal("assets") ?: JsonObject(emptyMap())
        val items = (assetLib.arrVal("items") ?: JsonArray(emptyList())).mapNotNull { it as? JsonObject }
        val patchedItems = items.map { asset ->
            if (asset.strVal("id") != templateAssetId) asset
            else asset.withKeys(
                mapOf(
                    "source" to asset.objVal("source")!!.withKeys(
                        mapOf(
                            "kind" to JsonPrimitive("library"),
                            "library" to buildJsonObject { put("asset_id", "art_text_aaaaaaaaaaaa"); put("type", "art_text") },
                            "probe" to buildJsonObject { put("duration_ms", JsonNull); put("width", 800); put("height", 200); put("rotation", 0); put("has_audio", JsonNull); put("fps", JsonNull); put("vfr", false) },
                        ),
                    ),
                    "text" to buildJsonObject {
                        put("template", true)
                        put("canvas", buildJsonObject { put("width", 800); put("height", 200) })
                        put("slots", JsonArray(listOf(
                            buildJsonObject { put("id", "text_1"); put("label", "主标题"); put("original", "主标题"); put("font_family", "Noto Sans SC, sans-serif"); put("font_size", 48); put("occurrences", 1) },
                            buildJsonObject { put("id", "text_2"); put("label", "副标题"); put("original", "BREAKING"); put("font_family", "Noto Sans SC, sans-serif"); put("font_size", 20); put("occurrences", 1) },
                        )))
                    },
                    "tags" to JsonArray(listOf(JsonPrimitive("艺术字"))),
                ),
            )
        }
        doc = doc.withKey("assets", assetLib.withKey("items", JsonArray(patchedItems)))
        if (withFont) {
            val font = buildJsonObject {
                put("id", fontId)
                put("name", "Long Cang")
                put("family", "Long Cang")
                put("relative_path", "assets/fonts/\$fontId-long_cang_regular.ttf")
                put("format", "ttf")
                put("size_bytes", 1234)
                put("sha256", "f".repeat(64))
                put("license", "OFL-1.1")
                put("attribution", "Long Cang")
                put("library", JsonNull)
                put("created_at", now)
                put("updated_at", now)
            }
            doc = doc.withKey("fonts", JsonArray(listOf(font)))
        }
        return doc
    }

    private fun expectError(code: String, block: () -> Unit) {
        try {
            block()
            fail("expected EditingException \$code")
        } catch (error: EditingException) {
            assertEquals(code, error.code)
        }
    }

    @Test
    fun fontsValidationAcceptsValidAndRejectsBadReferences() {
        val doc = baseDoc(withFont = true)
        assertTrue(EditingDocuments.validate(doc).isEmpty())

        val badPath = doc.withKey("fonts", JsonArray((doc.arrVal("fonts") ?: JsonArray(emptyList())).map { el ->
            (el as JsonObject).withKey("relative_path", JsonPrimitive("../outside.ttf"))
        }))
        assertTrue(EditingDocuments.validate(badPath).any { it.contains("字体路径必须是项目内相对路径") })

        val badRef = doc.withKey(
            "text_styles",
            JsonArray(listOf(buildJsonObject {
                put("id", "sty_0123456789ab")
                put("name", "标题样式")
                put("font", buildJsonObject { put("family", "Long Cang"); put("asset_id", "fnt_ffffffffffff"); put("size_px", 54); put("weight", 600) })
            })),
        )
        assertTrue(EditingDocuments.validate(badRef).any { it.contains("文本样式引用的字体不存在") })

        val validRef = doc.withKey(
            "text_styles",
            JsonArray(listOf(buildJsonObject {
                put("id", "sty_0123456789ab")
                put("name", "标题样式")
                put("font", buildJsonObject { put("family", "Long Cang"); put("asset_id", fontId); put("size_px", 54); put("weight", 600) })
            })),
        )
        assertTrue(EditingDocuments.validate(validRef).isEmpty())
        val parsed = TextStyleSupport.parseStyle(buildJsonObject { put("font", buildJsonObject { put("family", "Long Cang"); put("asset_id", fontId) }) })
        assertEquals(fontId, parsed.fontAssetId)
        assertTrue(TextStyleSupport.validateStyle(buildJsonObject { put("font", buildJsonObject { put("asset_id", "bad") }) }).isNotEmpty())
    }

    @Test
    fun artTextOverlayAddUpdateValidateAndProject() {
        val timeline = WorkingTimeline(project.id, baseDoc(withFont = true))
        val art = buildJsonObject {
            put("template_asset_id", templateAssetId)
            put("slots", buildJsonObject { put("text_1", "新标题"); put("text_2", "NEWS") })
        }
        val created = timeline.addOverlay(artText = art, timelineStartMs = 500, durationMs = 2000, createdBy = "user")
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        assertEquals(JsonNull, created["asset_id"])
        assertEquals(templateAssetId, created.objVal("art_text")?.strVal("template_asset_id"))
        assertEquals("新标题", created.objVal("art_text")?.objVal("slots")?.strVal("text_1"))

        val projection = EditingDocuments.projection(timeline.doc, null, false)
        val overlayTrack = (projection.objVal("sequence")?.arrVal("tracks") ?: JsonArray(emptyList())).mapNotNull { it as? JsonObject }
            .first { it.strVal("type") == "overlay" }
        val projected = (overlayTrack.arrVal("items") ?: JsonArray(emptyList())).mapNotNull { it as? JsonObject }.first()
        assertEquals("art_text", projected.strVal("asset_type"))
        assertEquals(templateAssetId, projected.objVal("art_text")?.strVal("template_asset_id"))
        val projectedAssets = (projection["assets"] as JsonArray).mapNotNull { it as? JsonObject }
        assertNotNull(projectedAssets.firstOrNull { it.strVal("asset_id") == templateAssetId }?.get("art_text"))
        assertNotNull((projection["fonts"] as JsonArray).firstOrNull())

        val itemId = created.strVal("id")!!
        val updated = timeline.updateItem(
            itemId,
            buildJsonObject {
                put("art_text", buildJsonObject {
                    put("template_asset_id", templateAssetId)
                    put("slots", buildJsonObject { put("text_1", "更新标题") })
                })
            },
            "user",
        )
        assertEquals("更新标题", updated.objVal("art_text")?.objVal("slots")?.strVal("text_1"))
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())

        expectError("EDITING_VALIDATION_FAILED") {
            timeline.updateItem(itemId, buildJsonObject { put("art_text", JsonNull) }, "user")
        }
        expectError("EDITING_VALIDATION_FAILED") {
            timeline.updateItem(
                itemId,
                buildJsonObject {
                    put("art_text", buildJsonObject {
                        put("template_asset_id", "ast_ffffffffffff")
                        put("slots", buildJsonObject { put("text_1", "x") })
                    })
                },
                "user",
            )
        }
        expectError("EDITING_VALIDATION_FAILED") {
            timeline.addOverlay(assetId = templateAssetId, artText = art, createdBy = "user")
        }
        expectError("EDITING_VALIDATION_FAILED") {
            WorkingTimeline(project.id, baseDoc()).addOverlay(
                artText = buildJsonObject {
                    put("template_asset_id", templateAssetId)
                    put("slots", buildJsonObject { put("text_1", JsonPrimitive(123)) })
                },
                createdBy = "user",
            )
        }
        expectError("EDITING_VALIDATION_FAILED") {
            WorkingTimeline(project.id, baseDoc()).addOverlay(
                assetId = templateAssetId,
                createdBy = "user",
            )
        }
    }

    @Test
    fun assetSyncPreservesLibraryMetadataAndArtTextForProjectRoundTrip() {
        val doc = baseDoc()
        val synced = EditingDocuments.syncDocument(doc, project, listOf(templateInfo), "2026-12-29T03:00:00.000Z", "0.18.0-p18")
        val assets = (synced.objVal("assets")?.arrVal("items") ?: JsonArray(emptyList())).mapNotNull { it as? JsonObject }
        val asset = assets.first { it.strVal("id") == templateAssetId }
        assertEquals("art_text", asset.strVal("type"))
        assertEquals("library", asset.objVal("source")?.strVal("kind"))
        assertEquals("art_text_aaaaaaaaaaaa", asset.objVal("source")?.objVal("library")?.strVal("asset_id"))
        assertNotNull(asset["text"])
        assertEquals(800, asset.objVal("source")?.objVal("probe")?.intVal("width") ?: 0)
        // overlay art_text with non-string slot is rejected by validator
        val timeline = WorkingTimeline(project.id, doc)
        val art = timeline.addOverlay(
            artText = buildJsonObject {
                put("template_asset_id", templateAssetId)
                put("slots", buildJsonObject { put("text_1", "x") })
            },
            createdBy = "user",
        )
        val badArt = art.withKey(
            "art_text",
            buildJsonObject {
                put("template_asset_id", templateAssetId)
                put("slots", buildJsonObject { put("text_1", JsonPrimitive(123)) })
            },
        )
        assertTrue(EditingDocuments.validate(timeline.doc).isEmpty())
        assertTrue(OverlaySupport.validateOverlayItem(art, "overlay", mapOf(templateAssetId to asset)).isEmpty())
        assertTrue(OverlaySupport.validateOverlayItem(badArt, "overlay", mapOf(templateAssetId to asset)).any { it.contains("必须为字符串") })
    }
}
