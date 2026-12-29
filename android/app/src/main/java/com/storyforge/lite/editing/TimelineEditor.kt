package com.storyforge.lite.editing

import com.storyforge.lite.core.TimeUtil
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.max
import kotlin.math.roundToInt

class EditingException(val code: String, override val message: String) : Exception(message)

data class UtteranceSpan(val startMs: Int, val endMs: Int, val text: String)

/**
 * Mutable working copy of an EditingDocument (schema 1.7) supporting the lite editor operations:
 * add_track / add_item / update_item / delete_item / move_item_to_track / add_text, deterministic
 * shots-list layout and analysis-utterance subtitle mapping. Every mutation bumps the sequence and
 * meta revision; callers work on a copy() when a batch must be atomic.
 */
class WorkingTimeline(private val projectId: String, initial: JsonObject) {
    var doc: JsonObject = initial
        private set

    fun copy(): WorkingTimeline = WorkingTimeline(projectId, doc)

    fun adopt(other: WorkingTimeline) {
        doc = other.doc
    }

    fun validate(): List<String> = EditingDocuments.validate(doc)

    private fun fail(code: String, message: String): Nothing = throw EditingException(code, message)

    private fun requireSequence(): JsonObject =
        EditingDocuments.firstSequence(doc) ?: fail("EDITING_SEQUENCE_MISSING", "编辑工程缺少主序列")

    private fun tracksOf(seq: JsonObject): MutableList<JsonObject> =
        (seq.arrVal("tracks")?.mapNotNull { it as? JsonObject } ?: emptyList()).toMutableList()

    private fun withTracks(seq: JsonObject, tracks: List<JsonObject>): JsonObject =
        seq.withKey("tracks", JsonArray(tracks))

    private fun mutate(transform: (JsonObject) -> JsonObject) {
        val nowIso = TimeUtil.nowIso()
        val seq = requireSequence()
        val next = TransitionSupport.reconcile(transform(seq))
        val bumped = next.withKeys(
            mapOf(
                "revision" to JsonPrimitive(max(1, next.intVal("revision") ?: 1) + 1),
                "updated_at" to JsonPrimitive(nowIso),
            ),
        )
        val sequences = doc.arrVal("sequences") ?: JsonArray(emptyList())
        val newSequences = JsonArray(sequences.mapIndexed { index, element -> if (index == 0) bumped else element })
        val meta = doc.objVal("meta") ?: JsonObject(emptyMap())
        doc = doc.withKeys(
            mapOf(
                "sequences" to newSequences,
                "meta" to meta.withText("updated_at", nowIso),
            ),
        )
    }

    private fun findAsset(assetId: String): JsonObject? =
        (doc.objVal("assets")?.arrVal("items") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }
            .firstOrNull { it.strVal("id") == assetId }

    private fun assetDurationMs(asset: JsonObject): Int? =
        asset.objVal("source")?.objVal("probe")?.intVal("duration_ms")
            ?: asset.objVal("analysis")?.intVal("duration_ms")

    private fun itemDurationFrom(inMs: Int, outMs: Int, speed: Double, curve: JsonElement? = null): Int =
        max(1, SpeedCurveSupport.durationMs(inMs, outMs, speed, curve))

    private fun normalizeCurveInput(input: JsonElement?): JsonElement? {
        if (input == null || input is JsonNull) return null
        if (input !is JsonObject) fail("EDITING_OP_INVALID", "speed_curve 必须为对象或 null")
        val issues = SpeedCurveSupport.validateCurve(input, "speed_curve")
        if (issues.isNotEmpty()) fail("EDITING_VALIDATION_FAILED", issues.joinToString("；").take(400))
        return SpeedCurveSupport.normalizeCurve(input)
    }

    fun defaultPosition(role: String): JsonObject = TextStyleSupport.defaultPosition(role)

    fun defaultTextStyle(role: String): JsonObject = TextStyleSupport.defaultStyle(role)

    private fun createTrackObject(
        tracks: MutableList<JsonObject>,
        type: String,
        name: String?,
        index: Int?,
        nowIso: String,
    ): JsonObject {
        if (type !in EditingDocuments.TRACK_TYPES) fail("EDITING_TRACK_TYPE_INVALID", "轨道类型非法：$type")
        val nextIndex = index ?: ((tracks.maxOfOrNull { it.intVal("index") ?: 0 } ?: -1) + 1)
        if (nextIndex < 0) fail("EDITING_VALIDATION_FAILED", "轨道 index 不能为负")
        val count = tracks.count { it.strVal("type") == type } + 1
        val defaultName = when (type) {
            "video" -> "V$count"
            "audio" -> "A$count"
            "subtitle" -> "S$count"
            else -> "O$count"
        }
        val trackId = if (type == "subtitle" && tracks.none { it.strVal("type") == "subtitle" }) {
            EditingDocuments.defaultTrackId(projectId, "s1")
        } else {
            EditingIds.track()
        }
        val track = buildJsonObject {
            put("id", trackId)
            put("type", type)
            put("name", (name ?: defaultName).take(120))
            put("index", nextIndex)
            put("state", EditingDocuments.defaultTrackState())
            put("items", JsonArray(emptyList()))
            put("effects", JsonArray(emptyList()))
            put("created_at", nowIso)
            put("updated_at", nowIso)
        }
        tracks.add(track)
        return track
    }

    private fun ensureNoOverlap(track: JsonObject, startMs: Int, endMs: Int, ignoreItemId: String? = null) {
        val items = track.arrVal("items") ?: return
        for (element in items) {
            val item = element as? JsonObject ?: continue
            if (item.boolVal("enabled") == false) continue
            val id = item.strVal("id")
            if (id == ignoreItemId) continue
            val otherStart = item.intVal("timeline_start_ms") ?: 0
            val otherEnd = otherStart + EditingDocuments.itemDurationMs(item)
            if (startMs < otherEnd && endMs > otherStart) {
                fail(
                    "EDITING_ITEM_OVERLAP",
                    "时间线重叠：${id} 占用 ${otherStart}–${otherEnd} ms，与 ${startMs}–${endMs} ms 冲突",
                )
            }
        }
    }

    fun addTrack(type: String, name: String? = null, index: Int? = null): JsonObject {
        val nowIso = TimeUtil.nowIso()
        var created: JsonObject? = null
        mutate { seq ->
            val tracks = tracksOf(seq)
            val track = createTrackObject(tracks, type, name, index, nowIso)
            created = track
            withTracks(seq, tracks)
        }
        return created!!
    }

    private fun resolveTrack(
        tracks: MutableList<JsonObject>,
        trackId: String?,
        wantedType: String,
        nowIso: String,
    ): JsonObject {
        if (trackId != null) {
            val track = tracks.firstOrNull { it.strVal("id") == trackId }
                ?: fail("EDITING_TRACK_NOT_FOUND", "轨道不存在：$trackId")
            val type = track.strVal("type") ?: ""
            if (type != wantedType) fail("EDITING_TRACK_TYPE_MISMATCH", "该素材只能放在 $wantedType 轨，目标轨道类型为 $type")
            return track
        }
        return tracks.firstOrNull { it.strVal("type") == wantedType }
            ?: createTrackObject(tracks, wantedType, null, null, nowIso)
    }

    private fun resolveClipRange(
        asset: JsonObject,
        sourceInMs: Int?,
        sourceOutMs: Int?,
        durationMs: Int?,
        speed: Double,
        curve: JsonElement? = null,
    ): Pair<Int, Int> {
        val type = asset.strVal("type") ?: "video"
        if (type == "image") {
            val duration = durationMs ?: (sourceOutMs?.minus(sourceInMs ?: 0) ?: 5000)
            if (duration <= 0) fail("EDITING_VALIDATION_FAILED", "图片片段缺少合法 duration_ms")
            return 0 to duration
        }
        val known = assetDurationMs(asset)
            ?: fail("EDITING_ASSET_DURATION_UNKNOWN", "素材时长未知，请先完成分析：${asset.strVal("name")}")
        val inMs = sourceInMs ?: 0
        if (inMs < 0) fail("EDITING_SOURCE_RANGE", "source_in_ms 不能为负")
        val effectiveSpeed = SpeedCurveSupport.effectiveSpeed(speed, curve)
        val outMs = sourceOutMs ?: if (durationMs != null) {
            inMs + ceil(durationMs * effectiveSpeed).toInt()
        } else {
            fail("EDITING_SOURCE_RANGE", "裁剪片段需要 source_out_ms 或 duration_ms")
        }
        if (outMs <= inMs) fail("EDITING_SOURCE_RANGE", "source_out_ms 必须大于 source_in_ms")
        if (inMs >= known) fail("EDITING_SOURCE_RANGE", "源入点 ${inMs} ms 超过素材时长 ${known} ms")
        if (outMs > known) fail("EDITING_SOURCE_RANGE", "源出点 ${outMs} ms 超过素材时长 ${known} ms")
        return inMs to outMs
    }

    fun addClip(
        assetId: String,
        sourceInMs: Int? = null,
        sourceOutMs: Int? = null,
        durationMs: Int? = null,
        trackId: String? = null,
        timelineStartMs: Int? = null,
        speed: Double? = null,
        beatId: String? = null,
        name: String? = null,
        createdBy: String = "agent",
        speedCurve: JsonElement? = null,
    ): JsonObject {
        val asset = findAsset(assetId) ?: fail("EDITING_ASSET_NOT_FOUND", "素材不存在：$assetId")
        val nowIso = TimeUtil.nowIso()
        val speedValue = speed ?: 1.0
        if (speedValue < 0.25 || speedValue > 4.0) fail("EDITING_VALIDATION_FAILED", "speed 需在 0.25–4.0 之间")
        val curveValue = normalizeCurveInput(speedCurve)
        val assetName = asset.strVal("name") ?: "clip"
        var created: JsonObject? = null
        mutate { seq ->
            val tracks = tracksOf(seq)
            val assetType = asset.strVal("type") ?: "video"
            val wantedType = if (assetType == "audio") "audio" else "video"
            val track = resolveTrack(tracks, trackId, wantedType, nowIso)
            if (track.objVal("state")?.boolVal("locked") == true) {
                fail("EDITING_TRACK_LOCKED", "轨道已锁定：${track.strVal("name")}")
            }
            val (inMs, outMs) = resolveClipRange(asset, sourceInMs, sourceOutMs, durationMs, speedValue, curveValue)
            val duration = itemDurationFrom(inMs, outMs, speedValue, curveValue)
            val items = (track.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()).toMutableList()
            val start = timelineStartMs ?: (items.maxOfOrNull {
                (it.intVal("timeline_start_ms") ?: 0) + EditingDocuments.itemDurationMs(it)
            } ?: 0)
            if (start < 0) fail("EDITING_VALIDATION_FAILED", "timeline_start_ms 不能为负")
            ensureNoOverlap(track, start, start + duration)
            val item = buildJsonObject {
                put("id", EditingIds.item())
                put("kind", "clip")
                put("timeline_start_ms", start)
                put("source", buildJsonObject {
                    put("asset_id", assetId)
                    put("in_ms", inMs)
                    put("out_ms", outMs)
                })
                put("speed", speedValue)
                curveValue?.let { put("speed_curve", it) }
                put("enabled", true)
                put("fade_in_ms", 0)
                put("fade_out_ms", 0)
                put("blend_mode", "normal")
                put("name", (name ?: assetName).take(200))
                beatId?.let { put("beat_id", it) }
                put("provenance", buildJsonObject { put("created_by", createdBy) })
                put("created_at", nowIso)
                put("updated_at", nowIso)
            }
            items.add(item)
            items.sortWith(compareBy<JsonObject>({ it.intVal("timeline_start_ms") ?: 0 }, { it.strVal("id") ?: "" }))
            tracks[tracks.indexOf(track)] = track.withKey("items", JsonArray(items))
            created = item
            withTracks(seq, tracks)
        }
        return created!!
    }

    /**
     * P16 adds an audio asset (recording / TTS / imported audio) to the first unlocked audio track
     * that has no overlapping enabled item at [timelineStartMs, timelineStartMs + duration); when no
     * audio track fits a new audio track is created. Duration defaults to the asset duration and is
     * clamped to it.
     */
    fun addAudioToFreeTrack(
        assetId: String,
        timelineStartMs: Int? = null,
        durationMs: Int? = null,
        createdBy: String = "user",
    ): JsonObject {
        val asset = findAsset(assetId) ?: fail("EDITING_ASSET_NOT_FOUND", "素材不存在：$assetId")
        val assetType = asset.strVal("type") ?: ""
        if (assetType != "audio") {
            fail("EDITING_OP_INVALID", "只能添加音频素材：${asset.strVal("name") ?: assetId}")
        }
        val assetDuration = assetDurationMs(asset)
            ?: fail("EDITING_ASSET_DURATION_UNKNOWN", "素材时长未知，请先完成分析：${asset.strVal("name")}")
        val start = timelineStartMs ?: 0
        if (start < 0) fail("EDITING_VALIDATION_FAILED", "timeline_start_ms 不能为负")
        val wanted = durationMs ?: assetDuration
        if (wanted <= 0) fail("EDITING_VALIDATION_FAILED", "duration_ms 必须大于 0")
        val duration = minOf(wanted, assetDuration)
        val assetName = asset.strVal("name") ?: "clip"
        val nowIso = TimeUtil.nowIso()
        var created: JsonObject? = null
        mutate { seq ->
            val tracks = tracksOf(seq)
            fun fits(track: JsonObject): Boolean {
                if (track.objVal("state")?.boolVal("locked") == true) return false
                val items = track.arrVal("items") ?: return true
                for (element in items) {
                    val item = element as? JsonObject ?: continue
                    if (item.boolVal("enabled") == false) continue
                    val otherStart = item.intVal("timeline_start_ms") ?: 0
                    val otherEnd = otherStart + EditingDocuments.itemDurationMs(item)
                    if (start < otherEnd && start + duration > otherStart) return false
                }
                return true
            }
            val target = tracks.firstOrNull { it.strVal("type") == "audio" && fits(it) }
                ?: createTrackObject(tracks, "audio", null, null, nowIso)
            val items = (target.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()).toMutableList()
            val item = buildJsonObject {
                put("id", EditingIds.item())
                put("kind", "clip")
                put("timeline_start_ms", start)
                put("source", buildJsonObject {
                    put("asset_id", assetId)
                    put("in_ms", 0)
                    put("out_ms", duration)
                })
                put("speed", 1.0)
                put("enabled", true)
                put("fade_in_ms", 0)
                put("fade_out_ms", 0)
                put("blend_mode", "normal")
                put("name", assetName.take(200))
                put("provenance", buildJsonObject { put("created_by", createdBy) })
                put("created_at", nowIso)
                put("updated_at", nowIso)
            }
            items.add(item)
            items.sortWith(compareBy<JsonObject>({ it.intVal("timeline_start_ms") ?: 0 }, { it.strVal("id") ?: "" }))
            tracks[tracks.indexOf(target)] = target.withKey("items", JsonArray(items))
            created = item
            withTracks(seq, tracks)
        }
        return created!!
    }

    /**
     * P10 adds a static image sticker to an existing overlay track or creates O1. Only image assets
     * are accepted here (GIF/video/art_text stay out of the v1 workbench).
     */
    fun addOverlay(
        assetId: String? = null,
        timelineStartMs: Int? = null,
        durationMs: Int? = null,
        trackId: String? = null,
        fit: String? = null,
        blendMode: String? = null,
        transform: JsonObject? = null,
        name: String? = null,
        createdBy: String = "agent",
        enabled: Boolean = true,
        artText: JsonObject? = null,
    ): JsonObject {
        if ((assetId == null) == (artText == null)) {
            fail("EDITING_VALIDATION_FAILED", "叠加片段必须且只能提供 asset_id 或 art_text 之一")
        }
        var asset: JsonObject? = null
        var normalizedArtText: JsonObject? = null
        if (artText != null) {
            val templateId = artText.strVal("template_asset_id") ?: ""
            if (!Regex("^ast_[a-f0-9]{12}$").matches(templateId)) {
                fail("EDITING_VALIDATION_FAILED", "艺术字模板 ID 非法：$templateId")
            }
            val template = findAsset(templateId) ?: fail("EDITING_ASSET_NOT_FOUND", "艺术字模板不存在：$templateId")
            if (template.strVal("type") != "art_text") {
                fail("EDITING_VALIDATION_FAILED", "艺术字模板类型不正确：$templateId")
            }
            val slotsObj = when (val slotsElement = artText["slots"]) {
                null, is kotlinx.serialization.json.JsonNull -> JsonObject(emptyMap())
                is JsonObject -> slotsElement
                else -> fail("EDITING_VALIDATION_FAILED", "艺术字槽位必须为对象")
            }
            for ((slotKey, slotValue) in slotsObj) {
                if ((slotValue as? JsonPrimitive)?.takeIf { it.isString } == null) {
                    fail("EDITING_VALIDATION_FAILED", "艺术字槽位 $slotKey 必须为字符串")
                }
            }
            val unknown = artText.filterKeys { it != "template_asset_id" && it != "slots" }
            normalizedArtText = JsonObject(
                LinkedHashMap<String, kotlinx.serialization.json.JsonElement>().apply {
                    put("template_asset_id", JsonPrimitive(templateId))
                    put("slots", slotsObj)
                    unknown.forEach { (k, v) -> put(k, v) }
                },
            )
            asset = template
        } else {
            val id = assetId ?: ""
            val found = findAsset(id) ?: fail("EDITING_ASSET_NOT_FOUND", "素材不存在：$id")
            val assetType = found.strVal("type") ?: ""
            if (assetType != "image") {
                fail("EDITING_VALIDATION_FAILED", "贴纸仅支持图片素材：${found.strVal("name") ?: id}")
            }
            if (OverlaySupport.assetIsGif(found)) {
                fail("EDITING_VALIDATION_FAILED", "暂不支持 GIF 贴纸：${found.strVal("name") ?: id}")
            }
            asset = found
        }
        val resolvedAsset = asset ?: fail("EDITING_ASSET_NOT_FOUND", "叠加素材不存在")
        val fitValue = fit ?: "contain"
        if (fitValue !in OverlaySupport.FIT_MODES) fail("EDITING_VALIDATION_FAILED", "fit 非法：$fitValue")
        val blendValue = blendMode ?: "normal"
        if (blendValue !in OverlaySupport.BLEND_MODES) fail("EDITING_VALIDATION_FAILED", "blend_mode 非法：$blendValue")
        val duration = durationMs ?: OverlaySupport.DEFAULT_DURATION_MS
        if (duration <= 0) fail("EDITING_VALIDATION_FAILED", "叠加时长必须大于 0")
        val transformValue = if (transform == null) {
            OverlaySupport.defaultTransform()
        } else {
            val issues = TransformSupport.validateTransform(transform, duration, "transform")
            if (issues.isNotEmpty()) fail("EDITING_VALIDATION_FAILED", issues.joinToString("；").take(400))
            OverlaySupport.projectedTransform(transform)
        }
        val nowIso = TimeUtil.nowIso()
        var created: JsonObject? = null
        mutate { seq ->
            val tracks = tracksOf(seq)
            val track = if (trackId != null) {
                val existing = tracks.firstOrNull { it.strVal("id") == trackId }
                    ?: fail("EDITING_TRACK_NOT_FOUND", "轨道不存在：$trackId")
                if (existing.strVal("type") != "overlay") {
                    fail("EDITING_TRACK_TYPE_MISMATCH", "叠加只能放入叠加轨")
                }
                existing
            } else {
                tracks.firstOrNull { it.strVal("type") == "overlay" }
                    ?: createTrackObject(tracks, "overlay", null, null, nowIso)
            }
            if (track.objVal("state")?.boolVal("locked") == true) {
                fail("EDITING_TRACK_LOCKED", "轨道已锁定：${track.strVal("name")}")
            }
            val items = (track.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()).toMutableList()
            val start = timelineStartMs ?: (items.maxOfOrNull {
                (it.intVal("timeline_start_ms") ?: 0) + EditingDocuments.itemDurationMs(it)
            } ?: 0)
            if (start < 0) fail("EDITING_VALIDATION_FAILED", "timeline_start_ms 不能为负")
            ensureNoOverlap(track, start, start + duration)
            val item = buildJsonObject {
                put("id", EditingIds.item())
                put("kind", "overlay")
                if (normalizedArtText != null) {
                    put("art_text", normalizedArtText)
                    put("asset_id", JsonNull)
                } else {
                    put("asset_id", assetId ?: "")
                }
                put("timeline_start_ms", start)
                put("duration_ms", duration)
                put("enabled", enabled)
                put("fit", fitValue)
                put("blend_mode", blendValue)
                put("transform", transformValue)
                put("effects", JsonArray(emptyList()))
                put("name", (name ?: resolvedAsset.strVal("name") ?: if (normalizedArtText != null) "艺术字" else "贴纸").take(200))
                put("provenance", buildJsonObject { put("created_by", createdBy) })
                put("created_at", nowIso)
                put("updated_at", nowIso)
            }
            items.add(item)
            items.sortWith(compareBy<JsonObject>({ it.intVal("timeline_start_ms") ?: 0 }, { it.strVal("id") ?: "" }))
            tracks[tracks.indexOf(track)] = track.withKey("items", JsonArray(items))
            created = item
            withTracks(seq, tracks)
        }
        return created!!
    }

