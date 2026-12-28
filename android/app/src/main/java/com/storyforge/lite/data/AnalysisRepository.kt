package com.storyforge.lite.data

import android.content.ContentValues
import android.database.Cursor
import com.storyforge.lite.analysis.AnalysisJson
import com.storyforge.lite.core.TimeUtil
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.put
import kotlin.math.max
import kotlin.math.min

data class AnalysisRunRecord(
    val id: String,
    val projectId: String,
    val mediaId: String,
    val mediaFileName: String,
    val engineStatus: String,
    val indexStatus: String,
    val stage: String?,
    val progress: Int,
    val message: String?,
    val workDir: String?,
    val detailPath: String?,
    val indexPath: String?,
    val detailSha256: String?,
    val indexSha256: String?,
    val durationMs: Int?,
    val hasAudio: Boolean?,
    val warningsJson: String,
    val error: String?,
    val isActive: Boolean,
    val pipelineSignature: String?,
    val reusedFromRunId: String?,
    val reuseAllowed: Boolean,
    val startedAt: String?,
    val finishedAt: String?,
    val createdAt: String,
    val updatedAt: String,
)

data class ChunkInsertRow(
    val chunkKey: String,
    val kind: String,
    val ref: String,
    val entityId: String?,
    val sceneId: String?,
    val startMs: Int?,
    val endMs: Int?,
    val text: String,
    val textSha256: String,
    val metadataJson: String,
    val embeddingBytes: ByteArray,
    val embeddingModel: String,
    val embeddingDim: Int,
)

data class StoredChunkRow(
    val id: Long,
    val runId: String,
    val projectId: String,
    val mediaId: String,
    val mediaFileName: String,
    val chunkKey: String,
    val kind: String,
    val ref: String,
    val entityId: String?,
    val sceneId: String?,
    val startMs: Int?,
    val endMs: Int?,
    val text: String,
    val metadata: String,
    val embedding: ByteArray,
)

class AnalysisRepository(private val database: AppDatabase) {
    private val runSelect = "SELECT r.id, r.project_id, r.media_id, COALESCE(m.file_name, ''), r.engine_status, r.index_status, " +
        "r.stage, r.progress, r.message, r.work_dir, r.detail_path, r.index_path, r.detail_sha256, r.index_sha256, " +
        "r.duration_ms, r.has_audio, r.warnings, r.error, r.is_active, r.pipeline_signature, r.reused_from_run_id, " +
        "r.reuse_allowed, r.started_at, r.finished_at, r.created_at, r.updated_at " +
        "FROM analysis_runs r LEFT JOIN media_files m ON m.id = r.media_id "

    @Synchronized
    fun getRun(runId: String): AnalysisRunRecord? {
        database.readableDatabase.rawQuery(runSelect + "WHERE r.id = ?", arrayOf(runId)).use { cursor ->
            return if (cursor.moveToFirst()) cursor.toRun() else null
        }
    }

    @Synchronized
    fun listLatestRuns(projectId: String): List<AnalysisRunRecord> {
        val rows = ArrayList<AnalysisRunRecord>()
        database.readableDatabase.rawQuery(
            runSelect + "WHERE r.project_id = ? ORDER BY r.created_at DESC, r.id DESC",
            arrayOf(projectId),
        ).use { cursor ->
            while (cursor.moveToNext()) rows.add(cursor.toRun())
        }
        val latest = LinkedHashMap<String, AnalysisRunRecord>()
        for (row in rows) if (row.mediaId !in latest) latest[row.mediaId] = row
        return latest.values.toList()
    }

    @Synchronized
    fun listRunsForMedia(mediaId: String): List<AnalysisRunRecord> {
        val rows = ArrayList<AnalysisRunRecord>()
        database.readableDatabase.rawQuery(
            runSelect + "WHERE r.media_id = ? ORDER BY r.created_at DESC, r.id DESC",
            arrayOf(mediaId),
        ).use { cursor ->
            while (cursor.moveToNext()) rows.add(cursor.toRun())
        }
        return rows
    }

    @Synchronized
    fun findInProgressRun(mediaId: String): AnalysisRunRecord? {
        database.readableDatabase.rawQuery(
            runSelect + "WHERE r.media_id = ? AND r.engine_status IN ('queued', 'running') LIMIT 1",
            arrayOf(mediaId),
        ).use { cursor ->
            return if (cursor.moveToFirst()) cursor.toRun() else null
        }
    }

