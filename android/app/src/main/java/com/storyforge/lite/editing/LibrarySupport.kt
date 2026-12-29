package com.storyforge.lite.editing

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.net.URI
import kotlin.math.roundToInt

/** Pure rules for offline/online asset library index normalization, validation and provenance. */
object LibrarySupport {
    const val DEFAULT_BASE_URL = "https://8.156.41.171:8443/storyforge/api/v1"
    const val DEFAULT_HOST_HEADER = "storyforge.starring.asia"
    const val DEFAULT_VERIFY_TLS = false
    const val MAX_DOWNLOAD_BYTES = 60L * 1024L * 1024L

    val IMPORTABLE_TYPES = listOf("bgm", "sfx", "fonts", "art_text", "overlays")
    val TYPE_NAMES = mapOf(
        "bgm" to "背景音乐",
        "sfx" to "音效",
        "fonts" to "字体",
        "art_text" to "艺术字",
        "overlays" to "视觉叠加",
        "filters" to "滤镜",
        "transitions" to "转场",
        "motion_graphics" to "动态图形",
    )
    val TYPE_FORMATS = mapOf(
        "bgm" to listOf("mp3", "wav", "flac", "ogg", "m4a"),
        "sfx" to listOf("mp3", "wav", "ogg", "m4a", "flac"),
        "fonts" to listOf("ttf", "otf", "woff", "woff2"),
        "art_text" to listOf("svg"),
        "overlays" to listOf("png", "jpg", "jpeg", "webp", "gif"),
        "filters" to emptyList(),
        "transitions" to emptyList(),
        "motion_graphics" to listOf("mp4", "mov", "webm", "gif"),
    )
    val TYPE_PREVIEW = mapOf(
        "bgm" to "audio", "sfx" to "audio", "fonts" to "font", "art_text" to "image",
        "overlays" to "image", "filters" to "json", "transitions" to "json", "motion_graphics" to "video",
    )
    private val HOST_PATTERN = Regex("^[A-Za-z0-9.\\-]+(?::[0-9]{1,5})?$")
    private val IMAGE_EXTENSIONS = setOf("png", "jpg", "jpeg", "webp")
    private val AUDIO_EXTENSIONS = setOf("mp3", "wav", "flac", "ogg", "m4a", "aac")
    private val MIME_BY_EXT = mapOf(
        "png" to "image/png", "jpg" to "image/jpeg", "jpeg" to "image/jpeg", "webp" to "image/webp",
        "gif" to "image/gif", "svg" to "image/svg+xml", "ttf" to "font/ttf", "otf" to "font/otf",
        "woff" to "font/woff", "woff2" to "font/woff2", "mp3" to "audio/mpeg", "wav" to "audio/wav",
        "ogg" to "audio/ogg", "flac" to "audio/flac", "m4a" to "audio/mp4", "aac" to "audio/aac",
        "mp4" to "video/mp4", "mov" to "video/quicktime", "webm" to "video/webm",
    )

    fun validateBaseUrl(raw: String?): String {
        val text = raw?.trim().orEmpty()
        if (text.isEmpty()) throw IllegalArgumentException("素材库地址不能为空")
        if (text.any { it.isWhitespace() }) throw IllegalArgumentException("素材库地址不能包含空白字符")
        if (text.length > 2048) throw IllegalArgumentException("素材库地址过长")
        val parsed = try {
            URI(text)
        } catch (_: Exception) {
            throw IllegalArgumentException("素材库地址格式不正确")
        }
        val scheme = parsed.scheme?.lowercase()
        if (scheme != "http" && scheme != "https") throw IllegalArgumentException("素材库地址必须以 http:// 或 https:// 开头")
        if (parsed.userInfo != null) throw IllegalArgumentException("素材库地址不允许包含用户名或密码")
        if (parsed.query != null || text.contains('?')) throw IllegalArgumentException("素材库地址不允许包含查询参数（?）")
        if (parsed.fragment != null || text.contains('#')) throw IllegalArgumentException("素材库地址不允许包含片段（#）")
        if (parsed.host.isNullOrBlank()) throw IllegalArgumentException("素材库地址缺少主机名")
        return text.trimEnd('/')
    }