    fun updateItem(itemId: String, payload: JsonObject, updatedBy: String = "agent"): JsonObject {
        val beforeDoc = doc
        val original = locateInDoc(beforeDoc, itemId)?.item
        val result = updateItemInternal(itemId, payload, updatedBy)
        if (original != null && (original.strVal("kind") ?: "clip") == "clip" && original.strVal("linked_group_id") != null) {
            try {
                mirrorLinkedPartner(beforeDoc, original, result, updatedBy, payload.boolVal("ripple") == true)
            } catch (error: Exception) {
                doc = beforeDoc
                throw error
            }
        }
        return result
    }

    private fun updateItemInternal(itemId: String, payload: JsonObject, updatedBy: String = "agent"): JsonObject {
        val nowIso = TimeUtil.nowIso()
        var updated: JsonObject? = null
        mutate { seq ->
            val tracks = tracksOf(seq)
            var found = false
            for (trackIndex in tracks.indices) {
                val track = tracks[trackIndex]
                val items = (track.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()).toMutableList()
                val index = items.indexOfFirst { it.strVal("id") == itemId }
                if (index < 0) continue
                if (track.objVal("state")?.boolVal("locked") == true) {
                    fail("EDITING_TRACK_LOCKED", "轨道已锁定：${track.strVal("name")}")
                }
                val original = items[index]
                val kind = original.strVal("kind") ?: "clip"
                val oldStart = original.intVal("timeline_start_ms") ?: 0
                val oldDuration = EditingDocuments.itemDurationMs(original)
                val newStart = payload.intVal("timeline_start_ms") ?: oldStart
                if (newStart < 0) fail("EDITING_VALIDATION_FAILED", "timeline_start_ms 不能为负")
                var next = original
                if (kind == "clip") {
                    val source = original.objVal("source") ?: JsonObject(emptyMap())
                    val assetId = source.strVal("asset_id") ?: ""
                    val asset = findAsset(assetId) ?: fail("EDITING_ASSET_NOT_FOUND", "素材不存在：$assetId")
                    val speed = payload.doubleVal("speed") ?: original.doubleVal("speed") ?: 1.0
                    if (speed < 0.25 || speed > 4.0) fail("EDITING_VALIDATION_FAILED", "speed 需在 0.25–4.0 之间")
                    val hasCurveUpdate = payload.containsKey("speed_curve")
                    val curveElement: JsonElement? = if (hasCurveUpdate) {
                        normalizeCurveInput(payload["speed_curve"])
                    } else {
                        original["speed_curve"]
                    }
                    val inCandidate = payload.intVal("source_in_ms") ?: source.intVal("in_ms") ?: 0
                    val outCandidate = payload.intVal("source_out_ms")
                    val durationCandidate = payload.intVal("duration_ms")
                    val range = if (asset.strVal("type") == "image") {
                        val duration = durationCandidate ?: outCandidate ?: (source.intVal("out_ms") ?: 5000)
                        if (duration <= 0) fail("EDITING_SOURCE_RANGE", "图片片段时长必须大于 0")
                        0 to duration
                    } else {
                        val known = assetDurationMs(asset) ?: fail("EDITING_ASSET_DURATION_UNKNOWN", "素材时长未知")
                        val inMs = inCandidate
                        if (inMs < 0) fail("EDITING_SOURCE_RANGE", "source_in_ms 不能为负")
                        val outMs = outCandidate ?: if (durationCandidate != null) {
                            inMs + ceil(durationCandidate * SpeedCurveSupport.effectiveSpeed(speed, curveElement)).toInt()
                        } else {
                            source.intVal("out_ms") ?: 0
                        }
                        if (outMs <= inMs) fail("EDITING_SOURCE_RANGE", "source_out_ms 必须大于 source_in_ms")
                        if (outMs > known) fail("EDITING_SOURCE_RANGE", "源出点 $outMs ms 超过素材时长 $known ms")
                        inMs to outMs
                    }
                    next = next.withKeys(
                        mapOf(
                            "timeline_start_ms" to JsonPrimitive(newStart),
                            "speed" to JsonPrimitive(speed),
                            "source" to source.withKeys(
                                mapOf(
                                    "asset_id" to JsonPrimitive(assetId),
                                    "in_ms" to JsonPrimitive(range.first),
                                    "out_ms" to JsonPrimitive(range.second),
                                ),
                            ),
                        ),
                    )
                    if (hasCurveUpdate) {
                        next = if (curveElement == null) {
                            JsonObject(next.filterKeys { it != "speed_curve" })
                        } else {
                            next.withKey("speed_curve", curveElement)
                        }
                    }
                } else if (kind == "overlay") {
                    val existingArtText = original.objVal("art_text")
                    var nextArtText: JsonObject? = existingArtText
                    if (existingArtText != null) {
                        val templateId = existingArtText.strVal("template_asset_id") ?: ""
                        val template = findAsset(templateId)
                            ?: fail("EDITING_ASSET_NOT_FOUND", "艺术字模板不存在：$templateId")
                        if (template.strVal("type") != "art_text") {
                            fail("EDITING_VALIDATION_FAILED", "艺术字模板类型不正确：$templateId")
                        }
                        if (payload.containsKey("art_text")) {
                            val element = payload["art_text"]
                            if (element is kotlinx.serialization.json.JsonNull) {
                                fail("EDITING_VALIDATION_FAILED", "叠加片段必须保留 art_text 或 asset_id")
                            }
                            val incoming = element as? JsonObject
                                ?: fail("EDITING_OP_INVALID", "art_text 必须为对象")
                            val incomingTemplate = incoming.strVal("template_asset_id") ?: templateId
                            if (incomingTemplate != templateId) {
                                fail("EDITING_VALIDATION_FAILED", "艺术字槽位更新必须保留 template_asset_id")
                            }
                            val slotsElement = incoming["slots"]
                            val slotsObj = when (slotsElement) {
                                null, is kotlinx.serialization.json.JsonNull -> JsonObject(emptyMap())
                                is JsonObject -> slotsElement
                                else -> fail("EDITING_OP_INVALID", "art_text.slots 必须为对象")
                            }
                            for ((slotKey, slotValue) in slotsObj) {
                                if ((slotValue as? JsonPrimitive)?.takeIf { it.isString } == null) {
                                    fail("EDITING_VALIDATION_FAILED", "艺术字槽位 $slotKey 必须为字符串")
                                }
                            }
                            val unknown = incoming.filterKeys { it != "template_asset_id" && it != "slots" }
                            nextArtText = JsonObject(
                                LinkedHashMap<String, kotlinx.serialization.json.JsonElement>().apply {
                                    put("template_asset_id", JsonPrimitive(templateId))
                                    put("slots", slotsObj)
                                    unknown.forEach { (k, v) -> put(k, v) }
                                },
                            )
                        }
                    } else {
                        val assetId = original.strVal("asset_id")
                        val asset = assetId?.let { findAsset(it) }
                            ?: fail("EDITING_ASSET_NOT_FOUND", "叠加素材不存在：${assetId ?: ""}")
                        if (asset.strVal("type") != "image") fail("EDITING_VALIDATION_FAILED", "贴纸仅支持图片素材")
                    }
                    val rawDuration = payload["duration_ms"]
                    val newDuration = when {
                        rawDuration != null && rawDuration !is JsonNull -> payload.intVal("duration_ms")
                            ?: fail("EDITING_VALIDATION_FAILED", "duration_ms 必须为整数")
                        else -> payload.intVal("end_ms")?.minus(newStart)?.takeIf { it > 0 } ?: oldDuration
                    }
                    if (newDuration <= 0) fail("EDITING_VALIDATION_FAILED", "叠加时长必须大于 0")
                    var nextFit = original.strVal("fit") ?: "contain"
                    if (payload.containsKey("fit")) {
                        val fitElement = payload["fit"]
                        val fitText = (fitElement as? JsonPrimitive)?.takeIf { it.isString }?.content
                        if (fitText == null || fitText !in OverlaySupport.FIT_MODES) {
                            fail("EDITING_VALIDATION_FAILED", "fit 非法：${fitElement?.toString()?.take(40) ?: ""}")
                        }
                        nextFit = fitText
                    }
                    var nextBlend = original.strVal("blend_mode") ?: "normal"
                    if (payload.containsKey("blend_mode")) {
                        val blendElement = payload["blend_mode"]
                        val blendText = (blendElement as? JsonPrimitive)?.takeIf { it.isString }?.content
                        if (blendText == null || blendText !in OverlaySupport.BLEND_MODES) {
                            fail("EDITING_VALIDATION_FAILED", "blend_mode 非法：${blendElement?.toString()?.take(40) ?: ""}")
                        }
                        nextBlend = blendText
                    }
                    val overlayUpdates = LinkedHashMap<String, kotlinx.serialization.json.JsonElement>()
                    overlayUpdates["timeline_start_ms"] = JsonPrimitive(newStart)
                    overlayUpdates["duration_ms"] = JsonPrimitive(newDuration)
                    overlayUpdates["fit"] = JsonPrimitive(nextFit)
                    overlayUpdates["blend_mode"] = JsonPrimitive(nextBlend)
                    if (nextArtText != null) overlayUpdates["art_text"] = nextArtText
                    next = next.withKeys(overlayUpdates)
                } else if (kind == "text") {
                    val text = original.objVal("text") ?: buildJsonObject { put("content", "") }
                    val role = payload.strVal("role") ?: text.strVal("role") ?: "subtitle"
                    if (role !in EditingDocuments.TEXT_ROLES) fail("EDITING_VALIDATION_FAILED", "role 非法：$role")
                    val newContent = payload.strVal("content") ?: payload.strVal("text")
                    if (newContent != null && newContent.isBlank()) fail("EDITING_TEXT_EMPTY", "文字内容不能为空")
                    val newDuration = payload.intVal("duration_ms")
                        ?: payload.intVal("end_ms")?.minus(newStart)?.takeIf { it > 0 }
                        ?: oldDuration
                    if (newDuration <= 0) fail("EDITING_VALIDATION_FAILED", "文字时长必须大于 0")
                    var newText = text.withText("role", role)
                    if (newContent != null) newText = newText.withText("content", newContent)
                    payload.strVal("style_id")?.let { newText = newText.withText("style_id", it) }
                    var style = newText.objVal("style") ?: defaultTextStyle(role)
                    val stylePatchElement = payload["text_style"] ?: payload["style"]
                    val stylePatch: JsonObject = when (stylePatchElement) {
                        null, is kotlinx.serialization.json.JsonNull -> JsonObject(emptyMap())
                        is JsonObject -> stylePatchElement
                        else -> fail("EDITING_OP_INVALID", "text_style 必须为对象")
                    }
                    if (stylePatch.isNotEmpty()) style = TextStyleSupport.mergeStyle(style, stylePatch)
                    payload.objVal("position")?.let { pos ->
                        style = TextStyleSupport.mergeStyle(style, buildJsonObject { put("position", pos) })
                    }
                    newText = newText.withKey("style", style)
                    next = next.withKeys(
                        mapOf(
                            "timeline_start_ms" to JsonPrimitive(newStart),
                            "duration_ms" to JsonPrimitive(newDuration),
                            "text" to newText,
                        ),
                    )
                }
                if (payload.containsKey("transform")) {
                    val candidateDuration = max(1, EditingDocuments.itemDurationMs(next))
                    when (val transformElement = payload["transform"]) {
                        is JsonObject -> {
                            val merged = TransformSupport.mergeTransform(original.objVal("transform"), transformElement)
                            val issues = TransformSupport.validateTransform(merged, candidateDuration, "transform")
                            if (issues.isNotEmpty()) {
                                fail("EDITING_VALIDATION_FAILED", issues.joinToString("；").take(400))
                            }
                            next = next.withKey("transform", merged)
                        }
                        is JsonNull -> next = next.withKey("transform", TransformSupport.defaultTransform())
                        else -> fail("EDITING_OP_INVALID", "transform 必须为对象或 null")
                    }
                }
                payload.boolVal("enabled")?.let { next = next.withKey("enabled", JsonPrimitive(it)) }
                payload.strVal("beat_id")?.let { next = next.withText("beat_id", it) }
                payload.strVal("name")?.let { next = next.withText("name", it.take(200)) }
                val trackTypeNow = track.strVal("type") ?: ""
                val hasFadeUpdate = payload.containsKey("fade_in_ms") || payload.containsKey("fade_out_ms")
                val hasEnvelopeUpdate = payload.containsKey("audio_envelope")
                if ((hasFadeUpdate || hasEnvelopeUpdate) && trackTypeNow != "audio") {
                    fail("EDITING_VALIDATION_FAILED", "淡入淡出/音量包络只能用于音频片段")
                }
                if (payload.containsKey("fade_in_ms")) {
                    val fadeIn = payload.intVal("fade_in_ms")
                        ?: fail("EDITING_VALIDATION_FAILED", "fade_in_ms 必须为整数")
                    if (fadeIn < 0) fail("EDITING_VALIDATION_FAILED", "fade_in_ms 不能为负")
                    next = next.withInt("fade_in_ms", fadeIn)
                }
                if (payload.containsKey("fade_out_ms")) {
                    val fadeOut = payload.intVal("fade_out_ms")
                        ?: fail("EDITING_VALIDATION_FAILED", "fade_out_ms 必须为整数")
                    if (fadeOut < 0) fail("EDITING_VALIDATION_FAILED", "fade_out_ms 不能为负")
                    next = next.withInt("fade_out_ms", fadeOut)
                }
                if (hasEnvelopeUpdate) {
                    when (val envElement = payload["audio_envelope"]) {
                        null, is kotlinx.serialization.json.JsonNull ->
                            next = next.withKey("audio_envelope", kotlinx.serialization.json.JsonNull)
                        is JsonArray -> next = next.withKey("audio_envelope", envElement)
                        else -> fail("EDITING_OP_INVALID", "audio_envelope 必须为数组或 null")
                    }
                }
                val provenance = next.objVal("provenance") ?: buildJsonObject { put("created_by", "agent") }
                next = next.withKey(
                    "provenance",
                    if ((kind == "text" || kind == "overlay") && updatedBy == "user") {
                        provenance.withKeys(mapOf("created_by" to JsonPrimitive("user"), "updated_by" to JsonPrimitive("user")))
                    } else {
                        provenance.withText("updated_by", updatedBy)
                    },
                )
                next = next.withText("updated_at", nowIso)

                val newDuration = EditingDocuments.itemDurationMs(next)
                if (newDuration <= 0) fail("EDITING_VALIDATION_FAILED", "条目时长必须大于 0")
                if (next["transform"] is JsonObject) {
                    TransformSupport.normalizeTransform(next.objVal("transform"), newDuration)?.let { normalized ->
                        next = next.withKey("transform", normalized)
                    }
                }
                val fadeIssues = AudioSupport.validateAudioControls(next, trackTypeNow, newDuration, "clip[$itemId]")
                if (fadeIssues.isNotEmpty()) {
                    fail("EDITING_VALIDATION_FAILED", fadeIssues.joinToString("；").take(400))
                }
                next = normalizeAudio(next, trackTypeNow, newDuration)
                val enabledNext = next.boolVal("enabled") != false
                val replacement = items.toMutableList()
                replacement[index] = next
                val delta = newDuration - oldDuration
                val rippleRequested = payload.boolVal("ripple") == true
                if (rippleRequested && delta != 0 && enabledNext) {
                    for (j in index + 1 until replacement.size) {
                        val item = replacement[j]
                        val shifted = (item.intVal("timeline_start_ms") ?: 0) + delta
                        if (shifted < 0) fail("EDITING_ITEM_OVERLAP", "ripple 后时间线出现负位置")
                        replacement[j] = item.withInt("timeline_start_ms", shifted)
                    }
                }
                if (enabledNext) {
                    val checkTrack = track.withKey("items", JsonArray(replacement))
                    ensureNoOverlap(checkTrack, newStart, newStart + newDuration, ignoreItemId = itemId)
                }
                replacement.sortWith(
                    compareBy<JsonObject>({ it.intVal("timeline_start_ms") ?: 0 }, { it.strVal("id") ?: "" }),
                )
                tracks[trackIndex] = track.withKey("items", JsonArray(replacement))
                if (payload.boolVal("ripple") == true && delta != 0 && (track.strVal("type") ?: "") == "video") {
                    syncSubtitleTrackAfterEdit(tracks, trackIndex, oldStart, oldStart + oldDuration, delta, newStart + newDuration)
                }
                updated = next
                found = true
                break
            }
            if (!found) fail("EDITING_ITEM_NOT_FOUND", "条目不存在：$itemId")
            withTracks(seq, tracks)
        }
        return updated!!
    }

    /** Splits a clip at a timeline position; both halves keep unknown fields and source extras. */
    fun splitItem(itemId: String, atMs: Int, updatedBy: String = "user", linked: Boolean = true): JsonObject {
        val nowIso = TimeUtil.nowIso()
        var leftResult: JsonObject? = null
        mutate { seq ->
            val tracks = tracksOf(seq)
            val located = locateInTracks(tracks, itemId) ?: fail("EDITING_ITEM_NOT_FOUND", "条目不存在：$itemId")
            val original = located.item
            val kind = original.strVal("kind") ?: "clip"
            if (kind != "clip") fail("EDITING_OPERATION_UNSUPPORTED", "只有片段支持分割")
            val groupId = original.strVal("linked_group_id")
            if (groupId != null && !linked) {
                fail("EDITING_LINKED_GROUP_INVALID", "联动片段请按联动方式分割")
            }
            if (linked && groupId != null) {
                val group = LinkedGroupSupport.findGroup(seq, groupId)
                    ?: fail("EDITING_LINKED_GROUP_INVALID", "联动组不存在：$groupId")
                val members = group.arrVal("item_ids")
                    ?.mapNotNull { (it as? JsonPrimitive)?.takeIf { p -> p.isString }?.content } ?: emptyList()
                if (members.size != 2 || itemId !in members) {
                    fail("EDITING_LINKED_GROUP_INVALID", "联动组必须恰好包含两个片段")
                }
                val memberLocs = members.map { id ->
                    locateInTracks(tracks, id) ?: fail("EDITING_ITEM_NOT_FOUND", "条目不存在：$id")
                }
                for (loc in memberLocs) {
                    if (loc.track.objVal("state")?.boolVal("locked") == true) {
                        fail("EDITING_TRACK_LOCKED", "轨道已锁定：${loc.track.strVal("name")}")
                    }
                    if ((loc.item.strVal("kind") ?: "clip") != "clip") {
                        fail("EDITING_LINKED_GROUP_INVALID", "联动组只能包含 clip 片段")
                    }
                }
                val videoLocIndex = memberLocs.indexOfFirst { it.track.strVal("type") == "video" }
                val audioLocIndex = memberLocs.indexOfFirst { it.track.strVal("type") == "audio" }
                if (videoLocIndex < 0 || audioLocIndex < 0) {
                    fail("EDITING_LINKED_GROUP_INVALID", "联动组必须包含一个视频片段和一个音频片段")
                }
                val videoAsset = memberLocs[videoLocIndex].item.objVal("source")?.strVal("asset_id") ?: ""
                val audioAsset = memberLocs[audioLocIndex].item.objVal("source")?.strVal("asset_id") ?: ""
                if (videoAsset != audioAsset) {
                    fail("EDITING_LINKED_GROUP_INVALID", "联动组片段素材不一致")
                }
                val newGroupId = EditingIds.linkedGroup()
                val pairs = memberLocs.map { loc ->
                    splitClipOnTrack(
                        tracks = tracks,
                        trackIndex = loc.trackIndex,
                        itemId = loc.item.strVal("id") ?: "",
                        atMs = atMs,
                        updatedBy = updatedBy,
                        nowIso = nowIso,
                        newLinkedGroupId = newGroupId,
                    )
                }
                val rightByMember = members.mapIndexed { index, id -> id to (pairs[index].second.strVal("id") ?: "") }.toMap()
                val videoRight = pairs[videoLocIndex].second.strVal("id") ?: ""
                val audioRight = pairs[audioLocIndex].second.strVal("id") ?: ""
                val groups = (seq.arrVal("linked_groups") ?: JsonArray(emptyList())).toMutableList()
                groups.add(LinkedGroupSupport.newGroup(newGroupId, videoRight, audioRight, nowIso))
                val remappedTransitions = (seq.arrVal("transitions") ?: JsonArray(emptyList())).mapNotNull { element ->
                    val transition = element as? JsonObject ?: return@mapNotNull null
                    val fromId = transition.strVal("from_item_id")
                    val remapped = rightByMember[fromId]
                    if (remapped != null) transition.withText("from_item_id", remapped) else transition
                }
                val primaryIndex = members.indexOf(itemId)
                leftResult = pairs[primaryIndex].first
                withTracks(
                    seq.withKey("linked_groups", JsonArray(groups))
                        .withKey("transitions", JsonArray(remappedTransitions)),
                    tracks,
                )
            } else {
                val pair = splitClipOnTrack(
                    tracks = tracks,
                    trackIndex = located.trackIndex,
                    itemId = itemId,
                    atMs = atMs,
                    updatedBy = updatedBy,
                    nowIso = nowIso,
                    newLinkedGroupId = null,
                )
                val rightId = pair.second.strVal("id") ?: ""
                val remapped = (seq.arrVal("transitions") ?: JsonArray(emptyList())).mapNotNull { element ->
                    val transition = element as? JsonObject ?: return@mapNotNull null
                    if (transition.strVal("from_item_id") == itemId) {
                        transition.withText("from_item_id", rightId)
                    } else {
                        transition
                    }
                }
                leftResult = pair.first
                withTracks(seq.withKey("transitions", JsonArray(remapped)), tracks)
            }
        }
        return leftResult!!
    }

