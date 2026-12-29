package com.storyforge.lite.editing

import android.media.MediaMetadataRetriever
import com.storyforge.lite.BuildConfig
import com.storyforge.lite.agent.AgentRepository
import com.storyforge.lite.analysis.AnalysisJson
import com.storyforge.lite.core.TimeUtil
import com.storyforge.lite.data.MediaRecord
import com.storyforge.lite.data.ProjectRecord
import com.storyforge.lite.data.ProjectRepository
import com.storyforge.lite.data.StoryForgePaths
import com.storyforge.lite.render.RenderAssets
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.io.File

class WorkbenchLockedException(message: String) : Exception(message)
class WorkbenchNotFoundException(message: String) : Exception(message)

/**
 * Single place for manual workbench edits: shares the EditingDocument 1.7 model, validation and
 * draft lifecycle with the P3 agent. Persists undo/redo snapshots beside the active draft and rejects
 * manual mutations while an agent turn for the project is queued/running.
 */
class EditingWorkbenchService(
    private val paths: StoryForgePaths,
    private val projects: ProjectRepository,
    private val docs: EditingDocumentStore,
    private val agents: AgentRepository,
    private val renderAssets: RenderAssets,
) {
    private val lock = Any()

    fun state(projectId: String, draftIdOverride: String? = null): JsonObject = synchronized(lock) {
        val project = projects.getProject(projectId) ?: throw WorkbenchNotFoundException("项目不存在")
        val (draftId, doc) = loadCurrent(projectId, draftIdOverride)
        val isDraft = draftId != null
        val projection = EditingDocuments.projection(doc, draftId, isDraft)
        val (undo, redo) = if (draftId != null) docs.loadHistory(projectId, draftId) else emptyList<JsonObject>() to emptyList<JsonObject>()
        val busy = runCatching { agents.hasActiveJobForProject(projectId) }.getOrDefault(false)
        val activeDraft = runCatching { activeDraftId(projectId) }.getOrNull()
        projection.withKeys(
            mapOf(
                "orientation" to JsonPrimitive(project.orientation),
                "agent_busy" to JsonPrimitive(busy),
                "locked" to JsonPrimitive(busy),
                "lock_reason" to (if (busy) JsonPrimitive("AI 导演/剪辑正在执行，手动编辑已锁定") else JsonNull),
                "can_undo" to JsonPrimitive(undo.isNotEmpty()),
                "can_redo" to JsonPrimitive(redo.isNotEmpty()),
                "undo_count" to JsonPrimitive(undo.size),
                "redo_count" to JsonPrimitive(redo.size),
                "active_draft_id" to (activeDraft?.let { JsonPrimitive(it) } ?: JsonNull),
                "builtin_bgm_asset_id" to JsonPrimitive(EditingDocuments.builtinBgmAssetId()),
                "filter_catalog" to FilterCatalog.catalogJson(),
                "text_style_presets" to TextStyleSupport.catalogJson(),
                "speed_curve_presets" to SpeedCurveSupport.presetCatalogJson(),
                "overlay_catalog" to overlayCatalogJson(),
                "transform_catalog" to TransformSupport.catalogJson(),
                "transition_catalog" to TransitionSupport.catalogJson(),
                "marker_colors" to markerColorsJson(),
                "storyboard_catalog" to StoryboardSupport.catalogJson(),
            ),
        )
    }

    // --- P17 versions / checkpoints / recent changes -----------------------------------------

    private fun snapshotStore(projectId: String): SnapshotStore = SnapshotStore(projectId, docs.editingDir(projectId))

    private fun changeLog(projectId: String): ChangeLog = ChangeLog(docs.editingDir(projectId))

    private data class SnapshotSource(val doc: JsonObject, val source: String, val draftId: String?)

    private fun resolveSnapshotSource(projectId: String, requested: String?): SnapshotSource {
        val mode = requested?.trim()?.lowercase().orEmpty().ifEmpty { "current" }
        if (mode !in setOf("current", "draft", "formal")) {
            throw EditingException("EDITING_OP_INVALID", "source 仅支持 current/draft/formal")
        }
        val activeDraft = activeDraftId(projectId)
        if (mode == "draft" || (mode == "current" && activeDraft != null)) {
            val draftId = activeDraft ?: throw EditingException("EDITING_OP_INVALID", "当前没有活动草稿，无法快照草稿")
            val draft = docs.loadDraft(projectId, draftId)
                ?: throw EditingException("EDITING_OP_INVALID", "当前没有活动草稿，无法快照草稿")
            return SnapshotSource(draft, VersionSupport.SOURCE_DRAFT, draftId)
        }
        val formal = docs.loadSynced(projectId) ?: throw WorkbenchNotFoundException("项目不存在")
        return SnapshotSource(formal, VersionSupport.SOURCE_FORMAL, null)
    }

    private fun requireStringOrNull(body: JsonObject, key: String): String? {
        if (!body.containsKey(key)) return null
        return when (val element = body[key]) {
            null, is JsonNull -> null
            is JsonPrimitive -> if (element.isString) element.content
                else throw EditingException("EDITING_OP_INVALID", "$key 必须为字符串")
            else -> throw EditingException("EDITING_OP_INVALID", "$key 必须为字符串")
        }
    }

    private fun checkExpectedIndexRevision(body: JsonObject, current: Int) {
        if (!body.containsKey("expected_index_revision") || body["expected_index_revision"] is JsonNull) return
        val raw = body["expected_index_revision"]
        val expected = (raw as? JsonPrimitive)?.takeIf { !it.isString }?.content?.toIntOrNull()
            ?: throw EditingException("EDITING_OP_INVALID", "expected_index_revision 必须为整数")
        if (expected < 1) throw EditingException("EDITING_OP_INVALID", "expected_index_revision 必须 ≥ 1")
        if (expected != current) {
            throw EditingException("EDITING_INDEX_CONFLICT", "版本列表已更新，请刷新后重试")
        }
    }

    fun listVersions(projectId: String): JsonArray = synchronized(lock) {
        projects.getProject(projectId) ?: throw WorkbenchNotFoundException("项目不存在")
        JsonArray(snapshotStore(projectId).listVersions())
    }

    fun createVersion(projectId: String, body: JsonObject): JsonObject = synchronized(lock) {
        projects.getProject(projectId) ?: throw WorkbenchNotFoundException("项目不存在")
        ensureEditable(projectId)
        val name = VersionSupport.normalizeName(requireStringOrNull(body, "name"))
        val description = VersionSupport.normalizeDescription(requireStringOrNull(body, "description"))
        val store = snapshotStore(projectId)
        checkExpectedIndexRevision(body, store.readIndex().revision)
        val source = resolveSnapshotSource(projectId, requireStringOrNull(body, "source"))
        val result = store.createVersion(
            doc = source.doc,
            name = name,
            description = description,
            source = source.source,
            sourceDraftId = source.draftId,
        )
        buildJsonObject {
            put("revision", source.doc.objVal("meta")?.intVal("revision") ?: 1)
            put("index_revision", result.indexRevision)
            put("version", result.entry)
        }
    }

    fun deleteVersion(projectId: String, versionId: String): JsonObject = synchronized(lock) {
        projects.getProject(projectId) ?: throw WorkbenchNotFoundException("项目不存在")
        ensureEditable(projectId)
        val store = snapshotStore(projectId)
        if (!VersionSupport.VERSION_ID_PATTERN.matches(versionId) || !store.delete(VersionSupport.KIND_VERSION, versionId)) {
            throw EditingException("EDITING_VERSION_NOT_FOUND", "版本不存在：$versionId")
        }
        buildJsonObject {
            put("index_revision", store.readIndex().revision)
            put("deleted", true)
        }
    }

    fun restoreVersion(projectId: String, versionId: String): JsonObject {
        if (!VersionSupport.VERSION_ID_PATTERN.matches(versionId)) {
            throw EditingException("EDITING_VERSION_NOT_FOUND", "版本不存在：$versionId")
        }
        return restoreEntry(projectId, VersionSupport.KIND_VERSION, versionId)
    }

    fun listCheckpoints(projectId: String): JsonArray = synchronized(lock) {
        projects.getProject(projectId) ?: throw WorkbenchNotFoundException("项目不存在")
        JsonArray(snapshotStore(projectId).listCheckpoints())
    }

    fun createCheckpoint(projectId: String, body: JsonObject): JsonObject = synchronized(lock) {
        projects.getProject(projectId) ?: throw WorkbenchNotFoundException("项目不存在")
        ensureEditable(projectId)
        val rawName = requireStringOrNull(body, "name")?.trim()?.takeIf { it.isNotEmpty() }
        val name = if (rawName == null) "检查点" else VersionSupport.normalizeName(rawName)
        val sessionId = VersionSupport.normalizeSessionId(requireStringOrNull(body, "session_id")) ?: "android"
        val store = snapshotStore(projectId)
        checkExpectedIndexRevision(body, store.readIndex().revision)
        val source = resolveSnapshotSource(projectId, requireStringOrNull(body, "source"))
        val result = store.createCheckpoint(
            doc = source.doc,
            name = name,
            sessionId = sessionId,
            createdBy = "user",
            source = source.source,
            sourceDraftId = source.draftId,
        )
        buildJsonObject {
            put("revision", source.doc.objVal("meta")?.intVal("revision") ?: 1)
            put("index_revision", result.indexRevision)
            put("checkpoint", result.entry)
        }
    }

    fun deleteCheckpoint(projectId: String, checkpointId: String): JsonObject = synchronized(lock) {
        projects.getProject(projectId) ?: throw WorkbenchNotFoundException("项目不存在")
        ensureEditable(projectId)
        val store = snapshotStore(projectId)
        if (!VersionSupport.CHECKPOINT_ID_PATTERN.matches(checkpointId) || !store.delete(VersionSupport.KIND_CHECKPOINT, checkpointId)) {
            throw EditingException("EDITING_CHECKPOINT_NOT_FOUND", "检查点不存在：$checkpointId")
        }
        buildJsonObject {
            put("index_revision", store.readIndex().revision)
            put("deleted", true)
        }
    }

    fun restoreCheckpoint(projectId: String, checkpointId: String): JsonObject {
        if (!VersionSupport.CHECKPOINT_ID_PATTERN.matches(checkpointId)) {
            throw EditingException("EDITING_CHECKPOINT_NOT_FOUND", "检查点不存在：$checkpointId")
        }
        return restoreEntry(projectId, VersionSupport.KIND_CHECKPOINT, checkpointId)
    }

    fun changes(projectId: String, sinceRevision: Int, limit: Int): JsonObject = synchronized(lock) {
        projects.getProject(projectId) ?: throw WorkbenchNotFoundException("项目不存在")
        val since = sinceRevision.coerceAtLeast(0)
        val clampedLimit = limit.coerceIn(1, 500)
        val (records, current) = changeLog(projectId).readSince(since, clampedLimit)
        buildJsonObject {
            put("since_revision", since)
            put("current_revision", current)
            put("changes", JsonArray(records))
        }
    }

    private fun restoreEntry(projectId: String, kind: String, entryId: String): JsonObject = synchronized(lock) {
        projects.getProject(projectId) ?: throw WorkbenchNotFoundException("项目不存在")
        ensureEditable(projectId)
        val store = snapshotStore(projectId)
        val (entry, _) = store.findEntry(kind, entryId)
        val kindLabel = if (kind == VersionSupport.KIND_VERSION) "版本" else "检查点"
        if (entry == null) {
            val code = if (kind == VersionSupport.KIND_VERSION) "EDITING_VERSION_NOT_FOUND" else "EDITING_CHECKPOINT_NOT_FOUND"
            throw EditingException(code, "${kindLabel}不存在：$entryId")
        }
        val snapshotDoc = try {
            store.loadSnapshot(entry)
        } catch (error: SnapshotCorruptException) {
            throw EditingException("EDITING_SNAPSHOT_CORRUPT", error.message ?: "快照损坏，无法恢复")
        }
        val activeDraft = activeDraftId(projectId)
        val target: String
        val draftId: String?
        val currentDoc: JsonObject
        if (activeDraft != null) {
            val draft = docs.loadDraft(projectId, activeDraft)
                ?: throw EditingException("EDITING_DRAFT_NOT_FOUND", "草稿不存在或已失效")
            target = VersionSupport.SOURCE_DRAFT
            draftId = activeDraft
            currentDoc = draft
        } else {
            target = VersionSupport.SOURCE_FORMAL
            draftId = null
            currentDoc = docs.loadSynced(projectId) ?: throw WorkbenchNotFoundException("项目不存在")
        }
        val now = TimeUtil.nowIso()
        val transactionId = EditingIds.transaction()
        val restored = VersionSupport.mergeRestored(currentDoc, snapshotDoc, now, actor = "system", transactionId = transactionId)
        if (restored.strVal("project_id") != projectId) {
            throw EditingException("EDITING_SNAPSHOT_CORRUPT", "快照 project_id 不一致")
        }
        val issues = EditingDocuments.validate(restored)
        if (issues.isNotEmpty()) {
            throw EditingException("EDITING_VALIDATION_FAILED", "恢复后的文档未通过校验：" + issues.take(3).joinToString("；"))
        }

        // Destructive restore safety: always snapshot the current working state first; abort if it fails.
        val backupName = "恢复前自动检查点 · " + VersionSupport.entryName(entry).take(80)
        val backup = try {
            store.createCheckpoint(
                doc = currentDoc,
                name = backupName,
                sessionId = "restore",
                createdBy = "system",
                source = target,
                sourceDraftId = draftId,
                reason = VersionSupport.REASON_PRE_RESTORE,
            )
        } catch (error: Exception) {
            throw EditingException(
                "EDITING_SNAPSHOT_WRITE_FAILED",
                "无法保存恢复前自动检查点，已取消恢复：" + (error.message ?: "未知错误"),
            )
        }

        try {
            if (target == VersionSupport.SOURCE_DRAFT) {
                docs.replaceDraft(projectId, draftId!!, restored, clearHistory = true)
            } else {
                docs.replaceCommittedWithBackup(projectId, restored)
                docs.cleanupOrphanDrafts(projectId, null)
            }
        } catch (error: Exception) {
            throw EditingException(
                "EDITING_SNAPSHOT_WRITE_FAILED",
                "写入恢复文档失败：" + (error.message ?: "未知错误"),
            )
        }

        val docRevision = restored.objVal("meta")?.intVal("revision") ?: 1
        val restoredFrom = buildJsonObject {
            put("type", kind)
            put("id", entryId)
            put("revision", entry.intVal("revision") ?: 1)
        }
        changeLog(projectId).append(
            actor = "user",
            op = "restore",
            summary = "恢复$kindLabel「${VersionSupport.entryName(entry)}」",
            scope = target,
            docRevision = docRevision,
            sequenceRevision = EditingDocuments.firstSequence(restored)?.intVal("revision"),
            draftId = draftId,
            transactionId = transactionId,
            at = now,
            extra = mapOf(
                "restored_from" to restoredFrom,
                "backup_checkpoint_id" to (backup.entry.strVal("id")?.let { JsonPrimitive(it) } ?: JsonNull),
            ),
        )

        buildJsonObject {
            put("revision", docRevision)
            put("restored_from", restoredFrom)
            put("warnings", JsonArray(emptyList()))
            put("target", target)
            put("draft_id", draftId?.let { JsonPrimitive(it) } ?: JsonNull)
            put("backup_checkpoint", backup.entry)
            put("index_revision", store.readIndex().revision)
        }
    }

    private fun recordManualChange(projectId: String, op: String, body: JsonObject, doc: JsonObject, draftId: String) {
        val sequence = EditingDocuments.firstSequence(doc)
        changeLog(projectId).append(
            actor = "user",
            op = op,
            summary = opSummary(op, body),
            scope = VersionSupport.SOURCE_DRAFT,
            docRevision = doc.objVal("meta")?.intVal("revision") ?: 1,
            sequenceRevision = sequence?.intVal("revision"),
            draftId = draftId,
        )
    }

    private fun opSummary(op: String, body: JsonObject): String {
        return when (op) {
            "undo" -> "撤销上一步"
            "redo" -> "重做操作"
            "split" -> "分割片段"
            "trim" -> "裁剪片段"
            "speed", "speed_curve" -> "调整变速"
            "audio" -> "调整音频"
            "filter_add" -> "添加滤镜"
            "filter_update" -> "修改滤镜"
            "filter_remove" -> "移除滤镜"
            "delete" -> if (body.strVal("mode") == "lift") "移除片段" else "波纹删除片段"
            "duplicate" -> "复制片段"
            "paste" -> "粘贴片段"
            "move", "move_item_to_track" -> "移动片段"
            "add_track" -> "新建轨道"
            "delete_track" -> "删除空轨道"
            "track_state" -> "切换轨道状态"
            "link_group" -> "建立联动组"
            "unlink_group" -> "解除联动组"
            "create_linked_audio" -> "创建联动音频"
            "create_storyboard" -> "新建故事板"
            "update_storyboard" -> "编辑故事板"
            "add_shot" -> "添加镜头"
            "update_shot" -> "编辑镜头"
            "delete_shot" -> "删除镜头"
            "approve_storyboard" -> "批准故事板"
            "bind_storyboard" -> "绑定故事板"
            "add_marker" -> "添加标记"
            "update_marker" -> "编辑标记"
            "remove_marker" -> "删除标记"
            "reorder" -> "调整主轨顺序"
            "update_text" -> "编辑文字"
            "add_text" -> "添加文字"
            "add_overlay" -> if (body["art_text"] is JsonObject) "添加艺术字" else "添加贴纸"
            "update_overlay" -> "修改贴纸/叠加"
            "transform" -> "调整变换"
            "add_audio" -> "插入音频"
            "add_media" -> "添加素材"
            "add_music" -> "添加音乐"
            else -> "编辑时间线（$op）"
        }
    }

    /** Throws WorkbenchLockedException while an agent turn is queued/running; 404 style otherwise. */
    fun ensureEditable(projectId: String) {
        synchronized(lock) {
            projects.getProject(projectId) ?: throw WorkbenchNotFoundException("项目不存在")
            if (runCatching { agents.hasActiveJobForProject(projectId) }.getOrDefault(false)) {
                throw WorkbenchLockedException("AI 导演/剪辑正在执行，手动编辑已锁定")
            }
        }
    }

    /**
     * Registers a generated audio asset (recording/TTS) into the active draft or the committed document
     * so it can be referenced by add_audio. Deliberately creates no history entry: the asset stays
     * available even when an earlier timeline operation is undone.
     */
    fun registerGeneratedAudioAsset(projectId: String, media: MediaRecord, durationMs: Int): JsonObject = synchronized(lock) {
        val project = projects.getProject(projectId) ?: throw WorkbenchNotFoundException("项目不存在")
        if (runCatching { agents.hasActiveJobForProject(projectId) }.getOrDefault(false)) {
            throw WorkbenchLockedException("AI 导演/剪辑正在执行，手动编辑已锁定")
        }
        val (draftId, currentDoc) = loadCurrent(projectId, null)
        val assets = docs.assetSyncInfo(projectId, mapOf(media.id to durationMs))
        val now = TimeUtil.nowIso()
        val synced = EditingDocuments.syncDocument(currentDoc, project, assets, now, BuildConfig.VERSION_NAME)
        if (synced !== currentDoc) {
            if (draftId != null) docs.saveDraft(projectId, draftId, synced) else docs.saveCommitted(projectId, synced)
        }
        findAssetInDoc(synced, EditingDocuments.assetIdForMedia(media.id))
            ?: throw EditingException("EDITING_ASSET_NOT_FOUND", "无法登记生成的音频素材")
    }

    // --- P18 asset library / project font imports -------------------------------------------

    private fun writeProjectBytes(projectId: String, relativePath: String, bytes: ByteArray): File {
        val target = paths.resolveProjectFile(projectId, relativePath)
            ?: throw EditingException("EDITING_PATH_INVALID", "项目内路径非法：$relativePath")
        target.parentFile?.mkdirs()
        AnalysisJson.writeAtomically(target, bytes)
        return target
    }

    private fun appendImportChange(projectId: String, op: String, summary: String, doc: JsonObject, draftId: String?) {
        val sequence = EditingDocuments.firstSequence(doc)
        changeLog(projectId).append(
            actor = "user",
            op = op,
            summary = summary,
            scope = if (draftId != null) VersionSupport.SOURCE_DRAFT else VersionSupport.SOURCE_FORMAL,
            docRevision = doc.objVal("meta")?.intVal("revision") ?: 1,
            sequenceRevision = sequence?.intVal("revision"),
            draftId = draftId,
        )
    }

    private fun saveImportedDoc(projectId: String, draftId: String?, doc: JsonObject) {
        if (draftId != null) docs.saveDraft(projectId, draftId, doc) else docs.saveCommitted(projectId, doc)
    }

    private fun fontJson(
        fontId: String,
        name: String,
        family: String,
        relativePath: String,
        format: String,
        sizeBytes: Long,
        sha256: String,
        license: String?,
        attribution: String?,
        library: JsonObject?,
        now: String,
    ): JsonObject = buildJsonObject {
        put("id", fontId)
        put("name", name.take(120))
        put("family", family.take(120))
        put("relative_path", relativePath)
        put("format", format)
        put("size_bytes", sizeBytes)
        put("sha256", sha256)
        put("license", license?.let { JsonPrimitive(it) } ?: JsonNull)
        put("attribution", attribution?.let { JsonPrimitive(it) } ?: JsonNull)
        put("library", library ?: JsonNull)
        put("created_at", now)
        put("updated_at", now)
    }

    private fun fontsOf(doc: JsonObject): List<JsonObject> =
        (doc["fonts"] as? JsonArray)?.mapNotNull { it as? JsonObject } ?: emptyList()

    fun existingLibraryImport(projectId: String, libraryAssetId: String): JsonObject? = synchronized(lock) {
        if (projectId.isBlank() || libraryAssetId.isBlank()) return null
        val project = projects.getProject(projectId) ?: return null
        val (_, doc) = loadCurrent(projectId, null)
        val existingFont = fontsOf(doc).firstOrNull {
            it.objVal("library")?.strVal("asset_id") == libraryAssetId
        }
        if (existingFont != null) {
            return buildJsonObject {
                put("kind", "font")
                put("library_asset_id", libraryAssetId)
                put("already_imported", true)
                put("font", existingFont)
            }
        }
        val existingAsset = (doc.objVal("assets")?.arrVal("items") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }
            .firstOrNull { it.objVal("source")?.objVal("library")?.strVal("asset_id") == libraryAssetId }
        if (existingAsset != null) {
            return buildJsonObject {
                put("kind", "asset")
                put("library_asset_id", libraryAssetId)
                put("already_imported", true)
                put("asset", existingAsset)
                put("warnings", JsonArray(emptyList()))
            }
        }
        return null
    }

    fun importLibraryFont(
        projectId: String,
        asset: JsonObject,
        bytes: ByteArray,
        family: String,
        format: String,
    ): JsonObject = synchronized(lock) {
        val project = projects.getProject(projectId) ?: throw WorkbenchNotFoundException("项目不存在")
        if (runCatching { agents.hasActiveJobForProject(projectId) }.getOrDefault(false)) {
            throw WorkbenchLockedException("AI 导演/剪辑正在执行，手动编辑已锁定")
        }
        val libraryId = asset.strVal("id") ?: throw EditingException("EDITING_LIBRARY_INVALID", "素材缺少 id")
        val existing = existingLibraryImport(projectId, libraryId)
        if (existing != null) return existing
        val inspection = FontSupport.inspect(bytes, "font.$format")
        if (inspection.error != null) throw EditingException("EDITING_LIBRARY_INVALID", inspection.error)
        val resolvedFormat = inspection.format ?: format.lowercase().trimStart('.')
        val (draftId, currentDoc) = loadCurrent(projectId, null)
        val now = TimeUtil.nowIso()
        val fontId = EditingIds.font()
        val fileName = LibrarySupport.safeFileName(asset.strVal("filename") ?: asset.strVal("name"), resolvedFormat)
        val relativePath = "assets/fonts/$fontId-$fileName"
        val target = writeProjectBytes(projectId, relativePath, bytes)
        val sha = FontSupport.sha256Hex(bytes)
        val extra = asset["extra"] as? JsonObject
        val font = fontJson(
            fontId = fontId,
            name = asset.strVal("name") ?: fileName,
            family = family.ifBlank { inspection.family ?: fileName.substringBeforeLast('.') },
            relativePath = relativePath,
            format = resolvedFormat,
            sizeBytes = bytes.size.toLong(),
            sha256 = sha,
            license = extra?.strVal("license") ?: asset.strVal("license"),
            attribution = extra?.strVal("attribution") ?: asset.strVal("attribution"),
            library = LibrarySupport.librarySource(asset, sha),
            now = now,
        )
        val updated = try {
            val fonts = fontsOf(currentDoc) + font
            val meta = currentDoc.objVal("meta") ?: JsonObject(emptyMap())
            val next = currentDoc.withKeys(
                mapOf(
                    "fonts" to JsonArray(fonts),
                    "meta" to meta.withText("updated_at", now),
                ),
            )
            val issues = EditingDocuments.validate(next)
            if (issues.isNotEmpty()) throw EditingException("EDITING_VALIDATION_FAILED", issues.joinToString("；").take(400))
            next
        } catch (error: Exception) {
            target.delete()
            throw error
        }
        try {
            saveImportedDoc(projectId, draftId, updated)
        } catch (error: Exception) {
            target.delete()
            throw error
        }
        appendImportChange(projectId, "import_library_font", "导入字体「${font.strVal("name") ?: ""}」", updated, draftId)
        return buildJsonObject {
            put("kind", "font")
            put("library_asset_id", libraryId)
            put("already_imported", false)
            put("font", font)
        }
    }

    fun importLocalFont(
        projectId: String,
        fileName: String,
        bytes: ByteArray,
        libraryAsset: JsonObject? = null,
        familyOverride: String? = null,
    ): JsonObject = synchronized(lock) {
        projects.getProject(projectId) ?: throw WorkbenchNotFoundException("项目不存在")
        if (runCatching { agents.hasActiveJobForProject(projectId) }.getOrDefault(false)) {
            throw WorkbenchLockedException("AI 导演/剪辑正在执行，手动编辑已锁定")
        }
        if (libraryAsset != null) {
            val libraryId = libraryAsset.strVal("id") ?: throw EditingException("EDITING_LIBRARY_INVALID", "素材缺少 id")
            existingLibraryImport(projectId, libraryId)?.let { return it }
        }
        val inspection = FontSupport.inspect(bytes, fileName)
        if (inspection.error != null) throw EditingException("EDITING_LIBRARY_INVALID", inspection.error)
        val format = inspection.format ?: throw EditingException("EDITING_LIBRARY_INVALID", "不是有效的 TTF/OTF 字体文件")
        val safeNameRaw = LibrarySupport.safeFileName(fileName, format)
        if (!safeNameRaw.lowercase().endsWith(".$format")) {
            throw EditingException("EDITING_LIBRARY_INVALID", "字体扩展名需为 .$format")
        }
        val displayName = (if (libraryAsset != null) libraryAsset.strVal("name") else null)
            ?: fileName.substringAfterLast('/').substringAfterLast('\\').substringBeforeLast('.').trim().ifEmpty { "字体" }
        val family = familyOverride?.takeIf { it.isNotBlank() }
            ?: (libraryAsset?.get("extra") as? JsonObject)?.strVal("family")
            ?: inspection.family
            ?: displayName
        val (draftId, currentDoc) = loadCurrent(projectId, null)
        val now = TimeUtil.nowIso()
        val fontId = EditingIds.font()
        val relativePath = "assets/fonts/$fontId-$safeNameRaw"
        val target = writeProjectBytes(projectId, relativePath, bytes)
        val sha = FontSupport.sha256Hex(bytes)
        val extra = libraryAsset?.get("extra") as? JsonObject
        val font = fontJson(
            fontId = fontId,
            name = displayName,
            family = family,
            relativePath = relativePath,
            format = format,
            sizeBytes = bytes.size.toLong(),
            sha256 = sha,
            license = extra?.strVal("license") ?: libraryAsset?.strVal("license"),
            attribution = extra?.strVal("attribution") ?: libraryAsset?.strVal("attribution"),
            library = libraryAsset?.let { LibrarySupport.librarySource(it, sha) },
            now = now,
        )
        val updated = try {
            val fonts = fontsOf(currentDoc) + font
            val meta = currentDoc.objVal("meta") ?: JsonObject(emptyMap())
            val next = currentDoc.withKeys(
                mapOf(
                    "fonts" to JsonArray(fonts),
                    "meta" to meta.withText("updated_at", now),
                ),
            )
            val issues = EditingDocuments.validate(next)
            if (issues.isNotEmpty()) throw EditingException("EDITING_VALIDATION_FAILED", issues.joinToString("；").take(400))
            next
        } catch (error: Exception) {
            target.delete()
            throw error
        }
        try {
            saveImportedDoc(projectId, draftId, updated)
        } catch (error: Exception) {
            target.delete()
            throw error
        }
        appendImportChange(projectId, "import_font", "导入字体「$displayName」", updated, draftId)
        return buildJsonObject {
            put("kind", "font")
            if (libraryAsset != null) put("library_asset_id", libraryAsset.strVal("id") ?: "")
            put("already_imported", false)
            put("font", font)
        }
    }

    fun resolveProjectFont(projectId: String, fontId: String): JsonObject? = synchronized(lock) {
        if (projects.getProject(projectId) == null) return null
        val (_, doc) = loadCurrent(projectId, null)
        fontsOf(doc).firstOrNull { it.strVal("id") == fontId }
    }

    fun importLibraryAsset(projectId: String, asset: JsonObject, bytes: ByteArray): JsonObject = synchronized(lock) {
        val project = projects.getProject(projectId) ?: throw WorkbenchNotFoundException("项目不存在")
        if (runCatching { agents.hasActiveJobForProject(projectId) }.getOrDefault(false)) {
            throw WorkbenchLockedException("AI 导演/剪辑正在执行，手动编辑已锁定")
        }
        val libraryId = asset.strVal("id") ?: throw EditingException("EDITING_LIBRARY_INVALID", "素材缺少 id")
        val existing = existingLibraryImport(projectId, libraryId)
        if (existing != null) return existing
        val type = asset.strVal("type") ?: throw EditingException("EDITING_LIBRARY_INVALID", "素材类型缺失")
        val validationError = LibrarySupport.validateImportBytes(asset, bytes)
        if (validationError != null) throw EditingException("EDITING_LIBRARY_INVALID", validationError)
        val format = LibrarySupport.formatOf(asset)
        val mediaType: String
        val folder: String
        when (type) {
            "bgm", "sfx" -> { mediaType = "audio"; folder = type }
            "overlays" -> { mediaType = "image"; folder = "image" }
            "art_text" -> { mediaType = "art_text"; folder = "art_text" }
            else -> throw EditingException("EDITING_LIBRARY_UNSUPPORTED", "该类型暂不支持导入：$type")
        }
        val (draftId, currentDoc) = loadCurrent(projectId, null)
        val now = TimeUtil.nowIso()
        val artMeta = if (type == "art_text") ArtTextSupport.extractMeta(bytes) else null
        val artTextJson = artMeta?.let { LibrarySupport.artTextMetaJson(it, fontsOf(currentDoc)) }
        val prefix = libraryId.replace(Regex("[^A-Za-z0-9_-]"), "_").take(48)
        val safeName = LibrarySupport.safeFileName(asset.strVal("filename") ?: asset.strVal("name"), format)
        val relativePath = "assets/library/$folder/$prefix-$safeName"
        val target = writeProjectBytes(projectId, relativePath, bytes)
        val sha = FontSupport.sha256Hex(bytes)
        val media = try {
            projects.addGeneratedMedia(
                project = project,
                fileName = asset.strVal("filename") ?: safeName,
                relativePath = relativePath,
                fileType = mediaType,
                fileSize = bytes.size.toLong(),
                sha256 = sha,
            )
        } catch (error: Exception) {
            target.delete()
            throw error
        }
        var durationMs = LibrarySupport.durationMsOf(asset)
        if (durationMs == null && mediaType == "audio") {
            durationMs = runCatching {
                val retriever = MediaMetadataRetriever()
                try {
                    retriever.setDataSource(target.path)
                    retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION)?.toIntOrNull()
                } finally {
                    runCatching { retriever.release() }
                }
            }.getOrNull()?.takeIf { it > 0 }
        }
        val assetId = EditingDocuments.assetIdForMedia(media.id)
        val entryName = (asset.strVal("name") ?: safeName).take(255)
        val updated = try {
            val overrides = if (durationMs != null) mapOf(media.id to durationMs) else emptyMap()
            val synced = EditingDocuments.syncDocument(
                currentDoc,
                project,
                docs.assetSyncInfo(projectId, overrides),
                now,
                BuildConfig.VERSION_NAME,
            )
            val assetLib = synced.objVal("assets") ?: throw EditingException("EDITING_ASSET_NOT_FOUND", "素材库缺失")
            val items = (assetLib.arrVal("items") ?: JsonArray(emptyList())).mapNotNull { it as? JsonObject }.toMutableList()
            val index = items.indexOfFirst { it.strVal("id") == assetId }
            if (index < 0) throw EditingException("EDITING_ASSET_NOT_FOUND", "无法登记库素材")
            val raw = items[index]
            val source = raw.objVal("source") ?: JsonObject(emptyMap())
            val probe = source.objVal("probe") ?: JsonObject(emptyMap())
            val analysis = raw.objVal("analysis") ?: JsonObject(emptyMap())
            val patchedProbe = probe.withKeys(
                mapOf(
                    "duration_ms" to (durationMs?.let { JsonPrimitive(it) } ?: probe["duration_ms"] ?: JsonNull),
                    "width" to (artMeta?.canvas?.width?.let { JsonPrimitive(it) } ?: probe["width"] ?: JsonNull),
                    "height" to (artMeta?.canvas?.height?.let { JsonPrimitive(it) } ?: probe["height"] ?: JsonNull),
                    "has_audio" to if (mediaType == "audio") JsonPrimitive(true) else (probe["has_audio"] ?: JsonNull),
                ),
            )
            val patchedSource = source.withKeys(
                mapOf(
                    "kind" to JsonPrimitive("library"),
                    "library" to LibrarySupport.librarySource(asset, sha),
                    "probe" to patchedProbe,
                ),
            )
            val patchedAnalysis = analysis.withKeys(
                mapOf(
                    "duration_ms" to (durationMs?.let { JsonPrimitive(it) } ?: analysis["duration_ms"] ?: JsonNull),
                    "status" to (analysis["status"] ?: JsonPrimitive("missing")),
                    "run_id" to (analysis["run_id"] ?: JsonNull),
                ),
            )
            run {
                var patched = raw.withKeys(
                    mapOf(
                        "name" to JsonPrimitive(entryName),
                        "type" to JsonPrimitive(mediaType),
                        "source" to patchedSource,
                        "analysis" to patchedAnalysis,
                        "tags" to (asset.arrVal("tags") ?: JsonArray(emptyList())),
                        "updated_at" to JsonPrimitive(now),
                    ),
                )
                if (artTextJson != null) patched = patched.withKey("text", artTextJson)
                items[index] = patched
                val meta = synced.objVal("meta") ?: JsonObject(emptyMap())
                synced.withKeys(
                    mapOf(
                        "assets" to assetLib.withKey("items", JsonArray(items)),
                        "meta" to meta.withText("updated_at", now),
                    ),
                )
            }
        } catch (error: Exception) {
            projects.deleteMedia(projectId, media.id)
            throw error
        }
        val issues = EditingDocuments.validate(updated)
        if (issues.isNotEmpty()) {
            projects.deleteMedia(projectId, media.id)
            throw EditingException("EDITING_VALIDATION_FAILED", issues.joinToString("；").take(400))
        }
        try {
            saveImportedDoc(projectId, draftId, updated)
        } catch (error: Exception) {
            projects.deleteMedia(projectId, media.id)
            throw error
        }
        val patchedAsset = (updated.objVal("assets")?.arrVal("items") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }.firstOrNull { it.strVal("id") == assetId } ?: JsonObject(emptyMap())
        appendImportChange(projectId, "import_library_asset", "导入素材「$entryName」", updated, draftId)
        return buildJsonObject {
            put("kind", "asset")
            put("library_asset_id", libraryId)
            put("already_imported", false)
            put("asset", patchedAsset)
            put("warnings", JsonArray(emptyList()))
        }
    }

    fun applyOp(projectId: String, draftIdOverride: String?, body: JsonObject): JsonObject = synchronized(lock) {
        val op = body.strVal("op")?.trim().orEmpty()
        if (op.isEmpty()) throw EditingException("EDITING_OP_INVALID", "缺少 op")
        val project = projects.getProject(projectId) ?: throw WorkbenchNotFoundException("项目不存在")
        if (runCatching { agents.hasActiveJobForProject(projectId) }.getOrDefault(false)) {
            throw WorkbenchLockedException("AI 导演/剪辑正在执行，手动编辑已锁定")
        }
        val (currentDraftId, baseDoc) = loadCurrent(projectId, draftIdOverride)
        if (op == "undo" || op == "redo") {
            val draftId = currentDraftId ?: throw EditingException(
                if (op == "undo") "EDITING_NOTHING_TO_UNDO" else "EDITING_NOTHING_TO_REDO",
                "没有可撤销或重做的操作",
            )
            val (undoList, redoList) = docs.loadHistory(projectId, draftId)
            val step = if (op == "undo") {
                EditHistory.undo(undoList, redoList, baseDoc)
            } else {
                EditHistory.redo(undoList, redoList, baseDoc)
            } ?: throw EditingException(
                if (op == "undo") "EDITING_NOTHING_TO_UNDO" else "EDITING_NOTHING_TO_REDO",
                if (op == "undo") "没有可撤销的操作" else "没有可重做的操作",
            )
            val timeline = WorkingTimeline(projectId, step.restored)
            timeline.touch()
            val issues = timeline.validate()
            if (issues.isNotEmpty()) throw EditingException("EDITING_VALIDATION_FAILED", issues.joinToString("；").take(400))
            docs.saveDraft(projectId, draftId, timeline.doc)
            docs.saveHistory(projectId, draftId, step.undo, step.redo)
            recordManualChange(projectId, op, body, timeline.doc, draftId)
            return state(projectId, draftId)
        }

        val working = WorkingTimeline(projectId, baseDoc)
        when (op) {
            "split" -> {
                val itemId = body.strVal("item_id") ?: throw EditingException("EDITING_OP_INVALID", "缺少 item_id")
                val atMs = body.intVal("at_ms") ?: throw EditingException("EDITING_OP_INVALID", "缺少 at_ms")
                working.splitItem(itemId, atMs)
            }
            "trim" -> {
                val itemId = body.strVal("item_id") ?: throw EditingException("EDITING_OP_INVALID", "缺少 item_id")
                fun strictInt(key: String): Int? {
                    if (!body.containsKey(key) || body[key] is JsonNull) return null
                    return body.intVal(key) ?: throw EditingException("EDITING_OP_INVALID", "$key 必须为整数")
                }
                val inMs = strictInt("in_ms")
                val outMs = strictInt("out_ms")
                val edge = body.strVal("edge")
                if (edge == null && inMs != null && outMs != null) {
                    working.trimClip(itemId = itemId, sourceInMs = inMs, edge = "left")
                    working.trimClip(itemId = itemId, sourceOutMs = outMs, edge = "right")
                } else {
                    working.trimClip(
                        itemId = itemId,
                        sourceInMs = inMs,
                        sourceOutMs = outMs,
                        edge = edge,
                        timelineDurationMs = strictInt("duration_ms"),
                    )
                }
            }
            "speed", "speed_curve" -> {
                val itemId = body.strVal("item_id") ?: throw EditingException("EDITING_OP_INVALID", "缺少 item_id")
                val speedElement = body["speed"]
                val speed: Double? = when (speedElement) {
                    null, is JsonNull -> null
                    is JsonPrimitive -> {
                        if (speedElement.isString) throw EditingException("EDITING_OP_INVALID", "speed 必须为数字")
                        speedElement.content.toDoubleOrNull()?.takeIf { it.isFinite() }
                            ?: throw EditingException("EDITING_OP_INVALID", "speed 必须为数字")
                    }
                    else -> throw EditingException("EDITING_OP_INVALID", "speed 必须为数字")
                }
                val hasCurve = body.containsKey("speed_curve")
                if (speed == null && !hasCurve) {
                    throw EditingException("EDITING_OP_INVALID", "缺少 speed 或 speed_curve")
                }
                working.setPlayback(itemId, speed, body["speed_curve"], hasCurve)
            }
            "audio" -> {
                val itemId = body.strVal("item_id") ?: throw EditingException("EDITING_OP_INVALID", "缺少 item_id")
                fun optionalInt(key: String): Int? {
                    if (!body.containsKey(key)) return null
                    return when (val element = body[key]) {
                        null, is JsonNull -> null
                        is JsonPrimitive -> {
                            if (element.isString) throw EditingException("EDITING_OP_INVALID", "$key 必须为整数")
                            element.content.toIntOrNull() ?: throw EditingException("EDITING_OP_INVALID", "$key 必须为整数")
                        }
                        else -> throw EditingException("EDITING_OP_INVALID", "$key 必须为整数")
                    }
                }
                fun optionalNumber(key: String): Double? {
                    if (!body.containsKey(key)) return null
                    return when (val element = body[key]) {
                        null, is JsonNull -> null
                        is JsonPrimitive -> {
                            if (element.isString) throw EditingException("EDITING_OP_INVALID", "$key 必须为数字")
                            element.content.toDoubleOrNull()?.takeIf { it.isFinite() }
                                ?: throw EditingException("EDITING_OP_INVALID", "$key 必须为数字")
                        }
                        else -> throw EditingException("EDITING_OP_INVALID", "$key 必须为数字")
                    }
                }
                val volume = optionalNumber("volume")
                val muted = when {
                    !body.containsKey("muted") -> null
                    body["muted"] is JsonNull -> null
                    else -> body.boolVal("muted") ?: throw EditingException("EDITING_OP_INVALID", "muted 必须为布尔值")
                }
                val hasEnvelope = body.containsKey("audio_envelope")
                val hasAudioGain = body.containsKey("audio_gain_db")
                working.setAudio(
                    itemId = itemId,
                    volume = volume,
                    muted = muted,
                    fadeInMs = optionalInt("fade_in_ms"),
                    fadeOutMs = optionalInt("fade_out_ms"),
                    envelope = body["audio_envelope"],
                    hasEnvelope = hasEnvelope,
                    audioGainDb = optionalNumber("audio_gain_db"),
                    hasAudioGain = hasAudioGain,
                )
            }
            "filter_add" -> {
                val itemId = body.strVal("item_id") ?: throw EditingException("EDITING_OP_INVALID", "缺少 item_id")
                val type = body.strVal("type") ?: throw EditingException("EDITING_OP_INVALID", "缺少 type")
                working.addFilter(itemId, type)
            }
            "filter_update" -> {
                val itemId = body.strVal("item_id") ?: throw EditingException("EDITING_OP_INVALID", "缺少 item_id")
                val effectId = body.strVal("effect_id") ?: throw EditingException("EDITING_OP_INVALID", "缺少 effect_id")
                val enabled = body.boolVal("enabled")
                val params = body.objVal("params")?.let { paramsObject ->
                    val values = LinkedHashMap<String, Double>()
                    for ((name, element) in paramsObject) {
                        val number = when (element) {
                            is JsonPrimitive -> if (!element.isString) element.content.toDoubleOrNull() else null
                            is JsonObject -> (element["value"] as? JsonPrimitive)
                                ?.takeIf { !it.isString }?.content?.toDoubleOrNull()
                            else -> null
                        } ?: throw EditingException("EDITING_OP_INVALID", "参数 $name 必须是数字")
                        values[name] = number
                    }
                    values
                }
                if (enabled == null && params == null) {
                    throw EditingException("EDITING_OP_INVALID", "缺少 enabled 或 params")
                }
                working.updateFilter(itemId, effectId, enabled, params)
            }
            "filter_remove" -> {
                val itemId = body.strVal("item_id") ?: throw EditingException("EDITING_OP_INVALID", "缺少 item_id")
                val effectId = body.strVal("effect_id") ?: throw EditingException("EDITING_OP_INVALID", "缺少 effect_id")
                working.removeFilter(itemId, effectId)
            }
            "add_transition", "update_transition", "remove_transition" -> {
                fun optionalString(key: String): String? {
                    if (!body.containsKey(key)) return null
                    val element = body[key]
                    if (element is JsonNull) return null
                    return (element as? JsonPrimitive)?.takeIf { it.isString }?.content
                        ?: throw EditingException("EDITING_OP_INVALID", "$key 必须为字符串")
                }
                fun optionalInt(key: String): Int? {
                    if (!body.containsKey(key)) return null
                    val element = body[key]
                    if (element is JsonNull) return null
                    return body.intVal(key) ?: throw EditingException("EDITING_OP_INVALID", "$key 必须为整数")
                }
                fun optionalParams(): JsonObject? {
                    if (!body.containsKey("params")) return null
                    val element = body["params"]
                    if (element is JsonNull) throw EditingException("EDITING_OP_INVALID", "params 必须为对象")
                    return element as? JsonObject
                        ?: throw EditingException("EDITING_OP_INVALID", "params 必须为对象")
                }
                if (op == "add_transition") {
                    val fromItemId = optionalString("from_item_id")
                        ?: throw EditingException("EDITING_OP_INVALID", "缺少 from_item_id")
                    val toItemId = optionalString("to_item_id")
                        ?: throw EditingException("EDITING_OP_INVALID", "缺少 to_item_id")
                    working.addTransition(
                        fromItemId = fromItemId,
                        toItemId = toItemId,
                        type = optionalString("type"),
                        durationMs = optionalInt("duration_ms"),
                        alignment = optionalString("alignment"),
                        params = optionalParams(),
                        trackId = optionalString("track_id"),
                    )
                } else if (op == "update_transition") {
                    val transitionId = optionalString("transition_id")
                        ?: throw EditingException("EDITING_OP_INVALID", "缺少 transition_id")
                    if (
                        !body.containsKey("type") &&
                        !body.containsKey("duration_ms") &&
                        !body.containsKey("alignment") &&
                        !body.containsKey("params")
                    ) {
                        throw EditingException("EDITING_OP_INVALID", "缺少要修改的转场字段")
                    }
                    working.updateTransition(
                        transitionId = transitionId,
                        type = optionalString("type"),
                        durationMs = optionalInt("duration_ms"),
                        alignment = optionalString("alignment"),
                        params = optionalParams(),
                    )
                } else {
                    val transitionId = optionalString("transition_id")
                        ?: throw EditingException("EDITING_OP_INVALID", "缺少 transition_id")
                    working.removeTransition(transitionId)
                }
            }
            "delete" -> {
                val itemId = body.strVal("item_id") ?: throw EditingException("EDITING_OP_INVALID", "缺少 item_id")
                val scopeRaw = body.strVal("ripple_scope")
                if (scopeRaw != null && scopeRaw !in setOf("track", "all", "all_tracks", "linked")) {
                    throw EditingException("EDITING_OP_INVALID", "ripple_scope 必须为 track、all 或 linked")
                }
                working.deleteItem(
                    itemId = itemId,
                    mode = body.strVal("mode") ?: "ripple",
                    rippleScope = scopeRaw ?: "track",
                )
            }
            "duplicate" -> {
                val itemId = body.strVal("item_id") ?: throw EditingException("EDITING_OP_INVALID", "缺少 item_id")
                val placement = body.strVal("placement") ?: "after"
                val trackId = body.strVal("track_id")
                val startMs = optionalIntField(body, "timeline_start_ms") ?: optionalIntField(body, "start_ms")
                working.duplicateItem(
                    itemId = itemId,
                    placement = placement,
                    targetTrackId = trackId,
                    timelineStartMs = startMs,
                )
            }
            "paste" -> {
                val sourceItemId = body.strVal("source_item_id") ?: body.strVal("item_id")
                    ?: throw EditingException("EDITING_OP_INVALID", "缺少 source_item_id")
                val placement = body.strVal("placement") ?: "at"
                val trackId = body.strVal("track_id")
                val startMs = optionalIntField(body, "timeline_start_ms") ?: optionalIntField(body, "start_ms")
                working.pasteItem(
                    sourceItemId = sourceItemId,
                    placement = placement,
                    targetTrackId = trackId,
                    timelineStartMs = startMs,
                )
            }
            "move", "move_item_to_track" -> {
                val itemId = body.strVal("item_id") ?: throw EditingException("EDITING_OP_INVALID", "缺少 item_id")
                val requestedTrackId = optionalStringField(body, "track_id")
                val hasStart = body.containsKey("timeline_start_ms") || body.containsKey("start_ms")
                if (requestedTrackId == null && !hasStart) {
                    throw EditingException("EDITING_OP_INVALID", "缺少 track_id 或 timeline_start_ms")
                }
                val startMs = optionalIntField(body, "timeline_start_ms") ?: optionalIntField(body, "start_ms")
                val current = working.findItem(itemId)
                    ?: throw EditingException("EDITING_ITEM_NOT_FOUND", "条目不存在：$itemId")
                val targetTrackId = requestedTrackId ?: current.strVal("track_id")
                    ?: throw EditingException("EDITING_OP_INVALID", "无法确定目标轨道")
                working.moveItemToTrack(itemId, targetTrackId, startMs)
            }
            "add_track" -> {
                val type = body.strVal("type") ?: throw EditingException("EDITING_OP_INVALID", "缺少 type")
                val name = optionalStringField(body, "name")
                val index = optionalIntField(body, "index")
                working.addTrack(type, name, index)
            }
            "delete_track" -> {
                val trackId = body.strVal("track_id") ?: throw EditingException("EDITING_OP_INVALID", "缺少 track_id")
                working.deleteTrack(trackId)
            }
            "link_group" -> {
                val array = body.arrVal("item_ids")
                    ?: throw EditingException("EDITING_OP_INVALID", "缺少 item_ids")
                val ids = array.map { element ->
                    (element as? JsonPrimitive)?.takeIf { it.isString }?.content
                        ?: throw EditingException("EDITING_OP_INVALID", "item_ids 必须是字符串数组")
                }
                if (ids.size != 2) throw EditingException("EDITING_OP_INVALID", "联动组必须恰好包含两个片段")
                working.linkGroup(ids)
            }
            "unlink_group" -> {
                val groupId = body.strVal("group_id") ?: body.strVal("linked_group_id")
                    ?: throw EditingException("EDITING_OP_INVALID", "缺少 group_id")
                working.unlinkGroup(groupId)
            }
            "create_linked_audio" -> {
                val itemId = body.strVal("item_id") ?: throw EditingException("EDITING_OP_INVALID", "缺少 item_id")
                working.createLinkedAudio(itemId, optionalStringField(body, "track_id"))
            }
            "create_storyboard" -> {
                val allowed = listOf("name", "brief", "platform", "mode", "target_duration_ms", "duration_range_ms", "constraints", "beats")
                val payload = buildJsonObject { for (key in allowed) if (body.containsKey(key)) put(key, body[key]!!) }
                working.createStoryboard(payload)
            }
            "update_storyboard" -> {
                val storyboardId = body.strVal("storyboard_id")
                    ?: throw EditingException("EDITING_OP_INVALID", "缺少 storyboard_id")
                val allowed = listOf("name", "brief", "platform", "mode", "target_duration_ms", "duration_range_ms", "constraints", "beats")
                val payload = buildJsonObject { for (key in allowed) if (body.containsKey(key)) put(key, body[key]!!) }
                if (payload.isEmpty()) throw EditingException("EDITING_OP_INVALID", "缺少要修改的故事板字段")
                working.updateStoryboard(storyboardId, payload)
            }
            "add_shot" -> {
                val storyboardId = body.strVal("storyboard_id")
                    ?: throw EditingException("EDITING_OP_INVALID", "缺少 storyboard_id")
                val allowed = listOf("intent", "duration_target_ms", "duration_range_ms", "must_include", "must_avoid", "candidate_refs", "status", "notes")
                val payload = buildJsonObject { for (key in allowed) if (body.containsKey(key)) put(key, body[key]!!) }
                working.addShot(storyboardId, payload)
            }
            "update_shot" -> {
                val storyboardId = body.strVal("storyboard_id")
                    ?: throw EditingException("EDITING_OP_INVALID", "缺少 storyboard_id")
                val shotId = body.strVal("shot_id")
                    ?: throw EditingException("EDITING_OP_INVALID", "缺少 shot_id")
                val allowed = listOf("intent", "duration_target_ms", "duration_range_ms", "must_include", "must_avoid", "candidate_refs", "status", "notes")
                val payload = buildJsonObject { for (key in allowed) if (body.containsKey(key)) put(key, body[key]!!) }
                if (payload.isEmpty()) throw EditingException("EDITING_OP_INVALID", "缺少要修改的镜头字段")
                working.updateShot(storyboardId, shotId, payload)
            }
            "delete_shot" -> {
                val storyboardId = body.strVal("storyboard_id")
                    ?: throw EditingException("EDITING_OP_INVALID", "缺少 storyboard_id")
                val shotId = body.strVal("shot_id")
                    ?: throw EditingException("EDITING_OP_INVALID", "缺少 shot_id")
                working.deleteShot(storyboardId, shotId)
            }
            "approve_storyboard" -> {
                val storyboardId = body.strVal("storyboard_id")
                    ?: throw EditingException("EDITING_OP_INVALID", "缺少 storyboard_id")
                working.approveStoryboard(storyboardId)
            }
            "bind_storyboard" -> {
                val storyboardId = body.strVal("storyboard_id")
                    ?: throw EditingException("EDITING_OP_INVALID", "缺少 storyboard_id")
                val revision = if (body.containsKey("storyboard_revision")) {
                    optionalIntField(body, "storyboard_revision")
                        ?: throw EditingException("EDITING_OP_INVALID", "storyboard_revision 必须为整数")
                } else null
                working.bindStoryboard(storyboardId, revision)
            }
            "track_state" -> {
                val trackId = body.strVal("track_id") ?: throw EditingException("EDITING_OP_INVALID", "缺少 track_id")
                val patch = buildJsonObject {
                    for (key in listOf("locked", "muted", "solo", "hidden")) {
                        if (!body.containsKey(key)) continue
                        val value = optionalBoolField(body, key)
                            ?: throw EditingException("EDITING_OP_INVALID", "$key 必须为布尔值")
                        put(key, value)
                    }
                }
                if (patch.isEmpty()) throw EditingException("EDITING_OP_INVALID", "缺少轨道状态字段")
                working.setTrackState(trackId, patch)
            }
            "add_marker" -> {
                val timeMs = optionalIntField(body, "time_ms")
                    ?: throw EditingException("EDITING_OP_INVALID", "缺少 time_ms")
                working.addMarker(
                    timeMs = timeMs,
                    name = optionalStringField(body, "name"),
                    color = optionalStringField(body, "color"),
                    note = optionalStringField(body, "note"),
                    itemId = optionalStringField(body, "item_id"),
                )
            }
            "update_marker" -> {
                val markerId = body.strVal("marker_id") ?: throw EditingException("EDITING_OP_INVALID", "缺少 marker_id")
                val payload = buildJsonObject {
                    if (body.containsKey("name")) {
                        put("name", optionalStringField(body, "name")
                            ?: throw EditingException("EDITING_OP_INVALID", "name 必须为字符串"))
                    }
                    if (body.containsKey("color")) {
                        put("color", optionalStringField(body, "color")
                            ?: throw EditingException("EDITING_OP_INVALID", "color 必须为字符串"))
                    }
                    if (body.containsKey("time_ms")) {
                        put("time_ms", optionalIntField(body, "time_ms")
                            ?: throw EditingException("EDITING_OP_INVALID", "time_ms 必须为整数"))
                    }
                    if (body.containsKey("note")) {
                        when (val element = body["note"]) {
                            null, is JsonNull -> put("note", JsonNull)
                            is JsonPrimitive -> if (element.isString) put("note", element.content)
                                else throw EditingException("EDITING_OP_INVALID", "note 必须为字符串或 null")
                            else -> throw EditingException("EDITING_OP_INVALID", "note 必须为字符串或 null")
                        }
                    }
                    if (body.containsKey("item_id")) {
                        when (val element = body["item_id"]) {
                            null, is JsonNull -> put("item_id", JsonNull)
                            is JsonPrimitive -> if (element.isString) put("item_id", element.content)
                                else throw EditingException("EDITING_OP_INVALID", "item_id 必须为字符串或 null")
                            else -> throw EditingException("EDITING_OP_INVALID", "item_id 必须为字符串或 null")
                        }
                    }
                }
                if (payload.isEmpty()) throw EditingException("EDITING_OP_INVALID", "缺少要修改的标记字段")
                working.updateMarker(markerId, payload)
            }
            "remove_marker" -> {
                val markerId = body.strVal("marker_id") ?: throw EditingException("EDITING_OP_INVALID", "缺少 marker_id")
                working.removeMarker(markerId)
            }
            "reorder" -> {
                val ids = (body.arrVal("ordered_ids") ?: throw EditingException("EDITING_OP_INVALID", "缺少 ordered_ids"))
                    .mapNotNull { (it as? JsonPrimitive)?.takeIf { p -> p.isString }?.content }
                working.reorderMainTrack(ids)
            }
            "update_text" -> {
                val itemId = body.strVal("item_id") ?: throw EditingException("EDITING_OP_INVALID", "缺少 item_id")
                val payload = buildJsonObject {
                    body.strVal("content")?.let { put("content", it) }
                    body.strVal("role")?.let { put("role", it) }
                    body.strVal("style_id")?.let { put("style_id", it) }
                    body.intVal("start_ms")?.let { put("timeline_start_ms", it) }
                    body.intVal("timeline_start_ms")?.let { put("timeline_start_ms", it) }
                    body.intVal("duration_ms")?.let { put("duration_ms", it) }
                    // Forward raw JSON so deep style merge and validation see the real payload.
                    body["text_style"]?.let { put("text_style", it) }
                    body["style"]?.let { put("style", it) }
                    body["position"]?.let { put("position", it) }
                    body["transform"]?.let { put("transform", it) }
                }
                working.updateItem(itemId, payload, "user")
            }
            "add_text" -> {
                val payload = buildJsonObject {
                    body.strVal("content")?.let { put("content", it) }
                    body.intVal("start_ms")?.let { put("timeline_start_ms", it) }
                    body.intVal("timeline_start_ms")?.let { put("timeline_start_ms", it) }
                    body.intVal("duration_ms")?.let { put("duration_ms", it) }
                    body.strVal("role")?.let { put("role", it) }
                    body.strVal("track_id")?.let { put("track_id", it) }
                    body.objVal("position")?.let { put("position", it) }
                    body.objVal("text_style")?.let { put("text_style", it) }
                }
                working.addText(payload, createdBy = "user")
            }
            "add_overlay" -> {
                val artTextElement = body["art_text"]
                val artText: JsonObject? = when (artTextElement) {
                    null, is JsonNull -> null
                    is JsonObject -> artTextElement
                    else -> throw EditingException("EDITING_OP_INVALID", "art_text 必须为对象")
                }
                val rawAssetId = body.strVal("asset_id")
                if (artText == null && rawAssetId == null) {
                    throw EditingException("EDITING_OP_INVALID", "缺少 asset_id 或 art_text")
                }
                if (artText != null && rawAssetId != null) {
                    throw EditingException("EDITING_OP_INVALID", "叠加只能提供 asset_id 或 art_text 之一")
                }
                fun optionalInt(key: String): Int? {
                    if (!body.containsKey(key)) return null
                    return when (val element = body[key]) {
                        null, is JsonNull -> null
                        is JsonPrimitive -> {
                            if (element.isString) throw EditingException("EDITING_OP_INVALID", "$key 必须为整数")
                            element.content.toIntOrNull()
                                ?: throw EditingException("EDITING_OP_INVALID", "$key 必须为整数")
                        }
                        else -> throw EditingException("EDITING_OP_INVALID", "$key 必须为整数")
                    }
                }
                fun optionalString(key: String): String? {
                    if (!body.containsKey(key)) return null
                    return when (val element = body[key]) {
                        null, is JsonNull -> null
                        is JsonPrimitive -> {
                            if (!element.isString) throw EditingException("EDITING_OP_INVALID", "$key 必须为字符串")
                            element.content
                        }
                        else -> throw EditingException("EDITING_OP_INVALID", "$key 必须为字符串")
                    }
                }
                val transform: JsonObject? = when (val element = body["transform"]) {
                    null, is JsonNull -> null
                    is JsonObject -> element
                    else -> throw EditingException("EDITING_OP_INVALID", "transform 必须为对象")
                }
                working.addOverlay(
                    assetId = rawAssetId,
                    timelineStartMs = optionalInt("start_ms") ?: optionalInt("timeline_start_ms"),
                    durationMs = optionalInt("duration_ms"),
                    trackId = optionalString("track_id"),
                    fit = optionalString("fit"),
                    blendMode = optionalString("blend_mode"),
                    transform = transform,
                    name = optionalString("name"),
                    createdBy = "user",
                    artText = artText,
                )
            }
            "update_overlay" -> {
                val itemId = body.strVal("item_id")
                    ?: throw EditingException("EDITING_OP_INVALID", "缺少 item_id")
                fun optionalInt(key: String): Int? {
                    if (!body.containsKey(key)) return null
                    return when (val element = body[key]) {
                        null, is JsonNull -> null
                        is JsonPrimitive -> {
                            if (element.isString) throw EditingException("EDITING_OP_INVALID", "$key 必须为整数")
                            element.content.toIntOrNull()
                                ?: throw EditingException("EDITING_OP_INVALID", "$key 必须为整数")
                        }
                        else -> throw EditingException("EDITING_OP_INVALID", "$key 必须为整数")
                    }
                }
                fun optionalString(key: String): String? {
                    if (!body.containsKey(key)) return null
                    return when (val element = body[key]) {
                        null, is JsonNull -> null
                        is JsonPrimitive -> {
                            if (!element.isString) throw EditingException("EDITING_OP_INVALID", "$key 必须为字符串")
                            element.content
                        }
                        else -> throw EditingException("EDITING_OP_INVALID", "$key 必须为字符串")
                    }
                }
                val payload = buildJsonObject {
                    optionalInt("start_ms")?.let { put("timeline_start_ms", it) }
                    optionalInt("timeline_start_ms")?.let { put("timeline_start_ms", it) }
                    optionalInt("duration_ms")?.let { put("duration_ms", it) }
                    optionalInt("end_ms")?.let { put("end_ms", it) }
                    optionalString("fit")?.let { put("fit", it) }
                    optionalString("blend_mode")?.let { put("blend_mode", it) }
                    optionalString("name")?.let { put("name", it) }
                    if (body.containsKey("art_text")) put("art_text", body["art_text"] ?: JsonNull)
                    if (body.containsKey("transform")) {
                        when (val element = body["transform"]) {
                            null, is JsonNull -> put("transform", JsonNull)
                            is JsonObject -> put("transform", element)
                            else -> throw EditingException("EDITING_OP_INVALID", "transform 必须为对象或 null")
                        }
                    }
                    if (body.containsKey("enabled")) {
                        when (val element = body["enabled"]) {
                            null, is JsonNull -> Unit
                            is JsonPrimitive -> {
                                val value = element.takeIf { !it.isString }?.content?.toBooleanStrictOrNull()
                                    ?: throw EditingException("EDITING_OP_INVALID", "enabled 必须为布尔值")
                                put("enabled", value)
                            }
                            else -> throw EditingException("EDITING_OP_INVALID", "enabled 必须为布尔值")
                        }
                    }
                }
                working.updateItem(itemId, payload, "user")
            }
            "transform" -> {
                val itemId = body.strVal("item_id")
                    ?: throw EditingException("EDITING_OP_INVALID", "缺少 item_id")
                if (!body.containsKey("transform")) {
                    throw EditingException("EDITING_OP_INVALID", "缺少 transform")
                }
                val payload = buildJsonObject {
                    when (val element = body["transform"]) {
                        null, is JsonNull -> put("transform", JsonNull)
                        is JsonObject -> put("transform", element)
                        else -> throw EditingException("EDITING_OP_INVALID", "transform 必须为对象或 null")
                    }
                }
                working.updateItem(itemId, payload, "user")
            }
            "add_audio" -> {
                val assetId = body.strVal("asset_id") ?: throw EditingException("EDITING_OP_INVALID", "缺少 asset_id")
                val startMs = optionalIntField(body, "start_ms") ?: optionalIntField(body, "timeline_start_ms") ?: 0
                val durationMs = optionalIntField(body, "duration_ms")
                working.addAudioToFreeTrack(
                    assetId = assetId,
                    timelineStartMs = startMs,
                    durationMs = durationMs,
                    createdBy = "user",
                )
            }
            "add_media" -> {
                val assetId = body.strVal("asset_id") ?: throw EditingException("EDITING_OP_INVALID", "缺少 asset_id")
                val asset = findAssetInDoc(baseDoc, assetId)
                val assetType = asset?.strVal("type") ?: "video"
                val knownDuration = asset?.objVal("source")?.objVal("probe")?.intVal("duration_ms")
                    ?: asset?.objVal("analysis")?.intVal("duration_ms")
                val explicitDuration = body.intVal("duration_ms")
                val explicitOut = body.intVal("out_ms")
                val explicitIn = body.intVal("in_ms")
                val defaultOut = when {
                    explicitOut != null || explicitDuration != null || explicitIn != null -> null
                    assetType == "image" -> null
                    else -> knownDuration
                }
                val defaultDuration = when {
                    explicitOut != null || explicitDuration != null -> explicitDuration
                    explicitIn != null -> null
                    assetType == "image" -> 5000
                    else -> null
                }
                working.addClip(
                    assetId = assetId,
                    sourceInMs = explicitIn,
                    sourceOutMs = explicitOut ?: defaultOut,
                    durationMs = defaultDuration,
                    trackId = body.strVal("track_id"),
                    timelineStartMs = body.intVal("start_ms") ?: body.intVal("timeline_start_ms"),
                    createdBy = "user",
                )
            }
            "add_music" -> {
                val kind = body.strVal("kind") ?: "builtin_bgm"
                val asset = if (kind == "builtin_bgm") {
                    val builtin = materializeBuiltinBgmAsset(project)
                    working.ensureAsset(builtin)
                    builtin
                } else {
                    val assetId = body.strVal("asset_id") ?: throw EditingException("EDITING_OP_INVALID", "缺少 asset_id")
                    val existing = findAssetInDoc(baseDoc, assetId)
                        ?: throw EditingException("EDITING_ASSET_NOT_FOUND", "音乐素材不存在：$assetId")
                    existing
                }
                val assetId = asset.strVal("id") ?: throw EditingException("EDITING_ASSET_NOT_FOUND", "素材不存在")
                val assetDuration = asset.objVal("source")?.objVal("probe")?.intVal("duration_ms")
                    ?: asset.objVal("analysis")?.intVal("duration_ms")
                    ?: EditingDocuments.BUILTIN_BGM_DURATION_MS
                val startMs = body.intVal("start_ms") ?: body.intVal("timeline_start_ms") ?: 0
                val timelineMs = EditingDocuments.sequenceDurationMs(baseDoc)
                val remain = timelineMs - startMs
                val defaultDuration = if (remain >= 500) minOf(assetDuration, remain) else assetDuration
                val duration = (body.intVal("duration_ms") ?: defaultDuration).coerceIn(1, maxOf(1, assetDuration))
                val created = working.addClip(
                    assetId = assetId,
                    sourceInMs = 0,
                    sourceOutMs = duration,
                    timelineStartMs = startMs,
                    createdBy = "user",
                )
                val volume = body.doubleVal("volume")
                val muted = body.boolVal("muted")
                if (volume != null || muted != null) {
                    val newId = created.strVal("id") ?: ""
                    working.setAudio(newId, volume, muted)
                }
            }
            else -> throw EditingException("EDITING_OP_UNSUPPORTED", "不支持的操作：$op")
        }
        val issues = working.validate()
        if (issues.isNotEmpty()) throw EditingException("EDITING_VALIDATION_FAILED", issues.joinToString("；").take(400))

        val savedDraftId: String
        val undoBefore = docs.loadHistory(projectId, currentDraftId ?: "")
        if (currentDraftId == null) {
            savedDraftId = docs.createDraft(projectId, working.doc)
            val session = agents.getOrCreateSession(projectId)
            agents.updateSession(session.id, setDraft = true, activeDraftId = savedDraftId)
            docs.saveHistory(projectId, savedDraftId, EditHistory.push(emptyList(), baseDoc), emptyList())
        } else {
            savedDraftId = currentDraftId
            docs.saveDraft(projectId, savedDraftId, working.doc)
            docs.saveHistory(projectId, savedDraftId, EditHistory.push(undoBefore.first, baseDoc), emptyList())
        }
        recordManualChange(projectId, op, body, working.doc, savedDraftId)
        state(projectId, savedDraftId)
    }


    private fun optionalStringField(body: JsonObject, key: String): String? {
        if (!body.containsKey(key)) return null
        return when (val element = body[key]) {
            null, is JsonNull -> null
            is JsonPrimitive -> if (element.isString) element.content
                else throw EditingException("EDITING_OP_INVALID", "$key 必须为字符串")
            else -> throw EditingException("EDITING_OP_INVALID", "$key 必须为字符串")
        }
    }

    private fun optionalIntField(body: JsonObject, key: String): Int? {
        if (!body.containsKey(key)) return null
        return when (val element = body[key]) {
            null, is JsonNull -> null
            is JsonPrimitive -> {
                if (element.isString) throw EditingException("EDITING_OP_INVALID", "$key 必须为整数")
                element.content.toIntOrNull() ?: throw EditingException("EDITING_OP_INVALID", "$key 必须为整数")
            }
            else -> throw EditingException("EDITING_OP_INVALID", "$key 必须为整数")
        }
    }

    private fun optionalBoolField(body: JsonObject, key: String): Boolean? {
        if (!body.containsKey(key)) return null
        return when (val element = body[key]) {
            null, is JsonNull -> null
            is JsonPrimitive -> {
                if (element.isString) throw EditingException("EDITING_OP_INVALID", "$key 必须为布尔值")
                element.content.toBooleanStrictOrNull()
                    ?: throw EditingException("EDITING_OP_INVALID", "$key 必须为布尔值")
            }
            else -> throw EditingException("EDITING_OP_INVALID", "$key 必须为布尔值")
        }
    }

    private fun markerColorsJson(): JsonArray = JsonArray(
        listOf(
            "yellow" to "黄",
            "green" to "绿",
            "blue" to "蓝",
            "red" to "红",
            "purple" to "紫",
        ).map { (value, label) ->
            buildJsonObject {
                put("value", value)
                put("label", label)
            }
        },
    )

    private fun overlayCatalogJson(): JsonObject = buildJsonObject {
        fun option(value: String, label: String): JsonObject = buildJsonObject {
            put("value", value)
            put("label", label)
        }
        put(
            "fit_modes",
            JsonArray(
                listOf(
                    option("contain", "完整放入"),
                    option("cover", "填满裁切"),
                    option("original", "原始大小"),
                ),
            ),
        )
        put(
            "blend_modes",
            JsonArray(
                listOf(
                    option("normal", "正常"),
                    option("multiply", "正片叠底"),
                    option("screen", "滤色"),
                    option("overlay", "叠加"),
                ),
            ),
        )
        put("default_duration_ms", JsonPrimitive(OverlaySupport.DEFAULT_DURATION_MS))
    }

    /** Read-only speech map from enabled subtitles + transcripts mapped onto used clips (PC parity). */
    fun speechIntervals(projectId: String, draftIdOverride: String? = null): JsonObject = synchronized(lock) {
        projects.getProject(projectId) ?: throw WorkbenchNotFoundException("项目不存在")
        val (_, doc) = loadCurrent(projectId, draftIdOverride)
        val seq = EditingDocuments.firstSequence(doc)
        if (seq == null) {
            return buildJsonObject {
                put("sequence_id", "")
                put("intervals", JsonArray(emptyList()))
                put("warnings", JsonArray(listOf(JsonPrimitive("编辑工程缺少主序列"))))
            }
        }
        val raw = ArrayList<Pair<Int, Int>>()
        val tracks = seq.arrVal("tracks")?.mapNotNull { it as? JsonObject } ?: emptyList()
        for (track in tracks) {
            if (track.strVal("type") != "subtitle") continue
            if (track.objVal("state")?.boolVal("hidden") == true) continue
            val items = track.arrVal("items")?.mapNotNull { it as? JsonObject } ?: continue
            for (item in items) {
                if (item.strVal("kind") != "text" || item.boolVal("enabled") == false) continue
                val start = item.intVal("timeline_start_ms") ?: continue
                val end = start + EditingDocuments.itemDurationMs(item)
                if (end > start) raw.add(start to end)
            }
        }
        val transcripts = doc.arrVal("transcripts")?.mapNotNull { it as? JsonObject } ?: emptyList()
        for (transcript in transcripts) {
            val assetId = transcript.strVal("asset_id") ?: continue
            val segments = transcript.arrVal("segments")?.mapNotNull { it as? JsonObject } ?: continue
            for (videoTrack in tracks) {
                if (videoTrack.strVal("type") != "video") continue
                if (videoTrack.objVal("state")?.boolVal("hidden") == true) continue
                val clips = videoTrack.arrVal("items")?.mapNotNull { it as? JsonObject } ?: continue
                for (clip in clips) {
                    if (clip.strVal("kind") != "clip" || clip.boolVal("enabled") == false) continue
                    val source = clip.objVal("source") ?: continue
                    if (source.strVal("asset_id") != assetId) continue
                    val inMs = source.intVal("in_ms") ?: continue
                    val outMs = source.intVal("out_ms") ?: continue
                    val clipStart = clip.intVal("timeline_start_ms") ?: continue
                    val speed = (clip.doubleVal("speed") ?: 1.0).takeIf { it > 0.0 } ?: 1.0
                    val curve = SpeedCurveSupport.parseCurve(clip["speed_curve"])
                    val clipDuration = EditingDocuments.itemDurationMs(clip)
                    for (segment in segments) {
                        val segStart = segment.intVal("start_ms") ?: continue
                        val segEnd = segment.intVal("end_ms") ?: continue
                        val start = maxOf(segStart, inMs)
                        val end = minOf(segEnd, outMs)
                        if (end <= start) continue
                        val localStart = SpeedCurveSupport.timelineLocalMs(start.toDouble(), inMs, outMs, speed, curve, clipDuration)
                        val localEnd = SpeedCurveSupport.timelineLocalMs(end.toDouble(), inMs, outMs, speed, curve, clipDuration)
                        val timelineStart = clipStart + kotlin.math.round(localStart).toInt()
                        val timelineEnd = clipStart + kotlin.math.round(localEnd).toInt()
                        if (timelineEnd > timelineStart) raw.add(timelineStart to timelineEnd)
                    }
                }
            }
        }
        val merged = ArrayList<Pair<Int, Int>>()
        for ((start, end) in raw.sortedWith(compareBy({ it.first }, { it.second }))) {
            if (merged.isNotEmpty() && start <= merged.last().second) {
                merged[merged.size - 1] = merged.last().first to maxOf(merged.last().second, end)
            } else {
                merged.add(start to end)
            }
        }
        val warnings = if (raw.isEmpty()) listOf("没有可用的字幕或转录句段，无法生成对白区间") else emptyList()
        buildJsonObject {
            put("sequence_id", seq.strVal("id") ?: "")
            put(
                "intervals",
                JsonArray(merged.map { (start, end) ->
                    buildJsonObject {
                        put("start_ms", start)
                        put("end_ms", end)
                    }
                }),
            )
            put("warnings", JsonArray(warnings.map { JsonPrimitive(it) }))
        }
    }

    /** Resolves an editing asset (committed, active draft, or bundled BGM) for media cache endpoints. */
    fun resolveAsset(projectId: String, assetId: String): JsonObject? = synchronized(lock) {
        val project = projects.getProject(projectId) ?: return null
        val (_, doc) = loadCurrent(projectId, null)
        findAssetInDoc(doc, assetId)?.let { return it }
        if (assetId == EditingDocuments.builtinBgmAssetId()) {
            val committed = docs.loadSynced(projectId)
            if (committed != null) findAssetInDoc(committed, assetId)?.let { return it }
            return materializeBuiltinBgmAsset(project)
        }
        return null
    }

    fun resolveAssetFile(projectId: String, asset: JsonObject): File? {
        val rel = asset.objVal("source")?.strVal("relative_path") ?: return null
        return paths.resolveProjectFile(projectId, rel)?.takeIf { it.isFile }
    }

    // --- internals (caller holds lock where needed) -------------------------------------------

    private fun activeDraftId(projectId: String): String? {
        val session = agents.getOrCreateSession(projectId)
        val id = session.activeDraftId ?: return null
        return id.takeIf { docs.loadDraft(projectId, it) != null }
    }

    private fun loadCurrent(projectId: String, draftIdOverride: String?): Pair<String?, JsonObject> {
        if (!draftIdOverride.isNullOrBlank()) {
            val draft = docs.loadDraft(projectId, draftIdOverride)
                ?: throw EditingException("EDITING_DRAFT_NOT_FOUND", "草稿不存在或已失效")
            return draftIdOverride to draft
        }
        val active = activeDraftId(projectId)
        if (active != null) {
            val draft = docs.loadDraft(projectId, active)
            if (draft != null) return active to draft
        }
        val committed = docs.loadSynced(projectId) ?: throw WorkbenchNotFoundException("项目不存在")
        return null to committed
    }

    private fun findAssetInDoc(doc: JsonObject, assetId: String): JsonObject? =
        (doc.objVal("assets")?.arrVal("items") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }
            .firstOrNull { it.strVal("id") == assetId }

    private fun materializeBuiltinBgmAsset(project: ProjectRecord): JsonObject {
        val source = renderAssets.builtinBgmFile()
        val target = paths.resolveProjectFile(project.id, EditingDocuments.BUILTIN_BGM_RELATIVE_PATH)
            ?: throw EditingException("EDITING_ASSET_NOT_FOUND", "无法解析内置 BGM 路径")
        target.parentFile?.mkdirs()
        if (!target.isFile || target.length() != source.length()) {
            val temp = File(target.parentFile, target.name + ".tmp")
            source.inputStream().use { input ->
                temp.outputStream().use { output -> input.copyTo(output, 32 * 1024) }
            }
            if (!temp.renameTo(target)) {
                temp.copyTo(target, overwrite = true)
                temp.delete()
            }
        }
        val sha = AnalysisJson.sha256Hex(target.readBytes())
        val now = TimeUtil.nowIso()
        return buildJsonObject {
            put("id", EditingDocuments.builtinBgmAssetId())
            put("name", EditingDocuments.BUILTIN_BGM_NAME)
            put("type", "audio")
            put("source", buildJsonObject {
                put("kind", "generated")
                put("media_id", JsonNull)
                put("relative_path", EditingDocuments.BUILTIN_BGM_RELATIVE_PATH)
                put("sha256", sha)
                put("size_bytes", target.length())
                put("probe", buildJsonObject {
                    put("duration_ms", EditingDocuments.BUILTIN_BGM_DURATION_MS)
                    put("has_audio", true)
                    put("audio_channels", 1)
                    put("audio_sample_rate", 44100)
                    put("width", JsonNull)
                    put("height", JsonNull)
                    put("rotation", 0)
                    put("fps", JsonNull)
                    put("vfr", false)
                })
            })
            put("analysis", buildJsonObject {
                put("status", "missing")
                put("run_id", JsonNull)
                put("duration_ms", EditingDocuments.BUILTIN_BGM_DURATION_MS)
            })
            put("tags", JsonArray(emptyList()))
            put("marked_ranges", JsonArray(emptyList()))
            put("notes", JsonArray(emptyList()))
            put("created_at", now)
            put("updated_at", now)
        }
    }
}
