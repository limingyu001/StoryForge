package com.storyforge.lite.agent

import android.content.ContentValues
import android.database.Cursor
import com.storyforge.lite.analysis.AnalysisJson
import com.storyforge.lite.core.TimeUtil
import com.storyforge.lite.data.AppDatabase
import com.storyforge.lite.editing.EditingIds
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

// --- Records -----------------------------------------------------------------

data class AgentSessionRecord(
    val id: String,
    val projectId: String,
    val status: String,
    val activeDraftId: String?,
    val currentTurnId: String?,
    val stateJson: String,
    val createdAt: String,
    val updatedAt: String,
)

data class AgentMessageRecord(
    val id: String,
    val sessionId: String,
    val role: String,
    val text: String,
    val structuredJson: String,
    val artifactIdsJson: String,
    val clientMessageId: String?,
    val createdAt: String,
)

data class AgentTurnRecord(
    val id: String,
    val projectId: String,
    val sessionId: String?,
    val status: String,
    val stage: String?,
    val draftId: String?,
    val inputHash: String,
    val inputJson: String,
    val resultJson: String?,
    val errorCode: String?,
    val errorMessage: String?,
    val model: String,
    val promptVersion: String,
    val cancelRequested: Boolean,
    val startedAt: String,
    val finishedAt: String?,
    val updatedAt: String,
)

data class AgentEventRecord(
    val seq: Int,
    val jobId: String,
    val event: String,
    val fromState: String,
    val toState: String,
    val payloadJson: String,
    val at: String,
)

data class AgentArtifactRecord(
    val id: String,
    val sessionId: String,
    val projectId: String,
    val kind: String,
    val status: String,
    val payloadJson: String,
    val reportJson: String?,
    val humanSummary: String,
    val createdAt: String,
    val updatedAt: String,
    val appliedAt: String?,
)

/** SQLite repository over the PC-compatible director_* tables (no schema changes). */
class AgentRepository(private val database: AppDatabase) {
    private val lock = Any()

    // --- sessions -----------------------------------------------------------

    @Synchronized
    fun getOrCreateSession(projectId: String): AgentSessionRecord {
        val db = database.writableDatabase
        db.rawQuery(
            "SELECT id, project_id, status, active_draft_id, current_turn_id, session_state_json, created_at, updated_at " +
                "FROM director_sessions WHERE project_id = ? AND status = 'active' ORDER BY created_at DESC LIMIT 1",
            arrayOf(projectId),
        ).use { cursor ->
            if (cursor.moveToFirst()) return cursor.toSession()
        }
        val now = TimeUtil.nowIso()
        val id = EditingIds.session()
        val values = ContentValues().apply {
            put("id", id)
            put("project_id", projectId)
            putNull("plan_job_id")
            put("status", "active")
            put("active_plan_revision", 0)
            put("session_state_json", "{}")
            putNull("active_draft_id")
            putNull("current_turn_id")
            put("created_at", now)
            put("updated_at", now)
        }
        db.insertOrThrow("director_sessions", null, values)
        return AgentSessionRecord(id, projectId, "active", null, null, "{}", now, now)
    }

    @Synchronized
    fun getSession(projectId: String, sessionId: String): AgentSessionRecord? {
        database.readableDatabase.rawQuery(
            "SELECT id, project_id, status, active_draft_id, current_turn_id, session_state_json, created_at, updated_at " +
                "FROM director_sessions WHERE project_id = ? AND id = ?",
            arrayOf(projectId, sessionId),
        ).use { cursor ->
            return if (cursor.moveToFirst()) cursor.toSession() else null
        }
    }

    @Synchronized
    fun updateSession(
        sessionId: String,
        currentTurnId: String? = null,
        setTurn: Boolean = false,
        activeDraftId: String? = null,
        setDraft: Boolean = false,
    ) {
        val values = ContentValues().apply {
            if (setTurn) {
                if (currentTurnId == null) putNull("current_turn_id") else put("current_turn_id", currentTurnId)
            }
            if (setDraft) {
                if (activeDraftId == null) putNull("active_draft_id") else put("active_draft_id", activeDraftId)
            }
            put("updated_at", TimeUtil.nowIso())
        }
        database.writableDatabase.update("director_sessions", values, "id = ?", arrayOf(sessionId))
    }