    fun validateHostHeader(raw: String?): String {
        val text = raw?.trim().orEmpty()
        if (text.isEmpty()) return ""
        if (text.length > 255) throw IllegalArgumentException("Host 头不能超过 255 个字符")
        if (!HOST_PATTERN.matches(text)) throw IllegalArgumentException("Host 头格式不正确，只填写主机名（可带 :端口），不要带协议或路径")
        if (text.contains(':')) {
            val port = text.substringAfterLast(':').toIntOrNull() ?: 0
            if (port < 1 || port > 65535) throw IllegalArgumentException("Host 头中的端口必须在 1-65535 之间")
        }
        return text
    }

    fun supportedTypes(): List<String> = IMPORTABLE_TYPES

    fun isImportableType(type: String): Boolean = type in IMPORTABLE_TYPES

    private fun normalizeTags(element: JsonElement?): JsonArray {
        val list = element as? JsonArray ?: return JsonArray(emptyList())
        val seen = LinkedHashSet<String>()
        for (item in list) {
            val text = (item as? JsonPrimitive)?.takeIf { it.isString }?.content?.trim().orEmpty()
            if (text.isNotEmpty()) seen.add(text)
        }
        return JsonArray(seen.map { JsonPrimitive(it) })
    }

    private fun extensionFor(asset: JsonObject): String? {
        val format = asset.strVal("format")?.trim()?.lowercase()?.trimStart('.')
        if (!format.isNullOrEmpty()) return format
        return FontSupport.extensionOf(asset.strVal("filename"))
    }

    /** Normalizes index payload (keeps unknown fields); throws on missing assets array. */
    fun normalizeIndex(payload: JsonObject): JsonObject {
        val rawAssets = payload["assets"]
        if (rawAssets !is JsonArray) throw IllegalArgumentException("素材库索引格式错误：缺少 assets 数组")
        val items = ArrayList<JsonObject>()
        val seen = HashSet<String>()
        for (element in rawAssets) {
            val asset = element as? JsonObject ?: continue
            val id = asset.strVal("id")?.trim().orEmpty()
            val type = asset.strVal("type")?.trim().orEmpty()
            if (id.isEmpty() || type.isEmpty()) continue
            if (id.length > 120 || !seen.add(id)) continue
            val name = asset.strVal("name")?.trim()?.takeIf { it.isNotEmpty() } ?: id
            val filename = asset.strVal("filename") ?: asset.strVal("content_url")?.substringAfterLast('/')
            val format = extensionFor(asset)
            val mime = asset.strVal("mime_type") ?: format?.let { MIME_BY_EXT[it] }
            val normalized = buildJsonObject {
                asset.forEach { (key, value) -> put(key, value) }
                put("id", id)
                put("type", type)
                put("kind", asset.strVal("kind") ?: "file")
                put("name", name)
                put("description", asset.strVal("description") ?: "")
                put("tags", normalizeTags(asset["tags"]))
                if (filename != null) put("filename", filename)
                if (format != null) put("format", format)
                if (mime != null) put("mime_type", mime)
                val extra = asset["extra"]
                put("extra", if (extra is JsonObject) extra else JsonObject(emptyMap()))
            }
            items.add(normalized)
        }
        return buildJsonObject {
            put("schema_version", payload.strVal("schema_version") ?: "1.0.0")
            put("generated_at", payload.strVal("generated_at") ?: "")
            put("asset_count", items.size)
            put("assets", JsonArray(items))
            put("types", typesJson(items))
        }
    }

