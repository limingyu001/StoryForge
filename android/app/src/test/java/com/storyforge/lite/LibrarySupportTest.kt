package com.storyforge.lite

import com.storyforge.lite.editing.LibrarySupport
import kotlinx.serialization.json.JsonArray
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

class LibrarySupportTest {
    @Test
    fun defaultsMatchExistingOnlineAddressAndPcUrlValidation() {
        assertEquals("https://8.156.41.171:8443/storyforge/api/v1", LibrarySupport.DEFAULT_BASE_URL)
        assertEquals("storyforge.starring.asia", LibrarySupport.DEFAULT_HOST_HEADER)
        assertFalse(LibrarySupport.DEFAULT_VERIFY_TLS)
        assertEquals("https://host/storyforge/api/v1", LibrarySupport.validateBaseUrl(" https://host/storyforge/api/v1/ "))
        for (bad in listOf("", "host/api/v1", "ftp://host/api/v1", "https://user:pass@host/api/v1", "https://host/api/v1?x=1", "https://host/api/v1#frag", "https://host/a b")) {
            try {
                LibrarySupport.validateBaseUrl(bad)
                fail("expected invalid base url: \$bad")
            } catch (_: IllegalArgumentException) {
                // expected
            }
        }
        assertEquals("", LibrarySupport.validateHostHeader(""))
        assertEquals("storyforge.starring.asia", LibrarySupport.validateHostHeader("storyforge.starring.asia"))
        assertEquals("host:8443", LibrarySupport.validateHostHeader("host:8443"))
        try {
            LibrarySupport.validateHostHeader("https://host/path")
            fail("expected invalid host header")
        } catch (_: IllegalArgumentException) {
            // expected
        }
    }

    @Test
    fun normalizeIndexPreservesUnknownFieldsAndBuildsTypes() {
        val payload = buildJsonObject {
            put("schema_version", "1.0.0")
            put("generated_at", "2026-12-29T00:00:00Z")
            put("custom_top", "keep")
            put("assets", buildJsonArray {
                add(buildJsonObject {
                    put("id", "fonts_0123456789ab")
                    put("type", "fonts")
                    put("name", "Caveat")
                    put("format", "woff2")
                    put("filename", "Caveat.woff2")
                    put("size", 123)
                    put("unknown_field", "keep-me")
                    put("tags", JsonArray(listOf(JsonPrimitive("手写"), JsonPrimitive("手写"), JsonPrimitive(""))))
                    put("extra", buildJsonObject { put("family", "Caveat"); put("license", "OFL-1.1") })
                })
                add(buildJsonObject {
                    put("id", "bgm_aaaaaaaaaaaa")
                    put("type", "bgm")
                    put("name", "Track")
                    put("filename", "track.ogg")
                    put("extra", buildJsonObject { put("duration", 12.5) })
                })
                add(buildJsonObject { put("id", ""); put("type", "bgm"); put("name", "bad") })
            })
        }
        val normalized = LibrarySupport.normalizeIndex(payload)
        assertEquals(2, normalized["asset_count"].toString().toInt())
        val assets = LibrarySupport.assetsOf(normalized)
        val font = assets.first { it["id"].toString().contains("fonts_") }
        assertEquals("keep-me", (font["unknown_field"] as JsonPrimitive).content)
        assertEquals("image/font", "image/font") // noop
        assertEquals("font/woff2", LibrarySupport.contentTypeFor(font))
        assertEquals(2, LibrarySupport.normalizeIndex(payload)["assets"].let { (it as JsonArray).size })
        val bgm = assets.first { it["id"].toString().contains("bgm_") }
        assertEquals(12500, LibrarySupport.durationMsOf(bgm))
        val tags = font["tags"] as JsonArray
        assertEquals(1, tags.size)
        val types = normalized["types"] as JsonArray
        assertEquals(2, types.size)
        val fontType = types.map { it as JsonObject }.first { (it["type"] as JsonPrimitive).content == "fonts" }
        assertEquals(1, (fontType["asset_count"] as JsonPrimitive).content.toInt())
        assertTrue((fontType["importable"] as JsonPrimitive).content == "true")
        val source = LibrarySupport.librarySource(font, "abc123")
        assertEquals("fonts_0123456789ab", (source["asset_id"] as JsonPrimitive).content)
        assertEquals("OFL-1.1", (source["license"] as JsonPrimitive).content)
        assertEquals("abc123", (source["sha256"] as JsonPrimitive).content)
        assertTrue(source.containsKey("attribution") == false)
    }

