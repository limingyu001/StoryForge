package com.storyforge.lite.analysis

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.put
import java.util.Locale
import kotlin.math.max
import kotlin.math.min

data class BuiltChunk(
    val chunkKey: String,
    val kind: String,
    val ref: String,
    val text: String,
    val entityId: String? = null,
    val sceneId: String? = null,
    val startMs: Int? = null,
    val endMs: Int? = null,
    val metadata: JsonObject = JsonObject(emptyMap()),
)

data class ChunkBuildResult(val chunks: List<BuiltChunk>, val warnings: List<WarningInfo>)

/** Port of backend/app/services/chunk_builder.py (seven chunk kinds, JSON Pointer refs, PC text format). */
object ChunkBuilder {
    const val TARGET_CHARS = 1000
    const val MAX_CHARS = 2000
    const val OVERLAP_CHARS = 100
    const val SHORT_TEXT_LIMIT = 1200
    private val SENTENCE_BOUNDARY = Regex("(?<=[。！？!?；;.\\n])")

    fun textSha256(text: String): String = AnalysisJson.sha256Hex(text)

    fun formatMs(value: Int?, millis: Boolean = true): String {
        if (value == null) return "--:--"
        val v = max(0, value)
        val minutes = v / 60_000
        val remainder = v % 60_000
        val seconds = remainder / 1000
        val ms = remainder % 1000
        return if (millis) String.format(Locale.US, "%02d:%02d.%03d", minutes, seconds, ms)
        else String.format(Locale.US, "%02d:%02d", minutes, seconds)
    }

    fun formatSpan(start: Int?, end: Int?, millis: Boolean = true): String =
        formatMs(start, millis) + " - " + formatMs(end, millis)

    fun splitText(
        text: String,
        target: Int = TARGET_CHARS,
        hardLimit: Int = MAX_CHARS,
        overlap: Int = OVERLAP_CHARS,
    ): List<String> {
        val normalized = text.trim().split(Regex("\\s+")).filter { it.isNotEmpty() }.joinToString(" ")
        if (normalized.isEmpty()) return emptyList()
        if (normalized.length <= SHORT_TEXT_LIMIT) return listOf(normalized)
        val pieces = SENTENCE_BOUNDARY.split(normalized).filter { it.isNotEmpty() }
        val parts = ArrayList<String>()
        var current = StringBuilder()
        for (piece in pieces) {
            if (piece.length > hardLimit) {
                var offset = 0
                while (offset < piece.length) {
                    val segment = piece.substring(offset, min(offset + hardLimit, piece.length))
                    if (current.isNotEmpty()) {
                        parts.add(current.toString())
                        current = StringBuilder()
                    }
                    parts.add(segment)
                    offset += hardLimit
                }
                continue
            }
            if (current.isNotEmpty() && current.length + piece.length > target) {
                parts.add(current.toString())
                current = StringBuilder(if (overlap > 0) current.toString().takeLast(overlap) else "")
            }
            current.append(piece)
            if (current.length >= hardLimit) {
                parts.add(current.toString())
                current = StringBuilder()
            }
        }
        if (current.isNotEmpty()) parts.add(current.toString())

        val bounded = ArrayList<String>()
        for (part in parts) {
            var value = part.trim()
            if (value.isEmpty()) continue
            while (value.length > hardLimit) {
                bounded.add(value.take(hardLimit))
                value = if (overlap > 0) value.substring((hardLimit - overlap).coerceAtLeast(0)) else value.substring(hardLimit)
            }
            if (value.isNotEmpty()) bounded.add(value)
        }
        return bounded
    }

    // --- JSON accessors mirroring the Python helpers ----------------------

    private fun asStr(value: JsonElement?): String {
        val primitive = value as? JsonPrimitive ?: return ""
        if (!primitive.isString) return ""
        return primitive.content.trim()
    }

    private fun asInt(value: JsonElement?): Int? {
        val primitive = value as? JsonPrimitive ?: return null
        if (primitive.isString) return null
        return primitive.intOrNull
    }

    private fun asNumber(value: JsonElement?): Double? {
        val primitive = value as? JsonPrimitive ?: return null
        if (primitive.isString) return null
        return primitive.doubleOrNull
    }

    private fun asList(value: JsonElement?): List<JsonElement> = (value as? JsonArray)?.toList() ?: emptyList()