    @Synchronized
    fun listActiveDraftIds(projectId: String): Set<String> {
        val result = HashSet<String>()
        database.readableDatabase.rawQuery(
            "SELECT active_draft_id FROM director_sessions WHERE project_id = ? AND active_draft_id IS NOT NULL",
            arrayOf(projectId),
        ).use { cursor ->
            while (cursor.moveToNext()) cursor.getString(0)?.let { result.add(it) }
        }
        return result
    }

    // --- messages -----------------------------------------------------------

    @Synchronized
    fun addMessage(
        sessionId: String,
        role: String,
        text: String,
        structured: JsonObject = JsonObject(emptyMap()),
        artifactIds: List<String> = emptyList(),
        clientMessageId: String? = null,
    ): AgentMessageRecord {
        val now = TimeUtil.nowIso()
        val id = EditingIds.message()
        val artifactJson = JsonArray(artifactIds.map { JsonPrimitive(it) }).toString()
        val values = ContentValues().apply {
            put("id", id)
            put("session_id", sessionId)
            put("role", role)
            put("text", text)
            put("structured_json", structured.toString())
            put("artifact_ids_json", artifactJson)
            if (clientMessageId == null) putNull("client_message_id") else put("client_message_id", clientMessageId)
            put("created_at", now)
        }
        database.writableDatabase.insertOrThrow("director_messages", null, values)
        return AgentMessageRecord(id, sessionId, role, text, structured.toString(), artifactJson, clientMessageId, now)
    }

    @Synchronized
    fun listMessages(sessionId: String, limit: Int = 200): List<AgentMessageRecord> {
        val capped = limit.coerceIn(1, 500)
        val rows = ArrayList<AgentMessageRecord>()
        database.readableDatabase.rawQuery(
            "SELECT id, session_id, role, text, structured_json, artifact_ids_json, client_message_id, created_at " +
                "FROM director_messages WHERE session_id = ? ORDER BY created_at DESC, id DESC LIMIT ?",
            arrayOf(sessionId, capped.toString()),
        ).use { cursor ->
            while (cursor.moveToNext()) rows.add(cursor.toMessage())
        }
        rows.reverse()
        return rows
    }

    // --- jobs (turns) -------------------------------------------------------

    @Synchronized
    fun createJob(
        projectId: String,
        sessionId: String,
        inputHash: String,
        inputJson: JsonObject,
        model: String,
        promptVersion: String,
    ): AgentTurnRecord {
        val now = TimeUtil.nowIso()
        val id = EditingIds.turn()
        val values = ContentValues().apply {
            put("id", id)
            put("project_id", projectId)
            put("session_id", sessionId)
            put("status", "queued")
            put("stage", "director")
            putNull("draft_id")
            put("input_hash", inputHash)
            put("input_json", inputJson.toString())
            put("brief_json", "{}")
            putNull("plan_json")
            putNull("result_json")
            put("degraded", 0)
            putNull("error_code")
            putNull("error_message")
            put("attempts", 0)
            put("repair_count", 0)
            put("revision_count", 0)
            put("cancel_requested", 0)
            put("cost_usd", 0.0)
            put("tokens_in", 0)
            put("tokens_out", 0)
            put("model", model)
            put("prompt_version", promptVersion)
            put("started_at", now)
            putNull("finished_at")
            put("updated_at", now)
        }
        database.writableDatabase.insertOrThrow("director_jobs", null, values)
        return AgentTurnRecord(
            id = id, projectId = projectId, sessionId = sessionId, status = "queued", stage = "director",
            draftId = null, inputHash = inputHash, inputJson = inputJson.toString(), resultJson = null,
            errorCode = null, errorMessage = null, model = model, promptVersion = promptVersion,
            cancelRequested = false, startedAt = now, finishedAt = null, updatedAt = now,
        )
    }

    @Synchronized
    fun getJob(projectId: String, turnId: String): AgentTurnRecord? {
        database.readableDatabase.rawQuery(
            "SELECT id, project_id, session_id, status, stage, draft_id, input_hash, input_json, result_json, " +
                "error_code, error_message, model, prompt_version, cancel_requested, started_at, finished_at, updated_at " +
                "FROM director_jobs WHERE project_id = ? AND id = ?",
            arrayOf(projectId, turnId),
        ).use { cursor ->
            return if (cursor.moveToFirst()) cursor.toTurn() else null
        }
    }