    private fun splitClipOnTrack(
        tracks: MutableList<JsonObject>,
        trackIndex: Int,
        itemId: String,
        atMs: Int,
        updatedBy: String,
        nowIso: String,
        newLinkedGroupId: String?,
    ): Pair<JsonObject, JsonObject> {
        val track = tracks[trackIndex]
        if (track.objVal("state")?.boolVal("locked") == true) {
            fail("EDITING_TRACK_LOCKED", "轨道已锁定：${track.strVal("name")}")
        }
        val items = (track.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()).toMutableList()
        val idx = items.indexOfFirst { it.strVal("id") == itemId }
        if (idx < 0) fail("EDITING_ITEM_NOT_FOUND", "条目不存在：$itemId")
        val original = items[idx]
        val kind = original.strVal("kind") ?: "clip"
        if (kind != "clip") fail("EDITING_OPERATION_UNSUPPORTED", "只有片段支持分割")
        val start = original.intVal("timeline_start_ms") ?: 0
        val duration = EditingDocuments.itemDurationMs(original)
        val end = start + duration
        if (atMs <= start || atMs >= end) fail("EDITING_SPLIT_POSITION", "播放头不在所选片段内")
        val source = original.objVal("source") ?: fail("EDITING_SOURCE_RANGE", "片段缺少源信息")
        val inMs = source.intVal("in_ms") ?: 0
        val outMs = source.intVal("out_ms") ?: 0
        if (outMs - inMs < 2) fail("EDITING_SOURCE_RANGE", "片段太短，无法分割")
        val speed = (original.doubleVal("speed") ?: 1.0).takeIf { it > 0.0 } ?: 1.0
        val elapsed = atMs - start
        val curveElement = original["speed_curve"]
        val curve = SpeedCurveSupport.parseCurve(curveElement)
        var splitSource = if (curve == null) {
            inMs + (elapsed * speed).roundToInt()
        } else {
            val sourceAt = SpeedCurveSupport.sourcePositionMs(
                inMs, outMs, speed, curve, duration.toDouble(), elapsed.toDouble(),
            )
            sourceAt.roundToInt()
        }
        splitSource = splitSource.coerceIn(inMs + 1, outMs - 1)
        val (leftCurve, rightCurve) = if (curve == null) {
            null to null
        } else {
            SpeedCurveSupport.sliceCurve(curveElement, elapsed.toDouble() / max(1, duration).toDouble())
        }
        val leftDur = itemDurationFrom(inMs, splitSource, speed, leftCurve)
        val rightDur = itemDurationFrom(splitSource, outMs, speed, rightCurve)
        val boundary = start + leftDur
        var left = original.withKeys(
            mapOf(
                "source" to source.withInt("out_ms", splitSource),
                "updated_at" to JsonPrimitive(nowIso),
            ),
        )
        if (curve != null && leftCurve != null) left = left.withKey("speed_curve", leftCurve)
        val originalTransform = original.objVal("transform")
        originalTransform?.let { transform ->
            left = left.withKey(
                "transform",
                TransformSupport.normalizeTransform(transform, leftDur) ?: transform,
            )
        }
        val rightId = EditingIds.item()
        var right = original.withKeys(
            mapOf(
                "id" to JsonPrimitive(rightId),
                "source" to source.withKeys(mapOf("in_ms" to JsonPrimitive(splitSource), "out_ms" to JsonPrimitive(outMs))),
                "timeline_start_ms" to JsonPrimitive(boundary),
                "created_at" to JsonPrimitive(nowIso),
                "updated_at" to JsonPrimitive(nowIso),
                "provenance" to provenanceForUser(original.objVal("provenance"), updatedBy),
            ),
        )
        originalTransform?.let { transform ->
            right = right.withKey(
                "transform",
                TransformSupport.sliceTransform(transform, elapsed, rightDur) ?: transform,
            )
        }
        if (curve != null && rightCurve != null) right = right.withKey("speed_curve", rightCurve)
        right = rewriteEffectIds(right)
        if (newLinkedGroupId != null) {
            right = right.withKey("linked_group_id", JsonPrimitive(newLinkedGroupId))
        } else {
            right = JsonObject(right.filterKeys { it != "linked_group_id" })
        }
        val trackType = track.strVal("type") ?: ""
        if (trackType == "audio") {
            val (leftFades, rightFades) = AudioSupport.splitFades(
                original.intVal("fade_in_ms") ?: 0,
                original.intVal("fade_out_ms") ?: 0,
                leftDur,
                rightDur,
            )
            left = left.withInt("fade_in_ms", leftFades.first).withInt("fade_out_ms", leftFades.second)
            right = right.withInt("fade_in_ms", rightFades.first).withInt("fade_out_ms", rightFades.second)
            val envElement = original["audio_envelope"]
            if (envElement != null && envElement !is JsonNull) {
                val (leftEnv, rightEnv) = AudioSupport.sliceEnvelope(
                    envElement,
                    splitMs = leftDur,
                    leftDurationMs = leftDur,
                    rightDurationMs = rightDur,
                    originalDurationMs = duration,
                )
                left = if (leftEnv == null) left.withKey("audio_envelope", JsonNull) else left.withKey("audio_envelope", leftEnv)
                right = if (rightEnv == null) right.withKey("audio_envelope", JsonNull) else right.withKey("audio_envelope", rightEnv)
            }
        }
        val leftNorm = normalizeAudio(left, trackType, leftDur)
        val rightNorm = normalizeAudio(right, trackType, rightDur)
        val totalDelta = leftDur + rightDur - duration
        val replacement = items.toMutableList()
        replacement[idx] = leftNorm
        replacement.add(idx + 1, rightNorm)
        if (totalDelta != 0) {
            for (j in idx + 2 until replacement.size) {
                val other = replacement[j]
                val otherStart = other.intVal("timeline_start_ms") ?: 0
                if (otherStart >= end) {
                    replacement[j] = other.withInt("timeline_start_ms", max(0, otherStart + totalDelta))
                }
            }
        }
        replacement.sortWith(compareBy<JsonObject>({ it.intVal("timeline_start_ms") ?: 0 }, { it.strVal("id") ?: "" }))
        tracks[trackIndex] = track.withKey("items", JsonArray(replacement))
        if (totalDelta != 0 && trackType == "video") {
            syncSubtitleTrackAfterEdit(tracks, trackIndex, start, end, totalDelta, end + totalDelta)
        }
        return leftNorm to rightNorm
    }

    /**
     * Trims a clip's source range. The handle being dragged follows the pointer while the opposite
     * edge stays pinned: left-edge trims keep the clip's right edge fixed (start + source in move),
     * right-edge trims keep the start fixed (source out moves). On the main video track with ripple
     * enabled, following clips and system subtitles shift so the main track stays contiguous:
     * shrinking from the left compacts every clip from the trimmed one onward leftwards, while
     * shrinking/growing from the right ripples following clips by the duration delta. Extending from
     * the left may only fill an existing gap (never crossing the previous clip or the source start).
     */
    fun trimClip(
        itemId: String,
        sourceInMs: Int? = null,
        sourceOutMs: Int? = null,
        updatedBy: String = "user",
        ripple: Boolean = true,
        edge: String? = null,
        timelineDurationMs: Int? = null,
    ): JsonObject {
        val beforeDoc = doc
        val originalLocated = locateInDoc(beforeDoc, itemId)
        val original = originalLocated?.item
        val result = trimClipInternal(itemId, sourceInMs, sourceOutMs, updatedBy, ripple, edge, timelineDurationMs)
        if (original != null && (original.strVal("kind") ?: "clip") == "clip" && original.strVal("linked_group_id") != null) {
            val primaryOnVideo = originalLocated?.track?.strVal("type") == "video"
            try {
                mirrorLinkedPartner(beforeDoc, original, result, updatedBy, ripple && primaryOnVideo)
            } catch (error: Exception) {
                doc = beforeDoc
                throw error
            }
        }
        return result
    }

    private fun trimClipInternal(
        itemId: String,
        sourceInMs: Int? = null,
        sourceOutMs: Int? = null,
        updatedBy: String = "user",
        ripple: Boolean = true,
        edge: String? = null,
        timelineDurationMs: Int? = null,
    ): JsonObject {
        val nowIso = TimeUtil.nowIso()
        var result: JsonObject? = null
        mutate { seq ->
            val tracks = tracksOf(seq)
            val mainVideoIndex = tracks.indexOfFirst { it.strVal("type") == "video" }
            var handled = false
            for (ti in tracks.indices) {
                val track = tracks[ti]
                val items = (track.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()).toMutableList()
                val idx = items.indexOfFirst { it.strVal("id") == itemId }
                if (idx < 0) continue
                if (track.objVal("state")?.boolVal("locked") == true) {
                    fail("EDITING_TRACK_LOCKED", "轨道已锁定：${track.strVal("name")}")
                }
                val original = items[idx]
                val kind = original.strVal("kind") ?: "clip"
                if (kind == "overlay") {
                    val oldStart = original.intVal("timeline_start_ms") ?: 0
                    val oldDuration = EditingDocuments.itemDurationMs(original)
                    val oldEnd = oldStart + oldDuration
                    val wantsLeft = edge == "left" || (edge == null && sourceInMs != null && sourceOutMs == null)
                    val requestedDuration = if (wantsLeft) {
                        timelineDurationMs ?: sourceInMs?.let { oldDuration - max(0, it) }
                            ?: fail("EDITING_OP_INVALID", "叠加左侧裁剪缺少 duration_ms 或 in_ms")
                    } else {
                        timelineDurationMs ?: sourceOutMs
                            ?: fail("EDITING_OP_INVALID", "叠加右侧裁剪缺少 duration_ms 或 out_ms")
                    }
                    if (requestedDuration <= 0) fail("EDITING_SOURCE_RANGE", "叠加时长必须大于 0")
                    val newStart = if (wantsLeft) oldEnd - requestedDuration else oldStart
                    if (newStart < 0) fail("EDITING_VALIDATION_FAILED", "timeline_start_ms 不能为负")
                    ensureNoOverlap(track, newStart, newStart + requestedDuration, ignoreItemId = itemId)
                    var nextOverlay = original.withKeys(
                        mapOf(
                            "timeline_start_ms" to JsonPrimitive(newStart),
                            "duration_ms" to JsonPrimitive(requestedDuration),
                        ),
                    )
                    nextOverlay = nextOverlay.withKey(
                        "provenance",
                        provenanceForUser(nextOverlay.objVal("provenance"), updatedBy),
                    )
                    val overlayTransform = nextOverlay.objVal("transform")
                    if (overlayTransform != null) {
                        TransformSupport.normalizeTransform(overlayTransform, requestedDuration)?.let { normalized ->
                            nextOverlay = nextOverlay.withKey("transform", normalized)
                        }
                    }
                    nextOverlay = nextOverlay.withText("updated_at", nowIso)
                    items[idx] = nextOverlay
                    items.sortWith(compareBy<JsonObject>({ it.intVal("timeline_start_ms") ?: 0 }, { it.strVal("id") ?: "" }))
                    tracks[ti] = track.withKey("items", JsonArray(items))
                    result = nextOverlay
                    handled = true
                    break
                }
                if (kind != "clip") fail("EDITING_OPERATION_UNSUPPORTED", "只有片段或叠加支持裁剪")
                val source = original.objVal("source") ?: JsonObject(emptyMap())
                val assetId = source.strVal("asset_id") ?: ""
                val asset = findAsset(assetId) ?: fail("EDITING_ASSET_NOT_FOUND", "素材不存在：$assetId")
                val trackType = track.strVal("type") ?: ""
                val isImage = asset.strVal("type") == "image"
                val isMainTrack = ripple && ti == mainVideoIndex
                val speed = (original.doubleVal("speed") ?: 1.0).takeIf { it > 0.0 } ?: 1.0
                val curveElement = original["speed_curve"]
                val effectiveSpeed = SpeedCurveSupport.effectiveSpeed(speed, curveElement)
                val oldStart = original.intVal("timeline_start_ms") ?: 0
                val oldDuration = EditingDocuments.itemDurationMs(original)
                val oldEnd = oldStart + oldDuration
                val oldIn = source.intVal("in_ms") ?: 0
                val oldOut = source.intVal("out_ms") ?: 0
                val wantsLeft = edge == "left" || (edge == null && sourceInMs != null && sourceOutMs == null)
                var next: JsonObject
                var newStart = oldStart
                var shiftFollowing = 0
                var subtitleSync: String? = null
                var subtitleShift = 0
                var subtitleNewEnd = oldEnd

                fun previousEnd(): Int = items.take(idx)
                    .filter { it.boolVal("enabled") != false }
                    .maxOfOrNull { (it.intVal("timeline_start_ms") ?: 0) + EditingDocuments.itemDurationMs(it) } ?: 0

                if (isImage) {
                    val requestedDuration = timelineDurationMs
                        ?: when {
                            wantsLeft && sourceInMs != null -> oldDuration - max(0, sourceInMs)
                            sourceOutMs != null -> sourceOutMs
                            else -> fail("EDITING_OP_INVALID", "图片裁剪缺少 duration_ms")
                        }
                    if (requestedDuration <= 0) fail("EDITING_SOURCE_RANGE", "片段时长必须大于 0")
                    val newOut = max(1, floor(requestedDuration * effectiveSpeed).toInt())
                    val actualDuration = itemDurationFrom(0, newOut, speed, curveElement)
                    next = original.withKeys(
                        mapOf(
                            "source" to source.withKeys(
                                mapOf(
                                    "asset_id" to JsonPrimitive(assetId),
                                    "in_ms" to JsonPrimitive(0),
                                    "out_ms" to JsonPrimitive(newOut),
                                ),
                            ),
                            "timeline_start_ms" to JsonPrimitive(oldStart),
                        ),
                    )
                    if (wantsLeft) {
                        val desiredStart = oldEnd - actualDuration
                        if (isMainTrack && desiredStart >= oldStart) {
                            val shift = desiredStart - oldStart
                            shiftFollowing = -shift
                            subtitleSync = "left"
                            subtitleShift = shift
                            subtitleNewEnd = oldEnd - shift
                        } else {
                            val prevEnd = previousEnd()
                            if (desiredStart < prevEnd) {
                                fail("EDITING_ITEM_OVERLAP", "左侧空间不足：不能越过前一片段（${prevEnd} ms）")
                            }
                            if (desiredStart < 0) fail("EDITING_VALIDATION_FAILED", "timeline_start_ms 不能为负")
                            newStart = desiredStart
                            next = next.withInt("timeline_start_ms", newStart)
                            if (!isMainTrack) ensureNoOverlap(track, newStart, newStart + actualDuration, ignoreItemId = itemId)
                        }
                    } else {
                        val delta = actualDuration - oldDuration
                        if (isMainTrack && delta != 0) {
                            shiftFollowing = delta
                            subtitleSync = "right"
                            subtitleShift = delta
                            subtitleNewEnd = oldStart + actualDuration
                        } else if (!isMainTrack) {
                            ensureNoOverlap(track, oldStart, oldStart + actualDuration, ignoreItemId = itemId)
                        }
                    }
                    next = normalizeAudio(next, trackType, actualDuration)
                } else {
                    val known = assetDurationMs(asset)
                    if (wantsLeft) {
                        val requestedIn = sourceInMs
                            ?: if (timelineDurationMs != null) oldOut - ceil(timelineDurationMs * effectiveSpeed).toInt() else null
                            ?: fail("EDITING_OP_INVALID", "左侧裁剪缺少 in_ms")
                        if (requestedIn < 0) fail("EDITING_SOURCE_RANGE", "source_in_ms 不能为负")
                        if (requestedIn >= oldOut) fail("EDITING_SOURCE_RANGE", "裁剪后片段时长必须大于 0")
                        if (known != null && oldOut > known) fail("EDITING_SOURCE_RANGE", "源出点 ${oldOut} ms 超过素材时长 $known ms")
                        val newIn = requestedIn
                        val newDur = itemDurationFrom(newIn, oldOut, speed, curveElement)
                        val desiredStart = oldEnd - newDur
                        next = original.withKeys(
                            mapOf(
                                "source" to source.withKeys(
                                    mapOf(
                                        "asset_id" to JsonPrimitive(assetId),
                                        "in_ms" to JsonPrimitive(newIn),
                                        "out_ms" to JsonPrimitive(oldOut),
                                    ),
                                ),
                                "timeline_start_ms" to JsonPrimitive(oldStart),
                            ),
                        )
                        if (isMainTrack) {
                            if (desiredStart >= oldStart) {
                                val shift = desiredStart - oldStart
                                shiftFollowing = -shift
                                subtitleSync = "left"
                                subtitleShift = shift
                                subtitleNewEnd = oldEnd - shift
                            } else {
                                val prevEnd = previousEnd()
                                if (desiredStart < prevEnd) {
                                    fail("EDITING_ITEM_OVERLAP", "左侧空间不足：不能越过前一片段（${prevEnd} ms）")
                                }
                                if (desiredStart < 0) fail("EDITING_VALIDATION_FAILED", "timeline_start_ms 不能为负")
                                newStart = desiredStart
                                next = next.withInt("timeline_start_ms", newStart)
                            }
                        } else {
                            if (desiredStart < 0) fail("EDITING_VALIDATION_FAILED", "timeline_start_ms 不能为负")
                            ensureNoOverlap(track, desiredStart, oldEnd, ignoreItemId = itemId)
                            newStart = desiredStart
                            next = next.withInt("timeline_start_ms", newStart)
                        }
                        next = normalizeAudio(next, trackType, newDur)
                    } else {
                        val requestedOut = sourceOutMs
                            ?: if (timelineDurationMs != null) oldIn + ceil(timelineDurationMs * effectiveSpeed).toInt() else null
                            ?: fail("EDITING_OP_INVALID", "右侧裁剪缺少 out_ms")
                        if (requestedOut <= oldIn) fail("EDITING_SOURCE_RANGE", "source_out_ms 必须大于 source_in_ms")
                        if (known != null && requestedOut > known) fail("EDITING_SOURCE_RANGE", "源出点 $requestedOut ms 超过素材时长 $known ms")
                        val newOut = requestedOut
                        val newDur = itemDurationFrom(oldIn, newOut, speed, curveElement)
                        val delta = newDur - oldDuration
                        next = original.withKeys(
                            mapOf(
                                "source" to source.withKeys(
                                    mapOf(
                                        "asset_id" to JsonPrimitive(assetId),
                                        "in_ms" to JsonPrimitive(oldIn),
                                        "out_ms" to JsonPrimitive(newOut),
                                    ),
                                ),
                                "timeline_start_ms" to JsonPrimitive(oldStart),
                            ),
                        )
                        if (isMainTrack && delta != 0) {
                            shiftFollowing = delta
                            subtitleSync = "right"
                            subtitleShift = delta
                            subtitleNewEnd = oldStart + newDur
                        } else if (!isMainTrack) {
                            ensureNoOverlap(track, oldStart, oldStart + newDur, ignoreItemId = itemId)
                        }
                        next = normalizeAudio(next, trackType, newDur)
                    }
                }
                if (next["transform"] is JsonObject) {
                    val clipDuration = max(1, EditingDocuments.itemDurationMs(next))
                    TransformSupport.normalizeTransform(next.objVal("transform"), clipDuration)?.let { normalized ->
                        next = next.withKey("transform", normalized)
                    }
                }
                next = next.withKey("provenance", provenanceForUser(next.objVal("provenance"), updatedBy))
                next = next.withText("updated_at", nowIso)
                items[idx] = next
                if (shiftFollowing != 0) {
                    for (j in idx + 1 until items.size) {
                        val other = items[j]
                        val otherStart = other.intVal("timeline_start_ms") ?: 0
                        val shifted = otherStart + shiftFollowing
                        if (shifted < 0) fail("EDITING_ITEM_OVERLAP", "ripple 后时间线出现负位置")
                        items[j] = other.withInt("timeline_start_ms", shifted)
                    }
                }
                items.sortWith(compareBy<JsonObject>({ it.intVal("timeline_start_ms") ?: 0 }, { it.strVal("id") ?: "" }))
                tracks[ti] = track.withKey("items", JsonArray(items))
                when (subtitleSync) {
                    "left" -> {
                        if (subtitleShift > 0) syncSubtitleTrackAfterLeftTrim(tracks, ti, oldStart, subtitleShift)
                    }
                    "right" -> {
                        if (subtitleShift != 0) syncSubtitleTrackAfterEdit(tracks, ti, oldStart, oldEnd, subtitleShift, subtitleNewEnd)
                    }
                }
                result = next
                handled = true
                break
            }
            if (!handled) fail("EDITING_ITEM_NOT_FOUND", "条目不存在：$itemId")
            withTracks(seq, tracks)
        }
        return result!!
    }

