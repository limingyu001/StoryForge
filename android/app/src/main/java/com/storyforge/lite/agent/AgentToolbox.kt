package com.storyforge.lite.agent

import com.storyforge.lite.analysis.AnalysisJson
import com.storyforge.lite.data.AnalysisRepository
import com.storyforge.lite.data.ProjectRecord
import com.storyforge.lite.data.ProjectRepository
import com.storyforge.lite.editing.EditingDocuments
import com.storyforge.lite.editing.WorkingTimeline
import com.storyforge.lite.editing.arrVal
import com.storyforge.lite.editing.boolVal
import com.storyforge.lite.editing.intVal
import com.storyforge.lite.editing.objVal
import com.storyforge.lite.editing.strVal
import com.storyforge.lite.editing.withKey
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlin.math.min

/** Read-only tool implementations shared by the director and editor loops. */
class AgentToolbox(
    private val projects: ProjectRepository,
    private val analysisRepository: AnalysisRepository,
    private val project: ProjectRecord,
) {
    private val detailCache = HashMap<String, JsonObject?>()

    fun assetsOf(doc: JsonObject): List<JsonObject> =
        (doc.objVal("assets")?.arrVal("items") ?: JsonArray(emptyList())).mapNotNull { it as? JsonObject }

    fun findAsset(doc: JsonObject, assetId: String): JsonObject? =
        assetsOf(doc).firstOrNull { it.strVal("id") == assetId }

    fun assetDurationMs(asset: JsonObject): Int? =
        asset.objVal("source")?.objVal("probe")?.intVal("duration_ms")
            ?: asset.objVal("analysis")?.intVal("duration_ms")

    fun analysisStatus(asset: JsonObject): String = asset.objVal("analysis")?.strVal("status") ?: "missing"

    /** Latest active analysis detail for a media asset (cached per turn). */
    fun detail(asset: JsonObject): JsonObject? {
        val mediaId = asset.objVal("source")?.strVal("media_id") ?: return null
        if (detailCache.containsKey(mediaId)) return detailCache[mediaId]
        val run = analysisRepository.findActiveRun(mediaId)
        val detail = run?.let { row ->
            analysisRepository.getDocumentPayload(row.id, "detail")?.let { raw -> AnalysisJson.parseLooseObject(raw) }
        }
        detailCache[mediaId] = detail
        return detail
    }

    private fun ok(payload: JsonObject): JsonObject =
        if (payload.containsKey("ok")) payload else payload.withKey("ok", JsonPrimitive(true))

    private fun error(code: String, message: String): JsonObject = buildJsonObject {
        put("ok", false)
        put("error", buildJsonObject {
            put("code", code)
            put("message", message)
        })
    }

    fun errorResult(code: String, message: String): JsonObject = error(code, message)

    fun projectBrief(doc: JsonObject): JsonObject {
        val assets = assetsOf(doc)
        val timeline = EditingDocuments.timelineSummary(doc)
        val storyboard = timeline.objVal("storyboard")
        return buildJsonObject {
            put("project_id", project.id)
            put("name", project.name)
            put("orientation", project.orientation)
            put("asset_count", assets.size)
            put("analysis_ready_count", assets.count { analysisStatus(it) == "ready" })
            put("video_assets", assets.count { it.strVal("type") == "video" })
            put("image_assets", assets.count { it.strVal("type") == "image" })
            put("audio_assets", assets.count { it.strVal("type") == "audio" })
            put("timeline", buildJsonObject {
                put("is_empty", timeline.boolVal("is_empty") ?: true)
                put("duration_ms", timeline.intVal("duration_ms") ?: 0)
                put("video_clip_count", timeline.intVal("video_clip_count") ?: 0)
                put("audio_clip_count", timeline.intVal("audio_clip_count") ?: 0)
                put("subtitle_count", timeline.intVal("subtitle_count") ?: 0)
                put("item_count", (timeline.arrVal("items") ?: JsonArray(emptyList())).size)
                put("tracks", JsonArray((timeline.arrVal("tracks") ?: JsonArray(emptyList())).mapNotNull { el ->
                    val track = el as? JsonObject ?: return@mapNotNull null
                    buildJsonObject {
                        put("id", track.strVal("id") ?: "")
                        put("type", track.strVal("type") ?: "")
                        put("name", track.strVal("name") ?: "")
                    }
                }))
            })
            put("storyboard", if (storyboard == null) JsonNull else buildJsonObject {
                put("id", storyboard.strVal("id") ?: "")
                put("revision", storyboard.intVal("revision") ?: 1)
                put("target_duration_ms", storyboard.intVal("target_duration_ms") ?: 0)
            })
            put("runtime", "Android 轻量版：支持 first_cut 粗剪与 instruction 局部修改，字幕可在约束开启时按分析台词自动生成")
        }
    }

    private fun listAssets(doc: JsonObject, args: JsonObject): JsonObject {
        val limit = (args.intVal("limit") ?: 50).coerceIn(1, 200)
        val typeFilter = args.strVal("type")
        val assets = assetsOf(doc).filter { typeFilter.isNullOrBlank() || it.strVal("type") == typeFilter }.take(limit)
        return buildJsonObject {
            put("total", assetsOf(doc).size)
            put("assets", JsonArray(assets.map { asset ->
                buildJsonObject {
                    put("asset_id", asset.strVal("id") ?: "")
                    put("name", asset.strVal("name") ?: "")
                    put("type", asset.strVal("type") ?: "video")
                    put("duration_ms", assetDurationMs(asset)?.let { JsonPrimitive(it) } ?: JsonNull)
                    put("analysis_status", analysisStatus(asset))
                    put("media_id", asset.objVal("source")?.strVal("media_id") ?: "")
                    put("default_track", if (asset.strVal("type") == "audio") "audio" else "video")
                    put("usable", analysisStatus(asset) == "ready")
                }
            }))
        }
    }

    private fun spanStart(element: JsonElement?): Int? {
        val obj = element as? JsonObject ?: return null
        return obj.objVal("span")?.intVal("start_ms") ?: obj.intVal("start_ms")
    }

    private fun spanEnd(element: JsonElement?): Int? {
        val obj = element as? JsonObject ?: return null
        return obj.objVal("span")?.intVal("end_ms") ?: obj.intVal("end_ms")
    }

    private fun overlaps(startMs: Int?, endMs: Int?, windowStart: Int, windowEnd: Int): Boolean {
        if (startMs == null || endMs == null) return true
        return startMs < windowEnd && endMs > windowStart
    }

    private fun assetCards(doc: JsonObject, args: JsonObject): JsonObject {
        val requested = (args["asset_ids"] as? JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.content } ?: emptyList()
        val maxChars = (args.intVal("max_chars") ?: 4000).coerceIn(500, 12000)
        val assets = assetsOf(doc).filter { requested.isEmpty() || it.strVal("id") in requested }
        val cards = ArrayList<JsonObject>()
        var spent = 0
        for (asset in assets) {
            if (spent >= maxChars) break
            val detail = detail(asset)
            val overall = detail?.objVal("overall")
            val scenes = ArrayList<JsonObject>()
            (detail?.arrVal("scenes") ?: JsonArray(emptyList())).take(12).forEach { element ->
                val scene = element as? JsonObject ?: return@forEach
                scenes.add(buildJsonObject {
                    put("scene_id", scene.strVal("scene_id") ?: "")
                    put("start_ms", spanStart(scene) ?: 0)
                    put("end_ms", spanEnd(scene) ?: 0)
                    put("summary", (scene.strVal("summary") ?: "").take(120))
                })
            }
            val moments = ArrayList<JsonObject>()
            (detail?.arrVal("key_moments") ?: JsonArray(emptyList())).take(4).forEach { element ->
                val moment = element as? JsonObject ?: return@forEach
                moments.add(buildJsonObject {
                    put("title", (moment.strVal("title") ?: "").take(60))
                    put("start_ms", spanStart(moment) ?: 0)
                    put("end_ms", spanEnd(moment) ?: 0)
                    put("description", (moment.strVal("description") ?: "").take(120))
                })
            }
            val dimensions = detail?.let { it.objVal("dimensions") ?: it }
            val utterances = ArrayList<JsonObject>()
            (dimensions?.objVal("speech")?.arrVal("utterances") ?: JsonArray(emptyList())).filter { el ->
                val obj = el as? JsonObject
                obj?.strVal("status") == "ok" && !obj.strVal("text").isNullOrBlank()
            }.take(20).forEach { element ->
                val utterance = element as? JsonObject ?: return@forEach
                utterances.add(buildJsonObject {
                    put("start_ms", spanStart(utterance) ?: 0)
                    put("end_ms", spanEnd(utterance) ?: 0)
                    put("text", (utterance.strVal("text") ?: "").take(120))
                })
            }
            val card = buildJsonObject {
                put("asset_id", asset.strVal("id") ?: "")
                put("name", asset.strVal("name") ?: "")
                put("type", asset.strVal("type") ?: "video")
                put("duration_ms", assetDurationMs(asset)?.let { JsonPrimitive(it) } ?: JsonNull)
                put("analysis_status", analysisStatus(asset))
                put("one_line_summary", (overall?.strVal("one_line_summary") ?: "").take(120))
                put("summary", (overall?.strVal("summary") ?: "").take(400))
                put("content_type", overall?.strVal("content_type") ?: "")
                put("tone", overall?.arrVal("tone") ?: JsonArray(emptyList()))
                put("keywords", overall?.arrVal("keywords") ?: JsonArray(emptyList()))
                put("scenes", JsonArray(scenes))
                put("key_moments", JsonArray(moments))
                put("utterances", JsonArray(utterances))
                if (detail == null) put("note", "尚无分析结果，不能作为 preferred_asset_ids 进入故事板")
            }
            cards.add(card)
            spent += card.toString().length
        }
        return buildJsonObject { put("cards", JsonArray(cards)) }
    }

    private fun probeAsset(doc: JsonObject, args: JsonObject): JsonObject {
        val assetId = args.strVal("asset_id") ?: return error("EDITING_VALIDATION_FAILED", "缺少 asset_id")
        val asset = findAsset(doc, assetId) ?: return error("EDITING_ASSET_NOT_FOUND", "素材不存在：$assetId")
        val detail = detail(asset)
        if (detail == null) {
            return ok(buildJsonObject {
                put("asset_id", assetId)
                put("analysis_status", analysisStatus(asset))
                put("note", "该素材尚无可用分析结果")
            })
        }
        val dimensions = detail.objVal("dimensions") ?: detail
        val knownDuration = assetDurationMs(asset)
        val startMs = (args.intVal("start_ms") ?: 0).coerceAtLeast(0)
        val endMs = args.intVal("end_ms") ?: (knownDuration ?: (startMs + 120000))
        val kinds = (args["kinds"] as? JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.content }?.toSet() ?: emptySet()
        var maxFrames = (args.intVal("max_frames") ?: 6).coerceIn(0, 12)
        fun want(kind: String) = kinds.isEmpty() || kind in kinds

        val scenes = ArrayList<JsonObject>()
        if (want("scenes")) {
            (detail.arrVal("scenes") ?: JsonArray(emptyList())).forEach { element ->
                val scene = element as? JsonObject ?: return@forEach
                if (!overlaps(spanStart(scene), spanEnd(scene), startMs, endMs)) return@forEach
                scenes.add(buildJsonObject {
                    put("scene_id", scene.strVal("scene_id") ?: "")
                    put("start_ms", spanStart(scene) ?: 0)
                    put("end_ms", spanEnd(scene) ?: 0)
                    put("summary", (scene.strVal("summary") ?: "").take(160))
                })
            }
        }
        val utterances = ArrayList<JsonObject>()
        if (want("utterances")) {
            (dimensions.objVal("speech")?.arrVal("utterances") ?: JsonArray(emptyList())).forEach { element ->
                val utterance = element as? JsonObject ?: return@forEach
                if (utterance.strVal("status") != "ok" || utterance.strVal("text").isNullOrBlank()) return@forEach
                if (!overlaps(spanStart(utterance), spanEnd(utterance), startMs, endMs)) return@forEach
                if (utterances.size < 20) utterances.add(buildJsonObject {
                    put("utterance_id", utterance.strVal("utterance_id") ?: "")
                    put("start_ms", spanStart(utterance) ?: 0)
                    put("end_ms", spanEnd(utterance) ?: 0)
                    put("text", (utterance.strVal("text") ?: "").take(200))
                })
            }
        }
        val frames = ArrayList<JsonObject>()
        if (want("frames") && maxFrames > 0) {
            for (segmentElement in dimensions.objVal("visual")?.arrVal("segments") ?: JsonArray(emptyList())) {
                val segment = segmentElement as? JsonObject ?: continue
                for (frameElement in segment.arrVal("frames") ?: JsonArray(emptyList())) {
                    val frame = frameElement as? JsonObject ?: continue
                    val timestamp = frame.intVal("timestamp_ms") ?: continue
                    if (timestamp < startMs || timestamp > endMs) continue
                    if (frames.size >= maxFrames) break
                    frames.add(buildJsonObject {
                        put("frame_id", frame.strVal("frame_id") ?: "")
                        put("timestamp_ms", timestamp)
                        put("reason", frame.strVal("reason") ?: "anchor")
                        put("description", (frame.strVal("description") ?: "").take(150))
                    })
                }
                if (frames.size >= maxFrames) break
            }
        }
        val changes = ArrayList<JsonObject>()
        if (want("changes")) {
            (dimensions.objVal("visual")?.arrVal("changes") ?: JsonArray(emptyList())).forEach { element ->
                val change = element as? JsonObject ?: return@forEach
                if (!overlaps(spanStart(change), spanEnd(change), startMs, endMs)) return@forEach
                changes.add(buildJsonObject {
                    put("change_id", change.strVal("change_id") ?: "")
                    put("start_ms", spanStart(change) ?: 0)
                    put("end_ms", spanEnd(change) ?: 0)
                    put("description", (change.strVal("description") ?: "").take(140))
                    put("frame_ids", change.arrVal("frame_ids") ?: JsonArray(emptyList()))
                })
            }
        }
        val moments = ArrayList<JsonObject>()
        if (want("key_moments")) {
            (detail.arrVal("key_moments") ?: JsonArray(emptyList())).forEach { element ->
                val moment = element as? JsonObject ?: return@forEach
                if (!overlaps(spanStart(moment), spanEnd(moment), startMs, endMs)) return@forEach
                moments.add(buildJsonObject {
                    put("title", (moment.strVal("title") ?: "").take(60))
                    put("start_ms", spanStart(moment) ?: 0)
                    put("end_ms", spanEnd(moment) ?: 0)
                    put("description", (moment.strVal("description") ?: "").take(120))
                })
            }
        }
        return ok(buildJsonObject {
            put("asset_id", assetId)
            put("analysis_status", analysisStatus(asset))
            put("window", buildJsonArray { add(JsonPrimitive(startMs)); add(JsonPrimitive(endMs)) })
            put("summary", (detail.objVal("overall")?.strVal("summary") ?: "").take(300))
            put("scenes", JsonArray(scenes))
            put("utterances", JsonArray(utterances))
            put("frames", JsonArray(frames))
            put("changes", JsonArray(changes))
            put("key_moments", JsonArray(moments))
        })
    }

    fun executeReadTool(tool: String, args: JsonObject, doc: JsonObject): JsonObject = when (tool) {
        "get_project_brief" -> ok(projectBrief(doc))
        "list_assets" -> ok(listAssets(doc, args))
        "get_asset_cards" -> ok(assetCards(doc, args))
        "probe_asset" -> probeAsset(doc, args)
        "read_timeline_summary" -> ok(EditingDocuments.timelineSummary(doc))
        "read_storyboard" -> ok(
            buildJsonObject {
                put("storyboard", EditingDocuments.storyboardSummary(EditingDocuments.storyboardFor(doc)) ?: JsonNull)
            },
        )
        "read_item" -> {
            val itemId = args.strVal("item_id") ?: args.strVal("id")
            val item = itemId?.let { WorkingTimeline(project.id, doc).findItem(it) }
            if (item == null) error("EDITING_ITEM_NOT_FOUND", "条目不存在：${itemId ?: "?"}") else ok(item)
        }
        else -> error("TOOL_NOT_AVAILABLE", "工具不可用：$tool（Android 轻量版仅支持读工具、execute_operations、add_text、add_track、report_stage）")
    }
}