    @Synchronized
    fun getJobById(turnId: String): AgentTurnRecord? {
        database.readableDatabase.rawQuery(
            "SELECT id, project_id, session_id, status, stage, draft_id, input_hash, input_json, result_json, " +
                "error_code, error_message, model, prompt_version, cancel_requested, started_at, finished_at, updated_at " +
                "FROM director_jobs WHERE id = ?",
            arrayOf(turnId),
        ).use { cursor ->
            return if (cursor.moveToFirst()) cursor.toTurn() else null
        }
    }

    @Synchronized
    fun findJobByInputHash(sessionId: String, inputHash: String): AgentTurnRecord? {
        database.readableDatabase.rawQuery(
            "SELECT id, project_id, session_id, status, stage, draft_id, input_hash, input_json, result_json, " +
                "error_code, error_message, model, prompt_version, cancel_requested, started_at, finished_at, updated_at " +
                "FROM director_jobs WHERE session_id = ? AND input_hash = ? ORDER BY updated_at DESC LIMIT 1",
            arrayOf(sessionId, inputHash),
        ).use { cursor ->
            return if (cursor.moveToFirst()) cursor.toTurn() else null
        }
    }

    @Synchronized
    fun findActiveJob(sessionId: String): AgentTurnRecord? {
        database.readableDatabase.rawQuery(
            "SELECT id, project_id, session_id, status, stage, draft_id, input_hash, input_json, result_json, " +
                "error_code, error_message, model, prompt_version, cancel_requested, started_at, finished_at, updated_at " +
                "FROM director_jobs WHERE session_id = ? AND status IN ('queued', 'running') ORDER BY updated_at DESC LIMIT 1",
            arrayOf(sessionId),
        ).use { cursor ->
            return if (cursor.moveToFirst()) cursor.toTurn() else null
        }
    }

    @Synchronized
    fun hasActiveJobForProject(projectId: String): Boolean {
        database.readableDatabase.rawQuery(
            "SELECT 1 FROM director_jobs WHERE project_id = ? AND status IN ('queued', 'running') LIMIT 1",
            arrayOf(projectId),
        ).use { cursor ->
            return cursor.moveToFirst()
        }
    }

    /** 只读查询项目当前活跃的导演/剪辑任务（供空间状态板复用，不新建任务系统）。 */
    @Synchronized
    fun findActiveJobForProject(projectId: String): AgentTurnRecord? {
        database.readableDatabase.rawQuery(
            "SELECT id, project_id, session_id, status, stage, draft_id, input_hash, input_json, result_json, " +
                "error_code, error_message, model, prompt_version, cancel_requested, started_at, finished_at, updated_at " +
                "FROM director_jobs WHERE project_id = ? AND status IN ('queued', 'running') " +
                "ORDER BY updated_at DESC LIMIT 1",
            arrayOf(projectId),
        ).use { cursor ->
            return if (cursor.moveToFirst()) cursor.toTurn() else null
        }
    }

    @Synchronized
    fun clearSessionDraftRef(projectId: String, draftId: String) {
        database.writableDatabase.execSQL(
            "UPDATE director_sessions SET active_draft_id = NULL, current_turn_id = NULL, updated_at = ? " +
                "WHERE project_id = ? AND active_draft_id = ?",
            arrayOf(TimeUtil.nowIso(), projectId, draftId),
        )
    }

    @Synchronized
    fun findJobByDraftId(projectId: String, draftId: String): AgentTurnRecord? {
        database.readableDatabase.rawQuery(
            "SELECT id, project_id, session_id, status, stage, draft_id, input_hash, input_json, result_json, " +
                "error_code, error_message, model, prompt_version, cancel_requested, started_at, finished_at, updated_at " +
                "FROM director_jobs WHERE project_id = ? AND draft_id = ? ORDER BY updated_at DESC LIMIT 1",
            arrayOf(projectId, draftId),
        ).use { cursor ->
            return if (cursor.moveToFirst()) cursor.toTurn() else null
        }
    }

    private fun updateJob(turnId: String, values: ContentValues) {
        values.put("updated_at", TimeUtil.nowIso())
        database.writableDatabase.update("director_jobs", values, "id = ?", arrayOf(turnId))
    }

    @Synchronized
    fun markJobRunning(turnId: String) {
        updateJob(turnId, ContentValues().apply {
            put("status", "running")
            put("started_at", TimeUtil.nowIso())
        })
    }

    @Synchronized
    fun updateJobProgress(turnId: String, stage: String, draftId: String? = null) {
        updateJob(turnId, ContentValues().apply {
            put("stage", stage)
            if (draftId != null) put("draft_id", draftId)
        })
    }