    @Synchronized
    fun findActiveRun(mediaId: String): AnalysisRunRecord? {
        database.readableDatabase.rawQuery(
            runSelect + "WHERE r.media_id = ? AND r.is_active = 1 LIMIT 1",
            arrayOf(mediaId),
        ).use { cursor ->
            return if (cursor.moveToFirst()) cursor.toRun() else null
        }
    }

    @Synchronized
    fun findReusableRun(contentSha256: String, fileType: String, signature: String, excludeRunId: String): AnalysisRunRecord? {
        database.readableDatabase.rawQuery(
            runSelect +
                "WHERE m.content_sha256 = ? AND m.file_type = ? AND r.pipeline_signature = ? " +
                "AND r.engine_status IN ('succeeded', 'partial') AND r.index_status = 'ready' " +
                "AND r.is_active = 1 AND r.id != ? " +
                "ORDER BY r.finished_at DESC, r.created_at DESC, r.id DESC LIMIT 1",
            arrayOf(contentSha256, fileType, signature, excludeRunId),
        ).use { cursor ->
            return if (cursor.moveToFirst()) cursor.toRun() else null
        }
    }

    @Synchronized
    fun createRun(
        projectId: String,
        mediaId: String,
        runId: String,
        workDir: String,
        pipelineSignature: String,
        reuseAllowed: Boolean,
    ): AnalysisRunRecord {
        val now = TimeUtil.nowIso()
        val db = database.writableDatabase
        db.beginTransaction()
        try {
            db.insertOrThrow("analysis_runs", null, ContentValues().apply {
                put("id", runId)
                put("project_id", projectId)
                put("media_id", mediaId)
                put("engine_status", "queued")
                put("index_status", "pending")
                put("stage", "queued")
                put("progress", 0)
                put("message", "排队中")
                put("work_dir", workDir)
                put("warnings", "[]")
                put("is_active", 0)
                put("pipeline_signature", pipelineSignature)
                put("reuse_allowed", if (reuseAllowed) 1 else 0)
                put("created_at", now)
                put("updated_at", now)
            })
            db.update("projects", ContentValues().apply {
                put("status", "analyzing")
                put("updated_at", now)
            }, "id = ?", arrayOf(projectId))
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }
        return getRun(runId) ?: throw IllegalStateException("分析任务创建失败")
    }

    @Synchronized
    fun deleteRun(runId: String) {
        // Only used if creation partially fails; FK cascades clean up chunks/documents.
        database.writableDatabase.delete("analysis_runs", "id = ?", arrayOf(runId))
    }

    @Synchronized
    fun markRunning(runId: String) {
        database.writableDatabase.update(
            "analysis_runs",
            ContentValues().apply {
                put("engine_status", "running")
                put("started_at", TimeUtil.nowIso())
                put("stage", "probe_media")
                put("progress", 5)
                put("message", "媒体探测中")
                putNull("error")
                put("updated_at", TimeUtil.nowIso())
            },
            "id = ?",
            arrayOf(runId),
        )
    }

    @Synchronized
    fun updateProgress(runId: String, stage: String, progress: Int, message: String, allowIndexing: Boolean = false) {
        val run = getRun(runId) ?: return
        val active = run.engineStatus == "running" || (allowIndexing && run.indexStatus == "indexing")
        if (!active) return
        val newProgress = max(run.progress, min(100, progress))
        database.writableDatabase.update(
            "analysis_runs",
            ContentValues().apply {
                put("stage", stage)
                put("progress", newProgress)
                put("message", message)
                put("updated_at", TimeUtil.nowIso())
            },
            "id = ?",
            arrayOf(runId),
        )
    }