    fun setSpeed(itemId: String, speed: Double, updatedBy: String = "user"): JsonObject {
        val payload = buildJsonObject {
            put("speed", speed)
            put("ripple", true)
        }
        return updateItem(itemId, payload, updatedBy)
    }

    /** Atomically updates base speed and/or speed curve (null clears the curve) with ripple. */
    fun setPlayback(
        itemId: String,
        speed: Double?,
        speedCurve: JsonElement?,
        hasSpeedCurve: Boolean,
        updatedBy: String = "user",
    ): JsonObject {
        val payload = buildJsonObject {
            if (speed != null) put("speed", speed)
            if (hasSpeedCurve) put("speed_curve", speedCurve ?: JsonNull)
            put("ripple", true)
        }
        return updateItem(itemId, payload, updatedBy)
    }

    /**
     * P9 audio controls: atomically sets volume/muted, fade in/out, audio_envelope (array or null)
     * and audio_gain while preserving unknown fields. Audio-track clips keep the P5 two-point
     * constant envelope mirror in sync; custom envelopes are treated as absolute automation and
     * shifted when the legacy volume slider changes.
     */
    fun setAudio(
        itemId: String,
        volume: Double? = null,
        muted: Boolean? = null,
        updatedBy: String = "user",
        fadeInMs: Int? = null,
        fadeOutMs: Int? = null,
        envelope: JsonElement? = null,
        hasEnvelope: Boolean = false,
        audioGainDb: Double? = null,
        hasAudioGain: Boolean = false,
    ): JsonObject {
        if (volume != null && (!volume.isFinite() || volume < 0.0 || volume > 1.0)) {
            fail("EDITING_VALIDATION_FAILED", "音量需在 0–1")
        }
        if (fadeInMs != null && fadeInMs < 0) fail("EDITING_VALIDATION_FAILED", "fade_in_ms 不能为负")
        if (fadeOutMs != null && fadeOutMs < 0) fail("EDITING_VALIDATION_FAILED", "fade_out_ms 不能为负")
        if (audioGainDb != null && (!audioGainDb.isFinite() || audioGainDb < -60.0 || audioGainDb > 12.0)) {
            fail("EDITING_VALIDATION_FAILED", "音频增益需在 -60..12 dB")
        }
        var result: JsonObject? = null
        mutate { seq ->
            val tracks = tracksOf(seq)
            var handled = false
            for (ti in tracks.indices) {
                val track = tracks[ti]
                val trackType = track.strVal("type") ?: ""
                val items = (track.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()).toMutableList()
                val idx = items.indexOfFirst { it.strVal("id") == itemId }
                if (idx < 0) continue
                if (track.objVal("state")?.boolVal("locked") == true) fail("EDITING_TRACK_LOCKED", "轨道已锁定")
                val original = items[idx]
                if ((original.strVal("kind") ?: "clip") != "clip") fail("EDITING_OPERATION_UNSUPPORTED", "只有片段支持音量设置")
                if (trackType != "audio" && (fadeInMs != null || fadeOutMs != null || hasEnvelope)) {
                    fail("EDITING_VALIDATION_FAILED", "淡入淡出/音量包络只能用于音频片段")
                }
                val duration = EditingDocuments.itemDurationMs(original)
                val (oldVolume, oldMuted) = EditingDocuments.audioState(original)
                val newVolume = (volume ?: oldVolume).coerceIn(0.0, 1.0)
                val newMuted = muted ?: oldMuted
                var next = original.withKey(
                    "audio",
                    buildJsonObject {
                        put("volume", newVolume)
                        put("muted", newMuted)
                    },
                )
                if (fadeInMs != null) next = next.withInt("fade_in_ms", fadeInMs)
                if (fadeOutMs != null) next = next.withInt("fade_out_ms", fadeOutMs)
                val nextFadeIn = next.intVal("fade_in_ms") ?: 0
                val nextFadeOut = next.intVal("fade_out_ms") ?: 0
                if (nextFadeIn + nextFadeOut > duration) {
                    fail("EDITING_VALIDATION_FAILED", "音频淡入淡出之和超过片段时长")
                }
                val existingEnv = next["audio_envelope"]
                val legacyEnvelope = existingEnv == null || existingEnv is JsonNull ||
                    AudioSupport.isConstantLegacyEnvelope(existingEnv, oldVolume, oldMuted, duration) ||
                    AudioSupport.isConstantLegacyEnvelope(existingEnv, oldVolume, false, duration) ||
                    AudioSupport.isConstantLegacyEnvelope(existingEnv, oldVolume, true, duration)
                if (!hasEnvelope && trackType == "audio" && (volume != null || muted != null) && legacyEnvelope) {
                    next = next.withKey(
                        "audio_envelope",
                        EditingDocuments.audioEnvelopeJson(duration, if (newMuted) 0.0 else newVolume),
                    )
                }
                if (hasEnvelope) {
                    when (val envElement = envelope) {
                        null, is JsonNull -> next = next.withKey("audio_envelope", JsonNull)
                        is JsonArray -> {
                            val issues = AudioSupport.validateEnvelope(envElement, duration, "audio_envelope")
                            if (issues.isNotEmpty()) fail("EDITING_VALIDATION_FAILED", issues.joinToString("；").take(400))
                            next = next.withKey("audio_envelope", envElement)
                        }
                        else -> fail("EDITING_OP_INVALID", "audio_envelope 必须为数组或 null")
                    }
                } else if (trackType == "audio" && volume != null && kotlin.math.abs(newVolume - oldVolume) > 1e-9) {
                    val envElement = next["audio_envelope"]
                    if (!legacyEnvelope && envElement is JsonArray) {
                        fun volDb(v: Double): Double = if (v <= 0.0001) -60.0 else 20.0 * kotlin.math.log10(v)
                        val deltaDb = volDb(newVolume) - volDb(oldVolume)
                        val shifted = envElement.mapNotNull { it as? JsonObject }.map { point ->
                            val gain = ((point.doubleVal("gain_db") ?: 0.0) + deltaDb).coerceIn(-60.0, 0.0)
                            point.withKeys(mapOf("gain_db" to JsonPrimitive(gain)))
                        }
                        next = next.withKey("audio_envelope", JsonArray(shifted))
                    }
                }
                if (hasAudioGain) {
                    next = AudioSupport.applyAudioGain(next, audioGainDb)
                }
                next = next.withKey("provenance", provenanceForUser(next.objVal("provenance"), updatedBy))
                next = next.withText("updated_at", TimeUtil.nowIso())
                val envIssues = AudioSupport.validateEnvelope(next["audio_envelope"], duration, "audio_envelope")
                if (envIssues.isNotEmpty()) fail("EDITING_VALIDATION_FAILED", envIssues.joinToString("；").take(400))
                next = normalizeAudio(next, trackType, duration)
                items[idx] = next
                tracks[ti] = track.withKey("items", JsonArray(items))
                result = next
                handled = true
                break
            }
            if (!handled) fail("EDITING_ITEM_NOT_FOUND", "条目不存在：$itemId")
            withTracks(seq, tracks)
        }
        return result!!
    }

    /** Adds a P6 color filter to a clip as a static item.effects[] entry with catalog defaults. */
    // --- P12 transitions ---------------------------------------------------------------------

    private fun locateItem(tracks: List<JsonObject>, itemId: String): Pair<Int, JsonObject>? {
        for ((index, track) in tracks.withIndex()) {
            val item = (track.arrVal("items") ?: JsonArray(emptyList()))
                .mapNotNull { it as? JsonObject }
                .firstOrNull { it.strVal("id") == itemId }
            if (item != null) return index to item
        }
        return null
    }

    private fun validateTransitionCandidate(
        seq: JsonObject,
        tracks: List<JsonObject>,
        candidate: JsonObject,
        ignoreId: String? = null,
    ) {
        val issues = ArrayList<String>(TransitionSupport.validateShape(candidate, "transition"))
        val trackId = candidate.strVal("track_id") ?: ""
        val track = tracks.firstOrNull { it.strVal("id") == trackId }
        if (track == null) {
            issues.add("转场引用的轨道不存在：$trackId")
        }
        val fromLocated = locateItem(tracks, candidate.strVal("from_item_id") ?: "")
        val toLocated = locateItem(tracks, candidate.strVal("to_item_id") ?: "")
        if (fromLocated == null || toLocated == null) {
            issues.add("转场引用的片段不存在")
        } else {
            val fromTrack = tracks[fromLocated.first]
            val toTrack = tracks[toLocated.first]
            val from = fromLocated.second
            val to = toLocated.second
            if ((from.strVal("kind") ?: "clip") != "clip" || (to.strVal("kind") ?: "clip") != "clip") {
                issues.add("转场两端必须是片段")
            }
            if (fromTrack.strVal("id") != toTrack.strVal("id") || fromTrack.strVal("id") != trackId) {
                issues.add("转场两端必须在同一轨道")
            }
            val fromStart = from.intVal("timeline_start_ms") ?: 0
            val fromDuration = EditingDocuments.itemDurationMs(from)
            val fromEnd = fromStart + fromDuration
            val toStart = to.intVal("timeline_start_ms") ?: 0
            val toDuration = EditingDocuments.itemDurationMs(to)
            if (fromEnd != toStart) issues.add("转场两端必须首尾相接")
            val duration = candidate.intVal("duration_ms") ?: 0
            if (duration > fromDuration || duration > toDuration) {
                issues.add("转场时长不能超过相邻片段时长")
            }
            for (element in seq.arrVal("transitions") ?: JsonArray(emptyList())) {
                val existing = element as? JsonObject ?: continue
                if (existing.strVal("id") == ignoreId) continue
                if (
                    existing.strVal("from_item_id") == candidate.strVal("from_item_id") &&
                    existing.strVal("to_item_id") == candidate.strVal("to_item_id")
                ) {
                    issues.add("同一对切点只能有一个转场")
                    break
                }
            }
        }
        if (issues.isNotEmpty()) fail("EDITING_VALIDATION_FAILED", issues.joinToString("；").take(400))
    }

    fun addTransition(
        fromItemId: String,
        toItemId: String,
        type: String? = null,
        durationMs: Int? = null,
        alignment: String? = null,
        params: JsonObject? = null,
        trackId: String? = null,
        updatedBy: String = "user",
    ): JsonObject {
        val nowIso = TimeUtil.nowIso()
        var created: JsonObject? = null
        mutate { seq ->
            val tracks = tracksOf(seq)
            val fromLocated = locateItem(tracks, fromItemId) ?: fail("EDITING_ITEM_NOT_FOUND", "条目不存在：$fromItemId")
            val toLocated = locateItem(tracks, toItemId) ?: fail("EDITING_ITEM_NOT_FOUND", "条目不存在：$toItemId")
            if (fromLocated.first != toLocated.first) fail("EDITING_VALIDATION_FAILED", "转场两端必须在同一轨道")
            val track = tracks[fromLocated.first]
            if (track.strVal("id") != (trackId ?: track.strVal("id"))) {
                fail("EDITING_VALIDATION_FAILED", "转场两端必须在同一轨道")
            }
            if (track.objVal("state")?.boolVal("locked") == true) fail("EDITING_TRACK_LOCKED", "轨道已锁定")
            val trackType = track.strVal("type") ?: ""
            val resolvedType = type ?: TransitionSupport.defaultTypeForTrack(trackType)
            val spec = TransitionSupport.specFor(resolvedType)
                ?: fail("EDITING_VALIDATION_FAILED", "不支持的转场类型：$resolvedType")
            if (trackType !in spec.trackTypes) {
                fail("EDITING_VALIDATION_FAILED", "转场 $resolvedType 不能用在 $trackType 轨")
            }
            val resolvedDuration = durationMs ?: spec.defaultDurationMs
            val resolvedAlignment = alignment ?: spec.defaultAlignment
            if (params != null) {
                val paramIssues = ArrayList<String>()
                TransitionSupport.validateShape(
                    buildJsonObject {
                        put("id", "trn_000000000000")
                        put("track_id", track.strVal("id") ?: "")
                        put("from_item_id", fromItemId)
                        put("to_item_id", toItemId)
                        put("type", resolvedType)
                        put("duration_ms", resolvedDuration)
                        put("alignment", resolvedAlignment)
                        put("params", params)
                        put("created_at", nowIso)
                    },
                    "transition",
                ).forEach { issue -> if (issue.contains("params")) paramIssues.add(issue) }
                if (paramIssues.isNotEmpty()) fail("EDITING_VALIDATION_FAILED", paramIssues.joinToString("；").take(400))
            }
            val candidate = buildJsonObject {
                put("id", EditingIds.transition())
                put("track_id", track.strVal("id") ?: "")
                put("from_item_id", fromItemId)
                put("to_item_id", toItemId)
                put("type", resolvedType)
                put("duration_ms", resolvedDuration)
                put("alignment", resolvedAlignment)
                put("params", TransitionSupport.normalizeParams(resolvedType, params))
                put("created_at", nowIso)
            }
            validateTransitionCandidate(seq, tracks, candidate)
            val list = (seq.arrVal("transitions") ?: JsonArray(emptyList())).toMutableList()
            list.add(candidate)
            created = candidate
            seq.withKey("transitions", JsonArray(list))
        }
        return created!!
    }

    fun updateTransition(
        transitionId: String,
        type: String? = null,
        durationMs: Int? = null,
        alignment: String? = null,
        params: JsonObject? = null,
        updatedBy: String = "user",
    ): JsonObject {
        var updated: JsonObject? = null
        mutate { seq ->
            val tracks = tracksOf(seq)
            val list = (seq.arrVal("transitions") ?: JsonArray(emptyList())).toMutableList()
            val index = list.indexOfFirst { (it as? JsonObject)?.strVal("id") == transitionId }
            if (index < 0) fail("EDITING_TRANSITION_NOT_FOUND", "转场不存在：$transitionId")
            val existing = list[index] as JsonObject
            val track = tracks.firstOrNull { it.strVal("id") == existing.strVal("track_id") }
            if (track?.objVal("state")?.boolVal("locked") == true) fail("EDITING_TRACK_LOCKED", "轨道已锁定")
            val resolvedType = type ?: existing.strVal("type") ?: ""
            val spec = TransitionSupport.specFor(resolvedType)
                ?: fail("EDITING_VALIDATION_FAILED", "不支持的转场类型：$resolvedType")
            val resolvedDuration = durationMs ?: existing.intVal("duration_ms") ?: spec.defaultDurationMs
            val resolvedAlignment = alignment ?: existing.strVal("alignment") ?: spec.defaultAlignment
            val existingParams = existing.objVal("params") ?: JsonObject(emptyMap())
            val rawParams = when {
                params != null -> params
                type != null && type != existing.strVal("type") -> JsonObject(emptyMap())
                else -> existingParams
            }
            val candidate = existing.withKeys(
                mapOf(
                    "type" to JsonPrimitive(resolvedType),
                    "duration_ms" to JsonPrimitive(resolvedDuration),
                    "alignment" to JsonPrimitive(resolvedAlignment),
                    "params" to TransitionSupport.normalizeParams(resolvedType, rawParams),
                ),
            )
            validateTransitionCandidate(seq, tracks, candidate, ignoreId = transitionId)
            list[index] = candidate
            updated = candidate
            seq.withKey("transitions", JsonArray(list))
        }
        return updated!!
    }

    fun removeTransition(transitionId: String): JsonObject {
        var removed: JsonObject? = null
        mutate { seq ->
            val list = (seq.arrVal("transitions") ?: JsonArray(emptyList())).toMutableList()
            val index = list.indexOfFirst { (it as? JsonObject)?.strVal("id") == transitionId }
            if (index < 0) fail("EDITING_TRANSITION_NOT_FOUND", "转场不存在：$transitionId")
            removed = list.removeAt(index) as JsonObject
            seq.withKey("transitions", JsonArray(list))
        }
        return removed!!
    }

    fun addFilter(itemId: String, type: String, updatedBy: String = "user"): JsonObject {
        val spec = FilterCatalog.colorFilter(type)
            ?: fail("EDITING_FILTER_UNSUPPORTED", "不支持的滤镜：$type")
        return editItemEffects(itemId, updatedBy) { _, target, effects ->
            if (!FilterCatalog.targetAllowed(type, target)) {
                fail("EDITING_FILTER_TARGET_INVALID", "滤镜「${spec.label}」只能用于视频片段")
            }
            if (effects.any { it.strVal("type") == type }) {
                fail("EDITING_FILTER_EXISTS", "片段已添加「${spec.label}」")
            }
            val params = buildJsonObject {
                for (param in spec.params) {
                    put(param.name, buildJsonObject {
                        put("mode", "static")
                        put("value", JsonPrimitive(param.default))
                    })
                }
            }
            effects.add(
                buildJsonObject {
                    put("id", EditingIds.effect())
                    put("type", type)
                    put("enabled", true)
                    put("params", params)
                },
            )
        }
    }

    /** Updates one P6 filter's enabled flag and/or numeric static params. */
    fun updateFilter(
        itemId: String,
        effectId: String,
        enabled: Boolean? = null,
        params: Map<String, Double>? = null,
        updatedBy: String = "user",
    ): JsonObject {
        if (enabled == null && params == null) fail("EDITING_OP_INVALID", "缺少 enabled 或 params")
        return editItemEffects(itemId, updatedBy) { _, target, effects ->
            val index = effects.indexOfFirst { it.strVal("id") == effectId }
            if (index < 0) fail("EDITING_FILTER_NOT_FOUND", "滤镜不存在：$effectId")
            val effect = effects[index]
            val type = effect.strVal("type") ?: ""
            val spec = FilterCatalog.colorFilter(type)
                ?: fail("EDITING_FILTER_UNSUPPORTED", "暂不支持在手机上调整该滤镜：$type")
            if (!FilterCatalog.targetAllowed(type, target)) {
                fail("EDITING_FILTER_TARGET_INVALID", "滤镜「${spec.label}」只能用于视频片段")
            }
            val nextParams = (effect.objVal("params") ?: JsonObject(emptyMap())).toMutableMap()
            params?.forEach { (name, value) ->
                val definition = spec.param(name)
                    ?: fail("EDITING_OP_INVALID", "滤镜「${spec.label}」不支持参数 $name")
                if (!value.isFinite() || value < definition.min || value > definition.max) {
                    fail(
                        "EDITING_VALIDATION_FAILED",
                        "参数「${definition.label}」需在 ${formatBound(definition.min)}–${formatBound(definition.max)} 之间",
                    )
                }
                nextParams[name] = buildJsonObject {
                    put("mode", "static")
                    put("value", JsonPrimitive(value))
                }
            }
            effects[index] = effect.withKeys(
                mapOf(
                    "enabled" to JsonPrimitive(enabled ?: effect.boolVal("enabled") ?: true),
                    "params" to JsonObject(nextParams),
                ),
            )
        }
    }