    fun typesJson(assets: List<JsonObject>): JsonArray {
        val counts = HashMap<String, Int>()
        for (asset in assets) {
            val type = asset.strVal("type") ?: continue
            counts[type] = (counts[type] ?: 0) + 1
        }
        val ordered = ArrayList<String>()
        for (type in TYPE_NAMES.keys) if (type in counts) ordered.add(type)
        for (type in counts.keys.sorted()) if (type !in ordered) ordered.add(type)
        return buildJsonArray {
            for (type in ordered) {
                add(buildJsonObject {
                    put("type", type)
                    put("display_name", TYPE_NAMES[type] ?: type)
                    put("supported_kinds", JsonArray(listOf(JsonPrimitive("file"))))
                    put("allowed_formats", JsonArray((TYPE_FORMATS[type] ?: emptyList()).map { JsonPrimitive(it) }))
                    put("preview_type", TYPE_PREVIEW[type] ?: "file")
                    put("asset_count", counts[type] ?: 0)
                    put("importable", isImportableType(type))
                })
            }
        }
    }

    fun assetsOf(index: JsonObject): List<JsonObject> =
        (index["assets"] as? JsonArray)?.mapNotNull { it as? JsonObject } ?: emptyList()

    fun findAsset(index: JsonObject?, assetId: String): JsonObject? {
        if (index == null || assetId.isBlank()) return null
        return assetsOf(index).firstOrNull { it.strVal("id") == assetId }
    }

    fun formatOf(asset: JsonObject): String {
        val format = asset.strVal("format")?.trim()?.lowercase()?.trimStart('.')
        if (!format.isNullOrEmpty()) return format
        return FontSupport.extensionOf(asset.strVal("filename") ?: asset.strVal("name")) ?: ""
    }

    fun contentTypeFor(asset: JsonObject): String {
        val declared = asset.strVal("mime_type")
        if (!declared.isNullOrBlank()) return declared
        return MIME_BY_EXT[formatOf(asset)] ?: "application/octet-stream"
    }

    fun safeFileName(raw: String?, fallbackExtension: String = ""): String {
        var name = (raw ?: "").substringAfterLast('/').substringAfterLast('\\').trim()
        name = name.map { ch -> if (ch.code < 0x20 || ch in "\\/:*?\"<>|" || ch == '\u007f') '_' else ch }.joinToString("")
        name = name.trim('.')
        if (name.isEmpty() || name == "..") name = "asset"
        if (name.length > 96) {
            val ext = if (name.contains('.')) "." + name.substringAfterLast('.').take(12) else ""
            name = name.take(96 - ext.length) + ext
        }
        if (name.substringAfterLast('.', "").isEmpty() && fallbackExtension.isNotBlank()) name = "$name.$fallbackExtension"
        return name
    }

    fun librarySource(asset: JsonObject, sha256: String): JsonObject {
        val extra = asset["extra"] as? JsonObject
        val version = asset.strVal("version") ?: asset.strVal("manifest_version") ?: extra?.strVal("version")
        val license = extra?.strVal("license") ?: asset.strVal("license")
        val attribution = extra?.strVal("attribution") ?: asset.strVal("attribution")
        val originalUrl = asset.strVal("content_url")
        return buildJsonObject {
            put("asset_id", asset.strVal("id") ?: "")
            put("type", asset.strVal("type") ?: "")
            if (!version.isNullOrBlank()) put("version", version)
            put("sha256", sha256)
            if (!license.isNullOrBlank()) put("license", license)
            if (!attribution.isNullOrBlank()) put("attribution", attribution)
            if (!originalUrl.isNullOrBlank()) put("original_url", originalUrl)
        }
    }

    fun durationMsOf(asset: JsonObject): Int? {
        val extra = asset["extra"] as? JsonObject ?: return null
        val seconds = (extra["duration"] as? JsonPrimitive)?.takeIf { !it.isString }?.content?.toDoubleOrNull()
        if (seconds != null && seconds.isFinite() && seconds >= 0) return (seconds * 1000.0).roundToInt()
        val ms = (extra["duration_ms"] as? JsonPrimitive)?.takeIf { !it.isString }?.content?.toDoubleOrNull()
        if (ms != null && ms.isFinite() && ms >= 0) return ms.roundToInt()
        return null
    }