    @Synchronized
    fun setEngineResult(
        runId: String,
        engineStatus: String,
        detailPath: String,
        indexPath: String,
        detailSha256: String,
        indexSha256: String,
        durationMs: Int?,
        hasAudio: Boolean?,
        warningsJson: String,
    ) {
        val values = ContentValues().apply {
            put("engine_status", engineStatus)
            put("index_status", "indexing")
            put("stage", "ingest")
            put("progress", 92)
            put("message", "校验分析结果")
            put("detail_path", detailPath)
            put("index_path", indexPath)
            put("detail_sha256", detailSha256)
            put("index_sha256", indexSha256)
            if (durationMs != null) put("duration_ms", durationMs) else putNull("duration_ms")
            if (hasAudio != null) put("has_audio", if (hasAudio) 1 else 0) else putNull("has_audio")
            put("warnings", warningsJson)
            putNull("error")
            put("updated_at", TimeUtil.nowIso())
        }
        database.writableDatabase.update("analysis_runs", values, "id = ?", arrayOf(runId))
    }

    @Synchronized
    fun markReuse(
        runId: String,
        source: AnalysisRunRecord,
        detailPath: String,
        indexPath: String,
        detailSha256: String,
        indexSha256: String,
        engineStatus: String,
        warningsJson: String,
    ) {
        val values = ContentValues().apply {
            put("engine_status", engineStatus)
            put("index_status", "indexing")
            put("stage", "reuse")
            put("progress", 92)
            put("message", "复用已有分析结果")
            put("detail_path", detailPath)
            put("index_path", indexPath)
            put("detail_sha256", detailSha256)
            put("index_sha256", indexSha256)
            if (source.durationMs != null) put("duration_ms", source.durationMs) else putNull("duration_ms")
            if (source.hasAudio != null) put("has_audio", if (source.hasAudio) true else false) else putNull("has_audio")
            put("warnings", warningsJson)
            put("reused_from_run_id", source.id)
            put("updated_at", TimeUtil.nowIso())
        }
        database.writableDatabase.update("analysis_runs", values, "id = ?", arrayOf(runId))
    }

    @Synchronized
    fun startReindex(runId: String, progress: Int) {
        database.writableDatabase.update(
            "analysis_runs",
            ContentValues().apply {
                put("index_status", "indexing")
                put("stage", "ingest")
                put("progress", max(progress, 92))
                put("message", "重建索引中")
                putNull("error")
                putNull("finished_at")
                put("updated_at", TimeUtil.nowIso())
            },
            "id = ?",
            arrayOf(runId),
        )
    }

    @Synchronized
    fun markEngineFailed(runId: String, message: String) {
        val run = getRun(runId) ?: return
        val now = TimeUtil.nowIso()
        database.writableDatabase.update(
            "analysis_runs",
            ContentValues().apply {
                put("engine_status", "failed")
                put("index_status", "failed")
                put("stage", "failed")
                put("message", "分析失败")
                put("error", message.take(4000))
                put("finished_at", now)
                put("updated_at", now)
            },
            "id = ?",
            arrayOf(runId),
        )
        refreshProjectStatus(run.projectId)
    }

    @Synchronized
    fun markIndexFailed(runId: String, message: String) {
        val run = getRun(runId) ?: return
        val now = TimeUtil.nowIso()
        database.writableDatabase.update(
            "analysis_runs",
            ContentValues().apply {
                put("index_status", "failed")
                put("stage", "ingest_failed")
                put("message", "索引失败，可重试")
                put("error", message.take(4000))
                put("finished_at", now)
                put("updated_at", now)
            },
            "id = ?",
            arrayOf(runId),
        )
        refreshProjectStatus(run.projectId)
    }