    @Synchronized
    fun incrementRepairCount(turnId: String) {
        database.writableDatabase.execSQL(
            "UPDATE director_jobs SET repair_count = repair_count + 1, updated_at = ? WHERE id = ?",
            arrayOf(TimeUtil.nowIso(), turnId),
        )
    }

    @Synchronized
    fun requestCancel(turnId: String) {
        updateJob(turnId, ContentValues().apply { put("cancel_requested", 1) })
    }

    @Synchronized
    fun isCancelRequested(turnId: String): Boolean {
        database.readableDatabase.rawQuery(
            "SELECT cancel_requested FROM director_jobs WHERE id = ?",
            arrayOf(turnId),
        ).use { cursor ->
            return cursor.moveToFirst() && cursor.getInt(0) != 0
        }
    }

    @Synchronized
    fun completeJob(turnId: String, stage: String, draftId: String?, result: JsonObject) {
        val now = TimeUtil.nowIso()
        updateJob(turnId, ContentValues().apply {
            put("status", "completed")
            put("stage", stage)
            if (draftId == null) putNull("draft_id") else put("draft_id", draftId)
            put("result_json", result.toString())
            putNull("error_code")
            putNull("error_message")
            put("finished_at", now)
        })
    }

    @Synchronized
    fun failJob(turnId: String, errorCode: String, errorMessage: String, stage: String? = null) {
        val now = TimeUtil.nowIso()
        updateJob(turnId, ContentValues().apply {
            put("status", "failed")
            if (stage != null) put("stage", stage)
            put("error_code", errorCode)
            put("error_message", errorMessage.take(2000))
            put("finished_at", now)
        })
    }

    @Synchronized
    fun cancelJob(turnId: String, stage: String? = null) {
        val now = TimeUtil.nowIso()
        updateJob(turnId, ContentValues().apply {
            put("status", "cancelled")
            if (stage != null) put("stage", stage)
            put("error_code", "CANCELLED")
            put("error_message", "已取消本次 AI 任务")
            put("finished_at", now)
        })
    }

    // --- events -------------------------------------------------------------

    @Synchronized
    fun appendEvent(
        jobId: String,
        event: String,
        fromState: String = "",
        toState: String = "",
        payload: JsonObject = JsonObject(emptyMap()),
    ): AgentEventRecord {
        val db = database.writableDatabase
        var seq = 1
        db.rawQuery("SELECT COALESCE(MAX(seq), 0) FROM director_events WHERE job_id = ?", arrayOf(jobId)).use { cursor ->
            if (cursor.moveToFirst()) seq = cursor.getInt(0) + 1
        }
        val now = TimeUtil.nowIso()
        val values = ContentValues().apply {
            put("job_id", jobId)
            put("seq", seq)
            put("from_state", fromState)
            put("to_state", toState)
            put("event", event.take(64))
            put("payload_json", payload.toString())
            put("at", now)
        }
        db.insertOrThrow("director_events", null, values)
        return AgentEventRecord(seq, jobId, event, fromState, toState, payload.toString(), now)
    }

    @Synchronized
    fun listEvents(jobId: String, sinceSeq: Int = 0, limit: Int = 500): List<AgentEventRecord> {
        val rows = ArrayList<AgentEventRecord>()
        database.readableDatabase.rawQuery(
            "SELECT seq, job_id, event, from_state, to_state, payload_json, at FROM director_events " +
                "WHERE job_id = ? AND seq > ? ORDER BY seq ASC LIMIT ?",
            arrayOf(jobId, sinceSeq.toString(), limit.coerceIn(1, 2000).toString()),
        ).use { cursor ->
            while (cursor.moveToNext()) {
                rows.add(
                    AgentEventRecord(
                        seq = cursor.getInt(0),
                        jobId = cursor.getString(1),
                        event = cursor.getString(2),
                        fromState = cursor.getString(3) ?: "",
                        toState = cursor.getString(4) ?: "",
                        payloadJson = cursor.getString(5) ?: "{}",
                        at = cursor.getString(6) ?: "",
                    ),
                )
            }
        }
        return rows
    }

    // --- artifacts ----------------------------------------------------------