    /** Returns readable error message when downloaded bytes are not valid for the asset type. */
    fun validateImportBytes(asset: JsonObject, bytes: ByteArray): String? {
        val type = asset.strVal("type") ?: return "素材类型缺失"
        if (!isImportableType(type)) return "该类型暂不支持导入：$type"
        if (bytes.isEmpty()) return "素材内容为空"
        if (bytes.size.toLong() > MAX_DOWNLOAD_BYTES) return "素材超过 60MB 上限"
        val format = formatOf(asset)
        return when (type) {
            "fonts" -> FontSupport.inspect(bytes, "font.$format").error
            "art_text" -> {
                if (format.isNotEmpty() && format != "svg") return "艺术字模板必须是 SVG"
                try {
                    ArtTextSupport.extractMeta(bytes)
                    null
                } catch (error: ArtTextException) {
                    error.message ?: "艺术字模板不是有效 SVG"
                }
            }
            "overlays" -> {
                if (format !in IMAGE_EXTENSIONS) return "在线叠加素材仅支持 PNG/JPG/WebP 图片，暂不支持 ${format.ifEmpty { "未知格式" }}（GIF/视频叠加未支持）"
                if (!matchesImageMagic(bytes, format)) return "叠加图片内容与格式不符或已损坏"
                null
            }
            "bgm", "sfx" -> {
                if (format !in AUDIO_EXTENSIONS) return "音频格式不受支持：${format.ifEmpty { "未知" }}"
                if (bytes.size < 32) return "音频文件内容不完整"
                null
            }
            else -> "该类型暂不支持导入：$type"
        }
    }

    private fun matchesImageMagic(bytes: ByteArray, format: String): Boolean {
        if (bytes.size < 12) return false
        return when (format) {
            "png" -> bytes[0] == 0x89.toByte() && bytes[1] == 0x50.toByte() && bytes[2] == 0x4E.toByte() && bytes[3] == 0x47.toByte()
            "jpg", "jpeg" -> (bytes[0].toInt() and 0xff) == 0xFF && (bytes[1].toInt() and 0xff) == 0xD8
            "webp" -> String(bytes, 0, 4, Charsets.US_ASCII) == "RIFF" && String(bytes, 8, 4, Charsets.US_ASCII) == "WEBP"
            else -> false
        }
    }

    fun audioFileType(format: String): String = "audio"

    fun imageFileType(format: String): String = "image"

    fun artTextMetaJson(meta: ArtTextMeta, projectFonts: List<JsonObject> = emptyList()): JsonObject {
        val base = ArtTextSupport.metaToJson(meta)
        val fontRecords = ArrayList<JsonObject>()
        for (family in meta.families) {
            val needle = family.trim().lowercase()
            val match = projectFonts.firstOrNull { font ->
                (font.strVal("family") ?: "").trim().lowercase() == needle ||
                    (font.strVal("name") ?: "").trim().lowercase() == needle
            }
            fontRecords.add(
                if (match != null) {
                    buildJsonObject {
                        put("family", family)
                        put("project_font_id", match.strVal("id") ?: "")
                        put("project_font_family", match.strVal("family") ?: family)
                    }
                } else {
                    buildJsonObject {
                        put("family", family)
                        put("missing", true)
                    }
                },
            )
        }
        val warnings = ArrayList<String>()
        for (record in fontRecords) {
            if (record.boolVal("missing") == true) {
                warnings.add("字体「${record.strVal("family") ?: ""}」未在项目字体中找到，预览/导出将使用回退字体")
            }
        }
        val merged = LinkedHashMap<String, JsonElement>()
        base.forEach { (key, value) -> merged[key] = value }
        merged["fonts"] = JsonArray(fontRecords)
        merged["warnings"] = JsonArray(warnings.map { JsonPrimitive(it) })
        return JsonObject(merged)
    }
}