    /** Removes one filter effect from a clip. */
    fun removeFilter(itemId: String, effectId: String, updatedBy: String = "user"): JsonObject {
        return editItemEffects(itemId, updatedBy) { _, _, effects ->
            val index = effects.indexOfFirst { it.strVal("id") == effectId }
            if (index < 0) fail("EDITING_FILTER_NOT_FOUND", "滤镜不存在：$effectId")
            effects.removeAt(index)
        }
    }

    private fun formatBound(value: Double): String =
        if (value == value.toLong().toDouble()) value.toLong().toString() else value.toString()

    /** Shared item.effects[] mutation: checks track lock, preserves unknown fields and bumps timestamps. */
    private fun editItemEffects(
        itemId: String,
        updatedBy: String,
        edit: (JsonObject, String, MutableList<JsonObject>) -> Unit,
    ): JsonObject {
        val nowIso = TimeUtil.nowIso()
        var result: JsonObject? = null
        mutate { seq ->
            val tracks = tracksOf(seq)
            var handled = false
            for (ti in tracks.indices) {
                val track = tracks[ti]
                val items = (track.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()).toMutableList()
                val index = items.indexOfFirst { it.strVal("id") == itemId }
                if (index < 0) continue
                if (track.objVal("state")?.boolVal("locked") == true) {
                    fail("EDITING_TRACK_LOCKED", "轨道已锁定：${track.strVal("name")}")
                }
                val original = items[index]
                val kind = original.strVal("kind") ?: "clip"
                val target = FilterCatalog.targetKind(track.strVal("type") ?: "", kind)
                val effects = (original.arrVal("effects") ?: JsonArray(emptyList()))
                    .mapNotNull { it as? JsonObject }.toMutableList()
                edit(original, target, effects)
                var next = original.withKey("effects", JsonArray(effects))
                next = next.withKey("provenance", provenanceForUser(next.objVal("provenance"), updatedBy))
                next = next.withText("updated_at", nowIso)
                items[index] = next
                tracks[ti] = track.withKey("items", JsonArray(items))
                result = next
                handled = true
                break
            }
            if (!handled) fail("EDITING_ITEM_NOT_FOUND", "条目不存在：$itemId")
            withTracks(seq, tracks)
        }
        return result!!
    }

    private fun firstVisibleVideoTrackId(tracks: List<JsonObject>): String? =
        tracks.filter { it.strVal("type") == "video" && it.objVal("state")?.boolVal("hidden") != true }
            .sortedBy { it.intVal("index") ?: 0 }
            .firstOrNull()?.strVal("id")

    private fun ensureRenderableVideoTarget(item: JsonObject, tracks: List<JsonObject>, targetTrackId: String) {
        if ((item.strVal("kind") ?: "clip") != "clip") return
        val targetTrack = tracks.firstOrNull { it.strVal("id") == targetTrackId } ?: return
        if (targetTrack.strVal("type") != "video") return
        val assetType = findAsset(item.objVal("source")?.strVal("asset_id") ?: "")?.strVal("type") ?: "video"
        if (assetType == "audio") return
        if (firstVisibleVideoTrackId(tracks) != targetTrackId) {
            fail(
                "EDITING_OPERATION_UNSUPPORTED",
                "暂不支持多视频轨叠层合成，视频/图片片段只能位于首个可见视频轨",
            )
        }
    }

    private fun trackCompatibilityError(item: JsonObject, targetType: String, sourceTrackType: String = ""): String? {
        val kind = item.strVal("kind") ?: "clip"
        return when (kind) {
            "text" -> if (targetType != "subtitle" && targetType != "overlay") "文字只能移动到字幕/叠加轨" else null
            "overlay" -> if (targetType != "overlay") "叠加只能移动到叠加轨" else null
            else -> {
                val assetId = item.objVal("source")?.strVal("asset_id") ?: ""
                val assetType = findAsset(assetId)?.strVal("type") ?: "video"
                // A linked audio clip references a video asset but lives on an audio track (PC semantics).
                val effectiveType = if (sourceTrackType == "audio") "audio" else assetType
                if (effectiveType == "audio" && targetType != "audio") "音频片段只能移动到音频轨"
                else if (effectiveType != "audio" && targetType != "video") "视频/图片素材只能移动到视频轨"
                else null
            }
        }
    }

    /**
     * Duplicates an item preserving unknown fields with fresh item/effect ids.
     * placement: after (existing: insert after itself, shift following), end (append at target track end),
     * at (place at timelineStartMs on target track). Target defaults to the source track.
     */
    fun duplicateItem(
        itemId: String,
        updatedBy: String = "user",
        placement: String = "after",
        targetTrackId: String? = null,
        timelineStartMs: Int? = null,
    ): JsonObject {
        val normalizedPlacement = when (placement) {
            "after", "end", "at" -> placement
            else -> fail("EDITING_OP_INVALID", "placement 必须为 after / end / at")
        }
        val nowIso = TimeUtil.nowIso()
        var result: JsonObject? = null
        mutate { seq ->
            val tracks = tracksOf(seq)
            var sourceIndex = -1
            var sourceItemIndex = -1
            var original: JsonObject? = null
            for (ti in tracks.indices) {
                val items = tracks[ti].arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()
                val idx = items.indexOfFirst { it.strVal("id") == itemId }
                if (idx >= 0) {
                    sourceIndex = ti
                    sourceItemIndex = idx
                    original = items[idx]
                    break
                }
            }
            val foundItem = original ?: fail("EDITING_ITEM_NOT_FOUND", "条目不存在：$itemId")
            val sourceTrack = tracks[sourceIndex]
            if (sourceTrack.objVal("state")?.boolVal("locked") == true) fail("EDITING_TRACK_LOCKED", "轨道已锁定")
            val sourceTrackId = sourceTrack.strVal("id") ?: ""
            val sourceItems = (sourceTrack.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()).toMutableList()
            val duration = EditingDocuments.itemDurationMs(foundItem)
            val oldStart = foundItem.intVal("timeline_start_ms") ?: 0
            val oldEnd = oldStart + duration
            val targetId = targetTrackId ?: sourceTrackId
            if (normalizedPlacement == "after" && targetId != sourceTrackId) {
                fail("EDITING_OP_INVALID", "复制到后仅支持原轨道")
            }
            val targetIndex = tracks.indexOfFirst { it.strVal("id") == targetId }
            if (targetIndex < 0) fail("EDITING_TRACK_NOT_FOUND", "轨道不存在：$targetId")
            val targetTrack = tracks[targetIndex]
            if (normalizedPlacement != "after" && targetTrack.objVal("state")?.boolVal("locked") == true) {
                fail("EDITING_TRACK_LOCKED", "目标轨道已锁定")
            }
            if (normalizedPlacement != "after" && targetId != sourceTrackId) {
                val compatibility = trackCompatibilityError(foundItem, targetTrack.strVal("type") ?: "", sourceTrack.strVal("type") ?: "")
                if (compatibility != null) fail("EDITING_TRACK_TYPE_MISMATCH", compatibility)
                ensureRenderableVideoTarget(foundItem, tracks, targetId)
            }
            val newStart: Int
            var replacement = sourceItems.toMutableList()
            when (normalizedPlacement) {
                "after" -> {
                    newStart = oldEnd
                    for (j in sourceItemIndex + 1 until replacement.size) {
                        val other = replacement[j]
                        val otherStart = other.intVal("timeline_start_ms") ?: 0
                        if (otherStart >= oldEnd) {
                            replacement[j] = other.withInt("timeline_start_ms", otherStart + duration)
                        }
                    }
                }
                "end" -> {
                    val targetItems = if (targetIndex == sourceIndex) sourceItems else {
                        targetTrack.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()
                    }
                    newStart = targetItems.maxOfOrNull { (it.intVal("timeline_start_ms") ?: 0) + EditingDocuments.itemDurationMs(it) } ?: 0
                    ensureNoOverlap(targetTrack, newStart, newStart + duration)
                }
                else -> {
                    val explicitStart = timelineStartMs ?: fail("EDITING_OP_INVALID", "placement=at 需要 timeline_start_ms")
                    if (explicitStart < 0) fail("EDITING_VALIDATION_FAILED", "timeline_start_ms 不能为负")
                    newStart = explicitStart
                    ensureNoOverlap(targetTrack, newStart, newStart + duration)
                }
            }
            val newId = EditingIds.item()
            val copy = foundItem.withKeys(
                mapOf(
                    "id" to JsonPrimitive(newId),
                    "timeline_start_ms" to JsonPrimitive(newStart),
                    "created_at" to JsonPrimitive(nowIso),
                    "updated_at" to JsonPrimitive(nowIso),
                    "provenance" to provenanceForUser(foundItem.objVal("provenance"), updatedBy),
                ),
            )
            val targetType = targetTrack.strVal("type") ?: ""
            // Copies/pastes are independent items: never keep a linked group id (would violate
            // group membership and duplicate audio routing).
            val unlinkedCopy = JsonObject(copy.filterKeys { it != "linked_group_id" })
            val normalized = normalizeAudio(rewriteEffectIds(unlinkedCopy), targetType, duration)
            if (normalizedPlacement == "after") {
                replacement.add(sourceItemIndex + 1, normalized)
                replacement.sortWith(compareBy<JsonObject>({ it.intVal("timeline_start_ms") ?: 0 }, { it.strVal("id") ?: "" }))
                tracks[sourceIndex] = sourceTrack.withKey("items", JsonArray(replacement))
                val trackType = sourceTrack.strVal("type") ?: ""
                if (trackType == "video") {
                    syncSubtitleTrackAfterEdit(tracks, sourceIndex, oldEnd, oldEnd, duration, oldEnd + duration)
                }
            } else if (targetIndex == sourceIndex) {
                replacement.add(normalized)
                replacement.sortWith(compareBy<JsonObject>({ it.intVal("timeline_start_ms") ?: 0 }, { it.strVal("id") ?: "" }))
                tracks[sourceIndex] = sourceTrack.withKey("items", JsonArray(replacement))
            } else {
                val targetItems = (tracks[targetIndex].arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()).toMutableList()
                targetItems.add(normalized)
                targetItems.sortWith(compareBy<JsonObject>({ it.intVal("timeline_start_ms") ?: 0 }, { it.strVal("id") ?: "" }))
                tracks[targetIndex] = tracks[targetIndex].withKey("items", JsonArray(targetItems))
            }
            result = normalized
            withTracks(seq, tracks)
        }
        return result!!
    }

    /** Pastes a copied item into the timeline (default: at the requested start on the source/target track). */
    fun pasteItem(
        sourceItemId: String,
        updatedBy: String = "user",
        placement: String = "at",
        targetTrackId: String? = null,
        timelineStartMs: Int? = null,
    ): JsonObject = duplicateItem(sourceItemId, updatedBy, placement, targetTrackId, timelineStartMs)

    /** Reorders all items of the main video track sequentially from 0. */
    fun reorderMainTrack(orderedIds: List<String>, updatedBy: String = "user"): JsonObject {
        val nowIso = TimeUtil.nowIso()
        mutate { seq ->
            val tracks = tracksOf(seq)
            val videoIndex = tracks.indexOfFirst { it.strVal("type") == "video" }
            if (videoIndex < 0) fail("EDITING_TRACK_NOT_FOUND", "找不到主视频轨")
            val track = tracks[videoIndex]
            if (track.objVal("state")?.boolVal("locked") == true) fail("EDITING_TRACK_LOCKED", "主视频轨已锁定")
            val items = track.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()
            if (orderedIds.size != items.size || orderedIds.toSet() != items.mapNotNull { it.strVal("id") }.toSet()) {
                fail("EDITING_REORDER_INVALID", "排序列表必须包含主轨全部条目")
            }
            val byId = items.associateBy { it.strVal("id") ?: "" }
            val oldRanges = HashMap<String, IntArray>()
            for (item in items) {
                oldRanges[item.strVal("id") ?: ""] = intArrayOf(
                    item.intVal("timeline_start_ms") ?: 0,
                    (item.intVal("timeline_start_ms") ?: 0) + EditingDocuments.itemDurationMs(item),
                )
            }
            var cursor = 0
            val deltas = HashMap<String, Int>()
            val reordered = ArrayList<JsonObject>()
            for (id in orderedIds) {
                val item = byId[id] ?: fail("EDITING_REORDER_INVALID", "条目不存在：$id")
                val oldStart = oldRanges[id]!![0]
                val duration = EditingDocuments.itemDurationMs(item)
                deltas[id] = cursor - oldStart
                val moved = item.withKeys(
                    mapOf(
                        "timeline_start_ms" to JsonPrimitive(cursor),
                        "updated_at" to JsonPrimitive(nowIso),
                        "provenance" to provenanceForUser(item.objVal("provenance"), updatedBy),
                    ),
                )
                reordered.add(moved)
                cursor += duration
            }
            tracks[videoIndex] = track.withKey("items", JsonArray(reordered))
            val newTotal = cursor
            for (ti in tracks.indices) {
                if (ti == videoIndex) continue
                val other = tracks[ti]
                if (other.strVal("type") != "subtitle") continue
                val otherItems = other.arrVal("items")?.mapNotNull { it as? JsonObject } ?: continue
                val systemItems = ArrayList<Pair<Int, JsonObject>>()
                val fixed = ArrayList<JsonObject>()
                for (item in otherItems) {
                    if (item.objVal("provenance")?.strVal("created_by") != "system") {
                        fixed.add(item); continue
                    }
                    val s = item.intVal("timeline_start_ms") ?: 0
                    val clipId = oldRanges.entries.firstOrNull { s >= it.value[0] && s < it.value[1] }?.key
                    val delta = if (clipId != null) deltas[clipId] ?: 0 else 0
                    systemItems.add((s + delta) to item)
                }
                systemItems.sortBy { it.first }
                val placed = ArrayList<JsonObject>(fixed)
                val placedSystem = ArrayList<JsonObject>()
                for ((desired, item) in systemItems) {
                    var start = desired.coerceAtLeast(0)
                    var dur = EditingDocuments.itemDurationMs(item)
                    var guard = 0
                    while (guard < 100) {
                        guard += 1
                        var movedTo: Int? = null
                        for (p in placed) {
                            val ps = p.intVal("timeline_start_ms") ?: 0
                            val pe = ps + EditingDocuments.itemDurationMs(p)
                            if (start < pe && start + dur > ps) {
                                movedTo = pe
                                break
                            }
                        }
                        if (movedTo == null) break
                        start = movedTo
                    }
                    if (start >= newTotal) continue
                    dur = minOf(dur, newTotal - start)
                    if (dur <= 0) continue
                    val adjusted = item.withKeys(
                        mapOf(
                            "timeline_start_ms" to JsonPrimitive(start),
                            "duration_ms" to JsonPrimitive(dur),
                            "updated_at" to JsonPrimitive(nowIso),
                        ),
                    )
                    placed.add(adjusted)
                    placedSystem.add(adjusted)
                }
                placedSystem.sortWith(compareBy<JsonObject>({ it.intVal("timeline_start_ms") ?: 0 }, { it.strVal("id") ?: "" }))
                tracks[ti] = other.withKey("items", JsonArray(placedSystem))
            }
            withTracks(seq, tracks)
        }
        return findItem(orderedIds.firstOrNull() ?: "") ?: doc
    }

    /** Adds or replaces an asset entry (used for the bundled BGM asset) without touching other assets. */
    fun ensureAsset(asset: JsonObject) {
        val id = asset.strVal("id") ?: fail("EDITING_ASSET_NOT_FOUND", "素材缺少 id")
        val assetLib = doc.objVal("assets") ?: buildJsonObject {
            put("revision", 1)
            put("items", JsonArray(emptyList()))
        }
        val items = assetLib.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()
        val replaced = items.map { if (it.strVal("id") == id) asset else it }
        val nextItems = if (replaced.any { it.strVal("id") == id }) replaced else replaced + asset
        doc = doc.withKey(
            "assets",
            assetLib.withKeys(
                mapOf(
                    "revision" to JsonPrimitive(max(1, assetLib.intVal("revision") ?: 1) + 1),
                    "items" to JsonArray(nextItems),
                ),
            ),
        )
    }

    /** Bumps sequence revision and updated_at without changing items. */
    fun touch() {
        mutate { it }
    }

    private fun provenanceForUser(existing: JsonObject?, updatedBy: String): JsonObject {
        val base = existing ?: buildJsonObject { put("created_by", updatedBy) }
        return base.withText("updated_by", updatedBy)
    }

    /** Gives a split/duplicated item fresh effect ids so document-wide uniqueness holds. */
    private fun rewriteEffectIds(item: JsonObject): JsonObject {
        val effects = item.arrVal("effects") ?: return item
        val remapped = effects.map { element ->
            val effect = element as? JsonObject
            if (effect != null && effect.containsKey("id")) {
                effect.withKey("id", JsonPrimitive(EditingIds.effect()))
            } else {
                element
            }
        }
        return item.withKey("effects", JsonArray(remapped))
    }

    /** Keeps fade/envelope valid after duration changes and preserves custom envelopes. */
    private fun normalizeAudio(item: JsonObject, trackType: String, durationMs: Int): JsonObject {
        if (trackType != "audio") return item
        var next = AudioSupport.fitAudioControls(item, trackType, durationMs)
        val audio = next.objVal("audio") ?: return next
        val vol = (audio.doubleVal("volume") ?: 1.0).coerceIn(0.0, 1.0)
        val muted = audio.boolVal("muted") ?: false
        val effective = if (muted) 0.0 else vol
        val envElement = next["audio_envelope"]
        if (envElement == null || envElement is JsonNull) {
            next = next.withKey("audio_envelope", EditingDocuments.audioEnvelopeJson(durationMs, effective))
        }
        return next
    }

