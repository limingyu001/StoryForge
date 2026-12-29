package com.storyforge.lite.editing

import com.storyforge.lite.BuildConfig
import com.storyforge.lite.analysis.AnalysisJson
import com.storyforge.lite.core.TimeUtil
import com.storyforge.lite.data.AnalysisRepository
import com.storyforge.lite.data.AnalysisRunRecord
import com.storyforge.lite.data.AppDatabase
import com.storyforge.lite.data.ProjectRepository
import com.storyforge.lite.data.StoryForgePaths
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import java.io.File

/**
 * File-backed EditingDocument store mirroring the PC project layout:
 *   projects/<project_id>/editing/project.json          - committed timeline (also readable by PC)
 *   projects/<project_id>/editing/drafts/<draft>.json   - active agent draft awaiting keep/discard
 *   projects/<project_id>/editing/revisions/rev_<n>.json - snapshot of the previous committed revision
 */
class EditingDocumentStore(
    private val paths: StoryForgePaths,
    private val database: AppDatabase,
    private val projects: ProjectRepository,
    private val analysisRepository: AnalysisRepository,
) {
    private val json = Json {
        ignoreUnknownKeys = true
        prettyPrint = true
        prettyPrintIndent = "  "
    }
    private val lock = Any()

    fun editingDir(projectId: String): File = File(paths.projectDir(projectId), "editing")

    fun projectDocFile(projectId: String): File = File(editingDir(projectId), "project.json")

    private fun draftsDir(projectId: String): File = File(File(paths.projectDir(projectId), "editing"), "drafts")

    private fun revisionsDir(projectId: String): File = File(File(paths.projectDir(projectId), "editing"), "revisions")

    fun assetSyncInfo(projectId: String, durationOverrides: Map<String, Int> = emptyMap()): List<AssetSyncInfo> {
        val media = projects.listMedia(projectId)
        val runsByMedia = analysisRepository.listLatestRuns(projectId).groupBy { it.mediaId }
        return media.map { item ->
            val run = runsByMedia[item.id].orEmpty().sortedByDescending { it.updatedAt }.firstOrNull()
            AssetSyncInfo(
                mediaId = item.id,
                fileName = item.fileName,
                fileType = item.fileType,
                fileSize = item.fileSize,
                relativePath = item.filePath,
                sha256 = item.contentSha256,
                durationMs = durationOverrides[item.id] ?: run?.durationMs,
                analysisStatus = analysisStatus(run),
                analysisRunId = run?.id,
            )
        }
    }

    private fun analysisStatus(run: AnalysisRunRecord?): String {
        if (run == null) return "missing"
        return when {
            run.engineStatus == "queued" -> "queued"
            run.engineStatus == "running" || run.indexStatus == "indexing" -> "running"
            run.engineStatus == "failed" || run.indexStatus == "failed" -> "failed"
            (run.engineStatus == "succeeded" || run.engineStatus == "partial") && run.indexStatus == "ready" -> "ready"
            run.engineStatus == "succeeded" || run.engineStatus == "partial" -> "failed"
            else -> "failed"
        }
    }

    private fun readFile(file: File): JsonObject? {
        if (!file.isFile) return null
        return try {
            val parsed = json.parseToJsonElement(file.readText(Charsets.UTF_8)) as? JsonObject ?: return null
            if (parsed.strVal("document_type") != EditingDocuments.DOCUMENT_TYPE) return null
            if (parsed.objVal("meta") == null || parsed.arrVal("sequences") == null) return null
            parsed
        } catch (_: Exception) {
            null
        }
    }

    private fun writeFile(file: File, doc: JsonObject) {
        file.parentFile?.mkdirs()
        val text = json.encodeToString(JsonObject.serializer(), doc)
        AnalysisJson.writeAtomically(file, text.toByteArray(Charsets.UTF_8))
    }

    /** Loads the committed document and keeps its assets/analysis state in sync with SQLite. */
    fun loadSynced(projectId: String): JsonObject? = synchronized(lock) {
        val project = projects.getProject(projectId) ?: return null
        val file = projectDocFile(projectId)
        val existing = readFile(file)
        val now = TimeUtil.nowIso()
        val synced = if (existing == null) {
            EditingDocuments.initialDocument(project, assetSyncInfo(projectId), now, BuildConfig.VERSION_NAME)
        } else {
            EditingDocuments.syncDocument(existing, project, assetSyncInfo(projectId), now, BuildConfig.VERSION_NAME)
        }
        if (existing == null || synced !== existing) writeFile(file, synced)
        synced
    }

    /** Writes the committed document (project.json) atomically without touching drafts/revisions. */
    fun saveCommitted(projectId: String, doc: JsonObject) = synchronized(lock) {
        writeFile(projectDocFile(projectId), doc)
    }

    /**
     * Atomically replaces project.json for a version/checkpoint restore, first snapshotting the
     * previous formal document into revisions/rev_<n>.json (same retention as keepDraft).
     */
    fun replaceCommittedWithBackup(projectId: String, doc: JsonObject) = synchronized(lock) {
        val mainFile = projectDocFile(projectId)
        if (mainFile.isFile) {
            val existing = readFile(mainFile)
            val fallback = maxOf(1, (doc.objVal("meta")?.intVal("revision") ?: 2) - 1)
            val oldRevision = existing?.objVal("meta")?.intVal("revision") ?: fallback
            val revDir = revisionsDir(projectId).apply { mkdirs() }
            runCatching { mainFile.copyTo(File(revDir, "rev_$oldRevision.json"), overwrite = true) }
            pruneRevisions(projectId)
        }
        writeFile(mainFile, doc)
    }

    /** Atomically replaces a draft document (restore target when a draft is active). */
    fun replaceDraft(projectId: String, draftId: String, doc: JsonObject, clearHistory: Boolean = true) = synchronized(lock) {
        val file = draftFile(projectId, draftId) ?: throw EditingException("EDITING_DRAFT_INVALID", "草稿编号非法")
        writeFile(file, doc)
        if (clearHistory) deleteHistory(projectId, draftId)
    }

    private fun draftFile(projectId: String, draftId: String): File? {
        if (!Regex("^drf_[a-f0-9]{12}$").matches(draftId)) return null
        return File(draftsDir(projectId), "$draftId.json")
    }

    fun createDraft(projectId: String, base: JsonObject): String = synchronized(lock) {
        val draftId = EditingIds.draft()
        writeFile(draftFile(projectId, draftId)!!, base)
        draftId
    }

    fun saveDraft(projectId: String, draftId: String, doc: JsonObject) = synchronized(lock) {
        val file = draftFile(projectId, draftId) ?: throw EditingException("EDITING_DRAFT_INVALID", "草稿编号非法")
        writeFile(file, doc)
    }

    fun loadDraft(projectId: String, draftId: String): JsonObject? = synchronized(lock) {
        draftFile(projectId, draftId)?.let { readFile(it) }
    }

    fun deleteDraft(projectId: String, draftId: String): Boolean = synchronized(lock) {
        val removed = draftFile(projectId, draftId)?.delete() ?: false
        historyFile(projectId, draftId)?.delete()
        removed
    }

    private fun historyFile(projectId: String, draftId: String): File? {
        val draft = draftFile(projectId, draftId) ?: return null
        return File(draft.parentFile, "$draftId.history.json")
    }

    /** Loads persisted manual undo/redo snapshots for a draft. */
    fun loadHistory(projectId: String, draftId: String): Pair<List<JsonObject>, List<JsonObject>> = synchronized(lock) {
        val file = historyFile(projectId, draftId) ?: return emptyList<JsonObject>() to emptyList<JsonObject>()
        if (!file.isFile) return emptyList<JsonObject>() to emptyList<JsonObject>()
        runCatching {
            val obj = json.parseToJsonElement(file.readText(Charsets.UTF_8)) as? JsonObject
                ?: return emptyList<JsonObject>() to emptyList<JsonObject>()
            val undo = (obj["undo"] as? JsonArray)?.mapNotNull { it as? JsonObject } ?: emptyList()
            val redo = (obj["redo"] as? JsonArray)?.mapNotNull { it as? JsonObject } ?: emptyList()
            undo to redo
        }.getOrElse { emptyList<JsonObject>() to emptyList<JsonObject>() }
    }

    fun saveHistory(projectId: String, draftId: String, undo: List<JsonObject>, redo: List<JsonObject>) = synchronized(lock) {
        val file = historyFile(projectId, draftId) ?: return
        val payload = JsonObject(
            mapOf(
                "undo" to JsonArray(undo),
                "redo" to JsonArray(redo),
            ),
        )
        file.parentFile?.mkdirs()
        val text = json.encodeToString(JsonObject.serializer(), payload)
        AnalysisJson.writeAtomically(file, text.toByteArray(Charsets.UTF_8))
    }

    fun deleteHistory(projectId: String, draftId: String) = synchronized(lock) {
        historyFile(projectId, draftId)?.delete()
    }

    /** Promotes a draft to the committed project.json, snapshotting the previous revision first. */
    fun keepDraft(projectId: String, draftId: String): JsonObject? = synchronized(lock) {
        val file = draftFile(projectId, draftId) ?: return null
        val draft = readFile(file) ?: return null
        val main = loadSynced(projectId) ?: return null
        val mainFile = projectDocFile(projectId)
        val mainMeta = main.objVal("meta") ?: JsonObject(emptyMap())
        val oldRevision = mainMeta.intVal("revision") ?: 1
        if (mainFile.isFile) {
            val revDir = revisionsDir(projectId).apply { mkdirs() }
            runCatching { mainFile.copyTo(File(revDir, "rev_$oldRevision.json"), overwrite = true) }
            pruneRevisions(projectId)
        }
        val now = TimeUtil.nowIso()
        val draftMeta = draft.objVal("meta") ?: JsonObject(emptyMap())
        val keptMeta = draftMeta.withKeys(
            mapOf(
                "revision" to kotlinx.serialization.json.JsonPrimitive(oldRevision + 1),
                "updated_at" to kotlinx.serialization.json.JsonPrimitive(now),
                "app_version" to kotlinx.serialization.json.JsonPrimitive(BuildConfig.VERSION_NAME),
            ),
        )
        val kept = draft.withKey("meta", keptMeta)
        writeFile(mainFile, kept)
        file.delete()
        historyFile(projectId, draftId)?.delete()
        kept
    }

    private fun pruneRevisions(projectId: String) {
        val dir = revisionsDir(projectId)
        val files = dir.listFiles { file -> file.isFile && Regex("^rev_\\d+\\.json$").matches(file.name) }?.toList() ?: return
        val sorted = files.sortedByDescending { file -> file.name.removePrefix("rev_").removeSuffix(".json").toIntOrNull() ?: 0 }
        sorted.drop(5).forEach { runCatching { it.delete() } }
    }

    /** Deletes draft files that are not referenced as the active draft of a session. */
    fun cleanupOrphanDrafts(projectId: String, activeDraftId: String?) {
        synchronized(lock) {
            val dir = draftsDir(projectId)
            val files = dir.listFiles { file ->
                file.isFile && (Regex("^drf_[a-f0-9]{12}\\.json$").matches(file.name) || Regex("^drf_[a-f0-9]{12}\\.history\\.json$").matches(file.name))
            } ?: return
            for (file in files) {
                val id = file.name.removeSuffix(".json").removeSuffix(".history")
                if (activeDraftId == null || id != activeDraftId) {
                    runCatching { file.delete() }
                }
            }
        }
    }

    /** Returns projection for the draft when draftId resolves, otherwise for the committed document. */
    fun projection(projectId: String, draftId: String?): Pair<JsonObject, Boolean>? {
        val main = loadSynced(projectId) ?: return null
        if (!draftId.isNullOrBlank()) {
            val draft = loadDraft(projectId, draftId)
            if (draft != null) return EditingDocuments.projection(draft, draftId, true) to true
        }
        return EditingDocuments.projection(main, null, false) to false
    }
}
