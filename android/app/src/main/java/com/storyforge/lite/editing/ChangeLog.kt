package com.storyforge.lite.editing

import com.storyforge.lite.core.TimeUtil
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.io.File
import java.util.concurrent.ConcurrentHashMap

/**
 * Append-only recent-changes log stored at editing/changes.jsonl with PC-style 10MB x 5 rotation.
 * Records use PC-compatible field names (revision/at/actor/transaction_id/op/summary) plus Android
 * scope/doc_revision/sequence_revision/draft_id fields.
 */
class ChangeLog(
    private val editingDir: File,
    private val maxFileBytes: Long = MAX_FILE_BYTES,
) {
    private val baseFile: File = File(editingDir, "changes.jsonl")
    private val json = Json { ignoreUnknownKeys = true }

    private fun lockFor(file: File): Any =
        fileLocks.computeIfAbsent(file.canonicalPath) { Any() }

    fun append(
        actor: String,
        op: String,
        summary: String,
        scope: String,
        docRevision: Int?,
        sequenceRevision: Int?,
        draftId: String?,
        transactionId: String = VersionSupport.newTransactionId(),
        at: String = TimeUtil.nowIso(),
        extra: Map<String, JsonElement> = emptyMap(),
    ): JsonObject = synchronized(lockFor(baseFile)) {
        val existing = readAllLocked()
        val nextRevision = (existing.lastOrNull()?.intVal("revision") ?: 0) + 1
        var record = buildJsonObject {
            put("revision", nextRevision)
            put("at", at)
            put("actor", actor)
            put("transaction_id", transactionId)
            put("op", op)
            put("summary", summary)
            put("scope", scope)
            put("doc_revision", docRevision?.let { JsonPrimitive(it) } ?: JsonNull)
            put("sequence_revision", sequenceRevision?.let { JsonPrimitive(it) } ?: JsonNull)
            put("draft_id", draftId?.let { JsonPrimitive(it) } ?: JsonNull)
        }
        for ((key, value) in extra) record = record.withKey(key, value)
        try {
            baseFile.parentFile?.mkdirs()
            rotateIfNeededLocked()
            val line = VersionSupport.canonicalJson(record) + "\n"
            baseFile.appendBytes(line.toByteArray(Charsets.UTF_8))
        } catch (_: Exception) {
            // Change feed is non-critical; never fail the edit because the summary could not be written.
        }
        record
    }

    fun readAll(): List<JsonObject> = synchronized(lockFor(baseFile)) { readAllLocked() }

    fun readSince(sinceRevision: Int, limit: Int = 100): Pair<List<JsonObject>, Int> {
        val all = readAll()
        val current = all.lastOrNull()?.intVal("revision") ?: 0
        val filtered = all.filter { (it.intVal("revision") ?: 0) > sinceRevision }
        val limited = if (filtered.size > limit) filtered.takeLast(limit) else filtered
        return limited to current
    }

    private fun pathsLocked(): List<File> =
        listOf(baseFile) + (1..ROTATED_FILES).map { File(editingDir, "changes.jsonl.$it") }

    private fun readAllLocked(): List<JsonObject> {
        val byRevision = HashMap<Int, JsonObject>()
        for (path in pathsLocked()) {
            if (!path.isFile) continue
            val lines = try {
                path.readLines(Charsets.UTF_8)
            } catch (_: Exception) {
                continue
            }
            for (line in lines) {
                val trimmed = line.trim()
                if (trimmed.isEmpty()) continue
                val record = try {
                    json.parseToJsonElement(trimmed) as? JsonObject
                } catch (_: Exception) {
                    null
                } ?: continue
                val revision = record.intVal("revision") ?: continue
                if (!byRevision.containsKey(revision)) byRevision[revision] = record
            }
        }
        return byRevision.entries.sortedBy { it.key }.map { it.value }
    }

    private fun rotateIfNeededLocked() {
        if (!baseFile.isFile || baseFile.length() < maxFileBytes) return
        val oldest = File(editingDir, "changes.jsonl.$ROTATED_FILES")
        if (oldest.exists()) runCatching { oldest.delete() }
        for (index in ROTATED_FILES downTo 2) {
            val source = File(editingDir, "changes.jsonl.${index - 1}")
            val target = File(editingDir, "changes.jsonl.$index")
            if (source.isFile) {
                if (target.exists()) runCatching { target.delete() }
                runCatching { source.renameTo(target) }
            }
        }
        val first = File(editingDir, "changes.jsonl.1")
        if (first.exists()) runCatching { first.delete() }
        runCatching { baseFile.renameTo(first) }
    }

    companion object {
        const val MAX_FILE_BYTES = 10L * 1024 * 1024
        const val ROTATED_FILES = 5
        private val fileLocks = ConcurrentHashMap<String, Any>()
    }
}