    @Synchronized
    fun createArtifact(
        sessionId: String,
        projectId: String,
        kind: String,
        status: String,
        payload: JsonObject,
        humanSummary: String,
        baseEditingRevision: Int = 0,
        baseSequenceRevision: Int? = null,
    ): AgentArtifactRecord {
        val now = TimeUtil.nowIso()
        val id = EditingIds.artifact()
        val values = ContentValues().apply {
            put("id", id)
            put("session_id", sessionId)
            put("project_id", projectId)
            put("kind", kind)
            put("status", status)
            put("base_plan_revision", 0)
            put("base_editing_revision", baseEditingRevision)
            if (baseSequenceRevision == null) putNull("base_sequence_revision") else put("base_sequence_revision", baseSequenceRevision)
            put("payload_json", payload.toString())
            putNull("report_json")
            put("human_summary", humanSummary.take(512))
            put("created_at", now)
            put("updated_at", now)
            putNull("applied_at")
        }
        database.writableDatabase.insertOrThrow("director_artifacts", null, values)
        return AgentArtifactRecord(id, sessionId, projectId, kind, status, payload.toString(), null, humanSummary.take(512), now, now, null)
    }

    @Synchronized
    fun updateArtifact(
        artifactId: String,
        status: String? = null,
        payload: JsonObject? = null,
        report: JsonObject? = null,
        humanSummary: String? = null,
        applied: Boolean = false,
    ) {
        val now = TimeUtil.nowIso()
        val values = ContentValues().apply {
            if (status != null) put("status", status)
            if (payload != null) put("payload_json", payload.toString())
            if (report != null) put("report_json", report.toString())
            if (humanSummary != null) put("human_summary", humanSummary.take(512))
            if (applied) put("applied_at", now)
            put("updated_at", now)
        }
        database.writableDatabase.update("director_artifacts", values, "id = ?", arrayOf(artifactId))
    }

    @Synchronized
    fun getArtifact(projectId: String, artifactId: String): AgentArtifactRecord? {
        database.readableDatabase.rawQuery(
            "SELECT id, session_id, project_id, kind, status, payload_json, report_json, human_summary, created_at, updated_at, applied_at " +
                "FROM director_artifacts WHERE project_id = ? AND id = ?",
            arrayOf(projectId, artifactId),
        ).use { cursor ->
            return if (cursor.moveToFirst()) cursor.toArtifact() else null
        }
    }

    @Synchronized
    fun listSessionArtifacts(sessionId: String, limit: Int = 50): List<AgentArtifactRecord> {
        val rows = ArrayList<AgentArtifactRecord>()
        database.readableDatabase.rawQuery(
            "SELECT id, session_id, project_id, kind, status, payload_json, report_json, human_summary, created_at, updated_at, applied_at " +
                "FROM director_artifacts WHERE session_id = ? ORDER BY created_at DESC LIMIT ?",
            arrayOf(sessionId, limit.coerceIn(1, 200).toString()),
        ).use { cursor ->
            while (cursor.moveToNext()) rows.add(cursor.toArtifact())
        }
        return rows
    }

    // --- cursor mappers -----------------------------------------------------

    private fun Cursor.toSession(): AgentSessionRecord = AgentSessionRecord(
        id = getString(0),
        projectId = getString(1),
        status = getString(2),
        activeDraftId = if (isNull(3)) null else getString(3),
        currentTurnId = if (isNull(4)) null else getString(4),
        stateJson = getString(5) ?: "{}",
        createdAt = getString(6) ?: "",
        updatedAt = getString(7) ?: "",
    )

    private fun Cursor.toMessage(): AgentMessageRecord = AgentMessageRecord(
        id = getString(0),
        sessionId = getString(1),
        role = getString(2),
        text = getString(3) ?: "",
        structuredJson = getString(4) ?: "{}",
        artifactIdsJson = getString(5) ?: "[]",
        clientMessageId = if (isNull(6)) null else getString(6),
        createdAt = getString(7) ?: "",
    )

    private fun Cursor.toTurn(): AgentTurnRecord = AgentTurnRecord(
        id = getString(0),
        projectId = getString(1),
        sessionId = if (isNull(2)) null else getString(2),
        status = getString(3),
        stage = if (isNull(4)) null else getString(4),
        draftId = if (isNull(5)) null else getString(5),
        inputHash = getString(6) ?: "",
        inputJson = getString(7) ?: "{}",
        resultJson = if (isNull(8)) null else getString(8),
        errorCode = if (isNull(9)) null else getString(9),
        errorMessage = if (isNull(10)) null else getString(10),
        model = getString(11) ?: "",
        promptVersion = getString(12) ?: "",
        cancelRequested = getInt(13) != 0,
        startedAt = getString(14) ?: "",
        finishedAt = if (isNull(15)) null else getString(15),
        updatedAt = getString(16) ?: "",
    )