    @Synchronized
    fun saveDocumentsAndChunks(
        runId: String,
        projectId: String,
        mediaId: String,
        indexPayload: String,
        indexSchemaVersion: String,
        indexPath: String,
        indexSha256: String,
        detailPayload: String,
        detailSchemaVersion: String,
        detailPath: String,
        detailSha256: String,
        chunks: List<ChunkInsertRow>,
    ) {
        val db = database.writableDatabase
        val now = TimeUtil.nowIso()
        db.beginTransaction()
        try {
            db.delete("analysis_documents", "run_id = ?", arrayOf(runId))
            db.delete("analysis_chunks", "run_id = ?", arrayOf(runId))
            db.insertOrThrow("analysis_documents", null, ContentValues().apply {
                put("run_id", runId)
                put("kind", "overall")
                put("schema_version", indexSchemaVersion)
                put("file_path", indexPath)
                put("sha256", indexSha256)
                put("payload", indexPayload)
                put("created_at", now)
            })
            db.insertOrThrow("analysis_documents", null, ContentValues().apply {
                put("run_id", runId)
                put("kind", "detail")
                put("schema_version", detailSchemaVersion)
                put("file_path", detailPath)
                put("sha256", detailSha256)
                put("payload", detailPayload)
                put("created_at", now)
            })
            for (chunk in chunks) {
                db.insertOrThrow("analysis_chunks", null, ContentValues().apply {
                    put("run_id", runId)
                    put("project_id", projectId)
                    put("media_id", mediaId)
                    put("chunk_key", chunk.chunkKey)
                    put("kind", chunk.kind)
                    put("ref", chunk.ref)
                    if (chunk.entityId != null) put("entity_id", chunk.entityId) else putNull("entity_id")
                    if (chunk.sceneId != null) put("scene_id", chunk.sceneId) else putNull("scene_id")
                    if (chunk.startMs != null) put("start_ms", chunk.startMs) else putNull("start_ms")
                    if (chunk.endMs != null) put("end_ms", chunk.endMs) else putNull("end_ms")
                    put("text", chunk.text)
                    put("text_sha256", chunk.textSha256)
                    put("metadata", chunk.metadataJson)
                    put("embedding", chunk.embeddingBytes)
                    put("embedding_model", chunk.embeddingModel)
                    put("embedding_dim", chunk.embeddingDim)
                    put("is_active", 0)
                    put("created_at", now)
                })
            }
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }
    }

    /** One transaction: deactivate old active runs/chunks, activate this run, settle project status. */
    @Synchronized
    fun finalizeRun(runId: String, warningsJson: String, message: String) {
        val run = getRun(runId) ?: return
        val db = database.writableDatabase
        val now = TimeUtil.nowIso()
        db.beginTransaction()
        try {
            db.update(
                "analysis_runs",
                ContentValues().apply { put("is_active", 0) },
                "media_id = ? AND id != ? AND is_active = 1",
                arrayOf(run.mediaId, runId),
            )
            db.update(
                "analysis_chunks",
                ContentValues().apply { put("is_active", 0) },
                "media_id = ? AND run_id != ?",
                arrayOf(run.mediaId, runId),
            )
            db.update(
                "analysis_runs",
                ContentValues().apply {
                    put("is_active", 1)
                    put("index_status", "ready")
                    put("stage", "done")
                    put("progress", 100)
                    put("message", message)
                    put("finished_at", now)
                    put("warnings", warningsJson)
                    putNull("error")
                    put("updated_at", now)
                },
                "id = ?",
                arrayOf(runId),
            )
            db.update("analysis_chunks", ContentValues().apply { put("is_active", 1) }, "run_id = ?", arrayOf(runId))
            updateProjectStatusLocked(db, run.projectId, now)
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }
    }

    @Synchronized
    fun refreshProjectStatus(projectId: String) {
        val db = database.writableDatabase
        db.beginTransaction()
        try {
            updateProjectStatusLocked(db, projectId, TimeUtil.nowIso())
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }
    }

    private fun updateProjectStatusLocked(db: android.database.sqlite.SQLiteDatabase, projectId: String, now: String) {
        val desired = desiredProjectStatus(db, projectId)
        db.update(
            "projects",
            ContentValues().apply {
                put("status", desired)
                put("updated_at", now)
            },
            "id = ?",
            arrayOf(projectId),
        )
    }

    private fun desiredProjectStatus(db: android.database.sqlite.SQLiteDatabase, projectId: String): String {
        db.rawQuery(
            "SELECT COUNT(*) FROM analysis_runs WHERE project_id = ? AND engine_status IN ('queued', 'running')",
            arrayOf(projectId),
        ).use { cursor ->
            if (cursor.moveToFirst() && cursor.getInt(0) > 0) return "analyzing"
        }
        db.rawQuery(
            "SELECT COUNT(*) FROM analysis_runs WHERE project_id = ? AND is_active = 1",
            arrayOf(projectId),
        ).use { cursor ->
            if (cursor.moveToFirst() && cursor.getInt(0) > 0) return "analyzed"
        }
        db.rawQuery("SELECT COUNT(*) FROM media_files WHERE project_id = ?", arrayOf(projectId)).use { cursor ->
            if (cursor.moveToFirst() && cursor.getInt(0) > 0) return "uploaded"
        }
        return "created"
    }