    fun deleteItem(itemId: String, mode: String = "lift", rippleScope: String = "track"): JsonObject {
        val normalizedMode = if (mode == "ripple") "ripple" else "lift"
        val normalizedScope = when (rippleScope) {
            "all", "all_tracks" -> "all"
            "linked" -> "linked"
            else -> "track"
        }
        var info: JsonObject? = null
        mutate { seq ->
            val tracks = tracksOf(seq)
            val primaryLoc = locateInTracks(tracks, itemId)
                ?: fail("EDITING_ITEM_NOT_FOUND", "条目不存在：$itemId")
            val primaryTrack = primaryLoc.track
            if (primaryTrack.objVal("state")?.boolVal("locked") == true) {
                fail("EDITING_TRACK_LOCKED", "轨道已锁定：${primaryTrack.strVal("name")}")
            }
            val primaryItem = primaryLoc.item
            val primaryGroupId = primaryItem.strVal("linked_group_id")
            val group = if (primaryGroupId != null) LinkedGroupSupport.findGroup(seq, primaryGroupId) else null
            val affectedIds = if (primaryGroupId != null && group != null) {
                val groupIds = group.arrVal("item_ids")
                    ?.mapNotNull { (it as? JsonPrimitive)?.takeIf { p -> p.isString }?.content } ?: emptyList()
                if (groupIds.size == 2 && itemId in groupIds) groupIds else listOf(itemId)
            } else listOf(itemId)
            val affectedLocs = affectedIds.map { id ->
                if (id == itemId) primaryLoc else {
                    locateInTracks(tracks, id) ?: fail("EDITING_ITEM_NOT_FOUND", "联动片段不存在：$id")
                }
            }
            for (loc in affectedLocs) {
                if (loc.track.objVal("state")?.boolVal("locked") == true) {
                    fail("EDITING_TRACK_LOCKED", "联动组包含锁定轨道：${loc.track.strVal("name")}")
                }
            }
            val removed = affectedLocs.map { loc ->
                val item = loc.item
                val start = item.intVal("timeline_start_ms") ?: 0
                val duration = EditingDocuments.itemDurationMs(item)
                RemovedItem(
                    trackIndex = loc.trackIndex,
                    itemId = item.strVal("id") ?: "",
                    trackId = loc.track.strVal("id") ?: "",
                    trackType = loc.track.strVal("type") ?: "",
                    start = start,
                    end = start + duration,
                    duration = duration,
                    isPrimary = (item.strVal("id") ?: "") == itemId,
                )
            }
            val primaryRemoved = removed.first { it.isPrimary }
            val trackItems = tracks.map { track ->
                (track.arrVal("items") ?: JsonArray(emptyList())).mapNotNull { it as? JsonObject }.toMutableList()
            }.toMutableList()
            val affectedSet = affectedIds.toSet()
            for (ti in trackItems.indices) {
                trackItems[ti].removeAll { (it.strVal("id") ?: "") in affectedSet }
            }

            fun shiftFrom(ti: Int, threshold: Int, deltaMs: Int) {
                if (deltaMs == 0) return
                val items = trackItems[ti]
                for (j in items.indices) {
                    val s = items[j].intVal("timeline_start_ms") ?: 0
                    if (s >= threshold) {
                        val shifted = s + deltaMs
                        if (shifted < 0) fail("EDITING_VALIDATION_FAILED", "ripple 后时间线出现负位置")
                        items[j] = items[j].withInt("timeline_start_ms", shifted)
                    }
                }
            }

            fun syncSystemSubtitles(videoTrackIndex: Int, cutStart: Int, cutEnd: Int, durationMs: Int) {
                for (ti in trackItems.indices) {
                    if (ti == videoTrackIndex) continue
                    if (tracks[ti].strVal("type") != "subtitle") continue
                    val adjusted = ArrayList<JsonObject>()
                    for (item in trackItems[ti]) {
                        if (item.objVal("provenance")?.strVal("created_by") == "system") {
                            val s = item.intVal("timeline_start_ms") ?: 0
                            val e = s + EditingDocuments.itemDurationMs(item)
                            if (s < cutEnd && e > cutStart) continue
                            if (s >= cutEnd) {
                                val shifted = max(0, s - durationMs)
                                adjusted.add(item.withInt("timeline_start_ms", shifted))
                                continue
                            }
                        }
                        adjusted.add(item)
                    }
                    trackItems[ti] = adjusted
                }
            }

            if (normalizedMode == "ripple") {
                when (normalizedScope) {
                    "track" -> {
                        shiftFrom(primaryLoc.trackIndex, primaryRemoved.end, -primaryRemoved.duration)
                        if (primaryRemoved.trackType == "video") {
                            syncSystemSubtitles(primaryLoc.trackIndex, primaryRemoved.start, primaryRemoved.end, primaryRemoved.duration)
                        }
                    }
                    "linked" -> {
                        val byTrack = removed.groupBy { it.trackIndex }
                        for ((ti, removedOnTrack) in byTrack) {
                            val cutoff = removedOnTrack.maxOf { it.end }
                            val shift = removedOnTrack.sumOf { it.duration }
                            shiftFrom(ti, cutoff, -shift)
                            val track = removedOnTrack.first()
                            if (track.trackType == "video") {
                                syncSystemSubtitles(ti, track.start, track.end, shift)
                            }
                        }
                    }
                    else -> {
                        val removedByTrack = removed.groupBy { it.trackIndex }
                        for (ti in trackItems.indices) {
                            val removedOnTrack = removedByTrack[ti]
                            if (!removedOnTrack.isNullOrEmpty()) {
                                val cutoff = removedOnTrack.maxOf { it.end }
                                val shift = removedOnTrack.sumOf { it.duration }
                                shiftFrom(ti, cutoff, -shift)
                            } else {
                                val otherType = tracks[ti].strVal("type") ?: ""
                                val items = trackItems[ti]
                                val adjusted = ArrayList<JsonObject>()
                                for (item in items) {
                                    val isSystemSubtitle = otherType == "subtitle" &&
                                        item.objVal("provenance")?.strVal("created_by") == "system"
                                    val s = item.intVal("timeline_start_ms") ?: 0
                                    val e = s + EditingDocuments.itemDurationMs(item)
                                    if (isSystemSubtitle && s < primaryRemoved.end && e > primaryRemoved.start) continue
                                    if (s >= primaryRemoved.end) {
                                        val shifted = max(0, s - primaryRemoved.duration)
                                        adjusted.add(item.withInt("timeline_start_ms", shifted))
                                    } else {
                                        adjusted.add(item)
                                    }
                                }
                                trackItems[ti] = adjusted
                            }
                        }
                    }
                }
            }

            val groupIdsToRemove = affectedLocs.mapNotNull { loc ->
                (loc.item["linked_group_id"] as? JsonPrimitive)?.takeIf { it.isString }?.content
            }.toSet()
            val remainingGroups = LinkedGroupSupport.groupsOf(seq).filterNot { it.strVal("id") in groupIdsToRemove }
            val newTracks = tracks.mapIndexed { ti, track ->
                val sorted = trackItems[ti].sortedWith(
                    compareBy<JsonObject>({ it.intVal("timeline_start_ms") ?: 0 }, { it.strVal("id") ?: "" }),
                )
                track.withKey("items", JsonArray(sorted))
            }
            info = buildJsonObject {
                put("deleted_item_id", itemId)
                put("track_id", primaryLoc.track.strVal("id") ?: "")
                put("mode", normalizedMode)
                put("ripple_scope", normalizedScope)
                put("duration_ms", primaryRemoved.duration)
                put("timeline_start_ms", primaryRemoved.start)
            }
            withTracks(seq.withKey("linked_groups", JsonArray(remainingGroups)), newTracks)
        }
        return info!!
    }


    fun moveItemToTrack(
        itemId: String,
        targetTrackId: String,
        timelineStartMs: Int? = null,
        updatedBy: String = "user",
    ): JsonObject {
        val nowIso = TimeUtil.nowIso()
        var moved: JsonObject? = null
        mutate { seq ->
            val tracks = tracksOf(seq)
            val targetIndex = tracks.indexOfFirst { it.strVal("id") == targetTrackId }
            if (targetIndex < 0) fail("EDITING_TRACK_NOT_FOUND", "轨道不存在：$targetTrackId")
            val targetTrack = tracks[targetIndex]
            if (targetTrack.objVal("state")?.boolVal("locked") == true) fail("EDITING_TRACK_LOCKED", "目标轨道已锁定")
            var sourceIndex = -1
            var itemIndex = -1
            var item: JsonObject? = null
            for (ti in tracks.indices) {
                val items = tracks[ti].arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()
                val idx = items.indexOfFirst { it.strVal("id") == itemId }
                if (idx >= 0) {
                    sourceIndex = ti
                    itemIndex = idx
                    item = items[idx]
                    break
                }
            }
            val foundItem = item ?: fail("EDITING_ITEM_NOT_FOUND", "条目不存在：$itemId")
            val sourceTrack = tracks[sourceIndex]
            if (sourceTrack.objVal("state")?.boolVal("locked") == true) fail("EDITING_TRACK_LOCKED", "源轨道已锁定")
            val compatibility = trackCompatibilityError(foundItem, targetTrack.strVal("type") ?: "", sourceTrack.strVal("type") ?: "")
            if (compatibility != null) fail("EDITING_TRACK_TYPE_MISMATCH", compatibility)
            val oldStart = foundItem.intVal("timeline_start_ms") ?: 0
            val start = timelineStartMs ?: oldStart
            if (start < 0) fail("EDITING_VALIDATION_FAILED", "timeline_start_ms 不能为负")
            val duration = EditingDocuments.itemDurationMs(foundItem)
            val sameTrack = sourceIndex == targetIndex
            if (!sameTrack) ensureRenderableVideoTarget(foundItem, tracks, targetTrackId)
            val targetCheck = if (sameTrack) {
                val others = (sourceTrack.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList())
                    .filter { it.strVal("id") != itemId }
                targetTrack.withKey("items", JsonArray(others))
            } else targetTrack
            ensureNoOverlap(targetCheck, start, start + duration)
            val movedItem = foundItem.withKeys(
                mapOf(
                    "timeline_start_ms" to JsonPrimitive(start),
                    "updated_at" to JsonPrimitive(nowIso),
                    "provenance" to provenanceForUser(foundItem.objVal("provenance"), updatedBy),
                ),
            )
            if (sameTrack) {
                val items = (sourceTrack.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()).toMutableList()
                items[itemIndex] = movedItem
                items.sortWith(compareBy<JsonObject>({ it.intVal("timeline_start_ms") ?: 0 }, { it.strVal("id") ?: "" }))
                tracks[sourceIndex] = sourceTrack.withKey("items", JsonArray(items))
            } else {
                val sourceItems = (sourceTrack.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()).toMutableList()
                sourceItems.removeAt(itemIndex)
                tracks[sourceIndex] = sourceTrack.withKey("items", JsonArray(sourceItems))
                val targetItems = (targetTrack.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()).toMutableList()
                targetItems.add(movedItem)
                targetItems.sortWith(compareBy<JsonObject>({ it.intVal("timeline_start_ms") ?: 0 }, { it.strVal("id") ?: "" }))
                tracks[targetIndex] = targetTrack.withKey("items", JsonArray(targetItems))
            }
            // Move the linked twin by the same timeline delta (PC _apply_move_item_to_track).
            val groupId = foundItem.strVal("linked_group_id")
            val delta = start - oldStart
            if (groupId != null && delta != 0) {
                val group = LinkedGroupSupport.findGroup(seq, groupId)
                    ?: fail("EDITING_LINKED_GROUP_INVALID", "联动组不存在：$groupId")
                val memberIds = group.arrVal("item_ids")
                    ?.mapNotNull { (it as? JsonPrimitive)?.takeIf { p -> p.isString }?.content } ?: emptyList()
                val partnerId = memberIds.firstOrNull { it != itemId }
                    ?: fail("EDITING_LINKED_GROUP_INVALID", "联动组缺少另一片段：$groupId")
                val partnerLoc = locateInTracks(tracks, partnerId)
                    ?: fail("EDITING_ITEM_NOT_FOUND", "联动片段不存在：$partnerId")
                if (partnerLoc.track.objVal("state")?.boolVal("locked") == true) {
                    fail("EDITING_LINKED_GROUP_INVALID", "联动组包含锁定轨道")
                }
                val partnerStart = (partnerLoc.item.intVal("timeline_start_ms") ?: 0) + delta
                if (partnerStart < 0) fail("EDITING_LINKED_GROUP_INVALID", "联动片段起点不能为负")
                val partnerDuration = EditingDocuments.itemDurationMs(partnerLoc.item)
                val partnerItems = (partnerLoc.track.arrVal("items") ?: JsonArray(emptyList()))
                    .mapNotNull { it as? JsonObject }
                    .toMutableList()
                partnerItems[partnerLoc.itemIndex] = partnerLoc.item.withKeys(
                    mapOf(
                        "timeline_start_ms" to JsonPrimitive(partnerStart),
                        "updated_at" to JsonPrimitive(nowIso),
                        "provenance" to provenanceForUser(partnerLoc.item.objVal("provenance"), updatedBy),
                    ),
                )
                partnerItems.sortWith(compareBy<JsonObject>({ it.intVal("timeline_start_ms") ?: 0 }, { it.strVal("id") ?: "" }))
                ensureNoOverlap(
                    partnerLoc.track.withKey("items", JsonArray(partnerItems)),
                    partnerStart,
                    partnerStart + partnerDuration,
                    ignoreItemId = partnerId,
                )
                tracks[partnerLoc.trackIndex] = partnerLoc.track.withKey("items", JsonArray(partnerItems))
            }
            moved = tracks[sourceIndex].arrVal("items")?.mapNotNull { it as? JsonObject }
                ?.firstOrNull { it.strVal("id") == itemId } ?: movedItem
            withTracks(seq, tracks)
        }
        return moved!!
    }


    /** Patches track state booleans while preserving unknown state keys; allows unlocking a locked track. */
    fun setTrackState(trackId: String, patch: JsonObject): JsonObject {
        val keys = listOf("locked", "muted", "solo", "hidden")
        if (keys.none { patch.containsKey(it) }) fail("EDITING_OP_INVALID", "缺少轨道状态字段")
        for (key in keys) {
            if (!patch.containsKey(key)) continue
            val value = patch[key]
            if (value !is JsonPrimitive || value.isString || value.content.toBooleanStrictOrNull() == null) {
                fail("EDITING_OP_INVALID", "$key 必须为布尔值")
            }
        }
        var nextState: JsonObject? = null
        mutate { seq ->
            val tracks = tracksOf(seq)
            val index = tracks.indexOfFirst { it.strVal("id") == trackId }
            if (index < 0) fail("EDITING_TRACK_NOT_FOUND", "轨道不存在：$trackId")
            var state = TrackStateSupport.normalize(tracks[index].objVal("state"))
            for (key in keys) {
                if (patch.containsKey(key)) {
                    state = state.withKey(key, JsonPrimitive(patch.boolVal(key) == true))
                }
            }
            tracks[index] = tracks[index].withKey("state", state)
            nextState = state
            withTracks(seq, tracks)
        }
        return nextState!!
    }

    private fun markerColorOrFail(color: String?): String {
        val normalized = (color?.trim()?.lowercase()?.ifEmpty { null }) ?: "yellow"
        if (normalized !in EditingDocuments.MARKER_COLORS) fail("EDITING_VALIDATION_FAILED", "标记颜色非法：$normalized")
        return normalized
    }

    private fun normalizeMarkerName(name: String): String {
        val trimmed = name.trim()
        if (trimmed.isEmpty()) fail("EDITING_VALIDATION_FAILED", "标记名称不能为空")
        if (trimmed.length > 80) fail("EDITING_VALIDATION_FAILED", "标记名称最多 80 个字符")
        return trimmed
    }

    private fun normalizeMarkerItemId(itemId: String?): String? {
        val trimmed = itemId?.trim()?.ifEmpty { null } ?: return null
        if (!EditingDocuments.ITEM_ID_PATTERN.matches(trimmed)) fail("EDITING_VALIDATION_FAILED", "item_id 非法：$trimmed")
        if (findItem(trimmed) == null) fail("EDITING_ITEM_NOT_FOUND", "条目不存在：$trimmed")
        return trimmed
    }

    private fun sortedMarkers(markers: List<JsonObject>): List<JsonObject> =
        markers.sortedWith(compareBy<JsonObject>({ it.intVal("time_ms") ?: 0 }, { it.strVal("id") ?: "" }))

    fun addMarker(
        timeMs: Int,
        name: String? = null,
        color: String? = null,
        note: String? = null,
        itemId: String? = null,
    ): JsonObject {
        if (timeMs < 0) fail("EDITING_VALIDATION_FAILED", "标记时间不能为负")
        val markerName = normalizeMarkerName(name?.takeIf { it.isNotBlank() } ?: "标记")
        val markerColor = markerColorOrFail(color)
        val markerItemId = normalizeMarkerItemId(itemId)
        val markerNote = note?.trim()?.ifEmpty { null }
        val nowIso = TimeUtil.nowIso()
        var created: JsonObject? = null
        mutate { seq ->
            val markers = (seq.arrVal("markers")?.mapNotNull { it as? JsonObject } ?: emptyList()).toMutableList()
            val marker = buildJsonObject {
                put("id", EditingIds.marker())
                put("time_ms", timeMs)
                put("name", markerName)
                put("color", markerColor)
                put("note", markerNote?.let { JsonPrimitive(it) } ?: JsonNull)
                put("item_id", markerItemId?.let { JsonPrimitive(it) } ?: JsonNull)
                put("created_at", nowIso)
            }
            markers.add(marker)
            created = marker
            seq.withKey("markers", JsonArray(sortedMarkers(markers)))
        }
        return created!!
    }

    fun updateMarker(markerId: String, payload: JsonObject): JsonObject {
        var updated: JsonObject? = null
        mutate { seq ->
            val markers = (seq.arrVal("markers")?.mapNotNull { it as? JsonObject } ?: emptyList()).toMutableList()
            val index = markers.indexOfFirst { it.strVal("id") == markerId }
            if (index < 0) fail("EDITING_MARKER_NOT_FOUND", "标记不存在：$markerId")
            var next = markers[index]
            if (payload.containsKey("name")) {
                val rawName = payload.strVal("name") ?: fail("EDITING_OP_INVALID", "name 必须为字符串")
                next = next.withText("name", normalizeMarkerName(rawName))
            }
            if (payload.containsKey("color")) {
                val rawColor = payload.strVal("color") ?: fail("EDITING_OP_INVALID", "color 必须为字符串")
                next = next.withText("color", markerColorOrFail(rawColor))
            }
            if (payload.containsKey("time_ms")) {
                val timeMs = payload.intVal("time_ms") ?: fail("EDITING_OP_INVALID", "time_ms 必须为整数")
                if (timeMs < 0) fail("EDITING_VALIDATION_FAILED", "标记时间不能为负")
                next = next.withInt("time_ms", timeMs)
            }
            if (payload.containsKey("note")) {
                when (val noteElement = payload["note"]) {
                    null, is JsonNull -> next = next.withKey("note", JsonNull)
                    is JsonPrimitive -> {
                        if (!noteElement.isString) fail("EDITING_OP_INVALID", "note 必须为字符串或 null")
                        next = next.withKey("note", JsonPrimitive(noteElement.content))
                    }
                    else -> fail("EDITING_OP_INVALID", "note 必须为字符串或 null")
                }
            }
            if (payload.containsKey("item_id")) {
                when (val itemElement = payload["item_id"]) {
                    null, is JsonNull -> next = next.withKey("item_id", JsonNull)
                    is JsonPrimitive -> {
                        if (!itemElement.isString) fail("EDITING_OP_INVALID", "item_id 必须为字符串或 null")
                        val normalized: JsonElement = normalizeMarkerItemId(itemElement.content)?.let { JsonPrimitive(it) } ?: JsonNull
                        next = next.withKey("item_id", normalized)
                    }
                    else -> fail("EDITING_OP_INVALID", "item_id 必须为字符串或 null")
                }
            }
            markers[index] = next
            updated = next
            seq.withKey("markers", JsonArray(sortedMarkers(markers)))
        }
        return updated!!
    }

    fun removeMarker(markerId: String): JsonObject {
        var removed: JsonObject? = null
        mutate { seq ->
            val markers = (seq.arrVal("markers")?.mapNotNull { it as? JsonObject } ?: emptyList()).toMutableList()
            val index = markers.indexOfFirst { it.strVal("id") == markerId }
            if (index < 0) fail("EDITING_MARKER_NOT_FOUND", "标记不存在：$markerId")
            removed = markers.removeAt(index)
            seq.withKey("markers", JsonArray(markers))
        }
        return removed!!
    }

    fun addText(payload: JsonObject, createdBy: String = "agent", allowOverlap: Boolean = false): JsonObject {
        val nowIso = TimeUtil.nowIso()
        var created: JsonObject? = null
        mutate { seq ->
            val tracks = tracksOf(seq)
            val content = (payload.strVal("content") ?: payload.strVal("text"))?.trim()
            if (content.isNullOrEmpty()) fail("EDITING_TEXT_EMPTY", "文字内容不能为空")
            val start = payload.intVal("timeline_start_ms") ?: payload.intVal("start_ms")
                ?: fail("EDITING_VALIDATION_FAILED", "缺少 timeline_start_ms 或 start_ms")
            if (start < 0) fail("EDITING_VALIDATION_FAILED", "timeline_start_ms 不能为负")
            val duration = payload.intVal("duration_ms") ?: payload.intVal("end_ms")?.minus(start)
                ?: fail("EDITING_VALIDATION_FAILED", "缺少 duration_ms 或 end_ms")
            if (duration <= 0) fail("EDITING_VALIDATION_FAILED", "文字时长必须大于 0")
            val requestedTrackId = payload.strVal("track_id")
            val track: JsonObject = if (requestedTrackId != null) {
                val existing = tracks.firstOrNull { it.strVal("id") == requestedTrackId }
                    ?: fail("EDITING_TRACK_NOT_FOUND", "轨道不存在：$requestedTrackId")
                val type = existing.strVal("type") ?: ""
                if (type != "subtitle" && type != "overlay") fail("EDITING_TRACK_TYPE_MISMATCH", "文字只能加入字幕/叠加轨")
                existing
            } else {
                tracks.firstOrNull { it.strVal("type") == "subtitle" }
                    ?: createTrackObject(tracks, "subtitle", "S1", null, nowIso)
            }
            if (track.objVal("state")?.boolVal("locked") == true) {
                fail("EDITING_TRACK_LOCKED", "轨道已锁定：${track.strVal("name")}")
            }
            if (!allowOverlap) ensureNoOverlap(track, start, start + duration)
            val role = (payload.strVal("role") ?: "subtitle").let { if (it in EditingDocuments.TEXT_ROLES) it else "subtitle" }
            var style = defaultTextStyle(role)
            val stylePatchElement = payload["text_style"] ?: payload["style"]
            val stylePatch: JsonObject = when (stylePatchElement) {
                null, is kotlinx.serialization.json.JsonNull -> JsonObject(emptyMap())
                is JsonObject -> stylePatchElement
                else -> fail("EDITING_OP_INVALID", "text_style 必须为对象")
            }
            if (stylePatch.isNotEmpty()) style = TextStyleSupport.mergeStyle(style, stylePatch)
            payload.objVal("position")?.let { pos ->
                style = TextStyleSupport.mergeStyle(style, buildJsonObject { put("position", pos) })
            }
            val styleId = payload.strVal("style_id")
            val hasExplicitStyle = stylePatch.isNotEmpty() || payload.objVal("position") != null
            val text = buildJsonObject {
                put("content", content)
                put("role", role)
                put("language", "zh-CN")
                if (styleId != null && !hasExplicitStyle) {
                    // Shared style reference: omit inline style so PC resolution uses text_styles[style_id].
                    put("style_id", styleId)
                } else {
                    put("style", style)
                    styleId?.let { put("style_id", it) }
                }
            }
            val item = buildJsonObject {
                put("id", EditingIds.item())
                put("kind", "text")
                put("timeline_start_ms", start)
                put("duration_ms", duration)
                put("text", text)
                put("enabled", true)
                payload.strVal("beat_id")?.let { put("beat_id", it) }
                put("provenance", buildJsonObject { put("created_by", createdBy) })
                put("created_at", nowIso)
                put("updated_at", nowIso)
            }
            val items = (track.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()).toMutableList()
            items.add(item)
            items.sortWith(compareBy<JsonObject>({ it.intVal("timeline_start_ms") ?: 0 }, { it.strVal("id") ?: "" }))
            tracks[tracks.indexOf(track)] = track.withKey("items", JsonArray(items))
            created = item
            withTracks(seq, tracks)
        }
        return created!!
    }

