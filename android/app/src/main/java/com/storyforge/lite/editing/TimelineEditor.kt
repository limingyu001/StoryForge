package com.storyforge.lite.editing

import com.storyforge.lite.core.TimeUtil
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.max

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
        val next = transform(seq)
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

    private fun itemDurationFrom(inMs: Int, outMs: Int, speed: Double): Int =
        max(1, ceil((outMs - inMs).toDouble() / speed).toInt())

    fun defaultPosition(role: String): JsonObject = buildJsonObject {
        put("anchor", "center")
        put("x_pct", 50)
        put("y_pct", if (role == "title") 15 else if (role == "subtitle") 82 else 50)
    }

    fun defaultTextStyle(role: String): JsonObject = buildJsonObject {
        put("alignment", "center")
        put("position", defaultPosition(role))
        put("font", buildJsonObject {
            put("family", "Noto Sans SC")
            put("size_px", 54)
            put("weight", 600)
        })
        put("fill", buildJsonObject {
            put("color", "#FFFFFF")
            put("opacity", 1.0)
        })
        put("stroke", buildJsonObject {
            put("color", "#000000")
            put("opacity", 0.9)
            put("width_px", 4)
        })
        put("shadow", buildJsonObject {
            put("color", "#000000")
            put("opacity", 0.35)
            put("blur_px", 6.0)
            put("offset_x_px", 0.0)
            put("offset_y_px", 2.0)
        })
        put("background", buildJsonObject {
            put("color", "#000000")
            put("opacity", 0.0)
            put("padding_px", 0)
        })
        put("line_height", 1.25)
        put("max_chars_per_line", 18)
    }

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
        val outMs = sourceOutMs ?: if (durationMs != null) {
            inMs + ceil(durationMs * speed).toInt()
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
    ): JsonObject {
        val asset = findAsset(assetId) ?: fail("EDITING_ASSET_NOT_FOUND", "素材不存在：$assetId")
        val nowIso = TimeUtil.nowIso()
        val speedValue = speed ?: 1.0
        if (speedValue < 0.25 || speedValue > 4.0) fail("EDITING_VALIDATION_FAILED", "speed 需在 0.25–4.0 之间")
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
            val (inMs, outMs) = resolveClipRange(asset, sourceInMs, sourceOutMs, durationMs, speedValue)
            val duration = itemDurationFrom(inMs, outMs, speedValue)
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

    fun updateItem(itemId: String, payload: JsonObject, updatedBy: String = "agent"): JsonObject {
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
                            inMs + ceil(durationCandidate * speed).toInt()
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
                            "source" to buildJsonObject {
                                put("asset_id", assetId)
                                put("in_ms", range.first)
                                put("out_ms", range.second)
                            },
                        ),
                    )
                } else {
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
                    (payload.objVal("text_style") ?: payload.objVal("style"))?.let { style = style.withKeys(it) }
                    payload.objVal("position")?.let { pos ->
                        style = style.withKey("position", (style.objVal("position") ?: defaultPosition(role)).withKeys(pos))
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
                payload.boolVal("enabled")?.let { next = next.withKey("enabled", JsonPrimitive(it)) }
                payload.strVal("beat_id")?.let { next = next.withText("beat_id", it) }
                payload.strVal("name")?.let { next = next.withText("name", it.take(200)) }
                payload.intVal("fade_in_ms")?.let { next = next.withInt("fade_in_ms", max(0, it)) }
                payload.intVal("fade_out_ms")?.let { next = next.withInt("fade_out_ms", max(0, it)) }
                val provenance = next.objVal("provenance") ?: buildJsonObject { put("created_by", "agent") }
                next = next.withKey("provenance", provenance.withText("updated_by", updatedBy))
                next = next.withText("updated_at", nowIso)

                val newDuration = EditingDocuments.itemDurationMs(next)
                if (newDuration <= 0) fail("EDITING_VALIDATION_FAILED", "条目时长必须大于 0")
                val enabledNext = next.boolVal("enabled") != false
                val replacement = items.toMutableList()
                replacement[index] = next
                if (enabledNext) {
                    val withoutSelf = track.withKey(
                        "items",
                        JsonArray(replacement.filterIndexed { i, _ -> i != index }),
                    )
                    ensureNoOverlap(withoutSelf, newStart, newStart + newDuration)
                }
                val delta = newDuration - oldDuration
                if (payload.boolVal("ripple") == true && delta != 0 && enabledNext) {
                    for (j in index + 1 until replacement.size) {
                        val item = replacement[j]
                        val shifted = (item.intVal("timeline_start_ms") ?: 0) + delta
                        if (shifted < 0) fail("EDITING_ITEM_OVERLAP", "ripple 后时间线出现负位置")
                        replacement[j] = item.withInt("timeline_start_ms", shifted)
                    }
                    val sorted = replacement.sortedWith(
                        compareBy<JsonObject>({ it.intVal("timeline_start_ms") ?: 0 }, { it.strVal("id") ?: "" }),
                    )
                    val spans = ArrayList<IntArray>()
                    for (item in sorted) {
                        if (item.boolVal("enabled") == false) continue
                        val s = item.intVal("timeline_start_ms") ?: 0
                        val e = s + EditingDocuments.itemDurationMs(item)
                        for (span in spans) {
                            if (s < span[1] && e > span[0]) fail("EDITING_ITEM_OVERLAP", "ripple 后同轨条目时间重叠")
                        }
                        spans.add(intArrayOf(s, e))
                    }
                    replacement.clear()
                    replacement.addAll(sorted)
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

    fun deleteItem(itemId: String, mode: String = "lift"): JsonObject {
        val normalizedMode = if (mode == "ripple") "ripple" else "lift"
        var info: JsonObject? = null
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
                val removed = items.removeAt(index)
                val duration = EditingDocuments.itemDurationMs(removed)
                val removedStart = removed.intVal("timeline_start_ms") ?: 0
                if (normalizedMode == "ripple") {
                    for (j in index until items.size) {
                        val shifted = (items[j].intVal("timeline_start_ms") ?: 0) - duration
                        if (shifted < 0) fail("EDITING_VALIDATION_FAILED", "ripple 后时间线出现负位置")
                        items[j] = items[j].withInt("timeline_start_ms", shifted)
                    }
                }
                tracks[trackIndex] = track.withKey("items", JsonArray(items))
                if (normalizedMode == "ripple" && (track.strVal("type") ?: "") == "video") {
                    val removedEnd = removedStart + duration
                    for (ti in tracks.indices) {
                        if (ti == trackIndex) continue
                        val other = tracks[ti]
                        if (other.strVal("type") != "subtitle") continue
                        val otherItems = other.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()
                        val adjusted = ArrayList<JsonObject>()
                        for (item in otherItems) {
                            if (item.objVal("provenance")?.strVal("created_by") == "system") {
                                val s = item.intVal("timeline_start_ms") ?: 0
                                val e = s + EditingDocuments.itemDurationMs(item)
                                if (s < removedEnd && e > removedStart) continue
                                if (s >= removedEnd) {
                                    adjusted.add(item.withInt("timeline_start_ms", max(0, s - duration)))
                                    continue
                                }
                            }
                            adjusted.add(item)
                        }
                        tracks[ti] = other.withKey("items", JsonArray(adjusted))
                    }
                }
                info = buildJsonObject {
                    put("deleted_item_id", itemId)
                    put("track_id", track.strVal("id") ?: "")
                    put("mode", normalizedMode)
                    put("duration_ms", duration)
                    put("timeline_start_ms", removedStart)
                }
                found = true
                break
            }
            if (!found) fail("EDITING_ITEM_NOT_FOUND", "条目不存在：$itemId")
            withTracks(seq, tracks)
        }
        return info!!
    }

    fun moveItemToTrack(itemId: String, targetTrackId: String, timelineStartMs: Int? = null): JsonObject {
        val nowIso = TimeUtil.nowIso()
        var moved: JsonObject? = null
        mutate { seq ->
            val tracks = tracksOf(seq)
            val targetTrack = tracks.firstOrNull { it.strVal("id") == targetTrackId }
                ?: fail("EDITING_TRACK_NOT_FOUND", "轨道不存在：$targetTrackId")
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
            val kind = foundItem.strVal("kind") ?: "clip"
            val targetType = targetTrack.strVal("type") ?: ""
            if (kind == "text") {
                if (targetType != "subtitle" && targetType != "overlay") fail("EDITING_TRACK_TYPE_MISMATCH", "文字只能移动到字幕/叠加轨")
            } else {
                val assetId = foundItem.objVal("source")?.strVal("asset_id") ?: ""
                val assetType = findAsset(assetId)?.strVal("type") ?: "video"
                if (assetType == "audio" && targetType != "audio") fail("EDITING_TRACK_TYPE_MISMATCH", "音频素材只能移动到音频轨")
                if (assetType != "audio" && targetType != "video") fail("EDITING_TRACK_TYPE_MISMATCH", "视频/图片素材只能移动到视频轨")
            }
            val start = timelineStartMs ?: (foundItem.intVal("timeline_start_ms") ?: 0)
            if (start < 0) fail("EDITING_VALIDATION_FAILED", "timeline_start_ms 不能为负")
            val duration = EditingDocuments.itemDurationMs(foundItem)
            ensureNoOverlap(targetTrack, start, start + duration)
            val sourceItems = (sourceTrack.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()).toMutableList()
            val movedItem = sourceItems.removeAt(itemIndex).withInt("timeline_start_ms", start).withText("updated_at", nowIso)
            tracks[sourceIndex] = sourceTrack.withKey("items", JsonArray(sourceItems))
            val targetIndex = tracks.indexOfFirst { it.strVal("id") == targetTrackId }
            val targetItems = (tracks[targetIndex].arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()).toMutableList()
            targetItems.add(movedItem)
            targetItems.sortWith(compareBy<JsonObject>({ it.intVal("timeline_start_ms") ?: 0 }, { it.strVal("id") ?: "" }))
            tracks[targetIndex] = tracks[targetIndex].withKey("items", JsonArray(targetItems))
            moved = movedItem
            withTracks(seq, tracks)
        }
        return moved!!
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
            payload.objVal("text_style")?.let { style = style.withKeys(it) }
            payload.objVal("position")?.let { pos ->
                style = style.withKey("position", style.objVal("position")!!.withKeys(pos))
            }
            val styleId = payload.strVal("style_id")
            val text = buildJsonObject {
                put("content", content)
                put("role", role)
                put("language", "zh-CN")
                put("style", style)
                styleId?.let { put("style_id", it) }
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

    /** Keeps system-generated subtitles in sync when a video clip's duration changes with ripple. */
    private fun syncSubtitleTrackAfterEdit(
        tracks: MutableList<JsonObject>,
        sourceTrackIndex: Int,
        oldStart: Int,
        oldEnd: Int,
        delta: Int,
        newEnd: Int,
    ) {
        for (ti in tracks.indices) {
            if (ti == sourceTrackIndex) continue
            val track = tracks[ti]
            if (track.strVal("type") != "subtitle") continue
            val items = track.arrVal("items")?.mapNotNull { it as? JsonObject } ?: emptyList()
            val adjusted = ArrayList<JsonObject>()
            for (item in items) {
                if (item.objVal("provenance")?.strVal("created_by") != "system") {
                    adjusted.add(item)
                    continue
                }
                val s = item.intVal("timeline_start_ms") ?: 0
                val e = s + EditingDocuments.itemDurationMs(item)
                if (delta < 0) {
                    val tailStart = max(oldStart, newEnd)
                    if (s >= tailStart && s < oldEnd) continue
                    if (s < tailStart && e > tailStart) {
                        adjusted.add(item.withInt("duration_ms", max(1, tailStart - s)))
                        continue
                    }
                }
                if (s >= oldEnd) {
                    adjusted.add(item.withInt("timeline_start_ms", max(0, s + delta)))
                } else {
                    adjusted.add(item)
                }
            }
            tracks[ti] = track.withKey("items", JsonArray(adjusted))
        }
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
                var start = clipStart + floor((segStart - inMs) / speed).toInt()
                var end = clipStart + ceil((segEnd - inMs) / speed).toInt()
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