    private fun asDict(value: JsonElement?): JsonObject = value as? JsonObject ?: JsonObject(emptyMap())

    private fun spanOf(value: JsonElement?): Pair<Int?, Int?> {
        val obj = value as? JsonObject ?: return null to null
        return asInt(obj["start_ms"]) to asInt(obj["end_ms"])
    }

    private fun join(items: List<String>, separator: String = "、"): String =
        items.filter { it.isNotEmpty() }.joinToString(separator)

    private fun labelList(items: List<JsonElement>): List<String> {
        val labels = ArrayList<String>()
        for (item in items) {
            val dict = item as? JsonObject ?: continue
            val label = asStr(dict["label"])
            if (label.isNotEmpty()) labels.add(label)
        }
        return labels
    }

    private fun stringListRaw(value: JsonElement?): JsonArray = value as? JsonArray ?: JsonArray(emptyList())

    private fun sceneText(
        scene: JsonObject,
        utterances: List<JsonObject>,
        events: List<JsonObject>,
        changes: List<JsonObject>,
    ): String {
        val (start, end) = spanOf(scene["span"])
        val sceneId = asStr(scene["scene_id"]).ifEmpty { "scene" }
        val role = asStr(scene["narrative_role"]).ifEmpty { "未知" }
        val tags = join(asList(scene["tags"]).map { asStr(it) })
        val lines = ArrayList<String>()
        lines.add("场景 " + sceneId + "，时间 " + formatSpan(start, end) + "，叙事角色：" + role + (if (tags.isNotEmpty()) "，标签：" + tags + "。" else "。"))
        val summary = asStr(scene["summary"])
        if (summary.isNotEmpty()) lines.add("画面：" + summary)
        val crossModal = asList(scene["cross_modal"]).map { asStr(it) }.filter { it.isNotEmpty() }
        if (crossModal.isNotEmpty()) {
            lines.add("跨模态：")
            crossModal.forEach { lines.add("- " + it) }
        }
        val dialogues = ArrayList<String>()
        for (utterance in utterances) {
            val text = asStr(utterance["text"])
            if (text.isEmpty()) continue
            val (uStart, uEnd) = spanOf(utterance["span"])
            dialogues.add("  [" + formatSpan(uStart, uEnd) + "] " + text)
        }
        if (dialogues.isNotEmpty()) {
            lines.add("对白：")
            lines.addAll(dialogues)
        }
        val eventLabels = labelList(events)
        if (eventLabels.isNotEmpty()) lines.add("声音事件：" + eventLabels.joinToString("；"))
        val changeLines = ArrayList<String>()
        for (change in changes) {
            val description = asStr(change["description"])
            if (description.isEmpty()) continue
            val (cStart, cEnd) = spanOf(change["span"])
            changeLines.add("- " + description + "（" + formatSpan(cStart, cEnd, false) + "）")
        }
        if (changeLines.isNotEmpty()) {
            lines.add("视觉变化：")
            lines.addAll(changeLines)
        }
        return lines.joinToString("\n")
    }