    /**
     * Rewrites system-generated subtitles with [transform] (user-authored subtitles are never
     * moved). Every mapped system subtitle is then trimmed around fixed user subtitles and kept
     * system subtitles, so trimming a clip never leaves overlapping subtitle items.
     */
    private fun transformSystemSubtitles(
        tracks: MutableList<JsonObject>,
        sourceTrackIndex: Int,
        transform: (Int, Int) -> Pair<Int, Int>?,
    ) {
        for (ti in tracks.indices) {
            if (ti == sourceTrackIndex) continue
            val track = tracks[ti]
            if (track.strVal("type") != "subtitle") continue
            val items = track.arrVal("items")?.mapNotNull { it as? JsonObject } ?: continue
            val fixed = items.filter { it.objVal("provenance")?.strVal("created_by") != "system" }
            val fixedSpans = fixed.map { item ->
                val start = item.intVal("timeline_start_ms") ?: 0
                start to (start + EditingDocuments.itemDurationMs(item))
            }.sortedBy { it.first }
            val mappedItems = ArrayList<Pair<JsonObject, Pair<Int, Int>>>()
            for (item in items) {
                if (item.objVal("provenance")?.strVal("created_by") != "system") continue
                val s = item.intVal("timeline_start_ms") ?: 0
                val e = s + EditingDocuments.itemDurationMs(item)
                val mapped = transform(s, e) ?: continue
                if (mapped.second <= mapped.first) continue
                mappedItems.add(item to mapped)
            }
            mappedItems.sortBy { it.second.first }
            val adjustedSystem = ArrayList<JsonObject>()
            var previousEnd = -1
            for ((item, range) in mappedItems) {
                var ns = range.first
                var ne = range.second
                var dropped = false
                for ((fs, fe) in fixedSpans) {
                    if (fe <= ns) continue
                    if (fs >= ne) break
                    if (ns < fs) {
                        ne = fs
                        if (ne <= ns) {
                            dropped = true
                            break
                        }
                    } else {
                        ns = fe
                        if (ne <= ns) {
                            dropped = true
                            break
                        }
                    }
                }
                if (dropped) continue
                if (ns < previousEnd) {
                    ns = previousEnd
                    if (ne <= ns) continue
                }
                val placed = item.withKeys(
                    mapOf(
                        "timeline_start_ms" to JsonPrimitive(ns),
                        "duration_ms" to JsonPrimitive(max(1, ne - ns)),
                    ),
                )
                adjustedSystem.add(placed)
                previousEnd = ns + max(1, ne - ns)
            }
            val combined = (fixed + adjustedSystem).sortedWith(
                compareBy<JsonObject>({ it.intVal("timeline_start_ms") ?: 0 }, { it.strVal("id") ?: "" }),
            )
            tracks[ti] = track.withKey("items", JsonArray(combined))
        }
    }

    /** Keeps system-generated subtitles in sync when a video clip's duration changes with ripple. */
    private fun syncSubtitleTrackAfterEdit(
        tracks: MutableList<JsonObject>,
        sourceTrackIndex: Int,
        oldStart: Int,
        oldEnd: Int,
        delta: Int,
        newEnd: Int,
    ) {
        if (delta == 0) return
        val tailStart = max(oldStart, newEnd)
        transformSystemSubtitles(tracks, sourceTrackIndex) { s, e ->
            when {
                delta < 0 && s >= tailStart && s < oldEnd -> null
                delta < 0 && s < tailStart && e > tailStart -> s to tailStart
                s >= oldEnd -> max(0, s + delta) to max(0, e + delta)
                else -> s to e
            }
        }
    }

    /**
     * Left-edge compaction removes the prefix of the trimmed clip and shifts everything from its
     * old start onward left by [shift]. System subtitles before the cut stay put (one spanning the
     * boundary is clipped to [oldStart]); subtitles at/after the cut are remapped to the new
     * timeline, clipped at [oldStart], and trimmed around fixed subtitles by the shared helper.
     */
    private fun syncSubtitleTrackAfterLeftTrim(
        tracks: MutableList<JsonObject>,
        sourceTrackIndex: Int,
        oldStart: Int,
        shift: Int,
    ) {
        if (shift <= 0) return
        transformSystemSubtitles(tracks, sourceTrackIndex) { s, e ->
            when {
                e <= oldStart -> s to e
                s < oldStart -> s to oldStart
                else -> {
                    val ns = max(oldStart, s - shift)
                    val ne = e - shift
                    if (ne <= ns) null else ns to ne
                }
            }
        }
    }

    // --- P19 storyboards, track management and linked groups ----------------------------------

    private fun mutateDoc(transform: (JsonObject) -> JsonObject) {
        val nowIso = TimeUtil.nowIso()
        val next = transform(doc)
        val meta = next.objVal("meta") ?: JsonObject(emptyMap())
        doc = next.withKey("meta", meta.withText("updated_at", nowIso))
    }

    private fun storyboardsOf(d: JsonObject): List<JsonObject> =
        (d.arrVal("storyboards") ?: JsonArray(emptyList())).mapNotNull { it as? JsonObject }

    private fun locateStoryboard(d: JsonObject, storyboardId: String): JsonObject {
        val located = storyboardsOf(d).firstOrNull { it.strVal("id") == storyboardId }
            ?: fail("EDITING_STORYBOARD_NOT_FOUND", "故事板不存在：$storyboardId")
        return located
    }

    private fun replaceStoryboard(d: JsonObject, storyboard: JsonObject): JsonObject {
        val boards = (d.arrVal("storyboards") ?: JsonArray(emptyList())).toMutableList()
        val index = boards.indexOfFirst { (it as? JsonObject)?.strVal("id") == storyboard.strVal("id") }
        if (index < 0) boards.add(storyboard) else boards[index] = storyboard
        val withBoards = d.withKey("storyboards", JsonArray(boards))
        val meta = withBoards.objVal("meta") ?: JsonObject(emptyMap())
        return withBoards.withKey("meta", meta.withText("updated_at", TimeUtil.nowIso()))
    }

    private fun renumberShots(storyboard: JsonObject, nowIso: String): JsonObject {
        val shots = (storyboard.arrVal("shots") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }
            .sortedBy { it.intVal("order") ?: 0 }
            .mapIndexed { index, shot -> shot.withInt("order", index + 1).withText("updated_at", nowIso) }
        return storyboard.withKey("shots", JsonArray(shots))
    }

    fun createStoryboard(payload: JsonObject): JsonObject {
        val nowIso = TimeUtil.nowIso()
        val storyboard = StoryboardSupport.buildStoryboard(payload, nowIso, EditingIds.storyboard())
        mutateDoc { d -> replaceStoryboard(d, storyboard) }
        return storyboard
    }

    fun updateStoryboard(storyboardId: String, payload: JsonObject): JsonObject {
        val nowIso = TimeUtil.nowIso()
        var updated: JsonObject? = null
        mutateDoc { d ->
            val existing = locateStoryboard(d, storyboardId)
            val next = StoryboardSupport.applyStoryboardUpdate(existing, payload, nowIso)
            updated = next
            replaceStoryboard(d, next)
        }
        return updated!!
    }

    fun addShot(storyboardId: String, payload: JsonObject): JsonObject {
        val nowIso = TimeUtil.nowIso()
        var created: JsonObject? = null
        mutateDoc { d ->
            val existing = locateStoryboard(d, storyboardId)
            if ((existing.strVal("mode") ?: "shots") == "beats") {
                fail("EDITING_VALIDATION_FAILED", "beats 模式故事板不能添加镜头")
            }
            val shots = existing.arrVal("shots")?.mapNotNull { it as? JsonObject } ?: emptyList()
            val shot = StoryboardSupport.buildShot(payload, shots.size + 1, nowIso)
            val board = existing.withKeys(
                mapOf(
                    "shots" to JsonArray(shots + shot),
                    "revision" to JsonPrimitive((existing.intVal("revision") ?: 1) + 1),
                    "updated_at" to JsonPrimitive(nowIso),
                ),
            )
            created = shot
            replaceStoryboard(d, board)
        }
        return created!!
    }

    fun updateShot(storyboardId: String, shotId: String, payload: JsonObject): JsonObject {
        val nowIso = TimeUtil.nowIso()
        var updated: JsonObject? = null
        mutateDoc { d ->
            val existing = locateStoryboard(d, storyboardId)
            val shots = (existing.arrVal("shots") ?: JsonArray(emptyList())).mapNotNull { it as? JsonObject }.toMutableList()
            val index = shots.indexOfFirst { it.strVal("id") == shotId }
            if (index < 0) fail("EDITING_SHOT_NOT_FOUND", "镜头不存在：$shotId")
            val shot = StoryboardSupport.buildShot(payload, shots[index].intVal("order") ?: (index + 1), nowIso, shots[index], updating = true)
            shots[index] = shot
            val board = existing.withKeys(
                mapOf(
                    "shots" to JsonArray(shots.sortedBy { it.intVal("order") ?: 0 }),
                    "revision" to JsonPrimitive((existing.intVal("revision") ?: 1) + 1),
                    "updated_at" to JsonPrimitive(nowIso),
                ),
            )
            updated = shot
            replaceStoryboard(d, board)
        }
        return updated!!
    }

    fun deleteShot(storyboardId: String, shotId: String): JsonObject {
        val nowIso = TimeUtil.nowIso()
        mutateDoc { d ->
            val existing = locateStoryboard(d, storyboardId)
            val shots = (existing.arrVal("shots") ?: JsonArray(emptyList())).mapNotNull { it as? JsonObject }
            if (shots.none { it.strVal("id") == shotId }) fail("EDITING_SHOT_NOT_FOUND", "镜头不存在：$shotId")
            val remaining = shots.filterNot { it.strVal("id") == shotId }
            val renumbered = renumberShots(existing.withKey("shots", JsonArray(remaining)), nowIso)
            val board = renumbered.withKeys(
                mapOf(
                    "revision" to JsonPrimitive((existing.intVal("revision") ?: 1) + 1),
                    "updated_at" to JsonPrimitive(nowIso),
                ),
            )
            replaceStoryboard(d, board)
        }
        return buildJsonObject { put("deleted_shot_id", shotId) }
    }

    fun approveStoryboard(storyboardId: String): JsonObject {
        val nowIso = TimeUtil.nowIso()
        var updated: JsonObject? = null
        mutateDoc { d ->
            val existing = locateStoryboard(d, storyboardId)
            val storyboard = existing.withKeys(
                mapOf(
                    "status" to JsonPrimitive("approved"),
                    "approved_by" to JsonPrimitive("user"),
                    "approved_at" to JsonPrimitive(nowIso),
                    "revision" to JsonPrimitive((existing.intVal("revision") ?: 1) + 1),
                    "updated_at" to JsonPrimitive(nowIso),
                ),
            )
            updated = storyboard
            replaceStoryboard(d, storyboard)
        }
        return updated!!
    }

    fun bindStoryboard(storyboardId: String, revisionOverride: Int? = null): JsonObject {
        val nowIso = TimeUtil.nowIso()
        var updated: JsonObject? = null
        mutateDoc { d ->
            val storyboard = locateStoryboard(d, storyboardId)
            if ((storyboard.strVal("status") ?: "draft") != "approved") {
                fail("EDITING_STORYBOARD_NOT_APPROVED", "故事板尚未批准，无法绑定到时间线")
            }
            val latestRevision = storyboard.intVal("revision") ?: 1
            val revision = revisionOverride ?: latestRevision
            if (revision < 1 || revision > latestRevision) {
                fail("EDITING_VALIDATION_FAILED", "故事板 revision 不存在：$revision")
            }
            val sequences = (d.arrVal("sequences") ?: JsonArray(emptyList())).toMutableList()
            if (sequences.isEmpty()) fail("EDITING_SEQUENCE_MISSING", "编辑工程缺少主序列")
            val seq = sequences[0] as? JsonObject ?: fail("EDITING_SEQUENCE_MISSING", "编辑工程缺少主序列")
            if (seq.boolVal("locked") == true) fail("EDITING_SEQUENCE_LOCKED", "序列已锁定")
            sequences[0] = seq.withKeys(
                mapOf(
                    "storyboard_ref" to buildJsonObject {
                        put("id", storyboardId)
                        put("revision", revision)
                    },
                    "revision" to JsonPrimitive((seq.intVal("revision") ?: 1) + 1),
                    "updated_at" to JsonPrimitive(nowIso),
                ),
            )
            updated = storyboard
            d.withKey("sequences", JsonArray(sequences))
        }
        return updated!!
    }

    fun deleteTrack(trackId: String): JsonObject {
        var removedTrack: JsonObject? = null
        mutate { seq ->
            val tracks = tracksOf(seq)
            val index = tracks.indexOfFirst { it.strVal("id") == trackId }
            if (index < 0) fail("EDITING_TRACK_NOT_FOUND", "轨道不存在：$trackId")
            val track = tracks[index]
            if (track.objVal("state")?.boolVal("locked") == true) {
                fail("EDITING_TRACK_LOCKED", "轨道已锁定：${track.strVal("name")}")
            }
            val items = track.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()
            if (items.isNotEmpty()) fail("EDITING_VALIDATION_FAILED", "只能删除空轨道")
            val type = track.strVal("type") ?: ""
            val peers = tracks.count { it.strVal("type") == type }
            if (peers <= 1 && type != "overlay") {
                fail("EDITING_VALIDATION_FAILED", "不能删除最后一条同类轨道")
            }
            tracks.removeAt(index)
            removedTrack = track
            val newIndex = HashMap<String, Int>()
            val byType = tracks.groupBy { it.strVal("type") ?: "" }
            for ((_, list) in byType) {
                list.sortedWith(compareBy<JsonObject>({ it.intVal("index") ?: 0 }, { it.strVal("id") ?: "" }))
                    .forEachIndexed { i, t -> newIndex[t.strVal("id") ?: ""] = i }
            }
            val reindexed = tracks.map { t -> t.withInt("index", newIndex[t.strVal("id") ?: ""] ?: 0) }
            withTracks(seq, reindexed)
        }
        return buildJsonObject {
            put("deleted_track_id", trackId)
            put("track_name", removedTrack?.strVal("name") ?: "")
            put("track_type", removedTrack?.strVal("type") ?: "")
        }
    }

    private data class Located(val trackIndex: Int, val itemIndex: Int, val track: JsonObject, val item: JsonObject)

    private data class RemovedItem(
        val trackIndex: Int,
        val itemId: String,
        val trackId: String,
        val trackType: String,
        val start: Int,
        val end: Int,
        val duration: Int,
        val isPrimary: Boolean,
    )

    private fun locateInTracks(tracks: List<JsonObject>, itemId: String): Located? {
        for ((ti, track) in tracks.withIndex()) {
            val items = track.arrVal("items")?.mapNotNull { it as? JsonObject } ?: continue
            val idx = items.indexOfFirst { it.strVal("id") == itemId }
            if (idx >= 0) return Located(ti, idx, track, items[idx])
        }
        return null
    }

    private fun locateInDoc(d: JsonObject, itemId: String): Located? {
        val seq = EditingDocuments.firstSequence(d) ?: return null
        return locateInTracks(tracksOf(seq), itemId)
    }

    private fun assetInDoc(d: JsonObject, assetId: String): JsonObject? =
        (d.objVal("assets")?.arrVal("items") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }
            .firstOrNull { it.strVal("id") == assetId }

    private fun findAssetInTracks(assetId: String): JsonObject? = findAsset(assetId)

    private fun writeSequenceTracks(tracks: List<JsonObject>) {
        val currentSeq = requireSequence()
        val nextSeq = withTracks(currentSeq, tracks)
        val sequences = doc.arrVal("sequences") ?: JsonArray(emptyList())
        doc = doc.withKey(
            "sequences",
            JsonArray(sequences.mapIndexed { index, element -> if (index == 0) nextSeq else element }),
        )
    }

    /**
     * Mirrors timeline start / source range / speed / curve (and audio controls through
     * normalizeAudio) from an edited linked clip to its av-group partner, mirroring PC
     * update_clip(linked=True) deltas. Throws on validation/overlap/locked-track errors; the caller
     * restores the previous document snapshot on failure.
     */
    private fun mirrorLinkedPartner(
        beforeDoc: JsonObject,
        original: JsonObject,
        updated: JsonObject,
        updatedBy: String,
        ripple: Boolean,
    ) {
        val originalId = original.strVal("id") ?: fail("EDITING_ITEM_NOT_FOUND", "条目不存在")
        val groupId = original.strVal("linked_group_id") ?: return
        val beforeSeq = EditingDocuments.firstSequence(beforeDoc)
            ?: fail("EDITING_SEQUENCE_MISSING", "编辑工程缺少主序列")
        val group = LinkedGroupSupport.findGroup(beforeSeq, groupId)
            ?: fail("EDITING_LINKED_GROUP_INVALID", "联动组不存在：$groupId")
        val memberIds = group.arrVal("item_ids")
            ?.mapNotNull { (it as? JsonPrimitive)?.takeIf { p -> p.isString }?.content } ?: emptyList()
        val partnerId = memberIds.firstOrNull { it != originalId }
            ?: fail("EDITING_LINKED_GROUP_INVALID", "联动组缺少另一片段：$groupId")
        val tracks = tracksOf(requireSequence())
        val partnerLoc = locateInTracks(tracks, partnerId)
            ?: fail("EDITING_ITEM_NOT_FOUND", "联动片段不存在：$partnerId")
        if (partnerLoc.track.objVal("state")?.boolVal("locked") == true) {
            fail("EDITING_LINKED_GROUP_INVALID", "联动组包含锁定轨道")
        }
        val partner = partnerLoc.item
        if ((partner.strVal("kind") ?: "clip") != "clip") {
            fail("EDITING_LINKED_GROUP_INVALID", "联动组只能包含 clip 片段")
        }
        val partnerSource = partner.objVal("source") ?: JsonObject(emptyMap())
        val originalSource = original.objVal("source") ?: JsonObject(emptyMap())
        val updatedSource = updated.objVal("source") ?: JsonObject(emptyMap())
        val startDelta = (updated.intVal("timeline_start_ms") ?: 0) - (original.intVal("timeline_start_ms") ?: 0)
        val inDelta = (updatedSource.intVal("in_ms") ?: 0) - (originalSource.intVal("in_ms") ?: 0)
        val outDelta = (updatedSource.intVal("out_ms") ?: 0) - (originalSource.intVal("out_ms") ?: 0)
        val partnerOldStart = partner.intVal("timeline_start_ms") ?: 0
        val partnerOldDuration = EditingDocuments.itemDurationMs(partner)
        val partnerOldEnd = partnerOldStart + partnerOldDuration
        val newStart = partnerOldStart + startDelta
        if (newStart < 0) fail("EDITING_LINKED_GROUP_INVALID", "联动片段起点不能为负")
        val newIn = (partnerSource.intVal("in_ms") ?: 0) + inDelta
        val newOut = (partnerSource.intVal("out_ms") ?: 0) + outDelta
        if (newIn < 0) fail("EDITING_SOURCE_RANGE", "联动片段素材入点不能为负")
        if (newOut <= newIn) fail("EDITING_SOURCE_RANGE", "联动片段素材范围非法")
        val assetId = partnerSource.strVal("asset_id") ?: ""
        val asset = assetInDoc(doc, assetId) ?: findAsset(assetId)
        val knownDuration = asset?.let { assetDurationMs(it) }
        val assetType = asset?.strVal("type") ?: "video"
        if (assetType != "image" && knownDuration != null && newOut > knownDuration) {
            fail("EDITING_SOURCE_RANGE", "联动片段素材出点 $newOut ms 超出素材时长 $knownDuration ms")
        }
        val nowIso = TimeUtil.nowIso()
        var candidate = partner.withKeys(
            mapOf(
                "timeline_start_ms" to JsonPrimitive(newStart),
                "source" to partnerSource.withKeys(
                    mapOf(
                        "asset_id" to JsonPrimitive(assetId),
                        "in_ms" to JsonPrimitive(newIn),
                        "out_ms" to JsonPrimitive(newOut),
                    ),
                ),
                "speed" to JsonPrimitive(updated.doubleVal("speed") ?: 1.0),
                "updated_at" to JsonPrimitive(nowIso),
                "provenance" to provenanceForUser(partner.objVal("provenance"), updatedBy),
            ),
        )
        val updatedCurve = updated["speed_curve"]
        candidate = if (updatedCurve != null && updatedCurve !is JsonNull) {
            candidate.withKey("speed_curve", updatedCurve)
        } else {
            JsonObject(candidate.filterKeys { it != "speed_curve" })
        }
        val partnerDuration = EditingDocuments.itemDurationMs(candidate)
        if (partnerDuration <= 0) fail("EDITING_VALIDATION_FAILED", "联动片段时长必须大于 0")
        val partnerTrackType = partnerLoc.track.strVal("type") ?: ""
        candidate = normalizeAudio(candidate, partnerTrackType, partnerDuration)
        candidate.objVal("transform")?.let { transform ->
            TransformSupport.normalizeTransform(transform, partnerDuration)?.let { normalized ->
                candidate = candidate.withKey("transform", normalized)
            }
        }
        val partnerItems = (partnerLoc.track.arrVal("items") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }
            .toMutableList()
        partnerItems[partnerLoc.itemIndex] = candidate
        val partnerDelta = partnerDuration - partnerOldDuration
        if (ripple && partnerDelta != 0) {
            for (j in partnerItems.indices) {
                if (j == partnerLoc.itemIndex) continue
                val other = partnerItems[j]
                val otherStart = other.intVal("timeline_start_ms") ?: 0
                if (otherStart >= partnerOldEnd) {
                    val shifted = otherStart + partnerDelta
                    if (shifted < 0) fail("EDITING_ITEM_OVERLAP", "联动波纹后时间线出现负位置")
                    partnerItems[j] = other.withInt("timeline_start_ms", shifted)
                }
            }
        }
        partnerItems.sortWith(
            compareBy<JsonObject>({ it.intVal("timeline_start_ms") ?: 0 }, { it.strVal("id") ?: "" }),
        )
        ensureNoOverlap(
            partnerLoc.track.withKey("items", JsonArray(partnerItems)),
            newStart,
            newStart + partnerDuration,
            ignoreItemId = partnerId,
        )
        tracks[partnerLoc.trackIndex] = partnerLoc.track.withKey("items", JsonArray(partnerItems))
        if (ripple && partnerDelta != 0 && partnerTrackType == "video") {
            syncSubtitleTrackAfterEdit(
                tracks,
                partnerLoc.trackIndex,
                partnerOldStart,
                partnerOldEnd,
                partnerDelta,
                newStart + partnerDuration,
            )
        }
        writeSequenceTracks(tracks)
    }

