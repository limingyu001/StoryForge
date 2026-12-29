package com.storyforge.lite.editing

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import java.io.File
import java.io.FileOutputStream
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.time.Instant
import kotlin.math.max

class SnapshotCorruptException(message: String) : Exception(message)

/**
 * File-backed version/checkpoint snapshot store using the PC directory layout under editing/snapshots.
 * All mutating calls are expected to run under the workbench/service project lock.
 * Snapshot files are immutable; index writes preserve unknown fields and bump an independent revision.
 */
class SnapshotStore(
    private val projectId: String,
    private val editingDir: File,
) {
    private val prettyJson = Json {
        ignoreUnknownKeys = true
        prettyPrint = true
        prettyPrintIndent = "  "
    }
    private val plainJson = Json { ignoreUnknownKeys = true }

    val snapshotsDir: File = File(editingDir, "snapshots")
    val indexFile: File = File(snapshotsDir, "index.json")

    data class CreateResult(val entry: JsonObject, val indexRevision: Int)

    fun readIndex(): VersionSupport.SnapshotIndex {
        if (!indexFile.isFile) return VersionSupport.emptyIndex()
        return try {
            VersionSupport.parseIndex(plainJson.parseToJsonElement(indexFile.readText(Charsets.UTF_8)))
        } catch (error: Exception) {
            VersionSupport.SnapshotIndex(
                schemaVersion = VersionSupport.INDEX_SCHEMA_VERSION,
                revision = 1,
                versions = emptyList(),
                checkpoints = emptyList(),
                raw = JsonObject(emptyMap()),
                corrupt = true,
                warning = "快照索引损坏（无法解析），已按空列表处理",
            )
        }
    }

    private fun writeIndex(index: VersionSupport.SnapshotIndex) {
        try {
            snapshotsDir.mkdirs()
            if (index.corrupt && indexFile.isFile) {
                val backup = File(snapshotsDir, "index.json.corrupt-${System.currentTimeMillis()}")
                runCatching { indexFile.copyTo(backup, overwrite = true) }
            }
            val text = prettyJson.encodeToString(JsonObject.serializer(), VersionSupport.encodeIndex(index))
            atomicWrite(indexFile, text.toByteArray(Charsets.UTF_8))
        } catch (error: Exception) {
            throw EditingException("EDITING_SNAPSHOT_WRITE_FAILED", "写入快照索引失败：${error.message ?: "未知错误"}")
        }
    }

    fun listVersions(): List<JsonObject> = readIndex().versions.toList()

    fun listCheckpoints(now: Instant = Instant.now()): List<JsonObject> =
        readIndex().checkpoints.filter { VersionSupport.isCheckpointLive(it, now) }

    fun findEntry(kind: String, entryId: String): Pair<JsonObject?, VersionSupport.SnapshotIndex> {
        val index = readIndex()
        val entries = if (kind == VersionSupport.KIND_VERSION) index.versions else index.checkpoints
        return entries.firstOrNull { VersionSupport.entryId(it) == entryId } to index
    }

    fun createVersion(
        doc: JsonObject,
        name: String,
        description: String?,
        source: String,
        sourceDraftId: String?,
        createdBy: String = "user",
        now: Instant = Instant.now(),
    ): CreateResult = create(
        kind = VersionSupport.KIND_VERSION,
        doc = doc,
        name = name,
        description = description,
        source = source,
        sourceDraftId = sourceDraftId,
        createdBy = createdBy,
        sessionId = null,
        reason = null,
        now = now,
    )

    fun createCheckpoint(
        doc: JsonObject,
        name: String? = null,
        sessionId: String? = null,
        createdBy: String = "user",
        source: String,
        sourceDraftId: String? = null,
        reason: String? = null,
        now: Instant = Instant.now(),
    ): CreateResult = create(
        kind = VersionSupport.KIND_CHECKPOINT,
        doc = doc,
        name = name?.trim()?.takeIf { it.isNotEmpty() } ?: "检查点",
        description = null,
        source = source,
        sourceDraftId = sourceDraftId,
        createdBy = createdBy,
        sessionId = sessionId,
        reason = reason,
        now = now,
    )

    private fun create(
        kind: String,
        doc: JsonObject,
        name: String,
        description: String?,
        source: String,
        sourceDraftId: String?,
        createdBy: String,
        sessionId: String?,
        reason: String?,
        now: Instant,
    ): CreateResult {
        val normalizedName = VersionSupport.normalizeName(name)
        validateDocumentForSnapshot(doc)
        val isVersion = kind == VersionSupport.KIND_VERSION
        val id = if (isVersion) VersionSupport.newVersionId() else VersionSupport.newCheckpointId()
        val subdir = if (isVersion) "versions" else "checkpoints"
        val snapshotPath = "snapshots/$subdir/$id.json"
        val target = File(editingDir, snapshotPath)
        val canonical = (VersionSupport.canonicalJson(doc) + "\n").toByteArray(Charsets.UTF_8)
        val sha = VersionSupport.sha256Hex(canonical)
        try {
            target.parentFile?.mkdirs()
            atomicWrite(target, canonical)
        } catch (error: Exception) {
            throw EditingException("EDITING_SNAPSHOT_WRITE_FAILED", "写入快照失败：${error.message ?: "未知错误"}")
        }

        val createdAt = VersionSupport.nowIso(now)
        val expiresAt = if (isVersion) null else VersionSupport.expiresAtIso(now)
        val entry = VersionSupport.buildEntry(
            id = id,
            name = normalizedName,
            description = description,
            revision = doc.objVal("meta")?.intVal("revision") ?: 1,
            snapshotPath = snapshotPath,
            sha256 = sha,
            createdBy = createdBy,
            createdAt = createdAt,
            sessionId = sessionId,
            expiresAt = expiresAt,
            source = source,
            sourceDraftId = sourceDraftId,
            reason = reason,
        )

        val index = readIndex()
        try {
            val versions = if (isVersion) index.versions + entry else index.versions
            val checkpoints = if (isVersion) index.checkpoints else VersionSupport.pruneCheckpoints(index.checkpoints + entry, now)
            val nextIndex = VersionSupport.SnapshotIndex(
                schemaVersion = VersionSupport.INDEX_SCHEMA_VERSION,
                revision = max(1, index.revision) + 1,
                versions = versions,
                checkpoints = checkpoints,
                raw = index.raw,
                corrupt = index.corrupt,
            )
            writeIndex(nextIndex)
            return CreateResult(entry, nextIndex.revision)
        } catch (error: Exception) {
            runCatching { target.delete() }
            throw error
        }
    }

    fun loadSnapshot(entry: JsonObject): JsonObject {
        val snapshotPath = entry.strVal("snapshot_path") ?: throw corrupt("快照路径缺失")
        if (!Regex("^snapshots/(versions|checkpoints)/[a-z0-9_]+\\.json$").matches(snapshotPath)) {
            throw corrupt("快照路径非法")
        }
        val root = snapshotsDir.canonicalFile
        val target = File(editingDir, snapshotPath).canonicalFile
        if (!target.path.startsWith(root.path + File.separator)) throw corrupt("快照路径不在 snapshots 目录内")
        if (!target.isFile) throw corrupt("快照文件不存在")
        val bytes = try {
            target.readBytes()
        } catch (error: Exception) {
            throw corrupt("快照文件无法读取")
        }
        val expected = entry.strVal("sha256") ?: throw corrupt("快照 sha256 缺失")
        if (VersionSupport.sha256Hex(bytes) != expected) throw corrupt("快照 sha256 不一致")
        val doc = try {
            plainJson.parseToJsonElement(bytes.toString(Charsets.UTF_8)) as? JsonObject ?: throw corrupt("快照不是 JSON 对象")
        } catch (error: SnapshotCorruptException) {
            throw error
        } catch (error: Exception) {
            throw corrupt("快照 JSON 无法解析")
        }
        if (doc.strVal("project_id") != projectId) throw corrupt("快照 project_id 不一致")
        validateDocumentForSnapshot(doc, corruptOnFailure = true)
        return doc
    }

    fun delete(kind: String, entryId: String): Boolean {
        val (entry, index) = findEntry(kind, entryId)
        if (entry == null) return false
        val isVersion = kind == VersionSupport.KIND_VERSION
        val versions = if (isVersion) index.versions.filter { VersionSupport.entryId(it) != entryId } else index.versions
        val checkpoints = if (isVersion) index.checkpoints else index.checkpoints.filter { VersionSupport.entryId(it) != entryId }
        val nextIndex = VersionSupport.SnapshotIndex(
            schemaVersion = VersionSupport.INDEX_SCHEMA_VERSION,
            revision = max(1, index.revision) + 1,
            versions = versions,
            checkpoints = checkpoints,
            raw = index.raw,
            corrupt = index.corrupt,
        )
        writeIndex(nextIndex)
        entry.strVal("snapshot_path")?.let { rel ->
            runCatching {
                val root = snapshotsDir.canonicalFile
                val target = File(editingDir, rel).canonicalFile
                if (target.path.startsWith(root.path + File.separator)) target.delete()
            }
        }
        return true
    }

    private fun validateDocumentForSnapshot(doc: JsonObject, corruptOnFailure: Boolean = false) {
        val issues = ArrayList<String>()
        if (doc.strVal("project_id") != projectId) issues.add("快照 project_id 不一致")
        if (doc.strVal("schema_version") != EditingDocuments.SCHEMA_VERSION) issues.add("快照 schema_version 应为 ${EditingDocuments.SCHEMA_VERSION}")
        issues.addAll(EditingDocuments.validate(doc))
        if (issues.isNotEmpty()) {
            val message = issues.take(3).joinToString("；")
            if (corruptOnFailure) throw corrupt("快照文档校验失败：$message")
            throw EditingException("EDITING_VALIDATION_FAILED", message)
        }
    }

    private fun corrupt(message: String): SnapshotCorruptException = SnapshotCorruptException(message)

    private fun atomicWrite(target: File, bytes: ByteArray) {
        target.parentFile?.mkdirs()
        val temp = File(target.parentFile, target.name + ".tmp-${System.nanoTime()}")
        try {
            FileOutputStream(temp).use { output ->
                output.write(bytes)
                output.flush()
                output.fd.sync()
            }
            try {
                Files.move(temp.toPath(), target.toPath(), StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING)
            } catch (_: Exception) {
                Files.move(temp.toPath(), target.toPath(), StandardCopyOption.REPLACE_EXISTING)
            }
        } finally {
            if (temp.exists()) runCatching { temp.delete() }
        }
    }
}