    @Synchronized
    fun getDocumentPayload(runId: String, kind: String): String? {
        database.readableDatabase.rawQuery(
            "SELECT payload FROM analysis_documents WHERE run_id = ? AND kind = ? LIMIT 1",
            arrayOf(runId, kind),
        ).use { cursor ->
            return if (cursor.moveToFirst()) cursor.getString(0) else null
        }
    }

    // --- embedding cache --------------------------------------------------

    @Synchronized
    fun getEmbeddingCache(hashes: List<String>, model: String, dim: Int): Map<String, ByteArray> {
        if (hashes.isEmpty()) return emptyMap()
        val result = HashMap<String, ByteArray>()
        for (batch in hashes.chunked(400)) {
            val placeholders = batch.joinToString(",") { "?" }
            val args = ArrayList<String>(batch.size + 2)
            args.add(model)
            args.add(dim.toString())
            args.addAll(batch)
            database.readableDatabase.rawQuery(
                "SELECT text_sha256, embedding FROM embedding_cache WHERE model = ? AND dim = ? AND text_sha256 IN ($placeholders)",
                args.toTypedArray(),
            ).use { cursor ->
                while (cursor.moveToNext()) {
                    val blob = cursor.getBlob(1)
                    if (blob != null && blob.size == dim * 4) result[cursor.getString(0)] = blob
                }
            }
        }
        return result
    }

    @Synchronized
    fun putEmbeddingCache(entries: List<Triple<String, FloatArray, ByteArray>>, model: String, dim: Int) {
        if (entries.isEmpty()) return
        val db = database.writableDatabase
        db.beginTransaction()
        try {
            for ((hash, _, blob) in entries) {
                db.execSQL(
                    "INSERT OR IGNORE INTO embedding_cache (text_sha256, model, dim, embedding, created_at) VALUES (?, ?, ?, ?, ?)",
                    arrayOf(hash, model, dim.toString(), blob, TimeUtil.nowIso()),
                )
            }
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }
    }

    // --- retrieval --------------------------------------------------------

    @Synchronized
    fun loadActiveChunks(
        projectId: String,
        mediaId: String?,
        kinds: List<String>,
        startMs: Int?,
        endMs: Int?,
    ): List<StoredChunkRow> {
        val where = ArrayList<String>()
        val args = ArrayList<String>()
        where.add("c.project_id = ?")
        args.add(projectId)
        where.add("c.is_active = 1")
        where.add("c.embedding IS NOT NULL")
        if (mediaId != null) {
            where.add("c.media_id = ?")
            args.add(mediaId)
        }
        if (kinds.isNotEmpty()) {
            where.add("c.kind IN (" + kinds.joinToString(",") { "?" } + ")")
            args.addAll(kinds)
        }
        if (startMs != null) {
            where.add("c.end_ms IS NOT NULL AND c.end_ms > ?")
            args.add(startMs.toString())
        }
        if (endMs != null) {
            where.add("c.start_ms IS NOT NULL AND c.start_ms < ?")
            args.add(endMs.toString())
        }
        val sql = "SELECT c.id, c.run_id, c.project_id, c.media_id, COALESCE(m.file_name, ''), c.chunk_key, c.kind, c.ref, " +
            "c.entity_id, c.scene_id, c.start_ms, c.end_ms, c.text, c.metadata, c.embedding " +
            "FROM analysis_chunks c JOIN media_files m ON m.id = c.media_id " +
            "WHERE " + where.joinToString(" AND ") + " ORDER BY c.id ASC"
        val rows = ArrayList<StoredChunkRow>()
        database.readableDatabase.rawQuery(sql, args.toTypedArray()).use { cursor ->
            while (cursor.moveToNext()) {
                val blob = cursor.getBlob(14) ?: continue
                rows.add(
                    StoredChunkRow(
                        id = cursor.getLong(0),
                        runId = cursor.getString(1),
                        projectId = cursor.getString(2),
                        mediaId = cursor.getString(3),
                        mediaFileName = cursor.getString(4),
                        chunkKey = cursor.getString(5),
                        kind = cursor.getString(6),
                        ref = cursor.getString(7),
                        entityId = if (cursor.isNull(8)) null else cursor.getString(8),
                        sceneId = if (cursor.isNull(9)) null else cursor.getString(9),
                        startMs = if (cursor.isNull(10)) null else cursor.getInt(10),
                        endMs = if (cursor.isNull(11)) null else cursor.getInt(11),
                        text = cursor.getString(12),
                        metadata = cursor.getString(13) ?: "{}",
                        embedding = blob,
                    ),
                )
            }
        }
        return rows
    }

