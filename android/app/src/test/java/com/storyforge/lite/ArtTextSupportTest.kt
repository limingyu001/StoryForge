package com.storyforge.lite

import com.storyforge.lite.editing.ArtTextException
import com.storyforge.lite.editing.ArtTextOp
import com.storyforge.lite.editing.ArtTextSupport
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.io.File

class ArtTextSupportTest {
    private val sampleSvg = """<svg xmlns="http://www.w3.org/2000/svg" width="400" height="200" viewBox="0 0 800 300">
      <rect x="10" y="20" width="780" height="260" rx="16" fill="#111116" opacity="0.8"/>
      <text x="40" y="120" font-family="Noto Sans SC, sans-serif" font-size="60" font-weight="700" fill="#FFFFFF">主标题文本</text>
      <text x="40" y="180" font-family="Long Cang, sans-serif" font-size="24" fill="#FFD166" text-anchor="middle" letter-spacing="3">副标题</text>
      <text x="40" y="220" font-family="Noto Sans SC, sans-serif" font-size="18" fill="#E23A3A">标签</text>
      <path d="M0 0 L10 10"/>
    </svg>""".trimIndent()

    @Test
    fun extractsSlotsCanvasAndFamiliesLikePc() {
        val meta = ArtTextSupport.extractMeta(sampleSvg.toByteArray(Charsets.UTF_8))
        assertEquals(800, meta.canvas.width)
        assertEquals(300, meta.canvas.height)
        assertEquals(3, meta.slots.size)
        assertEquals("text_1", meta.slots[0].id)
        assertEquals("主标题", meta.slots[0].label)
        assertEquals("主标题文本", meta.slots[0].original)
        assertEquals(60.0, meta.slots[0].fontSize, 0.001)
        assertEquals("副标题", meta.slots[1].label)
        assertEquals("文本 3", meta.slots[2].label)
        assertEquals(listOf("Noto Sans SC", "Long Cang"), meta.families)
        val json = ArtTextSupport.metaToJson(meta)
        assertTrue(json["template"].toString().contains("true"))
        assertTrue(meta.slots[0].occurrences == 1)
    }

    @Test
    fun applySlotsReplacesNormalizedTextAndEscapesXml() {
        val replaced = ArtTextSupport.applySlots(
            sampleSvg.toByteArray(Charsets.UTF_8),
            mapOf("主标题文本" to "A < B & C", "副标题" to "新的副标题"),
        )
        val scene = ArtTextSupport.buildScene(
            replaced,
            null,
        )
        val texts = scene.ops.filterIsInstance<ArtTextOp.Text>().map { it.text }
        assertEquals(listOf("A < B & C", "新的副标题", "标签"), texts)
    }

    @Test
    fun buildSceneAppliesSlotsOverridesOpacityAndFonts() {
        val slots = buildJsonObject {
            put("text_1", "新标题")
            put("text_2", "New Subtitle")
        }
        val scene = ArtTextSupport.buildScene(sampleSvg.toByteArray(Charsets.UTF_8), slots, mapOf("Long Cang" to "Project Cang"))
        assertEquals(4, scene.ops.size)
        val rect = scene.ops[0] as ArtTextOp.Rect
        assertEquals(10f, rect.x, 0.01f)
        assertEquals(0x111116, rect.fill)
        assertEquals(0.8f, rect.opacity, 0.001f)
        assertEquals(16f, rect.rx, 0.01f)
        val title = scene.ops[1] as ArtTextOp.Text
        assertEquals("新标题", title.text)
        assertEquals(700, title.fontWeight)
        assertEquals("start", title.textAnchor)
        val subtitle = scene.ops[2] as ArtTextOp.Text
        assertEquals("New Subtitle", subtitle.text)
        assertTrue(subtitle.fontFamily.contains("Project Cang"))
        assertEquals("middle", subtitle.textAnchor)
        assertEquals(3f, subtitle.letterSpacing, 0.01f)
        assertEquals(24f, subtitle.fontSize, 0.01f)
    }

    @Test
    fun invalidSvgIsRejectedWithReadableMessage() {
        try {
            ArtTextSupport.extractMeta("<svg><text>broken".toByteArray(Charsets.UTF_8))
            fail("expected ArtTextException")
        } catch (error: ArtTextException) {
            assertTrue(error.message!!.contains("艺术字模板不是有效 SVG"))
        }
        try {
            ArtTextSupport.extractMeta("<html><body>no</body></html>".toByteArray(Charsets.UTF_8))
            fail("expected ArtTextException")
        } catch (error: ArtTextException) {
            assertTrue(error.message!!.contains("根元素必须是 svg"))
        }
    }

    @Test
    fun bundledTemplatesExtractAndRenderOps() {
        val dir = listOf(File("src/main/assets/asset_library/art_text"), File("app/src/main/assets/asset_library/art_text"), File("../app/src/main/assets/asset_library/art_text"))
            .firstOrNull { it.isDirectory }
        if (dir == null) return
        val svgs = dir.listFiles { file -> file.extension == "svg" }?.sortedBy { it.name } ?: emptyList()
        assertTrue(svgs.isNotEmpty())
        for (file in svgs) {
            val bytes = file.readBytes()
            val meta = ArtTextSupport.extractMeta(bytes)
            assertTrue(meta.canvas.width > 0 && meta.canvas.height > 0)
            assertTrue(meta.slots.isNotEmpty())
            val scene = ArtTextSupport.buildScene(bytes, null)
            assertTrue(scene.ops.any { it is ArtTextOp.Text })
            assertTrue(scene.ops.any { it is ArtTextOp.Rect || it is ArtTextOp.Circle })
        }
    }
}