    private fun overallText(detail: JsonObject, index: JsonObject): String {
        val overall = asDict(detail["overall"])
        val indexOverall = asDict(index["overall"])
        fun pick(vararg keys: String): String {
            for (key in keys) {
                val value = asStr(overall[key]).ifEmpty { asStr(indexOverall[key]) }
                if (value.isNotEmpty()) return value
            }
            return ""
        }
        val title = pick("title")
        val oneLine = pick("one_line_summary")
        val contentType = pick("content_type")
        val summary = pick("summary")
        var keywords = asList(overall["keywords"]).mapNotNull { (it as? JsonPrimitive)?.content?.trim()?.takeIf(String::isNotEmpty) }
        if (keywords.isEmpty()) keywords = asList(indexOverall["keywords"]).mapNotNull { (it as? JsonPrimitive)?.content?.trim()?.takeIf(String::isNotEmpty) }
        var tone = asList(overall["tone"]).mapNotNull { (it as? JsonPrimitive)?.content?.trim()?.takeIf(String::isNotEmpty) }
        if (tone.isEmpty()) tone = asList(indexOverall["tone"]).mapNotNull { (it as? JsonPrimitive)?.content?.trim()?.takeIf(String::isNotEmpty) }
        val lines = ArrayList<String>()
        lines.add("整体分析")
        if (title.isNotEmpty()) lines.add("标题：" + title)
        if (oneLine.isNotEmpty()) lines.add("一句话摘要：" + oneLine)
        if (contentType.isNotEmpty()) lines.add("类型：" + contentType)
        if (tone.isNotEmpty()) lines.add("情绪：" + join(tone))
        if (keywords.isNotEmpty()) lines.add("关键词：" + join(keywords))
        if (summary.isNotEmpty()) lines.add("完整摘要：" + summary)
        val insights = asList(overall["cross_modal_insights"]).map { asStr(it) }.filter { it.isNotEmpty() }
        if (insights.isNotEmpty()) {
            lines.add("跨模态洞察：")
            insights.forEach { lines.add("- " + it) }
        }
        val suggestions = ArrayList<String>()
        for (element in asList(overall["editing_suggestions"])) {
            val item = element as? JsonObject ?: continue
            val suggestion = asStr(item["suggestion"])
            val reason = asStr(item["reason"])
            val (start, end) = spanOf(item["span"])
            if (suggestion.isEmpty()) continue
            val prefix = if (start != null) "[" + formatSpan(start, end, false) + "] " else ""
            suggestions.add("- " + prefix + suggestion + (if (reason.isNotEmpty()) "（原因：" + reason + "）" else ""))
        }
        if (suggestions.isNotEmpty()) {
            lines.add("剪辑建议：")
            lines.addAll(suggestions)
        }
        return lines.joinToString("\n")
    }

    private fun sceneMap(detail: JsonObject): Pair<List<JsonObject>, Map<String, JsonObject>> {
        val scenes = asList(detail["scenes"]).mapNotNull { it as? JsonObject }
        val byId = LinkedHashMap<String, JsonObject>()
        for (scene in scenes) byId[asStr(scene["scene_id"])] = scene
        return scenes to byId
    }

    private fun sceneForTime(scenes: List<JsonObject>, start: Int?, end: Int?): JsonObject? {
        if (start == null) return null
        val finish = end ?: start
        for (scene in scenes) {
            val (sStart, sEnd) = spanOf(scene["span"])
            if (sStart == null || sEnd == null) continue
            if (start < sEnd && sStart < finish) return scene
        }
        return null
    }

    private data class FrameCandidate(
        val segmentIndex: Int,
        val frameIndex: Int,
        val segment: JsonObject,
        val frame: JsonObject,
        val scene: JsonObject?,
        val description: String,
        val rank: Int,
    )

    private fun frameChunkCandidates(detail: JsonObject, scenes: List<JsonObject>): List<FrameCandidate> {
        val candidates = ArrayList<FrameCandidate>()
        val segments = asList(asDict(detail["dimensions"])["visual"].let { (it as? JsonObject)?.get("segments") })
        for ((segmentIndex, element) in segments.withIndex()) {
            val segment = element as? JsonObject ?: continue
            val segmentId = asStr(segment["scene_id"]).ifEmpty { asStr(segment["segment_id"]) }
            var scene: JsonObject? = scenes.firstOrNull { asStr(it["scene_id"]) == segmentId }
            if (scene == null && segmentIndex < scenes.size) scene = scenes[segmentIndex]
            val frames = asList(segment["frames"])
            for ((frameIndex, frameElement) in frames.withIndex()) {
                val frame = frameElement as? JsonObject ?: continue
                val description = asStr(frame["description"])
                if (description.isEmpty()) continue
                val reason = asStr(frame["reason"]).ifEmpty { "sample" }
                val highlight = (scene?.get("highlight") as? JsonPrimitive)?.takeIf { !it.isString }?.booleanOrNull ?: false
                val rank = when {
                    reason == "change" -> 0
                    highlight -> 1
                    reason == "anchor" -> 2
                    else -> 3
                }
                candidates.add(FrameCandidate(segmentIndex, frameIndex, segment, frame, scene, description, rank))
            }
        }
        return candidates
    }

