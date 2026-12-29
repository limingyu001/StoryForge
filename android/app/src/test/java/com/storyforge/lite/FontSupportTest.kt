package com.storyforge.lite

import com.storyforge.lite.editing.FontSupport
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

class FontSupportTest {
    private fun fontFile(): File? = listOf(
        File("src/main/assets/asset_library/fonts/long_cang_regular.ttf"),
        File("app/src/main/assets/asset_library/fonts/long_cang_regular.ttf"),
        File("../app/src/main/assets/asset_library/fonts/long_cang_regular.ttf"),
    ).firstOrNull { it.isFile }

    @Test
    fun parsesBundledTtfFamilyAndMagic() {
        val file = fontFile()
        if (file == null) return
        val bytes = file.readBytes()
        assertEquals("ttf", FontSupport.formatFromMagic(bytes))
        val inspection = FontSupport.inspect(bytes, "long_cang_regular.ttf")
        assertNull(inspection.error)
        assertEquals("ttf", inspection.format)
        assertEquals("Long Cang", inspection.family)
        assertTrue(FontSupport.sha256Hex(bytes).length == 64)
    }

    @Test
    fun rejectsUnsupportedAndCorruptFontsWithReadableErrors() {
        val woff2 = byteArrayOf(0x77, 0x4F, 0x46, 0x32, 0, 0, 0, 0)
        val woff2Result = FontSupport.inspect(woff2, "font.woff2")
        assertEquals("woff2", woff2Result.format)
        assertNotNull(woff2Result.error)
        assertTrue(woff2Result.error!!.contains("WOFF2"))

        val woff = byteArrayOf(0x77, 0x4F, 0x46, 0x46, 0, 0, 0, 0)
        assertTrue(FontSupport.inspect(woff, "font.woff").error!!.contains("WOFF"))

        val fakeTtf = ByteArray(64) { 0x41 }
        val fakeResult = FontSupport.inspect(fakeTtf, "fake.ttf")
        assertNotNull(fakeResult.error)
        assertTrue(fakeResult.error!!.contains("不是有效的 TTF/OTF") || fakeResult.error!!.contains("字体文件"))
        assertNotNull(FontSupport.inspect(ByteArray(0), "empty.ttf").error)
    }

    @Test
    fun helpersValidateExtensionsAndIds() {
        assertEquals("ttf", FontSupport.extensionOf("C:\\fonts\\Demo.TTF"))
        assertEquals("otf", FontSupport.extensionOf("font.otf?v=1"))
        assertNull(FontSupport.extensionOf("noext"))
        assertTrue(FontSupport.FONT_ID_PATTERN.matches("fnt_0123456789ab"))
        assertTrue(!FontSupport.FONT_ID_PATTERN.matches("fnt_XYZ"))
    }
}
