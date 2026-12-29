package com.storyforge.lite.editing

import java.security.MessageDigest

/** Font format / sfnt name-table inspection shared by import, service validation and tests. */
object FontSupport {
    const val MAX_FONT_BYTES = 20L * 1024L * 1024L
    val FONT_ID_PATTERN = Regex("^fnt_[a-f0-9]{12}$")
    val SUPPORTED_EXTENSIONS = setOf("ttf", "otf")

    data class FontInspection(
        val format: String?,
        val family: String?,
        val error: String? = null,
    )

    fun sha256Hex(bytes: ByteArray): String =
        MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it.toInt() and 0xff) }

    fun extensionOf(raw: String?): String? {
        val name = raw?.trim()?.substringBefore('?')?.substringBefore('#') ?: return null
        val base = name.substringAfterLast('/').substringAfterLast('\\')
        val idx = base.lastIndexOf('.')
        if (idx < 0 || idx == base.length - 1) return null
        return base.substring(idx + 1).lowercase()
    }

    fun formatFromMagic(bytes: ByteArray): String? {
        if (bytes.size < 4) return null
        val b0 = bytes[0].toInt() and 0xff
        val b1 = bytes[1].toInt() and 0xff
        val b2 = bytes[2].toInt() and 0xff
        val b3 = bytes[3].toInt() and 0xff
        val tag = String(byteArrayOf(bytes[0], bytes[1], bytes[2], bytes[3]), Charsets.US_ASCII)
        return when {
            b0 == 0x00 && b1 == 0x01 && b2 == 0x00 && b3 == 0x00 -> "ttf"
            tag == "true" || tag == "typ1" -> "ttf"
            tag == "OTTO" -> "otf"
            tag == "wOFF" -> "woff"
            tag == "wOF2" -> "woff2"
            tag == "ttcf" -> "ttc"
            else -> null
        }
    }

    private fun u16(bytes: ByteArray, offset: Int): Int {
        if (offset < 0 || offset + 2 > bytes.size) return -1
        return ((bytes[offset].toInt() and 0xff) shl 8) or (bytes[offset + 1].toInt() and 0xff)
    }

    private fun u32(bytes: ByteArray, offset: Int): Long {
        if (offset < 0 || offset + 4 > bytes.size) return -1L
        return ((bytes[offset].toLong() and 0xff) shl 24) or
            ((bytes[offset + 1].toLong() and 0xff) shl 16) or
            ((bytes[offset + 2].toLong() and 0xff) shl 8) or
            (bytes[offset + 3].toLong() and 0xff)
    }

    private fun decodeName(bytes: ByteArray, offset: Int, length: Int, platformId: Int): String? {
        if (offset < 0 || length <= 0 || offset + length > bytes.size) return null
        return runCatching {
            when (platformId) {
                0, 3 -> String(bytes, offset, length, Charsets.UTF_16BE)
                else -> String(bytes, offset, length, Charsets.ISO_8859_1)
            }.replace("\u0000", "").trim()
        }.getOrNull()?.takeIf { it.isNotBlank() }
    }

    /** Reads the embedded family name from the sfnt 'name' table (nameID 16 -> 1 -> 4). */
    fun familyFromBytes(bytes: ByteArray): String? {
        val format = formatFromMagic(bytes) ?: return null
        if (format != "ttf" && format != "otf") return null
        if (bytes.size < 12) return null
        val numTables = u16(bytes, 4)
        if (numTables <= 0 || numTables > 256) return null
        var nameOffset = -1
        var nameLength = 0
        for (i in 0 until numTables) {
            val rec = 12 + i * 16
            if (rec + 16 > bytes.size) break
            val tag = String(bytes, rec, 4, Charsets.US_ASCII)
            val offset = u32(bytes, rec + 8)
            val length = u32(bytes, rec + 12)
            if (tag == "name" && offset >= 0 && length > 0 && offset + length <= bytes.size) {
                nameOffset = offset.toInt()
                nameLength = length.toInt()
                break
            }
        }
        if (nameOffset < 0 || nameLength < 6) return null
        val nameFormat = u16(bytes, nameOffset)
        if (nameFormat != 0 && nameFormat != 1) return null
        val count = u16(bytes, nameOffset + 2)
        val stringOffset = u16(bytes, nameOffset + 4)
        if (count < 0 || count > 4096) return null
        val storageBase = nameOffset + stringOffset
        data class Candidate(val text: String, val score: Int)
        val candidates = ArrayList<Candidate>()
        for (i in 0 until count) {
            val rec = nameOffset + 6 + i * 12
            if (rec + 12 > bytes.size) break
            val platformId = u16(bytes, rec)
            val encodingId = u16(bytes, rec + 2)
            val languageId = u16(bytes, rec + 4)
            val nameId = u16(bytes, rec + 6)
            val length = u16(bytes, rec + 8)
            val offset = u16(bytes, rec + 10)
            if (nameId != 16 && nameId != 1 && nameId != 4) continue
            if (length <= 0) continue
            val text = decodeName(bytes, storageBase + offset, length, platformId) ?: continue
            var score = when (nameId) {
                16 -> 60
                1 -> 40
                else -> 10
            }
            score += when (platformId) {
                3 -> 20
                0 -> 18
                1 -> 5
                else -> 0
            }
            if (platformId == 3 && (encodingId == 1 || encodingId == 10)) score += 3
            if (languageId == 0x0409) score += 5
            if (languageId == 0x0804) score += 4
            candidates.add(Candidate(text, score))
        }
        return candidates.maxByOrNull { it.score }?.text
    }

    fun inspect(bytes: ByteArray, fileNameHint: String? = null): FontInspection {
        if (bytes.isEmpty()) return FontInspection(null, null, "字体文件为空")
        if (bytes.size.toLong() > MAX_FONT_BYTES) return FontInspection(null, null, "字体文件超过 20MB 上限")
        val magic = formatFromMagic(bytes)
        val hint = extensionOf(fileNameHint)
        if (magic == null) {
            return FontInspection(hint, null, "不是有效的 TTF/OTF 字体文件")
        }
        val format = magic
        if (format == "woff" || format == "woff2") {
            return FontInspection(format, null, "Android 暂不支持直接加载 ${format.uppercase()} 字体，请转换为 TTF/OTF 后再导入")
        }
        if (format == "ttc") return FontInspection(format, null, "暂不支持 TTC 字体集合，请导入单个 TTF/OTF 字体")
        if (format != "ttf" && format != "otf") {
            return FontInspection(format, null, "不是有效的 TTF/OTF 字体文件")
        }
        val family = familyFromBytes(bytes)
        if (family.isNullOrBlank()) return FontInspection(format, null, "无法读取字体名称信息（TTF/OTF 缺少有效的 name 表）")
        return FontInspection(format, family, null)
    }
}