    private fun metadata(
        sourceVideo: String,
        scene: JsonObject? = null,
        extra: LinkedHashMap<String, JsonElement?> = LinkedHashMap(),
    ): JsonObject {
        return buildJsonObject {
            put("source_video", sourceVideo)
            if (scene != null) {
                val sceneId = asStr(scene["scene_id"])
                put("scene_id", if (sceneId.isNotEmpty()) JsonPrimitive(sceneId) else JsonNull)
                put("tags", buildJsonArray {
                    asList(scene["tags"]).forEach { item -> val tag = asStr(item); if (tag.isNotEmpty()) add(JsonPrimitive(tag)) }
                })
                val role = asStr(scene["narrative_role"])
                put("narrative_role", if (role.isNotEmpty()) JsonPrimitive(role) else JsonNull)
                val highlight = (scene["highlight"] as? JsonPrimitive)?.takeIf { !it.isString }?.booleanOrNull ?: false
                put("highlight", highlight)
            }
            for ((key, value) in extra) {
                if (value != null) put(key, value)
            }
        }
    }

    private fun uniqueKey(key: String, used: MutableSet<String>): String {
        var candidate = key
        var counter = 2
        while (candidate in used) {
            candidate = key + "_" + counter
            counter += 1
        }
        used.add(candidate)
        return candidate
    }

    private fun modalities(scene: JsonObject): JsonArray {
        val modes = ArrayList<String>()
        modes.add("visual")
        if (asList(scene["utterance_ids"]).isNotEmpty()) modes.add("speech")
        if (asList(scene["audio_event_ids"]).isNotEmpty()) modes.add("audio")
        return JsonArray(modes.map { JsonPrimitive(it) })
    }

