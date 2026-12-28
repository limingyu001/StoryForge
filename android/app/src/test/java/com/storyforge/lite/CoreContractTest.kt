package com.storyforge.lite

import com.storyforge.lite.core.Ids
import com.storyforge.lite.core.LocalTokens
import com.storyforge.lite.core.TextSafety
import com.storyforge.lite.settings.ModelCatalog
import com.storyforge.lite.settings.str
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class CoreContractTest {
    @Test
    fun idsMatchPcPrefixAndSuffixRules() {
        val projectId = Ids.project()
        val mediaId = Ids.media()
        assertTrue(Regex("^project_[a-f0-9]{12}$").matches(projectId))
        assertTrue(Regex("^media_[a-f0-9]{12}$").matches(mediaId))
        assertNotEquals(projectId, Ids.project())
    }

    @Test
    fun localTokensAreUrlSafeAndUnique() {
        val first = LocalTokens.newToken()
        val second = LocalTokens.newToken()
        assertTrue(first.length >= 40)
        assertTrue(first.matches(Regex("^[A-Za-z0-9_-]+$")))
        assertNotEquals(first, second)
        assertNotEquals(LocalTokens.newGeneration(), LocalTokens.newGeneration())
    }

    @Test
    fun fileNamesCannotEscapeSourceDirectory() {
        assertEquals("clip.mp4", TextSafety.sanitizeFileName("C:\\Users\\me\\clip.mp4"))
        assertEquals("clip.mp4", TextSafety.sanitizeFileName("../../clip.mp4"))
        assertFalse(TextSafety.sanitizeFileName("..\\..\\evil.mp4").contains('/'))
        assertFalse(TextSafety.sanitizeFileName("a\u0000b.mp4").contains('\u0000'))
        assertEquals("media", TextSafety.sanitizeFileName("   "))
    }

    @Test
    fun secretMaskKeepsPrefixAndTailOnly() {
        val masked = TextSafety.maskSecret("sk-1234567890abcdef")
        assertTrue(masked.startsWith("sk-1"))
        assertTrue(masked.endsWith("cdef"))
        assertFalse(masked.contains("567890"))
        assertEquals("", TextSafety.maskSecret(""))
    }

    @Test
    fun modelCatalogMatchesSixPurposePcSchema() {
        assertEquals(
            listOf("director", "editor", "vision", "embedding", "asr", "tts"),
            ModelCatalog.purposes.map { it.key },
        )
        val settings = ModelCatalog.emptySettings()
        assertEquals(2, settings["schema_version"].toString().toInt())
        val purposes = settings["purposes"] as kotlinx.serialization.json.JsonObject
        ModelCatalog.purposes.forEach { meta ->
            val entry = purposes[meta.key] as kotlinx.serialization.json.JsonObject
            assertEquals(meta.defaultModel, entry.str("model"))
            assertEquals(meta.defaultBaseUrl, entry.str("base_url"))
            assertEquals("", entry.str("api_key"))
        }
        assertEquals(1024, ModelCatalog.EMBEDDING_DIM)
        assertEquals("dashscope_native", ModelCatalog.byKey.getValue("embedding").protocol)
        assertEquals("api-key", ModelCatalog.byKey.getValue("asr").authHeader)
    }
}