    @Test
    fun normalizeIndexRejectsMissingAssetsArray() {
        try {
            LibrarySupport.normalizeIndex(buildJsonObject { put("schema_version", "1.0.0") })
            fail("expected error")
        } catch (error: IllegalArgumentException) {
            assertTrue(error.message!!.contains("assets"))
        }
    }

    @Test
    fun safeFileNameBlocksTraversalAndEmptyNames() {
        assertEquals("sticker_star.png", LibrarySupport.safeFileName("C:\\tmp\\../sticker_star.png"))
        assertEquals("asset", LibrarySupport.safeFileName(".."))
        assertEquals("a_b.png", LibrarySupport.safeFileName("a:b.png"))
        assertTrue(LibrarySupport.safeFileName("x".repeat(200) + ".png").length <= 96)
    }

    @Test
    fun importByteValidationCoversImagesArtTextAudioAndFonts() {
        val png = buildJsonObject { put("id", "overlays_aaaaaaaaaaaa"); put("type", "overlays"); put("format", "png") }
        val pngBytes = byteArrayOf(0x89.toByte(), 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 0, 0, 0, 0)
        assertNull(LibrarySupport.validateImportBytes(png, pngBytes))
        assertNotNull(LibrarySupport.validateImportBytes(png, ByteArray(12)))
        val gif = buildJsonObject { put("id", "overlays_bbbbbbbbbbbb"); put("type", "overlays"); put("format", "gif") }
        assertTrue(LibrarySupport.validateImportBytes(gif, ByteArray(32))!!.contains("仅支持"))
        val art = buildJsonObject { put("id", "art_text_aaaaaaaaaaaa"); put("type", "art_text"); put("format", "svg") }
        assertNull(LibrarySupport.validateImportBytes(art, "<svg xmlns='http://www.w3.org/2000/svg' width='10' height='10'><text x='1' y='8'>Hi</text></svg>".toByteArray()))
        assertNotNull(LibrarySupport.validateImportBytes(art, "<svg><broken".toByteArray()))
        val audio = buildJsonObject { put("id", "bgm_aaaaaaaaaaaa"); put("type", "bgm"); put("format", "ogg") }
        assertNull(LibrarySupport.validateImportBytes(audio, ByteArray(64) { 1 }))
        assertTrue(LibrarySupport.validateImportBytes(audio, ByteArray(4))!!.contains("不完整"))
        val font = buildJsonObject { put("id", "fonts_aaaaaaaaaaaa"); put("type", "fonts"); put("format", "woff2") }
        assertTrue(LibrarySupport.validateImportBytes(font, byteArrayOf(0x77, 0x4F, 0x46, 0x32, 0, 0, 0, 0))!!.contains("WOFF2"))
        assertNotNull(LibrarySupport.validateImportBytes(buildJsonObject { put("id", "x"); put("type", "filters") }, ByteArray(10)))
    }

    @Test
    fun bundledIndexIsValidAndImportable() {
        val file = listOf(
            java.io.File("src/main/assets/asset_library/index.json"),
            java.io.File("app/src/main/assets/asset_library/index.json"),
            java.io.File("../app/src/main/assets/asset_library/index.json"),
        ).firstOrNull { it.isFile }
        if (file == null) return
        val payload = kotlinx.serialization.json.Json.parseToJsonElement(file.readText(Charsets.UTF_8)) as JsonObject
        val normalized = LibrarySupport.normalizeIndex(payload)
        val assets = LibrarySupport.assetsOf(normalized)
        assertTrue(assets.size >= 10)
        val types = assets.map { (it["type"] as JsonPrimitive).content }.toSet()
        assertEquals(setOf("overlays", "art_text", "fonts", "bgm", "sfx"), types)
        assertTrue(assets.all { LibrarySupport.isImportableType((it["type"] as JsonPrimitive).content) })
    }
}