    fun buildChunks(detail: JsonObject, index: JsonObject, maxFrameChunks: Int = 2000): ChunkBuildResult {
        val warnings = ArrayList<WarningInfo>()
        val chunks = ArrayList<BuiltChunk>()
        val meta = asDict(detail["meta"])
        val sourceVideo = asStr(meta["source_video"]).ifEmpty { asStr(index["source_video"]) }
        val duration = asInt(meta["duration_ms"])
        val mediaType = asStr(meta["media_type"]).ifEmpty { "video" }
        val isImage = mediaType == "image"
        val (scenes, scenesById) = sceneMap(detail)
        val dimensions = asDict(detail["dimensions"])
        val utterances = asList(asDict(dimensions["speech"])["utterances"]).mapNotNull { it as? JsonObject }
        val events = asList(asDict(dimensions["audio"])["events"]).mapNotNull { it as? JsonObject }
        val changes = asList(asDict(dimensions["visual"])["changes"]).mapNotNull { it as? JsonObject }
        val utterancesById = LinkedHashMap<String, JsonObject>()
        for (item in utterances) utterancesById[asStr(item["utterance_id"])] = item
        val eventsById = LinkedHashMap<String, JsonObject>()
        for (item in events) eventsById[asStr(item["event_id"])] = item
        val utteranceScene = HashMap<String, JsonObject>()
        val eventScene = HashMap<String, JsonObject>()
        for (scene in scenes) {
            for (utteranceId in asList(scene["utterance_ids"])) utteranceScene[asStr(utteranceId)] = scene
            for (eventId in asList(scene["audio_event_ids"])) eventScene[asStr(eventId)] = scene
        }

        // --- overall ---
        val overallTextValue = overallText(detail, index)
        if (overallTextValue.isNotEmpty()) {
            val overall = asDict(detail["overall"])
            val extra = LinkedHashMap<String, JsonElement?>()
            extra["title"] = JsonPrimitive(asStr(overall["title"]))
            extra["content_type"] = JsonPrimitive(asStr(overall["content_type"]))
            extra["tone"] = stringListRaw(overall["tone"])
            extra["keywords"] = stringListRaw(overall["keywords"])
            if (isImage) extra["media_type"] = JsonPrimitive(mediaType)
            chunks.add(
                BuiltChunk(
                    chunkKey = "overall",
                    kind = "overall",
                    ref = "/overall",
                    text = overallTextValue,
                    startMs = if (isImage) null else 0,
                    endMs = if (isImage) null else duration,
                    metadata = metadata(sourceVideo, null, extra),
                ),
            )
        }

        // --- scenes ---
        val rawScenes = asList(detail["scenes"]).mapNotNull { it as? JsonObject }
        for ((sceneIndex, scene) in rawScenes.withIndex()) {
            val sceneId = asStr(scene["scene_id"])
            val sceneUtterances = asList(scene["utterance_ids"]).mapNotNull { id -> utterancesById[asStr(id)] }
            val sceneEvents = asList(scene["audio_event_ids"]).mapNotNull { id -> eventsById[asStr(id)] }
            val sceneChanges = changes.filter { asStr(it["scene_id"]) == sceneId }
            val text = sceneText(scene, sceneUtterances, sceneEvents, sceneChanges)
            if (text.isEmpty()) continue
            val (start, end) = spanOf(scene["span"])
            val extra = LinkedHashMap<String, JsonElement?>()
            extra["modalities"] = modalities(scene)
            chunks.add(
                BuiltChunk(
                    chunkKey = uniqueKey("scene_" + sceneId.ifEmpty { sceneIndex.toString() }, HashSet()),
                    kind = "scene",
                    ref = "/scenes/" + sceneIndex,
                    text = text,
                    entityId = sceneId.ifEmpty { null },
                    sceneId = sceneId.ifEmpty { null },
                    startMs = start,
                    endMs = end,
                    metadata = metadata(sourceVideo, scene, extra),
                ),
            )
        }

        // --- utterances ---
        for ((utteranceIndex, utterance) in utterances.withIndex()) {
            val text = asStr(utterance["text"])
            if (text.isEmpty()) continue
            val utteranceId = asStr(utterance["utterance_id"]).ifEmpty { String.format(Locale.US, "uttr_%04d", utteranceIndex + 1) }
            val (start, end) = spanOf(utterance["span"])
            val scene = utteranceScene[utteranceId] ?: sceneForTime(scenes, start, end)
            val lines = ArrayList<String>()
            lines.add("[" + formatSpan(start, end) + "] " + text)
            if (scene != null) {
                val summary = asStr(scene["summary"])
                if (summary.isNotEmpty()) lines.add("场景：" + summary)
            }
            val extra = LinkedHashMap<String, JsonElement?>()
            extra["modalities"] = JsonArray(listOf(JsonPrimitive("speech")))
            val language = asStr(utterance["language"])
            if (language.isNotEmpty()) extra["language"] = JsonPrimitive(language)
            val status = asStr(utterance["status"])
            if (status.isNotEmpty()) extra["status"] = JsonPrimitive(status)
            chunks.add(
                BuiltChunk(
                    chunkKey = uniqueKey(utteranceId, HashSet()),
                    kind = "utterance",
                    ref = "/dimensions/speech/utterances/" + utteranceIndex,
                    text = lines.joinToString("\n"),
                    entityId = utteranceId,
                    sceneId = scene?.let { asStr(it["scene_id"]).ifEmpty { null } },
                    startMs = start,
                    endMs = end,
                    metadata = metadata(sourceVideo, scene, extra),
                ),
            )
        }

        // --- key moments ---
        val rawMoments = asList(detail["key_moments"]).mapNotNull { it as? JsonObject }
        for ((momentIndex, moment) in rawMoments.withIndex()) {
            val momentId = asStr(moment["moment_id"]).ifEmpty { String.format(Locale.US, "moment_%04d", momentIndex + 1) }
            val scene = scenesById[asStr(moment["scene_id"])]
            val (start, end) = spanOf(moment["span"])
            val title = asStr(moment["title"])
            val description = asStr(moment["description"])
            val reason = asStr(moment["reason"])
            val modalities = asList(moment["modalities"]).map { asStr(it) }.filter { it.isNotEmpty() }
            if (title.isEmpty() && description.isEmpty() && reason.isEmpty()) continue
            val lines = ArrayList<String>()
            lines.add(if (title.isNotEmpty()) "关键瞬间：" + title else "关键瞬间")
            if (start != null) lines.add("时间：" + formatSpan(start, end))
            if (description.isNotEmpty()) lines.add("描述：" + description)
            if (reason.isNotEmpty()) lines.add("原因：" + reason)
            if (modalities.isNotEmpty()) lines.add("模态：" + join(modalities))
            if (scene != null) {
                val summary = asStr(scene["summary"])
                if (summary.isNotEmpty()) lines.add("场景：" + summary)
            }
            val extra = LinkedHashMap<String, JsonElement?>()
            if (modalities.isNotEmpty()) extra["modalities"] = JsonArray(modalities.map { JsonPrimitive(it) })
            val momentRef = asStr(moment["detail_ref"])
            if (momentRef.isNotEmpty()) extra["moment_ref"] = JsonPrimitive(momentRef)
            val sceneId = asStr(moment["scene_id"])
            chunks.add(
                BuiltChunk(
                    chunkKey = uniqueKey(momentId, HashSet()),
                    kind = "moment",
                    ref = "/key_moments/" + momentIndex,
                    text = lines.joinToString("\n"),
                    entityId = momentId,
                    sceneId = sceneId.ifEmpty { null },
                    startMs = start,
                    endMs = end,
                    metadata = metadata(sourceVideo, scene, extra),
                ),
            )
        }

        // --- frames ---
        var candidates = frameChunkCandidates(detail, scenes)
        if (maxFrameChunks >= 0 && candidates.size > maxFrameChunks) {
            val skipped = candidates.size - maxFrameChunks
            val keep = candidates.withIndex()
                .sortedWith(compareBy({ it.value.rank }, { it.index }))
                .take(maxFrameChunks)
                .map { it.index }
                .toSet()
            candidates = candidates.filterIndexed { index, _ -> index in keep }
            warnings.add(
                WarningInfo(
                    "frame_chunks_truncated",
                    "帧语义块超过上限，优先保留变化帧、highlight 场景与锚点帧",
                    "ingest",
                    skipped,
                ),
            )
        }
        candidates = candidates.sortedWith(compareBy({ it.segmentIndex }, { it.frameIndex }))
        for (candidate in candidates) {
            val frame = candidate.frame
            val scene = candidate.scene
            val timestamp = asInt(frame["timestamp_ms"]) ?: asInt(frame["requested_ms"])
            val frameId = asStr(frame["frame_id"]).ifEmpty { String.format(Locale.US, "f%08d", timestamp ?: 0) }
            val sceneId = (asStr(candidate.segment["scene_id"]).ifEmpty { asStr(candidate.segment["segment_id"]) })
                .ifEmpty { scene?.let { asStr(it["scene_id"]) } ?: "scene" }
            val lines = ArrayList<String>()
            lines.add("[" + formatMs(timestamp, false) + "] " + candidate.description)
            if (scene != null) {
                val summary = asStr(scene["summary"])
                val tags = join(asList(scene["tags"]).map { asStr(it) })
                if (summary.isNotEmpty()) lines.add("场景摘要：" + summary)
                if (tags.isNotEmpty()) lines.add("标签：" + tags)
            }
            val extra = LinkedHashMap<String, JsonElement?>()
            extra["frame_id"] = JsonPrimitive(frameId)
            val reason = asStr(frame["reason"])
            if (reason.isNotEmpty()) extra["reason"] = JsonPrimitive(reason)
            if (timestamp != null) extra["timestamp_ms"] = JsonPrimitive(timestamp)
            val signalId = asStr(frame["change_signal_id"])
            if (signalId.isNotEmpty()) extra["change_signal_id"] = JsonPrimitive(signalId)
            extra["modalities"] = JsonArray(listOf(JsonPrimitive("visual")))
            chunks.add(
                BuiltChunk(
                    chunkKey = uniqueKey("frame_" + sceneId + "_" + frameId, HashSet()),
                    kind = "frame",
                    ref = "/dimensions/visual/segments/" + candidate.segmentIndex + "/frames/" + candidate.frameIndex,
                    text = lines.joinToString("\n"),
                    entityId = frameId,
                    sceneId = sceneId,
                    startMs = timestamp,
                    endMs = timestamp,
                    metadata = metadata(sourceVideo, scene, extra),
                ),
            )
        }

        // --- audio events (empty in the Android MVP: no CED) ---
        for ((eventIndex, event) in events.withIndex()) {
            val label = asStr(event["label"])
            if (label.isEmpty()) continue
            val eventId = asStr(event["event_id"]).ifEmpty { String.format(Locale.US, "event_%04d", eventIndex + 1) }
            val (start, end) = spanOf(event["span"])
            val scene = eventScene[eventId] ?: sceneForTime(scenes, start, end)
            val lines = ArrayList<String>()
            lines.add("[" + formatSpan(start, end) + "] 声音事件：" + label)
            if (scene != null) {
                val summary = asStr(scene["summary"])
                if (summary.isNotEmpty()) lines.add("场景：" + summary)
            }
            val alternatives = asList(event["alternatives"]).mapNotNull { item ->
                (item as? JsonObject)?.let { asStr(it["label"]).takeIf(String::isNotEmpty) }
            }
            if (alternatives.isNotEmpty()) lines.add("近似类别：" + join(alternatives))
            val extra = LinkedHashMap<String, JsonElement?>()
            extra["label"] = JsonPrimitive(label)
            asNumber(event["score"])?.let { extra["score"] = JsonPrimitive(it) }
            extra["modalities"] = JsonArray(listOf(JsonPrimitive("audio")))
            chunks.add(
                BuiltChunk(
                    chunkKey = uniqueKey(eventId, HashSet()),
                    kind = "audio_event",
                    ref = "/dimensions/audio/events/" + eventIndex,
                    text = lines.joinToString("\n"),
                    entityId = eventId,
                    sceneId = scene?.let { asStr(it["scene_id"]).ifEmpty { null } },
                    startMs = start,
                    endMs = end,
                    metadata = metadata(sourceVideo, scene, extra),
                ),
            )
        }

        // --- visual changes ---
        val framesById = HashMap<String, JsonObject>()
        for (candidate in frameChunkCandidates(detail, scenes)) {
            val frameId = asStr(candidate.frame["frame_id"])
            if (frameId.isNotEmpty()) framesById[frameId] = candidate.frame
        }
        for ((changeIndex, change) in changes.withIndex()) {
            val description = asStr(change["description"])
            if (description.isEmpty()) continue
            val changeId = asStr(change["change_id"]).ifEmpty { String.format(Locale.US, "change_%04d", changeIndex + 1) }
            val (start, end) = spanOf(change["span"])
            val scene = scenesById[asStr(change["scene_id"])]
            val lines = ArrayList<String>()
            lines.add("视觉变化：" + description)
            lines.add("时间：" + formatSpan(start, end))
            val frameIds = asList(change["frame_ids"]).map { asStr(it) }.filter { it.isNotEmpty() }
            val frameNotes = ArrayList<String>()
            for (frameId in frameIds) {
                val frame = framesById[frameId]
                val frameDescription = if (frame != null) asStr(frame["description"]) else ""
                frameNotes.add(frameId + (if (frameDescription.isNotEmpty()) "（" + frameDescription + "）" else ""))
            }
            if (frameNotes.isNotEmpty()) lines.add("相关帧：" + frameNotes.joinToString("；"))
            if (scene != null) {
                val summary = asStr(scene["summary"])
                if (summary.isNotEmpty()) lines.add("场景：" + summary)
            }
            val extra = LinkedHashMap<String, JsonElement?>()
            extra["frame_ids"] = JsonArray(frameIds.map { JsonPrimitive(it) })
            asNumber(change["confidence"])?.let { extra["confidence"] = JsonPrimitive(it) }
            val audioIds = asList(change["audio_event_ids"])
            if (audioIds.isNotEmpty()) extra["audio_event_ids"] = JsonArray(audioIds)
            val utteranceIds = asList(change["utterance_ids"])
            if (utteranceIds.isNotEmpty()) extra["utterance_ids"] = JsonArray(utteranceIds)
            extra["modalities"] = JsonArray(listOf(JsonPrimitive("visual")))
            chunks.add(
                BuiltChunk(
                    chunkKey = uniqueKey(changeId, HashSet()),
                    kind = "change",
                    ref = "/dimensions/visual/changes/" + changeIndex,
                    text = lines.joinToString("\n"),
                    entityId = changeId,
                    sceneId = asStr(change["scene_id"]).ifEmpty { null },
                    startMs = start,
                    endMs = end,
                    metadata = metadata(sourceVideo, scene, extra),
                ),
            )
        }

        // --- splitting + key uniqueness ---
        val usedKeys = HashSet<String>()
        val finalChunks = ArrayList<BuiltChunk>()
        for (chunk in chunks) {
            val parts = splitText(chunk.text)
            if (parts.isEmpty()) continue
            if (parts.size == 1) {
                finalChunks.add(chunk.copy(chunkKey = uniqueKey(chunk.chunkKey, usedKeys)))
                continue
            }
            parts.forEachIndexed { index, part ->
                finalChunks.add(chunk.copy(chunkKey = uniqueKey(chunk.chunkKey + "#p" + (index + 1), usedKeys), text = part))
            }
        }
        return ChunkBuildResult(finalChunks, warnings)
    }
}