    fun linkGroup(itemIds: List<String>, updatedBy: String = "user"): JsonObject {
        val nowIso = TimeUtil.nowIso()
        var groupResult: JsonObject? = null
        mutate { seq ->
            val tracks = tracksOf(seq)
            if (itemIds.size != 2) fail("EDITING_VALIDATION_FAILED", "联动组必须恰好包含两个片段")
            if (itemIds[0] == itemIds[1]) fail("EDITING_VALIDATION_FAILED", "联动组必须包含两个不同片段")
            val located = itemIds.map { id -> locateInTracks(tracks, id) ?: fail("EDITING_ITEM_NOT_FOUND", "条目不存在：$id") }
            for (loc in located) {
                if (loc.track.objVal("state")?.boolVal("locked") == true) {
                    fail("EDITING_TRACK_LOCKED", "轨道已锁定：${loc.track.strVal("name")}")
                }
                if ((loc.item.strVal("kind") ?: "clip") != "clip") {
                    fail("EDITING_LINKED_GROUP_INVALID", "联动组只能包含 clip 片段")
                }
                if (loc.item.strVal("linked_group_id") != null) {
                    fail("EDITING_LINKED_GROUP_INVALID", "片段已经在联动组里")
                }
            }
            val videos = located.filter { it.track.strVal("type") == "video" }
            val audios = located.filter { it.track.strVal("type") == "audio" }
            if (videos.size != 1 || audios.size != 1) {
                fail("EDITING_LINKED_GROUP_INVALID", "联动组必须包含一个视频片段和一个音频片段")
            }
            val video = videos[0]
            val audio = audios[0]
            val videoSource = video.item.objVal("source")
            val audioSource = audio.item.objVal("source")
            val videoAsset = videoSource?.strVal("asset_id") ?: ""
            val audioAsset = audioSource?.strVal("asset_id") ?: ""
            if (videoAsset != audioAsset) fail("EDITING_LINKED_GROUP_INVALID", "联动组片段必须来自同一素材")
            if (videoSource?.intVal("in_ms") != audioSource?.intVal("in_ms") ||
                videoSource?.intVal("out_ms") != audioSource?.intVal("out_ms")) {
                fail("EDITING_LINKED_GROUP_INVALID", "联动组片段必须使用同一素材区间")
            }
            val groupId = EditingIds.linkedGroup()
            val group = LinkedGroupSupport.newGroup(groupId, video.item.strVal("id") ?: "", audio.item.strVal("id") ?: "", nowIso)
            for (loc in located) {
                val updated = loc.item.withKeys(
                    mapOf(
                        "linked_group_id" to JsonPrimitive(groupId),
                        "updated_at" to JsonPrimitive(nowIso),
                        "provenance" to provenanceForUser(loc.item.objVal("provenance"), updatedBy),
                    ),
                )
                val items = (loc.track.arrVal("items") ?: JsonArray(emptyList())).mapNotNull { it as? JsonObject }.toMutableList()
                items[loc.itemIndex] = updated
                tracks[loc.trackIndex] = loc.track.withKey("items", JsonArray(items))
            }
            val groups = (seq.arrVal("linked_groups") ?: JsonArray(emptyList())).toMutableList()
            groups.add(group)
            groupResult = group
            withTracks(seq.withKey("linked_groups", JsonArray(groups)), tracks)
        }
        return groupResult!!
    }

    fun unlinkGroup(groupId: String, updatedBy: String = "user"): JsonObject {
        val nowIso = TimeUtil.nowIso()
        mutate { seq ->
            val group = LinkedGroupSupport.findGroup(seq, groupId)
                ?: fail("EDITING_LINKED_GROUP_NOT_FOUND", "联动组不存在：$groupId")
            val memberIds = group.arrVal("item_ids")?.mapNotNull { (it as? JsonPrimitive)?.takeIf { p -> p.isString }?.content } ?: emptyList()
            val tracks = tracksOf(seq)
            val located = memberIds.map { id -> locateInTracks(tracks, id) ?: fail("EDITING_ITEM_NOT_FOUND", "条目不存在：$id") }
            for (loc in located) {
                if (loc.track.objVal("state")?.boolVal("locked") == true) {
                    fail("EDITING_TRACK_LOCKED", "轨道已锁定：${loc.track.strVal("name")}")
                }
            }
            for (loc in located) {
                val cleared = JsonObject(
                    loc.item.withKeys(
                        mapOf(
                            "updated_at" to JsonPrimitive(nowIso),
                            "provenance" to provenanceForUser(loc.item.objVal("provenance"), updatedBy),
                        ),
                    ).filterKeys { it != "linked_group_id" },
                )
                val items = (loc.track.arrVal("items") ?: JsonArray(emptyList())).mapNotNull { it as? JsonObject }.toMutableList()
                items[loc.itemIndex] = cleared
                tracks[loc.trackIndex] = loc.track.withKey("items", JsonArray(items))
            }
            val groups = LinkedGroupSupport.groupsOf(seq).filterNot { it.strVal("id") == groupId }
            withTracks(seq.withKey("linked_groups", JsonArray(groups)), tracks)
        }
        return buildJsonObject { put("unlinked_group_id", groupId) }
    }

    /** Creates an audio-only twin clip on an audio track for a video clip and links both as an av group. */
    fun createLinkedAudio(videoItemId: String, targetTrackId: String? = null, createdBy: String = "user"): JsonObject {
        val nowIso = TimeUtil.nowIso()
        var twinResult: JsonObject? = null
        mutate { seq ->
            val tracks = tracksOf(seq)
            val located = locateInTracks(tracks, videoItemId) ?: fail("EDITING_ITEM_NOT_FOUND", "条目不存在：$videoItemId")
            if (located.track.strVal("type") != "video") fail("EDITING_LINKED_GROUP_INVALID", "只有视频轨片段可以创建联动音频")
            if ((located.item.strVal("kind") ?: "clip") != "clip") fail("EDITING_LINKED_GROUP_INVALID", "联动组只能包含 clip 片段")
            if (located.item.strVal("linked_group_id") != null) fail("EDITING_LINKED_GROUP_INVALID", "片段已经在联动组里")
            if (located.track.objVal("state")?.boolVal("locked") == true) fail("EDITING_TRACK_LOCKED", "轨道已锁定")
            val source = located.item.objVal("source") ?: fail("EDITING_SOURCE_RANGE", "片段缺少源信息")
            val assetId = source.strVal("asset_id") ?: fail("EDITING_ASSET_NOT_FOUND", "素材不存在")
            val asset = findAsset(assetId) ?: fail("EDITING_ASSET_NOT_FOUND", "素材不存在：$assetId")
            if ((asset.strVal("type") ?: "video") != "video") fail("EDITING_VALIDATION_FAILED", "只有视频素材可以创建联动音频")
            if (asset.objVal("source")?.objVal("probe")?.boolVal("has_audio") == false) {
                fail("EDITING_VALIDATION_FAILED", "视频素材没有音轨，无法创建联动音频")
            }
            val start = located.item.intVal("timeline_start_ms") ?: 0
            val duration = EditingDocuments.itemDurationMs(located.item)
            val inMs = source.intVal("in_ms") ?: 0
            val outMs = source.intVal("out_ms") ?: 0
            val speed = (located.item.doubleVal("speed") ?: 1.0).takeIf { it > 0.0 } ?: 1.0
            var targetIndex = -1
            if (targetTrackId != null) {
                targetIndex = tracks.indexOfFirst { it.strVal("id") == targetTrackId }
                if (targetIndex < 0) fail("EDITING_TRACK_NOT_FOUND", "轨道不存在：$targetTrackId")
                if (tracks[targetIndex].strVal("type") != "audio") fail("EDITING_TRACK_TYPE_MISMATCH", "目标轨道不是音频轨")
            } else {
                targetIndex = tracks.indices.firstOrNull { ti ->
                    val tr = tracks[ti]
                    if (tr.strVal("type") != "audio") return@firstOrNull false
                    if (tr.objVal("state")?.boolVal("locked") == true) return@firstOrNull false
                    val items = tr.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()
                    items.none { item ->
                        val s = item.intVal("timeline_start_ms") ?: 0
                        val e = s + EditingDocuments.itemDurationMs(item)
                        if (item.boolVal("enabled") == false) false else start < e && start + duration > s
                    }
                } ?: -1
            }
            if (targetIndex < 0) {
                val createdTrack = createTrackObject(tracks, "audio", null, null, nowIso)
                targetIndex = tracks.indexOf(createdTrack)
            }
            val targetTrack = tracks[targetIndex]
            if (targetTrack.objVal("state")?.boolVal("locked") == true) fail("EDITING_TRACK_LOCKED", "目标轨道已锁定")
            ensureNoOverlap(targetTrack, start, start + duration)
            val groupId = EditingIds.linkedGroup()
            val twinId = EditingIds.item()
            var twin = buildJsonObject {
                put("id", twinId)
                put("kind", "clip")
                put("timeline_start_ms", start)
                put("source", buildJsonObject {
                    put("asset_id", assetId)
                    put("in_ms", inMs)
                    put("out_ms", outMs)
                })
                put("speed", speed)
                located.item["speed_curve"]?.let { if (it !is JsonNull) put("speed_curve", it) }
                put("enabled", located.item.boolVal("enabled") ?: true)
                put("fade_in_ms", 0)
                put("fade_out_ms", 0)
                put("blend_mode", "normal")
                put("name", located.item.strVal("name") ?: asset.strVal("name") ?: "clip")
                located.item.strVal("beat_id")?.let { put("beat_id", it) }
                put("linked_group_id", groupId)
                put("provenance", buildJsonObject { put("created_by", createdBy) })
                put("created_at", nowIso)
                put("updated_at", nowIso)
            }
            twin = normalizeAudio(twin, "audio", duration)
            val targetItems = (targetTrack.arrVal("items") ?: JsonArray(emptyList())).mapNotNull { it as? JsonObject }.toMutableList()
            targetItems.add(twin)
            targetItems.sortWith(compareBy<JsonObject>({ it.intVal("timeline_start_ms") ?: 0 }, { it.strVal("id") ?: "" }))
            tracks[targetIndex] = targetTrack.withKey("items", JsonArray(targetItems))
            val videoItems = (located.track.arrVal("items") !!.mapNotNull { it as? JsonObject }).toMutableList()
            videoItems[located.itemIndex] = located.item.withKeys(
                mapOf(
                    "linked_group_id" to JsonPrimitive(groupId),
                    "updated_at" to JsonPrimitive(nowIso),
                    "provenance" to provenanceForUser(located.item.objVal("provenance"), createdBy),
                ),
            )
            tracks[located.trackIndex] = located.track.withKey("items", JsonArray(videoItems))
            val group = LinkedGroupSupport.newGroup(groupId, videoItemId, twinId, nowIso)
            val groups = (seq.arrVal("linked_groups") ?: JsonArray(emptyList())).toMutableList()
            groups.add(group)
            twinResult = twin
            withTracks(seq.withKey("linked_groups", JsonArray(groups)), tracks)
        }
        return twinResult!!
    }

    fun findItem(itemId: String): JsonObject? {
        val seq = EditingDocuments.firstSequence(doc) ?: return null
        val tracks = seq.arrVal("tracks") ?: return null
        for (trackElement in tracks) {
            val track = trackElement as? JsonObject ?: continue
            val items = track.arrVal("items") ?: continue
            for (itemElement in items) {
                val item = itemElement as? JsonObject ?: continue
                if (item.strVal("id") == itemId) {
                    return item.withKeys(
                        mapOf(
                            "track_id" to JsonPrimitive(track.strVal("id") ?: ""),
                            "track_type" to JsonPrimitive(track.strVal("type") ?: ""),
                            "duration_ms" to JsonPrimitive(EditingDocuments.itemDurationMs(item)),
                            "end_ms" to JsonPrimitive(EditingDocuments.itemEndMs(item)),
                        ),
                    )
                }
            }
        }
        return null
    }

    fun clearAllItems() {
        mutate { seq ->
            val tracks = tracksOf(seq).map { it.withKey("items", JsonArray(emptyList())) }
            withTracks(seq, tracks)
        }
    }

    /** Deterministic layout: replace clears every track; append continues after the last video clip. */
    fun applyShotsList(items: JsonArray, mode: String = "replace"): JsonObject {
        val normalizedMode = if (mode == "append") "append" else "replace"
        val draft = copy()
        if (normalizedMode == "replace") draft.clearAllItems()
        var cursor = if (normalizedMode == "append") {
            EditingDocuments.sequenceDurationMs(draft.doc)
        } else 0
        val createdItems = ArrayList<JsonObject>()
        val errors = ArrayList<String>()
        for ((index, element) in items.withIndex()) {
            val item = element as? JsonObject
            if (item == null) {
                errors.add("第 ${index + 1} 段不是对象")
                continue
            }
            val assetId = item.strVal("asset_id") ?: ""
            val sourceIn = item.intVal("source_in_ms")
            val sourceOut = item.intVal("source_out_ms")
            val duration = item.intVal("duration_ms")
            val speed = item.doubleVal("speed")
            try {
                val created = draft.addClip(
                    assetId = assetId,
                    sourceInMs = sourceIn,
                    sourceOutMs = sourceOut,
                    durationMs = duration,
                    timelineStartMs = cursor,
                    speed = speed,
                    beatId = item.strVal("beat_id"),
                    name = item.strVal("name"),
                    createdBy = "agent",
                    speedCurve = item["speed_curve"],
                )
                createdItems.add(created)
                cursor += EditingDocuments.itemDurationMs(created)
            } catch (error: EditingException) {
                errors.add("第 ${index + 1} 段($assetId)：${error.message}")
            }
        }
        if (errors.isNotEmpty()) {
            fail("EDITING_SHOTS_LIST_INVALID", "镜头表无法落地：" + errors.joinToString("；").take(500))
        }
        doc = draft.doc
        return buildJsonObject {
            put("mode", normalizedMode)
            put("count", createdItems.size)
            put("total_duration_ms", cursor)
            put("items", JsonArray(createdItems))
        }
    }

    fun generateSubtitles(utterancesByAsset: Map<String, List<UtteranceSpan>>): JsonObject {
        val draft = copy()
        var created = 0
        var skipped = 0
        val videoTrack = EditingDocuments.videoTrack(draft.doc)
        val clips = (videoTrack?.arrVal("items") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }
            .filter { it.strVal("kind") == "clip" && it.boolVal("enabled") != false }
            .sortedBy { it.intVal("timeline_start_ms") ?: 0 }
        val seq = EditingDocuments.firstSequence(draft.doc)
        val existingItems = (seq?.arrVal("tracks") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }
            .firstOrNull { it.strVal("type") == "subtitle" }
            ?.arrVal("items")
            ?.mapNotNull { it as? JsonObject }
            ?: emptyList()
        val existing = existingItems.mapNotNull { item ->
            val content = item.objVal("text")?.strVal("content") ?: return@mapNotNull null
            Triple(item.intVal("timeline_start_ms") ?: 0, item.intVal("duration_ms") ?: 0, content)
        }.toMutableList()
        if (clips.isEmpty()) {
            return buildJsonObject {
                put("created", 0)
                put("skipped", 0)
            }
        }
        val planned = ArrayList<Triple<Int, Int, String>>()
        for (clip in clips) {
            val source = clip.objVal("source") ?: continue
            val assetId = source.strVal("asset_id") ?: continue
            val utterances = utterancesByAsset[assetId] ?: continue
            val inMs = source.intVal("in_ms") ?: 0
            val outMs = source.intVal("out_ms") ?: 0
            val speed = (clip.doubleVal("speed") ?: 1.0).takeIf { it > 0.0 } ?: 1.0
            val curve = SpeedCurveSupport.parseCurve(clip["speed_curve"])
            val clipStart = clip.intVal("timeline_start_ms") ?: 0
            val clipDuration = EditingDocuments.itemDurationMs(clip)
            for (utterance in utterances.sortedBy { it.startMs }) {
                val text = utterance.text.trim()
                if (text.isEmpty()) continue
                if (utterance.endMs <= inMs || utterance.startMs >= outMs) continue
                val segStart = max(utterance.startMs, inMs)
                val segEnd = kotlin.math.min(utterance.endMs, outMs)
                if (segEnd - segStart < 300) {
                    skipped += 1
                    continue
                }
                val startLocal = SpeedCurveSupport.timelineLocalMs(
                    segStart.toDouble(), inMs, outMs, speed, curve, clipDuration,
                )
                val endLocal = SpeedCurveSupport.timelineLocalMs(
                    segEnd.toDouble(), inMs, outMs, speed, curve, clipDuration,
                )
                var start = clipStart + floor(startLocal).toInt()
                var end = clipStart + ceil(endLocal).toInt()
                start = start.coerceIn(clipStart, clipStart + clipDuration - 1)
                end = end.coerceIn(start + 1, clipStart + clipDuration)
                if (end - start < 300) {
                    skipped += 1
                    continue
                }
                val overlap = (existing + planned).any { (s, d, _) -> start < s + d && end > s }
                if (overlap) {
                    skipped += 1
                    continue
                }
                if ((existing + planned).any { (s, _, c) -> c == text && abs(s - start) < 300 }) {
                    skipped += 1
                    continue
                }
                try {
                    draft.addText(
                        buildJsonObject {
                            put("content", text)
                            put("timeline_start_ms", start)
                            put("duration_ms", end - start)
                            put("role", "subtitle")
                        },
                        createdBy = "system",
                    )
                    planned.add(Triple(start, end - start, text))
                    created += 1
                } catch (_: EditingException) {
                    skipped += 1
                }
            }
        }
        if (created > 0) doc = draft.doc
        return buildJsonObject {
            put("created", created)
            put("skipped", skipped)
        }
    }
}