    private fun Cursor.toArtifact(): AgentArtifactRecord = AgentArtifactRecord(
        id = getString(0),
        sessionId = getString(1),
        projectId = getString(2),
        kind = getString(3),
        status = getString(4),
        payloadJson = getString(5) ?: "{}",
        reportJson = if (isNull(6)) null else getString(6),
        humanSummary = getString(7) ?: "",
        createdAt = getString(8) ?: "",
        updatedAt = getString(9) ?: "",
        appliedAt = if (isNull(10)) null else getString(10),
    )
}

/** JSON shapes matching PC Agent*Read DTOs (plus a few Android-friendly additions). */
object AgentRead {
    fun parseObject(raw: String?): JsonObject =
        raw?.let { runCatching { AnalysisJson.parseLooseObject(it) }.getOrNull() } ?: JsonObject(emptyMap())

    fun parseArray(raw: String?): JsonArray =
        raw?.let { runCatching { AnalysisJson.parseLooseArray(it) }.getOrNull() } ?: JsonArray(emptyList())

    fun session(record: AgentSessionRecord): JsonObject = buildJsonObject {
        put("session_id", record.id)
        put("project_id", record.projectId)
        put("status", record.status)
        put("active_draft_id", record.activeDraftId?.let { JsonPrimitive(it) } ?: kotlinx.serialization.json.JsonNull)
        put("current_turn_id", record.currentTurnId?.let { JsonPrimitive(it) } ?: kotlinx.serialization.json.JsonNull)
        put("state", parseObject(record.stateJson))
        put("created_at", record.createdAt)
        put("updated_at", record.updatedAt)
    }

    fun message(record: AgentMessageRecord): JsonObject = buildJsonObject {
        put("id", record.id)
        put("session_id", record.sessionId)
        put("role", record.role)
        put("text", record.text)
        put("structured", parseObject(record.structuredJson))
        put("artifact_ids", parseArray(record.artifactIdsJson))
        put("client_message_id", record.clientMessageId?.let { JsonPrimitive(it) } ?: kotlinx.serialization.json.JsonNull)
        put("created_at", record.createdAt)
    }

    fun job(record: AgentTurnRecord): JsonObject = buildJsonObject {
        put("turn_id", record.id)
        put("project_id", record.projectId)
        put("session_id", record.sessionId?.let { JsonPrimitive(it) } ?: kotlinx.serialization.json.JsonNull)
        put("status", record.status)
        put("stage", record.stage?.let { JsonPrimitive(it) } ?: kotlinx.serialization.json.JsonNull)
        put("draft_id", record.draftId?.let { JsonPrimitive(it) } ?: kotlinx.serialization.json.JsonNull)
        put("input", parseObject(record.inputJson))
        put("result", parseObject(record.resultJson))
        put("error_code", record.errorCode?.let { JsonPrimitive(it) } ?: kotlinx.serialization.json.JsonNull)
        put("error_message", record.errorMessage?.let { JsonPrimitive(it) } ?: kotlinx.serialization.json.JsonNull)
        put("model", record.model)
        put("prompt_version", record.promptVersion)
        put("cancel_requested", record.cancelRequested)
        put("started_at", record.startedAt)
        put("finished_at", record.finishedAt?.let { JsonPrimitive(it) } ?: kotlinx.serialization.json.JsonNull)
        put("updated_at", record.updatedAt)
    }

    fun event(record: AgentEventRecord): JsonObject = buildJsonObject {
        put("seq", record.seq)
        put("turn_id", record.jobId)
        put("event", record.event)
        put("from_state", record.fromState)
        put("to_state", record.toState)
        put("payload", parseObject(record.payloadJson))
        put("at", record.at)
    }

    fun artifact(record: AgentArtifactRecord): JsonObject = buildJsonObject {
        put("artifact_id", record.id)
        put("session_id", record.sessionId)
        put("project_id", record.projectId)
        put("kind", record.kind)
        put("status", record.status)
        put("payload", parseObject(record.payloadJson))
        put("report", parseObject(record.reportJson))
        put("human_summary", record.humanSummary)
        put("created_at", record.createdAt)
        put("updated_at", record.updatedAt)
        put("applied_at", record.appliedAt?.let { JsonPrimitive(it) } ?: kotlinx.serialization.json.JsonNull)
    }
}
