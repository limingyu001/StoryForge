package com.storyforge.lite.analysis

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import java.io.File
import java.io.FileOutputStream
import java.security.MessageDigest
import java.util.UUID
import kotlin.math.abs

/** JSON helpers used by the analysis pipeline. Values are read strictly so bad model output is rejected. */
object AnalysisJson {
    val parser = Json { ignoreUnknownKeys = true }

    fun sha256Hex(bytes: ByteArray): String =
        MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { (it.toInt() and 0xff).toString(16).padStart(2, '0') }

    fun sha256Hex(text: String): String = sha256Hex(text.toByteArray(Charsets.UTF_8))

    fun stringOrNull(element: JsonElement?): String? {
        val primitive = element as? JsonPrimitive ?: return null
        if (primitive is JsonNull) return null
        return if (primitive.isString) primitive.content else null
    }

    fun JsonObject.str(key: String): String = stringOrNull(this[key]).orEmpty()

    fun JsonObject.strOrNull(key: String): String? = stringOrNull(this[key])

    fun JsonObject.clean(key: String, limit: Int? = null): String {
        val raw = str(key).trim()
        return if (limit == null) raw else raw.take(limit).trim()
    }

    fun JsonObject.intOrNullStrict(key: String): Int? {
        val primitive = this[key] as? JsonPrimitive ?: return null
        if (primitive is JsonNull || primitive.isString) return null
        return primitive.intOrNull
    }

    fun JsonObject.doubleOrNullStrict(key: String): Double? {
        val primitive = this[key] as? JsonPrimitive ?: return null
        if (primitive is JsonNull || primitive.isString) return null
        return primitive.doubleOrNull
    }

    fun JsonObject.boolOrNullStrict(key: String): Boolean? {
        val primitive = this[key] as? JsonPrimitive ?: return null
        if (primitive is JsonNull || primitive.isString) return null
        return primitive.booleanOrNull
    }

    fun JsonObject.obj(key: String): JsonObject? = this[key] as? JsonObject

    fun JsonObject.arr(key: String): JsonArray? = this[key] as? JsonArray

    fun JsonElement?.objOrNull(): JsonObject? = this as? JsonObject

    fun JsonElement?.arrOrNull(): JsonArray? = this as? JsonArray

    fun JsonElement?.strOrNull(): String? = stringOrNull(this)

    fun cleanStringList(value: JsonElement?, limit: Int, itemLimit: Int? = null): List<String> {
        val array = value as? JsonArray ?: return emptyList()
        val result = mutableListOf<String>()
        for (item in array) {
            val text = stringOrNull(item)?.trim()?.let { if (itemLimit != null) it.take(itemLimit).trim() else it } ?: continue
            if (text.isNotEmpty() && text !in result) result += text
            if (result.size >= limit) break
        }
        return result
    }

    fun cleanCodeFence(text: String): String {
        var cleaned = text.trim()
        if (cleaned.startsWith("```")) {
            cleaned = cleaned.replace(Regex("^```[a-zA-Z]*\\s*"), "")
            cleaned = cleaned.replace(Regex("\\s*```$"), "")
        }
        return cleaned.trim()
    }

    private fun findBalancedEnd(text: String, start: Int): Int? {
        val open = text[start]
        val close = if (open == '{') '}' else ']'
        var depth = 0
        var inString = false
        var escape = false
        for (index in start until text.length) {
            val ch = text[index]
            if (inString) {
                if (escape) escape = false else if (ch == '\\') escape = true else if (ch == '"') inString = false
                continue
            }
            when (ch) {
                '"' -> inString = true
                open -> depth += 1
                close -> {
                    depth -= 1
                    if (depth == 0) return index
                }
            }
        }
        return null
    }

    /** Tolerant JSON parse: accepts code fences and leading/trailing prose (like the PC loader). */
    fun parseLoose(text: String): JsonElement? {
        val cleaned = cleanCodeFence(text)
        runCatching { return parser.parseToJsonElement(cleaned) }
        val objectStart = cleaned.indexOf('{')
        val arrayStart = cleaned.indexOf('[')
        val start = listOf(objectStart, arrayStart).filter { it >= 0 }.minOrNull() ?: return null
        val end = findBalancedEnd(cleaned, start) ?: return null
        return runCatching { parser.parseToJsonElement(cleaned.substring(start, end + 1)) }.getOrNull()
    }

    fun parseLooseObject(text: String): JsonObject? = parseLoose(text) as? JsonObject

    fun parseLooseArray(text: String): JsonArray? = parseLoose(text) as? JsonArray

    /** Resolve an RFC 6901 JSON Pointer. Returns null when it cannot be resolved. */
    fun resolvePointer(root: JsonElement, pointer: String): JsonElement? {
        if (pointer.isEmpty()) return root
        if (!pointer.startsWith("/")) return null
        var current: JsonElement = root
        for (raw in pointer.substring(1).split('/')) {
            val token = raw.replace("~1", "/").replace("~0", "~")
            current = when (current) {
                is JsonObject -> current[token] ?: return null
                is JsonArray -> {
                    if (token.isEmpty() || token.any { !it.isDigit() }) return null
                    token.toIntOrNull()?.let { current.getOrNull(it) } ?: return null
                }
                else -> return null
            }
        }
        return current
    }

    /** Recursively drop filesystem-like fields from API responses (mirrors _strip_filesystem_paths). */
    fun stripFilesystemPaths(element: JsonElement): JsonElement = when (element) {
        is JsonObject -> JsonObject(element.filterKeys { it !in BLOCKED_PATH_KEYS }.mapValues { stripFilesystemPaths(it.value) })
        is JsonArray -> JsonArray(element.map { stripFilesystemPaths(it) })
        else -> element
    }

    /** Drop filesystem-ish keys from chunk metadata before returning retrieval evidence. */
    fun publicMetadata(metadata: JsonObject): JsonObject =
        JsonObject(metadata.filterKeys { it !in PUBLIC_METADATA_BLOCKED })

    fun measureCompactBytes(element: JsonElement): Int = element.toString().toByteArray(Charsets.UTF_8).size

    fun writeAtomically(target: File, bytes: ByteArray) {
        target.parentFile?.mkdirs()
        val temp = File(target.parentFile, "." + target.name + "." + UUID.randomUUID().toString().replace("-", "") + ".tmp")
        try {
            FileOutputStream(temp).use { output ->
                output.write(bytes)
                output.flush()
                output.fd.sync()
            }
            if (target.exists()) target.delete()
            if (!temp.renameTo(target)) {
                temp.copyTo(target, overwrite = true)
                temp.delete()
            }
        } finally {
            if (temp.exists()) temp.delete()
        }
    }

    fun nearlyEqual(a: Double, b: Double): Boolean = abs(a - b) < 1e-9

    private val BLOCKED_PATH_KEYS = setOf("file", "clip_file", "file_path", "work_dir", "detail_path", "index_path")
    private val PUBLIC_METADATA_BLOCKED = setOf("file", "clip_file", "path", "detail_path", "index_path")
}

fun JsonObject.objOrNull(key: String): JsonObject? = this[key] as? JsonObject
fun JsonObject.arrOrNull(key: String): JsonArray? = this[key] as? JsonArray
fun JsonObject.hasKey(key: String): Boolean = this.containsKey(key)
