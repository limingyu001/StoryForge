package com.storyforge.lite.editing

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
            ),
        )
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
                if (scopeRaw != null && scopeRaw !in setOf("track", "all", "linked")) {
                    throw EditingException("EDITING_OP_INVALID", "ripple_scope 必须为 track 或 all")
                }
                working.deleteItem(
                    itemId = itemId,
                    mode = body.strVal("mode") ?: "ripple",
                    rippleScope = if (scopeRaw == "all") "all" else "track",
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
                val assetId = body.strVal("asset_id")
                    ?: throw EditingException("EDITING_OP_INVALID", "缺少 asset_id")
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
                    assetId = assetId,
                    timelineStartMs = optionalInt("start_ms") ?: optionalInt("timeline_start_ms"),
                    durationMs = optionalInt("duration_ms"),
                    trackId = optionalString("track_id"),
                    fit = optionalString("fit"),
                    blendMode = optionalString("blend_mode"),
                    transform = transform,
                    name = optionalString("name"),
                    createdBy = "user",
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