    // --- project brief (for project cards / home wall) -------------------

    @Synchronized
    fun projectBrief(projectId: String): JsonObject? {
        val runs = ArrayList<Pair<String, String>>()
        database.readableDatabase.rawQuery(
            "SELECT id, updated_at FROM analysis_runs WHERE project_id = ? AND is_active = 1 " +
                "ORDER BY updated_at DESC, created_at DESC, id DESC",
            arrayOf(projectId),
        ).use { cursor ->
            while (cursor.moveToNext()) runs.add(cursor.getString(0) to cursor.getString(1))
        }
        if (runs.isEmpty()) return null
        val count = runs.size
        val latestId = runs.first().first
        val payloadText = getDocumentPayload(latestId, "overall")
        val payload = payloadText?.let { runCatching { AnalysisJson.parseLooseObject(it) }.getOrNull() }
        val overall = (payload?.get("overall") as? JsonObject) ?: JsonObject(emptyMap())
        val stats = (payload?.get("stats") as? JsonObject) ?: JsonObject(emptyMap())
        return buildJsonObject {
            put("title", cleanText(overall["title"]))
            put("one_line_summary", cleanText(overall["one_line_summary"]))
            put("content_type", cleanText(overall["content_type"]))
            put("keywords", cleanTextList(overall["keywords"], 12))
            put("tone", cleanTextList(overall["tone"], 12))
            put("scene_count", intValue(stats["scene_count"]))
            put("key_moment_count", intValue(stats["key_moment_count"]))
            put("audio_event_count", intValue(stats["audio_event_count"]))
            put("analyzed_media_count", count)
        }
    }

    private fun cleanText(element: JsonElement?): String {
        val primitive = element as? JsonPrimitive ?: return ""
        if (!primitive.isString) return ""
        return primitive.content.trim()
    }

    private fun cleanTextList(element: JsonElement?, limit: Int): JsonArray {
        val array = element as? JsonArray ?: return JsonArray(emptyList())
        val result = ArrayList<String>()
        for (item in array) {
            val primitive = item as? JsonPrimitive ?: continue
            if (!primitive.isString) continue
            val text = primitive.content.trim().split(Regex("\\s+")).filter { it.isNotEmpty() }.joinToString(" ")
            if (text.isNotEmpty() && text !in result) result.add(text)
            if (result.size >= limit) break
        }
        return JsonArray(result.map { JsonPrimitive(it) })
    }

    private fun intValue(element: JsonElement?): Int {
        val primitive = element as? JsonPrimitive ?: return 0
        if (primitive.isString) return 0
        return primitive.intOrNull ?: 0
    }

    private fun Cursor.toRun(): AnalysisRunRecord = AnalysisRunRecord(
        id = getString(0),
        projectId = getString(1),
        mediaId = getString(2),
        mediaFileName = getString(3),
        engineStatus = getString(4),
        indexStatus = getString(5),
        stage = if (isNull(6)) null else getString(6),
        progress = getInt(7),
        message = if (isNull(8)) null else getString(8),
        workDir = if (isNull(9)) null else getString(9),
        detailPath = if (isNull(10)) null else getString(10),
        indexPath = if (isNull(11)) null else getString(11),
        detailSha256 = if (isNull(12)) null else getString(12),
        indexSha256 = if (isNull(13)) null else getString(13),
        durationMs = if (isNull(14)) null else getInt(14),
        hasAudio = if (isNull(15)) null else getInt(15) != 0,
        warningsJson = getString(16) ?: "[]",
        error = if (isNull(17)) null else getString(17),
        isActive = getInt(18) != 0,
        pipelineSignature = if (isNull(19)) null else getString(19),
        reusedFromRunId = if (isNull(20)) null else getString(20),
        reuseAllowed = getInt(21) != 0,
        startedAt = if (isNull(22)) null else getString(22),
        finishedAt = if (isNull(23)) null else getString(23),
        createdAt = getString(24),
        updatedAt = getString(25),
    )
}
